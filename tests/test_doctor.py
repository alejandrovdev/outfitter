import hashlib
import json
import os
import shlex
import socket
import subprocess
import sys
import unittest

from outfitter import workspace
from tests.stand_ins import DevTools
from tests.test_installer import Scratch
from tests.test_workspace import RULES, mcp_json

PREFIX = "mcp__outfitter-browser__"
HEALTHY = [
    "state", "ledger", "version", "claude", "chrome", "npx", "node", "security", "osascript",
    "port", "browser-record", "download-folders", "playwright-servers",
]


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Doctor(Scratch):
    """A scratch home where every program doctor looks for is a stand-in script."""

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.port = free_port()
        self.claude_json = self.tmp / "claude.json"
        self.env.update(
            OUTFITTER_CLAUDE=str(self.tool("claude", 'echo "2.1.211 (Claude Code)"', strict=True)),
            OUTFITTER_CHROME=str(self.tool("chrome", "exit 0")),
            OUTFITTER_NPX=str(self.tool("npx", "exit 0")),
            OUTFITTER_NODE=str(self.tool("node", 'echo "v20.11.1"')),
            OUTFITTER_OSASCRIPT=str(self.tool("osascript", "exit 0")),
            OUTFITTER_CDP_PORT=str(self.port),
            OUTFITTER_CLAUDE_JSON=str(self.claude_json),
        )

    def tool(self, name, body, strict=False):
        """A stand-in program; a strict one leaves a file behind when run with anything but --version."""
        path = self.bin / name
        guard = '[ "$1" = "--version" ] || touch "$(dirname "$0")/CALLED-$1"\n' if strict else ""
        path.write_text(f"#!/bin/sh\n{guard}{body}\n")
        path.chmod(0o755)
        return path

    def install(self):
        self.assertEqual(self.run_cli("install", "--yes").returncode, 0)

    def snapshot(self):
        found = {}
        for folder, _, names in os.walk(self.tmp):
            for name in names:
                path = os.path.join(folder, name)
                if not os.path.islink(path):
                    with open(path, "rb") as handle:
                        found[path] = hashlib.sha256(handle.read()).hexdigest()
        return found

    def doctor(self, *args):
        """Run doctor; it must change no file."""
        before = self.snapshot()
        result = self.run_cli("doctor", *args)
        self.assertEqual(self.snapshot(), before)
        return result

    def checks(self, *args):
        result = self.doctor("--json", *args)
        self.assertEqual(result.stderr, "")
        return result, {item["check"]: item for item in json.loads(result.stdout)}

    def only_failure(self, name, fix, *args):
        result, found = self.checks(*args)
        failed = {key for key, item in found.items() if item["status"] == "fail"}
        self.assertEqual(failed, {name}, found)
        self.assertEqual(found[name]["fix"], fix)
        self.assertEqual(result.returncode, 1)
        return found[name]

    def claude_config(self, data):
        self.claude_json.write_text(json.dumps(data))

    def start_browser(self, devtools):
        profile = self.state_dir / "chrome-profile"
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(120)", f"--user-data-dir={profile}"],
            stdin=subprocess.DEVNULL,
        )
        self.addCleanup(lambda: (process.kill(), process.wait()))
        record = {"pid": process.pid, "port": devtools.port, "profile": str(profile), "owner": "t", "started": "now"}
        (self.state_dir / "browser.json").write_text(json.dumps(record))


