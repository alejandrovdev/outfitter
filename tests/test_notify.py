import os
import subprocess
import unittest
from unittest import mock

from outfitter import keychain, notify, paths
from tests.stand_ins import Osascript, Telegram
from tests.test_installer import Scratch, snapshot

TOKEN = "123456:TEST-token_value"
CHAT = 4242
NOT_INSTALLED = "outfitter is not installed: run outfitter install"
NOT_SET_UP = "Telegram is not set up: shown as a notification on this Mac."


class Notify(Scratch):
    """A scratch home with the global install, stand-in Telegram, security and osascript."""

    def setUp(self):
        super().setUp()
        self.telegram = Telegram(TOKEN)
        self.addCleanup(self.telegram.stop)
        self.osascript = Osascript(self.tmp / "osascript-stand-in")
        self.env.update(
            OUTFITTER_TELEGRAM_API=self.telegram.url,
            OUTFITTER_OSASCRIPT=str(self.osascript.executable),
        )
        patch = mock.patch.dict(os.environ, self.env)
        patch.start()
        self.addCleanup(patch.stop)

    def install(self):
        self.assertEqual(self.run_cli("install", "--yes").returncode, 0)

    def configure(self):
        """Install, then set Telegram up through the setup function (the terminal glue is thin)."""
        self.install()
        self.telegram.text(1, CHAT, "hello", 50)
        out = []
        code = notify.setup(paths.from_environment(), TOKEN, emit=out.append, emit_error=out.append, wait_seconds=3)
        self.assertEqual(code, 0, out)
        self.telegram.updates.clear()
        return out

    def config(self):
        import json

        return json.loads((self.state_dir / "notify.json").read_text())


class Installed(Notify):
    def test_every_command_needs_the_install(self):
        for args in (("send", "hi"), ("wait", "--timeout", "1"), ("status",), ("setup",)):
            with self.subTest(args=args):
                result = self.run_cli("notify", *args)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn(NOT_INSTALLED, result.stderr)
        self.assertEqual(self.telegram.requests, [])
        self.assertEqual(self.osascript.calls(), [])


class KeychainWrapper(Notify):
    def test_store_sends_one_command_on_stdin_and_nothing_secret_in_argv(self):
        keychain.store("outfitter", "telegram-bot-token", TOKEN)
        (call,) = self.keychain.calls()
        self.assertEqual(call["argv"], ["-i"])
        self.assertEqual(
            call["stdin"].strip(),
            f'add-generic-password -s outfitter -a telegram-bot-token -U -w "{TOKEN}"',
        )
        self.assertEqual(self.keychain.items(), {"outfitter/telegram-bot-token": TOKEN})

    def test_read_and_delete_use_the_security_commands(self):
        keychain.store("outfitter", "a", "s3cret")
        self.assertEqual(keychain.read("outfitter", "a"), "s3cret")
        self.assertEqual(self.keychain.calls()[-1]["argv"], ["find-generic-password", "-s", "outfitter", "-a", "a", "-w"])
        self.assertTrue(keychain.delete("outfitter", "a"))
        self.assertEqual(
            self.keychain.calls()[-1]["argv"], ["delete-generic-password", "-s", "outfitter", "-a", "a"]
        )
        self.assertIsNone(keychain.read("outfitter", "a"))
        self.assertFalse(keychain.delete("outfitter", "a"))

    def test_a_secret_that_needs_escaping_is_refused(self):
        for secret in ('a"b', "a\\b", "a\nb", "a\0b", ""):
            with self.subTest(secret=secret), self.assertRaises(keychain.KeychainError):
                keychain.store("outfitter", "a", secret)
        self.assertEqual(self.keychain.calls(), [])

    def test_the_executable_comes_from_the_environment_and_a_missing_one_is_an_error(self):
        with mock.patch.dict(os.environ, {"OUTFITTER_SECURITY": str(self.tmp / "missing")}):
            with self.assertRaises(keychain.KeychainError):
                keychain.store("outfitter", "a", "x")
            self.assertIsNone(keychain.read("outfitter", "a"))
            self.assertFalse(keychain.delete("outfitter", "a"))
        with mock.patch.dict(os.environ, {"OUTFITTER_SECURITY": ""}):
            self.assertEqual(paths.security_command(), "/usr/bin/security")


