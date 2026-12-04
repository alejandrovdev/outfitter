"""The dedicated browser: a Chrome of outfitter's own, with its own profile and a DevTools port.

`outfitter browser start|stop|status`. One session uses it at a time: `start` records an owner
in `browser.json`, and another owner is refused until `stop`. A recorded process is only ever
signalled after its command line proves it is ours (it carries our `--user-data-dir`), so a pid
the system reused is never touched.
"""

import fcntl
import json
import os
import signal
import subprocess
import time
import urllib.request
from datetime import datetime, timezone

from . import paths as paths_module
from .installer import InstallerError, check_locations, read_state, write_atomic

DEFAULT_OWNER = "unknown"
NOT_INSTALLED = "outfitter is not installed: run outfitter install"


def endpoint(port):
    return f"http://127.0.0.1:{port}"


def answers(port):
    """True when the DevTools endpoint on this port answers."""
    try:
        with urllib.request.urlopen(f"{endpoint(port)}/json/version", timeout=1) as reply:
            return reply.status == 200
    except (OSError, ValueError):
        return False


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def command_line(pid):
    """The command line of a process, empty when it does not exist."""
    result = subprocess.run(
        ["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, check=False
    )
    return result.stdout.strip()


def is_ours(pid, profile):
    return f"--user-data-dir={profile}" in command_line(pid)


def read_record(paths):
    """The recorded browser, None when nothing valid is recorded."""
    try:
        with open(paths.browser_record, encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or not isinstance(record.get("pid"), int):
        return None
    return record


def _locked_update(paths, change):
    """Run `change(record)` on the recorded browser under a lock; it returns (new record or None, result).
    A new record is written atomically. None when nothing valid is recorded or the browser's process is gone."""
    try:
        with open(paths.browser_record + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            record = read_record(paths)
            if record is None or not _alive(record["pid"]):
                return None
            new, result = change(record)
            if new is not None:
                write_atomic(paths.browser_record, (json.dumps(new, indent=2) + "\n").encode(), 0o600)
            return result
    except OSError:
        return None


def take_turn(paths, session):
    """Give the browser's turn to `session` when nobody holds it (or it does already). Returns None when it
    may go on, else the holder (`{"session", "since"}`). Guidance between sessions, not a boundary."""

    def change(record):
        held = record.get("turn")
        if isinstance(held, dict) and isinstance(held.get("session"), str) and held["session"]:
            if held["session"] == session:
                return None, None
            return None, held
        since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return dict(record, turn={"session": session, "since": since}), None

    return _locked_update(paths, change)


def free_turn(paths, session):
    """Free the turn when `session` holds it."""

    def change(record):
        held = record.get("turn")
        if isinstance(held, dict) and held.get("session") == session:
            return {k: v for k, v in record.items() if k != "turn"}, None
        return None, None

    _locked_update(paths, change)


def claim_notice(paths, session, window):
    """True, and remembered, when `session` holds the turn and was not noticed in the last `window` seconds."""

    def change(record):
        held = record.get("turn")
        if not (isinstance(held, dict) and held.get("session") == session):
            return None, False
        last = held.get("noticed")
        now = time.time()
        if isinstance(last, (int, float)) and 0 <= now - last < window:
            return None, False
        return dict(record, turn=dict(held, noticed=now)), True

    return bool(_locked_update(paths, change))


def _clear(paths):
    try:
        os.remove(paths.browser_record)
    except FileNotFoundError:
        pass


def running_record(paths):
    """The record of the browser when it is running (pid alive, ours, endpoint answering)."""
    record = read_record(paths)
    if record is None or not _alive(record["pid"]):
        return None
    if not is_ours(record["pid"], paths.profile) or not answers(record.get("port", 0)):
        return None
    return record


def _wait_exit(pid, timeout, child=None):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if child is not None:
            if child.poll() is not None:
                return True
        elif not _alive(pid):
            return True
        time.sleep(0.05)
    return False


def terminate(pid, timeout, child=None):
    """SIGTERM, then SIGKILL after the timeout. True when the process is gone."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            return True
        if _wait_exit(pid, timeout if sig == signal.SIGTERM else 5, child):
            return True
    return False


def _require_install(paths, emit_error):
    check_locations(paths)
    if read_state(paths) is None:
        emit_error(NOT_INSTALLED)
        return False
    return True


def _launch(paths, port):
    chrome = paths_module.chrome_command()
    os.makedirs(paths.home, exist_ok=True)
    os.makedirs(paths.profile, mode=0o700, exist_ok=True)
    os.chmod(paths.profile, 0o700)
    os.makedirs(paths.logs, exist_ok=True)
    flags = [
        f"--user-data-dir={paths.profile}",
        f"--remote-debugging-port={port}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    with open(paths.chrome_log, "ab") as log:
        return subprocess.Popen(
            [chrome, *flags],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def start(paths, owner=None, *, emit=print, emit_error=print):
    """Launch the dedicated browser. Returns the exit code. The owner is whoever the caller names; the
    command line names the project when `--owner` is not given."""
    if not _require_install(paths, emit_error):
        return 1
    owner = owner or DEFAULT_OWNER
    port = paths_module.cdp_port()
    timeout = paths_module.browser_timeout()
    record = read_record(paths)
    if record is not None:
        if running_record(paths) is not None:
            if record.get("owner") == owner:
                emit(f"The browser is already running: {endpoint(record['port'])}, owner {owner}.")
                return 0
            emit_error(
                f"the browser is in use by {record.get('owner')} since {record.get('started')}; "
                "it frees with outfitter browser stop"
            )
            return 1
        # stale: the process is gone, is not ours, or no longer answers
        if _alive(record["pid"]) and is_ours(record["pid"], paths.profile):
            terminate(record["pid"], timeout)
        _clear(paths)
    if answers(port):
        emit_error(f"port {port} is in use by another program")
        return 1
    chrome = paths_module.chrome_command()
    if not (os.path.isfile(chrome) and os.access(chrome, os.X_OK)):
        emit_error(f"Google Chrome was not found at {chrome}; set OUTFITTER_CHROME")
        return 1
    child = _launch(paths, port)
    deadline = time.monotonic() + timeout
    answered = False
    while time.monotonic() < deadline and child.poll() is None:
        if answers(port):
            answered = True
            break
        time.sleep(0.1)
    if not answered:
        code = child.poll()
        if code is not None:
            emit_error(f"Chrome exited with code {code} before answering; see {paths.chrome_log}")
            return 1
        terminate(child.pid, timeout, child)
        emit_error(
            f"the browser did not answer on {endpoint(port)} within {timeout:g} seconds; "
            f"it was stopped; see {paths.chrome_log}"
        )
        return 1
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = {"pid": child.pid, "port": port, "profile": paths.profile, "owner": owner, "started": started}
    write_atomic(paths.browser_record, (json.dumps(data, indent=2) + "\n").encode(), 0o600)
    emit(f"Browser started: {endpoint(port)}, profile {paths.profile}, owner {owner}.")
    return 0


def stop(paths, owner=None, *, emit=print, emit_error=print):
    """Stop the recorded browser. Returns the exit code."""
    if not _require_install(paths, emit_error):
        return 1
    record = read_record(paths)
    if record is None:
        emit("The browser is not running.")
        return 0
    if owner is not None and owner != record.get("owner"):
        emit_error(
            f"the browser belongs to {record.get('owner')} since {record.get('started')}; "
            f"it was not stopped for {owner}"
        )
        return 1
    pid = record["pid"]
    if not _alive(pid):
        _clear(paths)
        emit("The browser is not running.")
        return 0
    if not is_ours(pid, paths.profile):
        _clear(paths)
        emit_error(f"process {pid} is not outfitter's browser; it was left alone and the record was cleared")
        return 1
    if not terminate(pid, paths_module.browser_timeout()):
        emit_error(f"process {pid} did not exit; the record was kept")
        return 1
    _clear(paths)
    emit("Browser stopped.")
    return 0


def status(paths, *, emit=print, emit_error=print):
    """Say whether the browser runs. Returns the exit code."""
    if not _require_install(paths, emit_error):
        return 1
    record = running_record(paths)
    if record is None:
        emit("The browser is not running.")
        return 0
    emit("The browser is running.")
    emit(f"Endpoint: {endpoint(record['port'])}")
    emit(f"Profile: {record.get('profile')}")
    emit(f"Owner: {record.get('owner')}")
    emit(f"Since: {record.get('started')}")
    return 0
