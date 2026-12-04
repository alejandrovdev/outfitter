"""The global installer: install, sync and uninstall outfitter's own files.

Outfitter owns two places and touches nothing else: its state folder (OUTFITTER_HOME) and the
skill folder `<OUTFITTER_SKILLS_DIR>/outfitter/`. The state folder holds a `.outfitter` marker,
`state.json` (the version and the SHA-256 of every file installed) and `backups/`. A file is
replaced or removed only when its bytes still match the ledger; any other file is preserved.
"""

import datetime
import hashlib
import json
import os
import shutil
import tempfile

from . import __version__, keychain
from .paths import Paths

KEEP_BACKUPS = 5
CHANGED = "changed outside outfitter"


class InstallerError(Exception):
    """Something outfitter refuses to go on with; the message says why."""


def sha256(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def write_atomic(path, data, mode=0o644):
    """Write to a temporary file in the same folder, then replace the target. A symbolic link at
    `path` is followed (the file it points to is replaced, the link stays)."""
    path = os.path.realpath(path)
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=folder, prefix=".outfitter-")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        if os.path.lexists(temporary):
            os.remove(temporary)
        raise


def read_state(paths):
    """The ledger as a dict, None when outfitter is not installed."""
    try:
        with open(paths.state, encoding="utf-8") as handle:
            state = json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise InstallerError(f"{paths.state} is not valid JSON, left untouched ({error})")
    if not isinstance(state, dict) or not isinstance(state.get("files", {}), dict):
        raise InstallerError(f"{paths.state} is not a valid ledger, left untouched")
    return state


def _inside(folder, path):
    return os.path.commonpath([folder, path]) == folder and path != folder


def _ledger(paths, state):
    """The ledger entries that lie inside the skill folder; any other entry is ignored."""
    files = (state or {}).get("files", {})
    return {
        path: digest
        for path, digest in files.items()
        if isinstance(path, str)
        and os.path.isabs(path)
        and os.path.normpath(path) == path
        and _inside(paths.skill_dir, path)
    }


def _is_or_holds(folder, path):
    """True when `path` is `folder` or lies inside it."""
    return os.path.commonpath([folder, path]) == folder


def check_locations(paths):
    """Refuse a state folder that could swallow the user's home or the skills folder."""
    home = os.path.realpath(paths.home)
    skills = os.path.realpath(paths.skills)
    user = os.path.realpath(os.path.expanduser("~"))
    reason = None
    if home == os.path.sep:
        reason = "it is the root folder"
    elif home == user:
        reason = "it is your home folder"
    elif _is_or_holds(home, user):
        reason = "it holds your home folder"
    elif _is_or_holds(home, skills):
        reason = "it holds the skills folder"
    elif _is_or_holds(skills, home):
        reason = "it lies inside the skills folder"
    if reason:
        raise InstallerError(f"refusing to use {paths.home} as the state folder: {reason}")


def _refuse_links(paths, targets):
    """Refuse when the skill folder, or a folder between it and a file, is a symbolic link."""
    for target in targets:
        folder = os.path.dirname(target)
        while True:
            if os.path.islink(folder):
                raise InstallerError(f"refusing to touch {folder}: it is a symbolic link")
            if folder == paths.skill_dir or not _inside(paths.skill_dir, folder):
                break
            folder = os.path.dirname(folder)


def _assets(paths):
    if not os.path.isdir(paths.assets):
        raise InstallerError(f"the skill to install is missing: {paths.assets}")
    found = {}
    for folder, dirs, files in os.walk(paths.assets):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(files):
            if name != ".DS_Store":
                full = os.path.join(folder, name)
                found[os.path.relpath(full, paths.assets)] = full
    return found


def _owned_and_unchanged(target, recorded):
    return (
        recorded is not None
        and os.path.isfile(target)
        and not os.path.islink(target)
        and sha256(target) == recorded
    )


class Plan:
    def __init__(self):
        self.actions = []  # (kind, path, source) in order
        self.files = {}  # the ledger once the plan is applied

    def add(self, kind, path, source=None):
        self.actions.append((kind, path, source))

    def paths_of(self, kind):
        return [path for k, path, _ in self.actions if k == kind]

    @property
    def preserved(self):
        return self.paths_of("preserve")

    @property
    def writes_files(self):
        return any(k in ("create", "update", "remove") for k, _, _ in self.actions)


