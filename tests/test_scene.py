"""Tests of the full-screen layout of the install screens: the canvas it is drawn on, the pixel
name, the backpack, the screen of each kind of step at each size, and the renderer choosing
between it and the plain layout. Composed without curses."""

import curses
import unittest
from unittest import mock

from outfitter.ui import backpack, scene, screen, wordmark
from outfitter.ui.canvas import LOWER_HALF, UPPER_HALF, Canvas, Style
from outfitter.ui.sequence import DONE, Screen, Sequence
from outfitter.ui.widgets import ENTER, Choice, Confirm, Item, Summary, Tristate

from tests.test_ui import FakeWindow

ITEMS = (
    Item("worktree", "worktree", "A worktree for each task"),
    Item("commit", "commit", "Commit the work"),
    Item("merge", "merge", "Merge once the checks pass"),
)
STATES = ("automatic", "ask", "off")
STEPS = (("Prerequisites", scene.DONE), ("Workflow", scene.NOW), ("Summary", scene.LATER))
WIDE = (112, 32)
ROOMY = (80, 24)


def workflow(states=None, locked=()):
    return Tristate.of("Workflow", ITEMS, STATES, states or dict.fromkeys((i.value for i in ITEMS), "automatic"), locked)


def view(widget, answers=None):
    return scene.View(widget, 2, 3, STEPS, answers or {"prerequisites": True}, "1.2.3")


def screen_text(canvas):
    return "\n".join(canvas.line(row) for row in range(canvas.height))


class CanvasTests(unittest.TestCase):
    def test_text_is_cut_to_a_width_and_returns_the_next_column(self):
        canvas = Canvas(20, 3)
        self.assertEqual(canvas.text(1, 2, "abcdef", Style(5), width=3), 5)
        self.assertEqual(canvas.line(1), "  abc               ")
        self.assertEqual(canvas.cell(1, 2), ("a", Style(5)))

    def test_the_last_column_and_everything_past_an_edge_is_never_written(self):
        canvas = Canvas(10, 3)
        canvas.text(0, 5, "0123456789", Style())
        canvas.put(5, 0, "x", Style())
        canvas.put(0, -1, "x", Style())
        self.assertEqual(canvas.line(0), "     0123 ")
        self.assertEqual(canvas.cell(0, 9)[0], " ")

    def test_a_box_has_rounded_corners_a_title_and_a_note(self):
        canvas = Canvas(30, 4)
        canvas.box(0, 1, 4, 20, Style(), "Title", note="note")
        self.assertTrue(canvas.line(0).startswith(" ╭─ Title "))
        self.assertTrue(canvas.line(0).rstrip().endswith("╮"))
        self.assertIn(" note ", canvas.line(3))
        self.assertEqual(canvas.line(1)[1], "│")
        canvas.box(0, 0, 1, 20, Style())  # too low to draw: ignored

    def test_pixels_go_two_to_a_cell(self):
        canvas = Canvas(6, 3)
        canvas.pixels(0, 1, [[1, None, 2, None], [None, 3, 4, None], [5, 6, None, None]])
        self.assertEqual(canvas.cell(0, 1), (UPPER_HALF, Style(1)))
        self.assertEqual(canvas.cell(0, 2), (LOWER_HALF, Style(3)))
        self.assertEqual(canvas.cell(0, 3), (UPPER_HALF, Style(2, 4)))
        self.assertEqual(canvas.cell(0, 4)[0], " ")  # two empty pixels leave the cell
        self.assertEqual(canvas.cell(1, 1), (UPPER_HALF, Style(5)))  # an odd last row


