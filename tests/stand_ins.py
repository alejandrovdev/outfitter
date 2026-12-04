"""Stand-ins for the things outfitter talks to: the Keychain tool, and osascript."""

import base64
import hashlib
import json
import os
import re
import socketserver
import stat
import struct
import sys
import textwrap
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SECURITY = textwrap.dedent(
    """\
    #!{python}
    import json, os, shlex, sys
    here = os.path.dirname(os.path.abspath(__file__))
    items_file, calls_file = os.path.join(here, "items.json"), os.path.join(here, "calls.jsonl")
    argv, stdin = sys.argv[1:], ""
    if argv == ["-i"]:
        stdin = sys.stdin.read()
        argv = shlex.split(stdin.strip())
        with open(calls_file, "a") as log:
            log.write(json.dumps({{"argv": sys.argv[1:], "stdin": stdin}}) + "\\n")
    else:
        with open(calls_file, "a") as log:
            log.write(json.dumps({{"argv": argv, "stdin": ""}}) + "\\n")
    items = json.load(open(items_file)) if os.path.exists(items_file) else {{}}
    option = lambda name: argv[argv.index(name) + 1] if name in argv else None
    key = "%s/%s" % (option("-s"), option("-a"))
    if argv[0] == "add-generic-password":
        items[key] = option("-w")
    elif argv[0] == "find-generic-password":
        if key not in items:
            sys.exit(44)
        print(items[key])
    elif argv[0] == "delete-generic-password":
        if key not in items:
            sys.exit(44)
        del items[key]
    json.dump(items, open(items_file, "w"))
    """
)

OSASCRIPT = textwrap.dedent(
    """\
    #!{python}
    import json, os, sys
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "osascript.jsonl"), "a") as log:
        log.write(json.dumps(sys.argv[1:]) + "\\n")
    """
)


class LocalServer(ThreadingHTTPServer):
    """A threaded HTTP server on 127.0.0.1 that never looks up its own name.

    HTTPServer.server_bind calls socket.getfqdn, a reverse lookup that can hang for tens
    of seconds on CI runners."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def install_executable(folder, name, template):
    path = Path(folder) / name
    path.write_text(template.format(python=sys.executable))
    path.chmod(0o755)
    return path


class Keychain:
    """The stand-in `security`: items and calls are kept in files next to it."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.executable = install_executable(self.folder, "security", SECURITY)

    def items(self):
        file = self.folder / "items.json"
        return json.loads(file.read_text()) if file.exists() else {}

    def calls(self):
        file = self.folder / "calls.jsonl"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []


class Osascript:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.executable = install_executable(self.folder, "osascript", OSASCRIPT)

    def calls(self):
        file = self.folder / "osascript.jsonl"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []


GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def read_frame(stream):
    """One WebSocket frame from a client: (fin, opcode, masked, payload), None at the end."""
    head = stream.read(2)
    if len(head) < 2:
        return None
    fin, opcode = bool(head[0] & 0x80), head[0] & 0x0F
    masked, length = bool(head[1] & 0x80), head[1] & 0x7F
    if length == 126:
        (length,) = struct.unpack(">H", stream.read(2))
    elif length == 127:
        (length,) = struct.unpack(">Q", stream.read(8))
    key = stream.read(4) if masked else b""
    payload = stream.read(length)
    if masked:
        payload = bytes(byte ^ key[index % 4] for index, byte in enumerate(payload))
    return fin, opcode, masked, payload


def write_frame(stream, opcode, payload=b"", fin=True):
    head = bytes([(0x80 if fin else 0) | opcode])
    if len(payload) < 126:
        head += bytes([len(payload)])
    elif len(payload) < 65536:
        head += bytes([126]) + struct.pack(">H", len(payload))
    else:
        head += bytes([127]) + struct.pack(">Q", len(payload))
    stream.write(head + payload)
    stream.flush()


class Page:
    """A tiny fake page: selector to value, and what a click reveals."""

    def __init__(self, url, values=None, reveal=None, delay=None):
        self.url = url
        self.values = dict(values or {})
        self.reveal = reveal or {}  # selector clicked -> {selector: value} that appear
        self.delay = dict(delay or {})  # selector -> reads that still find nothing
        self.clicked = []