class Setup(Notify):
    def test_it_needs_a_terminal(self):
        self.install()
        result = self.run_cli("notify", "setup")
        self.assertEqual(result.returncode, 2)
        self.assertIn(
            "notify setup needs a terminal: the bot token is typed, never passed as an argument", result.stderr
        )
        self.assertEqual(self.telegram.requests, [])

    def test_a_good_token_is_stored_in_the_keychain_and_the_chat_in_the_config(self):
        self.install()
        self.telegram.text(7, CHAT, "hello", 50)
        out, errors = [], []
        code = notify.setup(paths.from_environment(), TOKEN, emit=out.append, emit_error=errors.append, wait_seconds=3)
        self.assertEqual((code, errors), (0, []))
        self.assertEqual(out[-1], "Telegram is set up: messages go to Ada.")
        self.assertEqual(self.keychain.items(), {"outfitter/telegram-bot-token": TOKEN})
        self.assertEqual(self.config()["chat_id"], CHAT)
        self.assertEqual(self.config()["offset"], 8)
        self.assertEqual(oct((self.state_dir / "notify.json").stat().st_mode & 0o777), "0o600")
        self.assertTrue(any("send any message" in line for line in out))

    def test_a_bad_token_stores_nothing(self):
        self.install()
        self.telegram.fail.add("getMe")
        errors = []
        code = notify.setup(paths.from_environment(), TOKEN, emit=lambda text: None, emit_error=errors.append, wait_seconds=1)
        self.assertEqual(code, 1)
        self.assertTrue(errors)
        self.assertEqual(self.keychain.items(), {})
        self.assertFalse((self.state_dir / "notify.json").exists())

    def test_no_message_in_time_leaves_nothing_configured(self):
        self.install()
        errors, out = [], []
        code = notify.setup(paths.from_environment(), TOKEN, emit=out.append, emit_error=errors.append, wait_seconds=1)
        self.assertEqual(code, 1)
        self.assertIn("Waiting up to 1 second.", out[0])
        self.assertIn("No message reached the bot", errors[-1])
        self.assertFalse((self.state_dir / "notify.json").exists())

    def test_a_token_with_a_quote_is_refused_before_anything_is_stored(self):
        self.install()
        errors = []
        code = notify.setup(paths.from_environment(), 'a"b', emit=lambda text: None, emit_error=errors.append, wait_seconds=1)
        self.assertEqual(code, 1)
        self.assertEqual(self.keychain.calls(), [])


class BadTokens(Notify):
    def test_a_token_that_is_not_a_bot_token_is_refused_without_echoing_it(self):
        self.install()
        for token in ("12:ab cd", "12:ab\tcd", "12:ab\x01cd", "nocolon", "12:", ":abc"):
            with self.subTest(token=token):
                out, errors = [], []
                code = notify.setup(paths.from_environment(), token, emit=out.append, emit_error=errors.append, wait_seconds=1)
                self.assertEqual(code, 1)
                self.assertTrue(errors)
                for text in out + errors:
                    self.assertNotIn(token.strip(), text)
        self.assertEqual(self.telegram.requests, [])
        self.assertEqual(self.keychain.calls(), [])

    def test_a_bad_stored_token_never_reaches_the_url_or_a_traceback(self):
        self.configure()
        keychain.store("outfitter", "telegram-bot-token", "12:ab\tcd")
        for args in (("send", "hi"), ("wait", "--timeout", "1")):
            result = self.run_cli("notify", *args)
            self.assertNotIn("Traceback", result.stderr)
            self.assertNotIn("ab\tcd", result.stdout + result.stderr)

    def test_a_scheme_less_api_base_gives_a_redacted_error_and_no_traceback(self):
        self.configure()
        env = {**self.env, "OUTFITTER_TELEGRAM_API": "nourl"}
        sent = self.run_cli("notify", "send", "hi", env=env)
        waited = self.run_cli("notify", "wait", "--timeout", "1", env=env)
        self.assertEqual(sent.returncode, 0)
        self.assertIn("Telegram failed:", sent.stdout)
        self.assertEqual(waited.returncode, 1)
        for result in (sent, waited):
            self.assertNotIn("Traceback", result.stderr)
            self.assertNotIn(TOKEN, result.stdout + result.stderr)
        self.assertEqual(len(self.osascript.calls()), 1)


class Plural(unittest.TestCase):
    def test_one_second_and_n_seconds(self):
        self.assertEqual(notify.seconds(1), "1 second")
        self.assertEqual(notify.seconds(1.0), "1 second")
        self.assertEqual(notify.seconds(2), "2 seconds")
        self.assertEqual(notify.seconds(0.5), "0.5 seconds")


