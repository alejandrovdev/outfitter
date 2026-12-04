import json
import os
import stat
import subprocess
import sys
import textwrap
import unittest

from tests.test_installer import Scratch

FAKE_CLAUDE = textwrap.dedent(
    """\
    #!{python}
    import json, os, sys

    base = os.environ["FAKE_CLAUDE_DIR"]
    with open(os.path.join(base, "calls.log"), "a") as log:
        log.write(json.dumps({{"args": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
    path = os.path.join(base, "servers.json")
    servers = json.load(open(path)) if os.path.exists(path) else {{}}
    args = sys.argv[1:]
    if args[:2] == ["mcp", "get"]:
        sys.exit(0 if args[2] in servers else 1)
    if args[:2] == ["mcp", "add-json"]:
        servers[args[4]] = json.loads(args[5])
    elif args[:2] == ["mcp", "remove"]:
        servers.pop(args[4], None)
    json.dump(servers, open(path, "w"))
    """
)

RULES = ["Read(./.env)", "Read(./.env.*)", "Read(./**/*.p8)", "Read(./**/*.pem)"]
NEW_RULES = ["Read(./**/*.p8)", "Read(./**/*.pem)"]


def mcp_json(home, port=9333, package="@playwright/mcp@0.0.86"):
    return {
        "type": "stdio",
        "command": "npx",
        "args": [
            "-y",
            package,
            "--cdp-endpoint",
            f"http://127.0.0.1:{port}",
            "--output-dir",
            os.path.join(str(home), "browser-output"),
        ],
    }


class Workspace(Scratch):
    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "fake"
        self.bin.mkdir()
        claude = self.bin / "claude"
        claude.write_text(FAKE_CLAUDE.format(python=sys.executable))
        claude.chmod(claude.stat().st_mode | stat.S_IXUSR)
        self.env["FAKE_CLAUDE_DIR"] = str(self.bin)
        self.env["OUTFITTER_CLAUDE"] = str(claude)
        self.project = self.tmp / "project"
        self.project.mkdir()
        self.project = type(self.project)(os.path.realpath(self.project))
        self.root = str(self.project)
        self.settings = self.project / ".claude" / "settings.local.json"
        self.ledger = self.state_dir / "workspaces.json"

    def install_global(self):
        result = self.run_cli("install", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)

    def ws(self, command="install", *extra, cwd=None, yes=True):
        args = [command, "--scope", "workspace", "--cwd", str(cwd or self.project)]
        if yes:
            args.append("--yes")
        return self.run_cli(*args, *extra)

    def calls(self):
        log = self.bin / "calls.log"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]

    def servers(self):
        path = self.bin / "servers.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def entry(self, root=None):
        return json.loads(self.ledger.read_text())["workspaces"][root or self.root]

    def deny(self):
        return json.loads(self.settings.read_text())["permissions"]["deny"]

    def git_init(self, folder=None):
        subprocess.run(["git", "init", "-q", str(folder or self.project)], check=True)

    def exclude_file(self, folder=None):
        return (folder or self.project) / ".git" / "info" / "exclude"


class Preconditions(Workspace):
    def test_requires_the_global_install(self):
        result = self.ws()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(), "outfitter is not installed: run outfitter install")
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.settings.exists())

    def test_cwd_that_is_not_a_folder_is_a_usage_error(self):
        self.install_global()
        result = self.ws(cwd=self.tmp / "missing")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--cwd", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_no_terminal_without_yes_is_a_usage_error(self):
        self.install_global()
        result = self.ws(yes=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("give --yes", result.stderr)
        self.assertEqual(self.calls(), [])

    def test_purge_is_global_only(self):
        result = self.ws("uninstall", "--purge")
        self.assertEqual(result.returncode, 2)

    def test_missing_claude_changes_nothing(self):
        self.install_global()
        self.env["OUTFITTER_CLAUDE"] = str(self.tmp / "no-such-claude")
        result = self.ws()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Claude Code's claude command was not found", result.stderr)
        self.assertFalse(self.settings.exists())
        self.assertFalse(self.ledger.exists())

    def test_claude_is_found_on_path(self):
        self.install_global()
        del self.env["OUTFITTER_CLAUDE"]
        self.env["PATH"] = f"{self.bin}{os.pathsep}{self.env['PATH']}"
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("outfitter-browser", self.servers())


class Root(Workspace):
    def test_project_root_is_the_git_top_level(self):
        self.install_global()
        self.git_init()
        sub = self.project / "a" / "b"
        sub.mkdir(parents=True)
        result = self.ws(cwd=sub)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.settings.exists())
        self.assertFalse((sub / ".claude").exists())
        self.assertEqual({c["cwd"] for c in self.calls()}, {self.root})
        self.assertIn(self.root, json.loads(self.ledger.read_text())["workspaces"])

    def test_outside_git_the_root_is_cwd(self):
        self.install_global()
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({c["cwd"] for c in self.calls()}, {self.root})
        self.assertFalse(self.exclude_file().exists())


