# How outfitter works

Part of [outfitter](../README.md). The flow of the skill, the dedicated browser and its turn,
hand-offs, keys, hooks, the ledger and the workflow settings.

outfitter is two parts. The **skill** (`~/.claude/skills/outfitter/SKILL.md`) holds the flow:
what to study, when to ask, when to stop. The **command** (`outfitter`) holds the tools: it
installs, checks, runs the browser, moves keys and shows notices. Neither runs a service:
each command and each hook does its work and ends.

![From brew install to equipping a project](images/overview.png)

## What gets installed

![What the global and project installs add, beside signalbox and porchlight](images/install.png)

The global install adds the skill and the state folder. The project install adds, in one
project, the browser server, the deny and ask rules, the session-start hook and the links.
signalbox, porchlight and your own settings are left as they are. `outfitter doctor` checks
both and `outfitter uninstall` takes back only what the ledger recorded; see
[The ledger and ownership](#the-ledger-and-ownership).

## What the skill does

The skill follows these steps in order.

1. **Check the project.** `outfitter doctor --scope workspace --json` first. It does not
   decide by itself whether the project is equipped or stale: the report says so. When the
   project is not equipped or the install is stale, it runs the fix the report prints and
   tells you once. For any other failed check it shows it and asks before running the fix,
   because some fixes delete files or install software. It also reads
   `outfitter workflow show --scope workspace --json` and follows it.
2. **Study the project, then wait.** What the project is trying to do and what it needs; for
   each need, the candidate services with costs, features, limits and alternatives, and what
   an agent can automate for each. It uses primary sources and reads documentation as
   `llms.txt` or `.md` pages first. Where the harness has subagents, the study goes to one and
   only the table stays in the conversation. It shows the table and stops. No tool is used
   before you decide the stack.
3. **Record the stack.** After your decision it writes `TECH_STACK.md` from the template: the
   purpose, the chosen technologies with versions and reasons, the discarded ones with the
   reason, and the rule to ask before adding a dependency the file does not list. Then it runs
   the doctor again and its fix, which links the record in the project's agent instructions.
4. **Find the tools, in this order.** MCP servers, skills, CLIs and APIs first; the browser
   only when none covers the step; the computer (Claude Code's built-in computer use) only
   when there is no web path. What lives inside an account (projects, keys, service accounts,
   products) is the agent's work, through MCP, CLI or API first.
5. **Ask before each browser or computer step.** It asks whether you do it or it does, and
   says which surface it would use: browser, computer or both. It never acts without the
   answer.
6. **Prove each tool.** One read-only call per MCP server, CLI or API found: a version, a
   whoami, a list. Never something that creates, changes or spends. A command runs through
   `outfitter probe run`; an MCP tool is called by the model and recorded with
   `outfitter probe record`. Only the result is kept, so the record can be committed with
   `TECH_STACK.md`. A tool whose probe is not `ok` is not recommended.
7. **Doctor, bootstrap and verification skill.** It adapts three templates to the stack and
   writes them in the project: `scripts/doctor`, `scripts/bootstrap` and
   `.claude/skills/verify/SKILL.md` (the verification steps are launch, doctor, drive,
   evidence and cleanup). The doctor changes no file, never reads a `.env`, and checks a
   required key by name with `outfitter secret check`. The bootstrap makes a fresh worktree
   ready; the ignored files it needs are listed in `.worktreeinclude`. The project install
   registers the hook that runs the doctor at the start of each session.
   When the project has CI on GitHub Actions, its tests run on Linux by default; a step
   that needs a Mac runs on macOS without blocking a merge, and the repository variable
   `RUNNERS` set to `off` skips every job so the local tests decide.
8. **The browser, the hand-over, the keys.** Described below.
9. **Report.** What was installed, created or configured, and what is still yours.

## The dedicated browser

`outfitter browser start` launches your Chrome with its own `--user-data-dir` and a DevTools
port on localhost (9333). You sign in once in it; the profile keeps the session. Chrome 136
and later ignores the debugging port on the default profile, so no tool can drive your
everyday Chrome over that port, and outfitter never tries: your bank and your mail are not in
this profile.

The project install registers the `outfitter-browser` server, which attaches to that Chrome.
Its tools carry the prefix `mcp__outfitter-browser__`. Other Playwright servers you may have
hold no session and are not used for these steps.

The same endpoint serves outfitter's own code (`secret capture` and `secret download`), so
the agent's browser tools and the key commands share one signed-in session.

### The browser's turn

One session at a time uses the browser. The first browser call of a session takes the
browser's turn, recorded in `browser.json`; a call from another session is refused with the
reason, so that session knows who holds it. `browser start` records the project as the owner
by itself.

The turn is freed when the session ends (`SessionEnd`) or when you run
`outfitter browser stop`. A `Stop` (the end of one answer) does not free it: a hand-off wait
spans turns, and the browser must stay signed in and reserved while the agent waits for you.

The turn is guidance, not a boundary: another program on this Mac can still attach to the
port. See [Security](security.md).

## Hand-offs

![The hand-off](images/handoff.png)

What is yours, the agent never does: account sign-ups, logins, two-factor codes, CAPTCHAs and
identity checks (it never tries to evade them), accepting terms or contracts, payments, and
sensitive data.

To hand over, the agent:

1. runs `outfitter notify send "<what and where>" --link <label>=<url>`, a macOS notice on
   this Mac with up to three links;
2. says in the conversation exactly what you must do;
3. waits for your answer in the session.

You act in the dedicated browser, then answer in the session, from the Mac or from the Claude
app on your phone: the session reaches your phone through Claude Code's Remote Control when
you turn it on. That push is a Claude Code setting; outfitter builds nothing for it. The
agent continues on your go-ahead and stops on a no.

While this session holds the browser's turn, Claude Code's own waits (a permission prompt,
an idle prompt, a request for input) send one notice to this Mac per wait, through a
`Notification` hook. The skill's explicit `notify send` stays for hand-overs.

### Actions that always stop

The agent asks explicitly each time and never proceeds without a yes:

- payments and purchases
- messages to third parties
- deleting data
- credential changes
- granting authorizations (OAuth consents, permission or role changes)
- publishing (making a repository, an app or a page public)

The ones with a recognizable command form are also ask rules in the project's
`.claude/settings.local.json`: `gh release create`, `gh repo delete`, `gh repo edit` (which
covers a visibility change), `git push --force` and `-f`, and `npm publish`. Claude Code
prompts before each, in every permission mode, `bypassPermissions` included. The rest stays
in the skill.

## Keys

![The path of a secret](images/secret-path.png)

Everything the agent reads on a page ends up in the conversation, so keys must not be read
there. The skill uses, in this order:

1. The service's own CLI, when it writes the key itself.
2. `outfitter secret capture` for a value shown on a page: outfitter clicks the reveal and
   reads the value through the DevTools port. The agent never clicks a "reveal" through the
   browser tools.
3. `outfitter secret download` for a key file, saved outside the repository at mode 0600.
4. `outfitter secret set` when you type the value.

The Keychain holds one item per service and account, written through `/usr/bin/security`
with the value on standard input, so it never appears in a process's arguments. To give a
command its keys the skill uses `outfitter secret run`, which reads the items at run time,
puts them only in the command's environment, and masks them in its output. `secret export`
to a `.env` at mode 0600 is for tools that must read a file.

## Hooks

The project install registers entries in `.claude/settings.local.json` of the main checkout
(it reaches git worktrees on Claude Code 2.1.211 and later). Each runs the one entry point
`outfitter hook <event>` or a command of it, with a `timeout`. A hook that finds no equipped
project, an unknown event, or any error prints nothing and exits 0: it never blocks a
session, except the browser's turn, which refuses a second session's call.

| Claude Code event | What it does |
| --- | --- |
| `SessionStart` | Prints one line, `Workflow: worktree automatic, commit automatic, ...`, then, when the project has an executable `scripts/doctor`, its report under the header `Project doctor report (scripts/doctor):`, at most 2,000 characters, with a 10-second limit. With the `runners` step on, the line also says how much of the plan's Actions usage was spent at the last background check (see [The runners rule](#the-runners-rule)). It is context for the session, not a gate. |
| `PreToolUse` on `mcp__outfitter-browser__.*` | The first call of a session takes the browser's turn; a call from another session is refused (exit 2) with the reason. |
| `Notification` | While this session holds the turn, one notice on this Mac per wait. |
| `SessionEnd` | Frees the browser's turn. |

## The ledger and ownership

outfitter removes only what it added. Each install records, in `state.json` (global) and
`workspaces.json` (projects), a SHA-256 of every file it wrote and a note of every entry it
added to a shared file. A file is replaced or removed only when its bytes still match; a file
you edited is preserved and reported. Before replacing a file it keeps a copy in `backups/`.
Settings files keep every key and hook of yours, and a hook, rule or marker that looks like
outfitter's but is not recorded is left alone. The pointer block in `AGENTS.md` or
`CLAUDE.md` is recorded with its hash and the padding it added, so an uninstall restores the
original bytes.

Environment variables move every path, so a rehearsal in a scratch folder never touches your
own files; see [Configuration](configuration.md#environment-variables).

## The workflow settings

![The workflow settings](images/workflow.png)

Each step of a project's delivery has one of three states: `automatic` (the default of every
step), `ask`, or `off`. The settings live in `workflow.json` in the state folder, never in
the project. A session learns them two ways: the session-start hook prints them as one line
before the project doctor's report, and the skill runs `outfitter workflow show --scope
workspace --json` in its first step. It does a step itself when it is `automatic`, asks first
when it is `ask`, and skips it when it is `off`.

## The runners rule

Workflows skip every job while a repository's variable `RUNNERS` is `off`, and a skipped job
counts as passed, so a merge then waits on the local checks alone. The `runners` workflow step
turns that variable off on the private repositories of the signed-in account when this
month's Actions usage reaches 95% of the plan's included compute, and back on in a new month,
only where outfitter turned it off. With the step `automatic`, the session-start hook never waits on GitHub: it prints
the last known figure from `actions.json` (or "Actions usage being checked" the first time)
and, when that is more than six hours old, starts `outfitter actions refresh` in the
background, which runs `apply` within a few seconds and remembers the result for the next
session. With `ask` the refresh only reads, and the line tells the agent to ask first. If the
usage cannot be read (no `gh`, no `user` scope, no network) a later line says so. See [Actions](commands.md#actions).

## signalbox and porchlight

[signalbox](https://github.com/alejandrovdev/signalbox) merges pull requests through a lane
and sweeps merged worktrees; [porchlight](https://github.com/alejandrovdev/porchlight) keeps
a Claude Code session ready on your Mac. outfitter never touches their hooks or files. When
the `signalbox` or `porchlight` step is automatic and the program is installed, the project
install links the project with that program's own `init <folder> --yes` and records it; the
project uninstall unlinks only a link outfitter made. With signalbox automatic, the session
line says merges go through `signalbox merge <number>` and cleanup through `signalbox sweep`.

signalbox links git repositories only. A folder that is not one, such as a folder that holds
several repositories, is not linked in signalbox: link each repository inside it on its own.
The install says so in a `skipped` line, the doctor shows `signalbox-link` as information, and
the session line still sends merges and cleanup through signalbox, for the repositories it
links.

The default has a cost: porchlight keeps one ready session per linked project. Turn it off
for a project that does not need one:

```sh
outfitter workflow set porchlight off --scope workspace
```
