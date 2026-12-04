import json
import os
import socket
import stat
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from outfitter import cdp, keychain, paths, secrets
from tests.stand_ins import DevTools
from tests.test_installer import ROOT, Scratch

FAKE = "sk_test_FAKE123"
NOT_INSTALLED = "outfitter is not installed: run outfitter install"
NOT_RUNNING = "the browser is not running: outfitter browser start"


def eventually(condition, seconds=3.0):
    """Wait, bounded, for something another thread does a moment later."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not condition():
        time.sleep(0.02)
    return condition()


UNSAFE = {"double quote": '"', "backslash": "\\", "dollar": "$", "backtick": "`", "carriage return": "\r", "newline": "\n", "NUL": "\0"}
UNSAFE_MESSAGE = "this value cannot be written safely to a .env file; keep it in the Keychain only"
SAFE_VALUES = ["abcXYZ", "0123456789", "a-b_c.d+e/f=g:h@i%j", "two words here", " lead and trail ", "-_.+/=:@%"]


class Secrets(Scratch):
    """A scratch home with the global install, the stand-in Keychain and a stand-in DevTools endpoint."""

    def setUp(self):
        super().setUp()
        self.devtools = DevTools()
        self.addCleanup(self.devtools.stop)
        self.work = self.tmp / "work"
        self.work.mkdir()
        patch = mock.patch.dict(os.environ, self.env)
        patch.start()
        self.addCleanup(patch.stop)

    def install(self):
        self.assertEqual(self.run_cli("install", "--yes").returncode, 0)

    def start_browser(self):
        """Record a running browser: a live process carrying our profile flag, on the stand-in's port."""
        self.install()
        profile = self.state_dir / "chrome-profile"
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(120)", f"--user-data-dir={profile}"],
            stdin=subprocess.DEVNULL,
        )
        self.addCleanup(lambda: (process.kill(), process.wait()))
        record = {"pid": process.pid, "port": self.devtools.port, "profile": str(profile), "owner": "t", "started": "now"}
        (self.state_dir / "browser.json").write_text(json.dumps(record))

    def capture(self, *extra, selector="#key"):
        return self.run_cli(
            "secret", "capture", "--service", "svc", "--account", "acct", "--selector", selector, "--timeout", "2", *extra
        )

    def where(self):
        return paths.from_environment()

    def assert_secret_only_in(self, *allowed, secret=FAKE):
        """The secret is in no file of the scratch except the Keychain stand-in and the allowed ones."""
        allowed = {str(a) for a in allowed}
        for folder, _, names in os.walk(self.tmp):
            if folder.startswith(str(self.keychain.folder)):
                continue
            for name in names:
                path = os.path.join(folder, name)
                if path in allowed or os.path.islink(path):
                    continue
                with open(path, "rb") as handle:
                    self.assertNotIn(secret.encode(), handle.read(), path)


