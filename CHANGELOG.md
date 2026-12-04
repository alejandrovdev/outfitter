# Changelog

Each release of outfitter, newest first. Versions follow `MAJOR.MINOR.PATCH`; while the
major version is 0, a minor release may change commands or the files outfitter writes.

## [Unreleased]

### Added

- `outfitter actions status` and `outfitter actions apply`: read this month's GitHub Actions
  usage and, at 95% of the plan's included compute, set the repository variable `RUNNERS` to
  `off` on the private repositories of the signed-in account among the equipped projects
  (workflows skip their jobs, so merges rely on the local checks); below it, set it back on,
  only where outfitter turned it off. `OUTFITTER_GH` names `gh`.
- The `runners` workflow step, automatic by default: the session-start hook runs the check at
  most every six hours, in the background, and its line shows the last known percentage.

## [0.1.0] - 2026-12-04

The first release.

### Added

- `outfitter install`, `sync` and `uninstall`: a global install (the skill and a state folder
  with a SHA-256 ledger and backups) and a project install (`--scope workspace`), with
  `--dry-run`, `--yes` and `--purge`. The project is its main checkout, so a session in a
  worktree equips and finds the same project.
- The project install registers the pinned browser server `outfitter-browser`, deny rules for
  `.env` files and key files, ask rules for the actions that always stop, and the
  session-start hook; it links the project in signalbox and porchlight when their steps are
  automatic and they are installed.
- `outfitter doctor [--scope] [--json]`: a read-only check that prints the command that fixes
  each failed check.
- `outfitter workflow show|set|reset`: seven delivery steps, each automatic (the default), ask
  or off, set globally and overridable per project; the session-start hook and the skill carry
  them to each session.
- `outfitter browser start|stop|status`: a dedicated Chrome with its own profile and a
  DevTools port on localhost, used by one session at a time.
- The browser's turn: the first browser call of a session takes it, another session's call is
  refused, and the session's end frees it; a waiting notice on this Mac while a session holds
  it.
- `outfitter secret set|capture|download|export|run|check`: keys move to the Keychain or a
  0600 file without being printed; `run` gives a command its keys in its environment and
  masks them in the output.
- `outfitter probe run|record|list`: one read-only call per tool, recorded without its output.
- `outfitter notify send|status`: a macOS notice with up to three links.
- The `outfitter` skill: check the project, study it, wait for the stack decision, record it,
  find and prove the tools, adapt a project doctor, bootstrap and verification skill, ask
  before each browser or computer step, hand over what is yours.
- `TECH_STACK.md` template and a pointer to it in the project's agent instructions.
- A publication guard for commits and pull requests.
- Documentation: README, commands, configuration, how it works, security and troubleshooting,
  with five diagrams.
