"""Ordering and filtering of jobs, shared by the dashboard list and job pages."""


def list_jobs(storage, status=None):
    """Return jobs newest first, optionally limited to one status."""
    jobs = storage.get_all_jobs()
    jobs.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    if status:
        jobs = [j for j in jobs if j.get("status") == status]
    return jobs


def neighbours(storage, job_id, status=None):
    """Return the ids either side of a job in dashboard order: (prev, next).

    The job itself keeps its place even when it no longer matches ``status``,
    e.g. it was opened from the "running" list and has since finished.
    """
    ids = [
        j["id"]
        for j in list_jobs(storage)
        if not status or j.get("status") == status or j["id"] == job_id
    ]
    if job_id not in ids:
        return None, None
    i = ids.index(job_id)
    return (ids[i - 1] if i > 0 else None, ids[i + 1] if i + 1 < len(ids) else None)
