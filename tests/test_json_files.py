"""jobs.json, stats.json and config.json must survive crashes, typos and full disks."""
import errno
import glob
import json
import os
import re

import pytest

import app
import jsonfile
from stats import StatsTracker
from storage import JsonJobStore

JOB = {"id": "new", "command": "true", "status": "queued"}
posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX file semantics")


def _backups(path):
    return glob.glob(f"{path}.corrupt-*")


# --- A damaged file is kept, not overwritten ---

@pytest.mark.parametrize("damaged", ['[{"id": "old", "comm', '{"id": "old"}', "SQLite format 3\x00"])
def test_damaged_jobs_file_is_kept(tmp_path, damaged):
    path = tmp_path / "jobs.json"
    path.write_text(damaged)
    store = JsonJobStore(str(path))
    assert store.get_all_jobs() == []

    store.add_job(dict(JOB))

    assert [j["id"] for j in store.get_all_jobs()] == ["new"]
    (backup,) = _backups(path)
    assert open(backup).read() == damaged


def test_empty_jobs_file_needs_no_backup(tmp_path):
    path = tmp_path / "jobs.json"
    path.write_text("")
    JsonJobStore(str(path)).add_job(dict(JOB))
    assert _backups(path) == []


def test_damaged_stats_file_is_kept(tmp_path):
    path = tmp_path / "stats.json"
    path.write_text('{"all_time": {"total": 4')
    StatsTracker(str(path)).record_job({"id": "a", "status": "finished"})
    assert json.loads(path.read_text())["all_time"]["total"] == 1
    assert len(_backups(path)) == 1


def test_config_with_a_typo_is_kept_when_a_preset_is_added(client, mock_env, capsys):
    typo = '{"presets": [{"name": "Mine", "command": "echo"}],\n}'
    with open(mock_env["config"], "w") as f:
        f.write(typo)

    rv = client.post("/presets/add", data={"name": "N", "command": "x"})

    assert rv.status_code == 302
    (backup,) = _backups(mock_env["config"])
    assert open(backup).read() == typo
    # The message says where the typo is; which line that is depends on the Python version.
    assert re.search(r"Cannot read config .*line \d+ column \d+", capsys.readouterr().out)


# --- Writes replace the file in one step ---

def test_failed_write_leaves_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "jobs.json"
    store = JsonJobStore(str(path))
    store.add_job({**JOB, "id": "old"})

    def disk_full(fd):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(jsonfile.os, "fsync", disk_full)
    with pytest.raises(OSError):
        store.add_job(dict(JOB))

    assert [j["id"] for j in store.get_all_jobs()] == ["old"]
    assert os.listdir(tmp_path) == ["jobs.json"]  # no temporary file left behind


@posix_only
def test_write_keeps_symlink_and_permissions(tmp_path):
    real = tmp_path / "dotfiles.json"
    real.write_text("{}")
    real.chmod(0o600)
    link = tmp_path / "config.json"
    link.symlink_to(real)

    app._config_loader.save_config(str(link), {"presets": []})

    assert link.is_symlink()
    assert json.loads(real.read_text()) == {"presets": []}
    assert real.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("code", [errno.EACCES, errno.EBUSY])
def test_falls_back_to_writing_in_place(tmp_path, monkeypatch, code):
    """E.g. a bind-mounted file, a read-only folder, or a file open elsewhere on Windows."""
    path = tmp_path / "x.json"
    path.write_text("{}")

    def refuse(src, dst):
        raise OSError(code, "refused")

    monkeypatch.setattr(jsonfile.os, "replace", refuse)
    jsonfile.write(str(path), {"a": 1}, indent=2)

    assert json.loads(path.read_text()) == {"a": 1}
    assert os.listdir(tmp_path) == ["x.json"]
