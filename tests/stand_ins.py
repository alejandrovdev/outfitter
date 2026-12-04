"""Stand-ins for the things outfitter talks to: the Keychain tool, osascript and Telegram."""

import json
import sys
import textwrap
import threading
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


class Telegram:
    """A stand-in Telegram bot API on 127.0.0.1."""

    def __init__(self, token):
        self.token = token
        self.updates = []
        self.requests = []
        self.fail = set()
        self.next_message_id = 100
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length) or b"{}")
                prefix = f"/bot{stand_in.token}/"
                if not self.path.startswith(prefix):
                    return self.reply(401, {"ok": False, "description": "Unauthorized"})
                method = self.path[len(prefix) :]
                stand_in.requests.append((method, payload))
                if method in stand_in.fail:
                    return self.reply(500, {"ok": False, "description": "stand-in failure"})
                if method == "getMe":
                    return self.reply(200, {"ok": True, "result": {"id": 1, "username": "stand_in_bot"}})
                if method == "getUpdates":
                    offset = payload.get("offset", 0)
                    found = [u for u in stand_in.updates if u.get("update_id", 10**9) >= offset]
                    if not found:
                        threading.Event().wait(min(payload.get("timeout", 0), 0.2))
                    return self.reply(200, {"ok": True, "result": found})
                if method == "sendMessage":
                    stand_in.next_message_id += 1
                    return self.reply(200, {"ok": True, "result": {"message_id": stand_in.next_message_id}})
                if method == "answerCallbackQuery":
                    return self.reply(200, {"ok": True, "result": True})
                self.reply(404, {"ok": False, "description": "unknown method"})

            def reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def calls(self, method):
        return [payload for name, payload in self.requests if name == method]

    def text(self, update_id, chat, text, message_id):
        self.updates.append(
            {
                "update_id": update_id,
                "message": {"message_id": message_id, "chat": {"id": chat, "first_name": "Ada"}, "text": text},
            }
        )

    def press(self, update_id, chat, data, message_id):
        self.updates.append(
            {
                "update_id": update_id,
                "callback_query": {
                    "id": f"cb{update_id}",
                    "data": data,
                    "message": {"message_id": message_id, "chat": {"id": chat}},
                },
            }
        )
