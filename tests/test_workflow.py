import json
import shlex
import time
import unittest

from outfitter import paths as paths_module
from outfitter import workflow
from tests.stand_ins import Linkable
from tests.test_hook import Hooked

STEPS = ["worktree", "commit", "pull-request", "merge", "cleanup", "signalbox", "porchlight", "runners"]
NOT_A_REPOSITORY = "not a git repository: signalbox links each git repository on its own"


class Settings(Hooked):
    def setUp(self):
        super().setUp()
        self.signalbox = Linkable(self.tmp / "tools-sb", "signalbox")
        self.porchlight = Linkable(self.tmp / "tools-pl", "porchlight")

    def with_tools(self):
        self.env["OUTFITTER_SIGNALBOX"] = str(self.signalbox.executable)
        self.env["OUTFITTER_PORCHLIGHT"] = str(self.porchlight.executable)

    def wf(self, *args, cwd=None):
        return self.run_cli("workflow", *args, cwd=cwd or self.project)

    def shown(self, *args):
        result = self.wf("show", "--json", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def file(self):
        return json.loads((self.state_dir / "workflow.json").read_text())


class Show(Settings):
    def test_every_step_is_automatic_by_default_and_the_tools_are_not_installed(self):
        data = self.shown()
        self.assertEqual(list(data["steps"]), STEPS)
        for step in STEPS[:5]:
            self.assertEqual(data["steps"][step], {"state": "automatic", "configured": "automatic"})
        for tool in ("signalbox", "porchlight"):
            self.assertEqual(
                data["steps"][tool], {"state": "off", "configured": "automatic", "installed": False}
            )
        self.assertEqual(data["scope"], "global")

    def test_text_marks_a_missing_tool_as_not_installed(self):
        lines = self.wf("show").stdout.splitlines()
        self.assertEqual(len(lines), 8)
        self.assertIn("worktree", lines[0])
        self.assertIn("automatic", lines[0])
        self.assertIn("off (not installed)", lines[5])
        self.assertIn("off (not installed)", lines[6])
        self.assertIn("runners", lines[7])
        self.assertNotIn("not installed", lines[7])

    def test_installed_tools_keep_their_state(self):
        self.with_tools()
        data = self.shown()
        self.assertEqual(data["steps"]["signalbox"], {"state": "automatic", "configured": "automatic", "installed": True})

    def test_a_tool_variable_naming_nothing_means_not_installed_even_when_the_tool_is_on_path(self):
        self.env["PATH"] = f"{self.signalbox.folder}:{self.env['PATH']}"
        self.assertFalse(self.shown()["steps"]["signalbox"]["installed"])
        del self.env["OUTFITTER_SIGNALBOX"]
        self.assertTrue(self.shown()["steps"]["signalbox"]["installed"])

    def test_a_bad_scope_cwd_is_a_usage_error(self):
        result = self.wf("show", "--scope", "workspace", "--cwd", str(self.tmp / "missing"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("--cwd", result.stderr)

    def test_help_describes_the_command(self):
        text = self.wf("--help").stdout
        for word in ("show", "set", "reset", "ask", "automatic", "off"):
            self.assertIn(word, text)


class SetAndReset(Settings):
    def setUp(self):
        super().setUp()
        self.install_global()

    def test_set_before_the_install_is_refused(self):
        self.run_cli("uninstall", "--yes")
        result = self.wf("set", "commit", "off")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not installed", result.stderr)

    def test_set_changes_the_global_default_atomically(self):
        result = self.wf("set", "worktree", "ask")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.file()["defaults"]["worktree"], "ask")
        self.assertEqual(self.shown()["steps"]["worktree"]["state"], "ask")
        self.assertEqual([p.name for p in self.state_dir.iterdir() if p.name.startswith(".outfitter-")], [])

    def test_a_step_or_state_that_does_not_exist_is_refused(self):
        self.assertEqual(self.wf("set", "deploy", "off").returncode, 2)
        self.assertEqual(self.wf("set", "commit", "sometimes").returncode, 2)
        self.assertEqual(self.file(), {"defaults": dict.fromkeys(STEPS, "automatic"), "projects": {}})

    def test_a_project_override_is_keyed_by_its_main_checkout_and_leaves_the_defaults(self):
        self.git_init()
        sub = self.project / "src"
        sub.mkdir()
        result = self.wf("set", "commit", "off", "--scope", "workspace", cwd=sub)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.file()["projects"], {self.root: {"commit": "off"}})
        self.assertEqual(self.shown()["steps"]["commit"]["state"], "automatic")
        found = self.shown("--scope", "workspace", "--cwd", str(sub))
        self.assertEqual(found["steps"]["commit"], {"state": "off", "configured": "off"})
        self.assertEqual(found["steps"]["merge"]["state"], "automatic")
        self.assertEqual(found["root"], self.root)

    def test_an_override_wins_over_a_changed_default(self):
        self.wf("set", "merge", "ask")
        self.wf("set", "merge", "off", "--scope", "workspace")
        self.wf("set", "merge", "automatic")
        self.assertEqual(self.shown("--scope", "workspace")["steps"]["merge"]["state"], "off")

    def test_reset_workspace_drops_the_override_and_global_restores_the_defaults(self):
        self.wf("set", "merge", "off", "--scope", "workspace")
        self.wf("set", "merge", "ask")
        self.wf("set", "cleanup", "off")
        self.assertEqual(self.wf("reset", "--scope", "workspace").returncode, 0)
        self.assertEqual(self.file()["projects"], {})
        self.assertEqual(self.shown("--scope", "workspace")["steps"]["merge"]["state"], "ask")
        self.assertEqual(self.wf("reset").returncode, 0)
        self.assertEqual({s: v["state"] for s, v in self.shown()["steps"].items() if s in STEPS[:5]}, dict.fromkeys(STEPS[:5], "automatic"))

    def test_an_unreadable_file_is_left_untouched_and_reported(self):
        (self.state_dir / "workflow.json").write_text("{nope")
        result = self.wf("set", "commit", "off")
        self.assertEqual(result.returncode, 1)
        self.assertIn("workflow.json", result.stderr)
        self.assertEqual((self.state_dir / "workflow.json").read_text(), "{nope")


class Configure(Settings):
    def paths(self):
        return paths_module.Paths(home=str(self.state_dir), skills=str(self.skills), assets="")

    def test_the_defaults_are_written_when_the_file_is_missing_only(self):
        self.state_dir.mkdir(parents=True)
        workflow.ensure_defaults(self.paths())
        self.assertEqual(self.file()["defaults"], dict.fromkeys(STEPS, "automatic"))
        saved = self.file()
        saved["defaults"]["cleanup"] = "off"
        (self.state_dir / "workflow.json").write_text(json.dumps(saved))
        workflow.ensure_defaults(self.paths())
        self.assertEqual(self.file()["defaults"]["cleanup"], "off")

    def test_saved_defaults_replace_the_defaults_and_keep_the_projects(self):
        self.state_dir.mkdir(parents=True)
        workflow.save_overrides(self.paths(), "/a/project", {"merge": "off"})
        workflow.save_defaults(self.paths(), {**dict.fromkeys(STEPS, "automatic"), "commit": "ask"})
        self.assertEqual(self.file()["defaults"]["commit"], "ask")
        self.assertEqual(self.file()["projects"], {"/a/project": {"merge": "off"}})

    def test_saved_overrides_add_to_the_projects_and_nothing_to_save_writes_nothing(self):
        self.state_dir.mkdir(parents=True)
        workflow.save_overrides(self.paths(), "/a/project", {})
        self.assertFalse((self.state_dir / "workflow.json").exists())
        workflow.save_overrides(self.paths(), "/a/project", {"merge": "off"})
        workflow.save_overrides(self.paths(), "/a/project", {"commit": "ask"})
        self.assertEqual(self.file()["projects"], {"/a/project": {"merge": "off", "commit": "ask"}})

    def test_the_global_install_with_yes_writes_the_defaults_and_keeps_later_choices(self):
        self.install_global()
        self.assertEqual(self.file()["defaults"], dict.fromkeys(STEPS, "automatic"))
        self.wf("set", "commit", "ask")
        self.install_global()
        self.assertEqual(self.file()["defaults"]["commit"], "ask")

    def test_purge_removes_the_file_with_the_rest(self):
        self.install_global()
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.state_dir.exists())

    def test_the_install_help_mentions_the_workflow_checklist(self):
        self.assertIn("workflow", self.run_cli("install", "--help").stdout)