class Mcp(Workspace):
    def test_registers_the_pinned_server(self):
        self.install_global()
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        calls = self.calls()
        self.assertEqual(calls[0]["args"], ["mcp", "get", "outfitter-browser"])
        self.assertEqual(calls[1]["args"][:5], ["mcp", "add-json", "-s", "local", "outfitter-browser"])
        self.assertEqual(json.loads(calls[1]["args"][5]), mcp_json(self.state_dir))
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.servers(), {"outfitter-browser": mcp_json(self.state_dir)})
        self.assertIn("added  MCP server outfitter-browser", result.stdout.splitlines())

    def test_port_comes_from_the_environment(self):
        self.install_global()
        self.env["OUTFITTER_CDP_PORT"] = "9444"
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.servers()["outfitter-browser"], mcp_json(self.state_dir, port=9444))

    def test_a_server_outfitter_did_not_add_is_preserved(self):
        self.install_global()
        (self.bin / "servers.json").write_text(json.dumps({"outfitter-browser": {"command": "mine"}}))
        result = self.ws()
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "preserved, not updated: outfitter-browser (not added by outfitter)", result.stdout.splitlines()
        )
        self.assertEqual(self.servers(), {"outfitter-browser": {"command": "mine"}})
        self.assertNotIn("mcp", self.entry())
        self.assertEqual(self.deny(), RULES)  # the rest still happens

    def test_a_changed_config_is_replaced(self):
        self.install_global()
        self.assertEqual(self.ws().returncode, 0)
        before = self.entry()["mcp"]
        self.env["OUTFITTER_CDP_PORT"] = "9555"
        open(self.bin / "calls.log", "w").close()
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [c["args"][:5] for c in self.calls() if c["args"][1] != "add-json"],
            [["mcp", "get", "outfitter-browser"], ["mcp", "remove", "-s", "local", "outfitter-browser"]],
        )
        self.assertEqual(self.calls()[-1]["args"][1], "add-json")
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(self.servers()["outfitter-browser"], mcp_json(self.state_dir, port=9555))
        self.assertNotEqual(self.entry()["mcp"], before)
        self.assertIn("updated  MCP server outfitter-browser", result.stdout.splitlines())

    def test_a_recorded_server_that_is_gone_is_added_again(self):
        self.install_global()
        self.ws()
        (self.bin / "servers.json").write_text("{}")
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.servers(), {"outfitter-browser": mcp_json(self.state_dir)})

    def test_a_failing_add_is_reported_and_not_recorded(self):
        self.install_global()
        bad = self.bin / "bad-claude"
        bad.write_text(f"#!{sys.executable}\nimport sys\nsys.exit(0 if sys.argv[2:3] != ['outfitter-browser'] or sys.argv[1] != 'get' else 1) if sys.argv[1] == 'get' else (print('boom', file=sys.stderr), sys.exit(3))\n")
        bad.chmod(0o755)
        self.env["OUTFITTER_CLAUDE"] = str(bad)
        result = self.ws()
        self.assertEqual(result.returncode, 1)
        self.assertIn("boom", result.stderr)
        self.assertNotIn("mcp", self.entry())


