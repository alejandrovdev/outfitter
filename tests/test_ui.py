"""Tests of the terminal interface: widgets and the sequence of screens as state machines driven
by keys, the plain layout the curses renderer draws, and the plain questions used without a
terminal. No test starts curses."""

import curses
import unittest
from unittest import mock

from outfitter import ui
from outfitter.ui import plain, screen
from outfitter.ui.sequence import DONE, QUIT, RUNNING, Screen, Sequence
from outfitter.ui.widgets import (
    BACKSPACE,
    CTRL_C,
    DOWN,
    ENTER,
    ESC,
    LEFT,
    SPACE,
    UP,
    Choice,
    Confirm,
    Item,
    Summary,
    Tristate,
)

STEPS = (
    Item("worktree", "worktree", "a worktree per task"),
    Item("commit", "commit", "commit the work"),
    Item("signalbox", "signalbox", "link the project"),
)
STATES = ("automatic", "ask", "off")


def pressed(widget, *keys):
    for key in keys:
        widget = widget.press(key)
    return widget


def texts(widget):
    return [text for text, _ in widget.rows()]


def tristate(states=None, locked=()):
    return Tristate.of("Workflow", STEPS, STATES, states or dict.fromkeys(("worktree", "commit", "signalbox"), "automatic"), locked)


class TristateChecklist(unittest.TestCase):
    def test_space_cycles_automatic_ask_off_and_back(self):
        widget = tristate()
        self.assertEqual(widget.states["worktree"], "automatic")
        widget = pressed(widget, SPACE)
        self.assertEqual(widget.states["worktree"], "ask")
        widget = pressed(widget, SPACE)
        self.assertEqual(widget.states["worktree"], "off")
        widget = pressed(widget, SPACE)
        self.assertEqual(widget.states["worktree"], "automatic")

    def test_space_changes_only_the_row_under_the_cursor(self):
        widget = pressed(tristate(), DOWN, SPACE)
        self.assertEqual(widget.states, {"worktree": "automatic", "commit": "ask", "signalbox": "automatic"})

    def test_the_cursor_stays_within_the_list(self):
        self.assertEqual(pressed(tristate(), UP, SPACE).states["worktree"], "ask")
        self.assertEqual(pressed(tristate(), DOWN, DOWN, DOWN, DOWN, SPACE).states["signalbox"], "ask")

    def test_enter_accepts_every_step_with_its_state(self):
        done = pressed(tristate(), SPACE, DOWN, SPACE, SPACE, ENTER)
        self.assertTrue(done.done)
        self.assertEqual(done.value, {"worktree": "ask", "commit": "off", "signalbox": "automatic"})

    def test_a_row_for_a_program_that_is_not_installed_is_shown_off_and_cannot_change(self):
        widget = tristate(locked=("signalbox",))
        lines = texts(widget)
        self.assertIn("off (not installed)", lines[2])
        self.assertNotIn("automatic", lines[2])
        moved = pressed(widget, DOWN, DOWN, SPACE, SPACE)
        self.assertEqual(moved.states["signalbox"], "automatic", "the saved state is kept, not replaced by off")
        self.assertEqual(texts(moved)[2], lines[2])
        self.assertEqual(pressed(moved, ENTER).value["signalbox"], "automatic")

    def test_each_row_shows_the_step_its_state_and_its_meaning(self):
        lines = texts(tristate({"worktree": "ask", "commit": "off", "signalbox": "automatic"}))
        self.assertTrue(lines[0].startswith("worktree"))
        self.assertIn("ask", lines[0])
        self.assertIn("a worktree per task", lines[0])
        self.assertIn("off", lines[1])
        self.assertIn("automatic", lines[2])

    def test_a_plain_answer_cycles_the_numbers_given_or_accepts_with_nothing(self):
        widget = tristate()
        moved = widget.answer("2, 2 3")
        self.assertFalse(moved.done)
        self.assertEqual(moved.states, {"worktree": "automatic", "commit": "off", "signalbox": "ask"})
        accepted = widget.answer("")
        self.assertTrue(accepted.done)
        self.assertEqual(accepted.value, widget.states)
        self.assertTrue(widget.answer("9").error)
        self.assertTrue(widget.answer("x").error)

    def test_a_plain_number_for_a_locked_row_says_it_cannot_change(self):
        widget = tristate(locked=("signalbox",)).answer("3")
        self.assertIn("not installed", widget.error)
        self.assertEqual(widget.states["signalbox"], "automatic")

    def test_the_plain_lines_number_the_rows(self):
        lines = tristate().plain_lines()
        self.assertTrue(lines[0].startswith("1) worktree"))
        self.assertTrue(lines[2].startswith("3) signalbox"))


