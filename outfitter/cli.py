"""The command line: `outfitter <command>`.

Exit codes: 0 done, 1 refused or something needs attention, 2 the command line is wrong.
This file only reads the command line and prints: what a command does is in the module it
calls.
"""

import argparse
import getpass
import json
import os
import sys

from . import (
    __version__,
    answers,
    browser,
    doctor,
    hook,
    installer,
    notify,
    paths,
    probe,
    screens,
    secret_run,
    secrets,
    ui,
    workflow,
    workspace,
)
from . import actions as gh_actions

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
        return sub

    install = command(
        "install",
        "Install outfitter's skill and state, or equip one project "
        "(the project install also links TECH_STACK.md in the agent instructions when the project has one, "
        "adds ask rules for the actions that always stop and a SessionStart hook that shows the project's "
        "doctor report; the ask rules prompt in every permission mode, bypassPermissions included). "
        "The global install also sets the workflow (see outfitter workflow --help). On a terminal both installs "
        "ask through screens: the global install shows the prerequisites, the workflow checklist (Space cycles a "
        "step through automatic, ask and off) and a confirmation; the project install shows its plan, the "
        "workflow settings for the project and a confirmation. Each screen can be answered with a flag instead "
        "(--workflow answers the workflow screen), --yes takes every starting value and confirms, and without a "
        "terminal --yes is required. Asking changes nothing: the install acts only after the confirmation; "
        "quitting or answering no changes nothing and exits 1. With --yes the global install writes the "
        "defaults when none are saved. The project install, "
        "with the signalbox or porchlight step automatic and that program installed, links the project with "
        "its `init <folder> --yes` and records it (signalbox only in a git repository); the project "
        "uninstall unlinks only what outfitter linked.",
        scope=True,
    )
    install.add_argument(
        "--workflow",
        action="append",
        metavar="STEP=STATE",
        help="set a workflow step (repeatable), answering the workflow screen: STEP is one of "
        + ", ".join(workflow.STEPS)
        + "; STATE is automatic, ask or off. Global: the defaults; with --scope workspace: this project's overrides",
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
        description="What Claude Code's hooks run (they read the hook's JSON on stdin). session-start: in an "
        "equipped project that has an executable scripts/doctor it prints that doctor's output (at most 2,000 "
        "characters, one header line first; time limit 10 seconds, OUTFITTER_HOOK_TIMEOUT overrides) as "
        "context for the session, never as a gate. pre-tool-use (matcher mcp__outfitter-browser__.*): the first "
        "session to call the dedicated browser's tools takes its turn; another session is refused (exit 2, the "
        "holder and how to free it on stderr). session-end: frees the turn the session holds. notification: "
        "while the session holds the turn, shows one notice on this Mac per wait. The turn is guidance between "
        "Claude Code sessions, not a boundary: another program can still attach to the port. Anything else, "
        "an unknown event or a failure: no output, exit 0 (the turn never locks anyone out by accident).",
    )
    session.add_argument("event", nargs="?", default="", help="the event: session-start, pre-tool-use, session-end or notification")

    flow = commands.add_parser(
        "workflow",
        help="Choose which steps of a project's delivery the agent does by itself.",
        description="Each step of the delivery workflow has a state: automatic (the agent does it; the default "
        "of every step), ask (it asks first) or off (it skips it). Steps: "
        + ", ".join(workflow.STEPS)
        + ". The settings are in outfitter's state folder, never in the project: --scope global sets the "
        "defaults, --scope workspace overrides them for one project. signalbox and porchlight apply only when "
        "installed (shown as not installed and treated as off otherwise); with them automatic, the project "
        "install links the project with their init, and porchlight then keeps one ready session per linked "
        "project. A session reads its settings from the session-start line and from "
        "`outfitter workflow show --scope workspace --json`.",
    )
    flow_actions = flow.add_subparsers(dest="action", metavar="<action>")

    def flow_scope(sub):
        sub.add_argument("--scope", choices=["global", "workspace"], default="global", help="global: the defaults; workspace: one project (default: global)")
        sub.add_argument("--cwd", default=".", metavar="FOLDER", help="the project folder for --scope workspace (default: the current folder)")

    flow_show = flow_actions.add_parser(
        "show", help="Print each step's state.", description="Print each step's effective state; a program that is not installed is off."
    )
    flow_scope(flow_show)
    flow_show.add_argument("--json", action="store_true", help='print {"scope", "root", "steps": {step: {"state", "configured", "installed"}}}')
    flow_set = flow_actions.add_parser("set", help="Set one step's state.", description="Set one step to automatic, ask or off.")
    flow_set.add_argument("step", metavar="<step>", help="one of: " + ", ".join(workflow.STEPS))
    flow_set.add_argument("state", metavar="<state>", help="one of: " + ", ".join(workflow.STATES))
    flow_scope(flow_set)
    flow_reset = flow_actions.add_parser(
        "reset",
        help="Back to automatic.",
        description="Global: every default back to automatic. Workspace: drop the project's overrides.",
    )
    flow_scope(flow_reset)

    quota = commands.add_parser(
        "actions",
        help="Read GitHub Actions usage and skip the runners near the plan's included amount.",
        description="Workflows skip every job while the repository variable RUNNERS is off (a skipped job counts as "
        "passed), so merges rely on the local checks. status reads this month's usage (UTC) of the account "
        "signed in to gh; apply sets RUNNERS. Only the gross amount of private repositories counts against the "
        "included compute: standard runners are free in public repositories. Needs gh signed in, with the user "
        "scope (gh auth refresh -h github.com -s user). With the runners workflow step automatic, the "
        "session-start hook starts apply in the background at most every 6 hours and shows the last known figure; "
        "with ask it only reports.",
    )
    quota_actions = quota.add_subparsers(dest="action", metavar="<action>")
    quota_status = quota_actions.add_parser(
        "status",
        help="Print this month's usage against the included compute.",
        description="Print this month's Actions usage: the percentage of the included compute, the private "
        "repositories' gross amount against it, and each repository with its visibility and gross amount. "
        "Changes nothing. Exit 1 when gh is missing, not signed in or lacks the user scope.",
    )
    quota_status.add_argument("--json", action="store_true", help='print {"login", "plan", "included", "private_gross", "percent", "threshold", "repositories": [{"name", "private", "gross"}], "runners_off"}')
    quota_status.add_argument(
        "--included",
        type=float,
        metavar="DOLLARS",
        help="the included compute in dollars (default by plan: free 12, pro 18; any other plan needs it)",
    )
    quota_apply = quota_actions.add_parser(
        "apply",
        help="Set RUNNERS: off at the threshold, back on below it.",
        description="At or above the threshold, set RUNNERS=off on each private repository the signed-in account "
        "owns among the equipped projects (read from their GitHub origin) and record it in "
        "OUTFITTER_HOME/actions.json. Below it (a new month), set RUNNERS=on again, only on the repositories "
        "outfitter recorded; one turned off by hand stays off. Public repositories and another account's are "
        "left alone and said so.",
    )
    quota_apply.add_argument("--threshold", type=float, default=gh_actions.THRESHOLD, metavar="PERCENT", help="the percentage of the included compute at which the runners are skipped (default 95)")
    quota_apply.add_argument("--included", type=float, metavar="DOLLARS", help="the included compute in dollars (default by plan: free 12, pro 18)")
    quota_apply.add_argument("--dry-run", action="store_true", help="show what would change and change nothing")

    quota_refresh = quota_actions.add_parser(
        "refresh",
        help="Used by the session-start hook, in the background; not called by hand.",
        description="What the session-start hook starts in the background (the hook uses it; you do not call it): "
        "check the usage and remember it in actions.json. With --state automatic it also runs apply, with ask it "
        "only reads. Does nothing when another refresh is running or the last check is under 6 hours old. "
        "Always exits 0.",
    )
    quota_refresh.add_argument("--state", choices=["automatic", "ask"], required=True, help="the runners step's state")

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
        description="Launch the dedicated browser and record who uses it. Only one session uses it at a time: in an "
        "equipped project a hook gives the browser's turn to the first Claude Code session that calls its tools "
        "and refuses the others until that session ends or the browser stops. The turn is guidance between "
        "Claude Code sessions, not a boundary: another program can still attach to the port.",
    )
    begin.add_argument("--owner", help="who is using the browser (default: the project, its main checkout)")
    end = actions.add_parser(
        "stop",
        help="Stop the dedicated browser.",
        description="Stop the dedicated browser and free it, and its turn, for the next session.",
    )
    end.add_argument("--owner", help="stop it only when this is the recorded owner")
    actions.add_parser(
        "status",
        help="Say whether the dedicated browser runs.",
        description="Say whether the dedicated browser runs, its endpoint, profile, owner and start time.",
    )

    phone = commands.add_parser(
        "notify",
        help="Show a notice on this Mac.",
        description="Show a notice on this Mac as a macOS notification. The answer to what it asks "
        "comes in the conversation, not through this command.",
    )
    steps = phone.add_subparsers(dest="action", metavar="<action>")
    push = steps.add_parser(
        "send",
        help="Show a notice on this Mac.",
        description="Show a notification on this Mac with the message and up to three links.",
    )
    push.add_argument("text", help="the message")
    push.add_argument(
        "--link",
        action="append",
        default=[],
        metavar="LABEL=URL",
        help="add a link to the notice (up to three; repeat the option)",
    )
    steps.add_parser(
        "status",
        help="Say where notices go.",
        description="Say that notices go to this Mac and whether osascript, which shows them, is found.",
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


def run_notify(args):
    where = paths.from_environment()
    options = dict(emit=print, emit_error=lambda text: print(text, file=sys.stderr))
    try:
        if not notify.require_install(where, options["emit_error"]):
            return 1
        if args.action == "send":
            try:
                links = [notify.parse_link(text) for text in args.link]
            except ValueError as error:
                print(f"outfitter: error: {error}", file=sys.stderr)
                return 2
            return notify.send(where, args.text, links, **options)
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
            return browser.start(where, args.owner or workspace.project_root(os.getcwd()), **options)
        if args.action == "stop":
            return browser.stop(where, args.owner, **options)
        return browser.status(where, **options)
    except installer.InstallerError as error:
        print(f"outfitter: {error}", file=sys.stderr)
        return 1


def run_actions(args):
    where = paths.from_environment()
    if args.action == "refresh":
        gh_actions.refresh(where, args.state)
        return 0
    gh = gh_actions.Gh()
    try:
        if args.action == "status":
            found = gh_actions.status(where, gh, args.included)
            print(json.dumps(found, indent=2) if args.json else gh_actions.status_text(found))
            return 0
        done = gh_actions.apply(where, gh, args.threshold, args.dry_run, args.included)
    except (gh_actions.ActionsError, installer.InstallerError) as error:
        print(f"outfitter: {error}", file=sys.stderr)
        return 1
    print("\n".join(done["lines"]))
    for failure in done["errors"]:
        print(f"outfitter: could not set {gh_actions.VARIABLE} on {failure}", file=sys.stderr)
    return 1 if done["errors"] else 0


def run_workflow(args):
    where = paths.from_environment()
    emit_error = lambda text: print(text, file=sys.stderr)
    root = workspace.project_root(args.cwd) if args.scope == "workspace" else None
    try:
        if args.action == "show":
            found = workflow.effective(where, root)
            print(json.dumps(workflow.as_json(args.scope, root, found), indent=2) if args.json else workflow.as_text(found))
            return 0
        if not notify.require_install(where, emit_error):
            return 1
        if args.action == "set":
            workflow.set_step(where, args.step, args.state, root)
            print(f"{args.step}: {args.state} ({args.scope})")
        else:
            workflow.reset(where, root)
            print(f"workflow reset ({args.scope})")
    except installer.InstallerError as error:
        emit_error(f"outfitter: {error}")
        return 1
    return 0


def run_doctor(args):
    if args.scope == "workspace" and not os.path.isdir(args.cwd):
        print(f"outfitter: error: --cwd is not a folder: {args.cwd}", file=sys.stderr)
        return 2
    results = doctor.run(paths.from_environment(), args.scope, args.cwd)
    print(doctor.render(results, args.json))
    return 1 if any(item["status"] == "fail" for item in results) else 0


def ask():
    return input("Proceed? [Y/n] ").strip().lower() in ("", "y", "yes")


def interactive():
    """Whether a person can answer: standard input is a terminal."""
    return sys.stdin.isatty()


def console():
    """Where the install screens are asked."""
    return ui.Console()


def capture(run):
    """The lines a dry run of an install says, which change nothing: what the screens show."""
    lines = []
    run(lines.append, lines.append)
    return [line for line in lines if not line.startswith("Dry run:")]


def run_screens(args, where, scope):
    """The install through its screens (or `--yes` and the flags): asked first, applied after the
    confirmation, so asking changes nothing. Returns the exit code."""
    flags = args.workflow_flags
    yes = args.yes
    root = workspace.project_root(args.cwd) if scope == "workspace" else None
    if scope == "workspace" and installer.read_state(where) is None:
        print("outfitter is not installed: run outfitter install", file=sys.stderr)
        return 1
    start = installed = lines = checks = None
    if flags or not yes:
        start = workflow.configured(workflow.read(where), root)
        installed = {tool: workflow.installed(tool) for tool in workflow.TOOLS}
    if not yes:
        if scope == "workspace":
            lines = capture(lambda emit, error: workspace.install(where, args.cwd, dry_run=True, emit=emit, emit_error=error))
            steps = screens.project_screens(lines, start, installed, root)
        else:
            lines = capture(lambda emit, error: installer.install(where, dry_run=True, emit=emit, emit_error=error))
            steps = screens.global_screens(doctor.run(where, "global", args.cwd), lines, start, installed)
    else:
        steps = ()
    try:
        found = screens.asked(console(), steps, start or {}, flags, yes)
    except screens.Usage as error:
        print(f"outfitter: error: {error}", file=sys.stderr)
        return 2
    if found is None:
        print("Nothing was changed.")
        return 1
    final = found[answers.WORKFLOW]
    options = dict(emit=print, emit_error=lambda text: print(text, file=sys.stderr))
    if scope == "workspace":
        workflow.save_overrides(where, root, answers.overrides(start, final) if start else {})
        return workspace.install(where, args.cwd, dry_run=False, confirm=None, **options)
    status = installer.install(where, dry_run=False, confirm=None, **options)
    if os.path.isfile(where.marker):
        if flags or not yes:
            workflow.save_defaults(where, final)
        else:
            workflow.ensure_defaults(where)
    return status


def run_installer(args):
    if not (args.yes or args.dry_run or interactive()):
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
        if args.command == "install" and not args.dry_run:
            return run_screens(args, where, scope)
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
    try:
        return _main(argv)
    finally:
        _quiet_closed_stdout()


def _quiet_closed_stdout():
    """When the reader of outfitter's output closed early, point stdout at /dev/null so the
    interpreter's final flush does not print a report of the broken pipe."""
    try:
        sys.stdout.flush()
    except BrokenPipeError:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        os.close(devnull)


def _main(argv=None):
    commands = parser()
    try:
        args = commands.parse_args(argv)
        if args.command is None:
            commands.error("name a command")
        if args.command == "install":
            try:
                args.workflow_flags = answers.parse_workflow(args.workflow)
            except answers.WorkflowFlagError as error:
                commands.error(str(error))
        if args.command == "browser" and args.action is None:
            commands.error("name an action: start, stop or status")
        if args.command == "workflow":
            if args.action is None:
                commands.error("name an action: show, set or reset")
            if args.action == "set":
                if args.step not in workflow.STEPS:
                    commands.error(f"unknown step {args.step!r}: use one of {', '.join(workflow.STEPS)}")
                if args.state not in workflow.STATES:
                    commands.error(f"unknown state {args.state!r}: use one of {', '.join(workflow.STATES)}")
            if args.scope == "workspace" and not os.path.isdir(args.cwd):
                commands.error(f"--cwd is not a folder: {args.cwd}")
        if args.command == "actions":
            if args.action is None:
                commands.error("name an action: status or apply")
            if args.action != "refresh" and args.included is not None and not args.included > 0:
                commands.error("--included must be greater than zero")
            if args.action == "apply" and not 0 < args.threshold <= 100:
                commands.error("--threshold must be above 0 and at most 100")
        if args.command == "notify" and args.action is None:
            commands.error("name an action: send or status")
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
        return hook.run(args.event, os.getcwd(), sys.stdin, emit_error=lambda text: print(text, file=sys.stderr))
    if args.command == "workflow":
        return run_workflow(args)
    if args.command == "actions":
        return run_actions(args)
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
