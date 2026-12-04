import json
import os
import stat
import subprocess
import unittest

from outfitter import cdp
from tests.stand_ins import DevTools
from tests.test_secrets import NOT_INSTALLED, NOT_RUNNING, Secrets

PEM = b"-----BEGIN PRIVATE KEY-----\nMIGTAgEA\nFAKE-LINE-TWO\n-----END PRIVATE KEY-----\n"
IGNORED = "is not ignored by git"


class Download(Secrets):
    def setUp(self):
        super().setUp()
        self.dest = self.work / "AuthKey.p8"

    def download(self, *extra, to=None, timeout="2", click="#get"):
        return self.run_cli(
            "secret", "download", "--click", click, "--to", str(to or self.dest), "--timeout", timeout, *extra
        )

    def behaviors(self):
        return [p for m, p in self.devtools.browser_calls if m == "Browser.setDownloadBehavior"]

    def assert_cleaned_up(self):
        """The browser was handed back its default behavior and the temporary folder is gone."""
        behaviors = self.behaviors()
        self.assertEqual(behaviors[-1].get("behavior"), "default", behaviors)
        for call in behaviors:
            folder = call.get("downloadPath")
            if folder:
                self.assertFalse(os.path.exists(folder), folder)
        self.assertEqual(list(self.state_dir.glob("download*")), [])

    def assert_nothing_started(self):
        self.assertEqual(self.devtools.browser_calls, [])
        self.assertFalse(os.path.lexists(self.dest))


class Preconditions(Download):
    def test_it_needs_the_global_install(self):
        result = self.download()
        self.assertEqual((result.returncode, result.stdout, result.stderr.strip()), (1, "", NOT_INSTALLED))

    def test_it_needs_the_running_browser(self):
        self.install()
        result = self.download()
        self.assertEqual((result.returncode, result.stdout, result.stderr.strip()), (1, "", NOT_RUNNING))
        self.assert_nothing_started()

    def test_the_timeout_must_be_positive(self):
        self.start_browser()
        self.assertEqual(self.download(timeout="0").returncode, 2)


class Destination(Download):
    def setUp(self):
        super().setUp()
        self.start_browser()
        self.devtools.add_page("https://dash.example/keys")
        self.devtools.add_download("#get", content=PEM)

    def test_an_existing_destination_is_refused_and_left_alone(self):
        self.dest.write_text("mine")
        result = self.download()
        self.assertEqual(result.returncode, 1)
        self.assertIn("already exists", result.stderr)
        self.assertEqual(self.dest.read_text(), "mine")
        self.assertEqual(self.devtools.browser_calls, [])

    def test_a_symbolic_link_destination_is_refused(self):
        target = self.work / "elsewhere"
        self.dest.symlink_to(target)
        result = self.download()
        self.assertEqual(result.returncode, 1)
        self.assertIn("symbolic link", result.stderr)
        self.assertFalse(target.exists())
        self.assertEqual(self.devtools.browser_calls, [])

    def test_a_symbolic_link_folder_is_refused(self):
        real = self.tmp / "real"
        real.mkdir()
        link = self.tmp / "link"
        link.symlink_to(real)
        result = self.download(to=link / "AuthKey.p8")
        self.assertEqual(result.returncode, 1)
        self.assertIn("symbolic link", result.stderr)
        self.assertEqual(list(real.iterdir()), [])
        self.assertEqual(self.devtools.browser_calls, [])

    def test_a_missing_folder_is_refused(self):
        result = self.download(to=self.work / "nope" / "AuthKey.p8")
        self.assertEqual(result.returncode, 1)
        self.assertIn("does not exist", result.stderr)
        self.assertFalse((self.work / "nope").exists())
        self.assertEqual(self.devtools.browser_calls, [])

    def test_a_relative_destination_resolves_from_the_current_folder(self):
        from outfitter.cli import BOOT
        from tests.test_installer import ROOT

        result = subprocess.run(
            [os.sys.executable, "-I", "-c", BOOT, str(ROOT), "secret", "download", "--click", "#get", "--to", "rel.p8", "--timeout", "2"],
            cwd=self.work,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            env=self.env,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.work / "rel.p8").read_bytes(), PEM)
        self.assertIn(str(self.work / "rel.p8"), result.stdout)


