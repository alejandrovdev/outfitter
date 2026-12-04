import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def snapshot(top):
    """Every folder and every file (with its SHA-256) under `top`."""
    seen = {}
    for folder, dirs, files in os.walk(top):
        for name in dirs:
            seen[os.path.relpath(os.path.join(folder, name), top)] = "dir"
        for name in files:
            full = os.path.join(folder, name)
            seen[os.path.relpath(full, top)] = digest(full)
    return seen


class Scratch(unittest.TestCase):
    """A scratch home: every path the installer reads or writes lives inside it."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.state_dir = self.home / ".outfitter"
        self.skills = self.home / ".claude" / "skills"
        self.skill = self.skills / "outfitter"
        from tests.stand_ins import Keychain

        self.keychain = Keychain(self.tmp / "security-stand-in")
        self.env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(self.home),
            "OUTFITTER_HOME": str(self.state_dir),
            "OUTFITTER_SKILLS_DIR": str(self.skills),
            "OUTFITTER_SECURITY": str(self.keychain.executable),
            "OUTFITTER_SIGNALBOX": str(self.tmp / "no-signalbox"),
            "OUTFITTER_PORCHLIGHT": str(self.tmp / "no-porchlight"),
            "OUTFITTER_GH": str(self.tmp / "no-gh"),
        }

    def run_cli(self, *args, stdin=subprocess.DEVNULL, env=None, cwd=None, input=None):
        from outfitter.cli import BOOT

        return subprocess.run(
            [sys.executable, "-I", "-c", BOOT, str(ROOT), *args],
            cwd=cwd or ROOT,
            capture_output=True,
            text=True,
            **({"input": input} if input is not None else {"stdin": stdin}),
            env=self.env if env is None else env,
            check=False,
        )

    def use_assets(self, files):
        """Point the installer at a folder of our own assets."""
        folder = self.tmp / "assets"
        folder.mkdir(exist_ok=True)
        for name, text in files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text)
        self.env["OUTFITTER_ASSETS_DIR"] = str(folder)
        return folder

    def state(self):
        return json.loads((self.state_dir / "state.json").read_text())

    def backups(self):
        folder = self.state_dir / "backups"
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


class Install(Scratch):
    def test_a_fresh_install_creates_the_state_folder_and_the_skill(self):
        import outfitter

        result = self.run_cli("install", "--yes")
        skill_file = self.skill / "SKILL.md"
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        lines = result.stdout.splitlines()
        self.assertIn(f"created  {skill_file}", lines)
        self.assertEqual(lines[-1], f"Installed outfitter {outfitter.__version__} (global).")
        self.assertTrue((self.state_dir / ".outfitter").is_file())
        self.assertIn("name: outfitter", skill_file.read_text())
        ledger = self.state()
        self.assertEqual(ledger["version"], outfitter.__version__)
        installed = [skill_file, self.skill / "templates" / "TECH_STACK.md"]
        installed += [self.skill / "templates" / "project" / name for name in ("doctor", "bootstrap", "verify-SKILL.md")]
        self.assertEqual(ledger["files"], {str(path): digest(path) for path in installed})

    def test_paths_come_from_the_environment_and_nothing_else_is_written(self):
        elsewhere = self.tmp / "elsewhere"
        self.env["OUTFITTER_HOME"] = str(elsewhere / "state")
        self.env["OUTFITTER_SKILLS_DIR"] = str(elsewhere / "skills")
        result = self.run_cli("install", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((elsewhere / "state" / ".outfitter").is_file())
        self.assertTrue((elsewhere / "skills" / "outfitter" / "SKILL.md").is_file())
        self.assertEqual(os.listdir(self.home), [])

    def test_the_default_paths_resolve_from_home(self):
        del self.env["OUTFITTER_HOME"]
        del self.env["OUTFITTER_SKILLS_DIR"]
        result = self.run_cli("install", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / ".outfitter" / ".outfitter").is_file())
        self.assertTrue((self.home / ".claude" / "skills" / "outfitter" / "SKILL.md").is_file())

    def test_a_second_install_changes_nothing(self):
        self.run_cli("install", "--yes")
        before = snapshot(self.home)
        result = self.run_cli("install", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("up to date", result.stdout)
        self.assertNotIn("created", result.stdout)
        self.assertEqual(result.stderr, "")
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.backups(), [])

    def test_an_unknown_scope_is_refused(self):
        result = self.run_cli("install", "--scope", "elsewhere", "--yes")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid choice", result.stderr)
        self.assertEqual(os.listdir(self.home), [])

    def test_a_state_file_that_is_not_json_is_refused_and_left_alone(self):
        self.state_dir.mkdir()
        (self.state_dir / "state.json").write_text("not json")
        before = snapshot(self.home)
        result = self.run_cli("install", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertIn("state.json", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(snapshot(self.home), before)


class DryRun(Scratch):
    def test_a_dry_run_on_a_fresh_home_changes_nothing(self):
        result = self.run_cli("install", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"would create  {self.skill / 'SKILL.md'}", result.stdout)
        self.assertEqual(result.stderr, "")
        self.assertEqual(os.listdir(self.home), [])

    def test_a_dry_run_shows_updates_and_removals_and_changes_nothing(self):
        self.use_assets({"SKILL.md": "one\n", "old.md": "old\n"})
        self.run_cli("install", "--yes")
        self.use_assets({"SKILL.md": "two\n"})
        (self.tmp / "assets" / "old.md").unlink()
        before = snapshot(self.home)
        result = self.run_cli("sync", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"would update  {self.skill / 'SKILL.md'}", result.stdout)
        self.assertIn(f"would remove  {self.skill / 'old.md'}", result.stdout)
        self.assertEqual(snapshot(self.home), before)

    def test_a_dry_run_with_a_preserved_file_exits_1_and_changes_nothing(self):
        self.use_assets({"SKILL.md": "one\n"})
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text("somebody else's\n")
        before = snapshot(self.home)
        result = self.run_cli("install", "--dry-run")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"would preserve  {self.skill / 'SKILL.md'}", result.stdout)
        self.assertEqual(snapshot(self.home), before)

    def test_a_dry_run_of_uninstall_changes_nothing(self):
        self.run_cli("install", "--yes")
        before = snapshot(self.home)
        result = self.run_cli("uninstall", "--purge", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"would remove  {self.skill / 'SKILL.md'}", result.stdout)
        self.assertEqual(snapshot(self.home), before)


class Ownership(Scratch):
    def test_a_foreign_file_is_preserved_and_the_rest_is_done(self):
        self.use_assets({"SKILL.md": "mine\n", "extra.md": "extra\n"})
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text("foreign\n")
        result = self.run_cli("install", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            f"preserved, not updated: {self.skill / 'SKILL.md'} (changed outside outfitter)",
            result.stdout,
        )
        self.assertEqual((self.skill / "SKILL.md").read_text(), "foreign\n")
        self.assertEqual((self.skill / "extra.md").read_text(), "extra\n")
        self.assertEqual(list(self.state()["files"]), [str(self.skill / "extra.md")])
        self.assertEqual(self.backups(), [])

    def test_a_file_edited_by_the_user_is_not_replaced(self):
        self.use_assets({"SKILL.md": "one\n"})
        self.run_cli("install", "--yes")
        (self.skill / "SKILL.md").write_text("edited by me\n")
        self.use_assets({"SKILL.md": "two\n"})
        result = self.run_cli("sync", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            f"preserved, not updated: {self.skill / 'SKILL.md'} (changed outside outfitter)",
            result.stdout,
        )
        self.assertEqual((self.skill / "SKILL.md").read_text(), "edited by me\n")
        self.assertEqual(self.backups(), [])

    def test_an_edited_file_that_left_the_assets_is_not_removed(self):
        self.use_assets({"SKILL.md": "one\n", "old.md": "old\n"})
        self.run_cli("install", "--yes")
        (self.skill / "old.md").write_text("edited\n")
        (self.tmp / "assets" / "old.md").unlink()
        result = self.run_cli("sync", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(self.skill / "old.md"), result.stdout)
        self.assertEqual((self.skill / "old.md").read_text(), "edited\n")

    def test_a_ledger_entry_outside_the_skill_folder_is_never_touched(self):
        self.run_cli("install", "--yes")
        victim = self.home / "victim.txt"
        victim.write_text("keep me\n")
        ledger = self.state()
        ledger["files"][str(victim)] = digest(victim)
        (self.state_dir / "state.json").write_text(json.dumps(ledger))
        for command in (["sync", "--yes"], ["uninstall", "--purge", "--yes"]):
            result = self.run_cli(*command)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(victim.read_text(), "keep me\n")


class Sync(Scratch):
    def test_sync_without_an_install_says_so_and_changes_nothing(self):
        result = self.run_cli("sync", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("outfitter is not installed: run outfitter install", result.stderr)
        self.assertEqual(os.listdir(self.home), [])

    def test_sync_replaces_a_changed_asset_after_saving_the_old_copy(self):
        self.use_assets({"SKILL.md": "one\n"})
        self.run_cli("install", "--yes")
        self.use_assets({"SKILL.md": "two\n"})
        result = self.run_cli("sync", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"updated  {self.skill / 'SKILL.md'}", result.stdout)
        self.assertEqual((self.skill / "SKILL.md").read_text(), "two\n")
        (stamp,) = self.backups()
        saved = self.state_dir / "backups" / stamp / "outfitter" / "SKILL.md"
        self.assertEqual(saved.read_text(), "one\n")
        self.assertEqual(self.state()["files"], {str(self.skill / "SKILL.md"): digest(self.skill / "SKILL.md")})

    def test_sync_records_the_new_version(self):
        import outfitter

        self.run_cli("install", "--yes")
        ledger = self.state()
        ledger["version"] = "0.0.1"
        (self.state_dir / "state.json").write_text(json.dumps(ledger))
        result = self.run_cli("sync", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.state()["version"], outfitter.__version__)

    def test_sync_adds_new_assets_and_removes_dropped_ones(self):
        self.use_assets({"SKILL.md": "one\n", "old.md": "old\n"})
        self.run_cli("install", "--yes")
        (self.tmp / "assets" / "old.md").unlink()
        self.use_assets({"new.md": "new\n"})
        result = self.run_cli("sync", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"created  {self.skill / 'new.md'}", result.stdout)
        self.assertIn(f"removed  {self.skill / 'old.md'}", result.stdout)
        self.assertFalse((self.skill / "old.md").exists())
        self.assertTrue((self.skill / "new.md").exists())

    def test_only_the_five_newest_backups_are_kept(self):
        self.use_assets({"SKILL.md": "one\n"})
        self.run_cli("install", "--yes")
        stale = [f"2001010{n}T000000000000Z" for n in range(1, 8)]
        for name in stale:
            (self.state_dir / "backups" / name).mkdir(parents=True)
        self.use_assets({"SKILL.md": "two\n"})
        result = self.run_cli("sync", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        kept = self.backups()
        self.assertEqual(len(kept), 5)
        self.assertEqual(kept[:4], stale[-4:])
        self.assertNotIn(stale[0], kept)


class Uninstall(Scratch):
    def test_uninstall_removes_the_skill_and_the_ledger_and_keeps_the_home(self):
        self.use_assets({"SKILL.md": "one\n"})
        self.run_cli("install", "--yes")
        self.use_assets({"SKILL.md": "two\n"})
        self.run_cli("sync", "--yes")
        result = self.run_cli("uninstall", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"removed  {self.skill / 'SKILL.md'}", result.stdout)
        self.assertFalse(self.skill.exists())
        self.assertTrue(self.skills.is_dir())
        self.assertFalse((self.state_dir / "state.json").exists())
        self.assertTrue((self.state_dir / ".outfitter").is_file())
        self.assertEqual(len(self.backups()), 1)

    def test_uninstall_keeps_an_edited_file_and_its_folder(self):
        self.run_cli("install", "--yes")
        (self.skill / "SKILL.md").write_text("edited\n")
        result = self.run_cli("uninstall", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(self.skill / "SKILL.md"), result.stdout)
        self.assertEqual((self.skill / "SKILL.md").read_text(), "edited\n")
        self.assertFalse((self.state_dir / "state.json").exists())

    def test_uninstall_keeps_a_foreign_file_in_the_skill_folder(self):
        self.run_cli("install", "--yes")
        (self.skill / "mine.md").write_text("mine\n")
        result = self.run_cli("uninstall", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.skill / "SKILL.md").exists())
        self.assertEqual((self.skill / "mine.md").read_text(), "mine\n")

    def test_purge_deletes_the_home_when_it_has_the_marker(self):
        self.run_cli("install", "--yes")
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"removed  {self.state_dir}", result.stdout)
        self.assertFalse(self.state_dir.exists())
        self.assertFalse(self.skill.exists())

    def test_purge_refuses_a_folder_without_the_marker(self):
        self.state_dir.mkdir()
        (self.state_dir / "notes.txt").write_text("not ours\n")
        before = snapshot(self.home)
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(self.state_dir), result.stderr)
        self.assertIn(".outfitter", result.stderr)
        self.assertEqual(snapshot(self.home), before)

    def test_uninstall_without_an_install_is_harmless(self):
        result = self.run_cli("uninstall", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(os.listdir(self.home), [])


class Confirmation(Scratch):
    def test_no_terminal_and_no_yes_is_refused_and_changes_nothing(self):
        self.run_cli("install", "--yes")
        before = snapshot(self.home)
        for command in ("install", "sync", "uninstall"):
            with self.subTest(command=command):
                result = self.run_cli(command)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("outfitter: error: no terminal to confirm: give --yes", result.stderr)
                self.assertEqual(snapshot(self.home), before)

    def test_a_fresh_home_stays_empty_without_yes(self):
        result = self.run_cli("install")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(os.listdir(self.home), [])


class Coexistence(Scratch):
    def lay_out_other_tools(self):
        claude = self.home / ".claude"
        (claude / "skills" / "other-skill").mkdir(parents=True)
        (claude / "skills" / "other-skill" / "SKILL.md").write_text("---\nname: other-skill\n---\n")
        (claude / "CLAUDE.md").write_text(
            "# Mine\n\n<!-- other-tool:persona -->\nBe brief.\n<!-- /other-tool:persona -->\n"
        )
        hooks = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "signalbox hook session-start"}]}]}}
        (claude / "settings.json").write_text(json.dumps(hooks))
        (self.home / ".other-tool").mkdir()
        (self.home / ".other-tool" / "state.json").write_text('{"files": {}}')
        porch = self.home / "Library" / "Application Support" / "porchlight"
        porch.mkdir(parents=True)
        (porch / "config.toml").write_text('mode = "on"\n')

    def others(self):
        mine = {self.state_dir, self.skill}
        found = {}
        for name, value in snapshot(self.home).items():
            full = self.home / name
            if any(full == m or m in full.parents for m in mine):
                continue
            found[name] = value
        return found

    def test_other_tools_files_stay_byte_identical(self):
        self.lay_out_other_tools()
        before = self.others()
        self.assertIn(os.path.join(".claude", "CLAUDE.md"), before)
        self.assertGreaterEqual(len(before), 6)
        steps = (
            ["install", "--yes"],
            ["install", "--yes"],
            ["sync", "--yes"],
            ["uninstall", "--yes"],
            ["install", "--yes"],
            ["uninstall", "--purge", "--yes"],
        )
        for step in steps:
            result = self.run_cli(*step)
            self.assertEqual(result.returncode, 0, (step, result.stderr))
            self.assertEqual(self.others(), before, step)
        self.assertFalse(self.state_dir.exists())


class Help(Scratch):
    def test_the_top_level_help_lists_the_three_commands(self):
        result = self.run_cli("--help")
        self.assertEqual(result.returncode, 0)
        for command in ("install", "sync", "uninstall"):
            self.assertRegex(result.stdout, rf"(?m)^\s+{command}\s+\S")

    def test_each_command_lists_its_options_with_help(self):
        expected = {
            "install": ["--scope", "--dry-run", "--yes"],
            "sync": ["--dry-run", "--yes"],
            "uninstall": ["--purge", "--dry-run", "--yes"],
        }
        for command, options in expected.items():
            with self.subTest(command=command):
                result = self.run_cli(command, "--help")
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stderr, "")
                listed = result.stdout[result.stdout.index("options:"):]
                for option in options:
                    # the option, then at least one word of help, on the same line
                    self.assertRegex(listed, rf"(?m)^\s+{option}(?: \S+)?(?:, \S+)*\s{{2,}}[a-z]\S* \S+")


class Hardening(Scratch):
    """Nothing outside outfitter's own paths is ever written or deleted."""

    def outside(self, name, files):
        folder = self.tmp / name
        folder.mkdir()
        for rel, text in files.items():
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            (folder / rel).write_text(text)
        return folder

    def test_a_symlinked_skill_folder_is_never_followed(self):
        self.use_assets({"SKILL.md": "one\n"})
        self.run_cli("install", "--yes")
        outside = self.outside("other", {"SKILL.md": "one\n"})
        for child in self.skill.iterdir():
            child.unlink()
        self.skill.rmdir()
        self.skill.symlink_to(outside)
        self.use_assets({"SKILL.md": "two\n"})
        before = snapshot(outside)
        for command in ("sync", "uninstall", "install"):
            with self.subTest(command=command):
                result = self.run_cli(command, "--yes")
                self.assertEqual(result.returncode, 1)
                self.assertIn("symbolic link", result.stderr)
                self.assertNotIn("removed", result.stdout)
                self.assertEqual(snapshot(outside), before)
                self.assertTrue(self.skill.is_symlink())

    def test_a_symlinked_subfolder_is_never_followed(self):
        self.use_assets({"SKILL.md": "one\n", "sub/a.md": "a\n"})
        self.run_cli("install", "--yes")
        outside = self.outside("other", {"a.md": "a\n"})
        (self.skill / "sub" / "a.md").unlink()
        (self.skill / "sub").rmdir()
        (self.skill / "sub").symlink_to(outside)
        self.use_assets({"SKILL.md": "one\n", "sub/a.md": "b\n"})
        before = snapshot(outside)
        for command in ("sync", "uninstall"):
            with self.subTest(command=command):
                result = self.run_cli(command, "--yes")
                self.assertEqual(result.returncode, 1)
                self.assertIn("symbolic link", result.stderr)
                self.assertEqual(snapshot(outside), before)

    def test_a_state_folder_equal_to_home_is_refused(self):
        self.env["OUTFITTER_HOME"] = str(self.home)
        (self.home / "keep.txt").write_text("keep\n")
        before = snapshot(self.home)
        for command in (["install", "--yes"], ["sync", "--yes"], ["uninstall", "--purge", "--yes"]):
            with self.subTest(command=command):
                result = self.run_cli(*command)
                self.assertEqual(result.returncode, 1)
                self.assertIn(str(self.home), result.stderr)
                self.assertEqual(snapshot(self.home), before)

    def test_a_state_folder_that_is_the_root_or_holds_the_skills_is_refused(self):
        before = snapshot(self.home)
        for folder in ("/", str(self.home / ".claude"), str(self.tmp)):
            with self.subTest(folder=folder):
                self.env["OUTFITTER_HOME"] = folder
                for command in (["install", "--yes"], ["uninstall", "--purge", "--yes"]):
                    result = self.run_cli(*command)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(folder, result.stderr)
                    self.assertEqual(snapshot(self.home), before)
        self.assertFalse((self.tmp / ".outfitter").exists())

    def test_install_refuses_a_non_empty_state_folder_without_the_marker(self):
        self.state_dir.mkdir()
        (self.state_dir / "notes.txt").write_text("not ours\n")
        before = snapshot(self.home)
        result = self.run_cli("install", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(self.state_dir), result.stderr)
        self.assertEqual(snapshot(self.home), before)

    def test_purge_keeps_what_it_did_not_create_and_says_so(self):
        self.run_cli("install", "--yes")
        (self.state_dir / "unknown.txt").write_text("not ours\n")
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"kept  {self.state_dir}", result.stdout)
        self.assertEqual(os.listdir(self.state_dir), ["unknown.txt"])
        self.assertFalse(self.skill.exists())

    def test_a_symlink_in_the_backups_is_skipped_not_followed(self):
        self.use_assets({"SKILL.md": "one\n"})
        self.run_cli("install", "--yes")
        outside = self.outside("other", {"keep.txt": "keep\n"})
        (self.state_dir / "backups").mkdir()
        (self.state_dir / "backups" / "20000101T000000000000Z").symlink_to(outside)
        for n in range(1, 7):
            (self.state_dir / "backups" / f"2001010{n}T000000000000Z").mkdir()
        self.use_assets({"SKILL.md": "two\n"})
        before = snapshot(outside)
        result = self.run_cli("sync", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(snapshot(outside), before)

    def test_purge_unlinks_a_symlinked_backups_folder_without_following_it(self):
        self.run_cli("install", "--yes")
        outside = self.outside("other", {"keep.txt": "keep\n"})
        (self.state_dir / "backups").symlink_to(outside)
        before = snapshot(outside)
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(snapshot(outside), before)
        self.assertFalse(self.state_dir.exists())


if __name__ == "__main__":
    unittest.main()
