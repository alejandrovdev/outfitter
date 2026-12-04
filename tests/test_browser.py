import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from tests.stand_ins import LocalServer
from tests.test_installer import Scratch

STAND_IN = textwrap.dedent(
    """\
    #!{python}
    import http.server, json, os, signal, socketserver, sys, time
    args = sys.argv[1:]
    flag = lambda name: next(a.split("=", 1)[1] for a in args if a.startswith(name + "="))
    with open(os.environ["STAND_IN_LOG"], "a") as log:
        log.write(json.dumps({{"pid": os.getpid(), "argv": args}}) + "\\n")
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    if os.environ.get("STAND_IN_MODE") == "crash":
        sys.exit(3)
    if os.environ.get("STAND_IN_MODE") == "silent":
        time.sleep(120)
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{{"Browser": "stand-in"}}'
            self.send_response(200 if self.path == "/json/version" else 404)
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *a):
            pass
    class Server(http.server.HTTPServer):
        def server_bind(self):  # no getfqdn: it can hang on CI runners
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address[:2]
    Server(("127.0.0.1", int(flag("--remote-debugging-port"))), Handler).serve_forever()
    """
)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Answer(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


class Browser(Scratch):
    def setUp(self):
        super().setUp()
        self.port = free_port()
        self.chrome = self.tmp / "chrome"
        self.chrome.write_text(STAND_IN.format(python=sys.executable))
        self.chrome.chmod(0o755)
        self.log = self.tmp / "stand-in.log"
        self.env.update(
            OUTFITTER_CHROME=str(self.chrome),
            OUTFITTER_CDP_PORT=str(self.port),
            OUTFITTER_BROWSER_TIMEOUT="15",
            STAND_IN_LOG=str(self.log),
        )
        self.addCleanup(self.kill_stand_ins)
        self.profile = self.state_dir / "chrome-profile"

    def kill_stand_ins(self):
        chrome_log = self.state_dir / "logs" / "chrome.log"
        if chrome_log.exists() and "Traceback" in chrome_log.read_text(errors="replace"):
            sys.stderr.write(f"\n{self.id()}: the stand-in's output:\n{chrome_log.read_text(errors='replace')}\n")
        for run in self.launches():
            try:
                os.kill(run["pid"], signal.SIGKILL)
            except OSError:
                pass

    @staticmethod
    def reap(process):
        process.kill()
        process.wait()

    def launches(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def install(self):
        self.assertEqual(self.run_cli("install", "--yes").returncode, 0)

    def record(self):
        return json.loads((self.state_dir / "browser.json").read_text())

    def alive(self, pid):
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def wait_gone(self, pid):
        for _ in range(60):
            if not self.alive(pid):
                return True
            time.sleep(0.05)
        return False

    def serve_port(self):
        server = LocalServer(("127.0.0.1", self.port), Answer)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def start(self, *extra):
        return self.run_cli("browser", "start", *extra)


class NeedsInstall(Browser):
    def test_every_action_needs_the_global_install(self):
        for action in ("start", "stop", "status"):
            with self.subTest(action=action):
                result = self.run_cli("browser", action)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr.strip(), "outfitter is not installed: run outfitter install")
                self.assertEqual(result.stdout, "")
        self.assertEqual(self.launches(), [])


class Start(Browser):
    def test_a_browser_that_exits_before_answering_is_reported_with_its_code(self):
        self.install()
        self.env["STAND_IN_MODE"] = "crash"
        result = self.run_cli("browser", "start")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        log = self.state_dir / "logs" / "chrome.log"
        self.assertIn(f"Chrome exited with code 3 before answering; see {log}", result.stderr)
        self.assertFalse((self.state_dir / "browser.json").exists())

    def test_start_launches_chrome_with_exactly_the_dedicated_flags(self):
        self.install()
        result = self.start("--owner", "session-a")
        self.addCleanup(self.run_cli, "browser", "stop")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(),
            f"Browser started: http://127.0.0.1:{self.port}, profile {self.profile}, owner session-a.",
        )
        (run,) = self.launches()
        self.assertEqual(
            run["argv"],
            [
                f"--user-data-dir={self.profile}",
                f"--remote-debugging-port={self.port}",
                "--no-first-run",
                "--no-default-browser-check",
            ],
        )

    def test_start_creates_the_profile_private_and_logs_the_output(self):
        self.install()
        self.addCleanup(self.run_cli, "browser", "stop")
        self.start()
        self.assertEqual(self.profile.stat().st_mode & 0o777, 0o700)
        self.assertTrue((self.state_dir / "logs" / "chrome.log").is_file())

    def test_start_records_pid_port_profile_owner_and_start_time(self):
        self.install()
        self.addCleanup(self.run_cli, "browser", "stop")
        self.start("--owner", "session-a")
        record = self.record()
        self.assertEqual(set(record), {"pid", "port", "profile", "owner", "started"})
        self.assertEqual(record["pid"], self.launches()[0]["pid"])
        self.assertEqual(record["port"], self.port)
        self.assertEqual(record["profile"], str(self.profile))
        self.assertEqual(record["owner"], "session-a")
        self.assertRegex(record["started"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(list(self.state_dir.glob(".outfitter-*")), [])

    def test_the_browser_is_detached_from_the_command(self):
        self.install()
        self.addCleanup(self.run_cli, "browser", "stop")
        self.start()
        self.assertTrue(self.alive(self.record()["pid"]))
        pgid = os.getpgid(self.record()["pid"])
        self.assertEqual(pgid, self.record()["pid"])

    def test_a_missing_chrome_is_named(self):
        self.install()
        self.env["OUTFITTER_CHROME"] = str(self.tmp / "nope")
        result = self.start()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr.strip(),
            f"Google Chrome was not found at {self.tmp / 'nope'}; set OUTFITTER_CHROME",
        )
        self.assertFalse((self.state_dir / "browser.json").exists())

    def test_a_browser_that_never_answers_is_stopped_and_not_recorded(self):
        self.install()
        self.env["STAND_IN_MODE"] = "silent"
        self.env["OUTFITTER_BROWSER_TIMEOUT"] = "1"
        result = self.start()
        self.assertEqual(result.returncode, 1)
        self.assertIn("did not answer", result.stderr)
        self.assertIn("it was stopped", result.stderr)
        self.assertFalse((self.state_dir / "browser.json").exists())
        (run,) = self.launches()
        self.assertTrue(self.wait_gone(run["pid"]))

    def test_a_port_in_use_by_another_program_is_refused(self):
        self.install()
        self.serve_port()
        result = self.start()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), f"port {self.port} is in use by another program")
        self.assertEqual(self.launches(), [])
        self.assertFalse((self.state_dir / "browser.json").exists())