class Permissions(Workspace):
    def test_creates_the_file_with_the_deny_rules(self):
        self.install_global()
        self.assertEqual(self.ws().returncode, 0)
        data = json.loads(self.settings.read_text())
        self.assertEqual(data["permissions"]["deny"], RULES)
        self.assertEqual(set(data), {"permissions", "hooks"})
        self.assertEqual(self.entry()["rules"], sorted(RULES))

    def test_keeps_every_other_key_rule_and_the_mode(self):
        self.install_global()
        self.settings.parent.mkdir()
        original = {
            "model": "x",
            "permissions": {"allow": ["Bash(ls)"], "deny": ["Read(./.env)", "Bash(rm:*)"]},
            "hooks": {"a": [1]},
        }
        self.settings.write_text(json.dumps(original))
        self.settings.chmod(0o640)
        self.assertEqual(self.ws().returncode, 0)
        data = json.loads(self.settings.read_text())
        self.assertEqual(data["model"], "x")
        self.assertEqual(data["hooks"]["a"], [1])
        self.assertEqual(data["permissions"]["allow"], ["Bash(ls)"])
        self.assertEqual(data["permissions"]["deny"], ["Read(./.env)", "Bash(rm:*)", "Read(./.env.*)", *NEW_RULES])
        self.assertEqual(stat.S_IMODE(self.settings.stat().st_mode), 0o640)
        self.assertEqual(self.entry()["rules"], sorted(["Read(./.env.*)", *NEW_RULES]))  # only what outfitter added

    def test_a_file_that_is_not_an_object_is_left_untouched(self):
        self.install_global()
        self.settings.parent.mkdir()
        self.settings.write_text("[1, 2]")
        result = self.ws()
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(self.settings), result.stdout)
        self.assertEqual(self.settings.read_text(), "[1, 2]")
        self.assertEqual(self.entry().get("rules", []), [])
        self.assertIn("outfitter-browser", self.servers())

    def test_invalid_json_is_left_untouched(self):
        self.install_global()
        self.settings.parent.mkdir()
        self.settings.write_text("{nope")
        result = self.ws()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.settings.read_text(), "{nope")


class Exclude(Workspace):
    def test_appends_to_info_exclude_when_not_ignored(self):
        self.install_global()
        self.git_init()
        (self.project / ".gitignore").write_text("build/\n")
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.exclude_file().read_text().splitlines()[-1], ".claude/settings.local.json"
        )
        self.assertEqual((self.project / ".gitignore").read_text(), "build/\n")
        self.assertTrue(self.entry()["exclude"])
        ignored = subprocess.run(
            ["git", "-C", str(self.project), "check-ignore", "-q", ".claude/settings.local.json"]
        )
        self.assertEqual(ignored.returncode, 0)

    def test_already_ignored_is_left_alone(self):
        self.install_global()
        self.git_init()
        (self.project / ".gitignore").write_text(".claude/settings.local.json\n")
        before = self.exclude_file().read_text()
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.exclude_file().read_text(), before)
        self.assertFalse(self.entry()["exclude"])


