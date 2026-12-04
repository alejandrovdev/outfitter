import os
import subprocess
import unittest
from unittest import mock

from tests import test_cli
from tests.test_installer import Scratch

VARIABLES = ("OUTFITTER_SIGNALBOX", "OUTFITTER_PORCHLIGHT", "OUTFITTER_GH")


def missing(value):
    return bool(value) and os.path.isabs(value) and not os.path.exists(value)


class NoRealTools(unittest.TestCase):
    """No test may be able to run the real signalbox, porchlight or gh found on PATH."""

    def test_the_process_environment_names_missing_tools(self):
        for name in VARIABLES:
            self.assertTrue(missing(os.environ.get(name)), name)

    def test_the_scratch_environment_names_missing_tools(self):
        class Probe(Scratch):
            def runTest(self):
                pass

        probe = Probe()
        probe.setUp()
        probe.doCleanups()
        for name in VARIABLES:
            self.assertTrue(missing(probe.env.get(name)), name)

    def test_the_command_line_helper_of_test_cli_names_missing_tools(self):
        with mock.patch.object(test_cli.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "", "")
            test_cli.run("--version")
        env = run.call_args.kwargs["env"]
        for name in VARIABLES:
            self.assertTrue(missing(env.get(name)), name)


if __name__ == "__main__":
    unittest.main()