class SessionLine(Settings):
    def test_the_hook_prints_the_effective_settings_before_the_doctor_report(self):
        self.equip()
        self.doctor_script("echo all good\n")
        self.wf("set", "commit", "ask")
        self.wf("set", "merge", "off", "--scope", "workspace")
        lines = self.hook_raw().stdout.splitlines()
        self.assertEqual(
            lines[0],
            "Workflow: worktree automatic, commit ask, pull-request automatic, merge off, cleanup automatic, "
            "signalbox off, porchlight off, "
            "runners automatic (Actions usage being checked)",
        )
        self.assertEqual(lines[1:], ["Project doctor report (scripts/doctor):", "all good"])

    def test_installed_tools_show_their_state(self):
        self.with_tools()
        self.equip()
        self.assertTrue(self.hook_raw().stdout.startswith("Workflow: worktree automatic"))
        self.assertIn("signalbox automatic, porchlight automatic", self.hook_raw().stdout.splitlines()[0])
        line = self.hook_raw().stdout.splitlines()[0]
        self.assertIn("merge automatic (through signalbox merge <number>)", line)
        self.assertIn("cleanup automatic (through signalbox sweep)", line)

    def test_without_a_project_doctor_the_line_is_all_there_is(self):
        self.equip()
        result = self.hook_raw()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertTrue(result.stdout.startswith("Workflow: "))

    def test_a_project_that_is_not_equipped_stays_silent(self):
        self.install_global()
        result = self.hook_raw()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_a_broken_settings_file_does_not_stop_the_report(self):
        self.equip()
        (self.state_dir / "workflow.json").write_text("{nope")
        self.doctor_script("echo all good\n")
        result = self.hook_raw()
        self.assertEqual(result.returncode, 0)
        self.assertIn("all good", result.stdout)


