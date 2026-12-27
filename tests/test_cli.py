import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from profile_router.__main__ import main

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "routes.toml"


class CliTests(unittest.TestCase):
    def run_demo(self, *args):
        stdout = io.StringIO()
        with (
            patch.object(sys, "argv", ["profile-router", "rehearse", str(EXAMPLE), *args]),
            redirect_stdout(stdout),
        ):
            status = main()
        return status, json.loads(stdout.getvalue())

    def test_demo(self):
        code, body = self.run_demo("summary", "timeout", "200", "--allow-fallback")
        self.assertEqual((code, body["target"]), (0, "backup"))

    def test_primary_only_by_default(self):
        code, body = self.run_demo("summary", "429", "200")
        self.assertEqual((code, len(body["attempts"])), (1, 1))

    def test_missing_input(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            self.run_demo("summary", "429", "--allow-fallback")
        self.assertEqual(exc.exception.code, 2)