class Send(Notify):
    def test_it_sends_with_the_link_buttons_and_the_two_callback_buttons(self):
        self.configure()
        result = self.run_cli(
            "notify", "send", "Log in to Stripe", "--link", "Open=https://example.test/a=b", "--link", "Docs=https://example.test/d"
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "Sent to Telegram.\n", ""))
        (sent,) = self.telegram.calls("sendMessage")
        self.assertEqual(sent["chat_id"], CHAT)
        self.assertEqual(sent["text"], "Log in to Stripe")
        buttons = [b for row in sent["reply_markup"]["inline_keyboard"] for b in row]
        self.assertEqual(
            buttons,
            [
                {"text": "Open", "url": "https://example.test/a=b"},
                {"text": "Docs", "url": "https://example.test/d"},
                {"text": "Done", "callback_data": "done"},
                {"text": "Cancel", "callback_data": "cancel"},
            ],
        )
        self.assertEqual(self.config()["last_message_id"], 101)
        self.assertEqual(self.osascript.calls(), [])

    def test_more_than_three_links_or_a_bad_link_is_a_usage_error(self):
        self.configure()
        links = [x for n in range(4) for x in ("--link", f"L{n}=https://example.test/{n}")]
        for args in (links, ["--link", "nolabel"], ["--link", "L=ftp://x"]):
            with self.subTest(args=args):
                result = self.run_cli("notify", "send", "hi", *args)
                self.assertEqual(result.returncode, 2)
        self.assertEqual(self.telegram.calls("sendMessage"), [])

    def test_without_setup_it_falls_back_to_a_notification_with_the_text_as_an_argument(self):
        self.install()
        text = 'He said "hi" \\ and $(whoami)'
        result = self.run_cli("notify", "send", text)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, NOT_SET_UP))
        (argv,) = self.osascript.calls()
        self.assertEqual(argv[-1], text)
        self.assertNotIn(text, " ".join(argv[:-1]))
        self.assertEqual(self.telegram.requests, [])

    def test_a_failing_request_falls_back_and_says_why(self):
        self.configure()
        self.telegram.fail.add("sendMessage")
        result = self.run_cli("notify", "send", "hi")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Telegram failed:", result.stdout)
        self.assertIn("shown as a notification on this Mac.", result.stdout)
        self.assertEqual(len(self.osascript.calls()), 1)

    def test_it_fails_when_neither_telegram_nor_the_local_notice_works(self):
        self.install()
        self.env["OUTFITTER_OSASCRIPT"] = str(self.tmp / "missing")
        result = self.run_cli("notify", "send", "hi")
        self.assertEqual(result.returncode, 1)
        self.assertIn("could not show a notification", result.stderr)


class Wait(Notify):
    def sent(self):
        self.assertEqual(self.run_cli("notify", "send", "go").returncode, 0)
        return self.config()["last_message_id"]

    def test_a_button_press_is_the_answer_and_is_acknowledged(self):
        self.configure()
        message = self.sent()
        self.telegram.press(10, CHAT, "done", message)
        result = self.run_cli("notify", "wait", "--timeout", "3")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "done\n", ""))
        (answered,) = self.telegram.calls("answerCallbackQuery")
        self.assertEqual(answered["callback_query_id"], "cb10")

    def test_cancel_is_reported(self):
        self.configure()
        self.telegram.press(10, CHAT, "cancel", self.sent())
        self.assertEqual(self.run_cli("notify", "wait", "--timeout", "3").stdout, "cancel\n")

    def test_a_text_message_is_the_answer(self):
        self.configure()
        message = self.sent()
        self.telegram.text(10, CHAT, "use the second one", message + 1)
        self.assertEqual(self.run_cli("notify", "wait", "--timeout", "3").stdout, "use the second one\n")

    def test_other_chats_and_older_messages_are_ignored(self):
        self.configure()
        message = self.sent()
        self.telegram.text(10, 999, "not you", message + 1)
        self.telegram.press(11, 999, "done", message)
        self.telegram.text(12, CHAT, "old", message - 1)
        self.telegram.text(13, CHAT, "mine", message + 2)
        result = self.run_cli("notify", "wait", "--timeout", "3")
        self.assertEqual(result.stdout, "mine\n")

    def test_an_answer_is_never_read_twice(self):
        self.configure()
        message = self.sent()
        self.telegram.text(10, CHAT, "first", message + 1)
        self.assertEqual(self.run_cli("notify", "wait", "--timeout", "3").stdout, "first\n")
        self.assertEqual(self.config()["offset"], 11)
        again = self.run_cli("notify", "wait", "--timeout", "1")
        self.assertEqual((again.returncode, again.stdout), (1, ""))
        self.assertIn("No answer within 1 second.", again.stderr)
        self.telegram.text(11, CHAT, "second", message + 2)
        self.assertEqual(self.run_cli("notify", "wait", "--timeout", "3").stdout, "second\n")

    def test_it_polls_from_the_stored_offset(self):
        self.configure()
        self.sent()
        self.run_cli("notify", "wait", "--timeout", "1")
        self.assertEqual(self.telegram.calls("getUpdates")[-1]["offset"], 2)

    def test_a_send_during_the_wait_keeps_its_message_id(self):
        self.configure()
        self.sent()
        real = notify.updates

        def interleaved(token, offset, timeout):
            self.assertEqual(self.run_cli("notify", "send", "second").returncode, 0)
            return real(token, offset, timeout)

        self.telegram.text(10, 999, "other chat", 500)
        self.telegram.text(11, CHAT, "answer", 900)
        with mock.patch.object(notify, "updates", interleaved):
            self.assertEqual(notify.wait(paths.from_environment(), 3, emit=lambda text: None), 0)
        self.assertEqual(self.config()["last_message_id"], 102)
        self.assertEqual(self.config()["offset"], 12)

    def test_malformed_updates_are_skipped(self):
        self.configure()
        message = self.sent()
        self.telegram.updates += [
            {},
            {"update_id": 5},
            {"update_id": 6, "message": {}},
            {"update_id": 7, "message": {"chat": "x", "message_id": "y", "text": 1}},
            {"update_id": 8, "callback_query": {"data": "done"}},
            {"update_id": 9, "callback_query": {"message": [], "data": []}},
        ]
        self.telegram.text(10, CHAT, "fine", message + 1)
        result = self.run_cli("notify", "wait", "--timeout", "3")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "fine\n", ""))

    def test_without_setup_it_fails(self):
        self.install()
        result = self.run_cli("notify", "wait", "--timeout", "1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Telegram is not set up", result.stderr)
        self.assertEqual(self.telegram.requests, [])