class Global(Doctor):
    def test_a_healthy_install_passes_every_check(self):
        self.install()
        self.claude_config({})
        result, found = self.checks()
        self.assertEqual(list(found), HEALTHY)
        self.assertEqual({k: v["status"] for k, v in found.items() if v["status"] != "ok"}, {})
        self.assertEqual(result.returncode, 0)
        for item in found.values():
            self.assertEqual(set(item), {"check", "status", "detail", "fix"})

    def test_text_output_has_one_line_per_check(self):
        self.install()
        self.claude_config({})
        result = self.doctor()
        lines = result.stdout.splitlines()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertEqual(len(lines), len(HEALTHY))
        self.assertEqual(lines[0], "ok    state")
        self.assertFalse(any(" notify" in line or "phone" in line for line in lines), lines)

    def test_a_failure_prints_its_fix_under_the_line(self):
        self.install()
        self.env["OUTFITTER_CHROME"] = str(self.tmp / "no-chrome")
        result = self.doctor()
        lines = result.stdout.splitlines()
        at = next(i for i, line in enumerate(lines) if line.startswith("fail  chrome: "))
        self.assertEqual(lines[at + 1], "      fix: install Google Chrome or set OUTFITTER_CHROME")
        self.assertEqual(result.returncode, 1)

    def test_not_installed(self):
        found = self.only_failure("state", "outfitter install --yes")
        self.assertIn("not installed", found["detail"])

    def test_an_unreadable_state_file_fails(self):
        self.install()
        (self.state_dir / "state.json").write_text("{")
        self.only_failure("state", "outfitter install --yes")

    def test_a_changed_or_missing_ledger_file_fails_with_sync(self):
        self.install()
        target = self.skill / "SKILL.md"
        original = target.read_bytes()
        target.write_bytes(original + b"edit")
        found = self.only_failure("ledger", "outfitter sync --yes")
        self.assertIn("SKILL.md", found["detail"])
        target.unlink()
        self.only_failure("ledger", "outfitter sync --yes")

    def test_a_different_installed_version_fails_with_sync(self):
        self.install()
        state = self.state()
        state["version"] = "0.0.1"
        (self.state_dir / "state.json").write_text(json.dumps(state))
        found = self.only_failure("version", "outfitter sync --yes")
        self.assertIn("0.0.1", found["detail"])

    def test_claude_must_be_2_1_211_or_newer(self):
        self.install()
        for text, ok in [("2.1.210 (Claude Code)", False), ("2.1.211", True), ("2.2.0 (Claude Code)", True), ("10.0.0", True), ("1.99.99", False), ("garbage", False)]:
            with self.subTest(text):
                self.tool("claude", f'echo "{text}"', strict=True)
                result, found = self.checks()
                self.assertEqual(found["claude"]["status"], "ok" if ok else "fail", found["claude"])
                self.assertEqual(result.returncode, 0 if ok else 1)
                if not ok:
                    self.assertEqual(found["claude"]["fix"], "install or update Claude Code")

    def test_claude_missing_fails(self):
        self.install()
        self.env["OUTFITTER_CLAUDE"] = str(self.tmp / "no-claude")
        self.only_failure("claude", "install or update Claude Code")

    def test_chrome_missing_fails(self):
        self.install()
        self.env["OUTFITTER_CHROME"] = str(self.tmp / "no-chrome")
        self.only_failure("chrome", "install Google Chrome or set OUTFITTER_CHROME")

    def test_npx_and_node(self):
        self.install()
        self.env["OUTFITTER_NPX"] = str(self.tmp / "no-npx")
        self.only_failure("npx", "install Node.js 20 or newer (it brings npx) or set OUTFITTER_NPX")
        self.env["OUTFITTER_NPX"] = str(self.bin / "npx")
        for text, ok in [("v19.9.0", False), ("v20.0.0", True), ("v22.1.0", True), ("nope", False)]:
            with self.subTest(text):
                self.tool("node", f'echo "{text}"')
                _, found = self.checks()
                self.assertEqual(found["node"]["status"], "ok" if ok else "fail", found["node"])
        self.env["OUTFITTER_NODE"] = str(self.tmp / "no-node")
        self.only_failure("node", "install Node.js 20 or newer or set OUTFITTER_NODE")

    def test_security_and_osascript_missing_fail(self):
        self.install()
        self.env["OUTFITTER_SECURITY"] = str(self.tmp / "no-security")
        self.only_failure("security", "run outfitter on macOS, or set OUTFITTER_SECURITY")
        self.env["OUTFITTER_SECURITY"] = str(self.keychain.executable)
        self.env["OUTFITTER_OSASCRIPT"] = str(self.tmp / "no-osascript")
        self.only_failure("osascript", "run outfitter on macOS, or set OUTFITTER_OSASCRIPT")


