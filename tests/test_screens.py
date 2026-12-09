"""Tests of the install screens: the answers' logic, the screens' content, and the install
commands asked through them (plain questions, scripted input; the drawn path is tested in
test_ui). Every environment is a scratch folder; the stand-in claude is the only one found."""

import contextlib
import io
import json
import os
import unittest
from unittest import mock

from outfitter import answers, cli, screens, ui, workflow
from outfitter.ui.sequence import DONE, Sequence
from tests.stand_ins import Linkable
from tests.test_installer import snapshot
from tests.test_workspace import Workspace

STEPS = list(workflow.STEPS)
AUTOMATIC = dict.fromkeys(STEPS, "automatic")


class Flags(unittest.TestCase):
    def test_none_given_is_none(self):
        self.assertIsNone(answers.parse_workflow(None))
        self.assertIsNone(answers.parse_workflow([]))

    def test_each_flag_is_a_step_and_a_state(self):
        self.assertEqual(answers.parse_workflow(["commit=ask", "merge=off"]), {"commit": "ask", "merge": "off"})

    def test_the_last_flag_for_a_step_wins(self):
        self.assertEqual(answers.parse_workflow(["commit=ask", "commit=off"]), {"commit": "off"})

    def test_an_unknown_step_an_unknown_state_or_no_equals_sign_is_refused_naming_the_choices(self):
        for bad, words in (
            ("deploy=ask", ("deploy", "worktree")),
            ("commit=never", ("never", "automatic")),
            ("commit", ("<step>=<state>",)),
            ("=ask", ("<step>=<state>",)),
        ):
            with self.assertRaises(answers.WorkflowFlagError) as caught:
                answers.parse_workflow([bad])
            for word in words:
                self.assertIn(word, str(caught.exception))

    def test_flags_replace_the_starting_values_without_touching_the_others(self):
        self.assertEqual(answers.chosen(AUTOMATIC, {"commit": "ask"}), {**AUTOMATIC, "commit": "ask"})
        self.assertEqual(answers.chosen(AUTOMATIC, None), AUTOMATIC)

    def test_only_the_steps_that_changed_are_overrides(self):
        start = {**AUTOMATIC, "commit": "off"}
        self.assertEqual(answers.overrides(start, {**start, "merge": "ask"}), {"merge": "ask"})
        self.assertEqual(answers.overrides(start, start), {})

    def test_the_changes_are_described_one_line_each(self):
        lines = answers.describe_changes({**AUTOMATIC}, {**AUTOMATIC, "commit": "ask"})
        self.assertEqual(len(lines), 1)
        self.assertIn("commit", lines[0])
        self.assertIn("automatic", lines[0])
        self.assertIn("ask", lines[0])
        self.assertEqual(answers.describe_changes(AUTOMATIC, AUTOMATIC), [])


