"""`outfitter doctor`: check the installation and say how to fix what is wrong.

It changes no file and starts no server. Claude Code's own `mcp list` and `mcp get` are never
run (they start the servers to check them): its configuration file is read as JSON and only
server names, commands and arguments are ever looked at. A check is a dict
`{"check", "status", "detail", "fix"}`; `status` is `ok`, `fail` or `info`, and `fix` is the
command that repairs a `fail`.
"""

import json
import os
import re
import shlex
import shutil
import socket
import subprocess

from . import __version__, browser, hook, installer, workflow, workspace
from . import paths as paths_module

MIN_CLAUDE = (2, 1, 211)
MIN_NODE = 20
PREFIX = "mcp__outfitter-browser__"
# Fix commands carry --yes: an agent runs them from a shell with no terminal to confirm.
INSTALL = "outfitter install --yes"
SYNC = "outfitter sync --yes"
PROJECT_FIX = "outfitter install --scope workspace --yes"
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def _check(name, status, detail="", fix=None):
    return {"check": name, "status": status, "detail": detail, "fix": fix}


def _ok(name, detail=""):
    return _check(name, "ok", detail)


def _fail(name, detail, fix):
    return _check(name, "fail", detail, fix)


def _find(command):
    """The executable `command` names (a path or a name on PATH), None when there is none."""
    if os.sep in command:
        return command if os.path.isfile(command) and os.access(command, os.X_OK) else None
    return shutil.which(command)


