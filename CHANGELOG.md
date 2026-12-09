# Changelog

Each release of outfitter, newest first. Versions follow `MAJOR.MINOR.PATCH`; while the
major version is 0, a minor release may change commands or the files outfitter writes.

## [0.2.1] - 2026-12-09

### Fixed

- A project folder that is not a git repository, such as a folder that holds several
  repositories, is no longer linked in signalbox, which links git repositories only. The
  project install used to run `signalbox init` there and fail; now it says
  `skipped  link in signalbox` with the reason and exits 0, and the doctor shows
  `signalbox-link` as information instead of a failure. With signalbox automatic, the session
  line still sends merges and cleanup through signalbox. porchlight is linked as before.

## [0.2.0] - 2026-12-04

### Added

- Install screens. On a terminal, `outfitter install` asks through screens: the global install
  shows the prerequisites, the workflow and a confirmation; the project install shows its
  plan, the workflow for the project and a confirmation. Space cycles a workflow step through
  automatic, ask and off; Esc goes back; `q` quits without changing anything. On a terminal of
  112 by 32 or more the screens show the backpack with its headlamp, whose glow breathes, and
  the name in pixel letters; at 80 by 24 they leave the art out.
- `--workflow STEP=STATE` on `outfitter install` answers the workflow screen; `--yes` takes
  every starting value and confirms.
- `outfitter actions status` and `outfitter actions apply`: read this month's GitHub Actions
  usage and, at 95% of the plan's included compute, set the repository variable `RUNNERS` to
  `off` on the private repositories of the signed-in account among the equipped projects
  (workflows skip their jobs, so merges rely on the local checks); below it, set it back on,
  only where outfitter turned it off. `OUTFITTER_GH` names `gh`.
- The `runners` workflow step, automatic by default: the session-start hook runs the check at
  most every six hours, in the background, and its line shows the last known percentage.

### Changed

- The global install's numbered workflow checklist is replaced by the workflow screen.
- The skill tells the agent to run a project's CI tests on Linux by default, with macOS only
  for what needs a Mac and never blocking a merge, and to honour the `RUNNERS` variable.
- outfitter's own CI runs the required tests on Linux; a macOS job reports without blocking.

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
