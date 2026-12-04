import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "guard.py"
PATTERNS = "forbidden-word\nsecret[-_]?name"


def run_guard(*args, patterns=PATTERNS, cwd=None):
    env = {k: v for k, v in os.environ.items() if k != "GUARD_PATTERNS"}
    if patterns is not None:
        env["GUARD_PATTERNS"] = patterns
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, text=True, env=env, cwd=cwd,
    )


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env
    ).stdout.strip()


class TextMode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def write(self, content):
        path = self.dir / "input.txt"
        path.write_bytes(content.encode("utf-8"))
        return str(path)

    def test_match_reports_location_only(self):
        result = run_guard("text", "--name", "title", self.write("fine\nhas forbidden-word here\n"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines()[0], "title:2")
        self.assertEqual(
            result.stdout.splitlines()[-1],
            "guard: 1 finding(s); fix the content, do not weaken the guard",
        )
        for text in (result.stdout, result.stderr):
            self.assertNotIn("forbidden-word", text)
            self.assertNotIn("secret", text)

    def test_no_match_exits_zero(self):
        result = run_guard("text", "--name", "body", self.write("all good\n"))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_comments_and_blank_lines_in_patterns_are_ignored(self):
        patterns = "# a comment\n\n   \nforbidden-word\n#secret-name"
        clean = run_guard("text", "--name", "t", self.write("secret-name\n"), patterns=patterns)
        self.assertEqual(clean.returncode, 0)
        hit = run_guard("text", "--name", "t", self.write("forbidden-word\n"), patterns=patterns)
        self.assertEqual(hit.returncode, 1)

    def test_case_insensitive(self):
        result = run_guard("text", "--name", "t", self.write("a FORBIDDEN-Word\nSecret_Name\n"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines()[:2], ["t:1", "t:2"])

    def test_no_patterns_fails_closed(self):
        path = self.write("anything\n")
        for patterns in (None, "", "# only a comment\n\n"):
            result = run_guard("text", "--name", "t", path, patterns=patterns)
            self.assertEqual(result.returncode, 2)
            self.assertIn("guard: no patterns configured", result.stderr + result.stdout)

    def test_invalid_pattern_names_only_its_number(self):
        patterns = "# comment\nforbidden-word\n\nbroken[unclosed-secret"
        result = run_guard("text", "--name", "t", self.write("x\n"), patterns=patterns)
        self.assertEqual(result.returncode, 2)
        out = result.stdout + result.stderr
        self.assertIn("guard: pattern 2 is not a valid regular expression", out)
        self.assertNotIn("broken", out)
        self.assertNotIn("unclosed", out)
        self.assertNotIn("forbidden", out)

    def test_unexpected_error_prints_only_the_class_name(self):
        # A directory where a file is expected raises an OSError subclass.
        result = run_guard("text", "--name", "t", str(self.dir))
        self.assertEqual(result.returncode, 2)
        out = result.stdout + result.stderr
        self.assertIn("IsADirectoryError", out)
        self.assertNotIn("Traceback", out)
        self.assertNotIn(str(self.dir), out)
        self.assertNotIn("forbidden-word", out)

    def test_usage_error_exits_two(self):
        self.assertEqual(run_guard("bogus").returncode, 2)
        self.assertEqual(run_guard().returncode, 2)


class GitModes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = self.tmp.name
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "Test User")
        git(self.repo, "config", "user.email", "test@example.invalid")
        git(self.repo, "config", "commit.gpgsign", "false")

    def commit(self, message, **files):
        for name, content in files.items():
            (Path(self.repo) / name).write_text(content)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def test_commits_reports_short_sha_and_line(self):
        base = self.commit("initial", a="one\n")
        bad = self.commit("subject\n\nbody has forbidden-word inside", a="two\n")
        self.commit("clean commit", a="three\n")
        head = git(self.repo, "rev-parse", "HEAD")
        result = run_guard("commits", base, head, cwd=self.repo)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines()[0], f"commit {bad[:7]}:3")
        self.assertNotIn("forbidden-word", result.stdout + result.stderr)

    def test_commits_clean_and_subject_match(self):
        base = self.commit("initial", a="one\n")
        self.commit("fine", a="two\n")
        head = git(self.repo, "rev-parse", "HEAD")
        self.assertEqual(run_guard("commits", base, head, cwd=self.repo).returncode, 0)
        bad = self.commit("secret_name in subject", a="three\n")
        head = git(self.repo, "rev-parse", "HEAD")
        result = run_guard("commits", base, head, cwd=self.repo)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines()[0], f"commit {bad[:7]}:1")

    def test_diff_reports_added_line_at_new_line_number(self):
        base = self.commit("initial", f="l1\nl2\nl3\n")
        git(self.repo, "checkout", "-q", "-b", "topic")
        head = self.commit("change", f="l1\nl2\nnew forbidden-word line\nl3\n")
        result = run_guard("diff", base, head, cwd=self.repo)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines()[0], "f:3")
        self.assertNotIn("forbidden-word", result.stdout + result.stderr)

    def test_diff_ignores_removed_and_context_lines(self):
        base = self.commit("initial", f="keep forbidden-word\nremove secret-name\nz\n")
        git(self.repo, "checkout", "-q", "-b", "topic")
        head = self.commit("change", f="keep forbidden-word\nz\nadded clean\n")
        result = run_guard("diff", base, head, cwd=self.repo)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout, "")

    def test_diff_does_not_check_the_file_header(self):
        base = self.commit("initial", a="x\n")
        git(self.repo, "checkout", "-q", "-b", "topic")
        head = self.commit("add", **{"forbidden-word.txt": "clean\n"})
        # The path itself is not an added line; only content is checked.
        self.assertEqual(run_guard("diff", base, head, cwd=self.repo).returncode, 0)

    def diff_findings(self, content, name="f"):
        if not hasattr(self, "base"):
            self.base = self.commit("initial", **{name: "start\n"})
        base = self.base
        self.branches = getattr(self, "branches", 0) + 1
        git(self.repo, "checkout", "-q", "-B", f"topic{self.branches}", base)
        path = Path(self.repo) / name
        path.write_bytes(content.encode("utf-8"))
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "change")
        head = git(self.repo, "rev-parse", "HEAD")
        return run_guard("diff", base, head, cwd=self.repo)

    def test_diff_finds_patterns_after_other_line_separators(self):
        for sep in ("\x0c", "\r", "\u2028", "\x85", "\x1c"):
            with self.subTest(sep=repr(sep)):
                result = self.diff_findings(f"start\nx{sep}forbidden-word\nz\n")
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertEqual(result.stdout.splitlines()[0], "f:2")

    def test_forged_diff_header_inside_an_added_line_hides_nothing(self):
        result = self.diff_findings(
            "start\nx\u2028diff --git a/q b/q\nforbidden-word\n"
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(result.stdout.splitlines()[0], "f:3")

    def test_diff_file_name_with_a_space_has_no_tab(self):
        result = self.diff_findings("start\nforbidden-word\n", name="x y.txt")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines()[0], "x y.txt:2")

    def test_commit_message_with_unicode_separator_keeps_line_numbers(self):
        base = self.commit("initial", a="one\n")
        bad = self.commit("subject\n\nbody\u2028more\nforbidden-word", a="two\n")
        head = git(self.repo, "rev-parse", "HEAD")
        result = run_guard("commits", base, head, cwd=self.repo)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines()[0], f"commit {bad[:7]}:4")


class TextSeparators(TextMode):
    def test_text_with_unicode_separator_keeps_line_numbers(self):
        result = run_guard(
            "text", "--name", "t", self.write("a\u2028b\nforbidden-word\n")
        )
        self.assertEqual(result.stdout.splitlines()[0], "t:2")

    def test_text_finds_pattern_after_carriage_return(self):
        result = run_guard("text", "--name", "t", self.write("x\rforbidden-word\n"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.splitlines()[0], "t:1")


if __name__ == "__main__":
    unittest.main()
