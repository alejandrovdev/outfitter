"""The command line: `outfitter <command>`.

Exit codes: 0 done, 1 refused or something needs attention, 2 the command line is wrong.
This file only reads the command line and prints: what a command does is in the module it
calls.
"""

import argparse
import os
import sys

from . import __version__, browser, installer, paths, workspace

BOOT = (
    "import sys; sys.path.insert(0, sys.argv.pop(1)); "
    "from outfitter.cli import main; sys.exit(main(sys.argv[1:]))"
)
DESCRIPTION = (
    "Equip a project for an agent: study what it needs, find the tools that let an agent do "
    "the work almost on its own, and hand you only what must be yours."
)


def parser():
    root = argparse.ArgumentParser(prog="outfitter", description=DESCRIPTION)
    root.add_argument("--version", action="version", version=f"outfitter {__version__}")
    commands = root.add_subparsers(dest="command", metavar="<command>")

    def command(name, help, purge=False, scope=False):
        sub = commands.add_parser(name, help=help, description=help)
        if scope:
            sub.add_argument(
                "--scope",
                choices=["global", "workspace"],
                default="global",
                help="global: outfitter's skill and state; workspace: one project (default: global)",
            )
            sub.add_argument(
                "--cwd",
                default=".",
                metavar="FOLDER",
                help="the project folder for --scope workspace (default: the current folder)",
            )
        if purge:
            sub.add_argument(
                "--purge", action="store_true", help="also delete outfitter's state folder (it must hold the marker)"
            )
        sub.add_argument("--dry-run", action="store_true", help="show what would change and change nothing")
        sub.add_argument("--yes", action="store_true", help="do not ask for confirmation")

    command("install", "Install outfitter's skill and state, or equip one project.", scope=True)
    command("sync", "Refresh the installed files after an upgrade.")
    command("uninstall", "Remove what outfitter installed.", purge=True, scope=True)

    group = commands.add_parser(
        "browser",
        help="Run outfitter's dedicated browser.",
        description="Run outfitter's dedicated Chrome: its own profile, with a DevTools port on localhost "
        "for the agent. Sign in once in it; your main Chrome is never used.",
    )
    actions = group.add_subparsers(dest="action", metavar="<action>")
    begin = actions.add_parser(
        "start",
        help="Launch the dedicated browser.",
        description="Launch the dedicated browser and record who uses it. Only one session uses it at a time.",
    )
    begin.add_argument("--owner", help="who is using the browser (default: unknown)")
    end = actions.add_parser(
        "stop",
        help="Stop the dedicated browser.",
        description="Stop the dedicated browser and free it for the next session.",
    )
    end.add_argument("--owner", help="stop it only when this is the recorded owner")
    actions.add_parser(
        "status",
        help="Say whether the dedicated browser runs.",
        description="Say whether the dedicated browser runs, its endpoint, profile, owner and start time.",
    )
    return root


def run_browser(args):
    where = paths.from_environment()
    options = dict(emit=print, emit_error=lambda text: print(text, file=sys.stderr))
    try:
        if args.action == "start":
            return browser.start(where, args.owner, **options)
        if args.action == "stop":
            return browser.stop(where, args.owner, **options)
        return browser.status(where, **options)
    except installer.InstallerError as error:
        print(f"outfitter: {error}", file=sys.stderr)
        return 1


def ask():
    return input("Proceed? [Y/n] ").strip().lower() in ("", "y", "yes")


def run_installer(args):
    if not (args.yes or args.dry_run or sys.stdin.isatty()):
        print("outfitter: error: no terminal to confirm: give --yes", file=sys.stderr)
        return 2
    where = paths.from_environment()
    scope = getattr(args, "scope", "global")
    if scope == "workspace":
        if args.purge if hasattr(args, "purge") else False:
            print("outfitter: error: --purge applies to the global scope only", file=sys.stderr)
            return 2
        if not os.path.isdir(args.cwd):
            print(f"outfitter: error: --cwd is not a folder: {args.cwd}", file=sys.stderr)
            return 2
    options = dict(
        dry_run=args.dry_run,
        confirm=None if args.yes else ask,
        emit=print,
        emit_error=lambda text: print(text, file=sys.stderr),
    )
    try:
        if scope == "workspace":
            run = workspace.uninstall if args.command == "uninstall" else workspace.install
            return run(where, args.cwd, **options)
        if args.command == "uninstall":
            return installer.uninstall(where, purge=args.purge, **options)
        return installer.install(where, sync=args.command == "sync", **options)
    except installer.InstallerError as error:
        print(f"outfitter: {error}", file=sys.stderr)
        return 1


def main(argv=None):
    commands = parser()
    try:
        args = commands.parse_args(argv)
        if args.command is None:
            commands.error("name a command")
        if args.command == "browser" and args.action is None:
            commands.error("name an action: start, stop or status")
    except SystemExit as stop:  # argparse exits for --help, --version and usage errors
        return stop.code if isinstance(stop.code, int) else 0
    if args.command == "browser":
        return run_browser(args)
    return run_installer(args)
