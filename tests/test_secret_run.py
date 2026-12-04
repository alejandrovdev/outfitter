import os
import signal
import subprocess
import sys
import textwrap
import unittest
from unittest import mock

from outfitter import keychain
from outfitter.secret_run import MASK, Masker
from tests.test_installer import Scratch

FAKE = "sk_test_FAKE123"
OTHER = "whsec_FAKE456"
MASKED = MASK.decode()

CHILD = textwrap.dedent(
    """\
    import os, signal, sys, time
    open(sys.argv[1], "a").write("ran\\n")
    mode, rest = sys.argv[2], sys.argv[3:]
    if mode == "env":
        for name in rest:
            print(name + "=" + os.environ.get(name, "<unset>"), flush=True)
            print("err " + name + "=" + os.environ.get(name, "<unset>"), file=sys.stderr, flush=True)
    elif mode == "split":
        value = os.environ[rest[0]]
        for out in (sys.stdout, sys.stderr):
            out.write("head:" + value[:6])
            out.flush()
            time.sleep(0.3)
            out.write(value[6:] + ":tail\\n")
            out.flush()
    elif mode == "stdin":
        sys.stdout.write("got:" + sys.stdin.read())
    elif mode == "exit":
        sys.exit(int(rest[0]))
    elif mode == "kill":
        os.kill(os.getpid(), int(rest[0]))
        time.sleep(5)
    elif mode == "plain":
        print("hello")
    """
)


class MaskerTest(unittest.TestCase):
    def feed_in_pieces(self, values, data, size):
        masker = Masker(values)
        out = b""
        for start in range(0, len(data), size):
            out += masker.feed(data[start : start + size])
        return out + masker.finish()

    def test_a_value_is_masked_however_the_stream_is_cut(self):
        data = f"a {FAKE} b {FAKE}{FAKE} c".encode()
        want = f"a {MASKED} b {MASKED}{MASKED} c".encode()
        for size in range(1, len(data) + 1):
            self.assertEqual(self.feed_in_pieces([FAKE.encode()], data, size), want, size)

    def test_a_value_inside_another_value_masks_the_whole_longer_one(self):
        long, short = f"{FAKE}-extra".encode(), FAKE.encode()
        data = b"x " + long + b" y " + short + b" z"
        want = f"x {MASKED} y {MASKED} z".encode()
        for size in range(1, len(data) + 1):
            self.assertEqual(self.feed_in_pieces([short, long], data, size), want, size)

    def test_empty_values_are_ignored_and_other_bytes_pass_unchanged(self):
        data = b"plain \xff\xfe text"
        self.assertEqual(self.feed_in_pieces([b""], data, 3), data)
        self.assertEqual(self.feed_in_pieces([], data, 3), data)

    def test_a_partial_value_at_the_end_is_flushed_as_it_is(self):
        self.assertEqual(self.feed_in_pieces([FAKE.encode()], b"ends sk_test_FA", 4), b"ends sk_test_FA")

    def test_a_partial_value_that_starts_before_a_shorter_match_is_not_leaked(self):
        long, short = b"ABCDEFGH", b"CD"
        want = f"{MASKED}".encode()
        for size in range(1, 9):
            self.assertEqual(self.feed_in_pieces([short, long], b"ABCDEFGH", size), want, size)