class Client(Secrets):
    def connect(self, page=0, **kwargs):
        target = self.devtools.pages[page]
        return cdp.Connection(f"ws://127.0.0.1:{self.devtools.port}/devtools/page/{page}", target.url, **kwargs)

    def test_it_lists_only_page_targets_with_their_debugger_address(self):
        self.devtools.add_page("https://one.example/a?token=1")
        pages = cdp.list_pages(self.devtools.port)
        self.assertEqual([p["url"] for p in pages], ["https://one.example/a?token=1"])
        self.assertTrue(pages[0]["webSocketDebuggerUrl"].startswith("ws://127.0.0.1:"))

    def test_evaluate_returns_the_value_over_a_masked_websocket_and_closes_cleanly(self):
        self.devtools.add_page("https://one.example/", values={"#a": "hello"})
        with self.connect() as connection:
            value = connection.evaluate('(function(s){return 1})("#a")')
        self.assertEqual(value, {"found": True, "value": "hello"})
        self.assertEqual(self.devtools.expressions[0][1], '(function(s){return 1})("#a")')
        self.assertTrue(self.devtools.frames)
        self.assertTrue(all(masked for _, masked in self.devtools.frames), self.devtools.frames)
        for _ in range(50):  # the stand-in reads the close frame a moment after the client sent it
            if self.devtools.frames[-1][0] == 8:
                break
            time.sleep(0.05)
        self.assertEqual(self.devtools.frames[-1][0], 8)  # a close frame

    def test_the_reply_is_matched_by_id_ignoring_events_and_other_ids(self):
        self.devtools.add_page("https://one.example/", values={"#a": "hello"})
        self.devtools.events = 3
        with self.connect() as connection:
            first = connection.evaluate('(function(s){})("#a")')
            second = connection.evaluate('(function(s){})("#b")')
        self.assertEqual(first, {"found": True, "value": "hello"})
        self.assertEqual(second, {"found": False, "value": ""})

    def test_a_ping_is_answered_with_a_pong_carrying_its_payload(self):
        self.devtools.add_page("https://one.example/", values={"#a": "hello"})
        self.devtools.ping = True
        with self.connect() as connection:
            self.assertEqual(connection.evaluate('(function(s){})("#a")')["value"], "hello")
        self.assertTrue(eventually(lambda: self.devtools.pongs == [b"are-you-there"]), self.devtools.pongs)

    def test_a_message_split_in_continuation_frames_is_joined(self):
        self.devtools.add_page("https://one.example/", values={"#a": "x" * 300})
        self.devtools.fragment = True
        with self.connect() as connection:
            self.assertEqual(connection.evaluate('(function(s){})("#a")')["value"], "x" * 300)
        self.assertTrue(eventually(lambda: self.devtools.pongs == [b"mid-message"]), self.devtools.pongs)

    def test_a_large_reply_uses_the_extended_lengths(self):
        self.devtools.add_page("https://one.example/", values={"#a": "y" * 70000})
        with self.connect() as connection:
            self.assertEqual(len(connection.evaluate('(function(s){})("#a")')["value"]), 70000)

    def test_a_fragmented_message_is_capped_while_it_streams_not_after_it_ends(self):
        self.devtools.add_page("https://one.example/", values={"#a": "v"})
        self.devtools.flood = (10, 200)  # ten fragments without a final one
        with mock.patch.object(cdp, "MAX_MESSAGE", 1000):
            with self.connect(timeout=4) as connection:
                started = time.monotonic()
                with self.assertRaises(cdp.CdpError) as raised:
                    connection.evaluate('(function(s){})("#a")')
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(str(raised.exception), "Runtime.evaluate on https://one.example/: the connection failed")

    def test_a_bad_accept_key_is_refused(self):
        self.devtools.add_page("https://one.example/")
        self.devtools.bad_accept = True
        with self.assertRaises(cdp.CdpError) as raised:
            self.connect().connect()
        self.assertIn("handshake", str(raised.exception))

    def test_no_reply_in_time_is_an_error_naming_the_method_and_url_without_query(self):
        self.devtools.add_page("https://one.example/path?token=SECRET-QUERY#frag")
        self.devtools.silent = True
        with self.connect(timeout=0.5) as connection:
            with self.assertRaises(cdp.CdpError) as raised:
                connection.evaluate('(function(s){})("#a")')
        message = str(raised.exception)
        self.assertEqual(message, "Runtime.evaluate on https://one.example/path: no reply in time")

    def test_errors_never_carry_what_the_page_or_browser_said(self):
        self.devtools.add_page("https://one.example/?k=SECRET-QUERY")
        for mode in ("error", "exception"):
            with self.subTest(mode=mode):
                self.devtools.fail = mode
                with self.connect() as connection:
                    with self.assertRaises(cdp.CdpError) as raised:
                        connection.evaluate('(function(s){})("#a")')
                self.assertNotIn("SECRET", str(raised.exception))
                self.assertTrue(str(raised.exception).startswith("Runtime.evaluate on https://one.example/: "))

    def test_only_local_debugger_addresses_are_used(self):
        for url in ("ws://192.168.1.5:9333/devtools/page/0", "ws://example.com/x", "wss://127.0.0.1:1/x", "http://127.0.0.1:1/x"):
            with self.subTest(url=url):
                with self.assertRaises(cdp.CdpError) as raised:
                    cdp.Connection(url, "https://one.example/?q=1").connect()
                self.assertIn("refused", str(raised.exception))
                self.assertNotIn("q=1", str(raised.exception))
        self.assertEqual(self.devtools.connections, 0)

    def test_localhost_is_accepted(self):
        self.devtools.add_page("https://one.example/", values={"#a": "v"})
        connection = cdp.Connection(f"ws://localhost:{self.devtools.port}/devtools/page/0", "https://one.example/")
        with connection:
            self.assertTrue(connection.evaluate('(function(s){})("#a")')["found"])

    def test_an_endpoint_that_does_not_answer_is_an_error(self):
        self.devtools.stop()
        self.addCleanup(lambda: None)
        with self.assertRaises(cdp.CdpError):
            cdp.list_pages(self.devtools.port, timeout=0.5)
        self.devtools = DevTools()
        self.addCleanup(self.devtools.stop)


