import json
import os
import stat
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

from outfitter.cli import parser
from tests.test_installer import Scratch

RECORD = "TECH_STACK.probes.json"
EMAIL = "someone.private@example.com"
TOKEN = "tok_live_ABC123xyz"

TOOL = textwrap.dedent(
    """\
    #!{python}
    import sys, time
    mode = sys.argv[1]
    if mode == "ok":
        print("whoami: someone.private@example.com")
        print("warn line", file=sys.stderr)
    elif mode == "fail":
        sys.exit(3)
    elif mode == "slow":
        time.sleep(30)
    elif mode == "stdin":
        sys.stdout.write("got:" + sys.stdin.read())
    elif mode == "pwd":
        import os
        print(os.getcwd())
    """
)


class ProbeCase(Scratch):
    def setUp(self):
        super().setUp()
        self.project = self.tmp / "project"
        self.project.mkdir()
        tool = self.tmp / "tool"
        tool.write_text(TOOL.format(python=sys.executable))
        tool.chmod(0o755)
        self.tool = str(tool)

    def probe(self, *args, stdin=subprocess.DEVNULL):
        return self.run_cli("probe", *args, stdin=stdin)

    def run_probe(self, name, *command, extra=(), stdin=subprocess.DEVNULL):
        return self.probe("run", "--name", name, "--cwd", str(self.project), *extra, "--", *command, stdin=stdin)

    def record(self):
        return json.loads((self.project / RECORD).read_text())

    def entry(self, name):
        return next(item for item in self.record() if item["name"] == name)


