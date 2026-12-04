import os
import subprocess
import unittest
from pathlib import Path

from tests import NO_TOOLS
from tests.test_skill import SKILL, SKILL_DIR, frontmatter

PROJECT = SKILL_DIR / "templates" / "project"
SHELL = ("doctor", "bootstrap")


class Templates(unittest.TestCase):
    def test_each_template_exists(self):
        for name in (*SHELL, "verify-SKILL.md"):
            self.assertTrue((PROJECT / name).is_file(), name)

    def test_shell_templates_are_posix_sh_and_executable(self):
        for name in SHELL:
            path = PROJECT / name
            self.assertTrue(os.access(path, os.X_OK), name)
            self.assertEqual(path.read_text().splitlines()[0], "#!/bin/sh", name)
            done = subprocess.run(["sh", "-n", str(path)], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("# ADAPT:", path.read_text(), name)

    def test_doctor_template_contract(self):
        text = (PROJECT / "doctor").read_text()
        for needle in ("ok ", "fail ", "  fix: ", "exit 1", "outfitter secret check"):
            self.assertIn(needle, text)
        self.assertNotRegex(text, r"(?m)^\s*(\.|source)\s+\S*\.env")
        self.assertNotRegex(text, r"(cat|grep|sed|head)\s+\S*\.env")
        for write in (" > ", " >> ", "mkdir ", "touch ", "tee "):
            code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
            self.assertNotIn(write, code)

    def test_doctor_template_runs_read_only_and_fails_with_a_fix(self):
        import tempfile

        with tempfile.TemporaryDirectory() as work:
            before = sorted(os.listdir(work))
            done = subprocess.run(
                ["sh", str(PROJECT / "doctor")], cwd=work, capture_output=True, text=True, env={"PATH": os.environ["PATH"], "HOME": work, **NO_TOOLS}
            )
            self.assertEqual(sorted(os.listdir(work)), before)
            self.assertIn(done.returncode, (0, 1))
            if done.returncode == 1:
                self.assertRegex(done.stdout, r"(?m)^fail \S+: ")
                self.assertRegex(done.stdout, r"(?m)^  fix: \S")

    def test_bootstrap_template_is_idempotent_by_design(self):
        text = (PROJECT / "bootstrap").read_text()
        self.assertIn(".worktreeinclude", text)
        self.assertNotRegex(text, r"(?m)^[^#]*WorktreeCreate")
        self.assertRegex(text.lower(), r"idempotent|safe to run again")

    def test_verify_skill_has_the_five_steps_and_portable_frontmatter(self):
        text = (PROJECT / "verify-SKILL.md").read_text()
        fields = frontmatter(text)
        self.assertEqual(set(fields), {"name", "description"})
        self.assertEqual(fields["name"], "verify")
        self.assertTrue(fields["description"].startswith("Use when"))
        positions = [text.lower().index(f"## {n}. {word}") for n, word in enumerate(("launch", "doctor", "drive", "evidence", "clean up"), 1)]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("scripts/doctor", text)
        self.assertRegex(text, r"(?i)without `filename`|never pass `filename`")


class SkillStep(unittest.TestCase):
    def setUp(self):
        self.text = " ".join(SKILL.read_text().split())

    def test_the_step_adapts_the_templates_and_writes_them(self):
        for needle in (
            "templates/project/doctor",
            "templates/project/bootstrap",
            "templates/project/verify-SKILL.md",
            "scripts/doctor",
            "scripts/bootstrap",
            ".claude/skills/verify/SKILL.md",
            ".worktreeinclude",
            "executable",
        ):
            self.assertIn(needle, self.text)

    def test_the_step_comes_after_proving_the_tools_and_ends_with_the_doctor(self):
        step = self.text.index("templates/project/doctor")
        self.assertGreater(step, self.text.index("## 6. Prove each tool"))
        self.assertLess(step, self.text.index("## 11. Report"))
        self.assertIn("outfitter doctor --scope workspace --json", self.text[step:])


if __name__ == "__main__":
    unittest.main()
