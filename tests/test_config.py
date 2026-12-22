import json

import app


def test_config_without_presets(client, mock_env):
    """Leaving the key out of a hand-written config used to break most pages."""
    with open(mock_env["config"], "w") as f:
        json.dump({"footer_text": "hello"}, f)
    for path in ("/", "/submit", "/presets"):
        rv = client.get(path)
        assert rv.status_code == 200
        assert b"hello" in rv.data
    assert client.get("/api/presets").get_json() == {"presets": []}
    assert client.post("/presets/add", data={"name": "N", "command": "x"}).status_code == 302
    assert [p["name"] for p in app.load_config()["presets"]] == ["N"]


def test_config_path_is_logged_once_not_per_page(client, mock_env, capsys):
    for _ in range(3):
        client.get("/presets")
    assert capsys.readouterr().out.count("Loading config from") == 1


def test_footer_shows_the_version_that_is_running(client, mock_env, monkeypatch):
    """After a `git pull` the old version keeps running until the server is restarted."""
    monkeypatch.setattr(app._config_loader, "get_version_info", lambda: "v-pulled")
    page = client.get("/").get_data(as_text=True)
    assert app.VERSION in page
    assert "v-pulled" not in page
