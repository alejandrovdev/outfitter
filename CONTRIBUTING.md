# Contributing to outfitter

Thank you for helping. outfitter is small on purpose: the Python standard library only, a
macOS tool installed with Homebrew, and behavior a person can predict from its documentation.

## Before you write code

- For a bug, open an issue with `outfitter --version` and the output of `outfitter doctor`
  (and `outfitter doctor --scope workspace` in the project where it happens).
- For a new feature or a change of behavior, open an issue first and describe the problem it
  solves for someone equipping a project for an agent.
- Security problems go through [SECURITY.md](SECURITY.md), not public issues.
- Do not add a dependency without asking first: see [TECH_STACK.md](TECH_STACK.md).

## Working on the code

```sh
git clone https://github.com/alejandrovdev/outfitter.git
cd outfitter
python3 -m unittest discover -s tests -t .
python3 -m outfitter --help
```

Python 3.15 (Homebrew's), nothing to install.

### Tests use stand-ins, never real accounts

The tests stand in for everything outside the code: a stand-in `security` for the Keychain, a
stand-in `claude`, `osascript`, Chrome and a stand-in child process. State goes to a
temporary folder, and the [environment variables](docs/configuration.md#environment-variables)
move every path. A test never signs in, creates an account, a key or a resource, reads a
browser profile, the Keychain or your files, or needs a network. Write the test first, see it
fail, then implement.

### Try a change apart from your install

```sh
scratch=$(mktemp -d)
export OUTFITTER_HOME="$scratch/home" OUTFITTER_SKILLS_DIR="$scratch/skills" \
  OUTFITTER_CLAUDE_JSON="$scratch/claude.json"
python3 -m outfitter doctor
```

### Documentation

A change to a command, an option or a message updates `docs/commands.md` and the help text in
the same pull request. Diagrams are exported at 2x as PNG in `docs/images/`.

## Pull requests

- Commits follow [Conventional Commits](https://www.conventionalcommits.org/), in English.
- A pull request title, body, commits and diff pass the publication guard
  (`scripts/guard.py`, run by the `guard` workflow). It reports only `file:line`; fix the
  content, never the check.
- Keep a pull request to one reviewable unit of behavior, with its tests and documentation.
- CI runs the tests on Linux with Python 3.11 and 3.15 (the required checks) and once more
  on macOS, which reports without blocking a merge. When the repository variable `RUNNERS`
  is `off`, every job is skipped and the tests run locally decide instead.
