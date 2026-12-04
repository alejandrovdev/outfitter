import hashlib
import os
import unittest
from pathlib import Path

from outfitter.workspace import STACK_END, STACK_START, STACK_TEXT
from tests.test_workspace import Workspace

BLOCK = f"{STACK_START}\n{STACK_TEXT}\n{STACK_END}"
SHA = hashlib.sha256(BLOCK.encode()).hexdigest()


class StackRecord(Workspace):
    def setUp(self):
        super().setUp()
        self.install_global()
        self.record = self.project / "TECH_STACK.md"
        self.agents = self.project / "AGENTS.md"
        self.claude_md = self.project / "CLAUDE.md"

    def with_record(self):
        self.record.write_text("# Tech stack\n")

    def stack(self):
        return self.entry().get("stack")


class Linking(StackRecord):
    def test_no_record_links_nothing(self):
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.agents.exists())
        self.assertFalse(self.claude_md.exists())
        self.assertNotIn("stack", self.entry())

    def test_creates_agents_md_and_records_it(self):
        self.with_record()
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.agents.read_text(), BLOCK + "\n")
        self.assertFalse(self.claude_md.exists())
        self.assertEqual(
            self.stack(), {"file": "AGENTS.md", "added": True, "block": SHA, "created": True, "lead": ""}
        )
        self.assertIn(f"added  stack pointer to TECH_STACK.md in {self.agents}", result.stdout)

    def test_agents_md_is_preferred_over_claude_md(self):
        self.with_record()
        self.agents.write_text("agents\n")
        self.claude_md.write_text("claude\n")
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.agents.read_text(), f"agents\n\n{BLOCK}\n")
        self.assertEqual(self.claude_md.read_text(), "claude\n")
        self.assertFalse(self.stack()["created"])

    def test_claude_md_is_used_when_there_is_no_agents_md(self):
        self.with_record()
        self.claude_md.write_text("claude\n")
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.claude_md.read_text(), f"claude\n\n{BLOCK}\n")
        self.assertFalse(self.agents.exists())
        self.assertEqual(self.stack()["file"], "CLAUDE.md")

    def test_keeps_crlf_and_a_missing_final_newline(self):
        self.with_record()
        self.agents.write_bytes(b"one\r\ntwo")
        self.assertEqual(self.ws().returncode, 0)
        crlf = BLOCK.replace("\n", "\r\n")
        self.assertEqual(self.agents.read_bytes(), b"one\r\ntwo\r\n\r\n" + crlf.encode() + b"\r\n")
        self.assertEqual(self.stack()["block"], hashlib.sha256(crlf.encode()).hexdigest())

    def test_idempotent(self):
        self.with_record()
        self.agents.write_text("x\n")
        self.ws()
        after = self.agents.read_bytes()
        ledger = self.ledger.read_text()
        result = self.ws()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.agents.read_bytes(), after)
        self.assertEqual(self.ledger.read_text(), ledger)
        self.assertIn("is up to date", result.stdout)

    def test_foreign_markers_are_preserved_and_reported(self):
        self.with_record()
        foreign = f"top\n{STACK_START}\nsomeone else's text\n{STACK_END}\n"
        self.agents.write_text(foreign)
        result = self.ws()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.agents.read_text(), foreign)
        self.assertIn(f"preserved, not updated: {self.agents} (stack markers not added by outfitter)", result.stdout)
        self.assertNotIn("stack", self.entry())

    def test_edited_block_is_preserved_and_reported(self):
        self.with_record()
        self.ws()
        edited = self.agents.read_text().replace("Read it", "Skim it")
        self.agents.write_text(edited)
        result = self.ws()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.agents.read_text(), edited)
        self.assertIn("the stack block changed since outfitter added it", result.stdout)
        self.assertEqual(self.stack()["block"], SHA)

    def test_a_deleted_block_is_added_again(self):
        self.with_record()
        self.agents.write_text("keep\n")
        self.ws()
        self.agents.write_text("keep\n")
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.agents.read_text(), f"keep\n\n{BLOCK}\n")

    def test_symlinked_instruction_file_is_refused(self):
        self.with_record()
        target = self.tmp / "elsewhere.md"
        target.write_text("outside\n")
        os.symlink(target, self.agents)
        result = self.ws()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(target.read_text(), "outside\n")
        self.assertTrue(os.path.islink(self.agents))
        self.assertIn("a symbolic link or not a text file", result.stdout)
        self.assertFalse(self.claude_md.exists())
        self.assertNotIn("stack", self.entry())

    def test_a_binary_instruction_file_is_refused(self):
        self.with_record()
        self.agents.write_bytes(b"\xff\xfe\x00")
        self.assertEqual(self.ws().returncode, 1)
        self.assertEqual(self.agents.read_bytes(), b"\xff\xfe\x00")

    def test_dry_run_changes_nothing(self):
        self.with_record()
        result = self.ws("install", "--dry-run", yes=False)
        self.assertEqual(result.returncode, 0)
        self.assertIn(f"would add  stack pointer to TECH_STACK.md in {self.agents}", result.stdout)
        self.assertFalse(self.agents.exists())

    def test_the_other_install_steps_are_unchanged(self):
        self.with_record()
        self.ws()
        self.assertEqual(len(self.deny()), 4)
        self.assertIn("outfitter-browser", self.servers())


