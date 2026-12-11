"""A collection script's start: its output and the re-exec without PYTHONPATH."""

from __future__ import annotations

import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from mtgbrowser import script

SCRIPT = Path("/repo/scripts/a_collection.py")


class SayTests(unittest.TestCase):
    """What a script prints."""

    def test_one_line_each(self) -> None:
        """Every argument is a line; no argument prints nothing."""
        printed = io.StringIO()
        with redirect_stdout(printed):
            script.say("first", "second")
            script.say()
        self.assertEqual(printed.getvalue(), "first\nsecond\n")

    def test_the_lines_are_written_at_once(self) -> None:
        """A piped script shows its instructions before it starts to wait."""
        stream = mock.MagicMock()
        with mock.patch.object(sys, "stdout", stream):
            script.say("sign in, then quit the window")
        self.assertEqual(
            stream.mock_calls,
            [mock.call.write("sign in, then quit the window\n"), mock.call.flush()],
        )


class IsolationTests(unittest.TestCase):
    """The re-exec that keeps an ambient PYTHONPATH out of uv's environment."""

    def _start(self, environment: dict[str, str]) -> mock.MagicMock:
        """Start a script in *environment*; return the mocked ``os.execve``."""
        with (
            mock.patch.dict(os.environ, environment, clear=True),
            mock.patch.object(os, "execve") as execve,
            mock.patch.object(sys, "argv", [str(SCRIPT), "pull", "--dry-run"]),
        ):
            script.isolate_from_ambient_pythonpath(SCRIPT)
        return execve

    def test_nothing_to_do_without_pythonpath(self) -> None:
        """A clean environment starts the script as it is."""
        self._start({"HOME": "/home/me"}).assert_not_called()

    def test_the_script_restarts_without_pythonpath(self) -> None:
        """The same script and arguments run again, PYTHON* variables ignored."""
        execve = self._start({"HOME": "/home/me", "PYTHONPATH": "/opt/site-packages"})
        execve.assert_called_once_with(
            sys.executable,
            [sys.executable, "-E", str(SCRIPT), "pull", "--dry-run"],
            {"HOME": "/home/me", script.ISOLATED_ENV: "1"},
        )

    def test_the_restarted_script_does_not_restart_again(self) -> None:
        """The marker of the first restart stops a second one."""
        environment = {"PYTHONPATH": "/opt/site-packages", script.ISOLATED_ENV: "1"}
        self._start(environment).assert_not_called()


if __name__ == "__main__":
    unittest.main()
