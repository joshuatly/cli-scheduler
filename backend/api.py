"""JSON API blueprint.

All state-changing endpoints return JSON so the frontend can update in place
without full page reloads.
"""
import os

from backend import job_list, jobs
from backend.command import UnsafeInputError
from flask import Blueprint, current_app, jsonify, request


bp = Blueprint("api", __name__, url_prefix="/api")


def _ctx():
    """Grab runtime objects attached to the Flask app at startup."""
    return current_app.extensions["cli_scheduler"]


def _json_object():
    """The request's JSON object, or {} if the body is missing or something else."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


# --- Jobs ---

@bp.route("/jobs", methods=["GET"])
def list_jobs():
    """List jobs with optional status filter and pagination.
    ---
    tags: [Jobs]
    parameters:
      - name: page
        in: query
        type: integer
        default: 1
      - name: per_page
        in: query
        type: integer
        default: 20
      - name: status
        in: query
        type: string
        enum: [queued, running, finished, failed, cancelled, unconfirmed]
    responses:
      200:
        description: Paginated job list
        schema:
          type: object
          properties:
            jobs:
              type: array
              description: >
                Each job also has latest_rerun, the id and status of its newest rerun, or null
              items: {$ref: '#/definitions/Job'}
            page: {type: integer}
            per_page: {type: integer}
            total: {type: integer}
            total_pages: {type: integer}
    """
    ctx = _ctx()
    page = max(1, request.args.get("page", 1, type=int))
    per_page = max(1, request.args.get("per_page", 20, type=int))
    status_filter = request.args.get("status")

    matching = job_list.list_jobs(ctx.storage, status_filter)

    total = len(matching)
    total_pages = max(1, (total + per_page - 1) // per_page)
    start = (page - 1) * per_page
    return jsonify(
        {
            "jobs": matching[start : start + per_page],
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
        }
    )


@bp.route("/jobs", methods=["POST"])
def submit_jobs():
    """Submit one or more jobs using a saved preset.
    A job is created with status "unconfirmed", and does not run until it is confirmed,
    if the last job with the same input, command and folder is queued, running or finished.
    ---
    tags: [Jobs]
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required: [preset]
          properties:
            preset: {type: string}
            urls:
              type: array
              items: {type: string}
            cwd: {type: string}
            no_time_limit:
              type: boolean
              default: false
              description: Let the jobs run longer than job_time_limit_minutes in config.json
    responses:
      201:
        description: Jobs created
        schema:
          type: object
          properties:
            jobs:
              type: array
              items: {$ref: '#/definitions/Job'}
      400:
        description: Bad request
        schema: {$ref: '#/definitions/Error'}
    """
    ctx = _ctx()
    data = _json_object()
    preset_name = data.get("preset")
    urls = data.get("urls") or []
    no_time_limit = data.get("no_time_limit")
    if no_time_limit is None:
        no_time_limit = False

    if not preset_name:
        return jsonify({"error": "Missing 'preset' field"}), 400
    if not isinstance(urls, list) or not all(isinstance(url, str) for url in urls):
        return jsonify({"error": "'urls' must be a list of strings"}), 400
    if not isinstance(no_time_limit, bool):
        return jsonify({"error": "'no_time_limit' must be true or false"}), 400

    cfg = ctx.load_config()
    matched = next((p for p in cfg["presets"] if p["name"] == preset_name), None)
    if not matched:
        return jsonify({"error": f"Preset '{preset_name}' not found"}), 400

    preset_cmd = matched["command"]
    cwd = data.get("cwd") or matched.get("cwd") or os.path.expanduser("~")

    if not urls and "{url}" not in preset_cmd:
        urls = [""]
    if not urls:
        return jsonify({"error": "No URLs provided for a preset that requires {url}"}), 400

    try:
        new_jobs = jobs.build_jobs(preset_name, preset_cmd, urls, cwd, no_time_limit)
    except UnsafeInputError as e:
        return jsonify({"error": str(e)}), 400
    jobs.queue_jobs(ctx, new_jobs)
    return jsonify({"jobs": new_jobs}), 201


@bp.route("/jobs/<job_id>", methods=["GET"])
def get_job(job_id):
    """Get a single job.
    ---
    tags: [Jobs]
    parameters:
      - {name: job_id, in: path, type: string, required: true}
    responses:
      200:
        description: Job
        schema: {$ref: '#/definitions/Job'}
      404:
        description: Not found
        schema: {$ref: '#/definitions/Error'}
    """
    ctx = _ctx()
    job = ctx.storage.get_job(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(job)


@bp.route("/jobs/<job_id>/cancel", methods=["POST"])
def cancel_job(job_id):
    """Cancel a queued, running or unconfirmed job.
    ---
    tags: [Jobs]
    parameters:
      - {name: job_id, in: path, type: string, required: true}
    responses:
      200:
        description: Cancelled
        schema: {$ref: '#/definitions/Job'}
      400:
        description: Job already finished
        schema: {$ref: '#/definitions/Error'}
      404:
        description: Not found
        schema: {$ref: '#/definitions/Error'}
    """
    ctx = _ctx()
    if not ctx.storage.get_job(job_id):
        return jsonify({"error": "Job not found"}), 404

    job = ctx.runner.cancel_job(job_id)
    if not job:
        return jsonify({"error": "Job already finished"}), 400
    return jsonify(job)


@bp.route("/jobs/<job_id>/rerun", methods=["POST"])
def rerun_job(job_id):
    """Create a new copy of a job and queue it.
    The copy is "unconfirmed" if the same input has since been queued or has finished.
    ---
    tags: [Jobs]
    parameters:
      - {name: job_id, in: path, type: string, required: true}
    responses:
      201:
        description: New job
        schema: {$ref: '#/definitions/Job'}
      404:
        description: Not found
        schema: {$ref: '#/definitions/Error'}
    """
    ctx = _ctx()
    original = ctx.storage.get_job(job_id)
    if not original:
        return jsonify({"error": "Job not found"}), 404

    return jsonify(jobs.rerun(ctx, [original])[0]), 201


@bp.route("/jobs/rerun", methods=["POST"])
def rerun_jobs():
    """Create new copies of several jobs and queue them, oldest first.
    Ids that no longer exist are skipped. Copies can be "unconfirmed", as with a single rerun.
    ---
    tags: [Jobs]
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required: [ids]
          properties:
            ids:
              type: array
              items: {type: string}
    responses:
      201:
        description: New jobs
        schema:
          type: object
          properties:
            jobs:
              type: array
              items: {$ref: '#/definitions/Job'}
      400:
        description: Bad request
        schema: {$ref: '#/definitions/Error'}
      404:
        description: None of the jobs exist
        schema: {$ref: '#/definitions/Error'}
    """
    ctx = _ctx()
    ids = _json_object().get("ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        return jsonify({"error": "'ids' must be a list of job ids"}), 400

    wanted = set(ids)
    originals = [j for j in ctx.storage.get_all_jobs() if j["id"] in wanted]
    if not originals:
        return jsonify({"error": "Jobs not found"}), 404
    return jsonify({"jobs": jobs.rerun(ctx, originals)}), 201


@bp.route("/jobs/<job_id>/confirm", methods=["POST"])
def confirm_job(job_id):
    """Queue a job that was held as a duplicate.
    ---
    tags: [Jobs]
    parameters:
      - {name: job_id, in: path, type: string, required: true}
    responses:
      200:
        description: Queued
        schema: {$ref: '#/definitions/Job'}
      400:
        description: Job is not waiting for confirmation
        schema: {$ref: '#/definitions/Error'}
      404:
        description: Not found
        schema: {$ref: '#/definitions/Error'}
    """
    ctx = _ctx()
    if not ctx.storage.get_job(job_id):
        return jsonify({"error": "Job not found"}), 404

    job = ctx.runner.confirm_job(job_id)
    if not job:
        return jsonify({"error": "Job is not waiting for confirmation"}), 400
    return jsonify(job)


@bp.route("/jobs/<job_id>/log", methods=["GET"])
def job_log(job_id):
    """Get a job's log output.
    ---
    tags: [Jobs]
    parameters:
      - {name: job_id, in: path, type: string, required: true}
    responses:
      200:
        description: Log content
        schema:
          type: object
          properties:
            content: {type: string}
      404:
        description: Not found
        schema: {$ref: '#/definitions/Error'}
    """
    ctx = _ctx()
    job = ctx.storage.get_job(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404

    return jsonify({"content": jobs.read_log(ctx, job)})


# --- Presets ---

@bp.route("/presets", methods=["GET"])
def list_presets():
    """List all presets.
    ---
    tags: [Presets]
    responses:
      200:
        description: Presets
        schema:
          type: object
          properties:
            presets:
              type: array
              items: {$ref: '#/definitions/Preset'}
    """
    return jsonify({"presets": _ctx().load_config()["presets"]})


@bp.route("/presets", methods=["POST"])
def create_preset():
    """Create a preset.
    ---
    tags: [Presets]
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required: [name, command]
          properties:
            name: {type: string}
            command: {type: string}
            description: {type: string}
            cwd: {type: string}
    responses:
      201:
        description: Created
        schema: {$ref: '#/definitions/Preset'}
      400:
        description: Bad request
        schema: {$ref: '#/definitions/Error'}
    """
    ctx = _ctx()
    data = _json_object()
    name = (data.get("name") or "").strip()
    command = (data.get("command") or "").strip()
    if not name or not command:
        return jsonify({"error": "Missing required fields: name, command"}), 400

    cfg = ctx.load_config()
    if any(p["name"] == name for p in cfg["presets"]):
        return jsonify({"error": f"Preset '{name}' already exists"}), 400

    preset = {
        "name": name,
        "command": command,
        "description": data.get("description", ""),
        "cwd": data.get("cwd", ""),
    }
    cfg["presets"].append(preset)
    ctx.save_config(cfg)
    return jsonify(preset), 201


@bp.route("/presets/<path:name>", methods=["PUT"])
def update_preset(name):
    """Update a preset.
    ---
    tags: [Presets]
    parameters:
      - {name: name, in: path, type: string, required: true}
      - in: body
        name: body
        required: true
        schema:
          type: object
          properties:
            name: {type: string}
            command: {type: string}
            description: {type: string}
            cwd: {type: string}
    responses:
      200:
        description: Updated
        schema: {$ref: '#/definitions/Preset'}
      400:
        description: Bad request
        schema: {$ref: '#/definitions/Error'}
      404:
        description: Not found
        schema: {$ref: '#/definitions/Error'}
    """
    ctx = _ctx()
    data = _json_object()
    cfg = ctx.load_config()
    preset = next((p for p in cfg["presets"] if p["name"] == name), None)
    if not preset:
        return jsonify({"error": f"Preset '{name}' not found"}), 404

    new_name = (data.get("name") or name).strip()
    if new_name != name and any(p["name"] == new_name for p in cfg["presets"]):
        return jsonify({"error": f"Preset '{new_name}' already exists"}), 400

    preset["name"] = new_name
    for field in ("command", "description", "cwd"):
        if field in data:
            preset[field] = data[field]

    ctx.save_config(cfg)
    return jsonify(preset)


@bp.route("/presets/<path:name>", methods=["DELETE"])
def delete_preset(name):
    """Delete a preset.
    ---
    tags: [Presets]
    parameters:
      - {name: name, in: path, type: string, required: true}
    responses:
      200:
        description: Deleted
      404:
        description: Not found
        schema: {$ref: '#/definitions/Error'}
    """
    ctx = _ctx()
    cfg = ctx.load_config()
    before = len(cfg["presets"])
    cfg["presets"] = [p for p in cfg["presets"] if p["name"] != name]
    if len(cfg["presets"]) == before:
        return jsonify({"error": f"Preset '{name}' not found"}), 404
    ctx.save_config(cfg)
    return jsonify({"message": f"Preset '{name}' deleted"})


# --- Stats ---

@bp.route("/stats", methods=["GET"])
def get_stats():
    """Return aggregated job statistics.
    ---
    tags: [Stats]
    responses:
      200:
        description: Statistics
    """
    from stats import _DURATION_BUCKETS

    ctx = _ctx()
    data = ctx.stats.get_stats()
    at = data["all_time"]

    avg_run = (
        at["run_seconds_total"] / at["run_seconds_count"]
        if at.get("run_seconds_count")
        else 0
    )

    weekly_sorted = sorted(data["weekly"].items(), key=lambda x: x[0])
    weeks_param = request.args.get("weeks", "12")
    if weeks_param == "all":
        weekly = [{"week": k, **v} for k, v in weekly_sorted]
    else:
        try:
            n = max(1, int(weeks_param))
        except ValueError:
            n = 12
        weekly = [{"week": k, **v} for k, v in weekly_sorted[-n:]]

    buckets = [
        {"label": label, "count": data["run_duration_buckets"].get(label, 0)}
        for label, _, _ in _DURATION_BUCKETS
    ]

    per_preset = []
    for name, pp in data["per_preset"].items():
        count = pp.get("run_seconds_count", 0)
        avg = pp["run_seconds_total"] / count if count else 0
        per_preset.append({
            "name": name,
            "total": pp.get("total", 0),
            "finished": pp.get("finished", 0),
            "failed": pp.get("failed", 0),
            "cancelled": pp.get("cancelled", 0),
            "avg_run_seconds": avg,
            "min_run_seconds": pp.get("min_run_seconds"),
            "max_run_seconds": pp.get("max_run_seconds"),
            "last_run": pp.get("last_run"),
        })
    per_preset.sort(key=lambda x: x["total"], reverse=True)

    return jsonify({
        "all_time": {**at, "avg_run_seconds": avg_run},
        "weekly": weekly,
        "run_duration_buckets": buckets,
        "per_preset": per_preset,
    })


# --- Legacy alias (kept for tests / existing links) ---

@bp.route("/job/<job_id>/log", methods=["GET"])
def legacy_job_log(job_id):
    return job_log(job_id)
