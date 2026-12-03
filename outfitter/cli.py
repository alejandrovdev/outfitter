"""The command line: `outfitter <command>`.

Exit codes: 0 done, 1 refused or something needs attention, 2 the command line is wrong.
This file only reads the command line and prints: what a command does is in the module it
calls.
"""

import argparse

from . import __version__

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
    root.add_subparsers(dest="command", metavar="<command>")
    return root


def main(argv=None):
    commands = parser()
    try:
        args = commands.parse_args(argv)
        if args.command is None:
            commands.error("name a command")
    except SystemExit as stop:  # argparse exits for --help, --version and usage errors
        return stop.code if isinstance(stop.code, int) else 0
    return 0
