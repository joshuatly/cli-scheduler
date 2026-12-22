"""Creating, queueing and reading jobs, shared by the HTML pages and the JSON API."""
import os
import uuid
from datetime import datetime

from backend.command import render_command


def build_jobs(preset_name, preset_cmd, urls, cwd, no_time_limit=False):
    """Return one new job per input line. Raises UnsafeInputError before any is stored."""
    return [_build_job(preset_name, preset_cmd, url, cwd, no_time_limit) for url in urls]


def queue_jobs(ctx, jobs):
    """Store the jobs, then hand them to the worker in order."""
    ctx.storage.add_jobs(jobs)
    for job in jobs:
        ctx.runner.submit(job["id"])


def rerun(ctx, original):
    """Queue a fresh copy of a job and return it."""
    new_id = str(uuid.uuid4())
    job = {
        **original,
        "id": new_id,
        "status": "queued",
        "created_at": datetime.now().isoformat(),
        "start_time": None,
        "end_time": None,
        "exit_code": None,
        "log_file": f"{new_id}.log",
    }
    queue_jobs(ctx, [job])
    return job


def read_log(ctx, job):
    """Return the job's output so far, or "" if it hasn't started."""
    path = os.path.join(ctx.logs_dir, job["log_file"])
    if not os.path.exists(path):
        return ""
    # A program may print bytes that aren't valid text; show the rest of its output.
    with open(path, "r", errors="replace") as f:
        return f.read()


def _build_job(preset_name, preset_cmd, url, cwd, no_time_limit):
    job_id = str(uuid.uuid4())
    return {
        "id": job_id,
        "command": render_command(preset_cmd, url),
        "preset": preset_name if preset_name != "custom" else "Custom Command",
        "input_arg": url,
        "status": "queued",
        "created_at": datetime.now().isoformat(),
        "cwd": cwd,
        "log_file": f"{job_id}.log",
        "no_time_limit": no_time_limit,
    }
