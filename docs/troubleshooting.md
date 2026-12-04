# Troubleshooting

Part of [outfitter](../README.md). Start with the doctor: it changes nothing and prints the
command that fixes each failed check.

```sh
outfitter doctor                      # the installation and its programs
outfitter doctor --scope workspace    # the project you are in
outfitter doctor --json               # the same, for a script
```

## Common cases

| What you see | Why | Fix |
| --- | --- | --- |
| `outfitter is not installed: run outfitter install` | The state folder is missing. | `outfitter install` |
| The doctor says the installed version differs from the command's | You ran `brew upgrade`. | `outfitter sync`, then `outfitter sync --scope workspace` in each project |
| `claude` fails the check | Claude Code is older than 2.1.211 or not on `PATH`. | Update Claude Code, or set `OUTFITTER_CLAUDE` |
| `npx` or Node fails the check | The browser server needs Node 20 or later. The formula does not install Node. | Install Node 20 or later, or set `OUTFITTER_NODE` and `OUTFITTER_NPX` |
| Chrome is not found | The dedicated browser launches Google Chrome from `/Applications`. | Install it, or set `OUTFITTER_CHROME` |
| The port check fails | Something else holds 9333. | Stop it, or set `OUTFITTER_CDP_PORT` |
| A stale `browser.json` | A browser ended without `browser stop`. | Run the fix the doctor prints, or `outfitter browser stop` |
| `browser start` refuses | Another session holds the browser's turn. | Wait for it, or `outfitter browser stop` when you know it is finished |
| Leftover download folders | `secret download` was interrupted. | Delete the folders the doctor names |
| A project fails `ask:` or `rule:` checks | A rule was removed from `.claude/settings.local.json`. | `outfitter install --scope workspace` |
| `uninstall --purge` refuses | Equipped projects are still in the ledger. | Run `outfitter uninstall --scope workspace` in each project it names |
| `uninstall` reports a file preserved | You edited a file outfitter wrote. | Review it, remove it by hand if you want it gone |
| `secret run` says an item is missing | The Keychain has no such service and account. | `outfitter secret check <service>/<account>`, then `secret set` |
| The agent ignores a workflow step | The session read the settings before you changed them. | Start a new session; `outfitter workflow show --scope workspace` says what it will read |
| porchlight keeps a session for every project | The `porchlight` step is automatic. | `outfitter workflow set porchlight off` |
| Another Playwright server shows as information | You have your own. | Nothing: it holds no session for these steps |

## Known limits

- **Server ownership.** A server named `outfitter-browser` that you edited by hand is still
  removed by `outfitter uninstall --scope workspace`.
- **Exclude file.** A `.git/info/exclude` with CRLF line ends comes back with LF.
- **Symlinks.** A symlinked `.claude` folder is followed.
- **Browser ownership check.** It matches the profile path as a substring of the process's
  command line. A `browser.json` deleted by hand while Chrome runs lets `--purge` remove the
  profile under it. A tiny window exists between the pid check and the signal.
- **The pointer block.** A duplicated outfitter block is removed only once; a FIFO named
  `AGENTS.md` would block; an edit of yours right before the block can leave a blank line on
  uninstall.
- **Downloads.** A click through the browser server saves into Chrome's own Downloads folder,
  which Chrome chooses, not outfitter. An explicit `filename` given to the server's tools
  lands in the server's working folder even with `--output-dir`.
- **Closed output.** When the reader of `secret run` closes early, Python can print
  "Exception ignored while flushing sys.stdout".
- **Keychain values.** Through outfitter the Keychain refuses `"`, `\`, a carriage return, a
  line feed and a NUL byte; `secret run` serves `$`, a backtick and `'`, which a `.env` writer
  would refuse.
- **Deny rules.** They do not stop a read through Bash. See [Security](security.md).
- **Publication guard.** It does not scan binary files or a text with a NUL byte.
- **The browser's turn.** Its file lock has no timeout of its own: the hook's 5-second limit
  bounds it, and a hook that runs out lets the call through. An event too large or too slow to
  read is let through too. Two sessions that call the browser before `outfitter browser start`
  both pass; `start` then refuses the second. The waiting notice shows at most once a minute,
  for any kind of notification while the session holds the turn.
- **Claude Code only.** Other agents are not supported.
- **Building from `main`.** `brew install --HEAD` builds the latest commit of `main`;
  `brew upgrade --fetch-HEAD outfitter` updates such an install.

## Still stuck

Open an issue with `outfitter --version`, the output of `outfitter doctor` (and with
`--scope workspace` in the project), and what you ran. Do not paste values, keys or the
contents of a `.env`.