class DevTools:
    """A stand-in DevTools endpoint on 127.0.0.1: /json/version, /json/list and a WebSocket per page.

    It answers Runtime.evaluate by reading the selector out of the JSON literal that ends the
    expression, so a test can also check how the expression was built.
    """

    def __init__(self):
        self.pages = []
        self.expressions = []  # (page index, expression)
        self.frames = []  # (opcode, masked) of every client frame
        self.pongs = []
        self.connections = 0
        self.events = 0  # events sent before each reply
        self.ping = False  # a ping sent before each reply
        self.fragment = False  # the reply split in continuation frames
        self.silent = False  # never reply
        self.flood = None  # (count, size): that many fragments without a final one, then silence
        self.bad_accept = False
        self.fail = None  # "error" or "exception": answer with an error carrying page text
        self.ws_host = "127.0.0.1"
        # The browser-level target: downloads. selector -> {"filename", "content", "outcome"} where the
        # outcome is "completed", "canceled" or "never" (the click starts nothing more).
        self.downloads = {}
        self.browser_calls = []  # (method, params) of every browser-level command
        self.browser_sockets = []
        self.lock = threading.Lock()
        self.folder_modes = []  # the mode of the download folder when it was handed to the browser
        self.started = []  # (guid, path of the file written for it)
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 5

            def do_GET(self):
                path = self.path
                if path == "/json/version":
                    port = stand_in.server.server_address[1]
                    return self.json(
                        {
                            "Browser": "stand-in",
                            "webSocketDebuggerUrl": f"ws://{stand_in.ws_host}:{port}/devtools/browser/stand-in",
                        }
                    )
                if path == "/json/list":
                    port = stand_in.server.server_address[1]
                    targets = [{"id": "w", "type": "service_worker", "url": "chrome://other", "title": "worker"}]
                    for index, page in enumerate(stand_in.pages):
                        targets.append(
                            {
                                "id": str(index),
                                "type": "page",
                                "url": page.url,
                                "title": "Stand-in",
                                "webSocketDebuggerUrl": f"ws://{stand_in.ws_host}:{port}/devtools/page/{index}",
                            }
                        )
                    return self.json(targets)
                match = re.fullmatch(r"/devtools/page/(\d+)", path)
                if match and self.headers.get("Upgrade", "").lower() == "websocket":
                    return self.websocket(int(match.group(1)))
                if path == "/devtools/browser/stand-in" and self.headers.get("Upgrade", "").lower() == "websocket":
                    return self.websocket("browser")
                self.send_error(404)

            def json(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def websocket(self, index):
                stand_in.connections += 1
                key = self.headers["Sec-WebSocket-Key"]
                accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
                if stand_in.bad_accept:
                    accept = "AAAAAAAAAAAAAAAAAAAAAAAAAAA="
                self.wfile.write(
                    (
                        "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                    ).encode()
                )
                self.wfile.flush()
                if index == "browser":
                    stand_in.browser_sockets.append(self.wfile)
                try:
                    while True:
                        frame = read_frame(self.rfile)
                        if frame is None:
                            return
                        fin, opcode, masked, payload = frame
                        stand_in.frames.append((opcode, masked))
                        if opcode == 8:
                            write_frame(self.wfile, 8, payload[:2])
                            return
                        if opcode == 10:
                            stand_in.pongs.append(payload)
                        elif opcode == 1 and fin:
                            self.answer(index, json.loads(payload))
                except OSError:
                    return

            def answer(self, index, message):
                if index == "browser":
                    params = message.get("params", {})
                    stand_in.browser_calls.append((message.get("method"), params))
                    if params.get("downloadPath") and os.path.isdir(params["downloadPath"]):
                        stand_in.folder_modes.append(stat.S_IMODE(os.stat(params["downloadPath"]).st_mode))
                    return stand_in.send(self.wfile, {"id": message["id"], "result": {}})
                if message.get("method") != "Runtime.evaluate" or stand_in.silent:
                    return
                page = stand_in.pages[index]
                expression = message["params"]["expression"]
                stand_in.expressions.append((index, expression))
                if stand_in.flood:
                    count, size = stand_in.flood
                    for number in range(count):
                        write_frame(self.wfile, 1 if number == 0 else 0, b"x" * size, fin=False)
                    return
                reply = {"id": message["id"]}
                if stand_in.fail == "error":
                    reply["error"] = {"code": -32000, "message": "SECRET-PAGE-TEXT"}
                elif stand_in.fail == "exception":
                    reply["result"] = {"exceptionDetails": {"text": "SECRET-PAGE-TEXT"}}
                else:
                    selector = json.loads(re.search(r'\)\((".*")\)\s*$', expression, re.S).group(1))
                    reply["result"] = {"result": {"type": "object", "value": stand_in.evaluate(page, expression, selector)}}
                for number in range(stand_in.events):
                    event = {"method": "Page.loadEventFired", "params": {"timestamp": number}}
                    write_frame(self.wfile, 1, json.dumps(event).encode())
                    write_frame(self.wfile, 1, json.dumps({"id": message["id"] + 1000, "result": {}}).encode())
                if stand_in.ping:
                    write_frame(self.wfile, 9, b"are-you-there")
                data = json.dumps(reply).encode()
                if stand_in.fragment:
                    third = len(data) // 3
                    write_frame(self.wfile, 1, data[:third], fin=False)
                    write_frame(self.wfile, 9, b"mid-message")
                    write_frame(self.wfile, 0, data[third : 2 * third], fin=False)
                    write_frame(self.wfile, 0, data[2 * third :])
                else:
                    write_frame(self.wfile, 1, data)

            def log_message(self, *args):
                pass

        self.server = LocalServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def send(self, stream, body):
        with self.lock:
            try:
                write_frame(stream, 1, json.dumps(body).encode())
            except OSError:
                pass

    def event(self, method, params):
        for stream in list(self.browser_sockets):
            self.send(stream, {"method": method, "params": params})

    def start_download(self, selector):
        """What the browser does when a click starts a download: a file named by a guid, then events."""
        spec = self.downloads[selector]
        setting = [params for method, params in self.browser_calls if method == "Browser.setDownloadBehavior"]
        if not setting or setting[-1].get("behavior") != "allowAndName":
            return
        guid = "guid-" + uuid.uuid4().hex
        self.event(
            "Browser.downloadWillBegin", {"guid": guid, "url": "https://dash.example/f", "suggestedFilename": spec["filename"]}
        )
        if spec["outcome"] == "never":
            return
        self.event("Browser.downloadProgress", {"guid": "someone-else", "state": "completed", "totalBytes": 1, "receivedBytes": 1})
        self.event("Browser.downloadProgress", {"guid": guid, "state": "inProgress", "totalBytes": 9, "receivedBytes": 1})
        if spec["outcome"] == "canceled":
            self.event("Browser.downloadProgress", {"guid": guid, "state": "canceled", "totalBytes": 9, "receivedBytes": 1})
            return
        path = Path(setting[-1]["downloadPath"]) / guid
        path.write_bytes(spec["content"])
        self.started.append((guid, str(path)))
        size = len(spec["content"])
        self.event("Browser.downloadProgress", {"guid": guid, "state": "completed", "totalBytes": size, "receivedBytes": size})

    def add_download(self, selector, filename="key.p8", content=b"-----BEGIN PRIVATE KEY-----\nFAKE\n-----END PRIVATE KEY-----\n", outcome="completed"):
        self.downloads[selector] = {"filename": filename, "content": content, "outcome": outcome}

    def add_page(self, url, **kwargs):
        self.pages.append(Page(url, **kwargs))
        return self.pages[-1]

    def evaluate(self, page, expression, selector):
        if "outfitter:click" in expression:
            known = selector in page.reveal or selector in page.values or selector in self.downloads
            if selector in self.downloads:
                page.clicked.append(selector)
                self.start_download(selector)
            elif known:
                page.clicked.append(selector)
                page.values.update(page.reveal.get(selector, {}))
            return known
        if page.delay.get(selector, 0) > 0:
            page.delay[selector] -= 1
            return {"found": False, "value": ""}
        if selector in page.values:
            return {"found": True, "value": page.values[selector]}
        return {"found": False, "value": ""}

    @property
    def port(self):
        return self.server.server_address[1]

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


LINKABLE = textwrap.dedent(
    """\
    #!{python}
    import json, os, sys
    here = os.path.dirname(os.path.abspath(__file__))
    name = os.path.basename(os.path.abspath(__file__))
    argv = sys.argv[1:]
    with open(os.path.join(here, name + ".jsonl"), "a") as log:
        log.write(json.dumps({{"argv": argv, "cwd": os.getcwd()}}) + "\\n")
    linked = os.path.join(here, name + ".linked")
    exits = os.path.join(here, name + ".init-exit")
    if argv[:1] in (["init"], ["deinit"]) and os.path.exists(os.path.join(here, name + "." + argv[0] + "-sleep")):
        import time
        time.sleep(30)
    if argv[:1] == ["init"]:
        code = int(open(exits).read()) if os.path.exists(exits) else 0
        if code == 0:
            open(linked, "w").close()
        else:
            print(name + ": error: nothing answered Gate", file=sys.stderr)
        sys.exit(code)
    if argv[:1] == ["deinit"]:
        gone = os.path.join(here, name + ".deinit-exit")
        code = int(open(gone).read()) if os.path.exists(gone) else 0
        if code == 0 and os.path.exists(linked):
            os.remove(linked)
        sys.exit(code)
    if argv[:1] == ["status"]:
        if os.path.exists(linked):
            print(os.path.basename(os.getcwd()))
            sys.exit(0)
        sys.exit(0 if name == "porchlight" else 1)
    """
)


class Linkable:
    """A stand-in `signalbox` or `porchlight`: records argv and cwd, can be linked, and can fail."""

    def __init__(self, folder, name):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.name = name
        self.executable = install_executable(self.folder, name, LINKABLE)

    def calls(self):
        file = self.folder / f"{self.name}.jsonl"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []

    def commands(self):
        """The calls that change something: init and deinit."""
        return [c for c in self.calls() if c["argv"][:1] in (["init"], ["deinit"])]

    def link(self):
        (self.folder / f"{self.name}.linked").touch()

    def linked(self):
        return (self.folder / f"{self.name}.linked").exists()

    def hang(self, verb):
        (self.folder / f"{self.name}.{verb}-sleep").touch()

    def fail(self, verb, code):
        (self.folder / f"{self.name}.{verb}-exit").write_text(str(code))


GH = textwrap.dedent(
    """\
    #!{python}
    import json, os, sys, time
    here = os.path.dirname(os.path.abspath(__file__))
    state_file, calls_file = os.path.join(here, "gh.json"), os.path.join(here, "calls.jsonl")
    state = json.load(open(state_file))
    argv = sys.argv[1:]
    with open(calls_file, "a") as log:
        log.write(json.dumps({{"argv": argv}}) + "\\n")

    def fail(text, code=1):
        sys.stderr.write(text + "\\n")
        sys.exit(code)

    if not state.get("signed_in", True):
        fail("To get started with GitHub CLI, please run:  gh auth login", 4)
    if state.get("hang"):
        time.sleep(30)
    if argv[:1] == ["api"]:
        path = argv[1].lstrip("/")
        if path == "user":
            print(json.dumps({{"login": state["login"], "plan": {{"name": state["plan"]}}}}))
        elif path.startswith("user" + f"s/{{state['login']}}/settings/billing/usage"):
            if not state.get("scope", True):
                fail("gh: Not Found (HTTP 404)")
            print(json.dumps({{"usageItems": state["usage"]}}))
        elif path.startswith(f"repos/{{state['login']}}/"):
            name = path.split("/")[2]
            if name not in state["private"]:
                fail("gh: Not Found (HTTP 404)")
            print("true" if state["private"][name] else "false")
        else:
            fail("unexpected " + path)
        sys.exit(0)
    if argv[:2] in (["variable", "get"], ["variable", "set"]):
        repo = argv[argv.index("--repo") + 1]
        variables = state.setdefault("variables", {{}})
        if argv[1] == "get":
            if repo not in variables:
                fail("variable RUNNERS was not found")
            print(variables[repo])
            sys.exit(0)
        if repo in state.get("refuse", []):
            fail("HTTP 403: Must have admin rights to Repository.")
        variables[repo] = argv[argv.index("--body") + 1]
        json.dump(state, open(state_file, "w"))
        sys.exit(0)
    fail("unexpected " + " ".join(argv))
    """
)


class GitHub:
    """A stand-in `gh`: answers from a fixture next to it, keeps the variables it is told to set, and
    records every call."""

    def __init__(self, folder, **fixture):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.executable = install_executable(self.folder, "gh", GH)
        self.state = {"login": "owner1", "plan": "free", "usage": [], "private": {}, **fixture}
        self.save()

    def save(self):
        (self.folder / "gh.json").write_text(json.dumps(self.state))

    def load(self):
        return json.loads((self.folder / "gh.json").read_text())

    def set(self, **fixture):
        self.state.update(fixture)
        self.save()

    def calls(self):
        file = self.folder / "calls.jsonl"
        return [json.loads(line)["argv"] for line in file.read_text().splitlines()] if file.exists() else []

    def writes(self):
        return [c for c in self.calls() if c[:2] == ["variable", "set"]]

    def variables(self):
        return self.load().get("variables", {})