class Port(Doctor):
    def test_a_free_port_is_ok(self):
        self.install()
        _, found = self.checks()
        self.assertEqual(found["port"]["status"], "ok")

    def test_a_port_held_by_another_program_fails(self):
        self.install()
        other = DevTools()
        self.addCleanup(other.stop)
        self.env["OUTFITTER_CDP_PORT"] = str(other.port)
        found = self.only_failure(
            "port", f"stop the program using port {other.port}, or run OUTFITTER_CDP_PORT=<free port> outfitter browser start"
        )
        self.assertIn(str(other.port), found["detail"])

    def test_a_port_held_by_a_plain_socket_fails(self):
        self.install()
        with socket.socket() as held:
            held.bind(("127.0.0.1", 0))
            held.listen()
            self.env["OUTFITTER_CDP_PORT"] = str(held.getsockname()[1])
            _, found = self.checks()
        self.assertEqual(found["port"]["status"], "fail")

    def test_a_port_held_by_our_recorded_browser_is_ok(self):
        self.install()
        ours = DevTools()
        self.addCleanup(ours.stop)
        self.start_browser(ours)
        self.env["OUTFITTER_CDP_PORT"] = str(ours.port)
        result, found = self.checks()
        self.assertEqual(found["port"]["status"], "ok", found["port"])
        self.assertEqual(found["browser-record"]["status"], "ok")
        self.assertEqual(result.returncode, 0)

    def test_a_record_of_a_dead_browser_is_stale(self):
        self.install()
        (self.state_dir / "browser.json").write_text(
            json.dumps({"pid": 2**22 + 12345, "port": self.port, "profile": "x", "owner": "t", "started": "now"})
        )
        self.only_failure("browser-record", "outfitter browser stop")

    def test_an_unreadable_record_is_stale(self):
        self.install()
        (self.state_dir / "browser.json").write_text("not json")
        self.only_failure("browser-record", "outfitter browser stop")


class Leftovers(Doctor):
    def test_each_download_folder_is_a_failure_with_its_rm(self):
        self.install()
        for name in ("download-abc", "download-xyz"):
            (self.state_dir / name).mkdir()
            (self.state_dir / name / "key.p8").write_text("FAKE")
        (self.state_dir / "downloads-not-ours").mkdir()
        result, found = self.checks()
        folders = [item for item in found.values() if item["check"].startswith("download-folder")]
        self.assertEqual(
            sorted(item["fix"] for item in folders),
            [f"rm -rf {shlex.quote(str(self.state_dir / n))}" for n in ("download-abc", "download-xyz")],
        )
        self.assertTrue(all(item["status"] == "fail" for item in folders))
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("FAKE", result.stdout)

    def test_the_rm_is_quoted(self):
        spaced = self.tmp / "my state's folder"
        self.env["OUTFITTER_HOME"] = str(spaced)
        self.install()
        (spaced / "download-q1").mkdir()
        _, found = self.checks()
        fixes = [item["fix"] for item in found.values() if item["fix"] and item["fix"].startswith("rm -rf")]
        self.assertEqual(fixes, [f"rm -rf {shlex.quote(str(spaced / 'download-q1'))}"])
        self.assertEqual(shlex.split(fixes[0])[-1], str(spaced / "download-q1"))


class Information(Doctor):
    def test_there_is_no_phone_check_and_the_osascript_check_stays(self):
        self.install()
        _, found = self.checks()
        self.assertIn("osascript", found)
        self.assertEqual([name for name in found if "tele" in name], [])

    def test_other_playwright_servers_are_named_and_nothing_else_is_printed(self):
        self.install()
        self.claude_config(
            {
                "mcpServers": {
                    "pw": {"command": "npx", "args": ["@playwright/mcp@latest"], "env": {"API_KEY": "LEAK-ONE"}},
                    "uvthing": {"command": "uvx", "args": ["thing"]},
                },
                "projects": {"/somewhere": {"mcpServers": {"browser2": {"command": "playwright-mcp"}, "outfitter-browser": mcp_json(self.state_dir)}}},
                "oauthAccount": {"emailAddress": "LEAK-TWO"},
            }
        )
        result, found = self.checks()
        item = found["playwright-servers"]
        self.assertEqual((item["status"], item["fix"]), ("info", None))
        self.assertIn("pw", item["detail"])
        self.assertIn("browser2", item["detail"])
        self.assertNotIn("uvthing", item["detail"])
        self.assertNotIn("outfitter-browser,", item["detail"])
        self.assertIn(PREFIX, item["detail"])
        self.assertNotIn("LEAK", result.stdout)
        self.assertEqual(result.returncode, 0)

    def test_an_unreadable_claude_configuration_is_information(self):
        self.install()
        self.claude_json.write_text("{")
        result, found = self.checks()
        self.assertEqual(found["playwright-servers"]["status"], "info")
        self.assertEqual(result.returncode, 0)


