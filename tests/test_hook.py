import json
import os
import stat
import subprocess
import sys
import textwrap
import time
import unittest

from tests.test_workspace import RULES, Workspace

ASKS = [
    "Bash(gh release create:*)",
    "Bash(gh repo delete:*)",
    "Bash(gh repo edit:*)",
    "Bash(git push --force:*)",
    "Bash(git push -f:*)",
    "Bash(npm publish:*)",
]
HEADER = "Project doctor report (scripts/doctor):"
WORKFLOW = (
    "worktree automatic, commit automatic, pull-request automatic, merge automatic, cleanup automatic, "
    "signalbox off, porchlight off, "
    "runners automatic (Actions usage being checked)"
)


class Hooked(Workspace):
    def setUp(self):
        super().setUp()
        self.command = str(self.bin / "outfitter")
        recorder = self.bin / "outfitter"  # what a detached refresh would run: it only records its arguments
        recorder.write_text('#!/bin/sh\necho "$@" >> "$(dirname "$0")/outfitter.log"\n')
        recorder.chmod(0o755)
        self.env["OUTFITTER_COMMAND"] = self.command
        self.hook_line = f"{self.command} hook session-start"
        self.wanted = {"hooks": [{"type": "command", "command": self.hook_line, "timeout": 15}]}

    def data(self):
        return json.loads(self.settings.read_text())

    def doctor_script(self, body, mode=0o755):
        folder = self.project / "scripts"
        folder.mkdir(exist_ok=True)
        script = folder / "doctor"
        script.write_text("#!/bin/sh\n" + body)
        script.chmod(mode)

    def hook_raw(self, event="session-start", cwd=None, input=None, **env):
        merged = dict(self.env, **env)
        return self.run_cli("hook", event, cwd=cwd or self.project, env=merged, input=input)

    def hook(self, *args, **kwargs):
        """The hook's result without the workflow settings line (tests/test_workflow.py covers it)."""
        result = self.hook_raw(*args, **kwargs)
        first, _, rest = result.stdout.partition("\n")
        if first.startswith("Workflow: "):
            result.stdout = rest
        return result

    def equip(self):
        self.install_global()
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)