class Saving(Download):
    def setUp(self):
        super().setUp()
        self.start_browser()
        self.page = self.devtools.add_page("https://dash.example/keys?session=ABC")
        self.devtools.add_download("#get", filename="AuthKey_ABC123.p8", content=PEM)

    def test_it_saves_the_file_at_0600_and_never_prints_its_content(self):
        result = self.download()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"Saved AuthKey_ABC123.p8 to {self.dest} (mode 0600, {len(PEM)} bytes).\n")
        self.assertEqual(result.stderr, "")
        self.assertEqual(self.dest.read_bytes(), PEM)
        self.assertEqual(stat.S_IMODE(self.dest.stat().st_mode), 0o600)
        for line in (b"MIGTAgEA", b"FAKE-LINE-TWO"):
            self.assertNotIn(line, (result.stdout + result.stderr).encode())
        self.assertEqual(self.keychain.items(), {})
        self.assert_cleaned_up()

    def test_the_browser_gets_a_private_folder_inside_the_state_folder_and_events(self):
        self.assertEqual(self.download().returncode, 0)
        first = self.behaviors()[0]
        self.assertEqual(first["behavior"], "allowAndName")
        self.assertIs(first["eventsEnabled"], True)
        self.assertTrue(first["downloadPath"].startswith(str(self.state_dir) + os.sep), first)
        self.assertEqual(self.devtools.folder_modes, [0o700])
        self.assertEqual(len(self.behaviors()), 2)

    def test_the_selector_is_clicked_as_a_json_literal(self):
        selector = 'a"]; alert(1); //'
        self.devtools.add_download(selector, content=PEM)
        self.assertEqual(self.download(click=selector).returncode, 0)
        expression = self.devtools.expressions[-1][1]
        self.assertTrue(expression.endswith("(" + json.dumps(selector) + ")"), expression)
        self.assertEqual(self.page.clicked, [selector])

    def test_it_clicks_on_the_page_that_matches_url(self):
        other = self.devtools.add_page("https://other.example/")
        self.devtools.pages.insert(0, self.devtools.pages.pop())  # the other page is first
        result = self.download("--url", "dash.example")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.page.clicked, ["#get"])
        self.assertEqual(other.clicked, [])

    def test_no_page_matching_url_is_an_error_and_nothing_starts(self):
        result = self.download("--url", "nowhere.example")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no open page matches --url", result.stderr)
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.devtools.browser_calls, [])

    def test_an_element_that_is_not_there_is_an_error_and_the_browser_is_restored(self):
        result = self.download(click="#missing")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no element matches --click", result.stderr)
        self.assertFalse(self.dest.exists())
        self.assert_cleaned_up()

    def test_a_destination_in_a_git_repository_that_is_not_ignored_warns(self):
        subprocess.run(["git", "init", "-q", str(self.work)], check=True)
        result = self.download()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"{self.dest} {IGNORED}", result.stderr)
        self.assertNotIn("MIGTAgEA", result.stderr)

    def test_an_ignored_destination_does_not_warn(self):
        subprocess.run(["git", "init", "-q", str(self.work)], check=True)
        (self.work / ".gitignore").write_text("*.p8\n")
        result = self.download()
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_a_suggested_name_with_control_characters_or_a_path_is_printed_as_a_plain_name(self):
        self.devtools.add_download("#get", filename="../../etc/pa\x1b[31mss.p8", content=PEM)
        result = self.download()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("\x1b", result.stdout)
        self.assertNotIn("../", result.stdout)
        self.assertEqual(self.dest.read_bytes(), PEM)


class Failures(Download):
    def setUp(self):
        super().setUp()
        self.start_browser()
        self.devtools.add_page("https://dash.example/keys")

    def test_a_canceled_download_fails_and_cleans_up(self):
        self.devtools.add_download("#get", outcome="canceled")
        result = self.download()
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("the download was canceled", result.stderr)
        self.assertFalse(self.dest.exists())
        self.assert_cleaned_up()

    def test_a_download_that_never_finishes_times_out_and_cleans_up(self):
        self.devtools.add_download("#get", outcome="never")
        result = self.download(timeout="1")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertEqual(result.stderr.strip(), "the download did not finish within 1 seconds")
        self.assertFalse(self.dest.exists())
        self.assert_cleaned_up()

    def test_a_click_that_starts_no_download_times_out(self):
        self.devtools.pages[0].values["#get"] = "x"  # a known element that downloads nothing
        result = self.download(timeout="1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), "the download did not finish within 1 seconds")
        self.assert_cleaned_up()

    def test_errors_never_carry_page_text_and_the_browser_is_still_restored(self):
        self.devtools.add_download("#get", content=PEM)
        self.devtools.fail = "error"
        result = self.download()
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("SECRET", result.stderr + result.stdout)
        self.assertFalse(self.dest.exists())
        self.assert_cleaned_up()

    def test_a_debugger_address_that_is_not_local_is_refused_before_anything_starts(self):
        self.devtools.add_download("#get", content=PEM)
        self.devtools.ws_host = "192.168.1.5"
        result = self.download()
        self.assertEqual(result.returncode, 1)
        self.assertIn("refused", result.stderr)
        self.assert_nothing_started()


class Help(Download):
    def test_the_help_says_the_content_is_never_printed_and_not_in_the_keychain(self):
        result = self.run_cli("secret", "download", "--help")
        self.assertEqual(result.returncode, 0)
        text = " ".join(result.stdout.split())
        self.assertIn("never printed", text)
        self.assertIn("not stored in the Keychain", text)
        self.assertIn("0600", text)
        for option in ("--click", "--to", "--url", "--timeout"):
            self.assertIn(option, text)


class WaitForEvent(Download):
    def test_it_returns_the_params_of_the_matching_event_and_times_out_otherwise(self):
        self.devtools.add_page("https://one.example/")
        self.devtools.add_download("#get", content=PEM)
        self.start_browser()
        version_url = cdp.browser_url(self.devtools.port)
        self.assertTrue(version_url.startswith("ws://127.0.0.1:"))
        with cdp.Connection(version_url, "browser") as browser:
            browser.call("Browser.setDownloadBehavior", {"behavior": "allowAndName", "downloadPath": str(self.work), "eventsEnabled": True})
            with cdp.Connection(f"ws://127.0.0.1:{self.devtools.port}/devtools/page/0", "https://one.example/") as page:
                page.evaluate('/* outfitter:click */(function(s){})("#get")')
            begun = browser.wait_event("Browser.downloadWillBegin", timeout=2)
            self.assertEqual(begun["suggestedFilename"], "key.p8")
            done = browser.wait_event("Browser.downloadProgress", lambda p: p.get("guid") == begun["guid"] and p.get("state") == "completed", timeout=2)
            self.assertEqual(done["guid"], begun["guid"])
            with self.assertRaises(cdp.CdpError) as raised:
                browser.wait_event("Browser.downloadProgress", lambda p: False, timeout=0.3)
            self.assertEqual(str(raised.exception), "Browser.downloadProgress on browser: no event in time")


if __name__ == "__main__":
    unittest.main()
