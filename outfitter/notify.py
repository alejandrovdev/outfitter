"""Notifications to the phone: a Telegram bot, with a local macOS notice as the fallback.

The bot token lives in the Keychain; the chat id, the update offset and the last sent message
id (none of them secret) live in OUTFITTER_HOME/notify.json. The token is part of every
request URL, so every error goes through `redact` before anyone sees it.
"""

import json
import math
import re
import subprocess
import time
import urllib.request

from . import installer, keychain, paths as paths_module
from .browser import NOT_INSTALLED

TOKEN_FORM = re.compile(r"\d+:[A-Za-z0-9_-]+")
ACCOUNT = keychain.BOT_TOKEN_ACCOUNT
MAX_LINKS = 3
SETUP_WAIT = 120
DEFAULT_WAIT = 600
POLL_SECONDS = 30
ANSWERS = ("done", "cancel")
NOT_SET_UP = "Telegram is not set up"
FALLBACK = "shown as a notification on this Mac."


class TelegramError(Exception):
    def __init__(self, message, token=None):
        super().__init__(redact(message, token))


def redact(text, token):
    text = str(text)
    if token:
        text = text.replace(token, "<token>")
    return text


def seconds(count):
    return "1 second" if count == 1 else f"{count:g} seconds"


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


# Telegram ---------------------------------------------------------------------------------


