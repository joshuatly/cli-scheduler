"""Cancelling, rerunning and reading jobs, through both the HTML pages and the JSON API."""
import os
import threading
import time

import psutil
import pytest

import app
from backend import worker

posix_only = pytest.mark.skipif(os.name == "nt", reason="uses POSIX shell commands")


def _add(job_id, status="queued", command="echo hi", **extra):
    app.STORAGE.add_job({
        "id": job_id, "command": command, "preset": "TestPreset", "input_arg": "hi",
        "status": status, "created_at": "2026-01-01T00:00:00", "start_time": None,
        "end_time": None, "exit_code": None, "cwd": os.path.expanduser("~"),
        "log_file": f"{job_id}.log", **extra,
    })


def _wait(job_id, *statuses, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = app.STORAGE.get_job(job_id)
        if job["status"] in statuses:
            return job
        time.sleep(0.02)
    raise AssertionError(f"{job_id} is still {job['status']}")


def _wait_until_over(job_id, timeout=20):
    """Wait until the worker is completely done with a job that it started.

    A final status isn't enough: "cancelled" is stored while the process may still be
    starting or stopping, and the worker would then write into the next test's storage.
    The exit code is stored last.
    """
    deadline = time.time() + timeout
    while app.STORAGE.get_job(job_id)["exit_code"] is None or app.runner._running:
        assert time.time() < deadline, f"the worker is still busy with {job_id}"
        time.sleep(0.02)


# --- Cancel ---

def test_cancel_queued_job(client, mock_env):
    _add("html")
    _add("api")

    rv = client.post("/job/html/cancel")
    assert (rv.status_code, rv.headers["Location"]) == (302, "/job/html")
    rv = client.post("/api/jobs/api/cancel")
    assert (rv.status_code, rv.get_json()["status"]) == (200, "cancelled")

    for job_id in ("html", "api"):
        job = app.STORAGE.get_job(job_id)
        assert job["status"] == "cancelled"
        assert job["end_time"]


@pytest.mark.parametrize("status", ["finished", "failed", "cancelled"])
def test_cancel_job_that_is_over(client, mock_env, status):
    _add("done", status)
    assert client.post("/job/done/cancel").status_code == 400
    assert client.post("/api/jobs/done/cancel").status_code == 400
    assert app.STORAGE.get_job("done")["status"] == status


def test_unknown_job(client, mock_env):
    for path in ("/job/x/cancel", "/api/jobs/x/cancel", "/rerun/x", "/api/jobs/x/rerun"):
        assert client.post(path).status_code == 404
    for path in ("/job/x", "/api/jobs/x", "/api/jobs/x/log"):
        assert client.get(path).status_code == 404


def test_cancel_running_job_stops_it(client, mock_env, monkeypatch, slow_command):
    """Including the rest of a command such as `download; clean up`."""
    terminate = psutil.Process.terminate

    def terminate_slowly(process):  # as on a busy machine
        terminate(process)
        time.sleep(0.2)

    monkeypatch.setattr(psutil.Process, "terminate", terminate_slowly)
    marker = os.path.join(mock_env["base"], "ran")
    _add("run", command=slow_command(marker))
    app.runner.submit("run")
    _wait("run", "running")
    time.sleep(0.2)

    assert client.post("/api/jobs/run/cancel").status_code == 200

    _wait_until_over("run")
    job = app.STORAGE.get_job("run")
    assert job["status"] == "cancelled"
    assert job["exit_code"] != 0
    time.sleep(0.2)
    assert not os.path.exists(marker)


def _cancel_from_another_request(client, job_id):
    """Send a cancel request and give it time to act, or to block on the worker."""
    request = threading.Thread(target=client.post, args=(f"/api/jobs/{job_id}/cancel",))
    request.start()
    request.join(0.3)


@posix_only
def test_cancel_while_worker_picks_the_job_up(client, mock_env, monkeypatch):
    """The request lands after the worker read "queued" but before it wrote "running"."""
    update_job = app.STORAGE.update_job

    def update(job_id, updates):
        if updates.get("status") == "running":
            _cancel_from_another_request(app.app.test_client(), job_id)
        update_job(job_id, updates)

    monkeypatch.setattr(app.STORAGE, "update_job", update)
    _add("picked-up", command="sleep 8")
    started = time.time()
    app.runner.submit("picked-up")

    _wait_until_over("picked-up")
    job = app.STORAGE.get_job("picked-up")
    assert job["status"] == "cancelled"
    assert time.time() - started < 6


@posix_only
def test_cancel_just_before_the_process_starts(client, mock_env, monkeypatch):
    popen = worker.subprocess.Popen

    def start(*args, **kwargs):
        monkeypatch.setattr(worker.subprocess, "Popen", popen)
        _cancel_from_another_request(app.app.test_client(), "starting")
        return popen(*args, **kwargs)

    monkeypatch.setattr(worker.subprocess, "Popen", start)
    _add("starting", command="sleep 8")
    started = time.time()
    app.runner.submit("starting")

    _wait_until_over("starting")
    assert app.STORAGE.get_job("starting")["status"] == "cancelled"
    assert time.time() - started < 6


# --- Rerun ---

def test_rerun_queues_a_clean_copy(client, mock_env, monkeypatch):
    submitted = []
    monkeypatch.setattr(app.runner, "submit", submitted.append)
    _add("old", "failed", start_time="2026-01-01T00:00:01", end_time="2026-01-01T00:00:02", exit_code=1)

    assert client.post("/rerun/old").status_code == 302
    app.STORAGE.update_job(submitted[0], {"status": "failed"})  # or the next one is a duplicate
    rv = client.post("/api/jobs/old/rerun")
    assert rv.status_code == 201

    old, *copies = app.STORAGE.get_all_jobs()
    assert old["status"] == "failed"
    copies[0]["status"] = "queued"
    assert [c["id"] for c in copies] == submitted
    assert copies[1] == rv.get_json()
    for copy in copies:
        assert (copy["status"], copy["command"], copy["cwd"]) == ("queued", old["command"], old["cwd"])
        assert copy["start_time"] is copy["end_time"] is copy["exit_code"] is None
        assert copy["log_file"] == f"{copy['id']}.log"


# --- Logs ---

def test_log_is_shown(client, mock_env):
    _add("j", "finished")
    assert client.get("/api/jobs/j/log").get_json() == {"content": ""}  # no log file yet
    with open(os.path.join(mock_env["logs"], "j.log"), "w") as f:
        f.write("line 1\nline 2\n")
    assert client.get("/api/jobs/j/log").get_json() == {"content": "line 1\nline 2\n"}
    assert client.get("/api/job/j/log").get_json() == {"content": "line 1\nline 2\n"}
    assert "line 1\nline 2\n" in client.get("/job/j").get_data(as_text=True)


def test_log_with_undecodable_output_is_shown(client, mock_env):
    """Programs can print anything; one odd byte must not make the job page a 500."""
    _add("j", "finished")
    with open(os.path.join(mock_env["logs"], "j.log"), "wb") as f:
        f.write(b"before \x81\xff after\n")
    assert client.get("/job/j").status_code == 200
    content = client.get("/api/jobs/j/log").get_json()["content"]
    assert content.startswith("before ") and content.endswith(" after\n")


# --- Stats ---

@posix_only
def test_stats_problem_does_not_fail_the_job(client, mock_env, monkeypatch):
    def broken(job):
        raise OSError("stats.json is not writable")

    monkeypatch.setattr(app._ctx.stats, "record_job", broken)
    _add("no-stats", command="echo fine")
    app.runner.submit("no-stats")
    _wait_until_over("no-stats")
    job = app.STORAGE.get_job("no-stats")
    assert (job["status"], job["exit_code"]) == ("finished", 0)


def test_job_cancelled_in_the_queue_is_counted(client, mock_env, monkeypatch):
    recorded = []
    monkeypatch.setattr(app._ctx.stats, "record_job", recorded.append)
    _add("j")
    client.post("/api/jobs/j/cancel")
    assert [(j["id"], j["status"]) for j in recorded] == [("j", "cancelled")]


# --- Queueing several at once ---

def test_batch_is_stored_in_one_write_and_run_in_order(client, mock_env, monkeypatch):
    submitted, writes = [], []
    monkeypatch.setattr(app.runner, "submit", submitted.append)
    save = app.STORAGE._save
    monkeypatch.setattr(app.STORAGE, "_save", lambda jobs: (writes.append(len(jobs)), save(jobs)))

    rv = client.post("/api/jobs", json={"preset": "TestPreset", "urls": ["a", "b", "c"]})

    assert writes == [3]
    stored = app.STORAGE.get_all_jobs()
    assert [j["input_arg"] for j in stored] == ["a", "b", "c"]
    assert [j["id"] for j in stored] == submitted == [j["id"] for j in rv.get_json()["jobs"]]