class Hook(Hooked):
    def test_session_start_prints_the_doctors_report_after_one_header_line(self):
        self.equip()
        self.doctor_script("echo all good\necho warning >&2\n")
        result = self.hook()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], HEADER)
        self.assertEqual(sorted(lines[1:]), ["all good", "warning"])

    def test_a_failing_doctor_is_context_never_a_gate(self):
        self.equip()
        self.doctor_script("echo key missing\nexit 3\n")
        result = self.hook()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, f"{HEADER}\nkey missing\n")

    def test_the_report_is_capped_at_2000_characters(self):
        self.equip()
        self.doctor_script("head -c 5000 /dev/zero | tr '\\0' x\n")
        result = self.hook()
        self.assertEqual(result.returncode, 0)
        header, body = result.stdout.split("\n", 1)
        self.assertEqual(header, HEADER)
        self.assertEqual(body.rstrip("\n"), "x" * 2000)

    def test_a_doctor_past_the_time_limit_is_stopped_and_the_hook_is_silent(self):
        self.equip()
        marker = self.tmp / "survived"
        self.doctor_script(f"sleep 30\ntouch {marker}\n")
        started = time.monotonic()
        result = self.hook(OUTFITTER_HOOK_TIMEOUT="1")
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertFalse(marker.exists())

    def test_no_doctor_or_one_that_is_not_executable_prints_nothing(self):
        self.equip()
        self.assertEqual((self.hook().returncode, self.hook().stdout, self.hook().stderr), (0, "", ""))
        self.doctor_script("echo hi\n", mode=0o644)
        result = self.hook()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_an_unknown_event_is_silent_and_exits_0(self):
        self.equip()
        self.doctor_script("echo hi\n")
        for event in ("nope", "stop", ""):
            result = self.hook(event)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""), event)
        result = self.run_cli("hook", cwd=self.project)
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_a_folder_that_is_not_equipped_is_silent_and_runs_nothing(self):
        self.equip()
        other = self.tmp / "other"
        other.mkdir()
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        marker = self.tmp / "ran"
        (other / "scripts").mkdir()
        (other / "scripts" / "doctor").write_text(f"#!/bin/sh\ntouch {marker}\necho hi\n")
        (other / "scripts" / "doctor").chmod(0o755)
        result = self.hook(cwd=other)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertFalse(marker.exists())

    def test_the_cheap_test_reads_no_settings_file(self):
        self.install_global()
        # no workspace ledger at all, and a settings file nobody can read
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text("{")
        self.settings.chmod(0)
        marker = self.tmp / "ran"
        self.doctor_script(f"touch {marker}\necho hi\n")
        try:
            result = self.hook()
        finally:
            self.settings.chmod(0o644)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertFalse(marker.exists())

    def test_a_doctor_that_leaves_a_detached_child_holding_the_pipe_cannot_hold_the_hook(self):
        self.equip()
        folder = self.project / "scripts"
        folder.mkdir(exist_ok=True)
        (folder / "doctor").write_text(
            textwrap.dedent(
                f"""\
                #!{sys.executable}
                import os, sys, time
                if os.fork() == 0:
                    os.setsid()
                    time.sleep(6)
                    os._exit(0)
                print("hi")
                sys.stdout.flush()
                """
            )
        )
        (folder / "doctor").chmod(0o755)
        started = time.monotonic()
        result = self.hook(OUTFITTER_HOOK_TIMEOUT="1")
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_a_flood_stops_at_the_cap_and_stops_the_doctor(self):
        self.equip()
        self.doctor_script("yes | tr -d '\\n'\n")
        started = time.monotonic()
        result = self.hook(OUTFITTER_HOOK_TIMEOUT="5")
        self.assertLess(time.monotonic() - started, 4)
        header, body = result.stdout.split("\n", 1)
        self.assertEqual(header, HEADER)
        self.assertEqual(len(body.rstrip("\n")), 2000)
        self.assertEqual(result.returncode, 0)

    def _hook_with_open_stdin(self, cwd):
        from outfitter.cli import BOOT
        from tests.test_installer import ROOT

        process = subprocess.Popen(
            [sys.executable, "-I", "-c", BOOT, str(ROOT), "hook", "session-start"],
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self.env,
        )
        try:
            process.wait(timeout=4)
            return process.returncode, process.stdout.read(), process.stderr.read()
        finally:
            process.kill()
            process.wait()

    def test_an_open_stdin_does_not_hold_the_hook_in_an_unequipped_folder(self):
        self.install_global()
        other = self.tmp / "other"
        other.mkdir()
        started = time.monotonic()
        self.assertEqual(self._hook_with_open_stdin(other), (0, "", ""))
        self.assertLess(time.monotonic() - started, 4)

    def test_an_open_stdin_does_not_hold_the_hook_in_an_equipped_project(self):
        self.equip()
        self.doctor_script("echo hi\n")
        self.assertEqual(self._hook_with_open_stdin(self.project), (0, f"Workflow: {WORKFLOW}\n{HEADER}\nhi\n", ""))

    def test_a_broken_ledger_is_silent(self):
        self.install_global()
        self.ledger.write_text("{nope")
        self.doctor_script("echo hi\n")
        result = self.hook()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_the_hooks_json_on_stdin_is_optional_and_may_be_garbage(self):
        self.equip()
        self.doctor_script("echo hi\n")
        for text in ("", "not json", '{"hook_event_name": "SessionStart", "cwd": "/nowhere"}', "[1]"):
            result = self.hook(input=text)
            self.assertEqual(result.returncode, 0, text)
            self.assertEqual(result.stdout, f"{HEADER}\nhi\n", text)
            self.assertEqual(result.stderr, "", text)

    def test_a_session_in_a_subfolder_finds_its_project(self):
        self.equip()
        self.doctor_script("echo hi\n")
        sub = self.project / "src"
        sub.mkdir()
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        # re-resolve: the project is a git repository now, so a subfolder maps to its root
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertEqual(self.ws().returncode, 0)
        result = self.hook(cwd=sub)
        self.assertEqual(result.stdout, f"{HEADER}\nhi\n")

    def test_the_hook_is_not_listed_in_the_main_help(self):
        result = self.run_cli("--help")
        self.assertFalse([line for line in result.stdout.splitlines() if line.startswith("    hook ")])
        self.assertEqual(self.run_cli("hook", "--help").returncode, 0)


