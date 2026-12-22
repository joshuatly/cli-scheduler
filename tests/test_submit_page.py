import os
import re

import pytest

import app

HOME = os.path.expanduser("~")


def _page(client, query=""):
    """Return (working directory in the form, whether the page must keep it)."""
    html = client.get("/submit" + query).get_data(as_text=True)
    return re.search(r'name="cwd" id="cwd" value="([^"]*)"', html)[1], "data-keep-cwd" in html


def test_working_directory_from_the_link_is_kept(client, mock_env):
    assert _page(client, "?preset=TestPreset&cwd=/data") == ("/data", True)


def test_working_directory_of_the_edited_job_is_kept(client, mock_env):
    app.STORAGE.add_job({"id": "j", "command": "echo a", "preset": "TestPreset", "input_arg": "a",
                         "status": "failed", "cwd": "/data", "log_file": "j.log"})
    assert _page(client, "?retry_job_id=j") == ("/data", True)


def test_working_directory_otherwise_follows_the_preset(client, mock_env):
    for query in ("", "?preset=TestPreset", "?preset=TestPreset&cwd=", "?retry_job_id=unknown"):
        assert _page(client, query) == (HOME, False)


@pytest.mark.parametrize("urls", ["", "  \n "])
def test_missing_input_is_reported(client, mock_env, urls):
    """It used to go back to the dashboard without queueing anything."""
    for rv in (
        client.post("/submit", data={"preset": "TestPreset", "cwd": ".", "urls": urls}),
        client.get("/submit", query_string={"autoqueue": 1, "preset": "TestPreset", "urls": urls}),
    ):
        assert rv.status_code == 400
        assert "{url}" in rv.get_data(as_text=True)
    assert app.STORAGE.get_all_jobs() == []


def test_blank_working_directory_means_home(client, mock_env, monkeypatch):
    monkeypatch.setattr(app.runner, "submit", lambda job_id: None)
    client.post("/submit", data={"preset": "TestPreset", "cwd": "", "urls": "a"})
    client.get("/submit?autoqueue=1&preset=TestPreset&urls=a&cwd=")
    assert [j["cwd"] for j in app.STORAGE.get_all_jobs()] == [HOME, HOME]


def test_autoqueue_uses_the_working_directory_of_the_preset(client, mock_env, monkeypatch):
    monkeypatch.setattr(app.runner, "submit", lambda job_id: None)
    cfg = app.load_config()
    cfg["presets"].append({"name": "Videos", "command": "echo {url}", "description": "", "cwd": "/videos"})
    app.save_config(cfg)
    for query in ("", "&cwd=", "&cwd=/data"):
        assert client.get(f"/submit?autoqueue=1&preset=Videos&urls=a{query}").status_code == 302
    assert [j["cwd"] for j in app.STORAGE.get_all_jobs()] == ["/videos", "/videos", "/data"]