class Workspace(Doctor):
    def setUp(self):
        super().setUp()
        self.project = self.tmp / "project"
        self.project.mkdir()
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        self.root = os.path.realpath(self.project)
        self.command = str(self.tmp / "outfitter")
        self.env["OUTFITTER_COMMAND"] = self.command

    def equip(self, *, mcp=True, rules=RULES[:2], exclude=True, port=None):
        """A project as `outfitter install --scope workspace` leaves it, written by hand."""
        entry = {"rules": list(rules), "exclude": exclude, "hook": f"{self.command} hook session-start"}
        entry["hooks"] = {e: f"{self.command} hook {e}" for e in ("pre-tool-use", "session-end", "notification")}
        config = mcp_json(self.state_dir, port or self.port)
        if mcp:
            entry["mcp"] = workspace.config_hash(config)
        (self.state_dir / "workspaces.json").write_text(json.dumps({"workspaces": {self.root: entry}}))
        self.claude_config({"projects": {self.root: {"mcpServers": {"outfitter-browser": config}}}})
        settings = self.project / ".claude" / "settings.local.json"
        settings.parent.mkdir(exist_ok=True)
        hook = {"hooks": [{"type": "command", "command": entry["hook"], "timeout": 15}]}
        turn = {
            name: [{"matcher": "mcp__outfitter-browser__.*", "hooks": [dict(hook["hooks"][0], command=entry["hooks"][e], timeout=5)]}
                   if e == "pre-tool-use" else {"hooks": [dict(hook["hooks"][0], command=entry["hooks"][e], timeout=5 if e == "session-end" else 10)]}]
            for name, e in (("PreToolUse", "pre-tool-use"), ("SessionEnd", "session-end"), ("Notification", "notification"))
        }
        settings.write_text(json.dumps({"permissions": {"deny": list(rules)}, "hooks": {"SessionStart": [hook], **turn}}))
        (self.project / ".git" / "info" / "exclude").write_text(".claude/settings.local.json\n" if exclude else "")

    def ws(self, *args):
        return self.checks("--scope", "workspace", "--cwd", str(self.project), *args)

    def only_ws_failure(self, name, fix="outfitter install --scope workspace --yes"):
        result, found = self.ws()
        failed = {key for key, item in found.items() if item["status"] == "fail"}
        self.assertEqual(failed, {name}, found)
        self.assertEqual(found[name]["fix"], fix)
        self.assertEqual(result.returncode, 1)
        return found[name]

    def test_an_equipped_project_passes(self):
        self.install()
        self.equip()
        result, found = self.ws()
        self.assertEqual(result.returncode, 0, found)
        self.assertEqual({item["status"] for item in found.values()} - {"ok"}, {"info"})
        self.assertEqual(found["stack-record"]["status"], "info")
        self.assertEqual(found["workflow"]["status"], "info")
        self.assertEqual(
            list(found),
            ["global-install", "project", "mcp", "rule:Read(./.env)", "rule:Read(./.env.*)", "session-hook", "pre-tool-use-hook", "session-end-hook", "notification-hook", "exclude", "stack-record", "project-doctor", "workflow"],
        )
        self.assertIn(self.root, found["project"]["detail"])

    def ws_run_install(self):
        return self.run_cli("install", "--scope", "workspace", "--cwd", str(self.project), "--yes")

    def test_stack_record_states(self):
        self.install()
        self.equip()
        stack = self.project / "TECH_STACK.md"
        stack.write_text("# Tech stack\n")
        fix = "outfitter install --scope workspace --yes"
        self.only_ws_failure("stack-record", fix)
        self.assertEqual(self.ws_run_install().returncode, 0)
        result, found = self.ws()
        self.assertEqual(result.returncode, 0, found)
        self.assertEqual(found["stack-record"]["status"], "ok")
        agents = self.project / "AGENTS.md"
        agents.write_text(agents.read_text().replace("Read it", "Skim it"))  # an edited block is not linked
        self.only_ws_failure("stack-record", fix)
        agents.write_text("<!-- outfitter:stack -->\nmine\n<!-- /outfitter:stack -->\n")  # foreign markers
        self.only_ws_failure("stack-record", fix)
        stack.unlink()
        result, found = self.ws()
        self.assertEqual((result.returncode, found["stack-record"]["status"]), (0, "info"))

    def test_project_doctor_states(self):
        self.install()
        self.equip()
        result, found = self.ws()
        self.assertEqual((result.returncode, found["project-doctor"]["status"]), (0, "info"))
        script = self.project / "scripts" / "doctor"
        script.parent.mkdir()
        script.write_text("#!/bin/sh\n")
        script.chmod(0o644)
        failure = self.only_ws_failure("project-doctor", "chmod +x scripts/doctor")
        self.assertIn("scripts/doctor", failure["detail"])
        script.chmod(0o755)
        result, found = self.ws()
        self.assertEqual((result.returncode, found["project-doctor"]["status"]), (0, "ok"))

    def test_workspace_scope_runs_no_global_check(self):
        self.install()
        self.equip()
        (self.skill / "SKILL.md").write_text("changed")
        result, _ = self.ws()
        self.assertEqual(result.returncode, 0)

    def test_the_global_install_is_required(self):
        found = self.only_ws_failure("global-install", "outfitter install --yes")
        self.assertIn("not installed", found["detail"])

    def test_a_project_with_no_ledger_entry_fails(self):
        self.install()
        found = self.only_ws_failure("project")
        self.assertIn(self.root, found["detail"])

    def test_a_subfolder_resolves_to_the_project_root(self):
        self.install()
        self.equip()
        sub = self.project / "a" / "b"
        sub.mkdir(parents=True)
        result, found = self.checks("--scope", "workspace", "--cwd", str(sub))
        self.assertEqual(result.returncode, 0, found)

    def test_a_folder_outside_any_repository_is_its_own_project(self):
        self.install()
        plain = self.tmp / "plain"
        plain.mkdir()
        result, found = self.checks("--scope", "workspace", "--cwd", str(plain))
        self.assertIn(os.path.realpath(plain), found["project"]["detail"])
        self.assertEqual(result.returncode, 1)

    def test_the_mcp_server_missing_from_claude_code_fails(self):
        self.install()
        self.equip()
        self.claude_config({"projects": {self.root: {"mcpServers": {}}}})
        self.only_ws_failure("mcp")
        self.claude_json.unlink()
        self.only_ws_failure("mcp")

    def test_the_mcp_server_of_another_project_does_not_count(self):
        self.install()
        self.equip()
        self.claude_config({"projects": {"/elsewhere": {"mcpServers": {"outfitter-browser": mcp_json(self.state_dir, self.port)}}}})
        self.only_ws_failure("mcp")

    def test_a_changed_mcp_server_fails(self):
        self.install()
        self.equip(port=self.port + 1)
        config = mcp_json(self.state_dir, self.port)
        config["env"] = {"SECRET_VALUE": "LEAK-THREE"}
        self.claude_config({"projects": {self.root: {"mcpServers": {"outfitter-browser": config}}}})
        result = self.doctor("--scope", "workspace", "--cwd", str(self.project))
        self.assertNotIn("LEAK", result.stdout)
        self.only_ws_failure("mcp")

    def test_a_missing_deny_rule_fails(self):
        self.install()
        self.equip()
        settings = self.project / ".claude" / "settings.local.json"
        data = json.loads(settings.read_text())
        data["permissions"]["deny"] = ["Read(./.env)"]
        settings.write_text(json.dumps(data))
        found = self.only_ws_failure("rule:Read(./.env.*)")
        self.assertIn("Read(./.env.*)", found["detail"])
        settings.unlink()
        _, all_checks = self.ws()
        self.assertEqual(all_checks["rule:Read(./.env)"]["status"], "fail")

    def test_an_unreadable_settings_file_fails_every_rule(self):
        self.install()
        self.equip()
        (self.project / ".claude" / "settings.local.json").write_text("{")
        _, found = self.ws()
        self.assertEqual({k for k, v in found.items() if v["status"] == "fail"}, {"rule:Read(./.env)", "rule:Read(./.env.*)", "session-hook", "pre-tool-use-hook", "session-end-hook", "notification-hook"})

    def test_a_missing_exclude_line_fails(self):
        self.install()
        self.equip()
        (self.project / ".git" / "info" / "exclude").write_text("other\n")
        self.only_ws_failure("exclude")

    def test_what_the_ledger_does_not_record_is_not_checked(self):
        self.install()
        self.equip(mcp=False, rules=[], exclude=False)
        self.claude_config({})
        result, found = self.ws()
        self.assertEqual(result.returncode, 0, found)
        self.assertNotIn("exclude", found)

    def test_an_invalid_ledger_fails_without_a_traceback(self):
        self.install()
        (self.state_dir / "workspaces.json").write_text("{")
        result, found = self.ws()
        self.assertEqual(found["project"]["status"], "fail")
        self.assertEqual(result.returncode, 1)

    def test_cwd_must_be_a_folder(self):
        result = self.run_cli("doctor", "--scope", "workspace", "--cwd", str(self.tmp / "nope"))
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertIn("--cwd is not a folder", result.stderr)