class OtherWidgets(unittest.TestCase):
    def test_a_choice_moves_and_chooses(self):
        items = (Item("a", "A"), Item("b", "B", "second"))
        self.assertEqual(pressed(Choice.of("Pick", items), DOWN, ENTER).value, "b")
        self.assertEqual(pressed(Choice.of("Pick", items, current="b"), ENTER).value, "b")
        self.assertIn("current", texts(Choice.of("Pick", items, current="b"))[1])
        choice = Choice.of("Pick", items)
        self.assertEqual(choice.answer("1").value, "a")
        self.assertTrue(choice.answer("5").error)
        self.assertTrue(choice.answer("").error)

    def test_a_confirm_takes_y_and_n_only(self):
        widget = Confirm("Summary", ("a line",), "Go ahead?")
        self.assertTrue(pressed(widget, "y").value)
        self.assertIs(pressed(widget, "n").value, False)
        refused = pressed(widget, ENTER)
        self.assertFalse(refused.done)
        self.assertTrue(refused.error)
        self.assertTrue(widget.answer("YES").value)
        self.assertIs(widget.answer("no").value, False)
        self.assertTrue(widget.answer("maybe").error)
        self.assertEqual(texts(widget)[0], "a line")
        self.assertIn("(y/n)", texts(widget)[-1])

    def test_a_summary_goes_on_with_enter(self):
        widget = Summary("Plan", ("one", "two"))
        self.assertEqual(texts(widget), ["one", "two"])
        self.assertFalse(pressed(widget, "x").done)
        self.assertTrue(pressed(widget, ENTER).done)
        self.assertTrue(widget.answer("anything").done)


def screens():
    return (
        Screen("intro", "--yes", lambda given: Summary("Intro", ("hello",))),
        Screen("steps", "--workflow", lambda given: tristate(given.get("steps"))),
        Screen("confirm", "--yes", lambda given: Confirm("Summary", ("go",), "Install?")),
    )


def driven(sequence, *keys):
    return pressed(sequence, *keys)


class Screens(unittest.TestCase):
    def test_enter_goes_on_and_the_answers_are_kept_by_screen(self):
        sequence = driven(Sequence.start(screens()), ENTER, SPACE, ENTER, "y")
        self.assertEqual(sequence.state, DONE)
        self.assertEqual(sequence.answers["steps"]["worktree"], "ask")
        self.assertIs(sequence.answers["confirm"], True)

    def test_a_screen_given_beforehand_is_not_asked(self):
        start = dict.fromkeys(("worktree", "commit", "signalbox"), "off")
        sequence = Sequence.start(screens(), {"steps": start}, given={"intro", "steps"})
        self.assertEqual(sequence.widget.title, "Summary")
        self.assertEqual(driven(sequence, "y").answers["steps"], start)

    def test_escape_goes_back_and_the_screen_comes_back_with_its_earlier_answer(self):
        sequence = driven(Sequence.start(screens()), ENTER, SPACE, ENTER)
        self.assertEqual(sequence.widget.title, "Summary")
        sequence = driven(sequence, ESC)
        self.assertEqual(sequence.widget.title, "Workflow")
        self.assertEqual(sequence.widget.states["worktree"], "ask")
        self.assertEqual(driven(sequence, LEFT).widget.title, "Intro")

    def test_back_on_the_first_screen_stays(self):
        sequence = Sequence.start(screens())
        self.assertEqual(driven(sequence, ESC).widget.title, "Intro")

    def test_q_and_ctrl_c_quit(self):
        self.assertEqual(driven(Sequence.start(screens()), "q").state, QUIT)
        self.assertEqual(driven(Sequence.start(screens()), CTRL_C).state, QUIT)

    def test_answering_no_to_the_confirmation_quits(self):
        sequence = driven(Sequence.start(screens()), ENTER, ENTER, "n")
        self.assertEqual(sequence.state, QUIT)

    def test_a_quit_or_finished_sequence_ignores_keys(self):
        quit_ = driven(Sequence.start(screens()), "q")
        self.assertEqual(quit_.press(ENTER), quit_)
        self.assertEqual(quit_.answer("1"), quit_)

    def test_the_step_counts_the_screens_so_far_and_to_come(self):
        sequence = Sequence.start(screens())
        self.assertEqual(sequence.step(), (1, 3))
        self.assertEqual(driven(sequence, ENTER).step(), (2, 3))
        self.assertEqual(driven(sequence, ENTER).flag, "--workflow")

    def test_typed_lines_go_back_and_quit(self):
        sequence = Sequence.start(screens()).answer("")
        self.assertEqual(sequence.widget.title, "Workflow")
        self.assertEqual(sequence.answer("<").widget.title, "Intro")
        self.assertEqual(sequence.answer("q").state, QUIT)
        self.assertEqual(sequence.answer("Q").state, QUIT)

    def test_with_every_screen_given_the_sequence_starts_done(self):
        sequence = Sequence.start(screens(), {"intro": 1, "steps": {}, "confirm": True}, given={"intro", "steps", "confirm"})
        self.assertEqual(sequence.state, DONE)


