# CLI Scheduler

A lightweight, web-based task scheduler for running CLI commands and presets. Built with Flask.

## Features

*   **Web Dashboard**: View job status (Queued, Running, Finished, Failed) and logs in real-time.
*   **Presets**: Create and manage reusable command templates (e.g., `yt-dlp {url}`).
*   **Custom Commands**: Run arbitrary shell commands directly from the UI.
*   **Concurrency**: Jobs run sequentially in a background thread to prevent system overload.
*   **Persistence**: Jobs are saved to JSON files (`jobs.json`) by default, with optional SQLite support.
*   **Security**: Restricts access to local network (IP allowlist) by default.
*   **Cross-Platform**: Works on Windows and Linux.

## Installation

1.  **Clone the repository** (or download the files).
2.  **Install [uv](https://docs.astral.sh/uv/getting-started/installation/)**. It installs the dependencies, and Python if needed, on the first run.
3.  **Run the application**:
    ```bash
    # Linux
    bash run.sh

    # Windows (or double-click run.bat)
    .\run.bat
    ```

The application starts at `http://localhost:5000`. Set the `PORT` environment variable to use another port.

### Without uv

With Python 3.12 or newer:

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt    # Windows: .venv\Scripts\pip
.venv/bin/python app.py                      # Windows: .venv\Scripts\python
```

### Updating

Run `git pull`, then restart the application. The version at the bottom of every page is the one that is running.

Restart while no job is running: a job that is running at that moment is marked as failed, and its command may carry on in the background. Queued jobs start again after the restart.

## Usage

### 1. Dashboard
The home page shows a list of all jobs.
*   **Status**: Color-coded badges.
*   **Logs**: Click "View" to see the full output of any job.
*   **Rerun failed jobs**: Click "Rerun" below "View", or tick several failed jobs and click "Rerun selected". The selection is kept when you turn pages. A failed job that was rerun links to the new job and shows its status; the new job is marked as a rerun.
*   **Duplicates**: See [Duplicate links](#duplicate-links).
*   **Auto-Refresh**: The dashboard updates every 3 seconds while a job on the page is queued or running, otherwise every 6 seconds.
*   **Keyboard**: `←` / `→` go to the previous / next page. On a job page they open the previous (newer) / next (older) job, staying within the status filter you opened it from.

### 2. Submit Jobs
Click "New Job" or "Submit Job".
*   **Select Preset**: Choose a pre-configured command.
*   **Input**: Enter arguments (e.g., URLs), one per line. The `{url}` placeholder in the preset will be replaced by each line.
*   **Custom Command**: Select "Custom Command" to type a full shell command (e.g., `ping 8.8.8.8`).
*   **No time limit**: Jobs are stopped after one hour, so that a stuck command cannot hold up the queue forever. Tick this for jobs that need longer. See [Time limit](#time-limit).

#### Duplicate links

If a link was already submitted with the same command and working directory, the new job is not queued. It is listed as **Unconfirmed**, with a link to the earlier job, and runs only after you click "Confirm". "Cancel" discards it. This applies however the job was submitted: form, link, API, browser extension or "Rerun".

*   If the last run of the link failed or was cancelled, it is queued without asking.
*   Jobs without input, such as a backup command, are never held.
*   Only jobs still in the list are compared. Once an old job is removed (see `retention_max_jobs` and `retention_max_age_days`), its link counts as new. Unconfirmed jobs are removed under the same settings.

### 3. Manage Presets
Click "Presets" in the navigation bar.
*   **Add**: Create new command templates.
*   **Edit/Delete**: Manage existing presets.

### Input escaping

The value substituted for `{url}` is escaped for the shell before the command runs, so input such as `$(...)`, backticks or `; rm ...` is passed to the program as plain text. Presets can use `{url}`, `"{url}"` or `'{url}'`; each is escaped for its own quoting. On Windows, input containing a double quote or a line break is rejected with a 400 error, because `cmd.exe` cannot escape it safely. Custom commands are run as typed.

### 4. URL-Driven Job Submission

The `/submit` route supports query parameters for automation, bookmarks, and external integrations.

#### Form Pre-fill

Open the New Job form with fields pre-populated:

```
/submit?preset=<preset_name>&urls=<url1>%0A<url2>&cwd=<path>
```

| Parameter | Description |
|-----------|-------------|
| `preset` | Name of the preset to select (must match exactly) |
| `urls` | Input arguments, newline-separated (`%0A` URL-encoded) |
| `cwd` | Working directory to pre-fill |
| `no_time_limit` | `1` ticks "No time limit" |

**Example:**
```
http://localhost:5000/submit?preset=yt-dlp+Audio&urls=https%3A//example.com&cwd=%2Fhome%2Fuser
```

The form opens pre-filled but the user still reviews and submits manually.

#### Auto-queue (Headless Submission)

Add `autoqueue=1` to bypass the form entirely — jobs are created and queued immediately ([duplicates](#duplicate-links) wait for confirmation), then the browser redirects to the dashboard.

```
/submit?autoqueue=1&preset=<preset_name>&urls=<url1>%0A<url2>&cwd=<path>
```

| Parameter | Required | Description |
|-----------|----------|-------------|
| `autoqueue` | Yes | Must be `1` to trigger auto-queue |
| `preset` | Yes | Name of an existing preset |
| `urls` | If the preset uses `{url}` | Newline-separated input args; one job created per line |
| `cwd` | No | Working directory; defaults to the preset's own, or the home directory if it has none |
| `no_time_limit` | No | `1` lets the jobs run longer than the time limit |

**Example:**
```
http://localhost:5000/submit?autoqueue=1&preset=yt-dlp+Audio&urls=https%3A//example.com
```

If `urls` contains multiple lines, one job is queued per line. If `urls` is omitted and the preset command contains no `{url}` placeholder, a single job is queued with no input argument.

#### Retry / Edit a Past Job

From any job detail page, click **Edit** to open the New Job form pre-filled with that job's original preset, working directory, input arguments and "No time limit" choice:

```
/submit?retry_job_id=<job_id>
```

### 5. JSON API

Jobs, presets and statistics are also available through a JSON API. It queues jobs from presets only, not custom commands. Interactive documentation is at `/api/docs`.

```bash
curl -X POST http://localhost:5000/api/jobs -H 'Content-Type: application/json' \
  -d '{"preset": "Echo Test", "urls": ["https://example.com"]}'
```

`cwd` and `"no_time_limit": true` are optional. Without them, a job runs in the preset's working directory and is subject to the time limit.

A job in the response with `"status": "unconfirmed"` is a [duplicate](#duplicate-links) and has not been queued. To run it, send `POST /api/jobs/<id>/confirm`. `POST /api/jobs/rerun` with `{"ids": [...]}` reruns several jobs.

### 6. Chrome Extension

`browser-extension/` contains a Chrome extension that adds **Send link / Send page to CLI Scheduler** to the right-click menu, with presets chosen by domain. See [browser-extension/README.md](browser-extension/README.md) for install and release steps.

## Configuration

The application stores configuration and data in standard system locations:

### Windows
*   **Config**: `%APPDATA%\cli-scheduler\config.json`
*   **Data**: `%LOCALAPPDATA%\cli-scheduler\`
*   **Logs**: `%LOCALAPPDATA%\cli-scheduler\logs\`

### Linux / Other
*   **Config**: `~/.config/cli-scheduler/config.json`
*   **Data**: `~/.local/cli-scheduler/`
*   **Logs**: `~/.local/cli-scheduler/logs/`

### Settings

`config.json` is created on the first start. See [config.example.json](config.example.json) for a complete example. Settings marked with * are read at startup, so restart the application after changing them.

| Key | Default | Meaning |
|-----|---------|---------|
| `presets` | two examples | Command presets, normally edited on the Presets page |
| `allowed_ips` * | `["127.0.0.1", "192.168.*"]` | Client addresses that may connect; a trailing `*` matches any ending |
| `storage_type` * | `"json"` | `"json"` or `"sqlite"` |
| `db_path` * | `jobs.json` / `jobs.db` in the data folder | Job history file. Use a different file for each `storage_type` |
| `log_dir` * | `logs` in the data folder | Folder for job output |
| `retention_max_jobs` | no limit | Keep only this many finished, failed, cancelled or unconfirmed jobs |
| `retention_max_age_days` | no limit | Delete finished, failed, cancelled or unconfirmed jobs older than this |
| `job_time_limit_minutes` | `60` | Stop jobs that run longer than this; `null` or `0` for no limit. See below |
| `footer_text` | empty | Text at the bottom of every page |

Old jobs and their logs are removed once an hour. Their numbers stay in the statistics.

### Time limit

A job that runs longer than `job_time_limit_minutes` is stopped and marked as failed, its log says why, and the next job starts. Waiting in the queue does not count. The limit also applies if the setting is missing, as in a `config.json` from an older version. A changed value applies to jobs that start afterwards.

To let single jobs run longer, use "No time limit" on the New Job page, or `no_time_limit` in a link or API request. The browser extension has no such option, so raise the limit if you use it for long downloads.

Like Cancel, the limit can only stop a command started with `sudo` if the scheduler itself runs as root.

### Files
*   `jobs.json` / `jobs.db`: Job history (depending on `storage_type`).
*   `stats.json`: Totals for the Stats page.
*   `logs/`: The output of each job.
*   `*.corrupt-<time>`: A copy of a JSON file that could not be read, e.g. because of a typo in `config.json`, made before it was overwritten.

## Development

*   **Backend**: Flask (`app.py`). Set the `FLASK_DEBUG=1` environment variable to have the server restart itself whenever the code changes.
*   **Frontend**: HTML/CSS (`templates/`, `static/`)
*   **Tests**: Run `uv run --extra dev pytest tests/`. They use a temporary home folder, so an installed scheduler is not affected.

## License
Open Source.