class Help(Doctor):
    def test_help_describes_the_command(self):
        result = self.run_cli("doctor", "--help")
        self.assertEqual(result.returncode, 0)
        for word in ("--scope", "--cwd", "--json", "changes nothing"):
            self.assertIn(word, result.stdout)
        self.assertIn("doctor", self.run_cli("--help").stdout)


if __name__ == "__main__":
    unittest.main()


class ConfigFile(Doctor):
    """Where doctor reads Claude Code's configuration: its own override, then
    CLAUDE_CONFIG_DIR (Claude Code writes there when it is set), then the home folder."""

    def servers_detail(self):
        self.install()
        result = self.run_cli("doctor", "--json")
        found = {item["check"]: item for item in json.loads(result.stdout)}
        return found["playwright-servers"]["detail"]

    def write_config(self, path, name):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"mcpServers": {name: {"command": "npx", "args": ["@playwright/mcp@latest"]}}}))

    def test_claude_config_dir_is_read_when_set(self):
        config_dir = self.tmp / "claude-config"
        self.write_config(config_dir / ".claude.json", "pw-in-config-dir")
        self.write_config(self.home / ".claude.json", "pw-in-home")
        del self.env["OUTFITTER_CLAUDE_JSON"]
        self.env["CLAUDE_CONFIG_DIR"] = str(config_dir)
        detail = self.servers_detail()
        self.assertIn("pw-in-config-dir", detail)
        self.assertNotIn("pw-in-home", detail)

    def test_the_home_folder_is_read_without_claude_config_dir(self):
        self.write_config(self.home / ".claude.json", "pw-in-home")
        del self.env["OUTFITTER_CLAUDE_JSON"]
        self.env.pop("CLAUDE_CONFIG_DIR", None)
        self.assertIn("pw-in-home", self.servers_detail())

    def test_outfitter_claude_json_wins_over_claude_config_dir(self):
        config_dir = self.tmp / "claude-config"
        self.write_config(config_dir / ".claude.json", "pw-in-config-dir")
        self.write_config(self.claude_json, "pw-override")
        self.env["CLAUDE_CONFIG_DIR"] = str(config_dir)
        detail = self.servers_detail()
        self.assertIn("pw-override", detail)
        self.assertNotIn("pw-in-config-dir", detail)