class RunTests(ProbeCase):
    def test_ok_passes_output_and_records_fields(self):
        result = self.run_probe("cli", self.tool, "ok", TOKEN)
        self.assertEqual(result.returncode, 0)
        self.assertIn(EMAIL, result.stdout)
        self.assertIn("warn line", result.stderr)
        entry = self.entry("cli")
        self.assertEqual(
            set(entry), {"name", "kind", "program", "result", "exit_code", "duration_seconds", "at"}
        )
        self.assertEqual(entry["kind"], "command")
        self.assertEqual(entry["program"], "tool")
        self.assertEqual(entry["result"], "ok")
        self.assertEqual(entry["exit_code"], 0)
        self.assertIsInstance(entry["duration_seconds"], float)
        self.assertRegex(entry["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_neither_output_nor_arguments_are_recorded(self):
        self.run_probe("cli", self.tool, "ok", TOKEN)
        text = (self.project / RECORD).read_text()
        self.assertNotIn(EMAIL, text)
        self.assertNotIn("someone", text)
        self.assertNotIn(TOKEN, text)
        self.assertNotIn(str(self.tmp), text)

    def test_failure_returns_the_exit_code(self):
        result = self.run_probe("cli", self.tool, "fail")
        self.assertEqual(result.returncode, 3)
        entry = self.entry("cli")
        self.assertEqual((entry["result"], entry["exit_code"]), ("fail", 3))

    def test_timeout_is_124_and_recorded(self):
        result = self.run_probe("slow", self.tool, "slow", extra=("--timeout", "1"))
        self.assertEqual(result.returncode, 124)
        entry = self.entry("slow")
        self.assertEqual(entry["result"], "timeout")
        self.assertEqual(entry["exit_code"], 124)
        self.assertLess(entry["duration_seconds"], 10)

    def test_command_not_found_is_127(self):
        result = self.run_probe("ghost", "no-such-program-here")
        self.assertEqual(result.returncode, 127)
        self.assertIn("cannot start", result.stderr)
        entry = self.entry("ghost")
        self.assertEqual((entry["result"], entry["exit_code"]), ("fail", 127))

    def test_stdin_passes_through(self):
        result = subprocess.run(
            [sys.executable, "-I", "-c", __import__("outfitter.cli", fromlist=["BOOT"]).BOOT, str(Path(__file__).resolve().parent.parent),
             "probe", "run", "--name", "cli", "--cwd", str(self.project), "--", self.tool, "stdin"],
            input="hello", capture_output=True, text=True, env=self.env, check=False,
        )
        self.assertEqual(result.stdout, "got:hello")

    def test_runs_in_the_given_folder(self):
        result = self.run_probe("cli", self.tool, "pwd")
        self.assertEqual(os.path.realpath(result.stdout.strip()), os.path.realpath(self.project))

    def test_newer_probe_replaces_older_and_sorted(self):
        self.run_probe("zeta", self.tool, "fail")
        self.run_probe("alpha", self.tool, "ok")
        self.run_probe("zeta", self.tool, "ok")
        record = self.record()
        self.assertEqual([item["name"] for item in record], ["alpha", "zeta"])
        self.assertEqual(self.entry("zeta")["result"], "ok")

    def test_name_rule(self):
        for bad in ("", "-x", ".x", "a b", "a" * 65, "a;b", "é"):
            result = self.run_probe(bad, self.tool, "ok")
            self.assertEqual(result.returncode, 2, bad)
        self.assertFalse((self.project / RECORD).exists())
        self.assertEqual(self.run_probe("scope/pkg@1.v-2_x", self.tool, "ok").returncode, 0)

    def test_needs_a_command_and_a_positive_timeout(self):
        self.assertEqual(self.probe("run", "--name", "x", "--cwd", str(self.project)).returncode, 2)
        result = self.run_probe("x", self.tool, "ok", extra=("--timeout", "0"))
        self.assertEqual(result.returncode, 2)

    def test_symlinked_record_is_refused(self):
        target = self.tmp / "elsewhere.json"
        target.write_text("[]")
        os.symlink(target, self.project / RECORD)
        result = self.run_probe("cli", self.tool, "ok")
        self.assertEqual(result.returncode, 1)
        self.assertIn("symbolic link", result.stderr)
        self.assertEqual(target.read_text(), "[]")

    def test_invalid_record_is_left_untouched(self):
        (self.project / RECORD).write_text("not json")
        result = self.run_probe("cli", self.tool, "ok")
        self.assertEqual(result.returncode, 1)
        self.assertEqual((self.project / RECORD).read_text(), "not json")

    def test_record_lands_in_the_project_root(self):
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        sub = self.project / "deep"
        sub.mkdir()
        self.probe("run", "--name", "cli", "--cwd", str(sub), "--", self.tool, "ok")
        self.assertTrue((self.project / RECORD).exists())
        self.assertFalse((sub / RECORD).exists())


class RecordTests(ProbeCase):
    def test_records_a_model_call(self):
        result = self.probe("record", "--name", "mcp__x__list", "--result", "ok", "--note", "listed 3 items", "--cwd", str(self.project))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(
            {key: value for key, value in self.entry("mcp__x__list").items() if key != "at"},
            {"name": "mcp__x__list", "kind": "model", "result": "ok", "note": "listed 3 items"},
        )

    def test_note_is_optional(self):
        self.probe("record", "--name", "t", "--result", "fail", "--cwd", str(self.project))
        self.assertEqual(self.entry("t")["result"], "fail")

    def test_long_or_multiline_note_is_refused(self):
        for note in ("x" * 121, "a\nb", "a\rb"):
            result = self.probe("record", "--name", "t", "--result", "ok", "--note", note, "--cwd", str(self.project))
            self.assertEqual(result.returncode, 2, repr(note))
        self.assertFalse((self.project / RECORD).exists())
        ok = self.probe("record", "--name", "t", "--result", "ok", "--note", "x" * 120, "--cwd", str(self.project))
        self.assertEqual(ok.returncode, 0)

    def test_result_and_name_are_checked(self):
        self.assertEqual(self.probe("record", "--name", "t", "--result", "timeout", "--cwd", str(self.project)).returncode, 2)
        self.assertEqual(self.probe("record", "--name", "-t", "--result", "ok", "--cwd", str(self.project)).returncode, 2)

    def test_replaces_a_command_entry_of_the_same_name(self):
        self.run_probe("t", self.tool, "ok")
        self.probe("record", "--name", "t", "--result", "fail", "--cwd", str(self.project))
        self.assertEqual(len(self.record()), 1)
        self.assertEqual(self.entry("t")["kind"], "model")

    def test_symlinked_record_is_refused(self):
        target = self.tmp / "elsewhere.json"
        target.write_text("[]")
        os.symlink(target, self.project / RECORD)
        result = self.probe("record", "--name", "t", "--result", "ok", "--cwd", str(self.project))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(target.read_text(), "[]")


class ListTests(ProbeCase):
    def test_empty(self):
        result = self.probe("list", "--cwd", str(self.project))
        self.assertEqual(result.returncode, 0)
        self.assertIn("no probes", result.stdout.lower())
        self.assertEqual(json.loads(self.probe("list", "--json", "--cwd", str(self.project)).stdout), [])

    def test_text_and_json(self):
        self.run_probe("beta", self.tool, "fail")
        self.probe("record", "--name", "alpha", "--result", "ok", "--note", "n", "--cwd", str(self.project))
        result = self.probe("list", "--cwd", str(self.project))
        self.assertEqual(result.returncode, 0)
        lines = result.stdout.strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("alpha") and "ok" in lines[0])
        self.assertTrue(lines[1].startswith("beta") and "fail" in lines[1])
        self.assertRegex(lines[1], r"\d{4}-\d\d-\d\dT")
        data = json.loads(self.probe("list", "--json", "--cwd", str(self.project)).stdout)
        self.assertEqual([item["name"] for item in data], ["alpha", "beta"])
        self.assertEqual(data, self.record())

    def test_invalid_record_exits_1(self):
        (self.project / RECORD).write_text("{}")
        self.assertEqual(self.probe("list", "--cwd", str(self.project)).returncode, 1)


class HelpTests(unittest.TestCase):
    def test_help_says_what_is_recorded(self):
        import io
        from contextlib import redirect_stdout

        for words in (["probe"], ["probe", "run"], ["probe", "record"], ["probe", "list"]):
            buffer = io.StringIO()
            with redirect_stdout(buffer), self.assertRaises(SystemExit):
                parser().parse_args([*words, "--help"])
            text = " ".join(buffer.getvalue().split()).lower()
            if words != ["probe", "list"]:
                self.assertIn("never", text, words)
        buffer = io.StringIO()
        with redirect_stdout(buffer), self.assertRaises(SystemExit):
            parser().parse_args(["probe", "run", "--help"])
        text = " ".join(buffer.getvalue().split()).lower()
        for phrase in ("result", "exit code", "duration", "output", "arguments"):
            self.assertIn(phrase, text)

    def test_group_needs_an_action(self):
        scratch = subprocess.run(
            [sys.executable, "-I", "-c", __import__("outfitter.cli", fromlist=["BOOT"]).BOOT, str(Path(__file__).resolve().parent.parent), "probe"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(scratch.returncode, 2)


class SkillStepTests(unittest.TestCase):
    def test_skill_step(self):
        from tests.test_skill import SKILL

        text = " ".join(SKILL.read_text(encoding="utf-8").split())
        for phrase in ("outfitter probe run", "outfitter probe record", "outfitter probe list", "read-only"):
            self.assertIn(phrase, text)
        self.assertIn("never recommend a tool whose probe is not `ok`", text.lower())


if __name__ == "__main__":
    unittest.main()
