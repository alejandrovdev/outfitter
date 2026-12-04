#!/usr/bin/env python3
"""Publication guard: refuse configured patterns in a text, in commit messages and in
the lines a change adds.

The patterns come from the GUARD_PATTERNS environment variable, one regular expression
per line (case-insensitive; blank lines and lines starting with '#' are ignored). The
script reports only locations: never a pattern, its number among the findings, or the
matched text. Exit 0: nothing matched. Exit 1: something matched. Exit 2: usage or
configuration error, or an unexpected failure (only its class name is printed).

Lines are split on "\\n" only, never on the other separators Python's str.splitlines
knows, so a form feed, a carriage return or U+2028 cannot hide text or shift line numbers.

Known limit: a binary file, or a text with a NUL byte, is never scanned, because git shows
only a marker for it in a diff.
"""

import argparse
import os
import re
import subprocess
import sys

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def load_patterns():
    lines = [
        line.strip()
        for line in os.environ.get("GUARD_PATTERNS", "").split("\n")
    ]
    active = [line for line in lines if line and not line.startswith("#")]
    if not active:
        fail("guard: no patterns configured")
    compiled = []
    for number, line in enumerate(active, start=1):
        try:
            compiled.append(re.compile(line, re.IGNORECASE))
        except re.error:
            fail(f"guard: pattern {number} is not a valid regular expression")
    return compiled


def fail(message):
    print(message, file=sys.stderr)
    raise SystemExit(2)


def lines_of(text):
    return text.split("\n")


def matches(patterns, line):
    return any(pattern.search(line) for pattern in patterns)


def git(*args):
    result = subprocess.run(
        ["git", "-c", "core.quotepath=off", *args],
        capture_output=True, check=True,
    )
    return result.stdout.decode("utf-8", errors="replace")


def check_text(patterns, label, text):
    return [
        f"{label}:{number}"
        for number, line in enumerate(lines_of(text), start=1)
        if matches(patterns, line)
    ]


def check_commits(patterns, base, head):
    findings = []
    shas = git("log", "--format=%H", f"{base}..{head}").split()
    for sha in shas:
        message = git("show", "-s", "--format=%B", sha)
        for number, line in enumerate(lines_of(message), start=1):
            if matches(patterns, line):
                findings.append(f"commit {sha[:7]}:{number}")
    return findings


def check_diff(patterns, base, head):
    findings = []
    output = git(
        "diff", "--unified=0", "--no-color", "--no-ext-diff", "--no-textconv",
        "--src-prefix=a/", "--dst-prefix=b/", f"{base}...{head}",
    )
    path = None
    number = 0
    in_hunk = False
    for line in lines_of(output):
        if line.startswith("diff --git "):
            in_hunk = False
            path = None
        elif not in_hunk and line.startswith("+++ "):
            target = line[4:].rstrip("\t")
            path = None if target == "/dev/null" else target.removeprefix("b/")
        elif line.startswith("@@"):
            found = HUNK.match(line)
            in_hunk = found is not None
            number = int(found.group(1)) if found else 0
        elif in_hunk and line.startswith("+"):
            if path is not None and matches(patterns, line[1:]):
                findings.append(f"{path}:{number}")
            number += 1
    return findings


def parse(argv):
    parser = argparse.ArgumentParser(prog="guard.py")
    modes = parser.add_subparsers(dest="mode", required=True)
    text = modes.add_parser("text")
    text.add_argument("--name", required=True)
    text.add_argument("file")
    for mode in ("commits", "diff"):
        sub = modes.add_parser(mode)
        sub.add_argument("base")
        sub.add_argument("head")
    return parser.parse_args(argv)


def main(argv):
    args = parse(argv)
    patterns = load_patterns()
    if args.mode == "text":
        with open(args.file, encoding="utf-8", errors="replace", newline="") as handle:
            findings = check_text(patterns, args.name, handle.read())
    elif args.mode == "commits":
        findings = check_commits(patterns, args.base, args.head)
    else:
        findings = check_diff(patterns, args.base, args.head)
    for finding in findings:
        print(finding)
    if findings:
        print(f"guard: {len(findings)} finding(s); fix the content, do not weaken the guard")
        return 1
    return 0


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except SystemExit:
        raise
    except BaseException as error:
        # Never a traceback: it could carry a pattern (a regex error message, a frame).
        print(f"guard: unexpected error: {type(error).__name__}", file=sys.stderr)
        code = 2
    sys.exit(code)