class WordmarkTests(unittest.TestCase):
    def test_every_letter_of_the_name_has_a_glyph_of_nine_rows(self):
        for letter in scene.NAME:
            glyph = wordmark.GLYPHS[letter]
            self.assertEqual(len(glyph), wordmark.GLYPH_ROWS, letter)
            self.assertEqual(len({len(line) for line in glyph}), 1, letter)

    def test_the_pixels_spell_the_name_letter_by_letter(self):
        grid = wordmark.pixels(scene.NAME, 50)  # no shine at this tick
        self.assertEqual(len(grid) // 2 + len(grid) % 2, wordmark.ROWS)
        self.assertEqual({len(row) for row in grid}, {wordmark.width(scene.NAME)})
        left = 0
        for letter in scene.NAME:
            glyph = wordmark.GLYPHS[letter]
            for y, line in enumerate(glyph):
                for x, mark in enumerate(line):
                    pixel = grid[y][left + x]
                    if mark == "#":
                        self.assertEqual(pixel, wordmark.GRADIENT[y], (letter, x, y))
                    else:
                        self.assertIn(pixel, (None, wordmark.SHADOW), (letter, x, y))
            left += len(glyph[0]) + 1

    def test_the_name_is_cyan_with_a_dark_shadow_and_a_shine_that_crosses_it(self):
        self.assertTrue(set(wordmark.GRADIENT) <= wordmark.CYANS)
        shining = {color for row in wordmark.pixels(scene.NAME, 5) for color in row}
        self.assertIn(wordmark.SHINE, shining)
        calm = {color for row in wordmark.pixels(scene.NAME, 50) for color in row}
        self.assertNotIn(wordmark.SHINE, calm)
        self.assertIn(wordmark.SHADOW, calm)


class BackpackTests(unittest.TestCase):
    def test_the_picture_fills_its_box_at_every_tick(self):
        for tick in range(2 * backpack.PERIOD):
            grid = backpack.pixels(tick)
            self.assertEqual(len(grid), backpack.HEIGHT, tick)
            self.assertEqual({len(row) for row in grid}, {backpack.WIDTH}, tick)
        self.assertEqual((backpack.COLUMNS, backpack.ROWS), (30, 17))
        self.assertEqual(backpack.HEIGHT, 2 * backpack.ROWS)

    def test_it_is_a_pure_function_of_the_tick_that_repeats_every_period(self):
        self.assertEqual(backpack.pixels(7), backpack.pixels(7))
        backpack.pixels(3)
        self.assertEqual(backpack.pixels(7), backpack.pixels(7))
        for tick in (0, 5, 11):
            self.assertEqual(backpack.pixels(tick), backpack.pixels(tick + backpack.PERIOD))
        self.assertEqual(backpack.pixels(0), backpack.pixels(-backpack.PERIOD))

    def test_the_lamp_glow_breathes_and_a_detail_sways(self):
        pictures = {repr(backpack.pixels(tick)) for tick in range(backpack.PERIOD)}
        self.assertGreater(len(pictures), 4)
        lit = [sum(1 for row in backpack.pixels(tick) for color in row if color in backpack.GLOW[2:]) for tick in range(backpack.PERIOD)]
        self.assertGreater(max(lit), min(lit))  # the glow grows and falls back
        swing = {backpack.sway(tick) for tick in range(backpack.PERIOD)}
        self.assertEqual(swing, {-1, 0, 1})

    def test_the_lamp_is_lit_at_every_tick_and_the_pack_does_not_move(self):
        x, y = backpack.LENS
        first = backpack.pixels(0)
        for tick in range(backpack.PERIOD):
            grid = backpack.pixels(tick)
            self.assertEqual(grid[y][x], backpack.LIT)
            self.assertEqual(grid[24][12], first[24][12])  # the pack's front

    def test_colors_are_cyans_and_grays_of_the_256_palette_or_none(self):
        allowed = backpack.PALETTE
        for tick in range(backpack.PERIOD):
            for row in backpack.pixels(tick):
                for color in row:
                    self.assertTrue(color is None or color in allowed, color)

    def test_the_glow_does_not_cover_the_pack_and_an_alert_turns_it_amber(self):
        calm, alert = backpack.pixels(4), backpack.pixels(4, alert=True)
        self.assertNotEqual(calm, alert)
        self.assertEqual(calm[24][12], alert[24][12])
        self.assertTrue(any(color in backpack.AMBERS for row in alert for color in row))
        self.assertFalse(any(color in backpack.AMBERS for row in calm for color in row))


class ComposeTests(unittest.TestCase):
    def test_the_size_picks_the_layout(self):
        widget = workflow()
        self.assertIsNotNone(scene.compose(view(widget), *WIDE, 0))
        self.assertIsNotNone(scene.compose(view(widget), 140, 40, 0))
        self.assertIsNotNone(scene.compose(view(widget), *ROOMY, 0))
        self.assertIsNotNone(scene.compose(view(widget), 100, 30, 0))
        for size in ((79, 24), (80, 23), (60, 20), (111, 40) if False else (79, 40), (200, 23), (0, 0)):
            self.assertIsNone(scene.compose(view(widget), *size, 0), size)

    def test_the_last_column_is_empty_at_every_size_and_tick(self):
        widgets = (workflow(), Summary("Prerequisites", ("ok    git",)), Confirm("Summary", ("Project: x",), "Go?"))
        for widget in widgets:
            for size in (WIDE, (140, 40), ROOMY, (90, 30)):
                for tick in (0, 3, 40):
                    canvas = scene.compose(view(widget), *size, tick)
                    for row in range(canvas.height):
                        self.assertEqual(canvas.cell(row, canvas.width - 1), (" ", Style()), (size, row))

    def test_wide_shows_the_backpack_the_steps_the_name_the_tagline_and_the_step(self):
        canvas = scene.compose(view(workflow()), *WIDE, 0)
        text = screen_text(canvas)
        self.assertIn(scene.TAGLINE, text)
        self.assertEqual(scene.TAGLINE, "Pack everything your agent needs.")
        self.assertIn("STEPS", text)
        for title in ("Prerequisites", "Summary"):
            self.assertIn(title, text)
        self.assertIn("worktree", text)
        self.assertIn(UPPER_HALF, text.split("\n")[scene.margin(32, scene.WIDE_TALL) + scene.NAME_ROW + 6][:34])

    def test_the_backpack_is_drawn_in_its_box_on_the_left_of_the_wide_layout(self):
        top = scene.margin(WIDE[1], scene.WIDE_TALL) + scene.NAME_ROW
        drawn = Canvas(*WIDE)
        drawn.pixels(top, 2, backpack.pixels(6))
        canvas = scene.compose(view(workflow()), *WIDE, 6)
        for row in range(top, top + backpack.ROWS):
            for column in range(2, 2 + backpack.COLUMNS):
                self.assertEqual(canvas.cell(row, column), drawn.cell(row, column), (row, column))
        for row in range(top + backpack.ROWS):  # nothing of it spills to the right
            for column in range(2 + backpack.COLUMNS, scene.SIDE):
                self.assertNotIn(canvas.cell(row, column)[0], (UPPER_HALF, LOWER_HALF))

    def test_the_wordmark_spells_the_name_on_the_right_of_the_wide_layout(self):
        canvas = scene.compose(view(workflow()), *WIDE, 50)
        top = scene.margin(WIDE[1], scene.WIDE_TALL) + scene.NAME_ROW
        drawn = Canvas(*WIDE)
        drawn.pixels(top, scene.SIDE, wordmark.pixels(scene.NAME, 50))
        for row in range(top, top + wordmark.ROWS):
            for column in range(scene.SIDE, WIDE[0] - 1):
                self.assertEqual(canvas.cell(row, column), drawn.cell(row, column))

    def test_roomy_has_no_art_and_one_line_of_steps(self):
        canvas = scene.compose(view(workflow()), *ROOMY, 0)
        text = screen_text(canvas)
        self.assertIn(scene.TAGLINE, text)
        self.assertNotIn("STEPS", text)
        self.assertIn("Prerequisites", text)
        self.assertIn("›", text)
        self.assertTrue(any(each in text for each in (UPPER_HALF, LOWER_HALF)))  # the wordmark
        tall = scene.compose(view(workflow()), 80, 40, 0)
        self.assertEqual(tall.line(0).split()[1], "outfitter")

    def test_the_status_bar_has_the_name_the_step_a_progress_bar_and_the_version(self):
        for size in (WIDE, ROOMY):
            bar = scene.compose(view(workflow()), *size, 0).line(0)
            self.assertIn("outfitter", bar)
            self.assertIn("Workflow", bar)
            self.assertIn("2/3", bar)
            self.assertIn("v1.2.3", bar)
            self.assertEqual(bar.count("━"), 12)

    def test_key_chips_come_from_the_focused_widgets_hints(self):
        for widget in (workflow(), Confirm("Summary", ("x",), "Go?"), Summary("Plan", ("x",))):
            canvas = scene.compose(view(widget), *WIDE, 0)
            last = canvas.line(canvas.height - 1)
            for part in widget.hint.split("   ")[:3]:
                key, _, action = part.partition(": ")
                self.assertIn(" %s " % key, last)
                self.assertIn(action, last)
        chip = scene.compose(view(workflow()), *WIDE, 0).cell(31, 1)
        self.assertEqual(chip[1], scene.KEY)
        narrow = scene.compose(view(workflow()), *ROOMY, 0).line(23)
        self.assertLessEqual(len(narrow.rstrip()), 79)

    def test_a_workflow_shows_each_step_with_its_state_and_the_cursor_row_explained(self):
        text = screen_text(scene.compose(view(workflow({"worktree": "ask", "commit": "off", "merge": "automatic"}, {"merge"})), *WIDE, 0))
        self.assertRegex(text, r"worktree\s+ask")
        self.assertRegex(text, r"commit\s+off")
        self.assertRegex(text, r"merge\s+off \(not installed\)")
        self.assertIn("A worktree for each task", text)

    def test_a_choice_marks_the_chosen_option(self):
        choice = Choice.of("Scope", (Item("a", "global", "everywhere"), Item("b", "project", "here")), "b")
        text = screen_text(scene.compose(view(choice), *WIDE, 0))
        self.assertRegex(text, r"○ global")
        self.assertRegex(text, r"◉ project")

    def test_a_confirm_shows_its_lines_the_question_and_the_keys(self):
        widget = Confirm("Summary", ("Project: shop", "", "Workflow settings that change:", "  merge: ask"), "Equip this project?")
        text = screen_text(scene.compose(view(widget), *WIDE, 0))
        self.assertIn("PROJECT", text)
        self.assertIn("shop", text)
        self.assertIn("Equip this project?", text)
        self.assertRegex(text, r" y  Yes")
        self.assertRegex(text, r" n  No")

    def test_a_summary_marks_checks_and_wraps_long_lines(self):
        widget = Summary("Prerequisites", ("ok    git", "warn  claude: not found", "      fix: install it", "x " * 80))
        text = screen_text(scene.compose(view(widget), *ROOMY, 0))
        self.assertIn("✓ git", text)
        self.assertIn("✗ warn", text)
        self.assertIn("fix: install it", text)

    def test_an_error_is_shown_below_the_panel(self):
        widget = workflow({}, {"merge"}).press(" ")
        widget = widget.cycled(2)
        self.assertTrue(widget.error)
        text = screen_text(scene.compose(view(widget), *WIDE, 0))
        self.assertIn("✗ " + widget.error, text)

    def test_answers_so_far_are_shown_and_none_yet_says_so(self):
        empty = screen_text(scene.compose(view(workflow(), {}), *WIDE, 0))
        self.assertIn("Nothing chosen yet", empty)
        shown = screen_text(scene.compose(view(workflow(), {"workflow": {"a": "ask", "b": "ask", "c": "off"}, "scope": "global"}), *WIDE, 0))
        self.assertIn("2 ask, 1 off", shown)
        self.assertIn("GLOBAL", shown.upper())

    def test_view_of_reads_a_sequence(self):
        sequence = Sequence.start((
            Screen("intro", "--yes", lambda given: Summary("Intro", ("hi",))),
            Screen("steps", "--workflow", lambda given: workflow()),
            Screen("confirm", "--yes", lambda given: Confirm("Summary", ("go",), "Install?")),
        ))
        sequence = sequence.press(ENTER)
        read = scene.view_of(sequence, "9.9")
        self.assertEqual((read.number, read.total, read.version), (2, 3, "9.9"))
        self.assertEqual(read.steps, (("Intro", scene.DONE), ("Workflow", scene.NOW), ("Summary", scene.LATER)))
        self.assertEqual(read.answers, {"intro": True})
        self.assertIs(read.widget, sequence.widget)

    def test_a_long_title_and_a_small_wide_terminal_do_not_fail(self):
        long = Tristate.of("Workflow: what the agent does by itself " * 3, ITEMS * 8, STATES, dict.fromkeys((i.value for i in ITEMS), "off"))
        for size in (WIDE, ROOMY, (80, 24)):
            self.assertIsNotNone(scene.compose(view(long), *size, 0))


def sequence_of(*widgets):
    return Sequence.start(tuple(Screen("s%d" % n, "--s%d" % n, lambda given, w=widget: w) for n, widget in enumerate(widgets)))


class RichWindow(FakeWindow):
    encoding = "UTF-8"

    def __init__(self, height, width, keys=()):
        super().__init__(height, width, keys)
        self.timeouts = []

    def timeout(self, milliseconds):
        self.timeouts.append(milliseconds)


class RichPainter:
    rich = True

    def __init__(self):
        self.frames = 0

    def begin(self):
        self.frames += 1

    def cell(self, style):
        return ("cell", style.fg, style.bg)

    def style(self, style):
        return ("style", style)


class RendererTests(unittest.TestCase):
    def test_a_painter_that_composes_draws_the_scene_when_it_fits(self):
        window = RichWindow(32, 112)
        screen.draw(window, sequence_of(workflow()), RichPainter(), 0)
        self.assertIn("outfitter", window.line(0))
        self.assertIn(scene.TAGLINE, "\n".join(window.line(row) for row in range(32)))
        self.assertEqual(window.refreshed, 1)
        self.assertFalse(any(column == 111 for _, column in window.cells))

    def test_it_draws_the_plain_layout_when_the_terminal_is_small(self):
        window = RichWindow(20, 60)
        screen.draw(window, sequence_of(workflow()), RichPainter(), 0)
        self.assertIn("1/1  Workflow", window.line(0))

    def test_it_draws_the_plain_layout_when_the_painter_does_not_compose(self):
        window = RichWindow(32, 112)
        screen.draw(window, sequence_of(workflow()), screen_painter(), 0)
        self.assertIn("1/1  Workflow", window.line(0))
        self.assertNotIn(scene.TAGLINE, "\n".join(window.line(row) for row in range(32)))

    def test_the_animation_changes_the_picture_from_one_tick_to_the_next(self):
        first, second = RichWindow(32, 112), RichWindow(32, 112)
        screen.draw(first, sequence_of(workflow()), RichPainter(), 0)
        screen.draw(second, sequence_of(workflow()), RichPainter(), 5)
        self.assertNotEqual(first.cells, second.cells)

    def test_only_utf8_takes_the_blocks(self):
        self.assertTrue(screen.draws_blocks("UTF-8"))
        self.assertTrue(screen.draws_blocks("utf8"))
        self.assertFalse(screen.draws_blocks("ascii"))
        self.assertFalse(screen.draws_blocks("latin-1"))
        self.assertFalse(screen.draws_blocks(None))
        self.assertFalse(screen.draws_blocks("nonsense"))

    def test_a_painter_gives_each_style_its_pair_and_reuses_it(self):
        curses_stub = mock.Mock(A_NORMAL=0, A_BOLD=1 << 20, A_DIM=1 << 21)
        curses_stub.color_pair.side_effect = lambda number: number << 8
        painter = screen.Painter(curses_stub, screen.FULL, True, 3)
        painter.begin()
        first = painter.cell(Style(44, 233, bold=True))
        self.assertEqual(first, (1 << 8) | (1 << 20))
        self.assertEqual(painter.cell(Style(44, 233)), 1 << 8)
        self.assertEqual(painter.cell(Style()), 0)
        self.assertEqual(curses_stub.init_pair.call_count, 1)
        painter.cell(Style(1, 2))
        painter.cell(Style(3, 4))
        self.assertEqual(painter.cell(Style(5, 6)), 0)  # all pairs taken by this frame: the terminal's own
        painter.begin()
        painter.cell(Style(5, 6))  # a new frame reuses the oldest
        self.assertEqual(curses_stub.init_pair.call_args.args[0], 1)

    def test_paint_writes_runs_of_cells_and_leaves_blank_ones_erased(self):
        canvas = Canvas(12, 2)
        canvas.text(0, 1, "ab", Style(1))
        canvas.text(0, 3, "cd", Style(2))
        window = RichWindow(2, 12)
        screen.paint(window, canvas, RichPainter())
        self.assertEqual(window.cells[(0, 1)], ("a", ("cell", 1, -1)))
        self.assertEqual(window.cells[(0, 3)], ("c", ("cell", 2, -1)))
        self.assertNotIn((0, 0), window.cells)
        self.assertNotIn((1, 5), window.cells)

    def test_drive_with_the_scene_waits_a_tick_for_a_key_and_draws_on_every_wait(self):
        window = RichWindow(32, 112, keys=[curses.error("no key"), curses.error("no key"), 3])
        painter = RichPainter()
        times = iter([0.0, 0.5, 1.0, 1.5])
        with mock.patch.object(curses, "curs_set"), mock.patch.object(curses, "set_escdelay"):
            ended = screen.drive(window, sequence_of(workflow()), painter, clock=lambda: next(times))
        self.assertEqual(ended.state, "quit")
        self.assertEqual(window.timeouts, [round(backpack.TICK * 1000)])
        self.assertEqual(painter.frames, 3)

    def test_drive_with_the_plain_layout_waits_for_a_key(self):
        window = RichWindow(20, 60, keys=[3])
        with mock.patch.object(curses, "curs_set"), mock.patch.object(curses, "set_escdelay"):
            screen.drive(window, sequence_of(workflow()), screen_painter())
        self.assertEqual(window.timeouts, [])

    def run_with(self, encoding, colors=256, environ=None, has_colors=True):
        window = RichWindow(32, 112, keys=[3])
        window.encoding = encoding
        chosen = []
        real = screen.drive

        def drive(win, sequence, painter, *rest, **named):
            chosen.append(painter)
            return real(win, sequence, painter, *rest, **named)

        patches = (
            mock.patch.object(curses, "wrapper", lambda inside: inside(window)),
            mock.patch.object(curses, "has_colors", lambda: has_colors),
            mock.patch.object(curses, "COLORS", colors, create=True),
            mock.patch.object(curses, "COLOR_PAIRS", 256, create=True),
            mock.patch.object(curses, "use_default_colors"),
            mock.patch.object(curses, "init_pair"),
            mock.patch.object(curses, "color_pair", lambda number: number),
            mock.patch.object(curses, "curs_set"),
            mock.patch.object(curses, "set_escdelay"),
            mock.patch.object(screen, "drive", drive),
            mock.patch.dict(screen.os.environ, environ or {}, clear=True),
        )
        for each in patches:
            each.start()
            self.addCleanup(each.stop)
        screen.run(sequence_of(workflow()))
        return chosen[0], window

    def test_run_composes_the_scene_with_256_colors_and_utf8(self):
        painter, window = self.run_with("UTF-8")
        self.assertTrue(painter.rich)
        self.assertIn("outfitter", window.line(0))

    def test_run_keeps_the_plain_layout_without_256_colors_utf8_or_with_no_color(self):
        for kwargs in (
            {"encoding": "ascii"},
            {"encoding": "UTF-8", "colors": 8},
            {"encoding": "UTF-8", "environ": {"NO_COLOR": "1"}},
            {"encoding": "UTF-8", "has_colors": False},
        ):
            painter, window = self.run_with(**kwargs)
            self.assertFalse(painter.rich, kwargs)
            self.assertIn("1/1  Workflow", window.line(0), kwargs)


def screen_painter():
    return screen.Painter(mock.Mock(A_NORMAL=0, A_BOLD=1, A_DIM=2, A_REVERSE=4), screen.PLAIN, False, 255)


if __name__ == "__main__":
    unittest.main()
