# outfitter commands

Part of [outfitter](../README.md). Every command with its options and exit codes, taken from
`outfitter <command> --help`.

Exit codes follow one rule across commands: `0` the command did what it says, `1` it could
not (a refusal, a missing install, a failed check), `2` the command line is wrong. Commands
that run another program say where they differ.

`outfitter --version` prints the version. `--help` works on every command and subcommand.

## Installing

### install

```text
outfitter install [--scope {global,workspace}] [--cwd FOLDER] [--dry-run] [--yes]
                  [--workflow STEP=STATE]...
```

| Option | Meaning |
| --- | --- |
| `--scope global` | Default. outfitter's skill and state. |
| `--scope workspace` | One project: its browser server, rules, hook and links. |
| `--cwd FOLDER` | The project folder for `--scope workspace` (default: the current folder). A worktree resolves to its main checkout. |
| `--dry-run` | Show what would change and change nothing. |
| `--yes` | Do not ask: take every starting value and confirm. |
| `--workflow STEP=STATE` | Answer the workflow screen: a step (`worktree`, `commit`, `pull-request`, `merge`, `cleanup`, `signalbox`, `porchlight`, `runners`) and its state (`automatic`, `ask`, `off`). Repeat it for each step; a step not named keeps its starting state. |

The global install writes the skill to `~/.claude/skills/outfitter/` and the state folder
(see [Configuration](configuration.md#files-outfitter-writes)). It also sets the workflow.

On a terminal both installs ask through screens, and change nothing until the last one is
confirmed:

| Install | Screens |
| --- | --- |
| global | the prerequisites (the doctor's checks), the workflow, a confirmation |
| project | the plan (what the project gets), the workflow for this project, a confirmation |

The workflow screen lists the eight steps, each automatic to start; Space cycles the step under
the cursor through automatic, ask and off. A step of signalbox or porchlight shows
`off (not installed)` and cannot change while that program is missing. Keys: up and down move,
Enter accepts, Esc, Left or `<` goes back, `q` or Ctrl-C quits with `Nothing was changed.`

On a terminal of at least 112 by 32 with 256 colours and a UTF-8 locale, the screens show the
backpack with its headlamp, the steps and the name; at 80 by 24 they leave the art out; a
smaller terminal gets a plain layout. `NO_COLOR` turns the colours off.

Each screen can be answered with a flag instead: `--workflow` answers the workflow screen and
`--yes` takes every starting value and confirms. Where the terminal cannot draw (curses does
not start), the same screens are asked as numbered questions; when the input ends before a
screen is answered, the command stops with `nothing answered "<screen>": give <flag>`. Without
a terminal the install needs `--yes` (`no terminal to confirm: give --yes`). With `--yes` the
global install writes the defaults when none are saved. `--dry-run` shows the plan without
asking.

The project install adds, in the project's main checkout:

- the `outfitter-browser` server in Claude Code's local scope (not committed);
- deny rules for `.env` files and key files, ask rules for the actions that always stop, and
  the session-start hook, in `.claude/settings.local.json`;
- the line `.claude/settings.local.json` in `.git/info/exclude`;
- when the project has a `TECH_STACK.md`, a pointer block to it in `AGENTS.md`, else
  `CLAUDE.md`, else a new `AGENTS.md`;
- when the signalbox or porchlight step is automatic and that program is installed, the
  project's link, made with that program's own `init <folder> --yes`. signalbox links git
  repositories only: in a folder that is not one (a folder that holds several repositories)
  the install says `skipped  link in signalbox` with the reason, and the doctor shows
  `signalbox-link` as information instead of a failure.

Exit 0 when it installed or nothing changed; 1 when a file was preserved because it is not
the one outfitter wrote, when you decline the confirmation or quit the screens, or on any other
refusal; 2 when there is no terminal and no `--yes`, when the input ends before a screen is
answered, or when a `--workflow` flag is not a known step and state.

### sync

```text
outfitter sync [--scope {global,workspace}] [--cwd FOLDER] [--dry-run] [--yes]
```

Refreshes the installed files after `brew upgrade`. With `--scope workspace` it is the same
as running the project install again. It refuses when outfitter is not installed
(`outfitter is not installed: run outfitter install`). Options and exit codes as `install`.

### uninstall

```text
outfitter uninstall [--scope {global,workspace}] [--cwd FOLDER] [--purge] [--dry-run] [--yes]
```

Removes only what the ledger says outfitter added, and only when the file still matches what
outfitter wrote; anything else is reported as preserved (exit 1).

| Option | Meaning |
| --- | --- |
| `--purge` | Also delete outfitter's state folder, including the browser profile. Global scope only (with `--scope workspace` it exits 2). It refuses to touch a folder that lacks the `.outfitter` marker, and refuses while the ledger lists equipped projects, naming them and the command that takes each back. |

`--purge` does not remove Keychain items that `outfitter secret` stored.

## Checking

### doctor

```text
outfitter doctor [--scope {global,workspace}] [--cwd FOLDER] [--json]
```

Changes no file and starts no server. For each failed check it prints the command that fixes
it. Exit 1 when a check fails; 2 when `--cwd` is not a folder.

`--json` prints a list of `{"check", "status", "detail", "fix"}` objects; `status` is `ok`,
`fail` or `info`.

- Global: the state and ledger, the installed files against the ledger, the installed version
  against the command's (the fix is `outfitter sync`), `claude` at 2.1.211 or later, Chrome,
  `npx` and Node 20 or later, `security` and `osascript`, the DevTools port free or ours, a
  stale `browser.json`, leftover download folders, and (information) other Playwright servers
  with the prefix outfitter's tools carry.
- Workspace: the project, the server, each deny and ask rule, the session-start hook, the
  exclude line, the stack record, the project's `scripts/doctor`, the workflow and the
  signalbox and porchlight links.

## Workflow

```text
outfitter workflow show  [--scope {global,workspace}] [--cwd FOLDER] [--json]
outfitter workflow set   <step> <state> [--scope {global,workspace}] [--cwd FOLDER]
outfitter workflow reset [--scope {global,workspace}] [--cwd FOLDER]
```

Steps: `worktree`, `commit`, `pull-request`, `merge`, `cleanup`, `signalbox`, `porchlight`,
`runners`.
States: `automatic`, `ask`, `off`. Every step is automatic until you change it.

- `--scope global` (default) sets the defaults; `--scope workspace` overrides them for one
  project.
- `show` prints each step's effective state. A program that is not installed (`signalbox`,
  `porchlight`) is shown as not installed and treated as off. `--json` prints
  `{"scope", "root", "steps": {step: {"state", "configured", "installed"}}}`.
- `reset` brings every default back to automatic (global) or drops the project's overrides
  (workspace).

## Actions

```text
outfitter actions status [--json] [--included DOLLARS]
outfitter actions apply  [--threshold PERCENT] [--included DOLLARS] [--dry-run]
```

Workflows skip every job while a repository's variable `RUNNERS` is `off`, and a skipped job
counts as passed, so merges rely on the local checks. These commands read GitHub Actions
usage through `gh` and set that variable. They need `gh` signed in with the `user` scope
(`gh auth refresh -h github.com -s user`); without them they exit 1 and name the fix.

- `status` prints this month's usage (UTC) of the signed-in account: the percentage of the
  included compute, the gross amount of the private repositories against it, and one line per
  repository with its visibility and gross amount. The included compute is in dollars and
  comes from the plan (free 12, pro 18); any other plan needs `--included`. Only private
  repositories count, since standard runners are free in public ones; a repository counts by
  its visibility today, and one that no longer exists counts. `--json` prints `{"login",
  "plan", "included", "private_gross", "percent", "threshold", "repositories": [{"name",
  "private", "gross"}], "runners_off"}`, where `runners_off` is what outfitter turned off.
- `apply` at or above the threshold (default 95) sets `RUNNERS=off` on each private
  repository the account owns among the equipped projects (read from each project's GitHub
  `origin`) and records it in `actions.json`. Below it, a new month, it sets `RUNNERS=on`
  again, only on the repositories it recorded; one turned off by hand stays off. It prints
  each change and what it left alone and why (public, another account's, no GitHub remote,
  already off). `--dry-run` changes nothing. Exit 1 when a change was refused.

The session-start hook never waits on GitHub: for the `runners` workflow step it shows the
last known figure and starts `outfitter actions refresh --state automatic|ask` in the
background (a command the hook uses; you do not call it) when that figure is over six hours
old. See [Hooks](how-it-works.md#hooks).

## Browser

```text
outfitter browser start [--owner OWNER]
outfitter browser stop  [--owner OWNER]
outfitter browser status
```

Runs outfitter's dedicated Chrome: its own profile, with a DevTools port on localhost
(default 9333). Your main Chrome is never used. Only one session uses it at a time.

- `start` launches it and records the owner. It refuses while another owner holds it.
  `--owner` names who is using it; by default the owner is the project the session works in,
  recorded by outfitter, not a name the agent passes.
- `stop` stops it and frees it. With `--owner` it stops only when that is the recorded owner.
- `status` prints whether it runs, its endpoint, profile, owner and start time.

Exit 1 when it cannot start or stop, or the owner does not match.

## Secrets

None of these prints a value: they say only where it went. Each needs the global install.

```text
outfitter secret set      --service S --account A [--env PATH --key KEY]
outfitter secret capture  --service S --account A --selector CSS [--click CSS] [--url TEXT]
                          [--timeout SECONDS] [--env PATH --key KEY]
outfitter secret download --click CSS --to PATH [--url TEXT] [--timeout SECONDS]
outfitter secret export   --service S --account A --env PATH --key KEY
outfitter secret run      --env NAME=<service>/<account> [--env ...] -- <command> [args]
outfitter secret check    <service>/<account> [...]
```

| Command | What it does |
| --- | --- |
| `set` | You type the value in the terminal, twice, never as an argument. Stores it in the Keychain and, with `--env`, in a `.env` at mode 0600 (`--env` needs `--key`). |
| `capture` | Reads the value of an element of a page in the dedicated browser, clicking a reveal first when `--click` is given, and stores it as `set` does. `--url` picks the first page whose URL contains the text (default: the first page); `--timeout` defaults to 10 seconds. |
| `download` | Clicks an element and saves the file the page downloads to `--to` at mode 0600, through a private temporary folder that is deleted afterwards. Refuses a destination that exists, is a symbolic link or sits in a missing or symlinked folder. Not stored in the Keychain. `--timeout` defaults to 60 seconds. |
| `export` | Writes a Keychain item to a `.env` at mode 0600. |
| `run` | Reads each named item from the Keychain at run time and sets it as `NAME` for the command only. No `.env` is written. The command's output and error come back with every value replaced by `********`, also when a value is split across reads. Standard input reaches the command. |
| `check` | Says whether each item exists, without reading it. |

Exit codes: `set`, `capture`, `download`, `export`: 0 stored, 1 failed. `run` returns the
command's exit code, `128` plus the signal number when a signal ended it, and `127` when it
cannot start; a missing item or a malformed name fails before the command starts, naming the
item, never a value. `check`: 0 when every item exists, 1 naming each missing item, 2 for a
malformed item.

Limits of `run`: the command's output is a pipe, not a terminal, and a command can still
write a value where the mask does not see it, such as a file or the network. The Keychain
refuses values with `"`, `\`, a carriage return, a line feed or a NUL byte.

## Probes

```text
outfitter probe run    --name TOOL [--timeout SECONDS] [--cwd FOLDER] -- <command> [args]
outfitter probe record --name TOOL --result {ok,fail} [--note TEXT] [--cwd FOLDER]
outfitter probe list   [--cwd FOLDER] [--json]
```

Records whether a tool works before it is recommended, in `TECH_STACK.probes.json` of the
project. Make only read-only calls: a version, a whoami, a list.

- `run` runs the command with a time limit (default 30 seconds); its input and output pass
  through unchanged. It records the result (`ok`, `fail` or `timeout`), the exit code, the
  duration and the program's base name, never the output or the arguments. It returns the
  command's exit code, `124` on timeout and `127` when it cannot start.
- `record` stores the result of a call only the model can make, such as an MCP tool, with a
  note of at most 120 characters on one line.
- `list` prints each tool with its result and when it was probed. Exit 0.

## Notices

```text
outfitter notify send <text> [--link LABEL=URL ...]
outfitter notify status
```

- `send` shows a macOS notification with the message and up to three links. The answer to
  what it asks comes in the conversation, not through this command. Exit 2 for more than
  three links or a malformed link.
- `status` says that notices go to this Mac and whether `osascript`, which shows them, is
  found.

## hook

```text
outfitter hook <event>
```

What Claude Code runs; you do not call it. The events are `session-start`, `pre-tool-use`,
`session-end` and `notification`. It exits 0 and prints nothing outside an equipped project,
for an unknown event, or on any failure. The one exception is `pre-tool-use`, which exits 2
when another session holds the browser's turn. See [Hooks](how-it-works.md#hooks).

## Uninstall

In this order, because the project and global installs register the installed command:

1. `outfitter uninstall --scope workspace` in every equipped project. It removes the server,
   the rules, the hook, the exclude line, the stack pointer and the links outfitter made, and
   keeps everything else.
2. `outfitter uninstall`, with `--purge` to remove the state folder and the browser profile
   too. Keychain items stay; remove them in Keychain Access if you want them gone.
3. `brew uninstall outfitter` and `brew untap alejandrovdev/outfitter`.

`TECH_STACK.md`, `scripts/` and `.claude/skills/verify/` in a project are your files: they
stay.