class ListPages(Secrets):
    def test_the_proxy_environment_is_not_used_for_the_local_endpoint(self):
        self.devtools.add_page("https://one.example/")
        dead = "http://127.0.0.1:1"
        env = {"http_proxy": dead, "HTTP_PROXY": dead, "all_proxy": dead, "ALL_PROXY": dead}
        with mock.patch.dict(os.environ, env):
            os.environ.pop("no_proxy", None)
            os.environ.pop("NO_PROXY", None)
            self.assertEqual(len(cdp.list_pages(self.devtools.port)), 1)

    def test_a_slow_answer_is_cut_by_one_total_deadline(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)

        def drip():
            connection, _ = listener.accept()
            with connection:
                connection.recv(4096)
                connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
                for _ in range(30):
                    try:
                        connection.sendall(b"[")
                    except OSError:
                        return
                    time.sleep(0.1)

        thread = threading.Thread(target=drip, daemon=True)
        thread.start()
        started = time.monotonic()
        with self.assertRaises(cdp.CdpError):
            cdp.list_pages(listener.getsockname()[1], timeout=0.5)
        self.assertLess(time.monotonic() - started, 1.5)
        thread.join(5)


class EnvWriter(Secrets):
    def envfile(self, name=".env"):
        return self.work / name

    def write(self, key="API_KEY", value=FAKE, name=".env"):
        err = []
        secrets.write_env(str(self.envfile(name)), key, value, err.append)
        return err

    def test_it_creates_the_file_with_mode_0600_and_a_quoted_value(self):
        self.write()
        self.assertEqual(self.envfile().read_text(), f'API_KEY="{FAKE}"\n')
        self.assertEqual(stat.S_IMODE(self.envfile().stat().st_mode), 0o600)

    def test_every_allowed_value_reads_back_the_same_through_a_shell(self):
        for value in SAFE_VALUES:
            with self.subTest(value=value):
                self.write(value=value)
                done = subprocess.run(
                    ["sh", "-c", '. "$1"; printf %s "$API_KEY"', "sh", str(self.envfile())],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(done.stdout, value)

    def test_a_value_with_a_shell_special_character_is_refused_and_changes_nothing(self):
        self.envfile().write_text("A=1\n")
        for name, char in UNSAFE.items():
            with self.subTest(char=name):
                with self.assertRaises(secrets.SecretError) as raised:
                    self.write(value=f"a{char}echo PWNED{char}b")
                self.assertEqual(str(raised.exception), UNSAFE_MESSAGE)
                self.assertEqual(self.envfile().read_text(), "A=1\n")

    def test_it_replaces_the_line_also_with_export_and_keeps_everything_else(self):
        self.envfile().write_text('# comment\nA=1\nexport API_KEY=old\n\nB="two words"\nAPI_KEY_OTHER=x\n')
        self.envfile().chmod(0o644)
        self.write()
        self.assertEqual(
            self.envfile().read_text(),
            f'# comment\nA=1\nexport API_KEY="{FAKE}"\n\nB="two words"\nAPI_KEY_OTHER=x\n',
        )
        self.assertEqual(stat.S_IMODE(self.envfile().stat().st_mode), 0o600)

    def test_it_appends_after_a_last_line_without_a_newline(self):
        self.envfile().write_text("A=1")
        self.write()
        self.assertEqual(self.envfile().read_text(), f'A=1\nAPI_KEY="{FAKE}"\n')

    def test_a_bad_key_a_nul_and_a_symlink_are_refused_and_change_nothing(self):
        for key in ("1BAD", "A-B", "", "A B", "A\nB"):
            with self.subTest(key=key), self.assertRaises(secrets.SecretError):
                self.write(key=key)
        target = self.work / "elsewhere"
        target.write_text("keep\n")
        self.envfile().symlink_to(target)
        with self.assertRaises(secrets.SecretError):
            self.write()
        self.assertEqual(target.read_text(), "keep\n")
        self.assertTrue(self.envfile().is_symlink())
        self.assertFalse(self.envfile("never").exists())

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.work), *args], check=True, capture_output=True, env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null"})

    def test_a_file_in_a_repository_that_is_not_ignored_gets_a_warning_and_exit_stays_zero(self):
        self.git("init", "-q")
        err = self.write()
        self.assertEqual(err, [f"{self.envfile()} is not ignored by git: add it to .gitignore"])
        self.assertFalse((self.work / ".gitignore").exists())

    def test_an_ignored_file_or_a_folder_outside_any_repository_gets_no_warning(self):
        self.assertEqual(self.write(), [])
        self.git("init", "-q")
        (self.work / ".gitignore").write_text(".env\n")
        self.assertEqual(self.write(), [])


