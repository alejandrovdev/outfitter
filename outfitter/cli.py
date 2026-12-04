"""The command line: `outfitter <command>`.

Exit codes: 0 done, 1 refused or something needs attention, 2 the command line is wrong.
This file only reads the command line and prints: what a command does is in the module it
calls.
"""

import argparse
import getpass
import os
import sys

from . import __version__, browser, doctor, hook, installer, notify, paths, probe, secret_run, secrets, workspace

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

    command(
        "install",
        "Install outfitter's skill and state, or equip one project "
        "(the project install also links TECH_STACK.md in the agent instructions when the project has one, "
        "adds ask rules for the actions that always stop and a SessionStart hook that shows the project's "
        "doctor report; the ask rules prompt in every permission mode, bypassPermissions included).",
        scope=True,
    )
    command(
        "sync",
        "Refresh the installed files after an upgrade; with --scope workspace, one project's server, rules and "
        "hook (the same as running the project install again).",
        scope=True,
    )
    command("uninstall", "Remove what outfitter installed.", purge=True, scope=True)

    session = commands.add_parser(
        "hook",
        description="What Claude Code's SessionStart hook runs (reads the hook's JSON on stdin, if any). In an "
        "equipped project that has an executable scripts/doctor it prints that doctor's output (at most 2,000 "
        "characters, one header line first; time limit 10 seconds, OUTFITTER_HOOK_TIMEOUT overrides) as "
        "context for the session, never as a gate. Anything else, an unknown event or a failure: no output, exit 0.",
    )
    session.add_argument("event", nargs="?", default="", help="the event: session-start")

    check = commands.add_parser(
        "doctor",
        help="Check the installation and say how to fix what is wrong.",
        description="Check outfitter's installation (global) or one project (workspace) and print, for "
        "every failed check, the command that fixes it. It changes nothing and starts no server. "
        "Exit 1 when a check fails.",
    )
    check.add_argument(
        "--scope",
        choices=["global", "workspace"],
        default="global",
        help="global: the installation and its programs; workspace: one project (default: global)",
    )
    check.add_argument("--cwd", default=".", metavar="FOLDER", help="the project folder for --scope workspace (default: the current folder)")
    check.add_argument("--json", action="store_true", help='print a list of {"check", "status", "detail", "fix"} objects')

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

    phone = commands.add_parser(
        "notify",
        help="Reach your phone: a Telegram bot, with a notice on this Mac as fallback.",
        description="Send a message to your phone through your own Telegram bot and wait for your "
        "answer. When Telegram is not set up or fails, a notification is shown on this Mac instead.",
    )
    steps = phone.add_subparsers(dest="action", metavar="<action>")
    steps.add_parser(
        "setup",
        help="Connect your Telegram bot (typed token, stored in the Keychain).",
        description="Connect your own Telegram bot: you type its token (never an argument), outfitter "
        "stores it in the macOS Keychain and learns your chat from the first message you send the bot.",
    )
    push = steps.add_parser(
        "send",
        help="Send a message with Done and Cancel buttons.",
        description="Send a message to your phone with a Done and a Cancel button, plus up to three link "
        "buttons. Without Telegram it is shown as a notification on this Mac.",
    )
    push.add_argument("text", help="the message")
    push.add_argument(
        "--link",
        action="append",
        default=[],
        metavar="LABEL=URL",
        help="add a link button (up to three; repeat the option)",
    )
    pull = steps.add_parser(
        "wait",
        help="Wait for your answer (a button or a text message).",
        description="Wait for your answer to the last message: prints done or cancel for a button, or the "
        "text you wrote. Exit 0 on an answer, 1 on timeout.",
    )
    pull.add_argument("--timeout", type=float, default=notify.DEFAULT_WAIT, metavar="SECONDS", help="seconds to wait (default: 600)")
    steps.add_parser(
        "status",
        help="Say whether Telegram is set up.",
        description="Say whether Telegram is set up, which chat it reaches and the fallback in use. "
        "The token is never shown.",
    )

    vault = commands.add_parser(
        "secret",
        help="Move a secret to the Keychain or a .env without printing it.",
        description="Move a secret to the macOS Keychain or a .env file without it passing through the "
        "chat. These commands never print a value: they only confirm where it went.",
    )
    moves = vault.add_subparsers(dest="action", metavar="<action>")

    def target(sub, required_env=False):
        sub.add_argument("--service", required=True, help="the Keychain service name")
        sub.add_argument("--account", required=True, help="the Keychain account name")
        sub.add_argument("--env", metavar="PATH", required=required_env, help="also write the value to this .env file (mode 0600); needs --key")
        sub.add_argument("--key", metavar="KEY", required=required_env, help="the variable name in the .env")

    typed = moves.add_parser(
        "set",
        help="Type a value in the terminal and store it.",
        description="Type a value in the terminal (never as an argument), twice, and store it in the "
        "Keychain and, with --env, in a .env. The value is never printed.",
    )
    target(typed)
    read = moves.add_parser(
        "capture",
        help="Read a value from a page of the dedicated browser and store it.",
        description="Read the value of an element of a page in the dedicated browser (optionally clicking "
        "a reveal button first) and store it in the Keychain and, with --env, in a .env. "
        "The value is never printed.",
    )
    target(read)
    read.add_argument("--selector", required=True, metavar="CSS", help="the element holding the value")
    read.add_argument("--click", metavar="CSS", help="click this element first (for example a reveal button)")
    read.add_argument("--url", metavar="TEXT", help="use the first page whose URL contains this text (default: the first page)")
    read.add_argument(
        "--timeout", type=float, default=secrets.DEFAULT_TIMEOUT, metavar="SECONDS", help="seconds to wait for the value (default: 10)"
    )
    fetch = moves.add_parser(
        "download",
        help="Save a file the page downloads when outfitter clicks an element.",
        description="Click an element of a page in the dedicated browser and save the file it downloads "
        "to --to, at mode 0600, through a private temporary folder that is deleted afterwards. The content "
        "is never printed: only the file name, the path and the size. The file is not stored in the "
        "Keychain (a PEM key has line breaks): it stays a file with mode 0600. Refuses a destination that "
        "exists, is a symbolic link or sits in a missing or symlinked folder.",
    )
    fetch.add_argument("--click", required=True, metavar="CSS", help="the element whose click starts the download")
    fetch.add_argument("--to", required=True, metavar="PATH", help="where to save the file (must not exist yet)")
    fetch.add_argument("--url", metavar="TEXT", help="use the first page whose URL contains this text (default: the first page)")
    fetch.add_argument(
        "--timeout", type=float, default=secrets.DOWNLOAD_TIMEOUT, metavar="SECONDS", help="seconds to wait for the download (default: 60)"
    )
    out = moves.add_parser(
        "export",
        help="Write a Keychain item to a .env.",
        description="Write a Keychain item to a .env file (mode 0600). The value is never printed.",
    )
    target(out, required_env=True)
    run = moves.add_parser(
        "run",
        usage="outfitter secret run --env NAME=<service>/<account> [--env ...] -- <command> [args ...]",
        help="Run a command with Keychain items in its environment.",
        description="Run a command with Keychain items in its environment: each --env NAME=<service>/<account> "
        "is read from the Keychain at run time and set as NAME for the command only. Values never touch a file "
        "or the conversation: no .env is written, and the command's standard output and error come back with "
        "every value replaced by ******** (also when a value is split across reads). Standard input reaches "
        "the command; its exit code is returned (128 plus the signal number when a signal ended it; 127 when "
        "it cannot start). Limits: the command's output is a pipe, not a terminal; a command can still write a "
        "value where the mask does not see it, such as a file or the network.",
    )
    run.add_argument("--env", dest="bindings", action="append", default=[], metavar="NAME=<service>/<account>", help="the variable to set and the Keychain item holding its value (repeatable)")
    run.add_argument("argv", nargs="*", metavar="command", help="the command and its arguments, after --")

    exists = moves.add_parser(
        "check",
        usage="outfitter secret check <service>/<account> [<service>/<account> ...]",
        help="Say whether Keychain items exist, without reading them.",
        description="Check that each <service>/<account> item exists in the Keychain. The value is never read "
        "or printed: only whether the item exists. Exit 0 when every item exists; 1 naming each missing item; "
        "2 for a malformed item.",
    )
    exists.add_argument("items", nargs="*", metavar="<service>/<account>", help="a Keychain item to look for")

    proof = commands.add_parser(
        "probe",
        help="Prove a tool works with one read-only call, and record the result.",
        description="Record whether a tool works before it is recommended. Only the result, the exit code "
        "and the duration are recorded in TECH_STACK.probes.json, never a command's output or arguments. "
        "Make only read-only calls (a version, a whoami, a list): nothing that creates, changes or spends.",
    )
    checks = proof.add_subparsers(dest="action", metavar="<action>")
    trial = checks.add_parser(
        "run",
        usage="outfitter probe run --name <tool> [--timeout SECONDS] [--cwd FOLDER] -- <command> [args ...]",
        help="Run a read-only command with a time limit and record its result.",
        description="Run a command in the project with a time limit. Its input and output pass through "
        "unchanged. Records only the result (ok, fail or timeout), the exit code, the duration and the "
        "program's base name, never the output or the arguments. Returns the command's exit code "
        "(124 on timeout, 127 when it cannot start).",
    )
    trial.add_argument("--name", required=True, metavar="TOOL", help="the tool's name in the record")
    trial.add_argument("--timeout", type=float, default=probe.DEFAULT_TIMEOUT, metavar="SECONDS", help="seconds before the command is stopped (default: 30)")
    trial.add_argument("--cwd", default=".", metavar="FOLDER", help="the project folder (default: the current folder)")
    trial.add_argument("argv", nargs="*", metavar="command", help="the command and its arguments, after --")
    note = checks.add_parser(
        "record",
        help="Record a call only the model can make (an MCP tool).",
        description="Record the result of a call only the model can make, such as an MCP tool. Records the "
        "result and a note of at most 120 characters on one line, never the call's output or arguments: "
        "the file is committed.",
    )
    note.add_argument("--name", required=True, metavar="TOOL", help="the tool's name in the record")
    note.add_argument("--result", required=True, choices=["ok", "fail"], help="whether the call worked")
    note.add_argument("--note", metavar="TEXT", help="up to 120 characters, one line; no output, no arguments")
    note.add_argument("--cwd", default=".", metavar="FOLDER", help="the project folder (default: the current folder)")
    show = checks.add_parser(
        "list",
        help="Print each recorded tool with its result and when.",
        description="Print each recorded tool with its result and when it was probed. Exit 0.",
    )
    show.add_argument("--cwd", default=".", metavar="FOLDER", help="the project folder (default: the current folder)")
    show.add_argument("--json", action="store_true", help="print the record as JSON")
    return root


