import app
from backend.job_list import neighbours


def _add_jobs():
    # Dashboard order (newest first): j4 j3 j2 j1
    for n, status in enumerate(["finished", "failed", "finished", "finished"], 1):
        app.STORAGE.add_job({
            "id": f"j{n}", "command": "echo", "preset": "TestPreset", "input_arg": "",
            "status": status, "created_at": f"2026-01-0{n}T00:00:00", "start_time": None,
            "end_time": None, "exit_code": 0, "cwd": ".", "log_file": f"j{n}.log",
        })


def test_neighbours(mock_env):
    _add_jobs()
    assert neighbours(app.STORAGE, "j4") == (None, "j3")
    assert neighbours(app.STORAGE, "j3") == ("j4", "j2")
    assert neighbours(app.STORAGE, "j1") == ("j2", None)
    assert neighbours(app.STORAGE, "missing") == (None, None)


def test_neighbours_with_status(mock_env):
    _add_jobs()
    # j2 failed, so its siblings skip it, but it keeps its own place.
    assert neighbours(app.STORAGE, "j3", "finished") == ("j4", "j1")
    assert neighbours(app.STORAGE, "j2", "finished") == ("j3", "j1")


def test_job_page_links_keep_status(client, mock_env):
    _add_jobs()
    html = client.get("/job/j3?status=finished").get_data(as_text=True)
    assert 'href="/job/j4?status=finished"' in html
    assert 'href="/job/j1?status=finished"' in html
    assert 'data-nav="prev"' not in client.get("/job/j4").get_data(as_text=True)
