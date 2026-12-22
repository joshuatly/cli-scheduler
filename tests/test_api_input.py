"""Malformed API requests get a clear 400, not a 500 or a pile of junk jobs."""
import pytest

import app


def test_urls_as_a_string_is_rejected(client, mock_env):
    """It used to queue one job per character."""
    rv = client.post("/api/jobs", json={"preset": "TestPreset", "urls": "https://example.com"})
    assert rv.status_code == 400
    assert "list" in rv.get_json()["error"]
    assert app.STORAGE.get_all_jobs() == []


@pytest.mark.parametrize("urls", [[1], [None], {"a": "b"}])
def test_urls_must_be_strings(client, mock_env, urls):
    rv = client.post("/api/jobs", json={"preset": "TestPreset", "urls": urls})
    assert rv.status_code == 400
    assert app.STORAGE.get_all_jobs() == []


@pytest.mark.parametrize("urls", [None, []])
def test_no_urls(client, mock_env, urls):
    rv = client.post("/api/jobs", json={"preset": "TestPreset", "urls": urls})
    assert rv.status_code == 400
    assert "No URLs" in rv.get_json()["error"]


def test_body_that_is_not_an_object(client, mock_env):
    assert client.post("/api/jobs", json=[1]).status_code == 400
    assert client.post("/api/presets", json=[1]).status_code == 400
    assert client.put("/api/presets/TestPreset", json=[1]).status_code == 200  # nothing to change


@pytest.mark.parametrize("query, page, per_page", [
    ("per_page=0", 1, 1),
    ("per_page=-5", 1, 1),
    ("page=0", 1, 20),
    ("page=-3&per_page=2", 1, 2),
    ("page=2&per_page=2", 2, 2),
    ("page=x&per_page=y", 1, 20),
])
def test_paging_values(client, mock_env, query, page, per_page):
    app.STORAGE.add_jobs([
        {"id": str(n), "command": "x", "status": "finished", "created_at": f"2026-01-0{n}"} for n in (1, 2, 3)
    ])
    rv = client.get(f"/api/jobs?{query}")
    assert rv.status_code == 200
    data = rv.get_json()
    assert (data["page"], data["per_page"], data["total"]) == (page, per_page, 3)
    assert len(data["jobs"]) == min(per_page, 3 - (page - 1) * per_page)
