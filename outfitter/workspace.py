"""The project installer: equip one project for an agent, and take it back.

Outfitter adds three things to a project and records each in `OUTFITTER_HOME/workspaces.json`
(keyed by the project root), so it removes only what it added:

* an MCP server `outfitter-browser` in Claude Code's local scope, run through `claude`;
* the rules `Read(./.env)`, `Read(./.env.*)`, `Read(./**/*.p8)` and `Read(./**/*.pem)` in `permissions.deny` of
  `.claude/settings.local.json`, the rules in ASK_RULES (the actions that always stop) in its `permissions.ask`,
  and the hook entries `SessionStart`, `PreToolUse` (matcher `mcp__outfitter-browser__.*`), `SessionEnd` and
  `Notification`, each running `outfitter hook <event>` (see hook.py);
* the line `.claude/settings.local.json` in the repository's `.git/info/exclude`;
* when the project holds a `TECH_STACK.md`, a pointer block to it, between two markers, in the project's agent
  instruction file (`AGENTS.md`, else `CLAUDE.md`, else a new `AGENTS.md`), recorded with its SHA-256;
* when the workflow settings make signalbox or porchlight automatic and the program is installed, the
  link of the project in it (`<tool> init <root> --yes`), recorded under `links` so that uninstall runs
  `<tool> deinit <root> --yes` only for a link outfitter made.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess

from . import hook as hooks
from . import workflow
from . import paths as paths_module
from .installer import InstallerError, check_locations, git_environment, read_state, write_atomic
from .paths import Paths

PLAYWRIGHT_MCP = "@playwright/mcp@0.0.86"
SERVER = "outfitter-browser"
RULES = ("Read(./.env)", "Read(./.env.*)", "Read(./**/*.p8)", "Read(./**/*.pem)")
# The always-stop actions of the skill that have a recognizable command form; Claude Code asks before
# each one, also in bypassPermissions mode. `gh repo edit` covers a visibility change.
ASK_RULES = (
    "Bash(gh release create:*)",
    "Bash(gh repo delete:*)",
    "Bash(gh repo edit:*)",
    "Bash(git push --force:*)",
    "Bash(git push -f:*)",
    "Bash(npm publish:*)",
)
SETTINGS = ".claude/settings.local.json"
NOT_OURS = "not added by outfitter"
STACK_RECORD = "TECH_STACK.md"
INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md")
STACK_START = "<!-- outfitter:stack -->"
STACK_END = "<!-- /outfitter:stack -->"
STACK_TEXT = (
    "The project's stack is recorded in TECH_STACK.md. Read it before adding a dependency, "
    "and ask the person before adding one it does not list."
)
STACK_REASONS = {
    "edited": "the stack block changed since outfitter added it",
    "foreign": f"stack markers {NOT_OURS}",
    "unsafe": "a symbolic link or not a text file",
}
_BLOCK = re.compile(re.escape(STACK_START) + r".*?" + re.escape(STACK_END), re.S)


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


def is_repository(root):
    """Whether `root` is inside a git working tree."""
    found = _git(root, "rev-parse", "--is-inside-work-tree")
    return found is not None and found.returncode == 0 and found.stdout.strip() == "true"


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
    if not isinstance(permissions.get("ask", []), list):
        return path, None, "has a permissions.ask that is not a list"
    if not isinstance(data.get("hooks", {}), dict):
        return path, None, "has a hooks that is not an object"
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


def _stack_digest(block):
    return hashlib.sha256(block.encode("utf-8")).hexdigest()


def _stack_block(newline):
    return newline.join([STACK_START, STACK_TEXT, STACK_END])


def _stack_file(root, name):
    """(path, text, problem) of an instruction file; text is None when it does not exist."""
    path = os.path.join(root, name)
    if os.path.islink(path):
        return path, None, "is a symbolic link"
    if not os.path.lexists(path):
        return path, None, None
    try:
        with open(path, "rb") as handle:
            return path, handle.read().decode("utf-8"), None
    except (OSError, UnicodeDecodeError):
        return path, None, "is not a readable text file"


def stack_state(root, recorded):
    """How the project's pointer block stands: (state, file name, detail). The states: `none` (no
    TECH_STACK.md), `linked`, `missing` (to add), `edited`, `foreign` (markers outfitter did not add),
    `unsafe` (the instruction file cannot be used)."""
    if not os.path.isfile(os.path.join(root, STACK_RECORD)):
        return "none", None, f"there is no {STACK_RECORD} in the project"
    recorded = recorded if isinstance(recorded, dict) and recorded.get("file") in INSTRUCTION_FILES else None
    if recorded and os.path.lexists(os.path.join(root, recorded["file"])):
        name = recorded["file"]
    else:
        name = next((n for n in INSTRUCTION_FILES if os.path.lexists(os.path.join(root, n))), INSTRUCTION_FILES[0])
    path, text, problem = _stack_file(root, name)
    if problem:
        return "unsafe", name, f"{path} {problem}"
    text = text or ""
    found = _BLOCK.search(text)
    marked = STACK_START in text or STACK_END in text
    if recorded and recorded.get("file") == name and marked:
        if found and _stack_digest(found.group(0)) == recorded.get("block"):
            return "linked", name, path
        return "edited", name, f"{path} holds a stack block that changed since outfitter added it"
    if marked:
        return "foreign", name, f"{path} holds stack markers {NOT_OURS}"
    return "missing", name, f"{path} has no stack block"


def _add_stack(root, name, recorded):
    """Append the pointer block to the instruction file, keeping every other byte; returns the record."""
    path, text, _ = _stack_file(root, name)
    created = text is None
    text = text or ""
    newline = "\r\n" if "\r\n" in text else "\n"
    block = _stack_block(newline)
    lead = "" if not text else newline if text.endswith("\n") else newline * 2
    write_atomic(path, (text + lead + block + newline).encode("utf-8"), _mode(path))
    if not created and isinstance(recorded, dict) and recorded.get("file") == name:
        created = bool(recorded.get("created"))
    return {"file": name, "added": True, "block": _stack_digest(block), "created": created, "lead": lead}


def _remove_stack(root, recorded, dry=False):
    """Remove a recorded, unchanged block (only say so when `dry`). Returns: removed, gone, edited or unsafe."""
    name = recorded.get("file") if isinstance(recorded.get("file"), str) else ""
    if name not in INSTRUCTION_FILES:
        return "gone"
    path, text, problem = _stack_file(root, name)
    if problem:
        return "unsafe"
    found = _BLOCK.search(text or "")
    if found is None:
        return "edited" if text and (STACK_START in text or STACK_END in text) else "gone"
    if _stack_digest(found.group(0)) != recorded.get("block"):
        return "edited"
    before, after = text[: found.start()], text[found.end():]
    lead = recorded.get("lead") if isinstance(recorded.get("lead"), str) else ""
    if lead and before.endswith(lead):
        before = before[: -len(lead)]
    for newline in ("\r\n", "\n"):
        if after.startswith(newline):
            after = after[len(newline):]
            break
    rest = before + after
    if dry:
        return "removed"
    if recorded.get("created") and not rest.strip():
        os.remove(path)
    else:
        write_atomic(path, rest.encode("utf-8"), _mode(path))
    return "removed"


def _preserve(subject, reason, word):
    """A step that leaves something alone; `word` is what is not done (updated or removed)."""
    return ("preserve", subject, (reason, word))


def _show_steps(steps, emit, dry_run):
    for verb, subject, why in steps:
        if verb == "preserve":
            reason, word = why
            emit(f"would preserve  {subject} ({reason})" if dry_run else f"preserved, not {word}: {subject} ({reason})")
        elif verb == "skip":
            emit(f"would skip  {subject}" if dry_run else f"skipped  {subject}")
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
    ask = list((settings or {}).get("permissions", {}).get("ask", []))
    missing_ask = [] if problem else [rule for rule in ASK_RULES if rule not in ask]
    steps += [("add", f"rule {rule} in permissions.ask of {settings_path}", None) for rule in missing_ask]
    hook_actions = {}  # event -> (action, the commands that are ours)
    for event, (event_name, _) in hooks.EVENTS.items():
        wanted = hooks.entry(event)
        commands = hooks.owned(hooks.recorded_command(old, event), event)
        found_hooks = [] if problem else hooks.present(settings or {}, commands, event)
        lookalikes = [] if problem else hooks.foreign(settings or {}, commands, event)
        action = None if problem or found_hooks == [wanted] else "update" if found_hooks else "add"
        if action:
            hook_actions[event] = (action, commands)
            steps.append((action, f"hook {event_name} in {settings_path}", None))
        for other in lookalikes:
            emit(f"preserved: hook {other.get('command')} in {settings_path} ({NOT_OURS})")

    exclude = _exclude_path(root)
    exclude_text = _read_text(exclude) if exclude else ""
    add_exclude = exclude is not None and not _ignored(root)
    if add_exclude:
        steps.append(("add", f"{SETTINGS} to {exclude}", None))
    kept_exclude = bool(old.get("exclude")) and SETTINGS in exclude_text.splitlines()

    old_stack = old.get("stack") if isinstance(old.get("stack"), dict) else None
    stack, stack_name, stack_detail = stack_state(root, old_stack)
    if stack == "missing":
        steps.append(("add", f"stack pointer to {STACK_RECORD} in {os.path.join(root, stack_name)}", None))
    elif stack in ("edited", "foreign", "unsafe"):
        steps.append(_preserve(os.path.join(root, stack_name), STACK_REASONS[stack], "updated"))

    old_links = {t: True for t in workflow.TOOLS if isinstance(old.get("links"), dict) and old["links"].get(t)}
    links = dict(old_links)
    try:
        wanted_tools = [
            t for t, (state, _, there) in workflow.effective(paths, root).items() if t in workflow.TOOLS and state == "automatic" and there
        ]
    except InstallerError as error:
        emit_error(f"outfitter: {error}")
        wanted_tools = []
        steps.append(_preserve(paths.workflow, "cannot be read, so no project is linked", "applied"))
    repository = is_repository(root)
    skipped = [t for t in wanted_tools if workflow.unlinkable(t, repository)]
    to_link = [t for t in wanted_tools if t not in skipped and t not in old_links and not workflow.linked(t, root)]
    steps += [("link", f"project in {t}: {workflow.init_command(t, root)}", None) for t in to_link]
    steps += [("skip", f"link in {t} ({workflow.unlinkable(t, repository)})", None) for t in skipped]

    rules = sorted((set(old.get("rules", [])) & set(deny) if not problem else set(old.get("rules", []))) | set(missing))
    old_asks = {rule for rule in old.get("asks", []) if rule in ASK_RULES}
    asks = sorted((old_asks & set(ask) if not problem else old_asks) | set(missing_ask))
    hook_line = old.get("hook") if problem else hooks.hook_command()
    turn_lines = (
        old.get("hooks") if problem else {event: hooks.hook_command(event) for event in hooks.TURN_EVENTS}
    )
    changing = [step for step in steps if step[0] not in ("preserve", "skip")]
    status = 1 if any(step[0] == "preserve" for step in steps) else 0

    stack_record = old_stack

    def entry(mcp):
        found = {"rules": rules, "exclude": kept_exclude or add_exclude}
        if asks:
            found["asks"] = asks
        if hook_line:
            found["hook"] = hook_line
        if turn_lines:
            found["hooks"] = dict(turn_lines)
        if mcp:
            found["mcp"] = mcp
        if stack_record:
            found["stack"] = stack_record
        if links:
            found["links"] = dict(links)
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
    if missing or missing_ask or hook_actions:
        data = settings if settings is not None else {}
        if missing:
            data.setdefault("permissions", {})["deny"] = deny + missing
        if missing_ask:
            data.setdefault("permissions", {})["ask"] = ask + missing_ask
        for event, (_, commands) in hook_actions.items():
            hooks.add(data, commands, event)
        _write_settings(settings_path, data)
        for rule in missing:
            emit(f"added  rule {rule} in {settings_path}")
        for rule in missing_ask:
            emit(f"added  rule {rule} in permissions.ask of {settings_path}")
        for event, (action, _) in hook_actions.items():
            emit(f"{'added' if action == 'add' else 'updated'}  hook {hooks.EVENTS[event][0]} in {settings_path}")
    if add_exclude:
        gap = "" if not exclude_text or exclude_text.endswith("\n") else "\n"
        write_atomic(exclude, (exclude_text + gap + SETTINGS + "\n").encode("utf-8"), _mode(exclude))
        emit(f"added  {SETTINGS} to {exclude}")
    if stack == "missing":
        stack_record = _add_stack(root, stack_name, old_stack)
        emit(f"added  stack pointer to {STACK_RECORD} in {os.path.join(root, stack_name)}")
    for tool in to_link:
        code, said = workflow.run_tool(tool, ["init", root, "--yes"], root)
        if code == 0:
            links[tool] = True
            emit(f"linked  project in {tool}")
        else:
            status = 1
            emit_error(f"{tool} init failed (exit {code}){': ' + said if said else ''}")
            emit_error(f"to link it yourself, run: {workflow.init_command(tool, root).removesuffix(' --yes')}")
    for step in steps:
        if step[0] in ("preserve", "skip"):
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
    recorded_asks = [rule for rule in old.get("asks", []) if rule in ASK_RULES]
    ask = list((settings or {}).get("permissions", {}).get("ask", []))
    present_asks = [rule for rule in recorded_asks if rule in ask]
    hooks_there = {}  # event -> the recorded command, for each of our entries still in the file
    for event in hooks.EVENTS:
        command = hooks.recorded_command(old, event)
        if command and hooks.present(settings or {}, {command}, event, any_matcher=True):
            hooks_there[event] = {command}
    if (recorded or recorded_asks or old.get("hook") or old.get("hooks")) and problem:
        steps.append(_preserve(settings_path, problem, "removed"))
    steps += [("remove", f"rule {rule} from {settings_path}", None) for rule in present]
    steps += [("remove", f"rule {rule} from permissions.ask of {settings_path}", None) for rule in present_asks]
    steps += [("remove", f"hook {hooks.EVENTS[event][0]} from {settings_path}", None) for event in hooks_there]
    exclude = _exclude_path(root) if old.get("exclude") else None
    exclude_text = _read_text(exclude) if exclude else ""
    drop_exclude = SETTINGS in exclude_text.splitlines()
    if drop_exclude:
        steps.append(("remove", f"{SETTINGS} from {exclude}", None))
    stack = old.get("stack") if isinstance(old.get("stack"), dict) else None
    stack_path = os.path.join(root, stack["file"]) if stack and isinstance(stack.get("file"), str) else None
    outcome = _remove_stack(root, stack, dry=True) if stack else "gone"
    if outcome == "removed":
        steps.append(("remove", f"stack pointer from {stack_path}", None))
    elif outcome in ("edited", "unsafe"):
        steps.append(_preserve(stack_path, STACK_REASONS[outcome], "removed"))
    recorded_links = [t for t in workflow.TOOLS if isinstance(old.get("links"), dict) and old["links"].get(t)]
    to_unlink, stale = [], []
    for tool in recorded_links:
        if not workflow.installed(tool):
            steps.append(_preserve(f"project link in {tool}", f"{tool} is not installed", "removed"))
        elif workflow.linked(tool, root):
            to_unlink.append(tool)
            steps.append(("unlink", f"project in {tool}: {workflow.deinit_command(tool, root)}", None))
        else:
            stale.append(tool)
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
    left_links = {t: True for t in recorded_links if t not in to_unlink and t not in stale}
    for tool in to_unlink:
        code, said = workflow.run_tool(tool, ["deinit", root, "--yes"], root)
        if code == 0:
            emit(f"unlinked  project in {tool}")
        else:
            status = 1
            left_links[tool] = True
            emit_error(f"{tool} deinit failed (exit {code}){': ' + said if said else ''}")
            emit_error(f"to unlink it yourself, run: {workflow.deinit_command(tool, root).removesuffix(' --yes')}")
    if left_links:
        left["links"] = left_links
    if mcp_live:
        gone = _run([claude, "mcp", "remove", "-s", "local", SERVER], root)
        if gone.returncode != 0:
            emit_error(f"claude mcp remove failed: {gone.stderr.strip()}")
            left["mcp"] = old["mcp"]
            status = 1
        else:
            emit(f"removed  MCP server {SERVER}")
    if problem:
        if recorded:
            left["rules"] = old["rules"]
        if recorded_asks:
            left["asks"] = old["asks"]
        if old.get("hook"):
            left["hook"] = old["hook"]
        if old.get("hooks"):
            left["hooks"] = old["hooks"]
    if present or present_asks or hooks_there:
        data = settings
        permissions = data.get("permissions", {})
        for key, gone in (("deny", present), ("ask", present_asks)):
            if gone:
                permissions[key] = [rule for rule in permissions[key] if rule not in gone]
                if not permissions[key]:
                    del permissions[key]
        if not permissions:
            data.pop("permissions", None)
        for event, commands in hooks_there.items():
            hooks.remove(data, commands, event)
        if data or os.path.islink(settings_path):  # a link keeps its target, emptied
            _write_settings(settings_path, data)
        else:
            os.remove(settings_path)
        for rule in present:
            emit(f"removed  rule {rule} from {settings_path}")
        for rule in present_asks:
            emit(f"removed  rule {rule} from permissions.ask of {settings_path}")
        for event in hooks_there:
            emit(f"removed  hook {hooks.EVENTS[event][0]} from {settings_path}")
    if outcome == "removed":
        _remove_stack(root, stack)
        emit(f"removed  stack pointer from {stack_path}")
    elif outcome in ("edited", "unsafe"):
        left["stack"] = stack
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
