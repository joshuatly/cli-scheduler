"""Creating, queueing and reading jobs, shared by the HTML pages and the JSON API."""
import os
import threading
import uuid
from datetime import datetime

from backend.command import render_command
from backend.worker import ACTIVE_STATUSES

# Held while new jobs are compared with the stored ones and then added, so that two
# requests at the same moment can't both conclude that a link is new.
_add_lock = threading.Lock()


def build_jobs(preset_name, preset_cmd, urls, cwd, no_time_limit=False):
    """Return one new job per input line. Raises UnsafeInputError before any is stored."""
    return [_build_job(preset_name, preset_cmd, url, cwd, no_time_limit) for url in urls]


def queue_jobs(ctx, jobs):
    """Store the jobs, then hand them to the worker in order.

    Duplicates are stored as "unconfirmed" and wait for JobRunner.confirm_job.
    """
    with _add_lock:
        _hold_duplicates(ctx.storage.get_all_jobs(), jobs)
        ctx.storage.add_jobs(jobs)
    for job in jobs:
        if job["status"] == "queued":
            ctx.runner.submit(job["id"])


def rerun(ctx, originals):
    """Queue a fresh copy of each job, oldest first, and return the copies."""
    originals = sorted(originals, key=lambda j: j.get("created_at") or "")
    copies = [_copy_job(original) for original in originals]
    queue_jobs(ctx, copies)
    return copies


def _copy_job(original):
    new_id = str(uuid.uuid4())
    return {
        **original,
        "id": new_id,
        "status": "queued",
        "created_at": datetime.now().isoformat(),
        "start_time": None,
        "end_time": None,
        "exit_code": None,
        "log_file": f"{new_id}.log",
        "rerun_of": original["id"],
        "duplicate_of": None,
    }


def _hold_duplicates(stored, new_jobs):
    """Mark the new jobs whose link is already queued, running or finished.

    What counts is the last job with the same input, command and folder. If it failed
    or was cancelled, the link may be queued again. Jobs without input are never held:
    a command such as a backup is meant to be repeated.
    """
    last = {}
    for job in sorted(stored, key=lambda j: j.get("created_at") or ""):
        key = _duplicate_key(job)
        if not key or job["status"] == "unconfirmed":
            continue
        # A job that is still to run matters more than a later one that was cancelled.
        if key in last and last[key]["status"] in ACTIVE_STATUSES and job["status"] not in ACTIVE_STATUSES:
            continue
        last[key] = job

    for job in new_jobs:
        key = _duplicate_key(job)
        if not key:
            continue
        previous = last.get(key)
        if previous and previous["status"] not in ("failed", "cancelled"):
            job.update(status="unconfirmed", duplicate_of=previous["id"])
        else:
            last[key] = job


def _duplicate_key(job):
    if not job.get("input_arg"):
        return None
    return job["input_arg"], job["command"], job.get("cwd")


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
        "rerun_of": None,
        "duplicate_of": None,
    }
