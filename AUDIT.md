# Audit report

**Result:** the scheduler had several real reliability bugs, now fixed on `claude/audit-improvements` (from `977876f`, not pushed). I consider the branch safe to merge. Upgrading a running old server with `git pull` kept its jobs and stats, with both JSON and SQLite. Pull while no job is running (see decision 2). Windows is not tested.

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
- `76417b2`: a `{url}` preset submitted without input now answers 400 instead of silently redirecting. Check this if a script of yours relies on the redirect.

## Decisions for you

1. **Block requests from other websites. Recommended, most important.** The scheduler accepts a form sent by any other website, so a page opened on an allowed computer could run any command. I confirmed this with a simulated request from another site, not in a browser. Reject changes whose `Origin` is another site, but allow the extension. I left it because it changes who may do what, and could affect a reverse proxy.
2. **Turn off restart-on-code-change by default. Recommended if a service manager runs it.** A `git pull` during a job marks it failed while its command keeps running next to the following job. Updates would then need a manual restart.
3. **Use the preset's working folder in autoqueue links. Recommended.** The JSON API does; autoqueue uses the home folder, as documented.
4. **Stop one stuck command from blocking the queue. Recommended.** Commands can wait forever for keyboard input and there is no time limit. Start by giving them no input; add an optional limit later.
5. **Run the Python tests in CI. Recommended.** Only the extension has CI today.

## Checks

| | Start | End |
|---|---|---|
| Python tests | 106 passed, 5 skipped | 163 passed, 5 skipped (Python 3.13 and 3.9, also under load) |
| Original tests on the new code | | 106 passed, 5 skipped |
| Extension tests | 39 passed | 39 passed (extension unchanged) |
| mypy / pyright errors | 1 / 10 | 1 / 10 (the same ones) |

Not verified: Windows (the 5 skipped tests need it), Firefox and Safari, a real power loss.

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

## Smaller proposals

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
- Dependencies: no known advisories, except pytest 8.4.2, which is only used for tests on Python 3.9.
- Secrets: none in the files or the git history.
- Speed: pages take about 2.5 ms, a dashboard refresh with 3,000 jobs about 10 ms, startup about 0.2 s.
