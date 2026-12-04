# Configuration

Part of [outfitter](../README.md). Where outfitter keeps its files, the environment variables
that move them, the workflow settings, and what the project install writes.

outfitter has no configuration file you edit by hand. Behavior is set by commands
(`outfitter workflow set`) and by environment variables. Paths that start with `~` resolve
from `HOME`.

## Environment variables

Every program and folder outfitter touches can be replaced, so a rehearsal never touches your
own files.

| Variable | Meaning | Default |
| --- | --- | --- |
| `OUTFITTER_HOME` | outfitter's state folder | `~/.outfitter` |
| `OUTFITTER_SKILLS_DIR` | The folder of agent skills; the skill goes in `<folder>/outfitter` | `~/.claude/skills` |
| `OUTFITTER_ASSETS_DIR` | The folder holding the skill to install | the packaged skill |
| `OUTFITTER_CLAUDE` | The `claude` executable | `claude` on `PATH` |
| `OUTFITTER_CLAUDE_JSON` | Claude Code's configuration file; the doctor only reads it | `$CLAUDE_CONFIG_DIR/.claude.json` when `CLAUDE_CONFIG_DIR` is set, else `~/.claude.json` |
| `OUTFITTER_CDP_PORT` | The DevTools port of the dedicated browser (1 to 65535; a bad value falls back) | `9333` |
| `OUTFITTER_CHROME` | The Chrome executable the dedicated browser launches | the one in `/Applications` |
| `OUTFITTER_BROWSER_TIMEOUT` | Seconds to wait for the browser to start or stop | `15` |
| `OUTFITTER_SECURITY` | The macOS `security` executable (the Keychain) | `/usr/bin/security` |
| `OUTFITTER_OSASCRIPT` | The `osascript` executable (notices) | `/usr/bin/osascript` |
| `OUTFITTER_NPX` | The `npx` executable | `npx` on `PATH` |
| `OUTFITTER_NODE` | The `node` executable | `node` on `PATH` |
| `OUTFITTER_SIGNALBOX` | The `signalbox` executable | `signalbox` on `PATH` |
| `OUTFITTER_PORCHLIGHT` | The `porchlight` executable | `porchlight` on `PATH` |
| `OUTFITTER_GH` | The GitHub CLI `gh` (Actions usage and the `RUNNERS` variable) | `gh` on `PATH` |
| `OUTFITTER_ACTIONS_TIMEOUT` | Seconds the background refresh of Actions usage may take | `8` |
| `OUTFITTER_COMMAND` | The command the session-start hook runs | `outfitter` on `PATH`, else this installation |
| `OUTFITTER_HOOK_TIMEOUT` | Seconds the hook waits for the project's doctor | `10` |
| `OUTFITTER_TOOL_TIMEOUT` | Seconds a call to signalbox or porchlight may take | `120` |

## Files outfitter writes

### In the state folder (`~/.outfitter`)

| File | Contents |
| --- | --- |
| `.outfitter` | A marker. `--purge` refuses a folder without it. |
| `state.json` | The ledger: the installed version and the SHA-256 of every file the global install wrote. |
| `backups/` | The previous version of a file before outfitter replaced it. Old ones are pruned. |
| `workspaces.json` | The ledger of equipped projects, keyed by main checkout: what was added to each (the server, rules, hook, exclude line, stack block with its hash, links). |
| `workflow.json` | The workflow settings (below). |
| `actions.json` | The `runners` step's record (below): the repositories whose `RUNNERS` outfitter turned off, and the last check of Actions usage. |
| `chrome-profile/` | The dedicated browser's profile: where you sign in. |
| `browser.json` | Mode 0600. The running browser: pid, port, profile, owner, start time. |
| `browser-output/` | Screenshots and snapshots the browser server writes when it chooses the name (the project install passes `--output-dir`). A file the agent names with `filename` goes to the server's working folder instead. |
| `logs/` | `chrome.log`. |

The global install also writes the skill to `~/.claude/skills/outfitter/`: `SKILL.md` and
`templates/` (the stack record, and the project doctor, bootstrap and verify skill).

### In a project

`outfitter install --scope workspace` writes only in the project's main checkout, and records
each item in `workspaces.json`:

| Where | Contents |
| --- | --- |
| Claude Code's local scope | The server `outfitter-browser`: `npx @playwright/mcp@0.0.86` attached with `--cdp-endpoint` to the dedicated Chrome, with `--output-dir` in the state folder. Not committed. |
| `.claude/settings.local.json` | `permissions.deny`: `Read(./.env)`, `Read(./.env.*)`, `Read(./**/*.p8)`, `Read(./**/*.pem)`. `permissions.ask`: `Bash(gh release create:*)`, `Bash(gh repo delete:*)`, `Bash(gh repo edit:*)`, `Bash(git push --force:*)`, `Bash(git push -f:*)`, `Bash(npm publish:*)`. The hooks outfitter registers (see [Hooks](how-it-works.md#hooks)). Every other key and hook is kept. |
| `.git/info/exclude` | The line `.claude/settings.local.json`. |
| `AGENTS.md`, else `CLAUDE.md`, else a new `AGENTS.md` | Only when the project has a `TECH_STACK.md`: a block between `<!-- outfitter:stack -->` and `<!-- /outfitter:stack -->` that says the stack is recorded there and to ask before adding a dependency it does not list. |
| signalbox, porchlight | When that step is automatic and the program is installed, the project's link, made with its own `init`. |

What the skill writes later, by your decision: `TECH_STACK.md` and `TECH_STACK.probes.json`
at the root, `scripts/doctor`, `scripts/bootstrap`, `.claude/skills/verify/SKILL.md`, and
entries in `.worktreeinclude`. These are the project's files; outfitter does not ledger or
remove them.

## Workflow settings

`workflow.json` lives in the state folder, never in the project, so a collaborator's sessions
are not bound by your choices:

```json
{"defaults": {"commit": "ask"}, "projects": {"/path/to/main-checkout": {"merge": "off"}}}
```

| Step | Meaning |
| --- | --- |
| `worktree` | A worktree per task |
| `commit` | Commit the work |
| `pull-request` | Push and open a pull request |
| `merge` | Merge it once its checks pass |
| `cleanup` | Remove merged worktrees and branches, bring `main` up to date |
| `signalbox` | Link the project in signalbox when it is installed |
| `porchlight` | Link the project in porchlight when it is installed |
| `runners` | Skip the GitHub Actions runners at 95% of the plan's included usage, so merges rely on the local checks |

States: `automatic` (the default of every step), `ask`, `off`. A step missing from the file
is automatic. A project's entry overrides the defaults. A program that is not installed is
off whatever the file says. With signalbox automatic, the session line says merges go through
`signalbox merge <number>` and cleanup through `signalbox sweep`.

Change them with `outfitter workflow set`, see them with `outfitter workflow show`.

### `actions.json`

Kept by `outfitter actions apply` and the session-start check of the `runners` step, in the
state folder:

```json
{"checked": "2026-12-04T10:00:00Z", "last": {"percent": 96.0, "included": 12},
 "runners_off": {"owner/name": {"at": "2026-12-04T10:00:00Z", "percent": 96.0}}}
```

`runners_off` is what outfitter turned off, with the time and the percentage; only those
repositories are turned back on, below the threshold. `checked` and `last` are the time and
result of the last check. The session-start hook shows them and, when they are more than six
hours old, starts a background refresh; `actions.json.lock` makes sure only one runs. A file that is
not valid is left untouched.
