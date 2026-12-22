"""Holding duplicate links until they are confirmed, and rerunning several jobs."""
import sqlite3
import threading
from datetime import datetime, timedelta
from urllib.parse import quote

import pytest

import app
from backend.worker import RetentionSweeper
from storage import JsonJobStore, SqliteJobStore

LINK = "https://example.com/a"


@pytest.fixture
def submitted(mock_env, monkeypatch):
    """Ids handed to the worker, which does not run them."""
    ids = []
    monkeypatch.setattr(app.runner, "submit", ids.append)
    return ids


def _send(client, *urls, **extra):
    rv = client.post("/api/jobs", json={"preset": "TestPreset", "urls": list(urls or [LINK]), **extra})
    assert rv.status_code == 201
    return rv.get_json()["jobs"]


def _set(job, status):
    app.STORAGE.update_job(job["id"], {"status": status})


def _statuses():
    return [j["status"] for j in app.STORAGE.get_all_jobs()]


@pytest.mark.parametrize("previous, expected", [
    ("queued", "unconfirmed"), ("running", "unconfirmed"), ("finished", "unconfirmed"),
    ("failed", "queued"), ("cancelled", "queued"),
])
def test_status_of_the_previous_job_decides(client, submitted, previous, expected):
    [first] = _send(client)
    _set(first, previous)
    [second] = _send(client)
    assert second["status"] == expected
    assert second["duplicate_of"] == (first["id"] if expected == "unconfirmed" else None)
    assert (second["id"] in submitted) == (expected == "queued")


def test_last_run_counts(client, submitted):
    [first] = _send(client)
    _set(first, "finished")
    [second] = _send(client)
    client.post(f"/api/jobs/{second['id']}/confirm")
    _set(second, "failed")
    assert _send(client)[0]["status"] == "queued"


def test_job_still_in_the_queue_counts_more_than_a_later_cancelled_one(client, submitted):
    _send(client)
    [second] = _send(client)
    client.post(f"/api/jobs/{second['id']}/cancel")
    assert _send(client)[0]["status"] == "unconfirmed"


def test_only_the_same_link_command_and_folder_is_a_duplicate(client, submitted):
    app.save_config({"presets": [{"name": "TestPreset", "command": "echo {url}"},
                                 {"name": "Other", "command": "echo other {url}"}]})
    _send(client)
    assert _send(client, LINK + "b")[0]["status"] == "queued"
    assert _send(client, cwd="/elsewhere")[0]["status"] == "queued"
    assert _send(client, preset="Other")[0]["status"] == "queued"


def test_jobs_without_input_are_never_held(client, submitted):
    app.save_config({"presets": [{"name": "TestPreset", "command": "backup"}]})
    for _ in range(2):
        client.post("/api/jobs", json={"preset": "TestPreset"})
    assert _statuses() == ["queued", "queued"]


def test_same_link_twice_in_one_submission(client, submitted):
    jobs = _send(client, "a", "b", "a")
    assert [j["status"] for j in jobs] == ["queued", "queued", "unconfirmed"]
    assert submitted == [jobs[0]["id"], jobs[1]["id"]]


def test_form_and_autoqueue_link(client, submitted):
    form = {"preset": "TestPreset", "cwd": "", "urls": LINK}
    assert client.post("/submit", data=form).status_code == 302
    assert client.post("/submit", data=form).status_code == 302
    assert client.get(f"/submit?autoqueue=1&preset=TestPreset&urls={quote(LINK)}").status_code == 302
    assert _statuses() == ["queued", "unconfirmed", "unconfirmed"]


