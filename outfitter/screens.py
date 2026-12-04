"""The screens `outfitter install` asks, each one a widget for one answer, built from what the
command found and the answers so far. Nothing is decided here: `answers` says what they mean.

    global install     prerequisites, workflow, confirm
    project install    plan, workflow, confirm
"""

from . import answers, doctor, workflow
from .ui import DONE, Missing, Screen, Sequence
from .ui.widgets import Confirm, Item, Summary, Tristate

WORKFLOW_TITLE = "Workflow: what the agent does by itself"
YES = "--yes"


class Usage(Exception):
    """Something the command line must give instead: the message names the flag."""


def prerequisites(checks):
    """The global checks, as the doctor prints them; Enter goes on."""
    body = tuple(doctor.render(checks, False).splitlines())
    return Screen(answers.PREREQUISITES, YES, lambda given: Summary("Prerequisites", body))


def plan(lines):
    """What the project gets, from the plan the install would follow; Enter goes on."""
    return Screen(answers.PLAN, YES, lambda given: Summary("Plan", tuple(lines)))


def workflow_screen(title, start, installed):
    """Each step with its state, from `start`. `installed` says which programs are there: a
    step of one that is not shows `off (not installed)` and cannot change."""
    items = tuple(Item(step, step, workflow.MEANING[step]) for step in workflow.STEPS)
    locked = {step for step, there in installed.items() if not there}
    return Screen(
        answers.WORKFLOW,
        "--workflow",
        lambda given: Tristate.of(title, items, workflow.STATES, given.get(answers.WORKFLOW) or start, locked),
    )


def confirm(question, lines, start):
    """Whether to go ahead, under what will be done and which settings changed."""

    def shown(given):
        changes = answers.describe_changes(start, given.get(answers.WORKFLOW) or start)
        body = list(lines)
        if changes:
            body += ["", "Workflow settings that change:"] + ["  " + line for line in changes]
        return Confirm("Summary", tuple(body), question)

    return Screen(answers.CONFIRM, YES, shown)


def global_screens(checks, lines, start, installed):
    return (prerequisites(checks), workflow_screen(WORKFLOW_TITLE, start, installed), confirm("Install outfitter?", lines, start))


def project_screens(lines, start, installed, root):
    return (plan(lines), workflow_screen(WORKFLOW_TITLE, start, installed), confirm("Equip this project?", [f"Project: {root}"] + list(lines), start))


def asked(asker, steps, start, flags, yes):
    """Ask the screens no flag answered: the answers, or None when the person quit or said
    no. `--workflow` answers the workflow screen; `--yes` takes every starting value and
    confirms."""
    given = set()
    known = {answers.WORKFLOW: answers.chosen(start, flags)}
    if flags:
        given.add(answers.WORKFLOW)
    if yes:
        given |= {answers.PREREQUISITES, answers.PLAN, answers.WORKFLOW, answers.CONFIRM}
        known[answers.CONFIRM] = True
    sequence = Sequence.start(steps, known, given)
    try:
        sequence = asker.ask(sequence)
    except Missing as missing:
        raise Usage(str(missing))
    return sequence.answers if sequence.state == DONE else None
