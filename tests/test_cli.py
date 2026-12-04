import os
import subprocess
import sys
import unittest
from pathlib import Path

from tests import NO_TOOLS

ROOT = Path(__file__).resolve().parent.parent


def run(*args):
    """Run outfitter as the Homebrew wrapper does: isolated mode, the package folder first."""
    from outfitter.cli import BOOT

    return subprocess.run(
        [sys.executable, "-I", "-c", BOOT, str(ROOT), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""), **NO_TOOLS},
        check=False,
    )


class Version(unittest.TestCase):
    def test_prints_the_name_and_version(self):
        import outfitter

        result = run("--version")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, f"outfitter {outfitter.__version__}\n")
        self.assertEqual(result.stderr, "")

    def test_the_version_is_semantic(self):
        import outfitter

        self.assertRegex(outfitter.__version__, r"^\d+\.\d+\.\d+$")


class Usage(unittest.TestCase):
    def test_no_command_is_a_usage_error(self):
        result = run()
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("outfitter: error: name a command", result.stderr)

    def test_help_describes_the_tool(self):
        result = run("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("usage: outfitter", result.stdout)
        self.assertIn("Equip a project for an agent", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_an_unknown_option_is_a_usage_error(self):
        result = run("--nope")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("unrecognized arguments: --nope", result.stderr)


if __name__ == "__main__":
    unittest.main()