class Registration(Hooked):
    def test_install_adds_the_entry_the_ask_rules_and_records_them(self):
        self.install_global()
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.data(),
            {
                "permissions": {"deny": RULES, "ask": ASKS},
                "hooks": self.data()["hooks"],
            },
        )
        self.assertEqual(self.data()["hooks"]["SessionStart"], [self.wanted])
        self.assertEqual(sorted(self.data()["hooks"]), ["Notification", "PreToolUse", "SessionEnd", "SessionStart"])
        entry = self.entry()
        self.assertEqual(entry["hook"], self.hook_line)
        self.assertEqual(entry["asks"], ASKS)
        self.assertIn(f"added  hook SessionStart in {self.settings}", result.stdout)

    def test_the_command_falls_back_to_the_running_installation(self):
        del self.env["OUTFITTER_COMMAND"]
        self.env["PATH"] = "/usr/bin:/bin"  # a Mac with outfitter installed has one on its PATH
        self.install_global()
        self.assertEqual(self.ws().returncode, 0)
        command = self.data()["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertTrue(command.endswith(" hook session-start"), command)
        self.assertIn("-m outfitter", command)

    def test_a_second_install_changes_nothing(self):
        self.install_global()
        self.ws()
        before = (self.settings.read_bytes(), self.ledger.read_bytes())
        result = self.ws()
        self.assertEqual(result.returncode, 0)
        self.assertIn("is up to date", result.stdout)
        self.assertEqual(before, (self.settings.read_bytes(), self.ledger.read_bytes()))
        self.assertEqual(self.data()["hooks"]["SessionStart"], [self.wanted])

    def test_other_hooks_and_keys_are_kept_and_ours_is_not_added_twice(self):
        self.install_global()
        theirs = {"hooks": [{"type": "command", "command": "signalbox hook session-start", "timeout": 15}]}
        stop = {"hooks": [{"type": "command", "command": "echo stop"}]}
        original = {
            "model": "x",
            "permissions": {"allow": ["Bash(ls)"], "ask": ["Bash(touch:*)"]},
            "hooks": {"SessionStart": [theirs], "Stop": [stop]},
        }
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(json.dumps(original))
        self.ws()
        self.ws()
        data = self.data()
        self.assertEqual(data["model"], "x")
        self.assertEqual(data["hooks"]["Stop"], [stop])
        self.assertEqual(data["hooks"]["SessionStart"], [theirs, self.wanted])
        self.assertEqual(data["permissions"]["allow"], ["Bash(ls)"])
        self.assertEqual(data["permissions"]["ask"], ["Bash(touch:*)", *ASKS])

    def test_a_new_command_path_replaces_only_our_entry(self):
        self.install_global()
        theirs = {"hooks": [{"type": "command", "command": "echo mine"}]}
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(json.dumps({"hooks": {"SessionStart": [theirs]}}))
        self.ws()
        self.env["OUTFITTER_COMMAND"] = str(self.bin / "moved" / "outfitter")
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"updated  hook SessionStart in {self.settings}", result.stdout)
        groups = self.data()["hooks"]["SessionStart"]
        self.assertEqual(groups[0], theirs)
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[1]["hooks"][0]["command"], f"{self.bin / 'moved' / 'outfitter'} hook session-start")
        self.assertEqual(self.entry()["hook"], groups[1]["hooks"][0]["command"])

    def test_a_lookalike_command_is_someone_elses_and_survives_install_and_uninstall(self):
        self.install_global()
        foreign = {"type": "command", "command": "/other/outfitter hook session-start", "timeout": 30}
        group = {"hooks": [foreign]}
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(json.dumps({"hooks": {"SessionStart": [group]}}))
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("/other/outfitter hook session-start", result.stdout)
        self.assertIn("not added by outfitter", result.stdout)
        self.assertNotIn("updated  hook", result.stdout)
        self.assertEqual(self.data()["hooks"]["SessionStart"], [group, self.wanted])
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.data()["hooks"]["SessionStart"], [group, self.wanted])
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertEqual(self.data(), {"hooks": {"SessionStart": [group]}})

    def test_before_anything_is_recorded_only_the_exact_current_command_is_ours(self):
        self.install_global()
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(json.dumps({"hooks": {"SessionStart": [self.wanted]}}))
        self.ws()
        self.assertEqual(self.data()["hooks"]["SessionStart"], [self.wanted])
        self.assertEqual(self.entry()["hook"], self.hook_line)

    def test_a_path_with_a_space_is_quoted_and_still_ours(self):
        self.env["OUTFITTER_COMMAND"] = str(self.bin / "my tools" / "outfitter")
        self.install_global()
        self.ws()
        command = self.data()["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertEqual(command, f"'{self.bin / 'my tools' / 'outfitter'}' hook session-start")
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(len(self.data()["hooks"]["SessionStart"]), 1)

    def test_uninstall_removes_only_ours_and_leaves_no_empty_keys(self):
        self.install_global()
        self.ws()
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertFalse(self.settings.exists())
        self.assertNotIn(self.root, json.loads(self.ledger.read_text())["workspaces"])

    def test_uninstall_keeps_the_others_and_a_rule_the_person_had(self):
        self.install_global()
        mine = {"hooks": [{"type": "command", "command": "echo mine"}]}
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(
            json.dumps({"permissions": {"ask": ["Bash(npm publish:*)"]}, "hooks": {"SessionStart": [mine]}})
        )
        self.ws()
        self.assertNotIn("Bash(npm publish:*)", self.entry()["asks"])
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertEqual(
            self.data(),
            {"permissions": {"ask": ["Bash(npm publish:*)"]}, "hooks": {"SessionStart": [mine]}},
        )

    def test_uninstall_removes_the_entry_from_a_group_shared_with_another_hook(self):
        self.install_global()
        self.ws()
        data = self.data()
        other = {"type": "command", "command": "echo other"}
        data["hooks"]["SessionStart"][0]["hooks"].append(other)
        self.settings.write_text(json.dumps(data))
        self.ws("uninstall")
        self.assertEqual(self.data()["hooks"], {"SessionStart": [{"hooks": [other]}]})

    def test_dry_run_changes_nothing_and_names_the_steps(self):
        self.install_global()
        result = self.ws("install", "--dry-run", yes=False)
        self.assertEqual(result.returncode, 0)
        self.assertIn(f"would add  hook SessionStart in {self.settings}", result.stdout)
        self.assertIn(f"would add  rule Bash(npm publish:*) in permissions.ask of {self.settings}", result.stdout)
        self.assertFalse(self.settings.exists())

    def test_a_settings_file_with_a_hooks_key_that_is_not_an_object_is_preserved(self):
        self.install_global()
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(json.dumps({"hooks": []}))
        result = self.ws()
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(self.settings), result.stdout)
        self.assertEqual(self.settings.read_text(), json.dumps({"hooks": []}))

    def test_a_symlinked_settings_file_is_followed_and_keeps_its_mode(self):
        self.install_global()
        real = self.tmp / "dotfiles" / "settings.json"
        real.parent.mkdir()
        real.write_text(json.dumps({"model": "x"}))
        real.chmod(0o640)
        self.settings.parent.mkdir(parents=True)
        self.settings.symlink_to(real)
        self.assertEqual(self.ws().returncode, 0)
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(json.loads(real.read_text())["model"], "x")
        self.assertEqual(json.loads(real.read_text())["hooks"]["SessionStart"], [self.wanted])
        self.assertEqual(stat.S_IMODE(real.stat().st_mode), 0o640)
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(json.loads(real.read_text()), {"model": "x"})
        self.assertEqual(stat.S_IMODE(real.stat().st_mode), 0o640)

    def test_an_emptied_symlinked_settings_file_keeps_link_and_target_without_our_entries(self):
        self.install_global()
        real = self.tmp / "dotfiles" / "settings.json"
        real.parent.mkdir()
        real.write_text("{}")
        self.settings.parent.mkdir(parents=True)
        self.settings.symlink_to(real)
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertTrue(self.settings.is_symlink())
        self.assertTrue(real.is_file())
        self.assertEqual(json.loads(real.read_text()), {})