class Linking(Settings):
    def setUp(self):
        super().setUp()
        self.with_tools()
        self.install_global()
        self.git_init()

    def tool_entry(self):
        return json.loads(self.ledger.read_text())["workspaces"][self.root]

    def test_install_links_the_project_with_init_and_records_it(self):
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        for tool in (self.signalbox, self.porchlight):
            self.assertEqual(tool.commands(), [{"argv": ["init", self.root, "--yes"], "cwd": self.root}])
        self.assertEqual(self.tool_entry()["links"], {"signalbox": True, "porchlight": True})

    def test_a_second_install_does_not_link_again(self):
        self.ws()
        self.ws()
        self.assertEqual(len(self.signalbox.commands()), 1)
        self.assertEqual(len(self.porchlight.commands()), 1)

    def test_a_project_linked_by_the_person_is_left_alone_and_not_recorded(self):
        self.signalbox.link()
        self.porchlight.link()
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.signalbox.commands(), [])
        self.assertEqual(self.porchlight.commands(), [])
        self.assertNotIn("links", self.tool_entry())
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertEqual(self.signalbox.commands(), [])
        self.assertTrue(self.signalbox.linked())

    def test_ask_and_off_do_not_link(self):
        self.wf("set", "signalbox", "ask")
        self.wf("set", "porchlight", "off")
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual((self.signalbox.commands(), self.porchlight.commands()), ([], []))

    def test_a_project_override_applies(self):
        self.wf("set", "signalbox", "off", "--scope", "workspace")
        self.ws()
        self.assertEqual(self.signalbox.commands(), [])
        self.assertEqual(len(self.porchlight.commands()), 1)

    def test_a_tool_that_is_not_installed_is_skipped_quietly(self):
        self.env["OUTFITTER_SIGNALBOX"] = str(self.tmp / "nowhere")
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.signalbox.calls(), [])
        self.assertEqual(self.tool_entry().get("links"), {"porchlight": True})

    def test_a_failing_init_is_reported_with_the_command_and_the_rest_of_the_install_goes_on(self):
        self.signalbox.fail("init", 2)
        result = self.ws()
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"signalbox init {shlex.quote(self.root)}", result.stdout + result.stderr)
        self.assertEqual(self.tool_entry()["links"], {"porchlight": True})
        self.assertEqual(len(self.porchlight.commands()), 1)
        self.assertIn("outfitter-browser", self.servers())
        self.assertTrue(self.settings.exists())

    def test_an_init_that_never_returns_is_cut_reported_and_not_recorded(self):
        self.env["OUTFITTER_TOOL_TIMEOUT"] = "1"
        self.signalbox.hang("init")
        started = time.monotonic()
        result = self.ws()
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(result.returncode, 1)
        output = result.stdout + result.stderr
        self.assertIn("timed out", output)
        self.assertIn(f"signalbox init {shlex.quote(self.root)}", output)
        self.assertEqual(self.tool_entry()["links"], {"porchlight": True})
        self.assertIn("outfitter-browser", self.servers())
        self.assertTrue(self.settings.exists())

    def test_a_deinit_that_never_returns_is_cut_and_the_link_stays_recorded(self):
        self.ws()
        self.env["OUTFITTER_TOOL_TIMEOUT"] = "1"
        self.signalbox.hang("deinit")
        started = time.monotonic()
        result = self.ws("uninstall")
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(result.returncode, 1)
        output = result.stdout + result.stderr
        self.assertIn("timed out", output)
        self.assertIn(f"signalbox deinit {shlex.quote(self.root)}", output)
        self.assertEqual(self.tool_entry()["links"], {"signalbox": True})
        self.assertFalse(self.porchlight.linked())
        self.assertFalse(self.settings.exists() and "hooks" in json.loads(self.settings.read_text()))

    def test_a_tool_that_hangs_is_killed_with_its_children(self):
        self.env["OUTFITTER_TOOL_TIMEOUT"] = "1"
        marker = self.tmp / "child-survived"
        script = self.signalbox.executable
        script.write_text(
            f"#!/bin/sh\ncase \"$1\" in init) (sleep 3; touch {marker}) & sleep 30;; esac\nexit 1\n"
        )
        self.ws()
        time.sleep(4)
        self.assertFalse(marker.exists())

    def test_a_link_the_person_made_is_never_unlinked_by_uninstall(self):
        self.signalbox.link()
        self.ws()
        self.ws("uninstall")
        self.assertEqual(self.signalbox.commands(), [])
        self.assertTrue(self.signalbox.linked())

    def test_a_same_named_project_listed_by_porchlight_is_not_ours_to_unlink(self):
        self.porchlight.link()  # a project of that name, linked from another folder
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertEqual(self.porchlight.commands(), [])
        self.assertTrue(self.porchlight.linked())

    def test_uninstall_unlinks_only_what_outfitter_linked(self):
        self.ws()
        result = self.ws("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        for tool in (self.signalbox, self.porchlight):
            self.assertEqual(tool.commands()[-1], {"argv": ["deinit", self.root, "--yes"], "cwd": self.root})
            self.assertFalse(tool.linked())
        self.assertFalse(self.ledger.exists() and self.root in json.loads(self.ledger.read_text())["workspaces"])

    def test_a_failing_deinit_is_reported_and_the_link_stays_recorded(self):
        self.ws()
        self.porchlight.fail("deinit", 1)
        result = self.ws("uninstall")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"porchlight deinit {shlex.quote(self.root)}", result.stdout + result.stderr)
        self.assertEqual(self.tool_entry()["links"], {"porchlight": True})
        self.assertFalse(self.signalbox.linked())

    def test_dry_run_runs_no_tool(self):
        result = self.ws("install", "--dry-run", yes=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.signalbox.commands(), self.porchlight.commands()), ([], []))

    def test_help_of_the_project_install_names_the_linking(self):
        text = self.run_cli("install", "--help").stdout
        self.assertIn("signalbox", text)
        self.assertIn("porchlight", text)


