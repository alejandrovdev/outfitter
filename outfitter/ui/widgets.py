"""The widgets of the terminal interface, as state machines: a key in, a new widget out.

    Choice      one item of a list
    Tristate    a list of steps, each with one of several states that Space cycles through
    Confirm     yes or no, under the lines it is about
    Summary     lines to read, and Enter to go on

A widget is frozen: `press(key)` returns another one. It is finished when `done` is true,
and then `value` is its answer. `rows()` is what to draw, as (text, whether the cursor is
on it); `plain_lines()`, `prompt` and `answer(text)` are the same widget asked with typed
lines instead of keys. Nothing here draws, reads a key or knows what the answers are for.

Keys are named: the constants below, or the character typed.
"""

import dataclasses
import re
from dataclasses import dataclass
from typing import ClassVar, Optional

UP, DOWN, LEFT, RIGHT = "up", "down", "left", "right"
ENTER, ESC, BACKSPACE, CTRL_C, SPACE = "enter", "esc", "backspace", "ctrl-c", " "


def typed(key):
    """Whether a key is a character to write, not a named key."""
    return len(key) == 1 and key.isprintable()


def padded(items):
    """The label of each item padded to the widest, then its note."""
    width = max((len(item.label) for item in items), default=0)
    return [("%-*s  %s" % (width, item.label, item.note)).rstrip() if item.note else item.label for item in items]


@dataclass(frozen=True)
class Item:
    value: str
    label: str
    note: str = ""


@dataclass(frozen=True)
class Choice:
    title: str
    items: tuple
    current: Optional[str] = None  # the value chosen before: marked, and where the cursor starts
    cursor: int = 0
    error: str = ""
    done: bool = False
    value: Optional[str] = None

    takes_text: ClassVar[bool] = False
    hint: ClassVar[str] = "up/down: move   enter: choose   esc: back   q: quit"

    @classmethod
    def of(cls, title, items, current=None):
        values = [item.value for item in items]
        return cls(title, tuple(items), current, values.index(current) if current in values else 0)

    def labels(self):
        return [
            text + ("  [current]" if item.value == self.current else "") for item, text in zip(self.items, padded(self.items))
        ]

    def rows(self):
        return [(text, index == self.cursor) for index, text in enumerate(self.labels())]

    def chosen(self, index):
        return dataclasses.replace(self, cursor=index, done=True, value=self.items[index].value, error="")

    def press(self, key):
        if key in (UP, "k"):
            return dataclasses.replace(self, cursor=max(self.cursor - 1, 0), error="")
        if key in (DOWN, "j"):
            return dataclasses.replace(self, cursor=min(self.cursor + 1, len(self.items) - 1), error="")
        if key == ENTER and self.items:
            return self.chosen(self.cursor)
        return self

    def plain_lines(self):
        return ["%d) %s" % (number, text) for number, text in enumerate(self.labels(), 1)]

    @property
    def prompt(self):
        values = [item.value for item in self.items]
        if self.current in values:
            return "Number [%d]: " % (values.index(self.current) + 1)
        return "Number: "

    def answer(self, text):
        text = text.strip()
        values = [item.value for item in self.items]
        if not text and self.current in values:
            return self.chosen(values.index(self.current))
        if text.isdigit() and 1 <= int(text) <= len(self.items):
            return self.chosen(int(text) - 1)
        return dataclasses.replace(self, error="Type the number of one of them, 1 to %d." % len(self.items))