class Sessions(Browser):
    def test_the_same_owner_is_told_it_is_already_running(self):
        self.install()
        self.addCleanup(self.run_cli, "browser", "stop")
        self.start("--owner", "a")
        result = self.start("--owner", "a")
        self.assertEqual(result.returncode, 0)
        self.assertIn("already running", result.stdout)
        self.assertEqual(len(self.launches()), 1)

    def test_another_owner_is_refused_with_who_and_since_when(self):
        self.install()
        self.addCleanup(self.run_cli, "browser", "stop")
        self.start("--owner", "a")
        started = self.record()["started"]
        result = self.start("--owner", "b")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr.strip(),
            f"the browser is in use by a since {started}; it frees with outfitter browser stop",
        )
        self.assertEqual(len(self.launches()), 1)
        self.assertEqual(self.record()["owner"], "a")

    def test_a_stale_record_is_cleared_and_a_new_browser_starts(self):
        self.install()
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        self.state_dir.joinpath("browser.json").write_text(
            json.dumps(
                {"pid": gone.pid, "port": self.port, "profile": str(self.profile), "owner": "old", "started": "x"}
            )
        )
        self.addCleanup(self.run_cli, "browser", "stop")
        result = self.start("--owner", "new")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.record()["owner"], "new")
        self.assertEqual(len(self.launches()), 1)


