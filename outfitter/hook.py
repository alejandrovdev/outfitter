"""The Claude Code hook outfitter registers in a project, and what it runs.

`outfitter hook <event>` is the one entry point Claude Code calls. It never fails a session: any
problem, an unknown event or a folder that is not an equipped project prints nothing and exits 0.
The cheap test comes first: only when the workspace ledger names the project root is anything else read.

This module also holds the pure functions that add, find and remove our entry in a settings
object (the pattern of signalbox's hooks): ours is recognised by its command, every other hook
and key is kept.
"""

import json
import os
import re
import select
import selectors
import shlex
import shutil
import signal
import subprocess
import sys
import time

from . import paths as paths_module

EVENTS = {
    "session-start": ("SessionStart", 15),
    "pre-tool-use": ("PreToolUse", 5),
    "session-end": ("SessionEnd", 5),
    "notification": ("Notification", 10),
}
MATCHERS = {"pre-tool-use": "mcp__outfitter-browser__.*"}  # the group's matcher, where the event has one
TURN_EVENTS = ("pre-tool-use", "session-end", "notification")  # recorded in the ledger as `hooks`
OURS = re.compile(r"outfitter'? hook (%s)$" % "|".join(EVENTS))
DOCTOR = os.path.join("scripts", "doctor")
HEADER = "Project doctor report (scripts/doctor):"
CAP = 2000
DEFAULT_TIMEOUT = 10.0


def command_path():
    """The command the hook runs: OUTFITTER_COMMAND, else `outfitter` on PATH, else this installation."""
    chosen = os.environ.get("OUTFITTER_COMMAND")
    if chosen:
        return shlex.quote(os.path.abspath(chosen))
    found = shutil.which("outfitter")
    if found:
        return shlex.quote(os.path.abspath(found))
    package = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return f"PYTHONPATH={shlex.quote(package)} {shlex.quote(sys.executable)} -m outfitter"


def hook_command(event="session-start"):
    return f"{command_path()} hook {event}"


def entry(event="session-start"):
    return {"type": "command", "command": hook_command(event), "timeout": EVENTS[event][1]}


def group(event="session-start"):
    """The matcher group we write for the event."""
    found = {"hooks": [entry(event)]}
    if event in MATCHERS:
        found = {"matcher": MATCHERS[event], **found}
    return found


def recorded_command(old, event="session-start"):
    """The command the ledger entry `old` recorded for the event, or None."""
    if event == "session-start":
        found = old.get("hook")
    else:
        found = (old.get("hooks") if isinstance(old.get("hooks"), dict) else {}).get(event)
    return found if isinstance(found, str) and found else None


def lookalike(hook):
    """A command that looks like ours but may be someone else's (another path to an `outfitter`)."""
    command = hook.get("command") if isinstance(hook, dict) else None
    return isinstance(command, str) and OURS.search(command) is not None


def owned(recorded=None, event="session-start"):
    """The commands outfitter owns: the one the ledger recorded and the one it would write now."""
    return {hook_command(event), *([recorded] if isinstance(recorded, str) and recorded else [])}


def _is(hook, commands):
    return isinstance(hook, dict) and hook.get("command") in commands


def _groups(settings, name):
    groups = (settings.get("hooks") or {}).get(name)
    return groups if isinstance(groups, list) else []


def _hooks_of(settings, name, matcher=False):
    """The hooks of an event; with `matcher` (a string or None) only those of groups with that matcher."""
    return [
        hook
        for group in _groups(settings, name)
        if isinstance(group, dict) and isinstance(group.get("hooks"), list)
        and (matcher is False or group.get("matcher") == matcher)
        for hook in group["hooks"]
    ]


def present(settings, commands, event="session-start", any_matcher=False):
    """Our entries of the event in the settings object: those whose command is exactly one of `commands`
    and, unless `any_matcher`, that sit in a group with the matcher we write."""
    matcher = False if any_matcher else MATCHERS.get(event)
    return [hook for hook in _hooks_of(settings, EVENTS[event][0], matcher) if _is(hook, commands)]


def foreign(settings, commands, event="session-start"):
    """Entries that look like ours but are not: another command path."""
    return [hook for hook in _hooks_of(settings, EVENTS[event][0]) if lookalike(hook) and not _is(hook, commands)]


def without_ours(groups, commands):
    """The matcher groups with our entries taken out; a group left empty by that goes."""
    kept = []
    for group in groups if isinstance(groups, list) else []:
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            kept.append(group)
            continue
        hooks = [hook for hook in group["hooks"] if not _is(hook, commands)]
        if hooks or len(hooks) == len(group["hooks"]):
            kept.append(dict(group, hooks=hooks))
    return kept


def add(settings, commands, event="session-start"):
    """Put our entry in, replacing our other entries; keeps every other hook and key."""
    name = EVENTS[event][0]
    hooks = settings.setdefault("hooks", {})
    hooks[name] = without_ours(hooks.get(name), commands) + [group(event)]


