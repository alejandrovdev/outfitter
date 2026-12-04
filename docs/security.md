# Security

Part of [outfitter](../README.md). What outfitter keeps out of the conversation, what each
guard does and where it stops. To report a vulnerability, see [SECURITY.md](../SECURITY.md).

outfitter runs as you, on your Mac, beside an agent that also runs as you. Its guards are
layered: a rule that stops the easy mistake, a tool that moves the key without the chat, and
a skill that stops before the actions that matter. None is a sandbox.

## What never enters the conversation

![The path of a secret](images/secret-path.png)

- **Values.** `secret set`, `capture`, `download`, `export` and `check` never print a value:
  they print where it went (a service and account, a path, a size) or whether an item exists.
- **Arguments.** `secret set` reads the value from the terminal, never from an argument. The
  Keychain write passes the value on standard input of `security -i`, so no process shows it
  in its arguments.
- **Pages.** `secret capture` reads the value through the DevTools port from outfitter's own
  code. The skill forbids clicking a page's reveal through the browser tools, which would put
  the key in the transcript, and forbids `filename` on the browser's screenshot and snapshot
  tools, which writes into the project.
- **A command's keys.** `secret run` puts values only in the child's environment and replaces
  each with `********` in the output, also when a value is split across reads.
- **Probes.** `probe` records the result, exit code, duration and the program's name, never
  output or arguments, because the file is committed and a whoami line can carry an email.

## Keychain items and files

Keys live in the macOS Keychain as one item per service and account. A `.env` or key file
(`.p8`, `.pem`) is written at mode 0600, and `secret download` goes through a private
temporary folder that is deleted afterwards and refuses a destination that is a symbolic link
or sits in a symlinked folder. The skill saves key files outside the repository.

`outfitter uninstall --purge` does not remove Keychain items: they are yours. Remove them in
Keychain Access.

## The deny rules, and their limit

The project install adds `Read(./.env)`, `Read(./.env.*)`, `Read(./**/*.p8)` and
`Read(./**/*.pem)` to `permissions.deny`. Claude Code's file tools refuse those reads, and so
do the shell commands it recognizes as reading a file.

**They do not stop a read through Bash.** A script that opens the file, or a recursive search
that reads it, is not covered. A `.env` nested in another folder is not matched by
`Read(./.env)`, and `.env.example` is hidden too, because it matches `.env.*`. That is why the
project doctor checks a key by name with `outfitter secret check`, and why `secret run`
exists: with the key only in the Keychain and the command's environment, there is no
plaintext file for a shell read to reach.

## The ask rules

The actions that always stop (payments, messages to third parties, deleting data, credential
changes, granting authorizations, publishing) are written in the skill. The ones with a
recognizable command form are also `permissions.ask` rules: `gh release create`, `gh repo
delete`, `gh repo edit`, `git push --force` and `-f`, `npm publish`. They prompt in every
permission mode, `bypassPermissions` included. A command or tool with another form is held
only by the skill's prose.

## The browser's turn is guidance, not a boundary

One session at a time holds the dedicated browser, and a hook refuses a second session's
call. Another program on this Mac can still attach to the DevTools port, which listens on
localhost. A Chrome profile is not a boundary against code running as the same macOS user;
the dedicated profile keeps your everyday Chrome (bank, mail) out of the agent's reach, and
does not isolate what is signed in inside it. Sign in there only to what the agent needs.

## What is yours

Sign-ups, logins, two-factor codes, CAPTCHAs, identity checks, accepting terms, payments and
sensitive data are handed over, never done. The agent never tries to evade a CAPTCHA or an
identity check. Some services' terms prohibit automating account creation, so a sign-up is
yours; what lives inside an account is the agent's.

## The publication guard

outfitter's own repository refuses what must not be published. A script (`scripts/guard.py`)
refuses configured patterns in a text, in commit messages and in the added lines of a diff,
and reports only `file:line`, never the pattern or the match. A workflow runs it over each
pull request's title, body, commits and diff. The patterns are read from a repository secret
and are never committed, because the list names what it refuses. The workflow runs the base
branch's copy of the script, so a pull request cannot weaken the guard that checks it.

Known limit: a binary file, or a text with a NUL byte, is never scanned.

## Requirements this rests on

The guards depend on Claude Code's hooks, permission rules and MCP registration, so outfitter
supports Claude Code only. It needs version 2.1.211 or later for a project's local settings to
reach its worktrees.