class Names(Secrets):
    def test_a_service_or_account_with_a_space_or_other_odd_character_is_refused(self):
        for bad in ("a b", "a;b", 'a"b', "a\nb", "", "a'b", "a$b"):
            for service, account in ((bad, "acct"), ("svc", bad)):
                with self.subTest(service=service, account=account):
                    with self.assertRaises(keychain.KeychainError):
                        keychain.store(service, account, FAKE)
        self.assertEqual(self.keychain.calls(), [])

    def test_ordinary_names_are_accepted(self):
        keychain.store("com.example:svc_1@host", "me-1", FAKE)
        self.assertEqual(self.keychain.items(), {"com.example:svc_1@host/me-1": FAKE})


class Commands(Secrets):
    def test_every_command_needs_the_install(self):
        for args in (
            ("set", "--service", "s", "--account", "a"),
            ("capture", "--service", "s", "--account", "a", "--selector", "#k"),
            ("export", "--service", "s", "--account", "a", "--env", "x", "--key", "K"),
        ):
            with self.subTest(args=args):
                result = self.run_cli("secret", *args)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn(NOT_INSTALLED, result.stderr)
        self.assertEqual(self.keychain.calls(), [])

    def test_capture_needs_the_browser_running(self):
        self.install()
        result = self.capture()
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn(NOT_RUNNING, result.stderr)
        self.assertEqual(self.devtools.connections, 0)

    def test_set_needs_a_terminal_and_says_the_value_is_typed(self):
        self.install()
        result = self.run_cli("secret", "set", "--service", "s", "--account", "a")
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertIn("typed, never passed as an argument", result.stderr)
        self.assertEqual(self.keychain.calls(), [])

    def test_env_and_key_go_together(self):
        self.install()
        result = self.run_cli("secret", "capture", "--service", "s", "--account", "a", "--selector", "#k", "--env", "x")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--env and --key go together", result.stderr)

    def test_help_says_values_are_never_printed(self):
        for args in ((), ("set",), ("capture",), ("export",)):
            with self.subTest(args=args):
                result = self.run_cli("secret", *args, "--help")
                self.assertEqual(result.returncode, 0)
                self.assertIn("never print", " ".join(result.stdout.split()))
        self.assertIn("--selector", self.run_cli("secret", "capture", "--help").stdout)


class Set(Secrets):
    def typed(self, *values):
        answers = iter(values)
        return lambda label: next(answers)

    def run_set(self, *values, env=None, key=None):
        out, err = [], []
        code = secrets.set_secret(self.typed(*values), "svc", "acct", env, key, emit=out.append, emit_error=err.append)
        return code, out, err

    def test_a_value_typed_twice_is_stored_and_only_its_length_is_said(self):
        code, out, err = self.run_set(FAKE, FAKE)
        self.assertEqual((code, err), (0, []))
        self.assertEqual(out, ["Stored svc/acct in the Keychain (15 characters)."])
        self.assertEqual(self.keychain.items(), {"svc/acct": FAKE})
        (call,) = self.keychain.calls()
        self.assertEqual(call["argv"], ["-i"])
        self.assertIn(FAKE, call["stdin"])

    def test_a_mismatch_stores_nothing(self):
        code, out, err = self.run_set(FAKE, FAKE + "x")
        self.assertEqual((code, out), (1, []))
        self.assertIn("differ", err[0])
        self.assertNotIn("FAKE", err[0])
        self.assertEqual((self.keychain.items(), self.keychain.calls()), ({}, []))

    def test_the_keychain_validation_applies_without_echoing_the_value(self):
        code, out, err = self.run_set('a"b', 'a"b')
        self.assertEqual((code, out), (1, []))
        self.assertNotIn('a"b', err[0])
        self.assertEqual(self.keychain.items(), {})

    def test_an_unsafe_value_with_env_stores_nothing_anywhere(self):
        env = self.work / ".env"
        for char in ("`", "$"):
            with self.subTest(char=char):
                code, out, err = self.run_set(f"a{char}b", f"a{char}b", env=str(env), key="K")
                self.assertEqual((code, out, err), (1, [], [UNSAFE_MESSAGE]))
                self.assertEqual((self.keychain.items(), self.keychain.calls()), ({}, []))
                self.assertFalse(env.exists())

    def test_with_env_it_also_writes_the_file(self):
        env = self.work / ".env"
        code, out, err = self.run_set(FAKE, FAKE, env=str(env), key="API_KEY")
        self.assertEqual((code, err), (0, []))
        self.assertEqual(out[0], "Stored svc/acct in the Keychain (15 characters).")
        self.assertEqual(env.read_text(), f'API_KEY="{FAKE}"\n')

    def test_a_bad_key_stores_nothing_anywhere(self):
        code, out, err = self.run_set(FAKE, FAKE, env=str(self.work / ".env"), key="1X")
        self.assertEqual((code, out), (1, []))
        self.assertEqual(self.keychain.items(), {})
        self.assertFalse((self.work / ".env").exists())


