import fcntl
import json
import os
import subprocess
import time
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone

from outfitter import actions, hook
from outfitter import paths as paths_module
from tests.stand_ins import GitHub
from tests.test_hook import Hooked

ACCOUNTS = "user" + "s"
SCOPE_FIX = "gh auth refresh -h github.com -s user"


def item(name, gross, sku="Actions Linux", product="actions"):
    return {
        "date": "2026-12-01T00:00:00Z",
        "product": product,
        "sku": sku,
        "quantity": 10,
        "unitType": "minutes",
        "pricePerUnit": 0.008,
        "grossAmount": gross,
        "discountAmount": 0,
        "netAmount": gross,
        "repositoryName": name,
    }


def stamp(delta=timedelta()):
    return (datetime.now(timezone.utc) - delta).strftime("%Y-%m-%dT%H:%M:%SZ")


class Actions(Hooked):
    def setUp(self):
        super().setUp()
        self.gh = GitHub(self.tmp / "gh-stand-in")
        self.env["OUTFITTER_GH"] = str(self.gh.executable)

    def actions(self, *args):
        return self.run_cli("actions", *args)

    def record_file(self):
        return self.state_dir / "actions.json"

    def record(self):
        return json.loads(self.record_file().read_text())

    def usage(self, **fixture):
        """Private repositories barmeter (owner1) and outfit-x (owner1); a public one; one that is gone."""
        self.gh.set(**fixture)

    def at(self, gross, plan="free"):
        """Usage of `gross` dollars by two private repositories of the account, a public one with a lot
        more, and a repository that no longer exists."""
        self.gh.set(
            plan=plan,
            usage=[
                item("barmeter", gross / 2),
                item("outfit-x", gross / 2),
                item("showcase", 50.0),
                item("deleted-one", 0.0),
                item("barmeter", 99.0, product="copilot"),
            ],
            private={"barmeter": True, "outfit-x": True, "showcase": False},
        )

    def repo(self, name, url):
        """An equipped project: a git repository with that origin, listed in the ledger."""
        folder = self.tmp / name
        folder.mkdir()
        subprocess.run(["git", "init", "-q", str(folder)], check=True)
        if url:
            subprocess.run(["git", "-C", str(folder), "remote", "add", "origin", url], check=True)
        root = str(folder.resolve())
        entries = json.loads(self.ledger.read_text())["workspaces"] if self.ledger.exists() else {}
        entries[root] = {}
        self.state_dir.mkdir(exist_ok=True)
        self.ledger.write_text(json.dumps({"workspaces": entries}))
        return root

    def equipped_set(self):
        self.repo("barmeter", "https://github.com/owner1/barmeter.git")
        self.repo("outfit-x", "git@github.com:owner1/outfit-x.git")
        self.repo("showcase", "https://github.com/owner1/showcase")
        self.repo("partner", "https://github.com/BetaMOA/partner-app.git")
        self.repo("local-only", None)


