import os
import subprocess
import unittest
from unittest import mock

from outfitter import keychain, notify, paths
from tests.stand_ins import Osascript
from tests.test_installer import Scratch

NOT_INSTALLED = "outfitter is not installed: run outfitter install"
SHOWN = "Shown as a notification on this Mac."


class Notify(Scratch):
    """A scratch home with the global install and a stand-in security and osascript."""

    def setUp(self):
        super().setUp()
        self.osascript = Osascript(self.tmp / "osascript-stand-in")
        self.env.update(OUTFITTER_OSASCRIPT=str(self.osascript.executable))
        patch = mock.patch.dict(os.environ, self.env)
        patch.start()
        self.addCleanup(patch.stop)

    def install(self):
        self.assertEqual(self.run_cli("install", "--yes").returncode, 0)


class Installed(Notify):
    def test_every_command_needs_the_install(self):
        for args in (("send", "hi"), ("status",)):
            with self.subTest(args=args):
                result = self.run_cli("notify", *args)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn(NOT_INSTALLED, result.stderr)
        self.assertEqual(self.osascript.calls(), [])


class KeychainWrapper(Notify):
    def test_store_sends_one_command_on_stdin_and_nothing_secret_in_argv(self):
        keychain.store("outfitter", "a-token", "123456:TEST-token_value")
        (call,) = self.keychain.calls()
        self.assertEqual(call["argv"], ["-i"])
        self.assertEqual(
            call["stdin"].strip(),
            f'add-generic-password -s outfitter -a a-token -U -w "{"123456:TEST-token_value"}"',
        )
        self.assertEqual(self.keychain.items(), {"outfitter/a-token": "123456:TEST-token_value"})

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


class Gone(Notify):
    def test_setup_and_wait_no_longer_exist(self):
        self.install()
        for args in (("setup",), ("wait", "--timeout", "1")):
            with self.subTest(args=args):
                result = self.run_cli("notify", *args)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn("usage: outfitter notify", result.stderr)
        self.assertEqual(self.osascript.calls(), [])
        self.assertEqual(self.keychain.calls(), [])
        self.assertFalse((self.state_dir / "notify.json").exists())

    def test_nothing_of_the_removed_options_is_left_in_the_help(self):
        text = self.run_cli("notify", "--help").stdout + self.run_cli("notify", "send", "--help").stdout
        for word in ("setup", "wait", "--timeout", "buttons"):
            self.assertNotIn(word, text)


class Send(Notify):
    def test_it_shows_the_notice_with_the_text_and_links_as_one_argument(self):
        self.install()
        result = self.run_cli(
            "notify", "send", "Log in to Stripe", "--link", "Open=https://example.test/a=b", "--link", "Docs=https://example.test/d"
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, SHOWN + "\n", ""))
        (argv,) = self.osascript.calls()
        self.assertEqual(argv[-1], "Log in to Stripe\nOpen: https://example.test/a=b\nDocs: https://example.test/d")
        self.assertEqual(self.keychain.calls(), [])
        self.assertFalse((self.state_dir / "notify.json").exists())

    def test_the_text_is_an_argument_of_a_constant_script(self):
        self.install()
        text = 'He said "hi" \\ and $(whoami)'
        result = self.run_cli("notify", "send", text)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, SHOWN))
        (argv,) = self.osascript.calls()
        self.assertEqual(argv[-1], text)
        self.assertNotIn(text, " ".join(argv[:-1]))

    def test_more_than_three_links_or_a_bad_link_is_a_usage_error(self):
        self.install()
        links = [x for n in range(4) for x in ("--link", f"L{n}=https://example.test/{n}")]
        for args in (links, ["--link", "nolabel"], ["--link", "L=ftp://x"]):
            with self.subTest(args=args):
                result = self.run_cli("notify", "send", "hi", *args)
                self.assertEqual(result.returncode, 2)
        self.assertEqual(self.osascript.calls(), [])

    def test_it_fails_with_one_line_when_the_notice_cannot_be_shown(self):
        self.install()
        self.env["OUTFITTER_OSASCRIPT"] = str(self.tmp / "missing")
        result = self.run_cli("notify", "send", "hi")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertEqual(len(result.stderr.strip().splitlines()), 1)
        self.assertIn("could not show a notification", result.stderr)


class Status(Notify):
    def test_it_says_notices_go_to_this_mac(self):
        self.install()
        result = self.run_cli("notify", "status")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Notices are shown on this Mac", result.stdout)
        self.assertIn("osascript: found", result.stdout)

    def test_it_says_when_osascript_is_missing(self):
        self.install()
        self.env["OUTFITTER_OSASCRIPT"] = str(self.tmp / "missing")
        result = self.run_cli("notify", "status")
        self.assertEqual(result.returncode, 0)
        self.assertIn("osascript: not found", result.stdout)


class Purge(Notify):
    def test_purge_removes_a_leftover_config_and_touches_no_keychain_item(self):
        self.install()
        (self.state_dir / "notify.json").write_text("{}")
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.state_dir.exists())
        self.assertEqual(self.keychain.calls(), [])
        self.assertNotIn("Keychain", result.stdout)

    def test_a_plain_uninstall_keeps_a_leftover_config(self):
        self.install()
        (self.state_dir / "notify.json").write_text("{}")
        self.assertEqual(self.run_cli("uninstall", "--yes").returncode, 0)
        self.assertTrue((self.state_dir / "notify.json").exists())


class Help(Notify):
    def test_the_group_and_each_subcommand_have_help(self):
        for args in ((), ("send",), ("status",)):
            with self.subTest(args=args):
                result = self.run_cli("notify", *args, "--help")
                self.assertEqual(result.returncode, 0)
                self.assertIn("usage: outfitter notify", result.stdout)
        self.assertIn("--link", self.run_cli("notify", "send", "--help").stdout)

    def test_naming_no_action_is_a_usage_error(self):
        self.assertEqual(self.run_cli("notify").returncode, 2)


if __name__ == "__main__":
    unittest.main()