class Capture(Secrets):
    def setUp(self):
        super().setUp()
        self.start_browser()

    def test_it_reads_the_value_stores_it_and_never_prints_it(self):
        self.devtools.add_page("https://dash.example/keys?session=ABC", values={"#key": FAKE})
        result = self.capture()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "Stored svc/acct in the Keychain (15 characters).\n")
        self.assertEqual(result.stderr, "")
        self.assertEqual(self.keychain.items(), {"svc/acct": FAKE})
        for call in self.keychain.calls():
            self.assertNotIn(FAKE, " ".join(call["argv"]))
        self.assert_secret_only_in()

    def test_the_selector_is_passed_as_a_json_literal_never_raw(self):
        selector = 'a"]; alert(1); //'
        self.devtools.add_page("https://dash.example/", values={selector: FAKE})
        result = self.capture(selector=selector)
        self.assertEqual(result.returncode, 0, result.stderr)
        expression = self.devtools.expressions[-1][1]
        self.assertTrue(expression.endswith("(" + json.dumps(selector) + ")"), expression)
        self.assertNotIn(selector, expression.replace(json.dumps(selector), ""))

    def test_it_clicks_first_and_waits_for_the_value_to_appear(self):
        page = self.devtools.add_page(
            "https://dash.example/keys", reveal={"#reveal": {"#key": FAKE}}, delay={"#key": 2}
        )
        result = self.capture("--click", "#reveal")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(page.clicked, ["#reveal"])
        kinds = ["click" if "outfitter:click" in e else "read" for _, e in self.devtools.expressions]
        self.assertEqual(kinds[0], "click")
        self.assertGreaterEqual(kinds.count("read"), 3)  # polled until it showed up
        self.assertEqual(self.keychain.items(), {"svc/acct": FAKE})

    def test_it_picks_the_page_whose_url_contains_the_text_else_the_first(self):
        self.devtools.add_page("https://other.example/", values={"#key": "WRONG"})
        self.devtools.add_page("https://dash.example/keys", values={"#key": FAKE})
        self.assertEqual(self.capture("--url", "dash.example").returncode, 0)
        self.assertEqual(self.keychain.items(), {"svc/acct": FAKE})
        self.assertEqual(self.capture().returncode, 0)
        self.assertEqual(self.keychain.items(), {"svc/acct": "WRONG"})

    def test_no_matching_page_stores_nothing(self):
        self.devtools.add_page("https://other.example/", values={"#key": FAKE})
        result = self.capture("--url", "nowhere")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("no open page matches --url", result.stderr)
        self.assertEqual(self.keychain.items(), {})

    def test_no_page_at_all(self):
        result = self.capture()
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("no open page", result.stderr)

    def test_no_element_empty_value_and_timeout_say_so_without_page_content(self):
        self.devtools.add_page("https://dash.example/", values={"#empty": ""})
        missing = self.capture(selector="#nothing")
        self.assertEqual((missing.returncode, missing.stdout), (1, ""))
        self.assertIn("was not found within 2 seconds; nothing was stored", missing.stderr)
        empty = self.capture(selector="#empty")
        self.assertEqual((empty.returncode, empty.stdout), (1, ""))
        self.assertIn("stayed empty", empty.stderr)
        self.assertEqual(self.keychain.items(), {})

    def test_a_click_target_that_does_not_exist_stores_nothing(self):
        self.devtools.add_page("https://dash.example/", values={"#key": FAKE})
        result = self.capture("--click", "#nope")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("no element matches --click", result.stderr)
        self.assertEqual(self.keychain.items(), {})

    def test_browser_errors_never_echo_page_text(self):
        self.devtools.add_page("https://dash.example/?k=SECRET-QUERY", values={"#key": FAKE})
        for mode in ("error", "exception"):
            with self.subTest(mode=mode):
                self.devtools.fail = mode
                result = self.capture()
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertNotIn("SECRET", result.stderr)
                self.assertIn("Runtime.evaluate on https://dash.example/: ", result.stderr)
        self.assertEqual(self.keychain.items(), {})

    def test_a_non_local_debugger_address_is_refused(self):
        self.devtools.add_page("https://dash.example/", values={"#key": FAKE})
        self.devtools.ws_host = "192.0.2.7"
        result = self.capture()
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("refused", result.stderr)
        self.assertEqual(self.devtools.connections, 0)

    def test_with_env_the_value_goes_to_the_file_only_and_the_scratch_holds_no_other_copy(self):
        self.devtools.add_page("https://dash.example/", values={"#key": FAKE})
        env = self.work / ".env"
        result = self.capture("--env", str(env), "--key", "API_KEY")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            ["Stored svc/acct in the Keychain (15 characters).", f"Wrote API_KEY to {env} (mode 0600)."],
        )
        self.assertEqual(env.read_text(), f'API_KEY="{FAKE}"\n')
        self.assertEqual(stat.S_IMODE(env.stat().st_mode), 0o600)
        self.assert_secret_only_in(env)


