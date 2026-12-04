"""A minimal Chrome DevTools Protocol client, standard library only.

It lists the page targets of the dedicated browser (`GET /json/list`) and talks to one of them
over a WebSocket (RFC 6455) on the local machine: it refuses any debugger address that is not
127.0.0.1 or localhost. Errors name the method, the target's URL without its query string and a
fixed reason, never what the page or the browser said: that text may hold a secret.
"""

import base64
import hashlib
import json
import os
import socket
import struct
import time
import urllib.parse
import urllib.request

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
LOCAL_HOSTS = ("127.0.0.1", "localhost")
MAX_MESSAGE = 16 * 1024 * 1024
DEFAULT_TIMEOUT = 10.0
MAX_EVENTS = 1000

CONTINUATION, TEXT, BINARY, CLOSE, PING, PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class CdpError(Exception):
    pass


class CdpTimeout(CdpError):
    """No reply or event arrived before the deadline."""


def safe_url(url):
    """The URL without user information, query string and fragment."""
    try:
        parts = urllib.parse.urlsplit(str(url))
    except ValueError:
        return "<unreadable url>"
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))


def _get_json(port, path, failure, timeout):
    """GET a JSON document from 127.0.0.1:<port> (no proxy, one total deadline, capped size)."""
    deadline = time.monotonic() + timeout
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        chunks, size = [], 0
        with opener.open(f"http://127.0.0.1:{int(port)}{path}", timeout=timeout) as reply:
            while True:
                if time.monotonic() >= deadline:
                    raise failure
                chunk = reply.read1(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > MAX_MESSAGE:
                    raise failure
        return json.loads(b"".join(chunks))
    except (OSError, ValueError):
        raise failure from None


def list_pages(port, timeout=5.0):
    """The page targets of the browser listening on 127.0.0.1:<port> (no proxy, one total deadline)."""
    failure = CdpError("GET /json/list: the browser did not give a list of pages")
    targets = _get_json(port, "/json/list", failure, timeout)
    if not isinstance(targets, list):
        raise failure
    return [t for t in targets if isinstance(t, dict) and t.get("type") == "page"]


def browser_url(port, timeout=5.0):
    """The debugger address of the browser-level target (`GET /json/version`)."""
    failure = CdpError("GET /json/version: the browser did not give its debugger address")
    version = _get_json(port, "/json/version", failure, timeout)
    address = version.get("webSocketDebuggerUrl") if isinstance(version, dict) else None
    if not isinstance(address, str) or not address:
        raise failure
    return address


def _mask(payload, key):
    return bytes(byte ^ key[index % 4] for index, byte in enumerate(payload))


class Connection:
    """One WebSocket to one target. Use it as a context manager."""

    def __init__(self, ws_url, target_url=None, timeout=DEFAULT_TIMEOUT):
        self.ws_url = str(ws_url)
        self.target = safe_url(target_url if target_url is not None else ws_url)
        self.timeout = timeout
        self.sock = None
        self.buffer = b""
        self.next_id = 0
        self.events = []  # events seen while waiting for a reply, kept for wait_event

    def _error(self, method, reason):
        return CdpError(f"{method} on {self.target}: {reason}")

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.close()

    # -- opening ---------------------------------------------------------------------------

    def connect(self):
        try:
            parts = urllib.parse.urlsplit(self.ws_url)
            host, port = parts.hostname, parts.port or 80
        except ValueError:
            raise self._error("connect", "the debugger address is not valid") from None
        if parts.scheme != "ws" or host not in LOCAL_HOSTS:
            raise self._error("connect", "the debugger address is not on 127.0.0.1 or localhost; refused")
        deadline = time.monotonic() + self.timeout
        try:
            self.sock = socket.create_connection((host, port), timeout=self.timeout)
            key = base64.b64encode(os.urandom(16)).decode()
            path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
            request = (
                f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
                f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            )
            self.sock.sendall(request.encode())
            head = self._read_head(deadline)
        except (OSError, CdpError):
            self.close()
            raise self._error("connect", "the connection failed") from None
        lines = head.decode("latin-1").split("\r\n")
        headers = {}
        for line in lines[1:]:
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()
        expected = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        if " 101" not in lines[0][:12] or headers.get("sec-websocket-accept") != expected:
            self.close()
            raise self._error("connect", "the handshake was refused or its answer was not valid")

    def _read_head(self, deadline):
        while b"\r\n\r\n" not in self.buffer:
            if len(self.buffer) > 16384:
                raise CdpError("handshake too long")
            chunk = self._recv(deadline)
            self.buffer += chunk
        head, _, self.buffer = self.buffer.partition(b"\r\n\r\n")
        return head

    # -- frames ----------------------------------------------------------------------------

    def _recv(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        self.sock.settimeout(remaining)
        chunk = self.sock.recv(65536)
        if not chunk:
            raise ConnectionError
        return chunk

    def _read_exact(self, count, deadline):
        while len(self.buffer) < count:
            self.buffer += self._recv(deadline)
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def _send_frame(self, opcode, payload=b""):
        header = bytes([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header += bytes([0x80 | length])
        elif length < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", length)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", length)
        key = os.urandom(4)
        self.sock.sendall(header + key + _mask(payload, key))

    def _read_frame(self, deadline):
        first, second = self._read_exact(2, deadline)
        fin, opcode = bool(first & 0x80), first & 0x0F
        length = second & 0x7F
        if length == 126:
            (length,) = struct.unpack(">H", self._read_exact(2, deadline))
        elif length == 127:
            (length,) = struct.unpack(">Q", self._read_exact(8, deadline))
        if length > MAX_MESSAGE:
            raise CdpError("message too large")
        key = self._read_exact(4, deadline) if second & 0x80 else None
        payload = self._read_exact(length, deadline)
        return fin, opcode, _mask(payload, key) if key else payload

    def _read_message(self, deadline):
        """The next text message; pings are answered, fragments joined."""
        parts, started, total = [], False, 0
        while True:
            fin, opcode, payload = self._read_frame(deadline)
            if opcode == PING:
                self._send_frame(PONG, payload)
                continue
            if opcode == PONG:
                continue
            if opcode == CLOSE:
                try:
                    self._send_frame(CLOSE, payload[:2])
                except OSError:
                    pass
                raise ConnectionAbortedError
            if opcode in (TEXT, BINARY) and not started:
                parts, started = [payload], True
            elif opcode == CONTINUATION and started:
                parts.append(payload)
            else:
                raise CdpError("unexpected frame")
            total += len(payload)
            if total > MAX_MESSAGE:
                raise CdpError("message too large")
            if fin:
                return b"".join(parts)

    # -- commands --------------------------------------------------------------------------

    def call(self, method, params=None, timeout=None):
        """Send a command and wait for the reply with its id; events are ignored."""
        if self.sock is None:
            raise self._error(method, "not connected")
        self.next_id += 1
        ident = self.next_id
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        try:
            body = json.dumps({"id": ident, "method": method, "params": params or {}})
            self._send_frame(TEXT, body.encode())
            while True:
                try:
                    message = json.loads(self._read_message(deadline))
                except ValueError:
                    continue
                if isinstance(message, dict) and message.get("id") == ident:
                    break
                if isinstance(message, dict) and isinstance(message.get("method"), str) and len(self.events) < MAX_EVENTS:
                    self.events.append(message)
        except TimeoutError:
            raise self._error(method, "no reply in time") from None
        except ConnectionAbortedError:
            raise self._error(method, "the browser closed the connection") from None
        except (OSError, CdpError):
            raise self._error(method, "the connection failed") from None
        if "error" in message:
            code = message["error"].get("code") if isinstance(message["error"], dict) else None
            suffix = f" (code {code})" if isinstance(code, int) else ""
            raise self._error(method, f"the browser reported an error{suffix}")
        result = message.get("result")
        return result if isinstance(result, dict) else {}

    def wait_event(self, method, predicate=None, timeout=None):
        """The params of the next event named `method` for which predicate(params) holds.

        Events kept while a command waited for its reply count first; pings are answered while
        waiting; everything else is skipped. One deadline for the whole wait.
        """
        if self.sock is None:
            raise self._error(method, "not connected")
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)

        def matches(message):
            params = message.get("params")
            params = params if isinstance(params, dict) else {}
            return message.get("method") == method and (predicate is None or bool(predicate(params))), params

        try:
            while self.events:
                found, params = matches(self.events.pop(0))
                if found:
                    return params
            while True:
                try:
                    message = json.loads(self._read_message(deadline))
                except ValueError:
                    continue
                if isinstance(message, dict):
                    found, params = matches(message)
                    if found:
                        return params
        except TimeoutError:
            raise CdpTimeout(f"{method} on {self.target}: no event in time") from None
        except ConnectionAbortedError:
            raise self._error(method, "the browser closed the connection") from None
        except (OSError, CdpError):
            raise self._error(method, "the connection failed") from None

    def evaluate(self, expression, timeout=None):
        """Run JavaScript in the page and return its value."""
        result = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True}, timeout)
        if "exceptionDetails" in result:
            raise self._error("Runtime.evaluate", "the expression raised an exception")
        inner = result.get("result")
        return inner.get("value") if isinstance(inner, dict) else None

    def close(self):
        if self.sock is None:
            return
        try:
            self._send_frame(CLOSE, struct.pack(">H", 1000))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass
        self.sock = None