def plan_sync(paths, state):
    """What installing (or syncing) would do, from the assets, the ledger and the disk."""
    ledger = _ledger(paths, state)
    plan = Plan()
    wanted = set()
    assets = _assets(paths)
    _refuse_links(paths, [os.path.join(paths.skill_dir, rel) for rel in assets] + list(ledger))
    for rel, source in sorted(assets.items()):
        target = os.path.join(paths.skill_dir, rel)
        wanted.add(target)
        recorded = ledger.get(target)
        if not os.path.lexists(target):
            plan.add("create", target, source)
            plan.files[target] = sha256(source)
        elif not _owned_and_unchanged(target, recorded):
            plan.add("preserve", target)
            if recorded is not None:
                plan.files[target] = recorded
        elif recorded == sha256(source):
            plan.files[target] = recorded
        else:
            plan.add("update", target, source)
            plan.files[target] = sha256(source)
    for target, recorded in sorted(ledger.items()):
        if target in wanted:
            continue
        if not os.path.lexists(target):
            continue
        if _owned_and_unchanged(target, recorded):
            plan.add("remove", target)
        else:
            plan.add("preserve", target)
            plan.files[target] = recorded
    return plan


def plan_uninstall(paths, state):
    plan = Plan()
    ledger = _ledger(paths, state)
    _refuse_links(paths, list(ledger))
    for target, recorded in sorted(ledger.items()):
        if not os.path.lexists(target):
            continue
        if _owned_and_unchanged(target, recorded):
            plan.add("remove", target)
        else:
            plan.add("preserve", target)
    return plan


def _remove_empty_folders(paths, path):
    """Remove the folders left empty by a removed file, up to and including the skill folder."""
    folder = os.path.dirname(path)
    while folder == paths.skill_dir or _inside(paths.skill_dir, folder):
        try:
            os.rmdir(folder)
        except OSError:
            return
        folder = os.path.dirname(folder)


def _prune_backups(paths):
    try:
        names = sorted(
            n
            for n in os.listdir(paths.backups)
            if os.path.isdir(os.path.join(paths.backups, n)) and not os.path.islink(os.path.join(paths.backups, n))
        )
    except OSError:
        return
    for name in names[:-KEEP_BACKUPS]:
        shutil.rmtree(os.path.join(paths.backups, name))


def _save_backup(paths, stamp, target):
    saved = os.path.join(paths.backups, stamp, os.path.relpath(target, paths.skills))
    with open(target, "rb") as handle:
        write_atomic(saved, handle.read(), os.stat(target).st_mode & 0o777)


def _state_text(files):
    return json.dumps({"version": __version__, "files": files}, indent=2, sort_keys=True) + "\n"


def _apply_install(paths, state, plan):
    if os.path.islink(paths.backups):
        raise InstallerError(f"refusing to touch {paths.backups}: it is a symbolic link")
    os.makedirs(paths.home, exist_ok=True)
    if not os.path.exists(paths.marker):
        write_atomic(paths.marker, b"outfitter state folder\n")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    for kind, target, source in plan.actions:
        if kind == "update":
            _save_backup(paths, stamp, target)
        if kind in ("create", "update"):
            with open(source, "rb") as handle:
                write_atomic(target, handle.read(), os.stat(source).st_mode & 0o777 | 0o600)
        elif kind == "remove":
            os.remove(target)
            _remove_empty_folders(paths, target)
    text = _state_text(plan.files)
    try:
        with open(paths.state, encoding="utf-8") as handle:
            current = handle.read()
    except FileNotFoundError:
        current = None
    if current != text:
        write_atomic(paths.state, text.encode("utf-8"))
    _prune_backups(paths)


WORDS = {"create": "created", "update": "updated", "remove": "removed"}
WOULD = {"create": "would create", "update": "would update", "remove": "would remove"}


def _report(plan, emit, dry_run, preserved_word):
    for kind, path, _ in plan.actions:
        if kind == "preserve":
            if dry_run:
                emit(f"would preserve  {path} ({CHANGED})")
            else:
                emit(f"{preserved_word}: {path} ({CHANGED})")
        elif dry_run:
            emit(f"{WOULD[kind]}  {path}")
        else:
            emit(f"{WORDS[kind]}  {path}")


def _proceed(plan, emit, confirm, dry_run, preserved_word):
    """Show a dry run, or ask first; True when the plan should be applied."""
    if dry_run:
        _report(plan, emit, True, preserved_word)
        emit("Dry run: nothing was changed.")
        return False
    if confirm is not None:
        _report(plan, emit, True, preserved_word)
        if not confirm():
            emit("Nothing was changed.")
            return False
    return True


LEFTOVERS = "it holds files outfitter did not create"


GIT_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX")


def git_environment():
    """The environment for a git call about one folder: nothing in it may point git elsewhere."""
    return {k: v for k, v in os.environ.items() if k not in GIT_VARIABLES}


def _quoted(text):
    return "'" + text.replace("'", "'\\''") + "'"


def NOTIFY_ITEMS(paths):
    """The phone notification settings (the bot token is in the Keychain, removed on purge)."""
    return (paths.notify_file,)


def BROWSER_ITEMS(paths):
    """The dedicated browser's profile, record and logs: outfitter's own items."""
    return (paths.profile, paths.browser_record, paths.logs, paths.browser_output)