class Relative(Secrets):
    def test_a_relative_env_path_is_resolved_from_the_current_folder(self):
        from outfitter.cli import BOOT

        self.install()
        keychain.store("svc", "acct", FAKE)
        done = subprocess.run(
            [sys.executable, "-I", "-c", BOOT, str(ROOT), "secret", "export", "--service", "svc", "--account", "acct", "--env", ".env", "--key", "API_KEY"],
            cwd=self.work,
            capture_output=True,
            text=True,
            env=self.env,
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.work / ".env").read_text(), f'API_KEY="{FAKE}"\n')
        self.assertEqual(stat.S_IMODE((self.work / ".env").stat().st_mode), 0o600)

    def test_the_writer_itself_accepts_a_relative_path(self):
        old = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, old)
        secrets.write_env("rel.env", "K", "v", lambda text: None)
        self.assertEqual((self.work / "rel.env").read_text(), 'K="v"\n')


class Export(Secrets):
    def test_it_writes_the_keychain_value_to_the_env_and_prints_only_the_confirmation(self):
        self.install()
        keychain.store("svc", "acct", FAKE)
        env = self.work / ".env"
        result = self.run_cli("secret", "export", "--service", "svc", "--account", "acct", "--env", str(env), "--key", "API_KEY")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"Wrote API_KEY to {env} (mode 0600).\n")
        self.assertEqual(result.stderr, "")
        self.assertEqual(env.read_text(), f'API_KEY="{FAKE}"\n')
        self.assertEqual(stat.S_IMODE(env.stat().st_mode), 0o600)
        self.assert_secret_only_in(env)

    def test_a_missing_item_or_a_bad_key_writes_nothing(self):
        self.install()
        env = self.work / ".env"
        missing = self.run_cli("secret", "export", "--service", "svc", "--account", "none", "--env", str(env), "--key", "K")
        self.assertEqual((missing.returncode, missing.stdout), (1, ""))
        self.assertIn("no Keychain item for svc/none", missing.stderr)
        keychain.store("svc", "acct", FAKE)
        bad = self.run_cli("secret", "export", "--service", "svc", "--account", "acct", "--env", str(env), "--key", "9K")
        self.assertEqual((bad.returncode, bad.stdout), (1, ""))
        self.assertNotIn(FAKE, bad.stderr)
        self.assertFalse(env.exists())

    def test_a_symlinked_env_is_refused(self):
        self.install()
        keychain.store("svc", "acct", FAKE)
        target = self.work / "elsewhere"
        target.write_text("keep\n")
        (self.work / ".env").symlink_to(target)
        result = self.run_cli("secret", "export", "--service", "svc", "--account", "acct", "--env", str(self.work / ".env"), "--key", "K")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertEqual(target.read_text(), "keep\n")


if __name__ == "__main__":
    unittest.main()
