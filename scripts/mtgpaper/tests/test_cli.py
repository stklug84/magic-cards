"""The command line: where the tool keeps its login, ``login`` and ``probe``.

Chrome and Moxfield are replaced by a scripted page, so nothing touches the
network.
"""

from __future__ import annotations

import io
import json
import tempfile
import time
import unittest
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

from mtgarena import cli as arena_cli
from mtgpaper import cli, moxfield
from mtgpaper.tests.fixtures import NOTE, ROWS, TOKEN, FakePage, answer, three_pages

if TYPE_CHECKING:
    from collections.abc import Iterator

SEARCH = "https://api2.moxfield.com/v1/collections/search"
#: the request headers and the counts of the first page, as ``probe`` prints them
HEADERS = "accept, authorization (bearer), x-moxfield-version"
COUNTS = (
    "isEmpty=False, pageNumber=1, pageSize=100, totalOverall=8, totalPages=3, "
    "totalResults=5"
)


def _quietly(argv: list[str]) -> tuple[int, str]:
    """Run the command line with *argv*; return its status and its output."""
    printed = io.StringIO()
    with redirect_stdout(printed):
        status = cli.main(argv)
    return status, printed.getvalue()


def _probe(page: FakePage, *flags: str) -> tuple[int, str, dict[str, Any]]:
    """Run ``probe`` on *page*; return its status, its output and its file."""

    @contextmanager
    def session(_cfg: object, url: str) -> Iterator[FakePage]:
        page.calls.append(("session", url))
        yield page

    with (
        tempfile.TemporaryDirectory() as tmp,
        mock.patch.object(cli, "chrome_session", session),
        mock.patch.object(time, "sleep") as sleep,
    ):
        status, printed = _quietly(["--state-dir", tmp, "probe", *flags])
        files = sorted(Path(tmp).glob("probe-*.json"))
        record = json.loads(files[0].read_text(encoding="utf-8")) if files else {}
        record["_files"] = len(files)
        record["_pauses"] = [call.args[0] for call in sleep.call_args_list]
    return status, printed, record


class DefaultsTests(unittest.TestCase):
    """Where the tool keeps its Chrome profile."""

    def test_a_state_directory_of_its_own(self) -> None:
        """Outside the repository, and not the MTG Arena tool's."""
        root = Path(__file__).resolve().parents[3]
        self.assertEqual(cli.STATE_DIR, Path.home() / ".cache" / "moxfield-collection")
        self.assertFalse(cli.STATE_DIR.is_relative_to(root))
        self.assertNotEqual(cli.STATE_DIR, arena_cli.STATE_DIR)


class LoginTests(unittest.TestCase):
    """``login``: the sign-in window, then the sign-in providers' cookies."""

    def _login(self, *flags: str) -> tuple[mock.MagicMock, mock.MagicMock, str]:
        """Run ``login`` without Chrome; return the launch, the clean-up, output."""
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(cli, "profile_owner", return_value=None),
            mock.patch.object(cli, "recorded_chrome", return_value=None),
            mock.patch.object(cli, "launch_chrome") as launch,
            mock.patch.object(cli, "forget_provider_logins") as forget,
        ):
            status, printed = _quietly(["--state-dir", tmp, "login", *flags])
        self.assertEqual(status, 0)
        return launch, forget, printed

    def test_a_plain_window_on_the_collection_page(self) -> None:
        """The window opens Moxfield without a debugging port, then is waited for."""
        launch, forget, printed = self._login()
        (_cfg, url), options = launch.call_args
        self.assertEqual(url, moxfield.COLLECTION_URL)
        self.assertEqual(options, {"debug": False})
        launch.return_value.wait.assert_called_once_with()
        forget.assert_called_once()
        self.assertIn("Sign in to Moxfield", printed)

    def test_no_wait_leaves_the_clean_up_to_the_next_session(self) -> None:
        """--no-wait returns at once and says when the cookies go."""
        launch, forget, printed = self._login("--no-wait")
        launch.return_value.wait.assert_not_called()
        forget.assert_not_called()
        self.assertIn("the next `probe` deletes", printed)

    def test_a_window_that_is_still_open_is_not_opened_twice(self) -> None:
        """A second ``login`` points at the window that is there."""
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(cli, "profile_owner", return_value=4711),
            mock.patch.object(cli, "launch_chrome") as launch,
        ):
            status, printed = _quietly(["--state-dir", tmp, "login"])
        self.assertEqual(status, 0)
        launch.assert_not_called()
        self.assertIn("already open", printed)