class Status(Actions):
    def test_text_shows_the_percentage_the_total_and_each_repository(self):
        self.at(6.0)
        result = self.actions("status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        lines = result.stdout.splitlines()
        self.assertIn("50%", lines[0])
        self.assertIn("$6.00 of $12", lines[0])
        text = result.stdout
        self.assertRegex(text, r"barmeter\s+private\s+\$3\.00")
        self.assertRegex(text, r"outfit-x\s+private\s+\$3\.00")
        self.assertRegex(text, r"showcase\s+public\s+\$50\.00")
        self.assertRegex(text, r"deleted-one\s+private\s+\$0\.00")
        self.assertNotIn("copilot", text)

    def test_it_asks_for_this_months_usage_of_the_signed_in_account(self):
        self.at(1.0)
        self.assertEqual(self.actions("status").returncode, 0)
        now = datetime.now(timezone.utc)
        paths = [c[1] for c in self.gh.calls() if c[:1] == ["api"]]
        self.assertIn("/user", paths)
        self.assertIn(f"/{ACCOUNTS}/owner1/settings/billing/usage?year={now.year}&month={now.month}", paths)
        self.assertEqual(self.gh.writes(), [])

    def test_only_private_repositories_count_and_a_repository_that_is_gone_counts(self):
        self.at(6.0)
        self.gh.set(usage=[item("showcase", 50.0), item("deleted-one", 3.0), item("barmeter", 1.0)])
        data = json.loads(self.actions("status", "--json").stdout)
        self.assertEqual(data["private_gross"], 4.0)
        names = {r["name"]: r for r in data["repositories"]}
        self.assertEqual(names["deleted-one"], {"name": "deleted-one", "private": True, "gross": 3.0})
        self.assertFalse(names["showcase"]["private"])

    def test_json_carries_every_field(self):
        self.at(6.0)
        (self.state_dir).mkdir(exist_ok=True)
        self.record_file().write_text(json.dumps({"runners_off": {"owner1/barmeter": {"at": stamp(), "percent": 96.0}}}))
        result = self.actions("status", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(
            {k: data[k] for k in ("login", "plan", "included", "private_gross", "percent", "threshold")},
            {"login": "owner1", "plan": "free", "included": 12, "private_gross": 6.0, "percent": 50.0, "threshold": 95},
        )
        self.assertEqual(
            sorted(data["repositories"], key=lambda r: r["name"]),
            [
                {"name": "barmeter", "private": True, "gross": 3.0},
                {"name": "deleted-one", "private": True, "gross": 0.0},
                {"name": "outfit-x", "private": True, "gross": 3.0},
                {"name": "showcase", "private": False, "gross": 50.0},
            ],
        )
        self.assertEqual(data["runners_off"], ["owner1/barmeter"])

    def test_the_pro_plan_includes_18_dollars(self):
        self.at(9.0, plan="pro")
        data = json.loads(self.actions("status", "--json").stdout)
        self.assertEqual((data["included"], data["percent"]), (18, 50.0))

    def test_an_unknown_plan_needs_included(self):
        self.at(9.0, plan="team")
        result = self.actions("status")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("team", result.stderr)
        self.assertIn("--included", result.stderr)
        data = json.loads(self.actions("status", "--json", "--included", "36").stdout)
        self.assertEqual((data["plan"], data["included"], data["percent"]), ("team", 36, 25.0))

    def test_included_overrides_the_plans_amount(self):
        self.at(6.0)
        data = json.loads(self.actions("status", "--json", "--included", "24").stdout)
        self.assertEqual((data["included"], data["percent"]), (24, 25.0))

    def test_a_token_without_the_user_scope_is_told_how_to_get_it(self):
        self.at(6.0)
        self.gh.set(scope=False)
        result = self.actions("status")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn(SCOPE_FIX, result.stderr)

    def test_a_missing_gh_is_told_how_to_install_it(self):
        self.env["OUTFITTER_GH"] = str(self.tmp / "nowhere" / "gh")
        result = self.actions("status")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("gh", result.stderr)
        self.assertIn("brew install gh", result.stderr)

    def test_a_gh_that_is_not_signed_in_is_told_to_sign_in(self):
        self.gh.set(signed_in=False)
        result = self.actions("status")
        self.assertEqual(result.returncode, 1)
        self.assertIn("gh auth login", result.stderr)

    def test_a_bad_included_is_a_usage_error(self):
        result = self.actions("status", "--included", "0")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--included", result.stderr)

    def test_help_describes_the_commands_and_options(self):
        text = self.actions("--help").stdout
        for word in ("status", "apply"):
            self.assertIn(word, text)
        text = self.actions("status", "--help").stdout
        for word in ("--json", "--included", "free", "pro"):
            self.assertIn(word, text)
        text = self.actions("apply", "--help").stdout
        for word in ("--threshold", "--dry-run", "RUNNERS"):
            self.assertIn(word, text)
        self.assertIn("actions", self.run_cli("--help").stdout)


class Apply(Actions):
    def test_at_the_threshold_it_turns_the_runners_off_on_our_private_repositories_only(self):
        self.at(11.4)  # 95%
        self.equipped_set()
        result = self.actions("apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            sorted(self.gh.variables().items()), [("owner1/barmeter", "off"), ("owner1/outfit-x", "off")]
        )
        self.assertEqual(
            sorted(c[-1] for c in self.gh.writes()), ["owner1/barmeter", "owner1/outfit-x"]
        )
        for call in self.gh.writes():
            self.assertEqual(call[:6], ["variable", "set", "RUNNERS", "--body", "off", "--repo"])
        out = result.stdout
        self.assertIn("95", out.splitlines()[0])
        self.assertRegex(out, r"RUNNERS=off on owner1/barmeter")
        self.assertRegex(out, r"RUNNERS=off on owner1/outfit-x")
        self.assertRegex(out, r"owner1/showcase.*public")
        self.assertRegex(out, r"BetaMOA/partner-app.*another account")
        self.assertRegex(out, r"local-only.*no GitHub remote")
        record = self.record()
        self.assertEqual(sorted(record["runners_off"]), ["owner1/barmeter", "owner1/outfit-x"])
        entry = record["runners_off"]["owner1/barmeter"]
        self.assertEqual(entry["percent"], 95.0)
        self.assertRegex(entry["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertRegex(record["checked"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_exactly_the_threshold_counts_though_the_daily_items_do_not_add_up_exactly(self):
        # Three days of $3.80 add up to 11.399999999999999 in floating point: still 95% of $12.
        self.gh.set(
            plan="free",
            usage=[item("barmeter", 3.8), item("barmeter", 3.8), item("barmeter", 3.8)],
            private={"barmeter": True},
        )
        self.repo("barmeter", "https://github.com/owner1/barmeter.git")
        result = self.actions("apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.gh.variables(), {"owner1/barmeter": "off"})
        self.assertEqual(self.record()["runners_off"]["owner1/barmeter"]["percent"], 95.0)

    def test_an_ssh_url_origin_is_ours_too(self):
        self.at(11.4)
        self.repo("outfit-x", "ssh://git@github.com/owner1/outfit-x.git")
        result = self.actions("apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.gh.variables(), {"owner1/outfit-x": "off"})
        self.assertRegex(result.stdout, r"RUNNERS=off on owner1/outfit-x")

    def test_below_the_threshold_nothing_is_turned_off(self):
        self.at(11.3)  # 94.2%
        self.equipped_set()
        result = self.actions("apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.gh.writes(), [])
        self.assertEqual(self.record().get("runners_off", {}), {})
        self.assertIn("94", result.stdout.splitlines()[0])

    def test_the_threshold_is_an_option(self):
        self.at(6.0)
        self.equipped_set()
        self.assertEqual(self.actions("apply", "--threshold", "60").returncode, 0)
        self.assertEqual(self.gh.writes(), [])
        self.assertEqual(self.actions("apply", "--threshold", "50").returncode, 0)
        self.assertEqual(len(self.gh.writes()), 2)

    def test_a_new_month_turns_them_back_on_but_only_where_outfitter_turned_them_off(self):
        self.at(0.5)
        self.equipped_set()
        self.gh.set(variables={"owner1/barmeter": "off", "owner1/outfit-x": "off", "owner1/showcase": "off"})
        self.state_dir.mkdir(exist_ok=True)
        self.record_file().write_text(
            json.dumps({"runners_off": {"owner1/barmeter": {"at": stamp(timedelta(days=20)), "percent": 96.0}}})
        )
        result = self.actions("apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.gh.variables(), {"owner1/barmeter": "on", "owner1/outfit-x": "off", "owner1/showcase": "off"}
        )
        self.assertEqual([c[-1] for c in self.gh.writes()], ["owner1/barmeter"])
        self.assertEqual(self.gh.writes()[0][4], "on")
        self.assertRegex(result.stdout, r"RUNNERS=on on owner1/barmeter")
        self.assertEqual(self.record()["runners_off"], {})

    def test_a_repository_that_could_not_be_turned_back_on_stays_in_the_record(self):
        self.at(0.5)
        self.gh.set(refuse=["owner1/barmeter"], variables={"owner1/barmeter": "off", "owner1/outfit-x": "off"})
        self.state_dir.mkdir(exist_ok=True)
        old = {"at": stamp(timedelta(days=20)), "percent": 96.0}
        self.record_file().write_text(json.dumps({"runners_off": {"owner1/barmeter": old, "owner1/outfit-x": old}}))
        result = self.actions("apply")
        self.assertEqual(result.returncode, 1)
        self.assertIn("owner1/barmeter", result.stderr)
        self.assertEqual(sorted(self.record()["runners_off"]), ["owner1/barmeter"])
        self.assertEqual(self.gh.variables()["owner1/outfit-x"], "on")

    def test_a_variable_the_owner_turned_off_by_hand_is_left_alone_and_not_recorded(self):
        self.at(11.6)
        self.equipped_set()
        self.gh.set(variables={"owner1/barmeter": "off"})
        result = self.actions("apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([c[-1] for c in self.gh.writes()], ["owner1/outfit-x"])
        self.assertEqual(sorted(self.record()["runners_off"]), ["owner1/outfit-x"])
        self.assertRegex(result.stdout, r"owner1/barmeter.*already off")

    def test_a_repository_already_recorded_is_not_set_again(self):
        self.at(11.6)
        self.equipped_set()
        self.state_dir.mkdir(exist_ok=True)
        before = {"at": stamp(timedelta(hours=9)), "percent": 95.5}
        self.record_file().write_text(json.dumps({"runners_off": {"owner1/barmeter": before}}))
        self.gh.set(variables={"owner1/barmeter": "off"})
        self.assertEqual(self.actions("apply").returncode, 0)
        self.assertEqual([c[-1] for c in self.gh.writes()], ["owner1/outfit-x"])
        self.assertEqual(self.record()["runners_off"]["owner1/barmeter"], before)

    def test_a_refused_change_is_reported_and_not_recorded(self):
        self.at(11.6)
        self.equipped_set()
        self.gh.set(refuse=["owner1/barmeter"])
        result = self.actions("apply")
        self.assertEqual(result.returncode, 1)
        self.assertIn("owner1/barmeter", result.stderr)
        self.assertEqual(sorted(self.record()["runners_off"]), ["owner1/outfit-x"])

    def test_dry_run_changes_nothing_at_the_threshold(self):
        self.at(11.6)
        self.equipped_set()
        result = self.actions("apply", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.gh.writes(), [])
        self.assertFalse(self.record_file().exists())
        self.assertRegex(result.stdout, r"would.*owner1/barmeter")
        self.assertRegex(result.stdout, r"owner1/showcase.*public")

    def test_dry_run_changes_nothing_when_restoring(self):
        self.at(0.5)
        self.state_dir.mkdir(exist_ok=True)
        text = json.dumps({"runners_off": {"owner1/barmeter": {"at": stamp(timedelta(days=20)), "percent": 96.0}}})
        self.record_file().write_text(text)
        self.gh.set(variables={"owner1/barmeter": "off"})
        result = self.actions("apply", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.gh.writes(), [])
        self.assertEqual(self.record_file().read_text(), text)
        self.assertRegex(result.stdout, r"would.*owner1/barmeter")

    def test_without_the_scope_it_changes_nothing_and_says_how_to_get_it(self):
        self.at(11.6)
        self.equipped_set()
        self.gh.set(scope=False)
        result = self.actions("apply")
        self.assertEqual(result.returncode, 1)
        self.assertIn(SCOPE_FIX, result.stderr)
        self.assertEqual(self.gh.writes(), [])
        self.assertFalse(self.record_file().exists())

    def test_an_unknown_plan_needs_included_for_apply_too(self):
        self.at(11.6, plan="team")
        self.equipped_set()
        result = self.actions("apply")
        self.assertEqual(result.returncode, 1)
        self.assertIn("--included", result.stderr)
        self.assertEqual(self.gh.writes(), [])

    def test_a_bad_threshold_is_a_usage_error(self):
        for value in ("0", "101", "abc"):
            result = self.actions("apply", "--threshold", value)
            self.assertEqual(result.returncode, 2, value)
            self.assertIn("--threshold", result.stderr)


class RunnersStep(Actions):
    def test_the_step_is_last_and_automatic_by_default(self):
        from outfitter import workflow

        self.assertEqual(workflow.STEPS[-1], "runners")
        self.assertIn("95%", workflow.MEANING["runners"])
        data = json.loads(self.run_cli("workflow", "show", "--json").stdout)
        self.assertEqual(list(data["steps"])[-1], "runners")
        self.assertEqual(data["steps"]["runners"], {"state": "automatic", "configured": "automatic"})
        self.assertIn("runners", self.run_cli("workflow", "show").stdout.splitlines()[-1])

    def test_it_can_be_set_and_unknown_keys_are_still_ignored(self):
        self.install_global()
        self.assertEqual(self.run_cli("workflow", "set", "runners", "ask").returncode, 0)
        self.assertEqual(json.loads((self.state_dir / "workflow.json").read_text())["defaults"]["runners"], "ask")
        data = json.loads(self.run_cli("workflow", "show", "--json").stdout)
        self.assertEqual(data["steps"]["runners"]["state"], "ask")
        (self.state_dir / "workflow.json").write_text(json.dumps({"defaults": {"runners": "off", "bogus": "ask"}}))
        data = json.loads(self.run_cli("workflow", "show", "--json").stdout)
        self.assertEqual(data["steps"]["runners"]["state"], "off")
        self.assertNotIn("bogus", data["steps"])

    def test_the_install_flag_accepts_it_and_the_screen_lists_it(self):
        from outfitter import answers, screens, workflow

        self.assertEqual(answers.parse_workflow(["runners=off"]), {"runners": "off"})
        screen = screens.workflow_screen("Workflow", dict.fromkeys(workflow.STEPS, "automatic"), {"signalbox": True, "porchlight": True})
        widget = screen.make({})
        self.assertIn("runners", [item.value for item in widget.items])


class Remembered(Actions):
    """session_note never touches the network: it reads the record and starts a refresh behind it."""

    def setUp(self):
        super().setUp()
        self.spawned = []
        patch = mock.patch.dict(os.environ, {"OUTFITTER_COMMAND": "/opt/stand-in/outfitter"})
        patch.start()
        self.addCleanup(patch.stop)
        self.paths = paths_module.Paths(str(self.state_dir), str(self.tmp / "skills"), str(self.tmp / "assets"))
        self.state_dir.mkdir(exist_ok=True)

    def note(self, state="automatic"):
        return actions.session_note(self.paths, state, spawn=self.spawned.append)

    def remember(self, age, **last):
        self.record_file().write_text(json.dumps({"checked": stamp(age), "last": last or {"percent": 6.0, "included": 12}}))

    def test_a_fresh_record_gives_the_remembered_note_and_starts_nothing(self):
        self.remember(timedelta(hours=1), percent=96.0, included=12)
        self.assertEqual(
            self.note(), "Actions at 96% of $12: runners skipped, merges rely on the local checks"
        )
        self.assertEqual(
            self.note("ask"), "Actions at 96% of $12: ask the person before running outfitter actions apply"
        )
        self.assertEqual(self.spawned, [])
        self.assertEqual(self.gh.calls(), [])

    def test_no_record_says_it_is_being_checked_and_starts_one_refresh(self):
        self.assertEqual(self.note("ask"), "Actions usage being checked")
        self.assertEqual(self.spawned, [f"{hook.command_path()} actions refresh --state ask"])
        self.assertIn("/opt/stand-in/outfitter", self.spawned[0])
        self.assertEqual(self.gh.calls(), [])
        self.assertFalse(self.record_file().exists())

    def test_a_record_without_a_figure_counts_as_no_record(self):
        self.record_file().write_text(json.dumps({"runners_off": {}}))
        self.assertEqual(self.note(), "Actions usage being checked")
        self.assertEqual(len(self.spawned), 1)

    def test_a_stale_record_shows_its_figure_and_starts_one_refresh(self):
        self.remember(timedelta(hours=7), percent=50.0, included=12)
        self.assertEqual(self.note(), "Actions at 50% of $12")
        self.assertEqual(self.spawned, [f"{hook.command_path()} actions refresh --state automatic"])
        self.assertEqual(self.gh.calls(), [])

    def test_the_started_refresh_carries_nothing_from_the_ledger(self):
        self.repo("strange-origin", "https://github.com/owner1/$(touch pwned);x.git")
        self.assertEqual(self.note(), "Actions usage being checked")
        self.assertEqual(self.spawned, [f"{hook.command_path()} actions refresh --state automatic"])

    def test_a_remembered_failure_is_shown_too(self):
        self.remember(timedelta(hours=1), unknown="timed out reading GitHub")
        self.assertEqual(self.note(), "Actions usage unknown: timed out reading GitHub")
        self.assertEqual(self.spawned, [])

    def test_it_never_raises(self):
        self.record_file().write_text("{ nope")
        self.assertIn("Actions usage unknown", self.note())
        self.assertEqual(self.spawned, [])
        self.assertEqual(self.record_file().read_text(), "{ nope")
        self.record_file().write_text(json.dumps({"checked": stamp(), "last": {"percent": "x"}}))
        self.assertIn("Actions usage unknown", self.note())
        self.record_file().unlink()

        def broken(command):
            raise OSError("no processes")

        self.assertEqual(actions.session_note(self.paths, "automatic", spawn=broken), "Actions usage being checked")

    def test_the_default_spawner_detaches_from_the_session(self):
        with mock.patch.object(actions.subprocess, "Popen") as popen:
            actions._spawn("outfitter actions refresh --state ask")
        args, kwargs = popen.call_args
        self.assertEqual(args[0], "outfitter actions refresh --state ask")
        self.assertTrue(kwargs["shell"])
        self.assertTrue(kwargs["start_new_session"])
        for name in ("stdin", "stdout", "stderr"):
            self.assertEqual(kwargs[name], subprocess.DEVNULL)


class Refresh(Actions):
    def refresh(self, state="automatic", **env):
        return self.run_cli("actions", "refresh", "--state", state, env={**self.env, **env})

    def test_automatic_applies_and_writes_the_record(self):
        self.at(11.6)
        self.repo("barmeter", "https://github.com/owner1/barmeter.git")
        result = self.refresh()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertEqual(self.gh.variables(), {"owner1/barmeter": "off"})
        record = self.record()
        self.assertRegex(record["checked"], r"^\d{4}-")
        self.assertEqual(record["last"], {"percent": 96.67, "included": 12})
        self.assertEqual(list(record["runners_off"]), ["owner1/barmeter"])

    def test_ask_only_reads_and_writes_the_figure(self):
        self.at(11.6)
        self.repo("barmeter", "https://github.com/owner1/barmeter.git")
        self.assertEqual(self.refresh("ask").returncode, 0)
        self.assertEqual(self.gh.writes(), [])
        record = self.record()
        self.assertEqual(record["last"], {"percent": 96.67, "included": 12})
        self.assertNotIn("runners_off", record)

    def test_a_held_lock_means_it_does_nothing(self):
        self.at(11.6)
        self.state_dir.mkdir(exist_ok=True)
        with open(str(self.record_file()) + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = self.refresh()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertEqual(self.gh.calls(), [])
        self.assertFalse(self.record_file().exists())
        self.assertEqual(self.refresh().returncode, 0)  # the lock is free again
        self.assertTrue(self.record_file().exists())

    def test_a_record_that_became_fresh_while_it_waited_is_not_checked_again(self):
        self.at(0.24)
        self.assertEqual(self.refresh().returncode, 0)
        calls = len(self.gh.calls())
        self.assertEqual(self.refresh().returncode, 0)
        self.assertEqual(len(self.gh.calls()), calls)

    def test_a_timeout_is_remembered(self):
        self.at(0.24)
        self.gh.set(hang=True)
        started = time.monotonic()
        result = self.refresh(OUTFITTER_ACTIONS_TIMEOUT="1")
        self.assertLess(time.monotonic() - started, 8)
        self.assertEqual(result.returncode, 0)
        self.assertIn("timed out", self.record()["last"]["unknown"])

    def test_another_failure_is_not_remembered(self):
        self.at(0.24)
        self.gh.set(scope=False)
        result = self.refresh()
        self.assertEqual(result.returncode, 0)
        self.assertFalse(self.record_file().exists())

    def test_it_says_it_is_the_hooks_and_needs_a_state(self):
        self.assertRegex(self.actions("--help").stdout, r"refresh\s+Used by the session-start hook")
        self.assertEqual(self.run_cli("actions", "refresh").returncode, 2)
        self.assertEqual(self.run_cli("actions", "refresh", "--state", "off").returncode, 2)
        self.assertIn("hook", self.run_cli("actions", "refresh", "--help").stdout)


class SessionStart(Actions):
    """The hook itself: it prints the remembered figure at once and starts a refresh behind it."""

    def setUp(self):
        super().setUp()
        self.equip()

    def started(self, wait=3.0):
        log = self.bin / "outfitter.log"
        deadline = time.monotonic() + wait
        while not log.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        return log.read_text().splitlines() if log.exists() else []

    def line(self, **env):
        result = self.hook_raw(**env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return next(l for l in result.stdout.splitlines() if l.startswith("Workflow: "))

    def test_without_a_record_the_line_says_so_and_a_refresh_starts(self):
        self.at(0.24)
        started = time.monotonic()
        self.assertTrue(self.line().endswith("runners automatic (Actions usage being checked)"))
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(self.started(), ["actions refresh --state automatic"])
        self.assertEqual(self.gh.calls(), [])

    def test_ask_starts_an_ask_refresh(self):
        self.run_cli("workflow", "set", "runners", "ask")
        self.line()
        self.assertEqual(self.started(), ["actions refresh --state ask"])

    def test_a_fresh_record_is_shown_and_nothing_starts(self):
        self.state_dir.mkdir(exist_ok=True)
        self.record_file().write_text(json.dumps({"checked": stamp(), "last": {"percent": 2.0, "included": 12}}))
        self.assertIn("runners automatic (Actions at 2% of $12)", self.line())
        self.assertEqual(self.started(wait=0.5), [])

    def test_off_does_nothing(self):
        self.run_cli("workflow", "set", "runners", "off")
        self.assertTrue(self.line().endswith("runners off"))
        self.assertEqual(self.started(wait=0.5), [])
        self.assertEqual(self.gh.calls(), [])
        self.assertFalse(self.record_file().exists())

    def test_a_broken_record_is_reported_and_the_hook_exits_0(self):
        self.state_dir.mkdir(exist_ok=True)
        self.record_file().write_text("{ nope")
        self.assertIn("Actions usage unknown", self.line())
        self.assertEqual(self.record_file().read_text(), "{ nope")


if __name__ == "__main__":
    unittest.main()
