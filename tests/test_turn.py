"""The browser's turn between Claude Code sessions, and the waiting notice (hooks of the dedicated browser)."""

import json
import os
import subprocess
import time
import unittest

from tests.stand_ins import Osascript
from tests.test_browser import Browser
from tests.test_hook import Hooked

PREFIX = "mcp__outfitter-browser__"
EVENTS = {"PreToolUse": "pre-tool-use", "SessionEnd": "session-end", "Notification": "notification"}


class Turn(Hooked):
    def setUp(self):
        super().setUp()
        self.osascript = Osascript(self.tmp / "osascript-stand-in")
        self.env["OUTFITTER_OSASCRIPT"] = str(self.osascript.executable)
        self.record_file = self.state_dir / "browser.json"

    def write_record(self, **extra):
        record = {"pid": os.getpid(), "port": 9, "profile": "p", "owner": "o", "started": "2026-01-01T00:00:00Z"}
        record.update(extra)
        self.record_file.parent.mkdir(parents=True, exist_ok=True)
        self.record_file.write_text(json.dumps(record))

    def record(self):
        return json.loads(self.record_file.read_text())

    def event(self, name, session, **fields):
        payload = {"session_id": session, "hook_event_name": name, "cwd": str(self.project)}
        payload.update(fields)
        return json.dumps(payload)

    def pre(self, session, tool=PREFIX + "browser_click"):
        return self.hook("pre-tool-use", input=self.event("PreToolUse", session, tool_name=tool))

    def end(self, session):
        return self.hook("session-end", input=self.event("SessionEnd", session, reason="other"))

    def notify(self, session, message="Claude needs your permission"):
        return self.hook(
            "notification",
            input=self.event("Notification", session, message=message, notification_type="permission_prompt"),
        )

    def silent(self, result):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))


class PreToolUse(Turn):
    def test_the_first_call_takes_the_turn_and_the_same_session_keeps_it(self):
        self.equip()
        self.write_record()
        self.silent(self.pre("s1"))
        self.assertEqual(self.record()["turn"]["session"], "s1")
        since = self.record()["turn"]["since"]
        self.silent(self.pre("s1"))
        self.assertEqual(self.record()["turn"], {"session": "s1", "since": since})
        self.assertEqual(self.record()["owner"], "o")

    def test_another_session_is_refused_with_who_since_when_and_the_way_to_free_it(self):
        self.equip()
        self.write_record()
        self.pre("s1")
        before = self.record_file.read_text()
        result = self.pre("s2")
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertEqual(len(result.stderr.strip().splitlines()), 1)
        for part in ("s1", self.record()["turn"]["since"], "outfitter browser stop"):
            self.assertIn(part, result.stderr)
        self.assertEqual(self.record_file.read_text(), before)

    def test_anything_unusual_is_allowed_silently(self):
        self.equip()
        self.silent(self.pre("s1"))  # no record
        self.write_record()
        for text in ("", "not json", "[1]", "{}", json.dumps({"session_id": 5}), json.dumps({"session_id": ""})):
            with self.subTest(text=text):
                self.silent(self.hook("pre-tool-use", input=text))
                self.assertNotIn("turn", self.record())
        self.record_file.write_text("{broken")
        self.silent(self.pre("s1"))

    def test_a_record_of_a_browser_that_is_gone_is_no_lockout(self):
        self.equip()
        gone = subprocess.Popen(["true"])
        gone.wait()
        self.write_record(pid=gone.pid, turn={"session": "s1", "since": "x"})
        self.silent(self.pre("s2"))

    def test_a_folder_that_is_not_equipped_is_allowed_and_writes_nothing(self):
        self.install_global()
        self.write_record()
        self.silent(self.pre("s1"))
        self.assertNotIn("turn", self.record())


class SessionEnd(Turn):
    def test_it_frees_the_turn_only_for_the_session_that_holds_it(self):
        self.equip()
        self.write_record()
        self.pre("s1")
        self.silent(self.end("s2"))
        self.assertEqual(self.record()["turn"]["session"], "s1")
        self.silent(self.end("s1"))
        self.assertNotIn("turn", self.record())
        self.assertEqual(self.record()["owner"], "o")
        self.silent(self.pre("s2"))

    def test_stop_does_not_free_it_and_nothing_registers_stop(self):
        self.equip()
        self.write_record()
        self.pre("s1")
        self.silent(self.hook("stop", input=self.event("Stop", "s1")))
        self.assertEqual(self.record()["turn"]["session"], "s1")
        self.assertNotIn("Stop", self.data()["hooks"])

    def test_without_a_record_or_with_garbage_it_is_silent(self):
        self.equip()
        self.silent(self.end("s1"))
        self.write_record()
        self.silent(self.hook("session-end", input="garbage"))


class Notification(Turn):
    def test_the_holder_gets_one_notice_per_wait(self):
        self.equip()
        self.write_record()
        self.pre("s1")
        self.silent(self.notify("s1"))
        (argv,) = self.osascript.calls()
        self.assertIn("Claude needs your permission", argv[-1] if isinstance(argv, list) else json.dumps(argv))
        self.silent(self.notify("s1"))
        self.assertEqual(len(self.osascript.calls()), 1)

    def test_a_new_wait_after_the_window_is_noticed_again(self):
        self.equip()
        self.write_record()
        self.pre("s1")
        self.notify("s1")
        record = self.record()
        record["turn"]["noticed"] = time.time() - 120
        self.record_file.write_text(json.dumps(record))
        self.silent(self.notify("s1"))
        self.assertEqual(len(self.osascript.calls()), 2)

    def test_a_session_without_the_turn_is_silent_and_shows_nothing(self):
        self.equip()
        self.silent(self.notify("s1"))  # no record
        self.write_record()
        self.silent(self.notify("s1"))  # nobody holds the turn
        self.pre("s1")
        self.silent(self.notify("s2"))  # another session holds it
        self.silent(self.hook("notification", input="garbage"))
        self.assertEqual(self.osascript.calls(), [])

    def test_a_missing_osascript_is_silent(self):
        self.equip()
        self.write_record()
        self.pre("s1")
        self.env["OUTFITTER_OSASCRIPT"] = str(self.tmp / "missing")
        self.silent(self.notify("s1"))


