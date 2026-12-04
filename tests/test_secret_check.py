import os
import unittest
from unittest import mock

from outfitter import keychain
from tests.test_installer import Scratch

FAKE = "sk_test_FAKE123"


class SecretCheck(Scratch):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, self.env)
        patch.start()
        self.addCleanup(patch.stop)
        keychain.store("svc", "api", FAKE)
        keychain.store("svc", "hook", "whsec_FAKE456")
        self.before = len(self.keychain.calls())

    def check(self, *items):
        return self.run_cli("secret", "check", *items)

    def lookups(self):
        return [call["argv"] for call in self.keychain.calls()[self.before :]]

    def test_every_item_present_exits_0_without_reading_a_value(self):
        result = self.check("svc/api", "svc/hook")
        self.assertEqual(result.returncode, 0, result.stderr)
        for call in self.lookups():
            self.assertEqual(call[0], "find-generic-password")
            self.assertNotIn("-w", call)
        self.assertEqual(len(self.lookups()), 2)
        self.assertNotIn(FAKE, result.stdout + result.stderr)
        self.assertNotIn("whsec_FAKE456", result.stdout + result.stderr)

    def test_a_missing_item_exits_1_naming_each_missing_one(self):
        result = self.check("svc/api", "svc/nope", "other/key")
        self.assertEqual(result.returncode, 1)
        output = result.stdout + result.stderr
        self.assertIn("svc/nope", output)
        self.assertIn("other/key", output)
        self.assertNotIn("svc/api", output)
        self.assertNotIn(FAKE, output)

    def test_a_malformed_item_exits_2_and_asks_nothing(self):
        for item in ("noslash", "svc/", "/acct", 'svc/a"b', "svc/a b"):
            result = self.check("svc/api", item)
            self.assertEqual(result.returncode, 2, item)
            self.assertIn(item, result.stderr)
        self.assertEqual(self.lookups(), [])

    def test_naming_no_item_is_a_usage_error(self):
        self.assertEqual(self.check().returncode, 2)

    def test_it_needs_no_install_and_has_help(self):
        result = self.run_cli("secret", "check", "--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("<service>/<account>", result.stdout)
        self.assertIn("never", result.stdout.lower())
        self.assertIn("exist", result.stdout.lower())

    def test_the_keychain_wrapper_has_an_existence_check(self):
        self.assertTrue(keychain.exists("svc", "api"))
        self.assertFalse(keychain.exists("svc", "nope"))
        self.assertNotIn("-w", self.keychain.calls()[-1]["argv"])


if __name__ == "__main__":
    unittest.main()