def call(token, method, payload=None, timeout=15.0):
    """One Bot API request; returns `result`. Errors carry no token."""
    if not TOKEN_FORM.fullmatch(token or ""):
        raise TelegramError(f"{method}: the stored token is not a bot token")
    try:
        request = urllib.request.Request(
            f"{paths_module.telegram_api()}/bot{token}/{method}",
            data=json.dumps(payload or {}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            body = json.load(reply)
    except Exception as error:  # the URL holds the token: nothing raw may escape
        if hasattr(error, "close"):
            error.close()
        code = getattr(error, "code", None)
        reason = f"HTTP {code}" if code else f"{error.__class__.__name__}: {getattr(error, 'reason', error)}"
        raise TelegramError(f"{method}: {reason}", token) from None
    if not isinstance(body, dict) or not body.get("ok"):
        description = body.get("description", "refused") if isinstance(body, dict) else "bad reply"
        raise TelegramError(f"{method}: {description}", token)
    return body.get("result")


def updates(token, offset, timeout):
    """Long-poll getUpdates; the socket waits a little longer than Telegram does."""
    found = call(token, "getUpdates", {"offset": offset, "timeout": timeout}, timeout=timeout + 5)
    return [u for u in found if isinstance(u, dict) and isinstance(u.get("update_id"), int)] if isinstance(found, list) else []


# State ------------------------------------------------------------------------------------


def read_config(paths):
    try:
        with open(paths.notify_file, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_config(paths, config):
    installer.write_atomic(paths.notify_file, (json.dumps(config, indent=2) + "\n").encode(), mode=0o600)


def configured(paths):
    """(token, config) when Telegram is set up, else None."""
    config = read_config(paths)
    token = keychain.read(keychain.SERVICE, ACCOUNT)
    if token and "chat_id" in config:
        return token, config
    return None


# setup ------------------------------------------------------------------------------------


def setup(paths, token, *, emit=print, emit_error=print, wait_seconds=SETUP_WAIT):
    """Check the token, store it, learn the chat id. `token` is typed by the person."""
    token = token.strip()
    if not TOKEN_FORM.fullmatch(token):
        emit_error("outfitter: that is not a bot token (it looks like 123456:ABC-def): nothing was stored")
        return 1
    try:
        call(token, "getMe")
    except TelegramError as error:
        emit_error(f"outfitter: Telegram did not accept the token ({error})")
        return 1
    emit(f"Now send any message to your bot in Telegram. Waiting up to {seconds(wait_seconds)}.")
    chat = offset = None
    deadline = time.monotonic() + wait_seconds
    next_offset = 0
    try:
        while chat is None and time.monotonic() < deadline:
            wait = max(1, min(POLL_SECONDS, math.ceil(deadline - time.monotonic())))
            for update in updates(token, next_offset, wait):
                next_offset = max(next_offset, update["update_id"] + 1)
                found = (update.get("message") or {}).get("chat")
                if isinstance(found, dict) and isinstance(found.get("id"), int):
                    chat, offset = found, next_offset
                    break
    except TelegramError as error:
        emit_error(f"outfitter: Telegram failed while waiting ({error})")
        return 1
    if chat is None:
        emit_error("outfitter: No message reached the bot in time: run outfitter notify setup again")
        return 1
    try:
        keychain.store(keychain.SERVICE, ACCOUNT, token)
    except keychain.KeychainError as error:
        emit_error(f"outfitter: {error}")
        return 1
    name = str(chat.get("first_name") or chat["id"])
    write_config(paths, {"chat_id": chat["id"], "name": name, "offset": offset, "last_message_id": 0})
    emit(f"Telegram is set up: messages go to {name}.")
    return 0


# send -------------------------------------------------------------------------------------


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


def keyboard(links):
    rows = [[{"text": label, "url": url}] for label, url in links]
    rows.append([{"text": "Done", "callback_data": "done"}, {"text": "Cancel", "callback_data": "cancel"}])
    return {"inline_keyboard": rows}


def send(paths, text, links, *, emit=print, emit_error=print):
    if len(links) > MAX_LINKS:
        emit_error(f"outfitter: error: at most {MAX_LINKS} --link buttons")
        return 2
    setup_state = configured(paths)
    reason = NOT_SET_UP
    if setup_state:
        token, config = setup_state
        try:
            sent = call(
                token,
                "sendMessage",
                {"chat_id": config["chat_id"], "text": text, "reply_markup": keyboard(links)},
            )
            config["last_message_id"] = sent["message_id"]
            write_config(paths, config)
            emit("Sent to Telegram.")
            return 0
        except (TelegramError, KeyError, TypeError) as error:
            reason = f"Telegram failed: {error}"
    if local_notice(text, links):
        emit(f"{reason}: {FALLBACK}")
        return 0
    emit_error(f"outfitter: {reason}, and could not show a notification on this Mac")
    return 1


# wait -------------------------------------------------------------------------------------


def _dict(value):
    return value if isinstance(value, dict) else {}


def _answer(update, chat_id, last):
    """The answer in one update, or None when it is not one for us (or malformed)."""
    callback = _dict(update.get("callback_query"))
    if callback:
        message = _dict(callback.get("message"))
        if (
            _dict(message.get("chat")).get("id") == chat_id
            and isinstance(message.get("message_id"), int)
            and message["message_id"] >= last
            and callback.get("data") in ANSWERS
            and isinstance(callback.get("id"), str)
        ):
            return callback["data"], callback["id"]
        return None
    message = _dict(update.get("message"))
    if (
        _dict(message.get("chat")).get("id") == chat_id
        and isinstance(message.get("message_id"), int)
        and message["message_id"] > last
        and isinstance(message.get("text"), str)
        and message["text"]
    ):
        return message["text"], None
    return None


def wait(paths, timeout=DEFAULT_WAIT, *, emit=print, emit_error=print):
    setup_state = configured(paths)
    if not setup_state:
        emit_error(f"outfitter: {NOT_SET_UP}: run outfitter notify setup")
        return 1
    token, config = setup_state
    deadline = time.monotonic() + timeout
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                emit_error(f"No answer within {seconds(timeout)}.")
                return 1
            poll = max(1, min(POLL_SECONDS, math.ceil(remaining)))
            for update in updates(token, config.get("offset", 0), poll):
                config["offset"] = max(config.get("offset", 0), update["update_id"] + 1)
                found = _answer(update, config["chat_id"], config.get("last_message_id", 0))
                fresh = read_config(paths)  # a concurrent send may have changed the rest
                fresh["offset"] = config["offset"]
                write_config(paths, fresh)
                config["last_message_id"] = fresh.get("last_message_id", 0)
                if found:
                    text, callback_id = found
                    if callback_id:
                        try:
                            call(token, "answerCallbackQuery", {"callback_query_id": callback_id})
                        except TelegramError:
                            pass  # the answer itself arrived; the button spinner is cosmetic
                    emit(text)
                    return 0
    except TelegramError as error:
        emit_error(f"outfitter: Telegram failed while waiting ({error})")
        return 1


# status -----------------------------------------------------------------------------------


def status(paths, *, emit=print, emit_error=print):
    state = configured(paths)
    if state:
        config = state[1]
        emit("Telegram: set up")
        emit(f"Chat: {config.get('name', config['chat_id'])} ({config['chat_id']})")
        emit("Fallback: a notification on this Mac, when Telegram is unreachable")
    else:
        emit("Telegram: not set up (run outfitter notify setup)")
        emit("Fallback: a notification on this Mac")
    return 0
