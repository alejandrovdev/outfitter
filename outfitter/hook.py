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
import shlex
import shutil
import signal
import subprocess
import sys

from . import paths as paths_module

EVENTS = {"session-start": ("SessionStart", 15)}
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


def ours(hook):
    command = hook.get("command") if isinstance(hook, dict) else None
    return isinstance(command, str) and OURS.search(command) is not None


def _groups(settings, name):
    groups = (settings.get("hooks") or {}).get(name)
    return groups if isinstance(groups, list) else []


def present(settings, event="session-start"):
    """Our entries of the event in the settings object."""
    name = EVENTS[event][0]
    return [
        hook
        for group in _groups(settings, name)
        if isinstance(group, dict) and isinstance(group.get("hooks"), list)
        for hook in group["hooks"]
        if ours(hook)
    ]


def without_ours(groups):
    """The matcher groups with our entries taken out; a group left empty by that goes."""
    kept = []
    for group in groups if isinstance(groups, list) else []:
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            kept.append(group)
            continue
        hooks = [hook for hook in group["hooks"] if not ours(hook)]
        if hooks or len(hooks) == len(group["hooks"]):
            kept.append(dict(group, hooks=hooks))
    return kept


def add(settings, event="session-start"):
    """Put our entry in, replacing any other of ours; keeps every other hook and key."""
    name = EVENTS[event][0]
    hooks = settings.setdefault("hooks", {})
    hooks[name] = without_ours(hooks.get(name)) + [{"hooks": [entry(event)]}]


def remove(settings, event="session-start"):
    """Take our entry out; empty groups, an empty event and an empty `hooks` key go too."""
    name = EVENTS[event][0]
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict) or name not in hooks:
        return
    kept = without_ours(hooks[name])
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


def _doctor_report(root):
    script = os.path.join(root, DOCTOR)
    if not (os.path.isfile(script) and os.access(script, os.X_OK)):
        return None
    process = subprocess.Popen(
        [script],
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    try:
        out, _ = process.communicate(timeout=_timeout())
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
        process.communicate()
        return None
    return out


def run(event, cwd, stdin=None, emit=print):
    """Always 0: a hook must never fail or block a session."""
    try:
        if event not in EVENTS:
            return 0
        if stdin is not None and not stdin.isatty():
            try:
                json.loads(stdin.read() or "null")  # context for later events; never required
            except (OSError, ValueError):
                pass
        root = _equipped(paths_module.from_environment(), cwd)
        if root is None:
            return 0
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
