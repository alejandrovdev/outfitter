"""The workflow settings: which steps of a project's delivery an agent does by itself.

Each step has one of three states: `automatic` (the agent does it), `ask` (it asks first) or `off`
(it skips it). Every step is automatic by default. The defaults and a project's overrides live in
`OUTFITTER_HOME/workflow.json`, never in a committed file, so a collaborator's sessions are not bound
by one person's choices:

    {"defaults": {"commit": "ask"}, "projects": {"<main checkout>": {"merge": "off"}}}

`signalbox` and `porchlight` are steps too, but they apply only when those programs are installed
(OUTFITTER_SIGNALBOX and OUTFITTER_PORCHLIGHT name them; else they are looked up on PATH); a program
that is missing counts as `off`. This module also knows how to tell whether a project is linked in
each of them, which `outfitter install --scope workspace` and `outfitter doctor` use.
"""

import json
import os
import shlex
import shutil
import signal
import subprocess

from . import paths as paths_module
from .installer import InstallerError, write_atomic

STEPS = ("worktree", "commit", "pull-request", "merge", "cleanup", "signalbox", "porchlight")
TOOLS = ("signalbox", "porchlight")
STATES = ("automatic", "ask", "off")
MEANING = {
    "worktree": "a worktree per task",
    "commit": "commit the work",
    "pull-request": "push and open a pull request",
    "merge": "merge it once its checks pass",
    "cleanup": "remove merged worktrees and branches, bring main up to date",
    "signalbox": "link the project in signalbox when it is installed",
    "porchlight": "link the project in porchlight when it is installed (it keeps one ready session per linked project)",
}
PROBE_TIMEOUT = 15
TOOL_TIMEOUT = 120.0


def defaults():
    return dict.fromkeys(STEPS, "automatic")


def _empty():
    return {"defaults": {}, "projects": {}}


