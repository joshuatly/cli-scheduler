"""Reading and writing the app's JSON files (config, jobs, stats) without losing data."""
import errno
import json
import os
import shutil
from datetime import datetime

# The file can't be swapped for a new one, though writing to it may still work:
# read-only folder, bind mount, another owner, or held open on Windows.
_CANNOT_REPLACE = (errno.EACCES, errno.EPERM, errno.EBUSY)


def read(path, expected_type):
    """Return the file's content. Raises ValueError if it isn't valid JSON of that type."""
    with open(path, "r") as f:
        data = json.load(f)
    if not isinstance(data, expected_type):
        raise ValueError(f"expected a JSON {expected_type.__name__}, found {type(data).__name__}")
    return data


def write(path, data, indent):
    """Replace the file in one step, so a crash or full disk leaves the old version intact."""
    text = json.dumps(data, indent=indent)
    path = os.path.realpath(path)  # replace what a symlink points at, not the link
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w") as f:
            if os.path.exists(path):
                _copy_owner_and_mode(path, tmp)
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        if e.errno not in _CANNOT_REPLACE:
            raise
        with open(path, "w") as f:
            f.write(text)


def keep_copy_of_damaged(path):
    """Copy a file that can't be parsed aside, before it is overwritten."""
    if os.path.getsize(path) == 0:
        return
    backup = f"{path}.corrupt-{datetime.now():%Y%m%d-%H%M%S}"
    shutil.copy2(path, backup)
    print(f" ! {path} is damaged; kept a copy at {backup}")


def _copy_owner_and_mode(src, dst):
    if hasattr(os, "chown"):
        st = os.stat(src)
        os.chown(dst, st.st_uid, st.st_gid)
    shutil.copymode(src, dst)
