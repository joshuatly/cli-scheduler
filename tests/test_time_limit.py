"""The global time limit for jobs and the "no time limit" choice that overrides it."""
import json
import os
import sqlite3
import threading
import time

import pytest

import app
from backend.config_loader import DEFAULT_CONFIG, time_limit_minutes
from storage import JsonJobStore, SqliteJobStore

posix_only = pytest.mark.skipif(os.name == "nt", reason="uses POSIX shell commands")


def _set_limit(mock_env, minutes):
    cfg = app.load_config()
    cfg["job_time_limit_minutes"] = minutes
    app.save_config(cfg)


def _add(job_id, command, **extra):
    app.STORAGE.add_job({
        "id": job_id, "command": command, "preset": "TestPreset", "input_arg": "", "status": "queued",
        "created_at": "2026-01-01T00:00:00", "cwd": os.path.expanduser("~"), "log_file": f"{job_id}.log",
        **extra,
    })
    app.runner.submit(job_id)


def _wait_until_over(job_id, timeout=20):
    """Return the job once the worker is completely done with it."""
    deadline = time.time() + timeout
    while app.STORAGE.get_job(job_id).get("exit_code") is None or app.runner._running:
        assert time.time() < deadline, f"the worker is still busy with {job_id}"
        time.sleep(0.02)
    return app.STORAGE.get_job(job_id)


def _log(mock_env, job_id):
    with open(os.path.join(mock_env["logs"], f"{job_id}.log")) as f:
        return f.read()


# --- The setting ---

@pytest.mark.parametrize("config, minutes", [
    ({}, 60),  # a config from before this setting existed
    (DEFAULT_CONFIG, 60),
    ({"job_time_limit_minutes": 90}, 90),
    ({"job_time_limit_minutes": 0.5}, 0.5),
    ({"job_time_limit_minutes": None}, None),
    ({"job_time_limit_minutes": 0}, None),
    ({"job_time_limit_minutes": False}, None),
    # Mistakes must not switch the limit off.
    ({"job_time_limit_minutes": -5}, 60),
    ({"job_time_limit_minutes": "2 hours"}, 60),
    ({"job_time_limit_minutes": True}, 60),
])
def test_setting(config, minutes):
    assert time_limit_minutes(config) == minutes


# --- Running jobs ---

def test_job_over_the_limit_is_stopped(client, mock_env, slow_command):
    _set_limit(mock_env, 0.01)
    marker = os.path.join(mock_env["base"], "ran")
    started = time.time()
    _add("stuck", slow_command(marker))
    _add("next", "echo hi")

    job = _wait_until_over("stuck")
    assert job["status"] == "failed"
    assert job["exit_code"] != 0
    log = _log(mock_env, "stuck")
    assert log.startswith("started\n")
    assert "time limit of 0.01 min" in log
    assert _wait_until_over("next")["status"] == "finished"
    assert time.time() - started < 7
    assert not os.path.exists(marker)


@posix_only
def test_stopped_job_is_failed_even_if_its_command_exits_with_0(client, mock_env):
    """Many programs do when they are asked to stop."""
    _set_limit(mock_env, 0.01)
    _add("polite", "trap 'exit 0' TERM; sleep 8 & wait")
    job = _wait_until_over("polite")
    assert (job["status"], job["exit_code"]) == ("failed", 0)
    assert "time limit" in _log(mock_env, "polite")


@posix_only
def test_job_without_time_limit_is_not_stopped(client, mock_env):
    _set_limit(mock_env, 0.005)
    _add("long", "sleep 1", no_time_limit=True)
    job = _wait_until_over("long")
    assert (job["status"], job["exit_code"]) == ("finished", 0)


@posix_only
def test_limit_can_be_switched_off(client, mock_env):
    _set_limit(mock_env, None)
    _add("unlimited", "sleep 0.5")
    time.sleep(0.2)
    assert _timers("unlimited") == []
    assert _wait_until_over("unlimited")["status"] == "finished"


def _timers(job_id):
    return [t for t in threading.enumerate() if isinstance(t, threading.Timer) and t.args[0] == job_id]


@posix_only
def test_timer_ends_with_the_job(client, mock_env):
    _add("short", "sleep 0.5")
    time.sleep(0.2)
    timer, = _timers("short")
    assert timer.interval == 3600
    assert timer.daemon  # inherited from the worker; or stopping the server would wait for it
    _wait_until_over("short")
    timer.join(2)
    assert not timer.is_alive()


@posix_only
def test_cancel_wins_over_the_limit(client, mock_env):
    """Cancelled by the user while the limit is already stopping it."""
    _set_limit(mock_env, 0.005)
    _add("both", "trap '' TERM; sleep 8")  # doesn't react, so stopping it takes a few seconds
    time.sleep(1)
    assert client.post("/api/jobs/both/cancel").status_code == 200
    assert _wait_until_over("both")["status"] == "cancelled"
    assert "time limit" not in _log(mock_env, "both")