class OutsideARepository(Settings):
    """A folder that holds several repositories is not one: signalbox links git repositories,
    so it is not asked to link the folder, while the lane still takes the merges."""

    def setUp(self):
        super().setUp()
        self.with_tools()
        self.install_global()

    def test_install_skips_signalbox_says_why_and_still_links_porchlight(self):
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"skipped  link in signalbox ({NOT_A_REPOSITORY})", result.stdout)
        self.assertEqual(self.signalbox.calls(), [])
        self.assertEqual(self.porchlight.commands(), [{"argv": ["init", self.root, "--yes"], "cwd": self.root}])
        self.assertEqual(json.loads(self.ledger.read_text())["workspaces"][self.root]["links"], {"porchlight": True})

    def test_a_dry_run_shows_the_skip_and_changes_nothing(self):
        result = self.ws("install", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"would skip  link in signalbox ({NOT_A_REPOSITORY})", result.stdout)
        self.assertEqual((self.signalbox.calls(), self.porchlight.commands()), ([], []))

    def test_a_second_install_is_up_to_date_and_still_says_why(self):
        self.ws()
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"skipped  link in signalbox ({NOT_A_REPOSITORY})", result.stdout)
        self.assertIn("is up to date", result.stdout)
        self.assertEqual(len(self.porchlight.commands()), 1)

    def test_the_session_line_still_sends_merges_through_signalbox(self):
        self.ws()
        line = self.hook_raw().stdout.splitlines()[0]
        self.assertIn("signalbox automatic", line)
        self.assertIn("merge automatic (through signalbox merge <number>)", line)
        self.assertIn("cleanup automatic (through signalbox sweep)", line)


