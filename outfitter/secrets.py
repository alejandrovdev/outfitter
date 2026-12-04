"""The secret hand-off: a value goes to the Keychain or a `.env` without passing through the chat.

`set` takes a value typed in the terminal, `capture` reads it from a page of the dedicated
browser, `export` copies it from the Keychain to a `.env`. None of them prints the value: it
lives only in memory, in the Keychain and in the `.env` that was asked for.
"""

import json
import os
import re
import subprocess
import time

from . import browser, cdp, keychain
from .installer import write_atomic

KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
DEFAULT_TIMEOUT = 10.0
POLL_INTERVAL = 0.2

# The page-side scripts. The selector is always appended as a JSON string literal (json.dumps).
CLICK = (
    "/* outfitter:click */(function(sel){var e=document.querySelector(sel);"
    "if(!e){return false;}e.click();return true;})"
)
READ = (
    "/* outfitter:read */(function(sel){var e=document.querySelector(sel);"
    "if(!e){return {found:false,value:\"\"};}"
    "var t=e.tagName,v=(t===\"INPUT\"||t===\"TEXTAREA\")?e.value:e.textContent;"
    "return {found:true,value:String(v==null?\"\":v).trim()};})"
)


class SecretError(Exception):
    pass


def literal(text):
    return json.dumps(text)


UNSAFE = frozenset('"\\$`\r\n\0')
UNSAFE_MESSAGE = "this value cannot be written safely to a .env file; keep it in the Keychain only"


def check_value(value):
    """A value a shell and a dotenv loader read back the same inside double quotes."""
    if any(char in UNSAFE for char in value):
        raise SecretError(UNSAFE_MESSAGE)


def quote(value):
    return f'"{value}"'


def check_env(path, key):
    """Refuse a bad key or a symlinked target before anything is stored."""
    path = os.path.abspath(path)
    if not KEY_PATTERN.match(key or ""):
        raise SecretError("--key must be a variable name: letters, digits and underscores, not starting with a digit")
    if os.path.islink(path):
        raise SecretError(f"{path} is a symbolic link; refused")
    if os.path.isdir(path):
        raise SecretError(f"{path} is a folder")


def _not_ignored(path):
    folder = os.path.dirname(os.path.abspath(path))
    try:
        done = subprocess.run(
            ["git", "-C", folder, "check-ignore", "-q", "--", os.path.abspath(path)],
            capture_output=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 1


def write_env(path, key, value, emit_error=print):
    """Write KEY="value" into the file: replace its line or append, keep everything else, mode 0600."""
    path = os.path.abspath(path)
    check_env(path, key)
    check_value(value)
    try:
        with open(path, "rb") as handle:
            text = handle.read().decode("utf-8", errors="surrogateescape")
    except FileNotFoundError:
        text = ""
    except OSError as error:
        raise SecretError(f"cannot read {path}: {error.__class__.__name__}") from None
    pattern = re.compile(rf"^(\s*)(export\s+)?{re.escape(key)}\s*=")
    out, replaced = [], False
    for line in text.splitlines(keepends=True):
        match = pattern.match(line)
        if match:
            out.append(f"{match.group(1)}{match.group(2) or ''}{key}={quote(value)}\n")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        if out and not out[-1].endswith(("\n", "\r")):
            out[-1] += "\n"
        out.append(f"{key}={quote(value)}\n")
    try:
        write_atomic(path, "".join(out).encode("utf-8", errors="surrogateescape"), 0o600)
    except OSError as error:
        raise SecretError(f"cannot write {path}: {error.__class__.__name__}") from None
    if _not_ignored(path):
        emit_error(f"{path} is not ignored by git: add it to .gitignore")


def _store(service, account, value, env, key, emit, emit_error):
    try:
        if env is not None:
            env = os.path.abspath(env)
            check_env(env, key)
            check_value(value)
        keychain.store(service, account, value)
        emit(f"Stored {service}/{account} in the Keychain ({len(value)} characters).")
        if env is not None:
            write_env(env, key, value, emit_error)
            emit(f"Wrote {key} to {env} (mode 0600).")
    except (keychain.KeychainError, SecretError) as error:
        emit_error(str(error))
        return 1
    return 0


def set_secret(prompt, service, account, env=None, key=None, *, emit=print, emit_error=print):
    """Store a typed value. `prompt(label)` returns what the person typed."""
    first = prompt("Value: ")
    second = prompt("Value again: ")
    if first != second:
        emit_error("the two entries differ: nothing was stored")
        return 1
    return _store(service, account, first, env, key, emit, emit_error)


def _pick(pages, url):
    for page in pages:
        if url is None or url in str(page.get("url", "")):
            return page
    return None


def capture(
    paths,
    service,
    account,
    selector,
    click=None,
    url=None,
    timeout=DEFAULT_TIMEOUT,
    env=None,
    key=None,
    *,
    emit=print,
    emit_error=print,
    sleep=time.sleep,
):
    """Read the value of an element of a page of the dedicated browser into the Keychain."""
    env = os.path.abspath(env) if env is not None else None
    record = browser.running_record(paths)
    if record is None:
        emit_error("the browser is not running: outfitter browser start")
        return 1
    try:
        if env is not None:
            check_env(env, key)
        pages = cdp.list_pages(record["port"])
        page = _pick(pages, url)
        if page is None:
            emit_error("no open page matches --url" if url is not None else "the browser has no open page")
            return 1
        with cdp.Connection(page.get("webSocketDebuggerUrl", ""), page.get("url", "")) as connection:
            if click is not None:
                if connection.evaluate(f"{CLICK}({literal(click)})") is not True:
                    emit_error("no element matches --click; nothing was stored")
                    return 1
            deadline = time.monotonic() + timeout
            found = False
            while True:
                answer = connection.evaluate(f"{READ}({literal(selector)})", max(1.0, deadline - time.monotonic()))
                if isinstance(answer, dict) and answer.get("found") is True:
                    found = True
                    value = answer.get("value")
                    if isinstance(value, str) and value:
                        break
                if time.monotonic() >= deadline:
                    reason = "stayed empty" if found else "was not found"
                    emit_error(f"the element of --selector {reason} within {timeout:g} seconds; nothing was stored")
                    return 1
                sleep(POLL_INTERVAL)
    except (cdp.CdpError, SecretError) as error:
        emit_error(str(error))
        return 1
    return _store(service, account, value, env, key, emit, emit_error)


def export(service, account, env, key, *, emit=print, emit_error=print):
    """Copy a Keychain item into a .env."""
    env = os.path.abspath(env)
    try:
        check_env(env, key)
    except SecretError as error:
        emit_error(str(error))
        return 1
    value = keychain.read(service, account)
    if value is None:
        emit_error(f"no Keychain item for {service}/{account}")
        return 1
    try:
        write_env(env, key, value, emit_error)
    except SecretError as error:
        emit_error(str(error))
        return 1
    emit(f"Wrote {key} to {env} (mode 0600).")
    return 0
