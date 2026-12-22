import os
import platform
import queue
import subprocess
import threading
import time
from datetime import datetime, timedelta

import psutil

from backend.config_loader import time_limit_minutes

ACTIVE_STATUSES = ("queued", "running")


class JobRunner:
    """Background worker that consumes a job queue and runs shell commands.

    Reads `storage`, `logs_dir`, and `base_dir` from the supplied context at
    each call so tests can swap storage/path values at runtime.
    """

    def __init__(self, ctx):
        self.ctx = ctx
        self.job_queue = queue.Queue()
        self._process_lock = threading.Lock()
        self._running = {}  # job_id -> Popen
        # Held while a status is checked and then changed, so that a cancel request
        # and the worker can't overwrite each other's update.
        self._status_lock = threading.Lock()
        self._thread = None

    def submit(self, job_id):
        self.job_queue.put(job_id)

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def init_from_storage(self):
        """Re-queue 'queued' jobs and mark stale 'running' jobs as failed."""
        for job in self.ctx.storage.get_all_jobs():
            if job["status"] == "queued":
                print(f"Re-queueing job {job['id']}")
                self.job_queue.put(job["id"])
            elif job["status"] == "running":
                print(f"Marking interrupted job {job['id']} as failed")
                self._update_status(job["id"], "failed", -1)
                log_path = os.path.join(self.ctx.logs_dir, job["log_file"])
                if os.path.exists(log_path):
                    with open(log_path, "a") as f:
                        f.write("\n\n[System] Job interrupted by server restart.")

    def cancel_job(self, job_id):
        """Mark a job that isn't over as cancelled and stop it if it has started.

        Returns the updated job, or None if there was nothing left to cancel.
        """
        with self._status_lock:
            job = self.ctx.storage.get_job(job_id)
            if not job or job.get("status") not in (*ACTIVE_STATUSES, "unconfirmed"):
                return None
            self.ctx.storage.update_job(
                job_id, {"status": "cancelled", "end_time": datetime.now().isoformat()}
            )
        if job["status"] != "running":
            self._record_stats(job_id)  # the worker skips this job, so it won't
        self._stop_process(job_id)
        return self.ctx.storage.get_job(job_id)

    def confirm_job(self, job_id):
        """Queue a job that was held as a duplicate.

        Returns the updated job, or None if it wasn't waiting for confirmation.
        """
        with self._status_lock:
            job = self.ctx.storage.get_job(job_id)
            if not job or job.get("status") != "unconfirmed":
                return None
            # It enters the queue now; the wait for an answer isn't time in the queue.
            updates = {"status": "queued", "created_at": datetime.now().isoformat()}
            self.ctx.storage.update_job(job_id, updates)
        self.submit(job_id)
        return {**job, **updates}

    def _stop_process(self, job_id):
        """Terminate a running job's process tree. Safe to call when not running."""
        with self._process_lock:
            process = self._running.get(job_id)
        if not process:
            return
        try:
            parent = psutil.Process(process.pid)
            children = parent.children(recursive=True)
            # The shell first: once its current command ends, it would start the next one.
            for p in [parent] + children:
                try:
                    p.terminate()
                except psutil.NoSuchProcess:
                    pass
            _, alive = psutil.wait_procs(children, timeout=3)
            for p in alive:
                try:
                    p.kill()
                except psutil.NoSuchProcess:
                    pass
            # Not via psutil: if it collects the shell's exit status before the
            # worker does, Popen reports the cancelled job as exit code 0.
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
        except psutil.NoSuchProcess:
            pass
        except Exception as e:
            print(f"Error killing job {job_id}: {e}")

    def _time_out(self, job_id, process, timed_out):
        """Stop a job that reached the time limit. Runs in the job's timer thread."""
        if process.poll() is None:
            timed_out.set()
            self._stop_process(job_id)

    def _update_status(self, job_id, status, exit_code=None):
        updates = {"status": status}
        if exit_code is not None:
            updates["exit_code"] = exit_code
        if status == "running":
            updates["start_time"] = datetime.now().isoformat()
        elif status in ("finished", "failed"):
            updates["end_time"] = datetime.now().isoformat()
        self.ctx.storage.update_job(job_id, updates)

    def _record_stats(self, job_id):
        """Count a job that is over. A problem with the stats must not affect the job."""
        try:
            job = self.ctx.storage.get_job(job_id)
            if job and self.ctx.stats:
                self.ctx.stats.record_job(job)
        except Exception as e:
            print(f"Could not record stats for job {job_id}: {e}")

    def _is_cancelled(self, job_id):
        job = self.ctx.storage.get_job(job_id)
        return bool(job) and job.get("status") == "cancelled"

    def _run(self):
        while True:
            try:
                job_id = self.job_queue.get()
                if job_id is None:
                    break

                with self._status_lock:
                    job = self.ctx.storage.get_job(job_id)
                    active = job and job["status"] in ACTIVE_STATUSES
                    if active:
                        self._update_status(job_id, "running")
                if active:
                    self._execute(job)
                self.job_queue.task_done()
            except Exception as e:
                print(f"Worker thread error: {e}")
                time.sleep(1)

    def _execute(self, job):
        job_id = job["id"]
        log_path = os.path.join(self.ctx.logs_dir, f"{job_id}.log")
        try:
            with open(log_path, "w") as log_file:
                env = os.environ.copy()
                env.pop("VIRTUAL_ENV", None)
                env.setdefault("HOSTNAME", platform.node())

                limit = None
                if not job.get("no_time_limit"):
                    limit = time_limit_minutes(self.ctx.load_config())

                process = subprocess.Popen(
                    job["command"],
                    shell=True,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    cwd=job.get("cwd", self.ctx.base_dir),
                    env=env,
                )
                with self._process_lock:
                    self._running[job_id] = process
                if self._is_cancelled(job_id):
                    # The request came before there was a process for it to stop.
                    self._stop_process(job_id)

                timed_out = threading.Event()
                timer = None
                if limit:
                    timer = threading.Timer(
                        min(limit * 60, threading.TIMEOUT_MAX),
                        self._time_out, (job_id, process, timed_out),
                    )
                    timer.start()

                process.wait()
                if timer:
                    timer.cancel()

                final = "finished" if process.returncode == 0 else "failed"
                with self._status_lock:
                    if self._is_cancelled(job_id):
                        final = "cancelled"
                    elif timed_out.is_set():
                        final = "failed"
                        log_file.write(
                            f"\n\n[System] Stopped: the job reached the time limit of {limit:g} min. "
                            'To let it finish, click Edit and tick "No time limit".'
                        )
                        log_file.flush()
                    self._update_status(job_id, final, process.returncode)
                self._record_stats(job_id)
        except Exception as e:
            with open(log_path, "a") as log_file:
                log_file.write(f"\n\nSystem Error: {str(e)}\n")
            self._update_status(job_id, "failed", -1)
            self._record_stats(job_id)
        finally:
            with self._process_lock:
                self._running.pop(job_id, None)