class ProbeTests(unittest.TestCase):
    """``probe``: the request, the paging and the fields of the rows."""

    def test_the_whole_collection_is_read_and_described(self) -> None:
        """Every page, a second apart; names, types, counts and choices."""
        page = FakePage(three_pages())
        status, printed, record = _probe(page)
        self.assertEqual(status, 0)
        self.assertEqual(page.done("session"), ["about:blank"])
        self.assertEqual(len(page.done("read")), 3)
        self.assertEqual(record["_pauses"], [moxfield.PAUSE] * 2)
        for line in (
            "signed in: yes (the collection page asked for its rows)",
            f"the page's collection request: GET {SEARCH}",
            "  with a value: playStyle, pageNumber",
            f"  request headers (names only): {HEADERS}",
            f"  {COUNTS}",
            "reading 3 of 3 pages, 1 s apart ...",
            "read 3 pages: 5 rows, 5 distinct row ids, 8 copies",
            "row fields (5 rows):",
            "  game: str, in 5 of 5 rows: paper (4), arena (1)",
            "  notes: str, in 1 of 5 rows",
        ):
            with self.subTest(line=line):
                self.assertIn(line, printed.splitlines())
        self.assertIn("field names, types and counts written to ", printed)

    def test_the_file_holds_what_was_printed(self) -> None:
        """One file per run, next to the Chrome profile."""
        _, _, record = _probe(FakePage(three_pages()))
        self.assertEqual(record["_files"], 1)
        self.assertEqual(
            (record["pages"], record["rows"], record["row_ids"], record["copies"]),
            (3, 5, 5, 8),
        )
        self.assertEqual(record["request"]["scheme"], "bearer")
        self.assertEqual(record["meta"]["totalResults"], 5)
        self.assertIn("totalPrices", record["meta_keys"])
        self.assertEqual(
            record["fields"]["game"],
            {"rows": 5, "kinds": ["str"], "values": {"paper": 4, "arena": 1}},
        )
        self.assertIsNone(record["fields"]["notes"]["values"])
        self.assertIsNone(record["problem"])

    def test_no_note_no_price_no_id_and_no_token(self) -> None:
        """Neither the output nor the file shows what is private."""
        _, printed, record = _probe(FakePage(three_pages()))
        text = printed + json.dumps(record)
        for private in (NOTE, "Jamie", TOKEN, "b5PJ7", "0000-a1", "1.23", "1.05"):
            with self.subTest(private=private):
                self.assertNotIn(private, text)

    def test_a_value_next_to_the_rows_is_not_a_count(self) -> None:
        """A number that is worth something is never printed."""
        one = answer(1, ROWS, 1, totalValue=1077, totalUsdPrice=12)
        _, printed, record = _probe(FakePage([one]))
        self.assertNotIn("1077", printed)
        self.assertNotIn("totalUsdPrice=", printed)
        self.assertNotIn("totalValue", record["meta"])

    def test_pages_limits_the_reading(self) -> None:
        """--pages 1 reads the first page only."""
        page = FakePage(three_pages())
        status, printed, record = _probe(page, "--pages", "1")
        self.assertEqual(status, 0)
        self.assertEqual(len(page.done("read")), 1)
        self.assertEqual(record["_pauses"], [])
        self.assertIn("reading 1 of 3 pages, 1 s apart ...", printed)
        self.assertIn("read 1 pages: 2 rows, 2 distinct row ids, 3 copies", printed)

    def test_a_changed_response_fails_the_probe_and_is_still_described(self) -> None:
        """What was read before the format changed is printed; the status is 1."""
        pages = three_pages()
        del pages[1]["rows"]
        status, printed, record = _probe(FakePage(pages))
        self.assertEqual(status, 1)
        self.assertIn("read 1 pages: 2 rows", printed)
        self.assertIn(
            "validation: FAILED -- page 2: expected a 'data' list of rows", printed
        )
        self.assertIn("page 2: expected a 'data' list", record["problem"])

    def test_rows_without_a_count(self) -> None:
        """A row without a whole quantity gives no number of copies."""
        rows = [{**ROWS[0], "quantity": "2"}]
        _, printed, record = _probe(FakePage([answer(1, rows, 1)]))
        self.assertIn("read 1 pages: 1 rows, 1 distinct row ids, no count of", printed)
        self.assertIsNone(record["copies"])

    def test_signed_out_stops_before_anything_is_read(self) -> None:
        """The sign-in page ends the probe with the way to sign in."""
        page = FakePage(
            states=[None], landing="https://moxfield.com/account/signin?redirect=x"
        )
        with self.assertRaises(SystemExit) as caught:
            _probe(page)
        self.assertIn("paper_collection.py login", str(caught.exception))
        self.assertEqual(page.done("read"), [])


if __name__ == "__main__":
    unittest.main()
