"""Cancelling, rerunning and reading jobs, through both the HTML pages and the JSON API."""
import os
import time

import pytest

import app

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


def _wait_until_idle(timeout=10):
    """Wait until the worker has fully finished its current job."""
    deadline = time.time() + timeout
    while app.runner._running or not app.job_queue.empty():
        assert time.time() < deadline, "worker is still busy"
        time.sleep(0.02)
    time.sleep(0.05)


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


@posix_only
def test_cancel_running_job_stops_it(client, mock_env):
    marker = os.path.join(mock_env["base"], "ran")
    _add("run", command=f"sleep 2; touch '{marker}'")
    app.runner.submit("run")
    _wait("run", "running")
    time.sleep(0.2)

    assert client.post("/api/jobs/run/cancel").status_code == 200

    _wait_until_idle()
    job = app.STORAGE.get_job("run")
    assert job["status"] == "cancelled"
    time.sleep(2)
    assert not os.path.exists(marker)


# --- Rerun ---

def test_rerun_queues_a_clean_copy(client, mock_env, monkeypatch):
    submitted = []
    monkeypatch.setattr(app.runner, "submit", submitted.append)
    _add("old", "failed", start_time="2026-01-01T00:00:01", end_time="2026-01-01T00:00:02", exit_code=1)

    assert client.post("/rerun/old").status_code == 302
    rv = client.post("/api/jobs/old/rerun")
    assert rv.status_code == 201

    old, *copies = app.STORAGE.get_all_jobs()
    assert old["status"] == "failed"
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