# --- Choosing it ---

@pytest.fixture
def not_run(monkeypatch):
    monkeypatch.setattr(app.runner, "submit", lambda job_id: None)


def _stored():
    return [bool(job.get("no_time_limit")) for job in app.STORAGE.get_all_jobs()]


def test_api_flag_is_optional(client, mock_env, not_run):
    for extra in ({}, {"no_time_limit": None}, {"no_time_limit": False}, {"no_time_limit": True}):
        rv = client.post("/api/jobs", json={"preset": "TestPreset", "urls": ["a"], **extra})
        assert rv.status_code == 201
        assert rv.get_json()["jobs"][0]["no_time_limit"] is bool(extra.get("no_time_limit"))
    assert _stored() == [False, False, False, True]


@pytest.mark.parametrize("value", ["yes", "false", 1, []])
def test_api_flag_must_be_a_boolean(client, mock_env, value):
    rv = client.post("/api/jobs", json={"preset": "TestPreset", "urls": ["a"], "no_time_limit": value})
    assert rv.status_code == 400
    assert "no_time_limit" in rv.get_json()["error"]
    assert _stored() == []


def test_form_and_autoqueue(client, mock_env, not_run):
    form = {"preset": "TestPreset", "cwd": ".", "urls": "a"}
    client.post("/submit", data=form)
    client.post("/submit", data={**form, "no_time_limit": "1"})
    client.get("/submit", query_string={**form, "autoqueue": 1})
    client.get("/submit", query_string={**form, "autoqueue": 1, "no_time_limit": 1})
    assert _stored() == [False, True, False, True]


def _checkbox(client, query=""):
    """None if the page has no checkbox, otherwise whether it is ticked."""
    html = client.get("/submit" + query).get_data(as_text=True)
    if 'name="no_time_limit"' not in html:
        return None
    return "checked" in html.split('name="no_time_limit"')[1].split(">")[0]


def test_checkbox(client, mock_env):
    assert _checkbox(client) is False
    assert "after 60 min" in client.get("/submit").get_data(as_text=True)
    assert _checkbox(client, "?preset=TestPreset&no_time_limit=1") is True
    app.STORAGE.add_jobs([
        {"id": "limited", "command": "x", "status": "failed", "log_file": "x"},
        {"id": "unlimited", "command": "x", "status": "failed", "log_file": "x", "no_time_limit": True},
    ])
    assert _checkbox(client, "?retry_job_id=limited") is False
    assert _checkbox(client, "?retry_job_id=unlimited") is True
    _set_limit(mock_env, None)
    assert _checkbox(client) is None  # nothing to override


def test_rerun_keeps_the_choice(client, mock_env, not_run):
    app.STORAGE.add_job({"id": "j", "command": "x", "status": "failed", "log_file": "x", "no_time_limit": True})
    client.post("/rerun/j")
    client.post("/api/jobs/j/rerun")
    assert _stored() == [True, True, True]


# --- Storage ---

@pytest.mark.parametrize("store", [JsonJobStore, SqliteJobStore])
def test_choice_is_stored(tmp_path, store):
    path = str(tmp_path / "jobs")
    store(path).add_jobs([{"id": "a", "command": "x", "no_time_limit": True}, {"id": "b", "command": "x"}])
    jobs = {job["id"]: job for job in store(path).get_all_jobs()}
    assert jobs["a"]["no_time_limit"] is True
    assert not jobs["b"].get("no_time_limit")


def test_database_from_before_the_time_limit(tmp_path):
    path = str(tmp_path / "jobs.db")
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE jobs (id TEXT PRIMARY KEY, command TEXT, preset TEXT, input_arg TEXT,
        status TEXT, created_at TEXT, start_time TEXT, end_time TEXT, exit_code INTEGER, cwd TEXT, log_file TEXT)""")
    conn.execute("INSERT INTO jobs VALUES ('old', 'x', 'p', 'a', 'finished', 'c', 's', 'e', 0, '/', 'old.log')")
    conn.commit()
    conn.close()

    for _ in range(2):  # the second start finds the column already there
        store = SqliteJobStore(path)
    store.add_job({"id": "new", "command": "x", "no_time_limit": True})

    assert store.get_job("old") == {
        "id": "old", "command": "x", "preset": "p", "input_arg": "a", "status": "finished", "created_at": "c",
        "start_time": "s", "end_time": "e", "exit_code": 0, "cwd": "/", "log_file": "old.log",
        "no_time_limit": False, "rerun_of": None, "duplicate_of": None,
    }
    assert store.get_job("new")["no_time_limit"] is True


def test_default_config_file_shows_the_setting(tmp_path):
    from backend.config_loader import load_config
    path = tmp_path / "config.json"
    load_config(str(path))
    assert json.loads(path.read_text())["job_time_limit_minutes"] == 60
