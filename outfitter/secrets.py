"""The secret hand-off: a value goes to the Keychain or a `.env` without passing through the chat.

`set` takes a value typed in the terminal, `capture` reads it from a page of the dedicated
browser, `export` copies it from the Keychain to a `.env`, `download` saves a file the page downloads. None of them prints the value: it
lives only in memory, in the Keychain and in the `.env` that was asked for; a downloaded file goes
from a private temporary folder to the path that was asked for, at mode 0600.
"""

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time

from . import browser, cdp, keychain
from .installer import git_environment, write_atomic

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
            env=git_environment(),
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


GUID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
DOWNLOAD_TIMEOUT = 60.0


def check_destination(path):
    """The absolute path for a download, refusing what could be overwritten or redirected."""
    path = os.path.abspath(path)
    folder = os.path.dirname(path)
    if os.path.islink(path):
        raise SecretError(f"{path} is a symbolic link; refused")
    if os.path.lexists(path):
        raise SecretError(f"{path} already exists; refused")
    if os.path.islink(folder):
        raise SecretError(f"{folder} is a symbolic link; refused")
    if not os.path.isdir(folder):
        raise SecretError(f"the folder {folder} does not exist")
    return path


def plain_name(name):
    """A suggested file name made printable: no folders, no control characters."""
    name = os.path.basename(str(name).replace("\\", "/"))
    name = "".join(char for char in name if char.isprintable())
    return name or "download"


def _remaining(deadline):
    return deadline - time.monotonic()


def _wait(connection, method, predicate, deadline):
    if _remaining(deadline) <= 0:
        raise cdp.CdpTimeout("no event in time")
    return connection.wait_event(method, predicate, _remaining(deadline))


def _move(source, destination):
    """Copy in chunks to a new file created at 0600 (never over something), then remove the source."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        read = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise SecretError("the downloaded file could not be read") from None
    with os.fdopen(read, "rb") as origin:
        if not stat.S_ISREG(os.fstat(origin.fileno()).st_mode):
            raise SecretError("the download is not a regular file")
        try:
            out = os.open(destination, flags, 0o600)
        except OSError as error:
            raise SecretError(f"cannot write {destination}: {error.__class__.__name__}") from None
        try:
            with os.fdopen(out, "wb") as target:
                shutil.copyfileobj(origin, target, 1024 * 1024)
                target.flush()
                os.fchmod(target.fileno(), 0o600)
                size = os.fstat(target.fileno()).st_size
        except BaseException:
            if os.path.lexists(destination):
                os.remove(destination)
            raise
    return size


def download(
    paths,
    selector,
    to,
    url=None,
    timeout=DOWNLOAD_TIMEOUT,
    *,
    emit=print,
    emit_error=print,
):
    """Click an element of a page of the dedicated browser and save the file it downloads."""
    record = browser.running_record(paths)
    if record is None:
        emit_error("the browser is not running: outfitter browser start")
        return 1
    folder = None
    try:
        destination = check_destination(to)
        page = _pick(cdp.list_pages(record["port"]), url)
        if page is None:
            emit_error("no open page matches --url" if url is not None else "the browser has no open page")
            return 1
        endpoint = cdp.browser_url(record["port"])
        deadline = time.monotonic() + timeout
        with cdp.Connection(endpoint, "browser") as session:
            folder = tempfile.mkdtemp(prefix="download-", dir=paths.home)
            os.chmod(folder, 0o700)
            try:
                session.call(
                    "Browser.setDownloadBehavior",
                    {"behavior": "allowAndName", "downloadPath": folder, "eventsEnabled": True},
                )
                with cdp.Connection(page.get("webSocketDebuggerUrl", ""), page.get("url", "")) as tab:
                    if tab.evaluate(f"{CLICK}({literal(selector)})") is not True:
                        emit_error("no element matches --click; nothing was downloaded")
                        return 1
                begun = _wait(session, "Browser.downloadWillBegin", lambda p: isinstance(p.get("guid"), str), deadline)
                guid = begun["guid"]
                if not GUID_PATTERN.match(guid):
                    emit_error("the browser named the download in a way outfitter does not accept")
                    return 1
                name = plain_name(begun.get("suggestedFilename", ""))
                done = _wait(
                    session,
                    "Browser.downloadProgress",
                    lambda p: p.get("guid") == guid and p.get("state") in ("completed", "canceled"),
                    deadline,
                )
                if done.get("state") != "completed":
                    emit_error("the download was canceled")
                    return 1
                size = _move(os.path.join(folder, guid), destination)
            finally:
                try:
                    session.call("Browser.setDownloadBehavior", {"behavior": "default"})
                except cdp.CdpError:
                    pass
    except cdp.CdpTimeout:
        emit_error(f"the download did not finish within {timeout:g} seconds")
        return 1
    except (cdp.CdpError, SecretError) as error:
        emit_error(str(error))
        return 1
    finally:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
    emit(f"Saved {name} to {destination} (mode 0600, {size} bytes).")
    if _not_ignored(destination):
        emit_error(f"{destination} is not ignored by git: add it to .gitignore")
    return 0