def test_simultaneous_requests(client, submitted, monkeypatch):
    barrier = threading.Barrier(2, timeout=0.5)
    read = app.STORAGE.get_all_jobs

    def slow_read():
        jobs = read()
        try:
            barrier.wait()  # without a lock, both requests get here before either adds its job
        except threading.BrokenBarrierError:
            pass
        return jobs

    monkeypatch.setattr(app.STORAGE, "get_all_jobs", slow_read)
    threads = [threading.Thread(target=_send, args=(app.app.test_client(),)) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    monkeypatch.undo()
    assert sorted(j["status"] for j in read()) == ["queued", "unconfirmed"]


@pytest.mark.parametrize("url, status", [("/job/{}/confirm", 302), ("/api/jobs/{}/confirm", 200)])
def test_confirm(client, submitted, url, status):
    _send(client)
    [held] = _send(client)
    assert client.post(url.format(held["id"])).status_code == status
    job = app.STORAGE.get_job(held["id"])
    assert job["status"] == "queued" and job["created_at"] > held["created_at"]
    assert submitted[-1] == held["id"]
    assert client.post(url.format(held["id"])).status_code == 400  # only once
    assert client.post(url.format("missing")).status_code == 404
    assert len(submitted) == 2


def test_cancelled_duplicate_cannot_be_confirmed(client, submitted):
    _send(client)
    [held] = _send(client)
    assert client.post(f"/api/jobs/{held['id']}/cancel").get_json()["status"] == "cancelled"
    assert client.post(f"/api/jobs/{held['id']}/confirm").status_code == 400


def test_restart_does_not_queue_unconfirmed_jobs(client, submitted):
    [first] = _send(client)
    _send(client)
    app.runner.init_from_storage()
    assert app.job_queue.get_nowait() == first["id"]
    assert app.job_queue.empty()


def test_job_page_offers_confirm(client, submitted):
    [first] = _send(client)
    [held] = _send(client)
    html = client.get(f"/job/{held['id']}").get_data(as_text=True)
    assert "Not queued" in html and f'href="/job/{first["id"]}"' in html
    assert "Not queued" not in client.get(f"/job/{first['id']}").get_data(as_text=True)


# --- Rerun ---

def test_bulk_rerun(client, submitted):
    jobs = _send(client, "a", "b", "c")
    for job in jobs:
        _set(job, "failed")
    submitted.clear()

    ids = [jobs[2]["id"], jobs[0]["id"], jobs[0]["id"], "purged"]
    rv = client.post("/api/jobs/rerun", json={"ids": ids})
    assert rv.status_code == 201
    copies = rv.get_json()["jobs"]
    assert [(c["input_arg"], c["status"]) for c in copies] == [("a", "queued"), ("c", "queued")]
    assert [c["rerun_of"] for c in copies] == [jobs[0]["id"], jobs[2]["id"]]
    assert submitted == [c["id"] for c in copies]

    listed = {j["id"]: j for j in client.get("/api/jobs?status=failed").get_json()["jobs"]}
    assert listed[jobs[0]["id"]]["latest_rerun"] == {"id": copies[0]["id"], "status": "queued"}
    assert listed[jobs[1]["id"]]["latest_rerun"] is None
    assert "Rerun: queued" in client.get(f"/job/{jobs[0]['id']}").get_data(as_text=True)
    assert "latest_rerun" not in app.STORAGE.get_job(jobs[0]["id"])  # worked out, not stored


def test_rerunning_twice_needs_confirmation(client, submitted):
    [job] = _send(client)
    _set(job, "failed")
    ids = {"ids": [job["id"]]}
    assert client.post("/api/jobs/rerun", json=ids).get_json()["jobs"][0]["status"] == "queued"
    assert client.post("/api/jobs/rerun", json=ids).get_json()["jobs"][0]["status"] == "unconfirmed"


@pytest.mark.parametrize("body, status", [
    ({}, 400), ({"ids": []}, 400), ({"ids": "abc"}, 400), ({"ids": [1]}, 400), ({"ids": ["missing"]}, 404),
])
def test_bulk_rerun_bad_requests(client, submitted, body, status):
    assert client.post("/api/jobs/rerun", json=body).status_code == status


# --- Retention and storage ---

def test_old_unconfirmed_jobs_are_removed_and_not_counted(client, submitted):
    app.save_config({"presets": [], "retention_max_age_days": 1})
    old = (datetime.now() - timedelta(days=2)).isoformat()
    base = {"command": "x", "input_arg": "x", "log_file": "x", "status": "unconfirmed"}
    app.STORAGE.add_jobs([{**base, "id": "old", "created_at": old},
                          {**base, "id": "new", "created_at": datetime.now().isoformat()}])
    before = app._ctx.stats.get_stats()["all_time"]
    RetentionSweeper(app._ctx)._sweep()
    assert [j["id"] for j in app.STORAGE.get_all_jobs()] == ["new"]
    assert app._ctx.stats.get_stats()["all_time"] == before


@pytest.mark.parametrize("store", [JsonJobStore, SqliteJobStore])
def test_relations_are_stored(tmp_path, store):
    path = str(tmp_path / "jobs")
    store(path).add_job({"id": "a", "command": "x", "rerun_of": "r", "duplicate_of": "d"})
    job = store(path).get_job("a")
    assert (job["rerun_of"], job["duplicate_of"]) == ("r", "d")


def test_database_from_the_previous_version(tmp_path):
    path = str(tmp_path / "jobs.db")
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE jobs (id TEXT PRIMARY KEY, command TEXT, preset TEXT, input_arg TEXT, status TEXT,
        created_at TEXT, start_time TEXT, end_time TEXT, exit_code INTEGER, cwd TEXT, log_file TEXT,
        no_time_limit INTEGER)""")
    conn.execute("INSERT INTO jobs VALUES ('old', 'x', 'p', 'a', 'failed', 'c', 's', 'e', 1, '/', 'old.log', 1)")
    conn.commit()
    conn.close()
    store = SqliteJobStore(path)
    store.add_job({"id": "new", "command": "x", "rerun_of": "old"})
    old = store.get_job("old")
    assert (old["no_time_limit"], old["rerun_of"], old["duplicate_of"]) == (True, None, None)
    assert store.get_job("new")["rerun_of"] == "old"
