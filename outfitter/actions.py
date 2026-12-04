"""GitHub Actions usage, and the rule that skips the runners near the plan's included amount.

Workflows skip every job while the repository variable `RUNNERS` is `off`, and a skipped job
counts as passed, so merges then rely on the local checks. `outfitter actions status` reads this
month's usage of the signed-in account; `outfitter actions apply` sets the variable: `off` at or
above the threshold, back to `on` below it, and only where outfitter turned it off. What it
turned off is in `OUTFITTER_HOME/actions.json`:

    {"checked": "<UTC time>", "last": {"percent": 2.0, "included": 12},
     "runners_off": {"<owner>/<name>": {"at": "<UTC time>", "percent": 96.0}}}

Everything goes through `gh` (OUTFITTER_GH names it). Included compute is in dollars, standard
runners are free in public repositories, and the billing discount mixes both, so only the gross
amount of private repositories counts. A repository counts by its visibility today; one that no
longer exists counts, to be conservative.
"""

import fcntl
import json
import os
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone

from . import paths as paths_module
from .installer import InstallerError, write_atomic

INCLUDED = {"free": 12, "pro": 18}  # dollars of included compute a month, by plan
THRESHOLD = 95.0
CHECK_EVERY = timedelta(hours=6)
HOOK_TIMEOUT = 8.0  # for the background refresh, not for the session
VARIABLE = "RUNNERS"
ACCOUNTS = "user" + "s"  # the REST collection of accounts
SCOPE_FIX = "gh auth refresh -h github.com -s user"
STAMP = "%Y-%m-%dT%H:%M:%SZ"
REMOTE = re.compile(
    r"^(?:https?://(?:[^@/]+@)?github\.com/|(?:ssh://)?git@github\.com[:/])([^/\s]+)/([^/\s]+?)(?:\.git)?/?$"
)


class ActionsError(Exception):
    """Something that stops the check; the message says why and what to do."""

    def __init__(self, message, cacheable=False):
        super().__init__(message)
        self.cacheable = cacheable  # a timeout is remembered, so a slow network is not tried at every start


def now_stamp(now=None):
    return (now or datetime.now(timezone.utc)).strftime(STAMP)


def _parse(text):
    try:
        return datetime.strptime(text, STAMP).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