class FakeWindow:
    def __init__(self, height, width, keys=()):
        self.size = (height, width)
        self.keys = list(keys)
        self.cells = {}
        self.refreshed = 0

    def getmaxyx(self):
        return self.size

    def erase(self):
        self.cells = {}

    def addstr(self, row, column, text, attribute=0):
        for offset, character in enumerate(text):
            self.cells[(row, column + offset)] = (character, attribute)

    def refresh(self):
        self.refreshed += 1

    def keypad(self, on):
        pass

    def get_wch(self):
        key = self.keys.pop(0)
        if isinstance(key, BaseException):
            raise key
        return key

    def line(self, row):
        width = self.size[1]
        return "".join(self.cells.get((row, column), (" ", None))[0] for column in range(width)).rstrip()


class FakePainter:
    def style(self, style):
        return ("style", style)


class Drawing(unittest.TestCase):
    def test_the_layout_has_a_title_a_hint_the_rows_and_the_error(self):
        widget = tristate()
        lines = screen.layout(widget, 2, 3, 80, 20)
        self.assertEqual(lines[0], ("2/3  Workflow", screen.TITLE))
        self.assertEqual(lines[1][1], screen.HINT)
        self.assertEqual([style for _, style in lines[3:]], [screen.FOCUS, screen.ROW, screen.ROW])
        errored = widget.answer("9")
        self.assertEqual(screen.layout(errored, 1, 1, 80, 20)[-1], (errored.error, screen.ERROR))

    def test_every_line_is_cut_below_the_width_and_the_rows_scroll_to_the_cursor(self):
        lines = screen.layout(tristate(), 1, 1, 12, 20)
        self.assertTrue(all(len(text) < 12 for text, _ in lines))
        many = tuple(Item("s%d" % n, "step%d" % n) for n in range(30))
        widget = Tristate.of("Many", many, STATES, {item.value: "automatic" for item in many})
        widget = pressed(widget, *([DOWN] * 25))
        shown = screen.layout(widget, 1, 1, 40, 8)
        self.assertLessEqual(len(shown), 8)
        self.assertTrue(any(style == screen.FOCUS for _, style in shown))

    def test_a_tiny_window_keeps_the_title_and_the_row_under_the_cursor(self):
        lines = screen.layout(tristate(), 1, 1, 30, 2)
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[1][1], screen.FOCUS)
        self.assertEqual(screen.layout(tristate(), 1, 1, 30, 0), [])

    def test_the_palette_follows_the_terminal_and_no_color(self):
        self.assertEqual(screen.palette(True, 256, False), screen.FULL)
        self.assertEqual(screen.palette(True, 8, False), screen.BASIC)
        self.assertEqual(screen.palette(False, 256, False), screen.PLAIN)
        self.assertEqual(screen.palette(True, 256, True), screen.PLAIN)
        self.assertTrue(screen.no_color({"NO_COLOR": "1"}))
        self.assertFalse(screen.no_color({"NO_COLOR": ""}))

    def test_keys_are_named_as_the_widgets_name_them(self):
        self.assertEqual(screen.key_name(curses.KEY_UP), UP)
        self.assertEqual(screen.key_name(10), ENTER)
        self.assertEqual(screen.key_name(127), BACKSPACE)
        self.assertEqual(screen.key_name(3), CTRL_C)
        self.assertEqual(screen.key_name("\n"), ENTER)
        self.assertEqual(screen.key_name(" "), SPACE)
        self.assertEqual(screen.key_name("q"), "q")
        self.assertIsNone(screen.key_name("ab"))
        self.assertIsNone(screen.key_name(curses.KEY_F1))

    def test_draw_writes_the_plain_layout(self):
        window = FakeWindow(20, 60)
        screen.draw(window, Sequence.start(screens()), FakePainter())
        self.assertIn("1/3  Intro", window.line(0))
        self.assertIn("hello", window.line(3))
        self.assertEqual(window.refreshed, 1)

    def test_drive_reads_keys_until_the_sequence_ends(self):
        window = FakeWindow(20, 60, keys=["\n", " ", "\n", "y"])
        with mock.patch.object(curses, "curs_set"), mock.patch.object(curses, "set_escdelay"):
            ended = screen.drive(window, Sequence.start(screens()), FakePainter())
        self.assertEqual(ended.state, DONE)
        self.assertEqual(ended.answers["steps"]["worktree"], "ask")

    def test_drive_ignores_unknown_keys_and_read_errors_and_quits_on_ctrl_c(self):
        window = FakeWindow(20, 60, keys=[curses.error("no input"), curses.KEY_F1, 3])
        with mock.patch.object(curses, "curs_set"), mock.patch.object(curses, "set_escdelay"):
            ended = screen.drive(window, Sequence.start(screens()), FakePainter())
        self.assertEqual(ended.state, QUIT)

    def test_a_keyboard_interrupt_quits(self):
        window = FakeWindow(20, 60, keys=[KeyboardInterrupt()])
        with mock.patch.object(curses, "curs_set"), mock.patch.object(curses, "set_escdelay"):
            self.assertEqual(screen.drive(window, Sequence.start(screens()), FakePainter()).state, QUIT)

    def test_run_says_it_cannot_start_when_curses_cannot_take_the_terminal(self):
        with mock.patch.object(curses, "wrapper", side_effect=curses.error("setupterm failed")):
            with self.assertRaises(screen.CannotStart):
                screen.run(Sequence.start(screens()))


