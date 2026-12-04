"""The project installer: equip one project for an agent, and take it back.

Outfitter adds three things to a project and records each in `OUTFITTER_HOME/workspaces.json`
(keyed by the project root), so it removes only what it added:

* an MCP server `outfitter-browser` in Claude Code's local scope, run through `claude`;
* the rules `Read(./.env)`, `Read(./.env.*)`, `Read(./**/*.p8)` and `Read(./**/*.pem)` in `permissions.deny` of
  `.claude/settings.local.json`;
* the line `.claude/settings.local.json` in the repository's `.git/info/exclude`.
"""

import hashlib
import json
import os
import shutil
import subprocess

from . import paths as paths_module
from .installer import InstallerError, check_locations, git_environment, read_state, write_atomic
from .paths import Paths

PLAYWRIGHT_MCP = "@playwright/mcp@0.0.86"
SERVER = "outfitter-browser"
RULES = ("Read(./.env)", "Read(./.env.*)", "Read(./**/*.p8)", "Read(./**/*.pem)")
SETTINGS = ".claude/settings.local.json"
NOT_OURS = "not added by outfitter"


def mcp_config(paths):
    """The server's configuration; it changes with the pinned package, the port and the state folder."""
    return {
        "type": "stdio",
        "command": "npx",
        "args": [
            "-y",
            PLAYWRIGHT_MCP,
            "--cdp-endpoint",
            f"http://127.0.0.1:{paths_module.cdp_port()}",
            "--output-dir",
            os.path.join(paths.home, "browser-output"),
        ],
    }


def config_hash(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode("utf-8")).hexdigest()


def _run(command, cwd):
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)


def _git(root, *args):
    """Run git for the folder `root` only: the environment must not point it elsewhere."""
    try:
        return subprocess.run(
            ["git", "-C", root, *args], cwd=root, capture_output=True, text=True, check=False, env=git_environment()
        )
    except OSError:
        return None


def project_root(cwd):
    """The main checkout of the repository that holds `cwd` (the folder with the common git
    directory, so a linked worktree gives its main checkout), else `cwd` itself."""
    cwd = os.path.realpath(cwd)
    found = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if found is not None and found.returncode == 0 and found.stdout.strip():
        common = os.path.realpath(found.stdout.strip())
        if os.path.basename(common) == ".git":
            return os.path.dirname(common)
        top = _git(cwd, "rev-parse", "--show-toplevel")  # a submodule or a separate git directory
        if top is not None and top.returncode == 0 and top.stdout.strip():
            return os.path.realpath(top.stdout.strip())
    return cwd