@dataclass(frozen=True)
class Tristate:
    """A checklist where each row has a state out of `order`, and Space moves it to the next
    (the last goes back to the first). A locked row shows `off (<why>)` instead of its state and
    cannot change; its saved state stays in the answer, so showing it off never replaces it."""

    title: str
    items: tuple
    order: tuple
    states: dict  # an item's value: its state
    locked: frozenset = frozenset()  # the values of the rows that cannot change
    why: str = "not installed"
    cursor: int = 0
    error: str = ""
    done: bool = False
    value: Optional[dict] = None

    takes_text: ClassVar[bool] = False
    hint: ClassVar[str] = "up/down: move   space: automatic > ask > off   enter: accept   esc: back   q: quit"
    prompt: ClassVar[str] = "Numbers to change, or Enter to accept: "

    @classmethod
    def of(cls, title, items, order, states, locked=(), why="not installed"):
        return cls(title, tuple(items), tuple(order), dict(states), frozenset(locked), why)

    def shown(self, item):
        if item.value in self.locked:
            return "off (%s)" % self.why
        return self.states[item.value]

    def labels(self):
        width = max((len(item.label) for item in self.items), default=0)
        state = max((len(self.shown(item)) for item in self.items), default=0)
        return [
            ("%-*s  %-*s  %s" % (width, item.label, state, self.shown(item), item.note)).rstrip() for item in self.items
        ]

    def rows(self):
        return [(text, index == self.cursor) for index, text in enumerate(self.labels())]

    def cycled(self, index):
        """The widget with the state of one row moved on; one that is locked says so."""
        item = self.items[index]
        if item.value in self.locked:
            return dataclasses.replace(self, error="%s is %s, so it cannot change." % (item.label, self.why))
        now = self.states[item.value]
        following = self.order[(self.order.index(now) + 1) % len(self.order)] if now in self.order else self.order[0]
        return dataclasses.replace(self, states={**self.states, item.value: following}, error="")

    def accepted(self):
        return dataclasses.replace(self, done=True, value=dict(self.states), error="")

    def press(self, key):
        if key in (UP, "k"):
            return dataclasses.replace(self, cursor=max(self.cursor - 1, 0), error="")
        if key in (DOWN, "j"):
            return dataclasses.replace(self, cursor=min(self.cursor + 1, len(self.items) - 1), error="")
        if key == SPACE and self.items:
            return self.cycled(self.cursor)
        if key == ENTER:
            return self.accepted()
        return self

    def plain_lines(self):
        return ["%d) %s" % (number, text) for number, text in enumerate(self.labels(), 1)]

    def answer(self, text):
        words = [word for word in re.split(r"[\s,]+", text.strip()) if word]
        if not words:
            return self.accepted()
        if not all(word.isdigit() and 1 <= int(word) <= len(self.items) for word in words):
            return dataclasses.replace(self, error="Type numbers from 1 to %d, or nothing to accept." % len(self.items))
        widget = self
        for word in words:
            widget = widget.cycled(int(word) - 1)
        return widget


@dataclass(frozen=True)
class Confirm:
    title: str
    body: tuple = ()
    question: str = "Go ahead?"
    error: str = ""
    done: bool = False
    value: Optional[bool] = None

    takes_text: ClassVar[bool] = False
    hint: ClassVar[str] = "y: yes   n: no   esc: back   q: quit"

    def rows(self):
        return [(line, False) for line in self.body] + [("", False), (self.question + " (y/n)", True)]

    def answered(self, yes):
        return dataclasses.replace(self, done=True, value=yes, error="")

    def press(self, key):
        if key in ("y", "Y"):
            return self.answered(True)
        if key in ("n", "N"):
            return self.answered(False)
        if key == ENTER:
            return dataclasses.replace(self, error="Press y for yes or n for no.")
        return self

    def plain_lines(self):
        return list(self.body)

    @property
    def prompt(self):
        return self.question + " (y/n): "

    def answer(self, text):
        text = text.strip().lower()
        if text in ("y", "yes"):
            return self.answered(True)
        if text in ("n", "no"):
            return self.answered(False)
        return dataclasses.replace(self, error="Type y for yes or n for no.")


@dataclass(frozen=True)
class Summary:
    title: str
    body: tuple = ()
    error: str = ""
    done: bool = False
    value: Optional[bool] = None

    takes_text: ClassVar[bool] = False
    hint: ClassVar[str] = "enter: continue   esc: back   q: quit"
    prompt: ClassVar[str] = "Press Enter to continue: "

    def rows(self):
        return [(line, False) for line in self.body]

    def press(self, key):
        return dataclasses.replace(self, done=True, value=True) if key == ENTER else self

    def plain_lines(self):
        return list(self.body)

    def answer(self, text):
        return dataclasses.replace(self, done=True, value=True)
