# Security policy

outfitter moves API keys, runs a browser with signed-in sessions, and registers hooks and
permission rules in Claude Code, so a flaw in it can matter. Thank you for reporting one
privately.

## Reporting a vulnerability

Use GitHub's private reporting: on the repository's **Security** tab, choose **Report a
vulnerability**. Please include the version (`outfitter --version`), what an attacker controls
(a page the browser shows, a folder or file name, the output of a command, a project's files),
what they gain, and the steps to reproduce it. Do not include real keys or the contents of a
`.env`.

Please do not open a public issue for a vulnerability. You can expect an answer within a week,
and a fix released as soon as it is ready; the changelog credits you unless you ask otherwise.

## Supported versions

Only the latest commit of `main`, and the latest release once there is one. Upgrade with
`brew upgrade --fetch-HEAD outfitter`.

## What outfitter does not guard

These are guidance, not security boundaries (see [Security](docs/security.md)):

- The deny rules do not stop a read through Bash: a script that opens a `.env`, or a recursive
  search, is not covered.
- The browser's turn does not stop another program on your Mac from attaching to the DevTools
  port on localhost.
- A command run through `outfitter secret run` can still write a value where the output mask
  does not see it, such as a file or the network.
