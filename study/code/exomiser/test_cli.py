"""Intentional interruption remains unsuccessful but does not print a traceback."""

import unittest
from unittest.mock import patch

from . import __main__ as cli


class CommandTests(unittest.TestCase):
    def test_interrupt_has_exit_status_130_after_coordinator_unwinds(self):
        with patch.object(cli, "run", side_effect=KeyboardInterrupt):
            self.assertEqual(cli.main([]), 130)

    def test_real_errors_are_not_hidden(self):
        with patch.object(cli, "run", side_effect=ValueError("bad download")):
            with self.assertRaisesRegex(ValueError, "bad download"):
                cli.main([])