class Ledger(Workspace):
    def test_second_run_changes_nothing(self):
        self.install_global()
        self.git_init()
        self.assertEqual(self.ws().returncode, 0)
        files = {p: p.read_bytes() for p in (self.settings, self.ledger, self.exclude_file())}
        open(self.bin / "calls.log", "w").close()
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [f"Project {self.root} is up to date."])
        self.assertEqual(files, {p: p.read_bytes() for p in files})
        self.assertEqual([c["args"][1] for c in self.calls()], ["get"])

    def test_ledger_content(self):
        self.install_global()
        self.git_init()
        self.ws()
        entry = self.entry()
        self.assertEqual(set(entry), {"mcp", "rules", "exclude", "asks", "hook", "hooks"})
        self.assertRegex(entry["mcp"], r"^[0-9a-f]{64}$")
        self.assertEqual(entry["rules"], sorted(RULES))
        self.assertIs(entry["exclude"], True)

    def test_dry_run_changes_nothing(self):
        self.install_global()
        self.git_init()
        exclude = self.exclude_file().read_text()
        result = self.run_cli(
            "install", "--scope", "workspace", "--cwd", str(self.project), "--dry-run"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertIn("would add  MCP server outfitter-browser", lines)
        self.assertIn(f"would add  rule Read(./.env) in {self.settings}", lines)
        self.assertIn(f"would add  .claude/settings.local.json to {self.exclude_file()}", lines)
        self.assertEqual(lines[-1], "Dry run: nothing was changed.")
        self.assertEqual([c["args"][1] for c in self.calls()], ["get"])
        self.assertFalse(self.settings.exists())
        self.assertFalse(self.ledger.exists())
        self.assertEqual(self.exclude_file().read_text(), exclude)

    def test_dry_run_shows_update_and_preserve(self):
        self.install_global()
        self.ws()
        self.env["OUTFITTER_CDP_PORT"] = "9666"
        result = self.run_cli("install", "--scope", "workspace", "--cwd", str(self.project), "--dry-run")
        self.assertIn("would update  MCP server outfitter-browser", result.stdout.splitlines())
        self.assertEqual(self.servers()["outfitter-browser"], mcp_json(self.state_dir))
        (self.bin / "servers.json").write_text(json.dumps({"outfitter-browser": {}}))
        self.ledger.write_text(json.dumps({"workspaces": {}}))
        result = self.run_cli("install", "--scope", "workspace", "--cwd", str(self.project), "--dry-run")
        self.assertIn(
            "would preserve  outfitter-browser (not added by outfitter)", result.stdout.splitlines()
        )


class Uninstall(Workspace):
    def test_removes_only_what_the_ledger_says(self):
        self.install_global()
        self.git_init()
        self.settings.parent.mkdir()
        self.settings.write_text(
            json.dumps({"model": "x", "permissions": {"deny": ["Read(./.env)", "Bash(rm:*)"]}})
        )
        self.exclude_file().write_text(self.exclude_file().read_text() + "mine\n")
        self.ws()
        result = self.ws("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.servers(), {})
        self.assertIn("removed  MCP server outfitter-browser", result.stdout.splitlines())
        self.assertEqual(
            json.loads(self.settings.read_text()),
            {"model": "x", "permissions": {"deny": ["Read(./.env)", "Bash(rm:*)"]}},
        )
        self.assertNotIn(".claude/settings.local.json", self.exclude_file().read_text().splitlines())
        self.assertIn("mine", self.exclude_file().read_text().splitlines())
        self.assertNotIn(self.root, json.loads(self.ledger.read_text())["workspaces"])

    def test_empty_containers_and_the_file_are_removed(self):
        self.install_global()
        self.ws()
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertFalse(self.settings.exists())

    def test_empty_deny_and_permissions_are_dropped_but_the_file_stays_if_not_empty(self):
        self.install_global()
        self.settings.parent.mkdir()
        self.settings.write_text(json.dumps({"model": "x"}))
        self.ws()
        self.ws("uninstall")
        self.assertEqual(json.loads(self.settings.read_text()), {"model": "x"})

    def test_a_server_not_in_the_ledger_is_never_removed(self):
        self.install_global()
        (self.bin / "servers.json").write_text(json.dumps({"outfitter-browser": {"command": "mine"}}))
        self.ws()
        result = self.ws("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.servers(), {"outfitter-browser": {"command": "mine"}})
        self.assertNotIn("remove", [c["args"][1] for c in self.calls()])

    def test_a_settings_file_that_became_invalid_is_preserved(self):
        self.install_global()
        self.ws()
        self.settings.write_text("[]")
        result = self.ws("uninstall")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.settings.read_text(), "[]")
        self.assertIn("preserved, not removed", result.stdout)
        self.assertEqual(self.entry()["rules"], sorted(RULES))  # still recorded

    def test_unknown_project_has_nothing_to_remove(self):
        self.install_global()
        result = self.ws("uninstall")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Nothing to remove", result.stdout)
        self.assertEqual(self.calls(), [])

    def test_dry_run_changes_nothing(self):
        self.install_global()
        self.ws()
        before = (self.settings.read_bytes(), self.ledger.read_bytes(), self.servers())
        result = self.run_cli("uninstall", "--scope", "workspace", "--cwd", str(self.project), "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("would remove  MCP server outfitter-browser", result.stdout.splitlines())
        self.assertEqual(before, (self.settings.read_bytes(), self.ledger.read_bytes(), self.servers()))


class Worktree(Workspace):
    def linked(self):
        """A repository in self.project with one commit and a linked worktree; returns the worktree."""
        self.git_init()
        git = ["git", "-C", self.root, "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "first"], check=True)
        folder = self.tmp / "linked"
        subprocess.run([*git, "worktree", "add", "-q", str(folder), "-b", "side"], check=True)
        return type(self.project)(os.path.realpath(folder))

    def test_install_from_a_worktree_equips_the_main_checkout(self):
        self.install_global()
        linked = self.linked()
        result = self.ws(cwd=linked)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.settings.exists())
        self.assertFalse((linked / ".claude").exists())
        self.assertEqual({c["cwd"] for c in self.calls()}, {self.root})
        self.assertEqual(list(json.loads(self.ledger.read_text())["workspaces"]), [self.root])
        self.assertEqual(self.ws(cwd=self.project).stdout.splitlines()[-1], f"Project {self.root} is up to date.")

    def test_uninstall_from_a_worktree_removes_the_main_checkouts_equipment(self):
        self.install_global()
        linked = self.linked()
        self.assertEqual(self.ws(cwd=self.project).returncode, 0)
        result = self.ws("uninstall", cwd=linked)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.servers(), {})
        self.assertEqual(json.loads(self.ledger.read_text()), {"workspaces": {}})

    def test_doctor_from_a_worktree_finds_the_project(self):
        self.install_global()
        linked = self.linked()
        self.assertEqual(self.ws(cwd=self.project).returncode, 0)
        result = self.run_cli("doctor", "--scope", "workspace", "--cwd", str(linked), "--json")
        found = {c["check"]: c for c in json.loads(result.stdout)}
        self.assertEqual(found["project"]["status"], "ok")
        self.assertEqual(found["project"]["detail"], self.root)

    def test_a_subfolder_of_a_worktree_resolves_the_same_way(self):
        self.install_global()
        sub = self.linked() / "a"
        sub.mkdir()
        self.assertEqual(self.ws(cwd=sub).returncode, 0)
        self.assertEqual({c["cwd"] for c in self.calls()}, {self.root})


class Scope(Workspace):
    def test_the_browser_server_writes_into_the_state_folder(self):
        self.install_global()
        self.assertEqual(self.ws().returncode, 0)
        args = self.servers()["outfitter-browser"]["args"]
        self.assertEqual(args[-2:], ["--output-dir", str(self.state_dir / "browser-output")])

    def test_a_server_without_the_output_dir_is_replaced_on_the_next_install(self):
        self.install_global()
        self.assertEqual(self.ws().returncode, 0)
        old = mcp_json(self.state_dir)
        old["args"] = old["args"][:-2]
        (self.bin / "servers.json").write_text(json.dumps({"outfitter-browser": old}))
        stale = json.loads(self.ledger.read_text())
        from outfitter import workspace

        stale["workspaces"][self.root]["mcp"] = workspace.config_hash(old)
        self.ledger.write_text(json.dumps(stale))
        open(self.bin / "calls.log", "w").close()
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("updated  MCP server outfitter-browser", result.stdout.splitlines())
        self.assertEqual(self.servers()["outfitter-browser"], mcp_json(self.state_dir))

    def test_the_key_file_rules_are_added_to_an_equipped_project_and_removed_on_uninstall(self):
        self.install_global()
        self.settings.parent.mkdir()
        self.settings.write_text(json.dumps({"permissions": {"deny": ["Read(./.env)", "Read(./.env.*)"]}}))
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.deny(), RULES)
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertEqual(self.deny(), ["Read(./.env)", "Read(./.env.*)"])

    def test_uninstall_removes_exactly_the_rules_outfitter_added(self):
        self.install_global()
        self.settings.parent.mkdir()
        self.settings.write_text(json.dumps({"permissions": {"deny": ["Read(./**/*.pem)"]}}))
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertEqual(self.deny(), ["Read(./**/*.pem)"])


class Environment(Workspace):
    def test_a_git_dir_in_the_environment_does_not_move_the_project(self):
        self.install_global()
        other = self.tmp / "other"
        other.mkdir()
        self.git_init(other)
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX"):
            self.env[name] = str(other / ".git")
        result = self.ws()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(json.loads(self.ledger.read_text())["workspaces"]), [self.root])
        self.assertTrue(self.settings.exists())
        self.assertFalse((other / ".claude").exists())
        found = {c["check"]: c for c in json.loads(self.run_cli("doctor", "--scope", "workspace", "--cwd", self.root, "--json").stdout)}
        self.assertEqual(found["project"]["status"], "ok")
        self.assertEqual(found["project"]["detail"], self.root)


