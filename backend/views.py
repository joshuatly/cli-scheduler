"""HTML view blueprint.

Templates now render shells that are hydrated by the frontend JS via the JSON
API. Form POSTs stay server-rendered so non-JS clients and the existing test
suite keep working.
"""
import os

from backend import job_list, jobs
from backend.command import UnsafeInputError
from backend.config_loader import time_limit_minutes
from flask import Blueprint, current_app, redirect, render_template, request, url_for


bp = Blueprint("views", __name__)


def _ctx():
    return current_app.extensions["cli_scheduler"]


@bp.route("/")
def index():
    ctx = _ctx()
    presets = ctx.load_config().get("presets", [])
    return render_template("index.html", presets=presets)


@bp.route("/submit", methods=["GET", "POST"])
def submit():
    ctx = _ctx()
    cfg = ctx.load_config()

    if request.method == "POST":
        return _handle_submit_post(cfg, ctx)

    if request.args.get("autoqueue") == "1":
        return _handle_autoqueue(cfg, ctx)

    return render_template(
        "submit.html",
        presets=cfg["presets"],
        default_values=_prefill_values(ctx),
        default_cwd=os.path.expanduser("~"),
        time_limit=time_limit_minutes(cfg),
    )


@bp.route("/presets", methods=["GET"])
def presets_list():
    return render_template("presets.html", presets=_ctx().load_config()["presets"])


@bp.route("/presets/add", methods=["POST"])
def add_preset():
    ctx = _ctx()
    name = request.form.get("name")
    command = request.form.get("command")
    description = request.form.get("description")
    if not name or not command:
        return "Missing fields", 400

    cfg = ctx.load_config()
    if any(p["name"] == name for p in cfg["presets"]):
        return "Preset name already exists", 400

    cfg["presets"].append(
        {
            "name": name,
            "command": command,
            "description": description,
            "cwd": request.form.get("cwd", ""),
        }
    )
    ctx.save_config(cfg)
    return redirect(url_for("views.presets_list"))


@bp.route("/presets/edit/<path:name>", methods=["GET"])
def edit_preset_form(name):
    preset = next((p for p in _ctx().load_config()["presets"] if p["name"] == name), None)
    if not preset:
        return "Preset not found", 404
    return render_template("edit_preset.html", preset=preset)


@bp.route("/presets/update", methods=["POST"])
def update_preset():
    ctx = _ctx()
    original_name = request.form.get("original_name")
    name = request.form.get("name")
    command = request.form.get("command")
    description = request.form.get("description")
    if not original_name or not name or not command:
        return "Missing fields", 400

    cfg = ctx.load_config()
    if name != original_name and any(p["name"] == name for p in cfg["presets"]):
        return "Preset name already exists", 400

    for p in cfg["presets"]:
        if p["name"] == original_name:
            p["name"] = name
            p["command"] = command
            p["description"] = description
            p["cwd"] = request.form.get("cwd", "")
            break
    ctx.save_config(cfg)
    return redirect(url_for("views.presets_list"))


@bp.route("/presets/delete", methods=["POST"])
def delete_preset():
    ctx = _ctx()
    name = request.form.get("name")
    if not name:
        return "Missing name", 400
    cfg = ctx.load_config()
    cfg["presets"] = [p for p in cfg["presets"] if p["name"] != name]
    ctx.save_config(cfg)
    return redirect(url_for("views.presets_list"))


@bp.route("/stats")
def stats():
    return render_template("stats.html")


@bp.route("/job/<job_id>")
def job_details(job_id):
    ctx = _ctx()
    job = ctx.storage.get_job(job_id)
    if not job:
        return "Job not found", 404

    # Carried over from the dashboard filter so prev/next walks the same list.
    status = request.args.get("status") or None
    prev_id, next_id = job_list.neighbours(ctx.storage, job_id, status)
    return render_template(
        "job.html",
        job=job,
        latest_rerun=job_list.latest_rerun(ctx.storage, job_id),
        log_content=jobs.read_log(ctx, job),
        prev_id=prev_id,
        next_id=next_id,
        nav_status=status,
    )