def scripted(*lines):
    queue = list(lines)

    def read(prompt=""):
        if not queue:
            raise EOFError
        return queue.pop(0)

    return read


class PlainQuestions(unittest.TestCase):
    def test_a_sequence_is_asked_as_numbered_questions(self):
        written = []
        ended = plain.run(Sequence.start(screens()), scripted("", "2", "", "y"), written.append)
        self.assertEqual(ended.state, DONE)
        self.assertEqual(ended.answers["steps"]["commit"], "ask")
        self.assertIn("1/3. Intro", written)
        self.assertIn("2/3. Workflow", written)
        self.assertTrue(any("2) commit" in line for line in written))

    def test_a_wrong_answer_shows_its_error_and_asks_again(self):
        written = []
        plain.run(Sequence.start(screens()), scripted("", "9", "", "y"), written.append)
        self.assertTrue(any("Type" in line for line in written))

    def test_the_end_of_the_input_names_the_flag_and_the_title(self):
        with self.assertRaises(plain.Missing) as caught:
            plain.run(Sequence.start(screens()), scripted(""), lambda text: None)
        self.assertEqual(caught.exception.flag, "--workflow")
        self.assertEqual(str(caught.exception), 'nothing answered "Workflow": give --workflow')

    def test_q_and_a_keyboard_interrupt_quit(self):
        self.assertEqual(plain.run(Sequence.start(screens()), scripted("q"), lambda text: None).state, QUIT)

        def interrupted(prompt):
            raise KeyboardInterrupt

        self.assertEqual(plain.run(Sequence.start(screens()), interrupted, lambda text: None).state, QUIT)


class Console(unittest.TestCase):
    def test_without_a_terminal_the_questions_are_plain(self):
        console = ui.Console(read=scripted("", "", "y"), write=[].append, tty=False)
        with mock.patch.object(screen, "run", side_effect=AssertionError("drawn")):
            self.assertEqual(console.ask(Sequence.start(screens())).state, DONE)

    def test_on_a_terminal_the_sequence_is_drawn(self):
        console = ui.Console(read=scripted(), write=[].append, tty=True)
        sentinel = Sequence.start(screens()).quit()
        with mock.patch.object(screen, "run", return_value=sentinel) as run:
            self.assertIs(console.ask(Sequence.start(screens())), sentinel)
        run.assert_called_once()

    def test_when_curses_cannot_start_the_questions_are_plain(self):
        console = ui.Console(read=scripted("", "", "y"), write=[].append, tty=True)
        with mock.patch.object(screen, "run", side_effect=screen.CannotStart("no")):
            self.assertEqual(console.ask(Sequence.start(screens())).state, DONE)

    def test_a_sequence_that_already_ended_is_not_asked(self):
        ended = Sequence.start(screens()).quit()
        console = ui.Console(read=scripted(), write=[].append, tty=True)
        with mock.patch.object(screen, "run", side_effect=AssertionError("drawn")):
            self.assertIs(console.ask(ended), ended)

    def test_a_terminal_is_both_input_and_output_being_one(self):
        class Stream:
            def __init__(self, tty):
                self.tty = tty

            def isatty(self):
                return self.tty

        self.assertTrue(ui.Console(stdin=Stream(True), stdout=Stream(True)).terminal)
        self.assertFalse(ui.Console(stdin=Stream(True), stdout=Stream(False)).terminal)
        self.assertFalse(ui.Console(stdin=Stream(False), stdout=Stream(True)).terminal)
        self.assertFalse(ui.Console(stdin=object(), stdout=Stream(True)).terminal)

    def test_the_running_state_constant_is_exported(self):
        self.assertEqual(ui.RUNNING, RUNNING)


if __name__ == "__main__":
    unittest.main()
