"""Starts the real server (`python app.py`), which the other tests never do."""
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

import psutil
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open

pytestmark = pytest.mark.skipif(os.name == "nt", reason="uses POSIX process groups and sh")


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url):
    try:
        with _open(url, timeout=5) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def _wait_for(check, what, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            result = check()
            if result:
                return result
        except OSError:
            pass
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for {what}")


@pytest.fixture(scope="module", params=["normal", "development"])
def server(request, tmp_path_factory):
    """A server started with two jobs still queued from its previous run."""
    development = request.param == "development"
    home = tmp_path_factory.mktemp("home")
    data = home / ".local" / "cli-scheduler"
    data.mkdir(parents=True)
    ran = home / "ran.txt"
    (data / "jobs.json").write_text(json.dumps([
        {
            "id": f"q{i}", "command": f"echo q{i} >> '{ran}'; sleep 1", "preset": "x",
            "input_arg": "", "status": "queued", "created_at": datetime.now().isoformat(),
            "cwd": str(home), "log_file": f"q{i}.log",
        }
        for i in range(2)
    ]))

    port = _free_port()
    log = open(home / "server.log", "w")
    process = subprocess.Popen(
        [sys.executable, "app.py"], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
        env={**os.environ, "HOME": str(home), "PORT": str(port), "FLASK_DEBUG": str(int(development))},
        start_new_session=True,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        _wait_for(lambda: _get(url + "/api/jobs"), "the server to start")
        yield {"url": url, "ran": ran, "logs": data / "logs", "pid": process.pid, "development": development}
    finally:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        log.close()


def test_queued_jobs_run_once_after_restart(server):
    def all_done():
        jobs = json.loads(_get(server["url"] + "/api/jobs")[1])["jobs"]
        return jobs if all(j["status"] in ("finished", "failed") for j in jobs) else None

    jobs = _wait_for(all_done, "both jobs to finish")
    time.sleep(0.5)  # a second worker would still be busy with its own copy
    assert server["ran"].read_text().split() == ["q0", "q1"]
    assert {j["status"] for j in jobs} == {"finished"}
    assert "interrupted" not in (server["logs"] / "q0.log").read_text()


def test_debug_console_is_not_exposed(server):
    status, body = _get(server["url"] + "/console")
    assert status == 404
    assert "Interactive Console" not in body


def test_restarts_on_code_changes_only_in_development(server):
    """A `git pull` must not restart a server in the middle of a job."""
    children = psutil.Process(server["pid"]).children()
    reloader = any(child.cmdline()[-1].endswith("app.py") for child in children)
    assert reloader == server["development"]


def test_api_output_is_indented(server):
    """As it always was: scripts may read it with tools such as grep."""
    assert '\n  "all_time": {' in _get(server["url"] + "/api/stats")[1]
