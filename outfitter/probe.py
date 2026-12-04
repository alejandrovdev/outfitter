"""`outfitter probe`: a recorded, read-only proof that a tool works, before it is recommended.

The record `TECH_STACK.probes.json` sits in the project root beside `TECH_STACK.md` and is meant to be
committed with it. It holds only a result, an exit code and a duration: never a command's output or
arguments, which can carry an account or a token.
"""

import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone

from .installer import write_atomic
from .workspace import project_root

RECORD = "TECH_STACK.probes.json"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@/-]{0,63}$")
NOTE_MAX = 120
DEFAULT_TIMEOUT = 30.0
TIMEOUT_CODE = 124
GRACE = 3


class ProbeError(Exception):
    pass


def valid_name(name):
    return bool(NAME.fullmatch(name))


def valid_note(note):
    return len(note) <= NOTE_MAX and not re.search(r"[\r\n\x0b\x0c\x85  ]", note)


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _path(root):
    return os.path.join(root, RECORD)


def load(root):
    path = _path(root)
    if os.path.islink(path):
        raise ProbeError(f"{path} is a symbolic link: left untouched")
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as error:
        raise ProbeError(f"{path} is not valid JSON, left untouched ({error})") from None
    if not isinstance(data, list) or not all(isinstance(item, dict) and isinstance(item.get("name"), str) for item in data):
        raise ProbeError(f"{path} is not a list of probes, left untouched")
    return data


def save(root, entry):
    """Replace the entry of the same name, keep the file sorted by name, write atomically."""
    entries = [item for item in load(root) if item["name"] != entry["name"]] + [entry]
    entries.sort(key=lambda item: item["name"])
    write_atomic(_path(root), (json.dumps(entries, indent=2) + "\n").encode("utf-8"))


def _finish(child, timeout):
    """Wait for the child; on expiry terminate it, then kill it. Returns (code, timed_out)."""
    try:
        return child.wait(timeout=timeout), False
    except subprocess.TimeoutExpired:
        child.terminate()
        try:
            child.wait(timeout=GRACE)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        return TIMEOUT_CODE, True


def run(name, command, timeout, cwd, *, emit_error=print):
    root = project_root(cwd)
    try:
        load(root)  # refuse a bad record before running anything
    except ProbeError as error:
        emit_error(f"outfitter: {error}")
        return 1
    started = time.monotonic()
    try:
        child = subprocess.Popen(command, cwd=cwd)
    except OSError as error:
        reason = "not found" if isinstance(error, FileNotFoundError) else error.strerror or error.__class__.__name__
        emit_error(f"outfitter: cannot start {command[0]}: {reason}")
        code, timed_out = 127, False
    else:
        code, timed_out = _finish(child, timeout)
        if code < 0:
            code = 128 - code
    result = "timeout" if timed_out else "ok" if code == 0 else "fail"
    entry = {
        "name": name,
        "kind": "command",
        "program": os.path.basename(command[0]),
        "result": result,
        "exit_code": code,
        "duration_seconds": round(time.monotonic() - started, 1),
        "at": _now(),
    }
    try:
        save(root, entry)
    except (ProbeError, OSError) as error:
        emit_error(f"outfitter: could not record the probe: {error}")
        return code or 1
    return code


def record(name, result, note, cwd, *, emit=print, emit_error=print):
    root = project_root(cwd)
    entry = {"name": name, "kind": "model", "result": result, "note": note or "", "at": _now()}
    try:
        save(root, entry)
    except (ProbeError, OSError) as error:
        emit_error(f"outfitter: {error}")
        return 1
    emit(f"recorded {name}: {result}")
    return 0


def listing(cwd, as_json, *, emit=print, emit_error=print):
    try:
        entries = load(project_root(cwd))
    except ProbeError as error:
        emit_error(f"outfitter: {error}")
        return 1
    if as_json:
        emit(json.dumps(entries, indent=2))
    elif not entries:
        emit("no probes recorded")
    else:
        width = max(len(item["name"]) for item in entries)
        for item in entries:
            emit(f"{item['name']:<{width}}  {item.get('result', '?'):<7}  {item.get('at', '')}")
    return 0