class Sync(Hooked):
    def test_sync_for_a_workspace_refreshes_the_hook_through_the_ledger(self):
        self.install_global()
        self.ws()
        self.env["OUTFITTER_COMMAND"] = str(self.bin / "moved" / "outfitter")
        result = self.ws("sync")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"updated  hook SessionStart in {self.settings}", result.stdout)
        self.assertEqual(
            self.data()["hooks"]["SessionStart"][0]["hooks"][0]["command"],
            f"{self.bin / 'moved' / 'outfitter'} hook session-start",
        )

    def test_sync_for_a_workspace_dry_run_changes_nothing(self):
        self.install_global()
        self.ws()
        self.env["OUTFITTER_COMMAND"] = str(self.bin / "moved" / "outfitter")
        before = (self.settings.read_bytes(), self.ledger.read_bytes())
        result = self.ws("sync", "--dry-run", yes=False)
        self.assertEqual(result.returncode, 0)
        self.assertIn("would update  hook SessionStart", result.stdout)
        self.assertEqual(before, (self.settings.read_bytes(), self.ledger.read_bytes()))

    def test_sync_without_a_scope_keeps_its_global_meaning(self):
        self.install_global()
        result = self.run_cli("sync", "--yes")
        self.assertEqual(result.returncode, 0)
        self.assertIn("(global)", result.stdout)
        self.assertFalse(self.settings.exists())