def _remove_item(path):
    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def _leftovers(paths):
    own = {os.path.basename(p) for p in (paths.marker, paths.state, paths.backups, *BROWSER_ITEMS(paths), *NOTIFY_ITEMS(paths), paths.workspaces)}
    try:
        return sorted(n for n in os.listdir(paths.home) if n not in own)
    except OSError:
        return []


def _purge_home(paths, emit):
    """Delete outfitter's own items, then the folder if nothing else is in it. True if kept."""
    for item in (paths.backups, *BROWSER_ITEMS(paths), *NOTIFY_ITEMS(paths), paths.workspaces):
        _remove_item(item)
    if keychain.delete(keychain.SERVICE, keychain.BOT_TOKEN_ACCOUNT):
        emit(f"removed  Keychain item {keychain.SERVICE}/{keychain.BOT_TOKEN_ACCOUNT}")
    for item in (paths.state, paths.marker):
        if os.path.lexists(item):
            os.remove(item)
    try:
        os.rmdir(paths.home)
    except OSError:
        emit(f"kept  {paths.home} ({LEFTOVERS})")
        return True
    emit(f"removed  {paths.home}")
    return False


def install(paths: Paths, *, sync=False, dry_run=False, confirm=None, emit=print, emit_error=print):
    """Install the skill, or refresh it (sync). Returns the exit code."""
    check_locations(paths)
    state = read_state(paths)
    if (
        not os.path.lexists(paths.marker)
        and os.path.isdir(paths.home)
        and os.listdir(paths.home)
    ):
        raise InstallerError(
            f"refusing to use {paths.home} as the state folder: it is not empty and has no "
            f"{os.path.basename(paths.marker)} marker"
        )
    if sync and state is None:
        emit_error("outfitter is not installed: run outfitter install")
        return 1
    plan = plan_sync(paths, state)
    current = (state or {}).get("files")
    changed = (
        state is None
        or plan.writes_files
        or state.get("version") != __version__
        or current != plan.files
        or not os.path.exists(paths.marker)
    )
    status = 1 if plan.preserved else 0
    if not changed:
        _report(plan, emit, dry_run, "preserved, not updated")
        if not plan.preserved:
            emit(f"outfitter {__version__} is up to date (global).")
        return status
    if not _proceed(plan, emit, confirm, dry_run, "preserved, not updated"):
        return status if dry_run else 1
    if confirm is not None:
        emit("Applying:")
    _apply_install(paths, state, plan)
    _report(plan, emit, False, "preserved, not updated")
    emit(f"{'Synced' if sync else 'Installed'} outfitter {__version__} (global).")
    return status


def uninstall(paths: Paths, *, purge=False, dry_run=False, confirm=None, emit=print, emit_error=print):
    """Remove what outfitter installed; with purge, its state folder too. Returns the exit code."""
    check_locations(paths)
    if purge and os.path.lexists(paths.home) and not os.path.isfile(paths.marker):
        emit_error(f"outfitter: refusing to purge {paths.home}: it has no {os.path.basename(paths.marker)} marker")
        return 1
    if purge:
        from . import browser, workspace  # imported here: both build on this module

        equipped = sorted(workspace.read_ledger(paths))
        if equipped:
            emit_error("outfitter: refusing to purge: these projects are still equipped; take each back first:")
            for project in equipped:
                emit_error(f"  {project}: outfitter uninstall --scope workspace --cwd {_quoted(project)}")
            return 1

        if browser.running_record(paths) is not None:
            emit_error("outfitter: stop the browser first: outfitter browser stop")
            return 1
    state = read_state(paths)
    plan = plan_uninstall(paths, state)
    if state is None and not purge:
        emit("outfitter is not installed: nothing to remove.")
        return 0
    if dry_run or confirm is not None:
        _report(plan, emit, True, "preserved, not removed")
        if purge and os.path.lexists(paths.home):
            if _leftovers(paths):
                emit(f"would keep  {paths.home} ({LEFTOVERS})")
            else:
                emit(f"would remove  {paths.home}")
        if dry_run:
            emit("Dry run: nothing was changed.")
            return 1 if plan.preserved or (purge and _leftovers(paths)) else 0
        if not confirm():
            emit("Nothing was changed.")
            return 1
    for kind, target, _ in plan.actions:
        if kind == "remove":
            os.remove(target)
            _remove_empty_folders(paths, target)
    try:
        os.rmdir(paths.skill_dir)
    except OSError:
        pass
    if os.path.lexists(paths.state):
        os.remove(paths.state)
    _report(plan, emit, False, "preserved, not removed")
    kept = False
    if purge and os.path.lexists(paths.home):
        kept = _purge_home(paths, emit)
    emit(f"Uninstalled outfitter{' and purged ' + paths.home if purge and not kept else ''}.")
    return 1 if plan.preserved or kept else 0
