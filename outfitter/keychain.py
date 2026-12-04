"""The macOS Keychain, through `security`.

A secret is written to `security -i` on standard input, so it never appears in any process's
arguments. `security` is read from OUTFITTER_SECURITY (default /usr/bin/security).
"""

import re
import subprocess

from . import paths

SERVICE = "outfitter"
BOT_TOKEN_ACCOUNT = "telegram-bot-token"
NAME = re.compile(r"^[A-Za-z0-9._:@-]+$")
FORBIDDEN = ('"', "\\", "\n", "\r", "\0")


class KeychainError(Exception):
    pass


def _run(args, stdin=None):
    try:
        return subprocess.run(
            [paths.security_command(), *args],
            input=stdin,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise KeychainError(f"cannot run security: {error.__class__.__name__}") from None


def validate(text, what):
    if any(c in text for c in FORBIDDEN) or not text:
        raise KeychainError(f"{what} must not be empty or contain a double quote, backslash, line break or NUL")


def validate_name(text, what):
    """Service and account go unquoted in the `security -i` command."""
    if not NAME.fullmatch(text):
        raise KeychainError(f"{what} may only hold letters, digits and . _ : @ -")


def store(service, account, secret):
    """Store (or replace) a generic password; the secret goes in on standard input."""
    validate(secret, "a secret")
    validate_name(service, "the service")
    validate_name(account, "the account")
    command = f'add-generic-password -s {service} -a {account} -U -w "{secret}"\n'
    done = _run(["-i"], stdin=command)
    if done.returncode != 0:
        raise KeychainError(f"security could not store the item (exit {done.returncode})")


def read(service, account):
    """The stored secret, or None when there is none (or security cannot run)."""
    try:
        done = _run(["find-generic-password", "-s", service, "-a", account, "-w"])
    except KeychainError:
        return None
    if done.returncode != 0:
        return None
    return done.stdout.rstrip("\n")


def exists(service, account):
    """True when the item exists. Never asks for the value (no -w) and discards security's output."""
    validate_name(service, "the service")
    validate_name(account, "the account")
    done = _run(["find-generic-password", "-s", service, "-a", account])
    return done.returncode == 0


def delete(service, account):
    """Delete the item. True if one was deleted; a missing item is not an error."""
    try:
        done = _run(["delete-generic-password", "-s", service, "-a", account])
    except KeychainError:
        return False
    return done.returncode == 0
