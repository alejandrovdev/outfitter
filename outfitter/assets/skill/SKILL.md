---
name: outfitter
description: Use when equipping a project for an agent: studying what a project needs, choosing and comparing services, setting up accounts and API keys, or doing steps that need the browser or the computer. Finds the tools that let the agent work almost on its own and hands the person only what must be theirs.
---

# outfitter

Equip a project so an agent can do the work almost on its own. Follow the steps in order.

## 1. Check the project first

Run `outfitter doctor --scope workspace --json` in the project, before anything else. Do not
decide yourself whether the project is equipped or the install is stale: the report says so.
When it says the project is not equipped or the install is stale, run the fix command it
prints (that is how the project install and `outfitter sync` happen), and tell the person
once, in one line. For any other failed check, show it to the person and ask before running
the command the report prints: some fixes delete files or install software.

Also run `outfitter workflow show --scope workspace --json` and follow it for the rest of the
work. Each step (`worktree`, `commit`, `pull-request`, `merge`, `cleanup`, `signalbox`,
`porchlight`) has a state: `automatic` means do it yourself without asking, `ask` means ask the
person before you do it, `off` means skip it. A tool shown with `installed: false` is off.

## 2. Study the project, then wait

- Work out what the project is trying to do and what it needs.
- For each need, find the candidate services: costs, features, limits, alternatives, and
  what an agent can automate for each (MCP, CLI, API).
- Use primary sources. Read documentation as `llms.txt` or `.md` pages first.
- Where the harness has subagents, delegate this study to one and keep only the resulting
  comparison table in the conversation.
- Show the table, then stop and wait for the person's decision on the stack. Use no tool
  before it.

## 3. Record the stack

Once the person has decided the stack, write `TECH_STACK.md` in the project root from
`templates/TECH_STACK.md` (next to this file): the purpose in one line, the chosen
technologies with their versions and why, the discarded ones with the reason. Then run
`outfitter doctor --scope workspace --json` again and run its equip fix: it links the record
in the project's agent instructions.

## 4. Find the tools, in this order

MCP servers, skills, CLIs and APIs first; the browser only when none covers the step; the
computer (Claude Code's built-in computer use) only when there is no web path.

What lives inside an account (projects, keys, service accounts, products) is the agent's
work, through MCP, CLI or API first.

## 5. Ask before each browser or computer step

Before each step that needs the browser or the computer, ask whether the person does it or
you do, and say which surface you would use: browser, computer or both. Never act on it
without the answer.

## 6. Prove each tool

For each MCP server, CLI or API found, after the ask of step 5 when the call touches an
account, make one read-only call: a version, a whoami, a list. Nothing that creates, changes
or spends. Run a command through `outfitter probe run --name <tool> -- <command>`; for an MCP
tool, call it and then run `outfitter probe record --name <tool> --result ok|fail`. Only the
result is kept, never the output, so the file can be committed with `TECH_STACK.md`. Check
`outfitter probe list`: never recommend a tool whose probe is not `ok`.

## 7. Doctor, bootstrap and verification skill for the project

After the tools are proven, adapt the three templates (next to this file) to the chosen stack
and write them into the project: `templates/project/doctor` as `scripts/doctor` and
`templates/project/bootstrap` as `scripts/bootstrap`, both made executable, and
`templates/project/verify-SKILL.md` as `.claude/skills/verify/SKILL.md`. Fill every `ADAPT` comment; delete the checks the stack
does not need. The doctor never reads a `.env`: it checks a required key by name with
`outfitter secret check <service>/<account>`. List in `.worktreeinclude` the ignored files a
fresh worktree needs (for example `.env`). Then run `outfitter doctor --scope workspace --json`
again and its equip fix; the project install registers the session-start hook that runs
`scripts/doctor`.

When the project runs CI on GitHub Actions, its tests run on `ubuntu-latest` by default, even
when the project is developed on a Mac: Linux runners start at once and cost a fraction of
macOS minutes. A step that needs a Mac (a Homebrew install, an Xcode build) runs on
`macos-latest` on a schedule or as a check that is not required, so it never blocks a merge.
Tests that exercise macOS-only behaviour skip on Linux with a stated reason. Every job carries
`if: vars.RUNNERS != 'off'`: with the repository variable `RUNNERS` set to `off`, the jobs are
skipped (a skipped job counts as passed) and the tests run locally decide.

## 8. The browser

- Use only the dedicated profile: `outfitter browser start --owner <the project>`. Its tools
  carry the prefix `mcp__outfitter-browser__`.
- Other Playwright servers the person may have hold no session. Do not use them for these
  steps.
- Never pass `filename` to its screenshot or snapshot tools: it writes into the project.
- Never click a page's "reveal" through the browser tools: a revealed key would enter the
  conversation. Use the key commands in step 10.
- When the browser steps are done, free it: `outfitter browser stop --owner <the project>`.

## 9. What is the person's

Hand these over, never do them: account sign-ups, logins, two-factor codes, CAPTCHAs and
identity checks (never try to evade them), accepting terms or contracts, payments, sensitive
data.

Hand over with `outfitter notify send "<what and where>" --link <label>=<url>`, say in
the conversation exactly what the person must do, and wait for their answer in the session
(it reaches the session from their phone through Claude Code's Remote Control when that is
on). Continue on their go-ahead; stop on a no.

### Actions that always stop

Ask explicitly each time and never proceed without a yes:

- payments and purchases
- messages to third parties
- deleting data
- credential changes
- granting authorizations (OAuth consents, permission or role changes)
- publishing (making a repository, an app or a page public)

## 10. Keys never go through the conversation

In this order:

1. The service's own CLI, when it writes the key itself.
2. `outfitter secret capture` for a value shown on a page.
3. `outfitter secret download` for a key file; save it outside the repository.
4. `outfitter secret set` when the person types the value.

To give a command its keys, use `outfitter secret run` first. Use `outfitter secret export`
to a `.env` only when a tool must read a file.

## 11. Report

At the end, say what changed: what was installed, created or configured, and what is still
the person's.
