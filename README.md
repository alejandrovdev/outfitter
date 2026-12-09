# outfitter

![outfitter: an expedition backpack with a lit headlamp, and the line Pack everything your agent needs](docs/images/banner.png)

Pack everything your agent needs: outfitter equips a project for a Claude Code agent. It
studies what the project needs, compares the candidate services in a table, and once you pick
the stack finds the MCP servers, skills, CLIs and APIs that let the agent do the work almost
on its own. Before a step that needs the browser or the computer it asks first, says which it
will use, and hands you only logins, sensitive data and what must carry your signature.

> **Status: 0.2.1.** While the version is 0.x, a minor release may change
> commands or the files outfitter writes; the [changelog](CHANGELOG.md) says what each release
> brings.

![outfitter install on a terminal: the backpack with its headlamp, the steps, the workflow of eight steps with merge set to ask, and the keys](docs/images/screens.png)

## The problem it solves

An agent asked to set up a service for a project runs into the same walls every time:

| Without outfitter | With outfitter |
| --- | --- |
| The agent picks the first service it knows, with no comparison of costs or alternatives. | It studies the project, shows a comparison table, and stops until you decide the stack. |
| The stack lives in a chat and is gone next session. | `TECH_STACK.md` records what was chosen, what was discarded and why, and the rule to ask before adding a dependency. |
| A tool is recommended without anyone checking that it works. | Each tool gets one read-only call first; a tool whose call failed is not recommended. |
| The agent drives your everyday Chrome, with your bank and your mail. | It uses a Chrome of its own with a dedicated profile, where you sign in once. |
| Two sessions fight over the same browser. | One session at a time holds the browser's turn; the others are told. |
| An API key shown on a page ends up in the conversation. | The key goes from the page to the Keychain or a 0600 file through outfitter's own code, and is never printed. |
| A command needs a key, so it lands in a `.env` anyone can read. | `outfitter secret run` puts it only in that command's environment and masks it in the output. |
| You find out the agent was waiting for you an hour later. | A notice on this Mac, and the question in the session, which reaches your phone through Remote Control. |
| Delivery steps (worktree, commit, pull request, merge, cleanup) are all or nothing. | Each is a setting: automatic by default, ask first, or off. |

## Requirements

- macOS with [Homebrew](https://brew.sh).
- Python: the Homebrew formula installs and uses Homebrew's Python 3.15. outfitter uses only
  the Python standard library.
- Claude Code, installed on its own, version 2.1.211 or later (a project's local settings
  reach its git worktrees from that version).
- Google Chrome, for the dedicated browser.
- Node 20 or later, for the browser server (`npx @playwright/mcp`). The formula does not
  install Node: `outfitter doctor` checks for `npx` and the version.

## Install

```sh
brew install alejandrovdev/outfitter/outfitter
outfitter --version
```

The tap is `alejandrovdev/outfitter`; `brew upgrade outfitter` brings a newer release, and
`brew install --HEAD alejandrovdev/outfitter/outfitter` builds the latest commit of `main`
instead. Installing adds the `outfitter` command and nothing else: no file of Claude Code
is touched until you run `outfitter install`.

## Quick start

1. Install outfitter's skill and state once. With a terminal it asks through screens: the
   prerequisites, the workflow (every step automatic; Space cycles a step through automatic,
   ask and off) and a confirmation. `--yes` accepts the defaults:

   ```sh
   outfitter install
   ```

2. Equip a project. Run it in the project's folder (the main checkout or any worktree). It
   adds the browser server, the deny and ask rules and the session-start hook, and asks
   nothing else:

   ```sh
   cd ~/path/to/project
   outfitter install --scope workspace
   outfitter doctor --scope workspace
   ```

3. Start Claude Code in the project and describe what you want to build. The `outfitter`
   skill takes over:

   1. It runs `outfitter doctor` first, and reads the workflow settings.
   2. It studies the project and shows a comparison table, then waits for your stack decision.
   3. It writes `TECH_STACK.md`, finds the tools (MCP, CLI or API first, then the browser,
      the computer last), and proves each with one read-only call.
   4. It adapts a project doctor, a bootstrap script and a verification skill to the stack.
   5. Before each browser or computer step it asks whether you or it will do it, and says
      which it would use.
   6. It hands you logins, 2FA, CAPTCHAs, terms, payments and sensitive data, with a notice
      on this Mac, and waits for your answer in the session.

## Features

| Feature | What you get | Command |
| --- | --- | --- |
| Global install | The skill and the state folder, with a ledger of every file it owns | `outfitter install`, `sync`, `uninstall` |
| Project install | The browser server, deny and ask rules, the session-start hook, links | `outfitter install --scope workspace` |
| Doctor | A read-only check that prints the command that fixes each failure | `outfitter doctor` |
| Workflow settings | Eight delivery steps, each automatic, ask or off | `outfitter workflow` |
| GitHub Actions credits | Skips the runners at 95% of the plan's included usage, so merges rely on the local checks | `outfitter actions` |
| Dedicated browser | Chrome with its own profile and a DevTools port on localhost, one session at a time | `outfitter browser` |
| Secrets | Page to Keychain, downloaded key files, typed values, `.env` export, run with keys | `outfitter secret` |
| Probes | One read-only call per tool, recorded without its output | `outfitter probe` |
| Notices | A macOS notice with up to three links | `outfitter notify` |
| Stack record | `TECH_STACK.md` and a pointer to it in the project's agent instructions | the skill, `install --scope workspace` |

## How it works

![From brew install to equipping a project: install, equip, study, stack decision, tool proofs, doctor and verify skill, the ask, browser or computer, keys to the Keychain](docs/images/overview.png)

The skill holds the flow and the command line holds the tools. The skill studies, asks and
decides when to hand over; `outfitter` moves keys, runs the browser and the checks.

![The hand-off: the agent stops, a notice on this Mac, the instruction in the session, you act in the dedicated browser and answer, the agent resumes](docs/images/handoff.png)

![The path of a secret: from a page, a download or the terminal, through outfitter's own code, to the Keychain or a 0600 file; secret run puts it in a command's environment](docs/images/secret-path.png)

outfitter keeps no service running. Each command, and each Claude Code hook, does its work
and ends.

## Documentation

- [Commands](docs/commands.md): every command, option and exit code.
- [Configuration](docs/configuration.md): paths, environment variables, the workflow settings
  and every file outfitter writes.
- [How outfitter works](docs/how-it-works.md): the skill's flow, the dedicated browser and
  its turn, hand-offs, keys, hooks, the ledger and the workflow settings.
- [Security](docs/security.md): what never enters the conversation, and the limits of each
  guard.
- [Troubleshooting](docs/troubleshooting.md): start with `outfitter doctor`, then the common
  cases and the known limits.
- [Tech stack](TECH_STACK.md): the tools outfitter is built with and the ones it discarded.
- [Changelog](CHANGELOG.md).

## Uninstall

Take back every equipped project and the global install before removing the command: they
reference the installed `outfitter`.

```sh
cd ~/path/to/project && outfitter uninstall --scope workspace
outfitter uninstall
brew uninstall outfitter
brew untap alejandrovdev/outfitter
```

`--purge` also removes the state folder and the browser profile. See
[Uninstall](docs/commands.md#uninstall).

## Contributing

Bug reports and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). Report a
vulnerability privately, as [SECURITY.md](SECURITY.md) says.

## License

outfitter is released under the [MIT License](LICENSE).
