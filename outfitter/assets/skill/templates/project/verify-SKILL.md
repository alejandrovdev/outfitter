---
name: verify
description: Use when checking a change in the running app: launch it, run the project's doctor, drive the change, keep the evidence and clean up.
---

# verify

Check a change in the running app, not only in tests. Follow the steps in order.
<!-- ADAPT: the commands and tools of this stack in each step. -->

## 1. Launch

Start the app the way the project documents (ADAPT: the command, its port, how to tell it is
ready). Note what you started: you stop it in step 5. Use scratch state in a `mktemp -d`
folder, never the person's real data or accounts.

## 2. Doctor

Run `scripts/doctor`. It changes no file and prints the command that fixes each failed check.
Fix what it names (ask first for a fix that deletes files or installs software), then run it
again until it passes.

## 3. Drive the change

Exercise the change the way a user would. For a web app use the browser tools
(`mcp__outfitter-browser__` prefix, after `outfitter browser start --owner <the project>`);
for a command-line app run the commands. ADAPT: the flows that matter for this project.
Include the case that should fail, not only the one that should work.

## 4. Evidence

Keep what shows the result: the commands you ran, their outputs and exit codes, and
screenshots through the browser tools. Never pass `filename` to a screenshot or snapshot
tool: it writes into the project. Report what you observed, including what failed.

## 5. Clean up

Stop everything you launched, free the browser (`outfitter browser stop --owner <the project>`),
and remove the scratch folders you made. Leave the working tree as you found it, apart from the change.