class RetentionSweeper:
    """Background thread that periodically prunes old job records and their log files.

    Only jobs that are over (finished/failed/cancelled), and duplicates that nobody
    confirmed, are eligible for deletion. The latter never ran, so stats ignore them.
    Reads config on each sweep so changes take effect without restart.
    """

    def __init__(self, ctx, interval_seconds=3600):
        self.ctx = ctx
        self.interval = interval_seconds
        self._thread = None

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        while True:
            time.sleep(self.interval)
            try:
                self._sweep()
            except Exception as e:
                print(f"Retention sweep error: {e}")

    def _sweep(self):
        config = self.ctx.load_config()
        max_jobs = config.get("retention_max_jobs")
        max_age_days = config.get("retention_max_age_days")

        if not max_jobs and not max_age_days:
            return

        all_jobs = self.ctx.storage.get_all_jobs()
        deletable = [j for j in all_jobs
                    if j["status"] in ("finished", "failed", "cancelled", "unconfirmed")]

        to_delete = set()

        if max_age_days:
            cutoff = datetime.now() - timedelta(days=max_age_days)
            for job in deletable:
                try:
                    if datetime.fromisoformat(job["created_at"]) < cutoff:
                        to_delete.add(job["id"])
                except (ValueError, TypeError):
                    pass

        if max_jobs:
            remaining = [j for j in deletable if j["id"] not in to_delete]
            remaining.sort(key=lambda j: j.get("created_at", ""), reverse=True)
            if len(remaining) > max_jobs:
                to_delete.update(j["id"] for j in remaining[max_jobs:])

        if not to_delete:
            return

        jobs_to_delete = [j for j in deletable if j["id"] in to_delete]

        # Count any untracked jobs before deletion so history survives the sweep, but
        # forget their ids only afterwards: if deleting fails, the next sweep sees the
        # same jobs again and must not count them twice.
        stats = getattr(self.ctx, "stats", None)
        if stats:
            stats.rebuild_from_jobs(jobs_to_delete)

        for job in jobs_to_delete:
            if job.get("log_file"):
                try:
                    os.remove(os.path.join(self.ctx.logs_dir, job["log_file"]))
                except FileNotFoundError:
                    pass
                except OSError as e:
                    print(f"Retention sweep: could not remove log: {e}")

        self.ctx.storage.delete_jobs(list(to_delete))
        if stats:
            stats.record_sweep(jobs_to_delete)
        print(f"Retention sweep: deleted {len(to_delete)} jobs")
