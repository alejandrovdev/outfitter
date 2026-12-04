import argparse
import re
import unittest
from pathlib import Path

from outfitter.cli import parser

SKILL_DIR = Path(__file__).resolve().parent.parent / "outfitter" / "assets" / "skill"
SKILL = SKILL_DIR / "SKILL.md"


def files():
    return sorted(p for p in SKILL_DIR.rglob("*") if p.is_file())


def everything():
    return "\n".join(p.read_text(encoding="utf-8") for p in files())


def frontmatter(text):
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert match, "no frontmatter"
    fields = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


def subparsers_of(p):
    for action in p._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices
    return {}


class FrontmatterTests(unittest.TestCase):
    def test_only_portable_fields(self):
        fields = frontmatter(SKILL.read_text(encoding="utf-8"))
        self.assertEqual(set(fields), {"name", "description"})
        self.assertEqual(fields["name"], "outfitter")
        self.assertTrue(fields["description"].startswith("Use when"))


class SizeTests(unittest.TestCase):
    def test_every_file_under_5000_tokens(self):
        for path in files():
            tokens = len(path.read_text(encoding="utf-8")) / 4
            self.assertLess(tokens, 5000, str(path))

    def test_body_under_5000_tokens(self):
        self.assertLess(len(SKILL.read_text(encoding="utf-8")) / 4, 5000)


class CommandTests(unittest.TestCase):
    def test_every_mentioned_command_exists(self):
        root = parser()
        mentions = re.findall(
            r"outfitter ((?:[a-z][a-z-]*)(?: [a-z][a-z-]*)?)", everything()
        )
        self.assertTrue(mentions)
        for mention in mentions:
            words = mention.split()
            top = subparsers_of(root)
            self.assertIn(words[0], top, mention)
            if len(words) > 1:
                sub = subparsers_of(top[words[0]])
                if sub:
                    self.assertIn(words[1], sub, mention)

    def test_commands_the_flow_needs_are_named(self):
        text = everything()
        for command in (
            "outfitter doctor --scope workspace --json",
            "outfitter sync",
            "outfitter browser start --owner",
            "outfitter notify send",
            "outfitter secret capture",
            "outfitter secret download",
            "outfitter secret set",
            "outfitter secret run",
            "outfitter secret export",
        ):
            self.assertIn(command, text)


class ContentTests(unittest.TestCase):
    def setUp(self):
        self.text = everything()
        self.lower = " ".join(self.text.lower().split())

    def test_always_stop_list(self):
        for item in (
            "payments and purchases",
            "messages to third parties",
            "deleting data",
            "credential changes",
            "granting authorizations",
            "oauth consents",
            "permission or role changes",
            "publishing",
            "making a repository, an app or a page public",
        ):
            self.assertIn(item, self.lower)

    def test_handoffs(self):
        for item in ("sign-ups", "two-factor", "captcha", "identity check", "terms or contracts", "sensitive data"):
            self.assertIn(item, self.lower)

    def test_the_handoff_waits_in_the_session_and_not_in_the_background(self):
        flat = " ".join(self.lower.split())
        self.assertNotIn("notify wait", flat)
        self.assertNotIn("background", flat)
        self.assertIn("wait for their answer in the session", flat)
        self.assertIn("remote control", flat)

    def test_tool_order(self):
        self.assertIn(
            "MCP servers, skills, CLIs and APIs first; the browser only when none covers the step; "
            "the computer",
            " ".join(self.text.split()),
        )
        self.assertIn("only when there is no web path", " ".join(self.text.split()))

    def test_browser_rules(self):
        self.assertIn("mcp__outfitter-browser__", self.text)
        self.assertRegex(self.lower, r"never pass `filename`")
        self.assertIn("reveal", self.lower)

    def test_doctor_is_the_first_step(self):
        first = self.text.index("outfitter doctor --scope workspace --json")
        for other in ("outfitter browser start", "outfitter notify send", "outfitter secret"):
            self.assertLess(first, self.text.index(other))

    def test_the_browser_is_freed_when_its_steps_end(self):
        self.assertIn("outfitter browser stop --owner", self.text)

    def test_only_the_equip_and_sync_fixes_run_without_asking(self):
        # Other fixes can delete files (leftover download folders) or install software:
        # deleting data always stops (S5), so the skill asks first.
        self.assertRegex(self.lower, r"other failed check[^.]*ask")

    def test_the_stack_record_step_and_its_template(self):
        template = SKILL_DIR / "templates" / "TECH_STACK.md"
        self.assertTrue(template.is_file())
        self.assertIn("templates/TECH_STACK.md", self.text)
        decision = self.text.index("Show the table, then stop and wait")
        record = self.text.index("TECH_STACK.md")
        self.assertLess(decision, record)
        self.assertLess(record, self.text.index("outfitter browser start"))
        self.assertGreater(self.text.count("outfitter doctor --scope workspace --json"), 1)

    def test_secret_run_before_export(self):
        self.assertLess(
            self.text.index("outfitter secret run"), self.text.index("outfitter secret export")
        )


if __name__ == "__main__":
    unittest.main()


class WorkflowStepTests(unittest.TestCase):
    def test_the_first_step_reads_and_follows_the_workflow_settings(self):
        text = SKILL.read_text(encoding="utf-8")
        self.assertIn("outfitter workflow show --scope workspace --json", text)
        for word in ("automatic", "ask", "off"):
            self.assertIn(word, text)