class Content(unittest.TestCase):
    def checks(self):
        return [
            {"check": "state", "status": "ok", "detail": "", "fix": None},
            {"check": "chrome", "status": "fail", "detail": "not found", "fix": "brew install --cask google-chrome"},
        ]

    def test_the_prerequisites_summary_lists_the_checks_and_their_fixes(self):
        screen = screens.prerequisites(self.checks())
        widget = screen.make({})
        body = "\n".join(widget.body)
        self.assertEqual((screen.key, screen.flag, widget.title), (answers.PREREQUISITES, "--yes", "Prerequisites"))
        self.assertIn("chrome", body)
        self.assertIn("brew install --cask google-chrome", body)

    def test_the_plan_summary_shows_the_plan_lines(self):
        screen = screens.plan(["add  MCP server outfitter-browser"])
        widget = screen.make({})
        self.assertEqual((screen.key, screen.flag, widget.title), (answers.PLAN, "--yes", "Plan"))
        self.assertIn("add  MCP server outfitter-browser", widget.body)

    def test_the_workflow_screen_starts_from_the_given_states_and_locks_missing_programs(self):
        screen = screens.workflow_screen("Workflow", {**AUTOMATIC, "commit": "off"}, {"signalbox": False, "porchlight": True})
        widget = screen.make({})
        self.assertEqual((screen.key, screen.flag), (answers.WORKFLOW, "--workflow"))
        self.assertEqual(widget.states["commit"], "off")
        self.assertEqual(widget.locked, frozenset({"signalbox"}))
        self.assertEqual(screen.make({answers.WORKFLOW: {**AUTOMATIC, "merge": "ask"}}).states["merge"], "ask")

    def test_the_confirmation_lists_the_plan_and_the_workflow_changes(self):
        screen = screens.confirm("Install?", ["add  skill"], AUTOMATIC)
        body = screen.make({answers.WORKFLOW: {**AUTOMATIC, "commit": "ask"}}).body
        self.assertIn("add  skill", body)
        self.assertTrue(any("commit" in line and "ask" in line for line in body))
        self.assertEqual((screen.key, screen.flag), (answers.CONFIRM, "--yes"))

    def test_with_yes_every_screen_is_answered_with_its_starting_value(self):
        steps = (screens.workflow_screen("Workflow", AUTOMATIC, {}), screens.confirm("Go?", [], AUTOMATIC))
        sequence = screens.asked(ui.Console(read=mock.Mock(side_effect=AssertionError("asked")), tty=False), steps, AUTOMATIC, None, True)
        self.assertEqual(sequence, {answers.WORKFLOW: AUTOMATIC, answers.CONFIRM: True})

    def test_a_given_flag_answers_its_screen_and_the_rest_are_asked(self):
        steps = (screens.workflow_screen("Workflow", AUTOMATIC, {}), screens.confirm("Go?", [], AUTOMATIC))
        console = ui.Console(read=lambda prompt: "y", write=lambda text="": None, tty=False)
        found = screens.asked(console, steps, AUTOMATIC, {"commit": "ask"}, False)
        self.assertEqual(found[answers.WORKFLOW]["commit"], "ask")

    def test_no_answers_come_back_when_the_person_says_no(self):
        steps = (screens.confirm("Go?", [], AUTOMATIC),)
        console = ui.Console(read=lambda prompt: "n", write=lambda text="": None, tty=False)
        self.assertIsNone(screens.asked(console, steps, AUTOMATIC, None, False))

    def test_the_end_of_the_input_is_a_usage_error_naming_the_flag(self):
        steps = (screens.workflow_screen("Workflow", AUTOMATIC, {}),)
        console = ui.Console(read=mock.Mock(side_effect=EOFError), write=lambda text="": None, tty=False)
        with self.assertRaises(screens.Usage) as caught:
            screens.asked(console, steps, AUTOMATIC, None, False)
        self.assertEqual(str(caught.exception), 'nothing answered "Workflow": give --workflow')