BOT_FATHER = (
    "To create a bot, open Telegram, talk to @BotFather, send /newbot and follow its questions. "
    "That is your step: BotFather answers with a token. Paste it here; it is not shown."
)


def run_notify(args):
    where = paths.from_environment()
    options = dict(emit=print, emit_error=lambda text: print(text, file=sys.stderr))
    try:
        if not notify.require_install(where, options["emit_error"]):
            return 1
        if args.action == "setup":
            if not sys.stdin.isatty():
                print(
                    "outfitter: notify setup needs a terminal: the bot token is typed, never passed as an argument",
                    file=sys.stderr,
                )
                return 2
            print(BOT_FATHER)
            return notify.setup(where, getpass.getpass("Bot token: "), **options)
        if args.action == "send":
            try:
                links = [notify.parse_link(text) for text in args.link]
            except ValueError as error:
                print(f"outfitter: error: {error}", file=sys.stderr)
                return 2
            return notify.send(where, args.text, links, **options)
        if args.action == "wait":
            return notify.wait(where, args.timeout, **options)
        return notify.status(where, **options)
    except installer.InstallerError as error:
        print(f"outfitter: {error}", file=sys.stderr)
        return 1


def run_secret(args):
    where = paths.from_environment()
    options = dict(emit=print, emit_error=lambda text: print(text, file=sys.stderr))
    if args.action == "check":  # needs only the Keychain, not the install
        return secret_run.check(args.items, emit_error=options["emit_error"])
    if args.action == "run":  # needs only the Keychain, not the install
        return secret_run.run(args.bindings, args.argv, emit_error=options["emit_error"])
    try:
        if not notify.require_install(where, options["emit_error"]):
            return 1
        if args.action == "set":
            if not sys.stdin.isatty():
                print(
                    "outfitter: secret set needs a terminal: the value is typed, never passed as an argument",
                    file=sys.stderr,
                )
                return 2
            return secrets.set_secret(getpass.getpass, args.service, args.account, args.env, args.key, **options)
        if args.action == "capture":
            return secrets.capture(
                where, args.service, args.account, args.selector, args.click, args.url, args.timeout, args.env, args.key, **options
            )
        if args.action == "download":
            return secrets.download(where, args.click, args.to, args.url, args.timeout, **options)
        return secrets.export(args.service, args.account, args.env, args.key, **options)
    except installer.InstallerError as error:
        print(f"outfitter: {error}", file=sys.stderr)
        return 1