def _exclude_path(root):
    """The repository's info/exclude file, or None when `root` is not a git repository."""
    found = _git(root, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude")
    if found is None or found.returncode != 0 or not found.stdout.strip():
        return None
    return found.stdout.strip()


def _ignored(root):
    found = _git(root, "check-ignore", "-q", SETTINGS)
    return found is not None and found.returncode == 0


def _find_claude():
    command = paths_module.claude_command()
    found = shutil.which(command)
    if not found:
        raise InstallerError("Claude Code's claude command was not found")
    return found


def read_ledger(paths):
    try:
        with open(paths.workspaces, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise InstallerError(f"{paths.workspaces} is not valid JSON, left untouched ({error})")
    entries = data.get("workspaces") if isinstance(data, dict) else None
    if not isinstance(entries, dict) or not all(isinstance(v, dict) for v in entries.values()):
        raise InstallerError(f"{paths.workspaces} is not a valid ledger, left untouched")
    return entries


def _write_ledger(paths, entries):
    text = json.dumps({"workspaces": entries}, indent=2, sort_keys=True) + "\n"
    write_atomic(paths.workspaces, text.encode("utf-8"))


def _read_settings(root):
    """(path, data, problem): data is None for a missing file; problem says why it is unusable."""
    path = os.path.join(root, SETTINGS)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return path, None, None
    except (OSError, ValueError):
        return path, None, "is not valid JSON"
    if not isinstance(data, dict):
        return path, None, "is not a JSON object"
    permissions = data.get("permissions", {})
    if not isinstance(permissions, dict) or not isinstance(permissions.get("deny", []), list):
        return path, None, "has a permissions.deny that is not a list"
    return path, data, None


def _write_settings(path, data):
    write_atomic(path, (json.dumps(data, indent=2) + "\n").encode("utf-8"), _mode(path))


def _mode(path):
    try:
        return os.stat(path).st_mode & 0o777
    except FileNotFoundError:
        return 0o644


def _read_text(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except FileNotFoundError:
        return ""


def _preserve(subject, reason, word):
    """A step that leaves something alone; `word` is what is not done (updated or removed)."""
    return ("preserve", subject, (reason, word))


def _show_steps(steps, emit, dry_run):
    for verb, subject, why in steps:
        if verb == "preserve":
            reason, word = why
            emit(f"would preserve  {subject} ({reason})" if dry_run else f"preserved, not {word}: {subject} ({reason})")
        else:
            emit(f"{'would ' if dry_run else ''}{verb}  {subject}")


def install(paths: Paths, cwd, *, dry_run=False, confirm=None, emit=print, emit_error=print):
    """Equip the project that holds `cwd`. Returns the exit code."""
    check_locations(paths)
    if read_state(paths) is None:
        emit_error("outfitter is not installed: run outfitter install")
        return 1
    claude = _find_claude()
    root = project_root(cwd)
    ledger = read_ledger(paths)
    old = ledger.get(root, {})
    config = mcp_config(paths)
    digest = config_hash(config)
    server = f"MCP server {SERVER}"
    steps = []

    exists = _run([claude, "mcp", "get", SERVER], root).returncode == 0
    if exists and not old.get("mcp"):
        mcp_action = "preserve"
        steps.append(_preserve(SERVER, NOT_OURS, "updated"))
    else:
        mcp_action = "update" if exists and old["mcp"] != digest else "add" if not exists else None
        if mcp_action:
            steps.append((mcp_action, server, None))

    settings_path, settings, problem = _read_settings(root)
    deny = list((settings or {}).get("permissions", {}).get("deny", []))
    missing = [] if problem else [rule for rule in RULES if rule not in deny]
    if problem:
        steps.append(_preserve(settings_path, problem, "updated"))
    steps += [("add", f"rule {rule} in {settings_path}", None) for rule in missing]

    exclude = _exclude_path(root)
    exclude_text = _read_text(exclude) if exclude else ""
    add_exclude = exclude is not None and not _ignored(root)
    if add_exclude:
        steps.append(("add", f"{SETTINGS} to {exclude}", None))
    kept_exclude = bool(old.get("exclude")) and SETTINGS in exclude_text.splitlines()

    rules = sorted((set(old.get("rules", [])) & set(deny) if not problem else set(old.get("rules", []))) | set(missing))
    changing = [step for step in steps if step[0] != "preserve"]
    status = 1 if any(step[0] == "preserve" for step in steps) else 0

    def entry(mcp):
        found = {"rules": rules, "exclude": kept_exclude or add_exclude}
        if mcp:
            found["mcp"] = mcp
        return found

    if not changing and root in ledger and entry(old.get("mcp")) == old:
        _show_steps(steps, emit, dry_run)
        if not status:
            emit(f"Project {root} is up to date.")
        return status
    if dry_run or confirm is not None:
        _show_steps(steps, emit, True)
        if dry_run:
            emit("Dry run: nothing was changed.")
            return status
        if not confirm():
            emit("Nothing was changed.")
            return 1
        emit("Applying:")

    # Apply in order; a failing step is reported and does not stop the others.
    recorded = old.get("mcp") if mcp_action in (None, "update") else None
    if mcp_action in ("add", "update"):
        ok = True
        if mcp_action == "update":
            gone = _run([claude, "mcp", "remove", "-s", "local", SERVER], root)
            if gone.returncode != 0:
                ok = False
                emit_error(f"claude mcp remove failed: {gone.stderr.strip()}")
        if ok:
            put = _run([claude, "mcp", "add-json", "-s", "local", SERVER, json.dumps(config)], root)
            ok = put.returncode == 0
            if not ok:
                emit_error(f"claude mcp add-json failed: {put.stderr.strip()}")
        if ok:
            recorded = digest
            emit(f"{'added' if mcp_action == 'add' else 'updated'}  {server}")
        else:
            status = 1
    if missing:
        data = settings if settings is not None else {}
        data.setdefault("permissions", {})["deny"] = deny + missing
        _write_settings(settings_path, data)
        for rule in missing:
            emit(f"added  rule {rule} in {settings_path}")
    if add_exclude:
        gap = "" if not exclude_text or exclude_text.endswith("\n") else "\n"
        write_atomic(exclude, (exclude_text + gap + SETTINGS + "\n").encode("utf-8"), _mode(exclude))
        emit(f"added  {SETTINGS} to {exclude}")
    for step in steps:
        if step[0] == "preserve":
            _show_steps([step], emit, False)
    if entry(recorded) != old:
        ledger[root] = entry(recorded)
        _write_ledger(paths, ledger)
    emit(f"Equipped {root}.")
    return status


def uninstall(paths: Paths, cwd, *, dry_run=False, confirm=None, emit=print, emit_error=print):
    """Remove what the ledger says outfitter added to the project. Returns the exit code."""
    check_locations(paths)
    root = project_root(cwd)
    ledger = read_ledger(paths)
    old = ledger.get(root)
    if old is None:
        emit(f"Nothing to remove: outfitter has not equipped {root}.")
        return 0
    steps = []
    claude = None
    mcp_live = False
    if old.get("mcp"):
        claude = _find_claude()
        mcp_live = _run([claude, "mcp", "get", SERVER], root).returncode == 0
        if mcp_live:
            steps.append(("remove", f"MCP server {SERVER}", None))
    settings_path, settings, problem = _read_settings(root)
    recorded = [rule for rule in old.get("rules", []) if rule in RULES]
    deny = list((settings or {}).get("permissions", {}).get("deny", []))
    present = [rule for rule in recorded if rule in deny]
    if recorded and problem:
        steps.append(_preserve(settings_path, problem, "removed"))
    steps += [("remove", f"rule {rule} from {settings_path}", None) for rule in present]
    exclude = _exclude_path(root) if old.get("exclude") else None
    exclude_text = _read_text(exclude) if exclude else ""
    drop_exclude = SETTINGS in exclude_text.splitlines()
    if drop_exclude:
        steps.append(("remove", f"{SETTINGS} from {exclude}", None))
    status = 1 if any(step[0] == "preserve" for step in steps) else 0
    if dry_run or confirm is not None:
        _show_steps(steps, emit, True)
        if dry_run:
            emit("Dry run: nothing was changed.")
            return status
        if not confirm():
            emit("Nothing was changed.")
            return 1
    left = {}
    if mcp_live:
        gone = _run([claude, "mcp", "remove", "-s", "local", SERVER], root)
        if gone.returncode != 0:
            emit_error(f"claude mcp remove failed: {gone.stderr.strip()}")
            left["mcp"] = old["mcp"]
            status = 1
        else:
            emit(f"removed  MCP server {SERVER}")
    if recorded and problem:
        left["rules"] = old["rules"]
    if present:
        data = settings
        permissions = data["permissions"]
        permissions["deny"] = [rule for rule in deny if rule not in present]
        if not permissions["deny"]:
            del permissions["deny"]
        if not permissions:
            del data["permissions"]
        if data:
            _write_settings(settings_path, data)
        else:
            os.remove(settings_path)
        for rule in present:
            emit(f"removed  rule {rule} from {settings_path}")
    if drop_exclude:
        kept = [line for line in exclude_text.splitlines() if line != SETTINGS]
        write_atomic(exclude, ("".join(line + "\n" for line in kept)).encode("utf-8"), _mode(exclude))
        emit(f"removed  {SETTINGS} from {exclude}")
    for step in steps:
        if step[0] == "preserve":
            _show_steps([step], emit, False)
    if left:
        left.setdefault("rules", [])
        left.setdefault("exclude", False)
        ledger[root] = left
    else:
        del ledger[root]
    _write_ledger(paths, ledger)
    emit(f"Removed outfitter from {root}." if not left else f"Left some of outfitter's changes in {root}.")
    return status
