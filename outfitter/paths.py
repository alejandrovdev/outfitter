"""Every path outfitter reads or writes, taken from the environment.

OUTFITTER_HOME        outfitter's own state folder (default ~/.outfitter)
OUTFITTER_SKILLS_DIR  the folder of agent skills (default ~/.claude/skills)
OUTFITTER_ASSETS_DIR  the folder holding the skill to install (default: the packaged one)
OUTFITTER_CLAUDE      the claude executable (default: `claude` on PATH)
OUTFITTER_CDP_PORT    the port of the dedicated browser's DevTools endpoint (default 9333)
OUTFITTER_CHROME      the Chrome executable the dedicated browser launches (default: the one in /Applications)
OUTFITTER_SECURITY    the macOS `security` executable (default /usr/bin/security)
OUTFITTER_OSASCRIPT   the `osascript` executable (default /usr/bin/osascript)
OUTFITTER_NPX         the `npx` executable (default: `npx` on PATH)
OUTFITTER_NODE        the `node` executable (default: `node` on PATH)
OUTFITTER_SIGNALBOX   the `signalbox` executable (default: `signalbox` on PATH)
OUTFITTER_PORCHLIGHT  the `porchlight` executable (default: `porchlight` on PATH)
OUTFITTER_GH          the GitHub CLI `gh` (default: `gh` on PATH)
OUTFITTER_ACTIONS_TIMEOUT  seconds the background refresh of GitHub Actions usage may take (default 8)
OUTFITTER_CLAUDE_JSON Claude Code's configuration file (default ~/.claude.json); doctor only reads it
OUTFITTER_BROWSER_TIMEOUT  seconds to wait for the browser to start or stop (default 15)

`~` resolves from HOME.
"""

import os
from dataclasses import dataclass

MARKER = ".outfitter"
STATE_FILE = "state.json"
WORKSPACES_FILE = "workspaces.json"
DEFAULT_CDP_PORT = 9333
SKILL_NAME = "outfitter"
DEFAULT_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DEFAULT_BROWSER_TIMEOUT = 15.0
DEFAULT_SECURITY = "/usr/bin/security"
DEFAULT_OSASCRIPT = "/usr/bin/osascript"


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
    def workspaces(self):
        return os.path.join(self.home, WORKSPACES_FILE)

    @property
    def workflow(self):
        return os.path.join(self.home, "workflow.json")

    @property
    def actions(self):
        return os.path.join(self.home, "actions.json")

    @property
    def profile(self):
        return os.path.join(self.home, "chrome-profile")

    @property
    def browser_record(self):
        return os.path.join(self.home, "browser.json")

    @property
    def notify_file(self):
        return os.path.join(self.home, "notify.json")

    @property
    def logs(self):
        return os.path.join(self.home, "logs")

    @property
    def browser_output(self):
        return os.path.join(self.home, "browser-output")

    @property
    def chrome_log(self):
        return os.path.join(self.logs, "chrome.log")

    @property
    def backups(self):
        return os.path.join(self.home, "backups")


def _from_environment(name, default):
    return os.path.abspath(os.path.expanduser(os.environ.get(name) or default))


def claude_command():
    """The name or path of the claude executable."""
    return os.environ.get("OUTFITTER_CLAUDE") or "claude"


def cdp_port():
    """The DevTools port of the dedicated browser; a bad value falls back to the default."""
    text = os.environ.get("OUTFITTER_CDP_PORT", "")
    return int(text) if text.isdigit() and 0 < int(text) < 65536 else DEFAULT_CDP_PORT


def chrome_command():
    """The Chrome executable of the dedicated browser."""
    return os.path.expanduser(os.environ.get("OUTFITTER_CHROME") or DEFAULT_CHROME)


def npx_command():
    """The `npx` executable."""
    return os.environ.get("OUTFITTER_NPX") or "npx"


def node_command():
    """The `node` executable."""
    return os.environ.get("OUTFITTER_NODE") or "node"


def tool_command(name):
    """The executable of a linked tool (`signalbox` or `porchlight`): its OUTFITTER_ variable, else its name."""
    return os.environ.get(f"OUTFITTER_{name.upper()}") or name


def gh_command():
    """The GitHub CLI executable."""
    return os.environ.get("OUTFITTER_GH") or "gh"


def claude_json():
    """Claude Code's configuration file (read-only for outfitter).

    OUTFITTER_CLAUDE_JSON wins; otherwise Claude Code's own CLAUDE_CONFIG_DIR, where it
    writes the file when that variable is set; otherwise the home folder."""
    override = os.environ.get("OUTFITTER_CLAUDE_JSON")
    if override:
        return os.path.expanduser(override)
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    if config_dir:
        return os.path.join(os.path.expanduser(config_dir), ".claude.json")
    return os.path.expanduser("~/.claude.json")


def security_command():
    """The `security` executable (the macOS Keychain tool)."""
    return os.environ.get("OUTFITTER_SECURITY") or DEFAULT_SECURITY


def osascript_command():
    """The `osascript` executable."""
    return os.environ.get("OUTFITTER_OSASCRIPT") or DEFAULT_OSASCRIPT


def browser_timeout():
    """Seconds to wait for the browser; a bad value falls back to the default."""
    try:
        value = float(os.environ.get("OUTFITTER_BROWSER_TIMEOUT", ""))
    except ValueError:
        return DEFAULT_BROWSER_TIMEOUT
    return value if value > 0 else DEFAULT_BROWSER_TIMEOUT


def from_environment():
    packaged = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "skill")
    return Paths(
        home=_from_environment("OUTFITTER_HOME", "~/.outfitter"),
        skills=_from_environment("OUTFITTER_SKILLS_DIR", "~/.claude/skills"),
        assets=_from_environment("OUTFITTER_ASSETS_DIR", packaged),
    )