def run_probe(args):
    emit_error = lambda text: print(text, file=sys.stderr)
    if args.action == "run":
        return probe.run(args.name, args.argv, args.timeout, args.cwd, emit_error=emit_error)
    if args.action == "record":
        return probe.record(args.name, args.result, args.note, args.cwd, emit_error=emit_error)
    return probe.listing(args.cwd, args.json, emit_error=emit_error)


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


def run_doctor(args):
    if args.scope == "workspace" and not os.path.isdir(args.cwd):
        print(f"outfitter: error: --cwd is not a folder: {args.cwd}", file=sys.stderr)
        return 2
    results = doctor.run(paths.from_environment(), args.scope, args.cwd)
    print(doctor.render(results, args.json))
    return 1 if any(item["status"] == "fail" for item in results) else 0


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
            run = workspace.uninstall if args.command == "uninstall" else workspace.install  # sync = install again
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
        if args.command == "notify" and args.action is None:
            commands.error("name an action: setup, send, wait or status")
        if args.command == "secret":
            if args.action is None:
                commands.error("name an action: set, capture, download, export, run or check")
            if args.action == "check":
                if not args.items:
                    commands.error("name at least one <service>/<account>")
            elif args.action == "run":
                if not args.bindings:
                    commands.error("name at least one --env NAME=<service>/<account>")
                if not args.argv:
                    commands.error("name the command to run after --")
            if args.action not in ("run", "check", "download") and (args.env is None) != (args.key is None):
                commands.error("--env and --key go together")
            if args.action in ("capture", "download") and args.timeout <= 0:
                commands.error("--timeout must be greater than zero")
        if args.command == "probe":
            if args.action is None:
                commands.error("name an action: run, record or list")
            if args.action in ("run", "record") and not probe.valid_name(args.name):
                commands.error(f"--name must match {probe.NAME.pattern}")
            if args.action == "run":
                if not args.argv:
                    commands.error("name the command to run after --")
                if args.timeout <= 0:
                    commands.error("--timeout must be greater than zero")
            if args.action == "record" and args.note is not None and not probe.valid_note(args.note):
                commands.error(f"--note must be one line of at most {probe.NOTE_MAX} characters")
            if not os.path.isdir(args.cwd):
                commands.error(f"--cwd is not a folder: {args.cwd}")
    except SystemExit as stop:  # argparse exits for --help, --version and usage errors
        return stop.code if isinstance(stop.code, int) else 0
    if args.command == "hook":
        return hook.run(args.event, os.getcwd(), sys.stdin)
    if args.command == "doctor":
        return run_doctor(args)
    if args.command == "browser":
        return run_browser(args)
    if args.command == "notify":
        return run_notify(args)
    if args.command == "secret":
        return run_secret(args)
    if args.command == "probe":
        return run_probe(args)
    return run_installer(args)