class Asked(Workspace):
    """The install commands run in this process with a scripted terminal."""

    def setUp(self):
        super().setUp()
        self.signalbox = Linkable(self.tmp / "tools-sb", "signalbox")
        self.porchlight = Linkable(self.tmp / "tools-pl", "porchlight")

    def with_tools(self):
        self.env["OUTFITTER_SIGNALBOX"] = str(self.signalbox.executable)
        self.env["OUTFITTER_PORCHLIGHT"] = str(self.porchlight.executable)

    def ask(self, *args, lines=(), terminal=True):
        """(exit code, stdout, stderr): `lines` are what the person types, in order."""
        queue = list(lines)

        def read(prompt=""):
            if not queue:
                raise EOFError
            return queue.pop(0)

        out, err = io.StringIO(), io.StringIO()
        console = ui.Console(read=read, tty=False)
        with mock.patch.dict(os.environ, self.env), mock.patch.object(cli, "console", lambda: console), mock.patch.object(
            cli, "interactive", lambda: terminal
        ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def file(self):
        return json.loads((self.state_dir / "workflow.json").read_text())

    def tree(self):
        """The home and the project: what asking must leave as it was."""
        return {"home": snapshot(self.home), "project": snapshot(self.project)}

    def project_args(self, *extra):
        return ("install", "--scope", "workspace", "--cwd", str(self.project), *extra)


class UsageErrors(Asked):
    def test_a_bad_workflow_flag_is_a_usage_error_for_both_scopes(self):
        for bad in ("deploy=ask", "commit=never", "commit"):
            for extra in ((), ("--scope", "workspace", "--cwd", str(self.project))):
                before = self.tree()
                code, out, err = self.ask("install", "--workflow", bad, "--yes", *extra)
                self.assertEqual(code, 2, bad)
                self.assertIn("--workflow", err)
                self.assertEqual(out, "")
                self.assertEqual(self.tree(), before)

    def test_without_a_terminal_and_without_yes_the_old_guard_still_answers(self):
        code, out, err = self.ask("install", "--workflow", "commit=ask", terminal=False)
        self.assertEqual(code, 2)
        self.assertIn("no terminal to confirm: give --yes", err)

    def test_the_help_describes_the_flag_and_the_screens(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.parser().parse_args(["install", "--help"])
        text = " ".join(out.getvalue().split())
        self.assertIn("--workflow STEP=STATE", text)
        for word in ("repeatable", "automatic", "ask", "off", "screens", "terminal", "--yes"):
            self.assertIn(word, text)
        sync = io.StringIO()
        with contextlib.redirect_stdout(sync), self.assertRaises(SystemExit):
            cli.parser().parse_args(["sync", "--help"])
        self.assertNotIn("--workflow", sync.getvalue())


class GlobalInstall(Asked):
    def test_yes_with_workflow_flags_writes_the_defaults_with_those_steps(self):
        code, out, err = self.ask("install", "--yes", "--workflow", "commit=ask", "--workflow", "merge=off", terminal=False)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.file()["defaults"], {**AUTOMATIC, "commit": "ask", "merge": "off"})

    def test_yes_alone_keeps_a_saved_file_and_asks_nothing(self):
        self.install_global()
        saved = self.file()
        saved["defaults"]["cleanup"] = "off"
        (self.state_dir / "workflow.json").write_text(json.dumps(saved))
        code, out, err = self.ask("install", "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.file()["defaults"]["cleanup"], "off")
        self.assertNotIn("Prerequisites", out)

    def test_the_screens_ask_then_install_what_was_chosen(self):
        code, out, err = self.ask("install", lines=["", "2", "", "y"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.file()["defaults"], {**AUTOMATIC, "commit": "ask"})
        self.assertTrue((self.skill / "SKILL.md").exists())
        self.assertTrue((self.state_dir / "state.json").exists() or any(self.state_dir.glob("*.json")))
        for title in ("Prerequisites", screens.WORKFLOW_TITLE, "Summary"):
            self.assertIn(title, out)
        self.assertIn("Installed outfitter", out)

    def test_the_workflow_starts_from_the_saved_defaults(self):
        self.install_global()
        self.wf_set("commit", "off")
        code, out, err = self.ask("install", lines=["", "", "y"])
        self.assertEqual(code, 0, err)
        self.assertTrue(any("commit" in line and "off" in line for line in out.splitlines()))
        self.assertEqual(self.file()["defaults"]["commit"], "off")

    def test_a_program_that_is_not_installed_shows_off_and_keeps_its_saved_state(self):
        code, out, err = self.ask("install", lines=["", "", "y"])
        self.assertEqual(code, 0, err)
        self.assertTrue(any("signalbox" in line and "off (not installed)" in line for line in out.splitlines()))
        self.assertEqual(self.file()["defaults"]["signalbox"], "automatic")
        code, out, err = self.ask("install", lines=["", "6", "6", "6", "", "y"])  # only a locked row: refused each time
        self.assertEqual(code, 0, err)
        self.assertIn("not installed", out)
        self.assertEqual(self.file()["defaults"]["signalbox"], "automatic")

    def test_an_installed_program_can_change(self):
        self.with_tools()
        code, out, err = self.ask("install", lines=["", "6", "", "y"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.file()["defaults"]["signalbox"], "ask")

    def test_a_given_flag_answers_the_workflow_screen(self):
        code, out, err = self.ask("install", "--workflow", "commit=ask", lines=["", "y"])
        self.assertEqual(code, 0, err)
        self.assertNotIn(screens.WORKFLOW_TITLE, out)
        self.assertEqual(self.file()["defaults"]["commit"], "ask")

    def test_no_to_the_confirmation_changes_nothing_and_exits_1(self):
        before = self.tree()
        code, out, err = self.ask("install", lines=["", "2", "", "n"])
        self.assertEqual(code, 1)
        self.assertIn("Nothing was changed.", out)
        self.assertEqual(self.tree(), before)

    def test_quitting_changes_nothing_and_exits_1(self):
        before = self.tree()
        code, out, err = self.ask("install", lines=["", "2", "q"])
        self.assertEqual(code, 1)
        self.assertIn("Nothing was changed.", out)
        self.assertEqual(self.tree(), before)

    def test_the_end_of_the_input_names_the_screen_and_the_flag(self):
        before = self.tree()
        code, out, err = self.ask("install", lines=[])
        self.assertEqual(code, 2)
        self.assertEqual(err.strip(), 'outfitter: error: nothing answered "Prerequisites": give --yes')
        code, out, err = self.ask("install", lines=[""])
        self.assertEqual(code, 2)
        self.assertIn(f'nothing answered "{screens.WORKFLOW_TITLE}": give --workflow', err)
        code, out, err = self.ask("install", "--workflow", "commit=ask", lines=[""])
        self.assertEqual(code, 2)
        self.assertIn('nothing answered "Summary": give --yes', err)
        self.assertEqual(self.tree(), before)

    def test_a_dry_run_shows_no_screens_and_changes_nothing(self):
        before = self.tree()
        code, out, err = self.ask("install", "--dry-run", "--workflow", "commit=ask", lines=[])
        self.assertEqual(code, 0, err)
        self.assertIn("Dry run: nothing was changed.", out)
        self.assertNotIn("Prerequisites", out)
        self.assertEqual(self.tree(), before)

    def test_an_unreadable_workflow_file_is_reported_before_anything_is_installed(self):
        self.state_dir.mkdir(parents=True)
        (self.state_dir / "workflow.json").write_text("{nope")
        before = self.tree()
        code, out, err = self.ask("install", lines=["", "", "y"])
        self.assertEqual(code, 1)
        self.assertIn("workflow.json", err)
        self.assertEqual(self.tree(), before)

    def wf_set(self, step, state):
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(cli.main(["workflow", "set", step, state]), 0)


class ProjectInstall(Asked):
    def setUp(self):
        super().setUp()
        self.install_global()

    def test_the_screens_ask_then_equip_the_project_with_the_chosen_overrides(self):
        code, out, err = self.ask(*self.project_args(), lines=["", "2", "", "y"])
        self.assertEqual(code, 0, err)
        for title in ("Plan", screens.WORKFLOW_TITLE, "Summary"):
            self.assertIn(title, out)
        self.assertEqual(self.file()["projects"], {self.root: {"commit": "ask"}})
        self.assertIn(self.root, json.loads(self.ledger.read_text())["workspaces"])
        self.assertIn("outfitter-browser", self.servers())

    def test_the_workflow_starts_from_the_effective_settings_and_unchanged_means_no_override(self):
        self.wf_set("commit", "off")
        code, out, err = self.ask(*self.project_args(), lines=["", "", "y"])
        self.assertEqual(code, 0, err)
        self.assertTrue(any("commit" in line and "off" in line for line in out.splitlines()))
        self.assertEqual(self.file()["projects"], {})

    def test_yes_with_flags_writes_only_those_overrides(self):
        code, out, err = self.ask(*self.project_args("--yes", "--workflow", "merge=off"), terminal=False)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.file()["projects"], {self.root: {"merge": "off"}})
        self.assertEqual(self.file()["defaults"], AUTOMATIC)

    def test_yes_alone_writes_no_override(self):
        code, out, err = self.ask(*self.project_args("--yes"), terminal=False)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.file()["projects"], {})

    def test_a_given_flag_answers_the_workflow_screen(self):
        code, out, err = self.ask(*self.project_args("--workflow", "cleanup=ask"), lines=["", "y"])
        self.assertEqual(code, 0, err)
        self.assertNotIn(screens.WORKFLOW_TITLE, out)
        self.assertEqual(self.file()["projects"][self.root], {"cleanup": "ask"})

    def test_no_and_quit_change_nothing_and_exit_1(self):
        before = self.tree()
        for lines in (["", "2", "", "n"], ["", "2", "q"], ["q"]):
            code, out, err = self.ask(*self.project_args(), lines=lines)
            self.assertEqual(code, 1, lines)
            self.assertIn("Nothing was changed.", out)
            self.assertEqual(self.tree(), before)
        self.assertFalse([call for call in self.calls() if call["args"][:2] in (["mcp", "add-json"], ["mcp", "remove"])])

    def test_the_end_of_the_input_names_the_screen_and_the_flag(self):
        before = self.tree()
        code, out, err = self.ask(*self.project_args(), lines=[])
        self.assertEqual(code, 2)
        self.assertEqual(err.strip(), 'outfitter: error: nothing answered "Plan": give --yes')
        code, out, err = self.ask(*self.project_args(), lines=[""])
        self.assertIn(f'nothing answered "{screens.WORKFLOW_TITLE}": give --workflow', err)
        self.assertEqual(self.tree(), before)

    def test_a_linked_program_that_the_person_turns_on_is_linked_after_the_confirmation(self):
        self.git_init()  # signalbox links git repositories only
        self.with_tools()
        self.wf_set("signalbox", "off")
        code, out, err = self.ask(*self.project_args(), lines=["", "6", "", "y"])  # off -> automatic
        self.assertEqual(code, 0, err)
        self.assertEqual(self.file()["projects"][self.root], {"signalbox": "automatic"})
        self.assertEqual(len(self.signalbox.commands()), 1)

    def test_the_project_install_without_the_global_install_fails_before_any_screen(self):
        import shutil

        shutil.rmtree(self.state_dir)
        code, out, err = self.ask(*self.project_args(), lines=[])
        self.assertEqual(code, 1)
        self.assertIn("outfitter is not installed: run outfitter install", err)
        self.assertNotIn("Plan", out)

    def test_a_dry_run_shows_no_screens(self):
        before = self.tree()
        code, out, err = self.ask(*self.project_args("--dry-run", "--workflow", "merge=off"), lines=[])
        self.assertEqual(code, 0, err)
        self.assertIn("Dry run: nothing was changed.", out)
        self.assertEqual(self.tree(), before)

    def wf_set(self, step, state):
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(cli.main(["workflow", "set", step, state]), 0)


if __name__ == "__main__":
    unittest.main()
