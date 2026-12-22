import json

import app


def _use_presets(mock_env, *presets):
    with open(mock_env["config"], "w") as f:
        json.dump({"presets": list(presets)}, f)


def test_preset_name_with_a_slash(client, mock_env):
    _use_presets(mock_env, {"name": "1080p/720p", "command": "old"})
    page = client.get("/presets").get_data(as_text=True)
    assert 'href="/presets/edit/1080p/720p"' in page
    assert client.get("/presets/edit/1080p%2F720p").status_code == 200
    assert client.put("/api/presets/1080p%2F720p", json={"command": "new"}).status_code == 200
    assert app.load_config()["presets"][0]["command"] == "new"
    assert client.delete("/api/presets/1080p%2F720p").status_code == 200
    assert app.load_config()["presets"] == []


def test_delete_confirmation_is_valid_javascript_for_any_name(client, mock_env):
    """With a quote in the name the handler was broken, so Delete didn't ask."""
    name = "Josh's \"best\" <b>"
    _use_presets(mock_env, {"name": name, "command": "x"})
    page = client.get("/presets").get_data(as_text=True)
    handler = page.split("onsubmit='", 1)[1].split("'", 1)[0]  # no raw ' < > & inside
    assert handler.startswith("return confirm(") and handler.endswith(");")
    assert json.loads(handler[len("return confirm("):-len(");")]) == f"Delete preset {name}?"
