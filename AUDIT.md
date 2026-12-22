# Audit report

**Result:** the scheduler had several real reliability bugs, which are now fixed. The maintainer's decisions on the open points are implemented too. I consider the branch safe to merge. Upgrading a running old server with `git pull` kept its jobs and stats, with both JSON and SQLite.

## Before you upgrade a host

- **Jobs now stop after one hour** unless "No time limit" is ticked or `job_time_limit_minutes` in `config.json` is changed. This includes jobs from the browser extension, scripts and links. Raise the limit first on hosts with longer jobs.
- **Pull while no job is running.** The old version still restarts itself on this one `git pull`. Later updates need a manual restart.
- **Python 3.12 is now the minimum.** With `run.sh` or `run.bat`, uv switches to a suitable version at the next start and downloads it if needed. An installation without uv needs a new `.venv` made with Python 3.12 or newer.

## Most valuable changes

1. **Queued jobs ran twice after every restart.** Three queued jobs led to five executions; now three. (`0126d89`)
2. **The debug console was open to the network.** An address blocked by `allowed_ips` got 403 on `/` but the Python console prompt on `/console`, protected only by its PIN. It is off now. (`b381cda`)
3. **History, stats and presets could be wiped.** After a crash during a write, or a typo in `config.json`, the next save replaced the whole file. Writes are now all-or-nothing and damaged files are kept as a copy. (`e14c0a8`)
4. **Edit ran jobs in the wrong folder.** The New Job page replaced the job's folder, and `?cwd=`, with the default. (`76417b2`)
5. **Deleting a preset with an apostrophe in its name didn't ask first.** (`a4000a7`)
6. **Cancel was unreliable.** It could be ignored while a job was starting. On a busy machine, cancelling `download; cleanup` still ran `cleanup` in 38 of 400 tries; now 0 of 400. (`8c66c13`, `60bc917`)
7. **Queueing 30 URLs with 3,000 past jobs:** 881 ms to 12 ms (JSON), 30 ms to 2.4 ms (SQLite). (`34fee65`)

Each fix has a test that failed before it. The page scripts (4, and ages across time zones) were checked in Chromium.

## Commits to look at yourself

- `b381cda`: errors now show a plain 500 page in the browser; the traceback is in the server log.
- `8c66c13` and `60bc917`: the locking between cancel requests and the worker and the order in which processes are stopped are the subtlest changes.
- `e14c0a8`: changes how every JSON file is written.
- `b512d4e`: the time limit, and a new last column in existing SQLite databases. Older versions can still use such a database (tested).
- `76417b2`: a `{url}` preset submitted without input now answers 400 instead of silently redirecting. Check this if a script of yours relies on the redirect.

## Decisions

| Point | Decision | Result |
|---|---|---|
| Block requests from other websites | No, `allowed_ips` is the guardrail | Not changed |
| Restart on every code change | Manual restart is fine | Off; `FLASK_DEBUG=1` turns it on for development (`ada38e5`) |
| Preset's working folder in autoqueue links | Yes | Used unless the link has a `cwd` (`cb3fe59`) |
| Stuck commands block the queue | Global limit of 1 hour, with a checkbox and an optional API flag to override it | `job_time_limit_minutes` and `no_time_limit` (`b512d4e`) |
| Python tests in CI | Yes | `.github/workflows/tests.yml`: Linux with Python 3.12 and 3.14, Windows with 3.12 (`88be417`) |
| Python versions | 3.12 as the minimum; no versions past their end of life | Minimum raised from 3.9 (`1580087`, `ffc0514`). Locked package versions are otherwise unchanged |

## Checks

| | Start | End |
|---|---|---|
| Python tests on Linux | 106 passed, 5 skipped | 199 passed, 5 skipped (Python 3.12 and 3.14; the timing-sensitive ones also under load) |
| Python tests on Windows | not run | 148 passed, 56 skipped (Python 3.12, in CI) |
| Original tests on the new code | | 106 passed, 5 skipped |
| Extension tests | 39 passed | 39 passed (extension unchanged) |
| mypy errors | 1 | 1 (the same one) |

Tests are skipped where they need the other system. On Windows, stopping a job with Cancel and by the time limit is tested, but not starting the real server or upgrading it. Also not verified: Firefox and Safari, a real power loss.

---

# Details

## Done, in commit order

