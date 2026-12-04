"""What the install screens' answers mean: the keys they are given under, the `--workflow`
flags, and the settings the answers make. Nothing here asks, prints or writes."""

from . import workflow

PREREQUISITES, PLAN, WORKFLOW, CONFIRM = "prerequisites", "plan", "workflow", "confirm"


class WorkflowFlagError(ValueError):
    """A `--workflow` flag that is not `<step>=<state>` of a known step and state."""


def parse_workflow(values):
    """{step: state} from the `--workflow <step>=<state>` flags, the last one for a step
    winning; None when there are none."""
    if not values:
        return None
    found = {}
    for value in values:
        step, equals, state = value.partition("=")
        if not equals or not step or not state:
            raise WorkflowFlagError(f"--workflow takes <step>=<state>, not {value!r}")
        if step not in workflow.STEPS:
            raise WorkflowFlagError(f"--workflow: unknown step {step!r}: use one of {', '.join(workflow.STEPS)}")
        if state not in workflow.STATES:
            raise WorkflowFlagError(f"--workflow: unknown state {state!r}: use one of {', '.join(workflow.STATES)}")
        found[step] = state
    return found


def chosen(start, flags):
    """The settings once the flags are applied to the starting ones."""
    return {**start, **(flags or {})}


def overrides(start, final):
    """The steps whose state is not the starting one: what a project overrides."""
    return {step: state for step, state in final.items() if start.get(step) != state}


def describe_changes(start, final):
    """One line for each step that moved away from its starting state."""
    return [f"{step}: {start[step]} -> {state}" for step, state in overrides(start, final).items() if step in start]