class Stop(Browser):
    def test_stop_terminates_the_browser_and_removes_the_record(self):
        self.install()
        self.start("--owner", "a")
        pid = self.record()["pid"]
        result = self.run_cli("browser", "stop")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "Browser stopped.")
        self.assertTrue(self.wait_gone(pid))
        self.assertFalse((self.state_dir / "browser.json").exists())
        self.assertTrue(self.profile.is_dir())

    def test_stop_with_another_owner_is_refused_and_leaves_it_running(self):
        self.install()
        self.addCleanup(self.run_cli, "browser", "stop")
        self.start("--owner", "a")
        result = self.run_cli("browser", "stop", "--owner", "b")
        self.assertEqual(result.returncode, 1)
        self.assertIn("a", result.stderr)
        self.assertTrue(self.alive(self.record()["pid"]))

    def test_stop_with_the_same_owner_stops_it(self):
        self.install()
        self.start("--owner", "a")
        result = self.run_cli("browser", "stop", "--owner", "a")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "Browser stopped.")

    def test_stop_with_nothing_running_says_so(self):
        self.install()
        result = self.run_cli("browser", "stop")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "The browser is not running.")

    def test_stop_never_signals_a_reused_pid_that_is_not_ours(self):
        self.install()
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(self.reap, other)
        self.state_dir.joinpath("browser.json").write_text(
            json.dumps(
                {"pid": other.pid, "port": self.port, "profile": str(self.profile), "owner": "a", "started": "x"}
            )
        )
        result = self.run_cli("browser", "stop")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not outfitter's browser", result.stderr)
        self.assertIsNone(other.poll())
        self.assertFalse((self.state_dir / "browser.json").exists())

    def test_a_start_over_a_reused_pid_leaves_that_process_alone(self):
        self.install()
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(self.reap, other)
        self.state_dir.joinpath("browser.json").write_text(
            json.dumps(
                {"pid": other.pid, "port": self.port, "profile": str(self.profile), "owner": "a", "started": "x"}
            )
        )
        self.addCleanup(self.run_cli, "browser", "stop")
        result = self.start("--owner", "b")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(other.poll())

    def test_a_browser_that_ignores_sigterm_is_killed_after_the_timeout(self):
        self.install()
        stubborn = self.tmp / "stubborn"
        stubborn.write_text(
            STAND_IN.format(python=sys.executable).replace(
                "signal.signal(signal.SIGTERM, lambda *_: os._exit(0))",
                "signal.signal(signal.SIGTERM, signal.SIG_IGN)",
            )
        )
        stubborn.chmod(0o755)
        self.env["OUTFITTER_CHROME"] = str(stubborn)
        self.env["OUTFITTER_BROWSER_TIMEOUT"] = "1"
        self.start()
        pid = self.record()["pid"]
        result = self.run_cli("browser", "stop")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.wait_gone(pid))


class Status(Browser):
    def test_status_reports_a_running_browser(self):
        self.install()
        self.addCleanup(self.run_cli, "browser", "stop")
        self.start("--owner", "a")
        result = self.run_cli("browser", "status")
        self.assertEqual(result.returncode, 0)
        self.assertIn("running", result.stdout)
        self.assertIn(f"http://127.0.0.1:{self.port}", result.stdout)
        self.assertIn(str(self.profile), result.stdout)
        self.assertIn("a", result.stdout)
        self.assertIn(self.record()["started"], result.stdout)

    def test_status_with_nothing_running_exits_zero(self):
        self.install()
        result = self.run_cli("browser", "status")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "The browser is not running.")


class Purge(Browser):
    def test_purge_removes_the_profile_the_record_and_the_logs(self):
        self.install()
        self.start("--owner", "a")
        self.run_cli("browser", "stop")
        (self.profile / "Default").mkdir()
        (self.profile / "Default" / "Cookies").write_text("x")
        self.state_dir.joinpath("browser.json").write_text("{}")
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.state_dir.exists())

    def test_purge_refuses_while_the_browser_runs_and_deletes_nothing(self):
        self.install()
        self.addCleanup(self.run_cli, "browser", "stop")
        self.start("--owner", "a")
        before = sorted(str(p) for p in self.state_dir.rglob("*"))
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), "outfitter: stop the browser first: outfitter browser stop")
        self.assertEqual(sorted(str(p) for p in self.state_dir.rglob("*")), before)
        self.assertTrue(self.skill.is_dir())

    def test_purge_still_keeps_what_outfitter_did_not_create(self):
        self.install()
        (self.state_dir / "mine.txt").write_text("keep")
        (self.state_dir / "logs").mkdir()
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertTrue((self.state_dir / "mine.txt").exists())
        self.assertFalse((self.state_dir / "logs").exists())


class Help(Browser):
    def test_the_group_and_each_action_have_help(self):
        group = self.run_cli("browser", "--help")
        self.assertEqual(group.returncode, 0)
        for word in ("start", "stop", "status", "dedicated"):
            self.assertIn(word, group.stdout)
        for action, word in (("start", "--owner"), ("stop", "--owner"), ("status", "status")):
            with self.subTest(action=action):
                result = self.run_cli("browser", action, "--help")
                self.assertEqual(result.returncode, 0)
                self.assertIn(word, result.stdout)

    def test_the_root_help_lists_browser(self):
        self.assertIn("browser", self.run_cli("--help").stdout)

    def test_a_bare_browser_command_names_the_actions(self):
        result = self.run_cli("browser")
        self.assertEqual(result.returncode, 2)
        self.assertIn("start, stop or status", result.stderr)


if __name__ == "__main__":
    unittest.main()