class Removing(StackRecord):
    def test_a_created_file_is_removed(self):
        self.with_record()
        self.ws()
        result = self.ws("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.agents.exists())
        self.assertTrue(self.record.exists())
        self.assertIn(f"removed  stack pointer from {self.agents}", result.stdout)

    def test_a_pre_existing_file_gets_its_bytes_back(self):
        self.with_record()
        for original in (b"one\r\ntwo\r\n", b"no newline", b"", b"a\n\n\n"):
            self.agents.write_bytes(original)
            self.assertEqual(self.ws().returncode, 0)
            self.assertEqual(self.ws("uninstall").returncode, 0)
            self.assertEqual(self.agents.read_bytes(), original, original)

    def test_content_added_after_the_block_stays(self):
        self.with_record()
        self.agents.write_text("top\n")
        self.ws()
        self.agents.write_text(self.agents.read_text() + "later\n")
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertEqual(self.agents.read_text(), "top\nlater\n")

    def test_a_created_file_with_other_content_stays(self):
        self.with_record()
        self.ws()
        self.agents.write_text(self.agents.read_text() + "mine\n")
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertEqual(self.agents.read_text(), "mine\n")

    def test_an_edited_block_is_preserved_and_reported(self):
        self.with_record()
        self.ws()
        edited = self.agents.read_text().replace("Read it", "Skim it")
        self.agents.write_text(edited)
        result = self.ws("uninstall")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.agents.read_text(), edited)
        self.assertIn("preserved, not removed", result.stdout)
        self.assertEqual(self.stack()["block"], SHA)  # still recorded

    def test_removal_does_not_need_the_record_file(self):
        self.with_record()
        self.ws()
        self.record.unlink()
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertFalse(self.agents.exists())

    def test_a_foreign_block_is_never_removed(self):
        self.with_record()
        foreign = f"{STACK_START}\nother\n{STACK_END}\n"
        self.agents.write_text(foreign)
        self.ws()
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertEqual(self.agents.read_text(), foreign)

    def test_a_symlinked_file_is_not_followed(self):
        self.with_record()
        self.ws()
        real = self.tmp / "real.md"
        real.write_text(self.agents.read_text())
        self.agents.unlink()
        os.symlink(real, self.agents)
        result = self.ws("uninstall")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(real.read_text(), BLOCK + "\n")

    def test_dry_run_changes_nothing(self):
        self.with_record()
        self.ws()
        result = self.ws("uninstall", "--dry-run", yes=False)
        self.assertIn(f"would remove  stack pointer from {self.agents}", result.stdout)
        self.assertEqual(self.agents.read_text(), BLOCK + "\n")


class Template(unittest.TestCase):
    def test_the_template_has_its_sections_and_the_rule(self):
        path = Path(__file__).resolve().parent.parent / "outfitter/assets/skill/templates/TECH_STACK.md"
        text = path.read_text()
        for part in ("Purpose:", "## Chosen", "## Discarded", "Version", "Why not"):
            self.assertIn(part, text)
        self.assertIn("Ask the person before adding a dependency this file does not list.", text)
        self.assertLess(len(text.splitlines()), 30)


if __name__ == "__main__":
    unittest.main()