def _version_of(program):
    """The first line `program --version` prints, '' when it cannot run."""
    try:
        done = subprocess.run([program, "--version"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = (done.stdout or "").strip().splitlines()
    return lines[0] if lines else ""


def _state(paths):
    """(state, check): state is None unless outfitter is installed and readable."""
    try:
        installer.check_locations(paths)
        state = installer.read_state(paths)
    except installer.InstallerError as error:
        return None, _fail("state", str(error), INSTALL)
    if state is None:
        return None, _fail("state", f"outfitter is not installed: no {paths.state}", INSTALL)
    return state, _ok("state", paths.state)


def _ledger(paths, state):
    problems = []
    for target, recorded in sorted(installer._ledger(paths, state).items()):
        name = os.path.relpath(target, paths.skill_dir)
        if not os.path.isfile(target) or os.path.islink(target):
            problems.append(f"missing {name}")
        elif installer.sha256(target) != recorded:
            problems.append(f"changed {name}")
    if problems:
        return _fail("ledger", "; ".join(problems), SYNC)
    return _ok("ledger")


def _installed_version(state):
    found = state.get("version")
    if found != __version__:
        return _fail("version", f"installed {found}, this command is {__version__}", SYNC)
    return _ok("version", __version__)


def _claude():
    fix = "install or update Claude Code"
    found = _find(paths_module.claude_command())
    if not found:
        return _fail("claude", "claude was not found", fix)
    match = VERSION.search(_version_of(found))
    if not match:
        return _fail("claude", f"could not read the version of {found}", fix)
    if tuple(int(part) for part in match.groups()) < MIN_CLAUDE:
        return _fail("claude", f"{match.group(0)} is older than {'.'.join(map(str, MIN_CLAUDE))}", fix)
    return _ok("claude", match.group(0))


def _chrome():
    path = paths_module.chrome_command()
    if _find(path):
        return _ok("chrome", path)
    return _fail("chrome", f"Chrome was not found at {path}", "install Google Chrome or set OUTFITTER_CHROME")


def _node():
    npx_fix = f"install Node.js {MIN_NODE} or newer (it brings npx) or set OUTFITTER_NPX"
    out = [_ok("npx") if _find(paths_module.npx_command()) else _fail("npx", "npx was not found", npx_fix)]
    fix = f"install Node.js {MIN_NODE} or newer or set OUTFITTER_NODE"
    found = _find(paths_module.node_command())
    if not found:
        return out + [_fail("node", "node was not found", fix)]
    text = _version_of(found)
    match = re.search(r"(\d+)\.\d+", text)
    if not match:
        return out + [_fail("node", f"could not read the version of {found}", fix)]
    if int(match.group(1)) < MIN_NODE:
        return out + [_fail("node", f"{text} is older than {MIN_NODE}", fix)]
    return out + [_ok("node", text)]


def _macos(name, command, variable):
    if _find(command):
        return _ok(name, command)
    return _fail(name, f"{name} was not found at {command}", f"run outfitter on macOS, or set {variable}")


def _held(port):
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _port(paths):
    port = paths_module.cdp_port()
    if not _held(port):
        return _ok("port", f"{port} is free")
    ours = browser.running_record(paths)
    if ours is not None and ours.get("port") == port:
        return _ok("port", f"{port} is held by outfitter's browser")
    return _fail(
        "port",
        f"port {port} is held by another program",
        f"stop the program using port {port}, or run OUTFITTER_CDP_PORT=<free port> outfitter browser start",
    )


def _record(paths):
    if not os.path.lexists(paths.browser_record) or browser.running_record(paths) is not None:
        return _ok("browser-record")
    return _fail("browser-record", f"{paths.browser_record} records a browser that is not running", "outfitter browser stop")


def _downloads(paths):
    try:
        names = sorted(n for n in os.listdir(paths.home) if n.startswith("download-"))
    except OSError:
        names = []
    folders = [os.path.join(paths.home, n) for n in names if os.path.isdir(os.path.join(paths.home, n))]
    if not folders:
        return [_ok("download-folders")]
    return [
        _fail(f"download-folder:{os.path.basename(f)}", f"a temporary download folder was left in {paths.home}", f"rm -rf {shlex.quote(f)}")
        for f in folders
    ]


def _read_claude_json():
    """(data, problem): Claude Code's configuration can hold secrets, so it is never printed."""
    try:
        with open(paths_module.claude_json(), encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return None, "was not found"
    except (OSError, ValueError):
        return None, "is not valid JSON"
    return (data, None) if isinstance(data, dict) else (None, "is not a JSON object")


def _servers(table):
    return {k: v for k, v in table.items() if isinstance(v, dict)} if isinstance(table, dict) else {}


def _playwright(data, problem):
    if data is None:
        return _check("playwright-servers", "info", f"Claude Code's configuration {problem}")
    groups = [_servers(data.get("mcpServers"))]
    projects = data.get("projects")
    if isinstance(projects, dict):
        groups += [_servers(p.get("mcpServers")) for p in projects.values() if isinstance(p, dict)]
    found = set()
    for group in groups:
        for name, server in group.items():
            args = server.get("args") if isinstance(server.get("args"), list) else []
            words = [name, str(server.get("command", "")), *map(str, args)]
            if name != workspace.SERVER and any("playwright" in word.lower() for word in words):
                found.add(name)
    if not found:
        return _ok("playwright-servers")
    return _check(
        "playwright-servers",
        "info",
        f"other Playwright servers: {', '.join(sorted(found))}; outfitter's browser tools carry the prefix {PREFIX}",
    )


def _global(paths):
    state, first = _state(paths)
    out = [first]
    if state is not None:
        out += [_ledger(paths, state), _installed_version(state)]
    out += [_claude(), _chrome(), *_node()]
    out += [_macos("security", paths_module.security_command(), "OUTFITTER_SECURITY")]
    out += [_macos("osascript", paths_module.osascript_command(), "OUTFITTER_OSASCRIPT")]
    out += [_port(paths), _record(paths), *_downloads(paths), _playwright(*_read_claude_json())]
    return out


def _project_server(data, root):
    """The configuration of the recorded server in Claude Code's entry for this project, or None."""
    projects = (data or {}).get("projects")
    if not isinstance(projects, dict):
        return None
    for key, project in projects.items():
        if isinstance(project, dict) and (key == root or os.path.realpath(key) == root):
            server = _servers(project.get("mcpServers")).get(workspace.SERVER)
            if server is not None:
                return server
    return None


def _mcp(entry, root):
    data, problem = _read_claude_json()
    server = _project_server(data, root)
    if server is None:
        where = f"Claude Code's configuration for {root}" + (f" ({problem})" if problem else "")
        return _fail("mcp", f"{workspace.SERVER} is not in {where}", PROJECT_FIX)
    if workspace.config_hash(server) != entry["mcp"]:
        args = server.get("args") if isinstance(server.get("args"), list) else []
        shown = " ".join([str(server.get("command", "")), *map(str, args)])
        return _fail("mcp", f"{workspace.SERVER} differs from the recorded one (it runs: {shown})", PROJECT_FIX)
    return _ok("mcp")


def _rules(rules, root):
    path, settings, problem = workspace._read_settings(root)
    deny = (settings or {}).get("permissions", {}).get("deny", [])
    out = []
    for rule in rules:
        if problem:
            out.append(_fail(f"rule:{rule}", f"{path} {problem}", PROJECT_FIX))
        elif rule not in deny:
            out.append(_fail(f"rule:{rule}", f"{rule} is not in permissions.deny of {path}", PROJECT_FIX))
        else:
            out.append(_ok(f"rule:{rule}"))
    return out


def _asks(rules, root):
    path, settings, problem = workspace._read_settings(root)
    ask = (settings or {}).get("permissions", {}).get("ask", [])
    out = []
    for rule in rules:
        if problem:
            out.append(_fail(f"ask:{rule}", f"{path} {problem}", PROJECT_FIX))
        elif rule not in ask:
            out.append(_fail(f"ask:{rule}", f"{rule} is not in permissions.ask of {path}", PROJECT_FIX))
        else:
            out.append(_ok(f"ask:{rule}"))
    return out


def _hook(root, entry, event):
    """The check of one hook entry: `session-hook` for SessionStart, `<event>-hook` for the others."""
    label = "session-hook" if event == "session-start" else f"{event}-hook"
    name = hook.EVENTS[event][0]
    path, settings, problem = workspace._read_settings(root)
    if problem:
        return _fail(label, f"{path} {problem}", PROJECT_FIX)
    found = hook.present(settings or {}, hook.owned(hook.recorded_command(entry, event), event), event)
    wanted = hook.entry(event)
    if found == [wanted]:
        return _ok(label)
    if not found:
        matcher = hook.MATCHERS.get(event)
        suffix = f" with the matcher {matcher}" if matcher else ""
        return _fail(label, f"the {name} hook is not in {path}{suffix}", PROJECT_FIX)
    return _fail(
        label,
        f"the {name} hook in {path} runs {found[0].get('command')}, not {wanted['command']}",
        PROJECT_FIX,
    )


def _exclude(root):
    exclude = workspace._exclude_path(root)
    if workspace.SETTINGS in (workspace._read_text(exclude).splitlines() if exclude else []):
        return _ok("exclude")
    return _fail("exclude", f"{workspace.SETTINGS} is not in {exclude or '.git/info/exclude'}", PROJECT_FIX)


def _stack_record(root, entry):
    state, _, detail = workspace.stack_state(root, entry.get("stack"))
    if state == "none":
        return _check("stack-record", "info", detail)
    if state == "linked":
        return _ok("stack-record", detail)
    return _fail("stack-record", f"{workspace.STACK_RECORD} is not linked: {detail}", PROJECT_FIX)


def _project_doctor(root):
    script = os.path.join(root, "scripts", "doctor")
    if not os.path.isfile(script):
        return _check("project-doctor", "info", "scripts/doctor is not in the project")
    if os.access(script, os.X_OK):
        return _ok("project-doctor", "scripts/doctor")
    return _fail("project-doctor", "scripts/doctor is not executable", "chmod +x scripts/doctor")


def _workflow(paths, root):
    """An information line with the settings, and for each automatic, installed linked program a check."""
    try:
        found = workflow.effective(paths, root)
    except installer.InstallerError as error:
        return [_fail("workflow", str(error), f"repair or remove {paths.workflow}")]
    out = [_check("workflow", "info", ", ".join(f"{step} {state}" for step, (state, _, _) in found.items()))]
    repository = workspace.is_repository(root)
    for tool in workflow.TOOLS:
        if found[tool][0] != "automatic":
            continue
        name = f"{tool}-link"
        reason = workflow.unlinkable(tool, repository)
        if reason:
            out.append(_check(name, "info", reason))
        elif workflow.linked(tool, root):
            out.append(_ok(name))
        else:
            out.append(_fail(name, f"the project is not linked in {tool}", workflow.init_command(tool, root)))
    return out


def _workspace(paths, cwd):
    root = workspace.project_root(cwd)
    state, first = _state(paths)
    if state is None:
        return [_fail("global-install", first["detail"], INSTALL)]
    out = [_ok("global-install")]
    try:
        entry = workspace.read_ledger(paths).get(root)
    except installer.InstallerError as error:
        return out + [_fail("project", str(error), f"repair or remove {paths.workspaces}")]
    if entry is None:
        return out + [_fail("project", f"outfitter has not equipped {root}", PROJECT_FIX)]
    out.append(_ok("project", root))
    if entry.get("mcp"):
        out.append(_mcp(entry, root))
    out += _rules([r for r in entry.get("rules", []) if isinstance(r, str)], root)
    out += _asks([r for r in entry.get("asks", []) if isinstance(r, str)], root)
    out += [_hook(root, entry, event) for event in hook.EVENTS]
    if entry.get("exclude"):
        out.append(_exclude(root))
    out.append(_stack_record(root, entry))
    out.append(_project_doctor(root))
    return out + _workflow(paths, root)


def run(paths, scope, cwd):
    """The checks of a scope, in order."""
    return _workspace(paths, cwd) if scope == "workspace" else _global(paths)


def render(results, as_json):
    if as_json:
        return json.dumps(results, indent=2)
    lines = []
    for item in results:
        if item["status"] == "ok":
            lines.append(f"ok    {item['check']}")
            continue
        lines.append(f"{item['status']:<4}  {item['check']}: {item['detail']}")
        if item["fix"]:
            lines.append(f"      fix: {item['fix']}")
    return "\n".join(lines)
