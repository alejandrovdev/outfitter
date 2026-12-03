"""Every path outfitter reads or writes, taken from the environment.

OUTFITTER_HOME        outfitter's own state folder (default ~/.outfitter)
OUTFITTER_SKILLS_DIR  the folder of agent skills (default ~/.claude/skills)
OUTFITTER_ASSETS_DIR  the folder holding the skill to install (default: the packaged one)

`~` resolves from HOME.
"""

import os
from dataclasses import dataclass

MARKER = ".outfitter"
STATE_FILE = "state.json"
SKILL_NAME = "outfitter"


@dataclass(frozen=True)
class Paths:
    home: str
    skills: str
    assets: str

    @property
    def skill_dir(self):
        return os.path.join(self.skills, SKILL_NAME)

    @property
    def marker(self):
        return os.path.join(self.home, MARKER)

    @property
    def state(self):
        return os.path.join(self.home, STATE_FILE)

    @property
    def backups(self):
        return os.path.join(self.home, "backups")


def _from_environment(name, default):
    return os.path.abspath(os.path.expanduser(os.environ.get(name) or default))


def from_environment():
    packaged = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "skill")
    return Paths(
        home=_from_environment("OUTFITTER_HOME", "~/.outfitter"),
        skills=_from_environment("OUTFITTER_SKILLS_DIR", "~/.claude/skills"),
        assets=_from_environment("OUTFITTER_ASSETS_DIR", packaged),
    )
