# Tech stack

Purpose: equip a project for a Claude Code agent, installed with Homebrew, with the fewest
moving parts.

## Chosen

| Technology | Version | Why |
| --- | --- | --- |
| Python standard library | 3.15 (Homebrew's `python@3.15`) | No dependency to install or pin; enough for files, subprocesses, a WebSocket client and JSON. |
| `unittest` | with Python | Nothing to install; tests use stand-ins for every program outside the code. |
| Playwright MCP (`@playwright/mcp`) | 0.0.86, pinned | The browser tools for the agent: headed, attached over `--cdp-endpoint` to a Chrome outfitter launches with a dedicated profile. Pinned so a release cannot change behavior under a project. |
| Google Chrome with `--user-data-dir` and a DevTools port | current | Chrome 136 and later ignores the debugging port on the default profile, so a dedicated profile is also required. Both the browser server and outfitter's own code attach to the same session. |
| macOS Keychain through `/usr/bin/security` | system | Free, already on the Mac, and the value can go on standard input. |
| `.env` at mode 0600 | none | For tools that must read a file; `secret run` is the first choice. |
| `osascript` | system | Local notices, and outfitter's own deterministic helpers. |
| Claude Code hooks, permission rules and MCP registration | 2.1.211 or later | The guards rest on them; the local settings reach worktrees from that version. |
| Claude Code Remote Control | a Claude Code setting | Carries the question to your phone; outfitter builds nothing for it. |
| Claude Code computer use | built in | The last resort, when there is no web path. |
| Homebrew tap `alejandrovdev/outfitter` | head-only formula | The installer the siblings use; `depends_on :macos` and `python@3.15`. |
| GitHub Actions | `macos-latest` and `ubuntu-latest` | Tests on macOS; the publication guard on Ubuntu. |

## Discarded

| Technology | Why not |
| --- | --- |
| Chrome DevTools MCP | A debugging tool (traces, Lighthouse, heap); no gain for account setup. |
| Claude in Chrome as the default driver | It acts in your real Chrome with your sign-ins. Optional only; it comes with the Claude plan. |
| The computer use API | A loop outfitter would have to build and pay for by the token; slow, with wrong coordinates possible. |
| A dedicated macOS user | The agent runs as you, so it does not isolate anything. |
| Telegram bot | Dropped: no outside service. The notice is local and the answer comes in the session. |
| ntfy, Pushover | No text reply, the ntfy topic works as a password, and the paid plans cost money. |
| 1Password | Costs money; the Keychain is enough. |
| A Claude Code plugin as the only package | A second versioned artifact, cannot carry the permission rules, and a skill plus a command line is already portable. Revisit if distribution to other people needs it. |
| Other agents in v1 | The guards rest on Claude Code's hooks, rules and MCP registration; elsewhere they would be prose alone. |
| Third-party Python packages | Every one is something to install, pin and audit. |
| Node as a formula dependency | A Homebrew Node can shadow the one you already have; the doctor checks `npx` and Node 20 or later instead. |

## Rule

Ask before adding a dependency this file does not list, and record it here with the reason
and the alternatives it beat.
