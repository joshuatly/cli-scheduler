# CLI Scheduler

Flask app that queues shell commands and runs them one at a time, for use on a trusted local network. `browser-extension/` is a separately released Chrome extension that calls its API. User-facing behaviour is described in `README.md`.

Hosts update with `git pull` and a manual restart, so new code has to work with the `config.json`, `jobs.json`, `jobs.db` and `stats.json` that older versions wrote.

## Commands

```bash
uv run --extra dev pytest tests/                        # all Python tests, about 20 s
uv run --extra dev pytest tests/test_jobs.py -k cancel  # some of them
cd browser-extension && npm test                        # extension tests, no install needed
```

To try the app, give it a throwaway home folder:

```bash
uv run env HOME="$(mktemp -d)" PORT=5055 python app.py
```

Without that, starting the app (or just `import app`) uses the real `~/.config/cli-scheduler` and `~/.local/cli-scheduler`: it runs the jobs queued there and marks running ones as failed. `tests/conftest.py` redirects the home folder before it imports `app`; keep that order.

CI runs the tests on Linux (Python 3.12 and 3.14) and Windows (3.12). Commands in tests need a `cmd.exe` variant or a skip; the `slow_command` fixture shows how. No linter or formatter is configured.

## Where things are

- `app.py`: wiring and startup. Routes and the worker read `STORAGE`, `LOGS_DIR` and the config functions through `backend/context.py`, which looks them up on the `app` module at each call because tests replace them there. Don't copy them into other modules.
- `backend/views.py` (HTML pages, forms, `/submit` links) and `backend/api.py` (JSON) are two entrances to the same actions. Shared logic goes in `backend/jobs.py`; a change to one usually needs the other.
- `backend/worker.py`: queue thread, cancel, time limit, hourly retention sweep.
- `backend/command.py`: escapes `{url}` for the shell.
- `storage.py`: JSON and SQLite job stores. `stats.py`: totals that outlive deleted jobs.
- `static/js/`: plain ES modules, no build step. Pages poll the API.

## Rules that are easy to break

- **Shell input:** commands run with `shell=True`. User input enters a command only through `render_command`, which handles POSIX and `cmd.exe` quoting. Don't build commands with string formatting.
- **HTML from JavaScript:** pass job and preset values through `escapeHtml` from `format.js`.
- **JSON files:** write config, jobs and stats with `jsonfile.write`, and call `jsonfile.keep_copy_of_damaged` before replacing a file that can't be parsed. This prevents a crash or a typo from wiping them.
- **Job status:** hold `_status_lock` while checking a status and then changing it, or cancel and the worker overwrite each other.
- **Stopping a job:** terminate the shell before its children, or it starts the next command in the line. Collect its exit code with `process.wait`, not psutil, or a cancelled job is stored with exit code 0.
- **Stats:** each job counts once, tracked by `processed_ids`. The retention sweep counts jobs before deleting them and forgets their ids only afterwards.
- **Times** are stored as local time without an offset. In browser code, read them with `parseIso` from `format.js`, which adds the server's offset.
- **Extension API:** installed extensions use `GET /api/presets` and `POST /api/jobs`. Keep both compatible.

## Changes that touch several files

- **New job field:** `_build_job` in `backend/jobs.py`; the `Job` definition in `backend/swagger.py`; and in `SqliteJobStore` the table, an `ALTER TABLE` for existing databases, the insert and `_row_to_dict`. Rows are read by position, so the column goes last. Older jobs won't have the field.
- **New setting:** `DEFAULT_CONFIG` in `backend/config_loader.py`, `config.example.json` and the README table. Existing configs lack the key, so read it with a default. Say in the README if it needs a restart.
- **New or changed API route:** its docstring is the Swagger documentation at `/api/docs`.
- **Dependency:** `pyproject.toml`, `requirements.txt` (for installs without uv) and `uv.lock` (`uv lock`; CI uses `--locked`).
- **Extension release:** see `browser-extension/README.md`; the tag must match the version in `manifest.json`.

## Decisions already made

These are deliberate. Raise them if relevant, but don't change them as part of other work.

- `allowed_ips` is the only access control. There is no login and no protection against requests from other websites.
- Jobs run one at a time and stop after 60 minutes by default.
- The Werkzeug debugger stays off even with `FLASK_DEBUG=1`: its console runs Python and bypasses `allowed_ips`.
- Python 3.12 is the minimum.
- `get_job` and `update_job_status` in `app.py` look unused but are kept for outside tooling.

`AUDIT.md` has the reasons and a list of open proposals. It is a record of a past audit, so don't update it for new work.

## Finishing a change

Give a bug fix a test that fails without it. Run the full Python suite, and the extension tests if you touched `browser-extension/`. The tests don't run the page scripts, so check changes in `static/js/` or `templates/` in a browser. Update the README when users would notice the change.
