"""Notices to this Mac: `notify send` shows a macOS notification, `notify status` says so."""

import shutil
import subprocess

from . import installer, paths as paths_module
from .browser import NOT_INSTALLED

MAX_LINKS = 3
SHOWN = "Shown as a notification on this Mac."


def require_install(paths, emit_error):
    installer.check_locations(paths)
    if installer.read_state(paths) is None:
        emit_error(NOT_INSTALLED)
        return False
    return True


def parse_link(text):
    """`label=url` to (label, url); ValueError when it is not one."""
    label, sep, url = text.partition("=")
    if not sep or not label.strip() or not url.startswith(("https://", "http://")):
        raise ValueError(f"--link must look like <label>=<https url>: {text}")
    return label.strip(), url


def local_notice(text, links):
    """A macOS notification; the text is an argument of the script, never part of its source."""
    body = "\n".join([text, *(f"{label}: {url}" for label, url in links)])
    script = [
        "on run argv",
        'display notification (item 1 of argv) with title "outfitter"',
        "end run",
    ]
    args = [paths_module.osascript_command()]
    for line in script:
        args += ["-e", line]
    args.append(body)
    try:
        done = subprocess.run(args, capture_output=True, text=True, check=False, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def send(paths, text, links, *, emit=print, emit_error=print):
    if len(links) > MAX_LINKS:
        emit_error(f"outfitter: error: at most {MAX_LINKS} --link options")
        return 2
    if local_notice(text, links):
        emit(SHOWN)
        return 0
    emit_error("outfitter: could not show a notification on this Mac (is osascript available?)")
    return 1


def status(paths, *, emit=print, emit_error=print):
    emit("Notices are shown on this Mac, as a macOS notification.")
    found = shutil.which(paths_module.osascript_command())
    emit("osascript: found" if found else "osascript: not found (notices cannot be shown)")
    return 0