class Status(Notify):
    def test_it_says_whether_telegram_is_set_up(self):
        self.install()
        result = self.run_cli("notify", "status")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Telegram: not set up", result.stdout)
        self.assertIn("Fallback: a notification on this Mac", result.stdout)
        self.configure()
        result = self.run_cli("notify", "status")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Telegram: set up", result.stdout)
        self.assertIn(f"Chat: Ada ({CHAT})", result.stdout)
        self.assertNotIn(TOKEN, result.stdout)


class Secrecy(Notify):
    def test_the_token_never_reaches_output_errors_or_files(self):
        out = self.configure()
        outputs = list(out)
        self.run_cli("notify", "send", "hi")
        self.telegram.fail.update({"sendMessage", "getUpdates"})
        for args in (("send", "hi"), ("wait", "--timeout", "1"), ("status",)):
            result = self.run_cli("notify", *args)
            outputs += [result.stdout, result.stderr]
        # a server that echoes the request line back must not leak it either
        with mock.patch.dict(os.environ, {"OUTFITTER_TELEGRAM_API": "http://127.0.0.1:1"}):
            result = self.run_cli("notify", "send", "hi", env={**self.env, "OUTFITTER_TELEGRAM_API": "http://127.0.0.1:1"})
            outputs += [result.stdout, result.stderr]
        for text in outputs:
            self.assertNotIn(TOKEN, text)
        for name in snapshot(self.state_dir):
            full = self.state_dir / name
            if full.is_file():
                self.assertNotIn(TOKEN.encode(), full.read_bytes(), name)

    def test_errors_carry_a_redacted_url(self):
        error = notify.TelegramError(f"failed http://x/bot{TOKEN}/getMe", TOKEN)
        self.assertNotIn(TOKEN, str(error))
        self.assertIn("<token>", str(error))


class Purge(Notify):
    def test_purge_deletes_the_keychain_item_and_the_config(self):
        self.configure()
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.keychain.items(), {})
        self.assertFalse((self.state_dir / "notify.json").exists())
        self.assertFalse(self.state_dir.exists())

    def test_purge_without_a_keychain_item_is_not_an_error(self):
        self.install()
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_plain_uninstall_keeps_both(self):
        self.configure()
        self.assertEqual(self.run_cli("uninstall", "--yes").returncode, 0)
        self.assertEqual(self.keychain.items(), {"outfitter/telegram-bot-token": TOKEN})
        self.assertTrue((self.state_dir / "notify.json").exists())


class Help(Notify):
    def test_the_group_and_each_subcommand_have_help(self):
        for args in ((), ("setup",), ("send",), ("wait",), ("status",)):
            with self.subTest(args=args):
                result = self.run_cli("notify", *args, "--help")
                self.assertEqual(result.returncode, 0)
                self.assertIn("usage: outfitter notify", result.stdout)
        self.assertIn("--timeout", self.run_cli("notify", "wait", "--help").stdout)
        self.assertIn("--link", self.run_cli("notify", "send", "--help").stdout)

    def test_naming_no_action_is_a_usage_error(self):
        self.assertEqual(self.run_cli("notify").returncode, 2)


if __name__ == "__main__":
    unittest.main()