@bp.route("/rerun/<job_id>", methods=["POST"])
def rerun_job(job_id):
    ctx = _ctx()
    original = ctx.storage.get_job(job_id)
    if not original:
        return "Job not found", 404

    jobs.rerun(ctx, [original])
    return redirect(url_for("views.index"))


@bp.route("/job/<job_id>/cancel", methods=["POST"])
def cancel_job(job_id):
    ctx = _ctx()
    if not ctx.storage.get_job(job_id):
        return "Job not found", 404

    if not ctx.runner.cancel_job(job_id):
        return "Job already finished", 400
    return redirect(url_for("views.job_details", job_id=job_id))


@bp.route("/job/<job_id>/confirm", methods=["POST"])
def confirm_job(job_id):
    ctx = _ctx()
    if not ctx.storage.get_job(job_id):
        return "Job not found", 404

    if not ctx.runner.confirm_job(job_id):
        return "Job is not waiting for confirmation", 400
    return redirect(url_for("views.job_details", job_id=job_id))


# --- Helpers ---

def _is_set(values, name):
    """Whether a checkbox was ticked, or its value given in a link."""
    return values.get(name, "").lower() in ("1", "true", "on")


def _handle_submit_post(cfg, ctx):
    preset_name = request.form.get("preset")
    raw_urls = request.form.get("urls") or ""
    cwd = request.form.get("cwd") or os.path.expanduser("~")

    if preset_name == "custom":
        preset_cmd = request.form.get("custom_command")
        if not preset_cmd:
            return "Missing custom command", 400
    else:
        preset_cmd = next(
            (p["command"] for p in cfg["presets"] if p["name"] == preset_name), None
        )
        if not preset_cmd:
            return "Invalid Preset", 400

    urls = [line.strip() for line in raw_urls.splitlines() if line.strip()]
    if not urls and "{url}" not in preset_cmd:
        urls = [""]

    return _queue_jobs(ctx, preset_name, preset_cmd, urls, cwd, _is_set(request.form, "no_time_limit"))


def _handle_autoqueue(cfg, ctx):
    preset_name = request.args.get("preset")
    raw_urls = request.args.get("urls", "")

    preset = next((p for p in cfg["presets"] if p["name"] == preset_name), None)
    if not preset or not preset["command"]:
        return "Invalid Preset", 400
    preset_cmd = preset["command"]
    cwd = request.args.get("cwd") or preset.get("cwd") or os.path.expanduser("~")

    urls = [line.strip() for line in raw_urls.splitlines() if line.strip()]
    if not urls and "{url}" not in preset_cmd:
        urls = [""]

    return _queue_jobs(ctx, preset_name, preset_cmd, urls, cwd, _is_set(request.args, "no_time_limit"))


def _queue_jobs(ctx, preset_name, preset_cmd, urls, cwd, no_time_limit):
    if not urls:
        return "Nothing queued: the command needs at least one line of input for {url}", 400
    try:
        new_jobs = jobs.build_jobs(preset_name, preset_cmd, urls, cwd, no_time_limit)
    except UnsafeInputError as e:
        return str(e), 400
    jobs.queue_jobs(ctx, new_jobs)
    return redirect(url_for("views.index"))


def _prefill_values(ctx):
    default_values = {
        "preset": "",
        "cwd": os.path.expanduser("~"),
        "keep_cwd": False,  # if set, the page doesn't replace cwd with the preset's
        "urls": "",
        "custom_command": "",
        "no_time_limit": False,
    }

    job_id = request.args.get("retry_job_id")
    if job_id:
        job = ctx.storage.get_job(job_id)
        if job:
            if job.get("preset") == "Custom Command":
                default_values["preset"] = "custom"
                default_values["custom_command"] = job.get("command")
            else:
                default_values["preset"] = job.get("preset", "")
            if job.get("cwd"):
                default_values.update(cwd=job["cwd"], keep_cwd=True)
            default_values["urls"] = job.get("input_arg", "")
            default_values["no_time_limit"] = bool(job.get("no_time_limit"))
        return default_values

    default_values["preset"] = request.args.get("preset", "")
    if request.args.get("cwd"):
        default_values.update(cwd=request.args["cwd"], keep_cwd=True)
    default_values["urls"] = request.args.get("urls", "")
    default_values["no_time_limit"] = _is_set(request.args, "no_time_limit")
    return default_values
