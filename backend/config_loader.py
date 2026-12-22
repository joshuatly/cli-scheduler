import json
import os
import subprocess
import threading

import jsonfile

DEFAULT_TIME_LIMIT_MINUTES = 60

DEFAULT_CONFIG = {
    "presets": [
        {
            "name": "yt-dlp Audio",
            "command": "yt-dlp -x --audio-format mp3 \"{url}\"",
            "description": "Download audio as MP3 (Default)",
        },
        {
            "name": "Echo Test",
            "command": "echo \"{url}\"",
            "description": "Simple echo for testing",
        },
    ],
    "storage_type": "json",
    "allowed_ips": ["127.0.0.1", "192.168.*"],
    "retention_max_jobs": None,
    "retention_max_age_days": None,
    "job_time_limit_minutes": DEFAULT_TIME_LIMIT_MINUTES,
}

_lock = threading.Lock()
_announced: set = set()  # config files already mentioned in the log


def load_config(config_file, base_dir=None):
    with _lock:
        if not os.path.exists(config_file):
            legacy = os.path.join(base_dir, "config.json") if base_dir else None
            if legacy and os.path.exists(legacy):
                try:
                    with open(legacy, "r") as f:
                        print(f" * Loading legacy config from: {legacy}")
                        return json.load(f)
                except Exception:
                    pass

            try:
                print(f" * Creating default config at: {config_file}")
                with open(config_file, "w") as f:
                    json.dump(DEFAULT_CONFIG, f, indent=4)
            except Exception as e:
                print(f" ! Failed to create default config: {e}")
            return dict(DEFAULT_CONFIG)

        try:
            if config_file not in _announced:  # it is read again for every page
                _announced.add(config_file)
                print(f" * Loading config from: {config_file}")
            config = jsonfile.read(config_file, dict)
            config.setdefault("presets", [])
            return config
        except Exception as e:
            print(f" ! Cannot read config {config_file} ({e}); using defaults without presets")
            return {
                "presets": [],
                "storage_type": "json",
                "allowed_ips": ["127.0.0.1", "192.168.*"],
                "retention_max_jobs": None,
                "retention_max_age_days": None,
            }


def save_config(config_file, config):
    with _lock:
        if os.path.exists(config_file):
            try:
                jsonfile.read(config_file, dict)
            except ValueError:  # e.g. a typo from editing by hand
                jsonfile.keep_copy_of_damaged(config_file)
        jsonfile.write(config_file, config, indent=4)


def time_limit_minutes(config):
    """How long a job may run, or None if there is no limit."""
    minutes = config.get("job_time_limit_minutes", DEFAULT_TIME_LIMIT_MINUTES)
    if not minutes:  # null or 0
        return None
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not minutes > 0:
        print(f" ! Invalid job_time_limit_minutes {minutes!r}; using {DEFAULT_TIME_LIMIT_MINUTES}")
        return DEFAULT_TIME_LIMIT_MINUTES
    return minutes


def get_version_info():
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL
        )
        return f"v-{commit.decode('utf-8').strip()}"
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "v-dev"