def read(paths):
    """The file's content: {"defaults": {...}, "projects": {...}}. A missing file is empty; one that
    cannot be used raises InstallerError and is left alone."""
    try:
        with open(paths.workflow, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return _empty()
    except (OSError, ValueError) as error:
        raise InstallerError(f"{paths.workflow} is not valid JSON, left untouched ({error})")
    shaped = isinstance(data, dict) and isinstance(data.get("defaults", {}), dict)
    shaped = shaped and isinstance(data.get("projects", {}), dict)
    if not shaped or not all(isinstance(v, dict) for v in data.get("projects", {}).values()):
        raise InstallerError(f"{paths.workflow} is not a valid settings file, left untouched")
    return {"defaults": dict(data.get("defaults", {})), "projects": dict(data.get("projects", {}))}


def _write(paths, data):
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    write_atomic(paths.workflow, text.encode("utf-8"))


def _known(table):
    return {step: state for step, state in table.items() if step in STEPS and state in STATES}


def configured(data, root=None):
    """What is set for the scope (the defaults, plus the project's overrides), every step present."""
    found = {**defaults(), **_known(data["defaults"])}
    if root is not None:
        found.update(_known(data["projects"].get(root, {})))
    return found


def installed(tool):
    command = paths_module.tool_command(tool)
    if os.sep in command:
        return os.path.isfile(command) and os.access(command, os.X_OK)
    return shutil.which(command) is not None


def effective(paths, root=None):
    """{step: (state, configured, installed)}: a tool that is not installed is off. `installed` is None
    for the steps that need no program."""
    data = read(paths)
    found = {}
    for step, chosen in configured(data, root).items():
        there = installed(step) if step in TOOLS else None
        found[step] = ("off" if there is False else chosen, chosen, there)
    return found


def as_json(scope, root, found):
    steps = {}
    for step, (state, chosen, there) in found.items():
        steps[step] = {"state": state, "configured": chosen}
        if there is not None:
            steps[step]["installed"] = there
    return {"scope": scope, **({"root": root} if root else {}), "steps": steps}


def as_text(found):
    lines = []
    for step, (state, _, there) in found.items():
        lines.append(f"{step:<13}{state}{' (not installed)' if there is False else ''}  {MEANING[step]}")
    return "\n".join(lines)


def session_line(paths, root):
    """The one line the session-start hook prints."""
    found = effective(paths, root)
    through = {}
    if found.get("signalbox", ("off",))[0] == "automatic":
        # The lane merges only after the gate passes on the merged result; the sweep removes
        # only merged, clean worktrees and branches.
        through = {"merge": "signalbox merge <number>", "cleanup": "signalbox sweep"}
    parts = []
    for step, (state, _, _) in found.items():
        how = f" (through {through[step]})" if step in through and state != "off" else ""
        parts.append(f"{step} {state}{how}")
    return "Workflow: " + ", ".join(parts)


def set_step(paths, step, state, root=None):
    data = read(paths)
    table = data["defaults"] if root is None else data["projects"].setdefault(root, {})
    table[step] = state
    _write(paths, data)


def reset(paths, root=None):
    data = read(paths)
    if root is None:
        data["defaults"] = {}
    else:
        data["projects"].pop(root, None)
    _write(paths, data)


# --- the checklist of the global install ----------------------------------------------------


def cycle(state):
    return STATES[(STATES.index(state) + 1) % len(STATES)]


def _list(states, emit):
    for number, step in enumerate(STEPS, 1):
        mark = "[ ]" if states[step] == "off" else "[x]"
        emit(f"  {number}. {mark} {step:<13}{states[step]:<10}{MEANING[step]}")


def checklist(states, read_line, emit):
    """Show every step with its state; Enter keeps the choices, a step's number cycles its state
    (automatic, ask, off). Returns the new states; the end of the input keeps what is chosen."""
    states = dict(states)
    emit("Workflow: what the agent does by itself in a project (every step starts checked and automatic).")
    _list(states, emit)
    emit("Type a step's number to change its state (automatic, ask, off); press Enter to keep these.")
    while True:
        try:
            line = read_line().strip()
        except EOFError:
            return states
        if not line:
            return states
        if line.isdigit() and 1 <= int(line) <= len(STEPS):
            step = STEPS[int(line) - 1]
            states[step] = cycle(states[step])
            _list(states, emit)


def configure(paths, ask, read_line, emit):
    """The global install's part: with a terminal, the checklist from the saved defaults; without one,
    write the defaults when no file exists. A file that is there is never replaced without asking."""
    if not ask:
        if not os.path.exists(paths.workflow):
            _write(paths, {"defaults": defaults(), "projects": {}})
        return
    data = read(paths)
    data["defaults"] = checklist(configured(data), read_line, emit)
    _write(paths, data)


# --- the programs outfitter links ------------------------------------------------------------


def init_command(tool, root):
    return f"{tool} init {shlex.quote(root)} --yes"


def deinit_command(tool, root):
    return f"{tool} deinit {shlex.quote(root)} --yes"


def _probe(tool, argv, root, timeout=PROBE_TIMEOUT):
    try:
        return subprocess.run(
            [paths_module.tool_command(tool), *argv],
            cwd=root,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def linked(tool, root):
    """Whether the project is linked in the tool, by the tool's own read-only command.

    signalbox: `signalbox status --no-github` in the project; its docs say a folder in no linked
    project is refused with exit code 1. porchlight: it has no command about one folder, so
    `porchlight status` lists each project by name and the project counts as linked when a line
    holds its folder's name (init names a project after its folder). Anything else: not linked."""
    if tool == "signalbox":
        done = _probe(tool, ["status", "--no-github"], root)
        return done is not None and done.returncode == 0
    done = _probe(tool, ["status"], root)
    name = os.path.basename(root)
    return done is not None and done.returncode == 0 and name in (line.rstrip() for line in done.stdout.splitlines())


def tool_timeout():
    """Seconds an init or deinit may run; OUTFITTER_TOOL_TIMEOUT overrides, a bad value gives the default."""
    try:
        value = float(os.environ.get("OUTFITTER_TOOL_TIMEOUT", ""))
    except ValueError:
        return TOOL_TIMEOUT
    return value if value > 0 else TOOL_TIMEOUT


def run_tool(tool, argv, root):
    """(exit code, last line of what it said). 127 when it cannot run; 124 when it did not finish in
    time, in which case its whole process group is killed."""
    limit = tool_timeout()
    try:
        process = subprocess.Popen(
            [paths_module.tool_command(tool), *argv],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except OSError:
        return 127, f"{tool} could not run"
    try:
        out, err = process.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            process.communicate(timeout=5)
        except (subprocess.SubprocessError, OSError):
            pass
        return 124, f"timed out after {limit:g} seconds"
    said = (err.strip() or out.strip()).splitlines()
    return process.returncode, said[-1] if said else ""