| Commit | Change | Evidence |
|---|---|---|
| `ec192f5` | Tests use a temporary home folder | They added fake jobs to the real `stats.json`, and would have run real queued jobs |
| `0126d89` | One worker per server | `tests/test_server.py` starts the real server |
| `b381cda` | Debugger off | Same file; auto-reload and tracebacks in the log checked by hand |
| `e14c0a8` | Safe JSON writes, damaged files kept | `tests/test_json_files.py`: full disk, symlink, permissions, bind mount |
| `a2df4a4` | Tests for cancel, rerun and logs | Current behaviour recorded before refactoring |
| `36720cc` | Code duplicated in `api.py` and `views.py` moved to `backend/jobs.py` | Those tests pass unchanged |
| `637e826` | Logs with undecodable bytes are shown | Job page and log API answered 500 |
| `8c66c13` | Cancel races and exit code | Two race tests. 14 of 70 cancelled jobs were stored with exit code 0 (the commit message says 1 in 4); now none |
| `891bb63` | Stats can't fail a job; retention counts each job once | One job was counted 3 times in 3 sweeps |
| `34fee65` | Batch of jobs stored in one write | Timings above |
| `33f9735` | Malformed API requests get a 400 | `"urls": "https://…"` queued 19 one-letter jobs |
| `a4000a7` | Preset delete confirmation; `/` in preset names | Browser check and tests |
| `76417b2` | New Job page: folder kept, missing input reported, empty `cwd` means home | Browser check and tests |
| `70ff17b` | Correct ages across time zones | Server UTC, browser UTC+8: a new job showed "8h ago". Four combinations checked |
| `89d7736` | Config without `presets` works; config path logged once | Pages answered 500; two log lines per page view |
| `a81b883` | README corrected; broken entry point removed | Setup steps and test command run as written on Linux |
| `dc1c35d` | Fixes from my own review | |
| `d7ecfc7` | One of my new tests was unreliable under load | It failed in 4 of 28 runs with a busy disk. The cause was the test, not the scheduler |
| `60bc917` | Cancel stops the shell before its current command | Found by that load test. Timings above; then 52 runs without a failure |
| `ada38e5` | No restart on code changes; footer shows the version that is running | `tests/test_server.py` in both modes. The API's text output is unchanged |
| `cb3fe59` | Autoqueue uses the preset's working folder | Test |
| `2dc5582` | Cancel button hidden once a job is over | It stayed visible and led to an error. Checked in Chromium |
| `b512d4e` | Time limit | `tests/test_time_limit.py`, 26 runs under load; Chromium with JSON and SQLite; Ctrl+C with a job running still stops the server at once |
| `88be417`, `cbdb0c3` | CI for the Python tests | The same steps run from a clean clone; that found a mistake in a new test |
| `b3f85e6` | Tests cover Windows better | The first Windows run failed on an older test that expected Linux quoting; the app was right |
| `1580087`, `ffc0514` | Python 3.12 or newer | A folder set up with Python 3.9 moved to 3.12 by itself |

## Smaller proposals

- **Time limit per preset:** would suit presets for long downloads, above all from the browser extension, which cannot tick the checkbox.
- **No keyboard input for commands:** one that asks a question would then fail at once instead of waiting for the time limit.
- **Live log:** the job page downloads the complete log every 2 seconds. Worth an offset parameter if you have logs of many MB. Not measured.
- **Stats page:** Chart.js comes from a CDN, so the page fails without internet access. Ship the file with the app.
- **`run.bat`:** should change to its own folder first, for use with Task Scheduler. I couldn't test it.
- **Simultaneous preset edits:** two saves at the same moment can lose one. Unlikely with one user.
- **Preset API:** a name or command that isn't text still causes a 500.

## Deliberately not changed

- **`run.sh`:** the README used to ask for `chmod +x run.sh`, which leaves a local change on every host. Any upstream edit to the file makes `git pull` abort there (tested).
- **`get_job` and `update_job_status` in `app.py`:** unused here, but documented as kept for outside tooling.
- **Style findings from linters:** the repo has no linter configuration.

## Looked at and fine

- Shell escaping of `{url}`, HTML escaping in the page scripts, SQL parameters.
- The browser extension.
- Dependencies: no known advisories. The only one was in a pytest version for Python 3.9, which is gone.
- Secrets: none in the files or the git history.
- Speed: pages take about 2.5 ms, a dashboard refresh with 3,000 jobs about 10 ms, startup about 0.2 s.