class Registration(Turn):
    def entries(self, data=None):
        found = (data or self.data())["hooks"]
        return {event: found[event] for event in EVENTS}

    def test_install_adds_three_entries_with_timeout_command_and_matcher_and_records_them(self):
        self.equip()
        groups = self.entries()
        for event, name in EVENTS.items():
            (group,) = groups[event]
            (hook,) = group["hooks"]
            self.assertEqual(hook["command"], f"{self.command} hook {name}")
            self.assertIsInstance(hook["timeout"], int)
            self.assertEqual(group.get("matcher"), PREFIX + ".*" if event == "PreToolUse" else None)
        self.assertEqual(
            self.entry()["hooks"], {name: f"{self.command} hook {name}" for name in EVENTS.values()}
        )
        self.assertNotIn("Stop", self.data()["hooks"])

    def test_a_second_install_changes_nothing(self):
        self.equip()
        before = self.settings.read_bytes()
        result = self.ws()
        self.assertIn("up to date", result.stdout)
        self.assertEqual(self.settings.read_bytes(), before)

    def test_uninstall_removes_only_ours(self):
        self.install_global()
        self.settings.parent.mkdir(exist_ok=True)
        theirs = {"hooks": [{"type": "command", "command": "/bin/other pre"}]}
        self.settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", **theirs}]}}))
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(len(self.data()["hooks"]["PreToolUse"]), 2)
        result = self.ws("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.data()["hooks"], {"PreToolUse": [{"matcher": "Bash", **theirs}]})
        self.assertNotIn(self.root, json.loads(self.ledger.read_text())["workspaces"])

    def test_sync_refreshes_the_three_entries(self):
        self.equip()
        self.env["OUTFITTER_COMMAND"] = str(self.bin / "moved" / "outfitter")
        result = self.ws("sync")
        self.assertEqual(result.returncode, 0, result.stderr)
        for event, name in EVENTS.items():
            self.assertIn(f"updated  hook {event} in {self.settings}", result.stdout)
            (group,) = self.data()["hooks"][event]
            self.assertEqual(group["hooks"][0]["command"], f"{self.bin / 'moved' / 'outfitter'} hook {name}")

    def test_a_lookalike_is_someone_elses_and_survives(self):
        self.install_global()
        self.settings.parent.mkdir(exist_ok=True)
        line = {"type": "command", "command": "/elsewhere/outfitter hook session-end"}
        self.settings.write_text(json.dumps({"hooks": {"SessionEnd": [{"hooks": [line]}]}}))
        self.ws()
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertEqual(self.data()["hooks"], {"SessionEnd": [{"hooks": [line]}]})


class Doctor(Turn):
    def checks(self):
        result = self.run_cli("doctor", "--scope", "workspace", "--cwd", str(self.project), "--json")
        return {item["check"]: item for item in json.loads(result.stdout)}

    def test_an_equipped_project_has_each_entry_ok(self):
        self.equip()
        found = self.checks()
        for name in EVENTS.values():
            self.assertEqual(found[f"{name}-hook"]["status"], "ok", name)

    def test_a_missing_entry_fails_with_the_fix(self):
        self.equip()
        data = self.data()
        del data["hooks"]["SessionEnd"]
        self.settings.write_text(json.dumps(data))
        found = self.checks()
        self.assertEqual(found["session-end-hook"]["status"], "fail")
        self.assertEqual(found["session-end-hook"]["fix"], "outfitter install --scope workspace --yes")
        self.assertEqual(found["pre-tool-use-hook"]["status"], "ok")

    def test_another_command_path_and_a_wrong_matcher_fail(self):
        self.equip()
        data = self.data()
        data["hooks"]["PreToolUse"][0]["matcher"] = "Bash"
        self.settings.write_text(json.dumps(data))
        self.assertEqual(self.checks()["pre-tool-use-hook"]["status"], "fail")
        self.equip_again = self.ws()
        self.env["OUTFITTER_COMMAND"] = str(self.bin / "moved" / "outfitter")
        found = self.checks()
        self.assertEqual(found["notification-hook"]["status"], "fail")
        self.assertIn(str(self.bin / "moved" / "outfitter"), found["notification-hook"]["detail"])


class DefaultOwner(Browser):
    def test_start_records_the_projects_main_checkout_and_stop_frees_the_turn(self):
        self.install()
        project = self.tmp / "project"
        project.mkdir()
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        sub = project / "sub"
        sub.mkdir()
        self.addCleanup(self.run_cli, "browser", "stop")
        result = self.run_cli("browser", "start", cwd=sub)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.record()["owner"], os.path.realpath(project))
        self.assertIn(f"owner {os.path.realpath(project)}", result.stdout)
        record = dict(self.record(), turn={"session": "s1", "since": "x"})
        (self.state_dir / "browser.json").write_text(json.dumps(record))
        self.assertEqual(self.run_cli("browser", "stop").returncode, 0)
        self.assertFalse((self.state_dir / "browser.json").exists())

    def test_an_explicit_owner_still_wins(self):
        self.install()
        self.addCleanup(self.run_cli, "browser", "stop")
        self.assertEqual(self.start("--owner", "a").returncode, 0)
        self.assertEqual(self.record()["owner"], "a")


if __name__ == "__main__":
    unittest.main()