class Doctor(Hooked):
    def checks(self):
        result = self.run_cli("doctor", "--scope", "workspace", "--cwd", str(self.project), "--json")
        return result, {item["check"]: item for item in json.loads(result.stdout)}

    def test_a_fully_equipped_project_has_the_hook_and_ask_rules_ok(self):
        self.equip()
        result, found = self.checks()
        self.assertEqual(found["session-hook"]["status"], "ok")
        for rule in ASKS:
            self.assertEqual(found[f"ask:{rule}"]["status"], "ok", rule)

    def test_a_missing_entry_fails_with_the_fix(self):
        self.equip()
        data = self.data()
        del data["hooks"]
        self.settings.write_text(json.dumps(data))
        result, found = self.checks()
        self.assertEqual(found["session-hook"]["status"], "fail")
        self.assertEqual(found["session-hook"]["fix"], "outfitter install --scope workspace --yes")
        self.assertEqual(result.returncode, 1)

    def test_an_entry_with_another_command_path_fails(self):
        self.equip()
        self.env["OUTFITTER_COMMAND"] = str(self.bin / "moved" / "outfitter")
        _, found = self.checks()
        self.assertEqual(found["session-hook"]["status"], "fail")
        self.assertIn(str(self.bin / "moved" / "outfitter"), found["session-hook"]["detail"])

    def test_a_missing_ask_rule_fails_like_a_missing_deny_rule(self):
        self.equip()
        data = self.data()
        data["permissions"]["ask"].remove("Bash(npm publish:*)")
        self.settings.write_text(json.dumps(data))
        result, found = self.checks()
        self.assertEqual(found["ask:Bash(npm publish:*)"]["status"], "fail")
        self.assertEqual(found["ask:Bash(npm publish:*)"]["fix"], "outfitter install --scope workspace --yes")
        self.assertEqual(found["ask:Bash(gh repo delete:*)"]["status"], "ok")



class AskRuleScope(unittest.TestCase):
    def test_routine_deletes_are_not_an_ask_rule(self):
        # Ask rules prompt even in bypass mode; removing build output or scratch folders is
        # routine for an agent, so it must not stop every session. Deleting data in a
        # service (a repository, a release) stays an ask rule.
        from outfitter.workspace import ASK_RULES

        self.assertFalse([rule for rule in ASK_RULES if rule.startswith("Bash(rm ")])
        self.assertIn("Bash(gh repo delete:*)", ASK_RULES)