class Gh:
    """The GitHub CLI. With a timeout, every call shares one deadline."""

    def __init__(self, timeout=None):
        self.deadline = time.monotonic() + timeout if timeout else None

    def run(self, *argv):
        left = None if self.deadline is None else self.deadline - time.monotonic()
        if left is not None and left <= 0:
            raise ActionsError("timed out reading GitHub", cacheable=True)
        try:
            done = subprocess.run(
                [paths_module.gh_command(), *argv],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=left,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ActionsError("timed out reading GitHub", cacheable=True)
        except OSError:
            raise ActionsError("gh was not found: install GitHub's CLI (brew install gh) and run gh auth login")
        if done.returncode != 0:
            text = (done.stderr.strip() or done.stdout.strip()).splitlines()
            said = text[0] if text else f"exit {done.returncode}"
            if "gh auth login" in " ".join(text):
                raise ActionsError("gh is not signed in: run gh auth login")
            raise ActionsError(f"gh {' '.join(argv[:2])} failed: {said}")
        return done.stdout

    def api(self, path, *extra):
        return self.run("api", path, *extra)

    def failed(self, *argv):
        """The failure's message, or None when the call worked."""
        try:
            self.run(*argv)
        except ActionsError as error:
            return str(error)
        return None


# --- the record ------------------------------------------------------------------------------


def read_record(paths):
    try:
        with open(paths.actions, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise ActionsError(f"{paths.actions} is not valid JSON, left untouched ({error})")
    off = data.get("runners_off", {}) if isinstance(data, dict) else None
    if not isinstance(off, dict) or not all(isinstance(v, dict) for v in off.values()):
        raise ActionsError(f"{paths.actions} is not a valid record, left untouched")
    return data


def write_record(paths, record):
    write_atomic(paths.actions, (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8"))


# --- the usage -------------------------------------------------------------------------------


def _money(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def usage(gh, included=None, now=None):
    """This month's (UTC) standing: {"login", "plan", "included", "private_gross", "percent", "repositories"}."""
    now = now or datetime.now(timezone.utc)
    try:
        who = json.loads(gh.api("/user"))
        login, plan = who["login"], (who.get("plan") or {}).get("name", "")
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ActionsError("gh did not say who is signed in: run gh auth login")
    if included is None:
        included = INCLUDED.get(str(plan).lower())
        if included is None:
            raise ActionsError(f"the plan {plan!r} has no known included amount: give --included DOLLARS")
    try:
        text = gh.api(f"/{ACCOUNTS}/{login}/settings/billing/usage?year={now.year}&month={now.month}")
    except ActionsError as error:
        if "404" in str(error) or "Not Found" in str(error):
            raise ActionsError(f"GitHub refused the usage: the token needs the user scope: run {SCOPE_FIX}")
        raise
    try:
        items = json.loads(text)["usageItems"]
    except (ValueError, KeyError, TypeError):
        raise ActionsError("GitHub's usage answer was not understood")
    gross = {}
    for entry in items if isinstance(items, list) else []:
        if isinstance(entry, dict) and entry.get("product") == "actions":
            name = entry.get("repositoryName") or "(no repository)"
            gross[name] = gross.get(name, 0.0) + _money(entry.get("grossAmount"))
    repositories = [{"name": name, "private": is_private(gh, login, name) is not False, "gross": round(total, 2)} for name, total in sorted(gross.items())]
    private = round(sum(r["gross"] for r in repositories if r["private"]), 2)
    return {
        "login": login,
        "plan": plan,
        "included": included,
        "private_gross": private,
        "percent": round(private / included * 100, 2),
        "repositories": repositories,
    }


def is_private(gh, login, name, owner=None):
    """True or False by the repository's visibility today; None when it cannot be read (it is gone)."""
    try:
        said = gh.api(f"repos/{owner or login}/{name}", "-q", ".private").strip()
    except ActionsError as error:
        if "not found" in str(error).lower() or "404" in str(error):
            return None
        raise
    return said == "true"


def status(paths, gh, included=None):
    standing = usage(gh, included)
    record = read_record(paths)
    return {**standing, "threshold": THRESHOLD, "runners_off": sorted(record.get("runners_off", {}))}


def money(value):
    return f"${value:.2f}"


def status_text(found):
    lines = [
        f"GitHub Actions this month: {found['percent']:g}% of the included compute "
        f"({money(found['private_gross'])} of ${found['included']:g}, {found['login']}, plan {found['plan']})"
    ]
    for repo in found["repositories"]:
        lines.append(f"  {repo['name']:<24}{'private' if repo['private'] else 'public':<9}{money(repo['gross'])}")
    if found["runners_off"]:
        lines.append("Runners turned off by outfitter: " + ", ".join(found["runners_off"]))
    return "\n".join(lines)


# --- apply -----------------------------------------------------------------------------------


def origin(root):
    """owner/name of the project's GitHub origin, or None."""
    from .workspace import _git

    done = _git(root, "remote", "get-url", "origin")
    if done is None or done.returncode != 0:
        return None
    found = REMOTE.match(done.stdout.strip())
    return f"{found.group(1)}/{found.group(2)}" if found else None


def _ledger(paths):
    from .workspace import read_ledger

    try:
        return list(read_ledger(paths))
    except InstallerError as error:
        raise ActionsError(str(error))


def apply(paths, gh, threshold=THRESHOLD, dry_run=False, included=None):
    """Set RUNNERS where the usage says. Returns {"percent", "included", "lines", "errors"}."""
    standing = usage(gh, included)
    percent, login = standing["percent"], standing["login"]
    record = read_record(paths)
    off = dict(record.get("runners_off", {}))
    lines, errors = [], []
    stamp = now_stamp()
    verb = "would set" if dry_run else "set"

    def put(repo, value):
        if dry_run:
            return True
        failure = gh.failed("variable", "set", VARIABLE, "--body", value, "--repo", repo)
        if failure:
            errors.append(f"{repo}: {failure}")
        return failure is None

    if percent >= threshold:
        lines.append(f"Actions at {percent:g}% of ${standing['included']:g}, at or above {threshold:g}%: skipping the runners")
        for root in _ledger(paths):
            repo = origin(root)
            if repo is None:
                lines.append(f"left alone {root}: no GitHub remote")
                continue
            owner, name = repo.split("/", 1)
            if owner.lower() != login.lower():
                lines.append(f"left alone {repo}: another account's repository")
            elif repo in off:
                lines.append(f"left alone {repo}: already off by outfitter")
            elif is_private(gh, login, name, owner) is False:
                lines.append(f"left alone {repo}: public, its runners cost nothing")
            elif _value(gh, repo) == "off":
                lines.append(f"left alone {repo}: RUNNERS is already off (not set by outfitter)")
            elif put(repo, "off"):
                lines.append(f"{verb} {VARIABLE}=off on {repo}")
                off[repo] = {"at": stamp, "percent": percent}
    else:
        lines.append(f"Actions at {percent:g}% of ${standing['included']:g}, below {threshold:g}%")
        for repo in sorted(off):
            if put(repo, "on"):
                lines.append(f"{verb} {VARIABLE}=on on {repo}")
                del off[repo]
        if not off and not record.get("runners_off"):
            lines.append("nothing to restore")
    if not dry_run:
        last = {"percent": percent, "included": standing["included"]}
        write_record(paths, {**record, "runners_off": off, "checked": stamp, "last": last})
    return {"percent": percent, "included": standing["included"], "lines": lines, "errors": errors}


def _value(gh, repo):
    try:
        return gh.run("variable", "get", VARIABLE, "--repo", repo).strip()
    except ActionsError:
        return ""


# --- the session-start line ------------------------------------------------------------------


def _timeout():
    try:
        value = float(os.environ.get("OUTFITTER_ACTIONS_TIMEOUT", ""))
    except ValueError:
        return HOOK_TIMEOUT
    return value if value > 0 else HOOK_TIMEOUT


def _worded(percent, included, state):
    base = f"Actions at {int(percent)}% of ${included:g}"
    if percent < THRESHOLD:
        return base
    if state == "automatic":
        return base + ": runners skipped, merges rely on the local checks"
    return base + ": ask the person before running outfitter actions apply"


def _fresh(record):
    checked, last = _parse(record.get("checked")), record.get("last")
    return isinstance(last, dict) and checked is not None and datetime.now(timezone.utc) - checked < CHECK_EVERY


def _spawn(command):
    """Start `command` (a shell string) detached from the session: it outlives the hook and never holds it."""
    subprocess.Popen(
        command,
        shell=True,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def session_note(paths, state, spawn=None):
    """What the session line says about Actions usage: the text between the parentheses. It makes no
    network call and never raises: it shows the remembered figure and, when there is none or it is
    older than six hours, starts `outfitter actions refresh` behind the session."""
    try:
        record = read_record(paths)
        last = record.get("last")
        note = _remembered(last, state) if isinstance(last, dict) else "Actions usage being checked"
        if not _fresh(record):
            from .hook import command_path

            try:
                (spawn or _spawn)(f"{command_path()} actions refresh --state {state}")
            except Exception:  # noqa: BLE001 - the figure on the line is stale, not wrong
                pass
        return note
    except Exception as error:  # noqa: BLE001 - a session start never fails over this
        return f"Actions usage unknown: {error}"


def refresh(paths, state):
    """What the detached refresh does: `automatic` runs apply, `ask` only reads the usage, and either way
    the time and the figure are remembered (a timeout too). One refresh at a time; another that finds the
    lock held does nothing. Never raises."""
    try:
        os.makedirs(os.path.dirname(paths.actions), exist_ok=True)
        with open(paths.actions + ".lock", "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return
            record = read_record(paths)
            if _fresh(record):
                return
            gh = Gh(_timeout())
            try:
                if state == "automatic":
                    apply(paths, gh)
                    return
                standing = usage(gh)
            except ActionsError as error:
                if error.cacheable:
                    write_record(paths, {**record, "checked": now_stamp(), "last": {"unknown": str(error)}})
                return
            last = {"percent": standing["percent"], "included": standing["included"]}
            write_record(paths, {**record, "checked": now_stamp(), "last": last})
    except Exception:  # noqa: BLE001 - it runs unattended
        return


def _remembered(last, state):
    if "unknown" in last:
        return f"Actions usage unknown: {last['unknown']}"
    return _worded(float(last["percent"]), last["included"], state)