def remove(settings, commands, event="session-start"):
    """Take our entry out; empty groups, an empty event and an empty `hooks` key go too."""
    name = EVENTS[event][0]
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict) or name not in hooks:
        return
    kept = without_ours(hooks[name], commands)
    if kept:
        hooks[name] = kept
    else:
        del hooks[name]
    if not hooks:
        del settings["hooks"]


# --- what `outfitter hook <event>` does -----------------------------------------------------


def _timeout():
    try:
        value = float(os.environ.get("OUTFITTER_HOOK_TIMEOUT", ""))
    except ValueError:
        return DEFAULT_TIMEOUT
    return value if value > 0 else DEFAULT_TIMEOUT


def _equipped(paths, cwd):
    """The project root when the ledger file exists and holds it, else None. Reads nothing else."""
    if not os.path.isfile(paths.workspaces):
        return None
    from .workspace import project_root, read_ledger

    root = project_root(cwd)
    return root if root in read_ledger(paths) else None


def _stop(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)  # before reaping, so the group id is still ours
    except OSError:
        pass
    try:
        process.stdout.close()
        process.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _doctor_report(root):
    """The doctor's output (at most what the cap needs), or None: no doctor, or it did not finish in time.
    The pipe is read with a deadline and closed after the cap, so neither a flood nor a child that
    kept the pipe open holds the hook."""
    script = os.path.join(root, DOCTOR)
    if not (os.path.isfile(script) and os.access(script, os.X_OK)):
        return None
    process = subprocess.Popen(
        [script],
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    deadline = time.monotonic() + _timeout()
    data = b""
    finished = False
    try:
        fd = process.stdout.fileno()
        with selectors.DefaultSelector() as selector:
            selector.register(fd, selectors.EVENT_READ)
            while len(data) < CAP * 4 + 4:
                left = deadline - time.monotonic()
                if left <= 0 or not selector.select(left):
                    break
                chunk = os.read(fd, 65536)
                if not chunk:
                    finished = True
                    break
                data += chunk
        capped = len(data) >= CAP * 4 + 4
        if not (finished or capped or process.poll() is not None):
            return None  # still running at the time limit
    finally:
        _stop(process)
    return data.decode("utf-8", errors="replace")


def _bounded_stdin(stdin):
    """Whatever the hook's JSON is, read at most 64 KiB and wait at most 0.2 s for it; never required."""
    try:
        fd = stdin.fileno()
        if os.isatty(fd):
            return None
        ready, _, _ = select.select([fd], [], [], 0.2)
        return os.read(fd, 65536) if ready else None
    except (OSError, ValueError):
        return None


def _event_json(stdin):
    """The hook's JSON object, or {} when there is none or it is not one."""
    text = _bounded_stdin(stdin) if stdin is not None else None
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _session(data):
    session = data.get("session_id")
    return session if isinstance(session, str) and session else None


NOTICE_WINDOW = 60  # seconds: one notice per wait, repeats inside it are skipped
NOTICE = "Claude is waiting for you"


def _turn(event, paths, data, emit_error):
    """pre-tool-use, session-end and notification. The exit code: 2 only for a refused browser call."""
    from . import browser

    session = _session(data)
    if session is None:
        return 0
    if event == "pre-tool-use":
        held = browser.take_turn(paths, session)
        if held is None:
            return 0
        emit_error(
            f"outfitter: the dedicated browser is in use by Claude Code session {held['session']} "
            f"since {held.get('since', 'an unknown time')}; it frees when that session ends, "
            "or with outfitter browser stop"
        )
        return 2
    if event == "session-end":
        browser.free_turn(paths, session)
    elif browser.claim_notice(paths, session, NOTICE_WINDOW):
        from . import notify

        message = data.get("message")
        notify.local_notice(message if isinstance(message, str) and message.strip() else NOTICE, [])
    return 0


def run(event, cwd, stdin=None, emit=print, emit_error=print):
    """0 for everything, a hook must never fail or block a session; the one exception is 2 for a call to the
    dedicated browser while another session holds its turn."""
    try:
        if event not in EVENTS:
            return 0
        paths = paths_module.from_environment()
        root = _equipped(paths, cwd)
        if root is None:
            return 0
        if event != "session-start":
            return _turn(event, paths, _event_json(stdin), emit_error)
        _event_json(stdin)  # context for later events; never required
        try:
            from .workflow import session_line

            emit(session_line(paths, root))
        except Exception:  # noqa: BLE001 - the settings line never stops the doctor's report
            pass
        report = _doctor_report(root)
        if report is None:
            return 0
        if not report.strip():
            return 0
        emit(HEADER)
        emit(report[:CAP].rstrip("\n"))
    except Exception:  # noqa: BLE001 - a hook is silent whatever goes wrong
        return 0
    return 0