class Layouts(Workspace):
    def git(self, folder, *args):
        base = ["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run([*base, *args], check=True, capture_output=True)

    def committed(self, name):
        folder = self.tmp / name
        folder.mkdir()
        self.git_init(folder)
        self.git(folder, "commit", "-q", "--allow-empty", "-m", "first")
        return folder

    def test_a_worktree_of_a_bare_repository_is_its_own_project(self):
        self.install_global()
        source = self.committed("source")
        bare = self.tmp / "bare.git"
        subprocess.run(["git", "clone", "-q", "--bare", str(source), str(bare)], check=True)
        folder = self.tmp / "wt"
        self.git(bare, "worktree", "add", "-q", str(folder), "-b", "side")
        folder = os.path.realpath(folder)
        result = self.ws(cwd=folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({c["cwd"] for c in self.calls()}, {folder})
        self.assertEqual(list(json.loads(self.ledger.read_text())["workspaces"]), [folder])

    def test_a_submodule_is_its_own_project(self):
        self.install_global()
        sub = self.committed("sub")
        top = self.committed("top")
        self.git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "inner")
        inner = os.path.realpath(top / "inner")
        result = self.ws(cwd=inner)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({c["cwd"] for c in self.calls()}, {inner})
        self.assertEqual(list(json.loads(self.ledger.read_text())["workspaces"]), [inner])


class Purge(Workspace):
    def test_purge_refuses_while_projects_are_equipped(self):
        self.install_global()
        self.assertEqual(self.ws().returncode, 0)
        for extra in ("--yes", "--dry-run"):
            before = sorted(os.listdir(self.state_dir))
            result = self.run_cli("uninstall", "--purge", extra)
            self.assertEqual(result.returncode, 1, extra)
            self.assertEqual(result.stdout, "")
            self.assertIn(self.root, result.stderr)
            self.assertIn(f"outfitter uninstall --scope workspace --cwd '{self.root}'", result.stderr)
            self.assertEqual(sorted(os.listdir(self.state_dir)), before)
            self.assertTrue(self.skill.exists())

    def test_purge_goes_ahead_once_the_projects_are_taken_back(self):
        self.install_global()
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.ws("uninstall").returncode, 0)
        self.assertTrue(self.ledger.exists())  # an empty ledger is left behind
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.state_dir.exists())

    def test_the_dry_run_predicts_the_purge_with_an_empty_ledger(self):
        self.install_global()
        self.assertEqual(self.ws().returncode, 0)
        self.assertEqual(self.ws("uninstall").returncode, 0)
        dry = self.run_cli("uninstall", "--purge", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn(f"would remove  {self.state_dir}", dry.stdout.splitlines())
        self.assertNotIn("would keep", dry.stdout)
        real = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(real.returncode, dry.returncode)
        self.assertIn(f"removed  {self.state_dir}", real.stdout.splitlines())
        self.assertFalse(self.state_dir.exists())

    def test_a_symlinked_browser_output_is_unlinked_and_its_target_survives(self):
        self.install_global()
        target = self.tmp / "elsewhere"
        target.mkdir()
        (target / "keep.png").write_bytes(b"x")
        os.symlink(target, self.state_dir / "browser-output")
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.state_dir.exists())
        self.assertEqual((target / "keep.png").read_bytes(), b"x")

    def test_purge_removes_the_browser_output_folder(self):
        self.install_global()
        out = self.state_dir / "browser-output"
        out.mkdir()
        (out / "shot.png").write_bytes(b"x")
        result = self.run_cli("uninstall", "--purge", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("kept", result.stdout)
        self.assertFalse(self.state_dir.exists())


class Help(unittest.TestCase):
    def test_install_and_uninstall_document_scope_and_cwd(self):
        from tests.test_installer import ROOT
        from outfitter.cli import BOOT

        for command in ("install", "uninstall"):
            result = subprocess.run(
                [sys.executable, "-I", "-c", BOOT, str(ROOT), command, "--help"],
                capture_output=True,
                text=True,
                cwd=ROOT,
            )
            self.assertEqual(result.returncode, 0)
            self.assertIn("--scope {global,workspace}", result.stdout)
            self.assertIn("--cwd FOLDER", result.stdout)


if __name__ == "__main__":
    unittest.main()