class DoctorLines(Settings):
    def setUp(self):
        super().setUp()
        self.env.update(OUTFITTER_CLAUDE_JSON=str(self.tmp / "claude.json"))

    def checks(self):
        result = self.run_cli("doctor", "--scope", "workspace", "--cwd", self.root, "--json")
        return {c["check"]: c for c in json.loads(result.stdout)}

    def test_a_workflow_information_line(self):
        self.equip()
        found = self.checks()["workflow"]
        self.assertEqual(found["status"], "info")
        self.assertIn("worktree automatic", found["detail"])

    def test_an_automatic_installed_tool_that_does_not_link_the_project_fails_with_its_init(self):
        self.git_init()
        self.equip()  # linked while the tools are absent: nothing recorded
        self.with_tools()
        found = self.checks()
        self.assertEqual(found["signalbox-link"]["status"], "fail")
        self.assertEqual(found["signalbox-link"]["fix"], f"signalbox init {shlex.quote(self.root)} --yes")
        self.assertEqual(found["porchlight-link"]["fix"], f"porchlight init {shlex.quote(self.root)} --yes")

    def test_outside_a_git_repository_signalbox_is_information_and_porchlight_is_still_checked(self):
        self.equip()  # no git repository: a folder that holds several
        self.with_tools()
        found = self.checks()
        self.assertEqual(found["signalbox-link"]["status"], "info")
        self.assertEqual(found["signalbox-link"]["detail"], NOT_A_REPOSITORY)
        self.assertIsNone(found["signalbox-link"]["fix"])
        self.assertEqual(found["porchlight-link"]["status"], "fail")
        self.assertEqual(self.signalbox.calls(), [])

    def test_linked_projects_pass(self):
        self.with_tools()
        self.install_global()
        self.git_init()
        self.ws()
        found = self.checks()
        self.assertEqual(found["signalbox-link"]["status"], "ok")
        self.assertEqual(found["porchlight-link"]["status"], "ok")

    def test_no_check_for_a_tool_that_is_off_or_not_installed(self):
        self.equip()
        self.assertNotIn("signalbox-link", self.checks())
        self.with_tools()
        self.wf("set", "signalbox", "ask")
        self.wf("set", "porchlight", "off")
        found = self.checks()
        self.assertNotIn("signalbox-link", found)
        self.assertNotIn("porchlight-link", found)


if __name__ == "__main__":
    unittest.main()