class SecretRun(Scratch):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, self.env)
        patch.start()
        self.addCleanup(patch.stop)
        self.work = self.tmp / "work"
        self.work.mkdir()
        self.child = self.work / "child.py"
        self.child.write_text(CHILD)
        self.marker = self.work / "ran"
        keychain.store("svc", "api", FAKE)
        keychain.store("svc", "hook", OTHER)

    def run_secret(self, bindings, *child, stdin=subprocess.DEVNULL):
        args = ["secret", "run"]
        for binding in bindings:
            args += ["--env", binding]
        return self.run_cli(*args, "--", sys.executable, str(self.child), str(self.marker), *child, stdin=stdin)

    def assert_child_never_ran(self):
        self.assertFalse(self.marker.exists())

    def assert_no_value_on_disk(self):
        kept = self.keychain.folder
        for folder, _, names in os.walk(self.tmp):
            if os.path.abspath(folder).startswith(str(kept)):
                continue
            for name in names:
                content = (self.tmp / folder / name).read_bytes()
                for value in (FAKE, OTHER):
                    self.assertNotIn(value.encode(), content, name)

    def test_the_child_sees_the_values_and_both_streams_come_back_masked(self):
        result = self.run_secret(["API_KEY=svc/api", "HOOK=svc/hook"], "env", "API_KEY", "HOOK", "UNSET_ONE")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"API_KEY={MASKED}\nHOOK={MASKED}\nUNSET_ONE=<unset>\n")
        self.assertEqual(result.stderr, f"err API_KEY={MASKED}\nerr HOOK={MASKED}\nerr UNSET_ONE=<unset>\n")
        for value in (FAKE, OTHER):
            self.assertNotIn(value, result.stdout + result.stderr)
        self.assert_no_value_on_disk()

    def test_a_value_split_across_writes_is_masked(self):
        result = self.run_secret(["API_KEY=svc/api"], "split", "API_KEY")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"head:{MASKED}:tail\n")
        self.assertEqual(result.stderr, f"head:{MASKED}:tail\n")

    def test_a_value_inside_another_value_is_masked_whole(self):
        keychain.store("svc", "long", f"{FAKE}-extra")
        result = self.run_secret(["SHORT=svc/api", "LONG=svc/long"], "env", "SHORT", "LONG")
        self.assertEqual(result.stdout, f"SHORT={MASKED}\nLONG={MASKED}\n")
        self.assertNotIn("extra", result.stdout)

    def test_a_value_the_env_writer_refuses_reaches_the_child(self):
        # The Keychain wrapper refuses a double quote, backslash, line break and NUL, but a
        # dollar sign, a backtick or a single quote can be stored; the .env writer refuses them.
        tricky = "p$ss`word'x"
        keychain.store("svc", "tricky", tricky)
        result = self.run_secret(["T=svc/tricky"], "env", "T")
        self.assertEqual(result.stdout, f"T={MASKED}\n")

    def test_standard_input_reaches_the_child(self):
        source = self.work / "input.txt"
        source.write_text("line one\nline two\n")
        with open(source) as handle:
            result = self.run_secret(["API_KEY=svc/api"], "stdin", stdin=handle)
        self.assertEqual(result.stdout, "got:line one\nline two\n")

    def test_the_exit_code_comes_back(self):
        for code in (0, 3, 42):
            self.assertEqual(self.run_secret(["API_KEY=svc/api"], "exit", str(code)).returncode, code)

    def test_a_signal_death_returns_128_plus_the_signal(self):
        result = self.run_secret(["API_KEY=svc/api"], "kill", str(int(signal.SIGTERM)))
        self.assertEqual(result.returncode, 128 + int(signal.SIGTERM))

    def test_a_command_that_cannot_start_exits_127_naming_it(self):
        missing = self.run_cli("secret", "run", "--env", "K=svc/api", "--", "no-such-command-here")
        self.assertEqual((missing.returncode, missing.stdout), (127, ""))
        self.assertIn("no-such-command-here", missing.stderr)
        self.assertEqual(len(missing.stderr.strip().splitlines()), 1)
        plain = self.work / "plain.txt"
        plain.write_text("x")
        notexec = self.run_cli("secret", "run", "--env", "K=svc/api", "--", str(plain))
        self.assertEqual((notexec.returncode, notexec.stdout), (127, ""))
        self.assertIn("plain.txt", notexec.stderr)
        self.assertNotIn(FAKE, missing.stderr + notexec.stderr)

    def test_a_missing_item_fails_before_the_command_starts(self):
        result = self.run_secret(["API_KEY=svc/api", "GONE=svc/nothing"], "plain")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("GONE", result.stderr)
        self.assertIn("svc/nothing", result.stderr)
        self.assertNotIn(FAKE, result.stderr)
        self.assert_child_never_ran()

    def test_malformed_names_and_items_fail_before_the_command_starts(self):
        for binding in ["9BAD=svc/api", "BAD-NAME=svc/api", "NOEQUALS", "K=noslash", "K=/api", "K=svc/", "K=sv c/api", "K=svc/a;b", "=svc/api"]:
            result = self.run_secret([binding], "plain")
            self.assertIn(result.returncode, (1, 2), binding)
            self.assertEqual(result.stdout, "", binding)
            self.assertNotIn(FAKE, result.stderr)
            self.assert_child_never_ran()
        named = self.run_secret(["K=svc/a;b"], "plain")
        self.assertIn("K", named.stderr)
        self.assertIn("svc/a;b", named.stderr)

    def test_an_item_name_with_a_slash_in_the_account_splits_on_the_first_slash(self):
        result = self.run_secret(["K=svc/a/b"], "plain")
        self.assertEqual(result.returncode, 1)
        self.assertIn("svc/a/b", result.stderr)
        self.assert_child_never_ran()

    def test_a_repeated_variable_is_refused(self):
        result = self.run_secret(["K=svc/api", "K=svc/hook"], "plain")
        self.assertIn(result.returncode, (1, 2))
        self.assert_child_never_ran()

    def test_usage_errors_exit_2_without_starting_anything(self):
        none = self.run_cli("secret", "run", "--", sys.executable, str(self.child), str(self.marker), "plain")
        self.assertEqual(none.returncode, 2)
        nocommand = self.run_cli("secret", "run", "--env", "K=svc/api")
        self.assertEqual(nocommand.returncode, 2)
        self.assert_child_never_ran()

    def test_other_secret_actions_still_parse(self):
        result = self.run_cli("secret", "export", "--service", "svc", "--account", "api", "--env", str(self.work / ".env"))
        self.assertEqual(result.returncode, 2)

    def test_the_help_states_the_syntax_and_the_limits(self):
        text = self.run_cli("secret", "run", "--help").stdout
        for phrase in ("--env NAME=<service>/<account>", "never touch a file", "pipe, not a terminal", "network"):
            self.assertIn(phrase, " ".join(text.split()))
