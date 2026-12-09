"""The command line: where the files go, ``login``, ``probe`` and ``pull``.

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
from mtgpaper import cli, moxfield, render
from mtgpaper.tests.fixtures import (
    NOTE,
    ROWS,
    TOKEN,
    FakePage,
    answer,
    arena_csv,
    csv_row,
    pages_of,
    picked,
    three_pages,
)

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


def _pull(page: FakePage, out: Path, *flags: str) -> tuple[int, str]:
    """Run ``pull`` on *page*, writing to *out*; return its status and output."""

    @contextmanager
    def session(_cfg: object, url: str) -> Iterator[FakePage]:
        page.calls.append(("session", url))
        yield page

    with (
        mock.patch.object(cli, "chrome_session", session),
        mock.patch.object(time, "sleep"),
    ):
        return _quietly(
            ["--out-dir", str(out), "--state-dir", str(out / "state"), "pull", *flags],
        )


#: a collection in Moxfield: four paper rows, two of them one stack of Sol
#: Rings in two places, and two rows located on MTG Arena
COLLECTION = (
    picked("a1", "Arcane Signet", 2, binder="Trade"),
    picked("b2", "Sol Ring", 3),
    picked("c3", "Sol Ring", 1, binder="Trade", notes="signed"),
    picked("d4", "Swamp", 4, finish="foil"),
    picked("e5", "Dragon Typhoon 12", 4, location="arena", digital=True),
    picked("f6", "Byway Barterer 129", 1, location="arena"),
)
#: what the MTG Arena tool wrote for Moxfield: Moxfield lacks two Typhoons 7
ARENA_CSV = arena_csv(
    csv_row("Dragon Typhoon 12", "tst", "12", 4),
    csv_row("Byway Barterer 129", "tst", "129"),
    csv_row("Typhoon 7", "tst", "7", 2),
)


def _collection(*more: moxfield.Row) -> FakePage:
    """Return a page whose collection is COLLECTION and *more*."""
    return FakePage(pages_of([*COLLECTION, *more], size=4))


class DefaultsTests(unittest.TestCase):
    """Where the tool keeps its Chrome profile and writes its files."""

    def test_the_snapshot_goes_to_the_repository_root(self) -> None:
        """The snapshot lands where the generator reads it."""
        root = Path(__file__).resolve().parents[3]
        self.assertEqual(cli.OUT_DIR, root)
        self.assertTrue((root / "MagicCardsOntology.ttl").exists())
        self.assertEqual(render.SNAPSHOT_NAME, "paper-collection.json")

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
        self.assertIn("the next `probe` or `pull` deletes", printed)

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


class PullTests(unittest.TestCase):
    """``pull``: the paper rows become the snapshot."""

    def test_the_paper_rows_become_the_snapshot(self) -> None:
        """Paper rows only, with binders and notes; the page hands over no more."""
        page = _collection()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            status, printed = _pull(page, out)
            snapshot = render.load_snapshot(out / render.SNAPSHOT_NAME)
            files = sorted(path.name for path in out.iterdir())
        self.assertEqual(status, 0)
        self.assertEqual(files, [render.SNAPSHOT_NAME])
        self.assertEqual(
            [call["pick"] for call in page.done("read")], [moxfield.PICK] * 2
        )
        if snapshot is None:
            self.fail("pull wrote the snapshot")
        self.assertEqual(
            [
                (c["name"], c["quantity"], c["binder"], c["notes"])
                for c in snapshot["cards"]
            ],
            [
                ("Arcane Signet", 2, "Trade", None),
                ("Sol Ring", 3, None, None),
                ("Sol Ring", 1, "Trade", "signed"),
                ("Swamp", 4, None, None),
            ],
        )
        self.assertEqual(snapshot["totals"]["cards"], 10)
        for line in (
            "reading 2 pages of the collection, 1 s apart ...",
            "Moxfield lists 6 rows: 4 located in paper, 2 on MTG Arena",
            (
                "10 cards, 4 rows, 3 printings, 3 distinct names; 4 of the cards foil "
                "or etched"
            ),
            "3 cards in 1 binder, 1 card with a note",
            "first snapshot: 4 rows, 10 cards",
            f"wrote {out / render.SNAPSHOT_NAME}",
        ):
            with self.subTest(line=line):
                self.assertIn(line, printed.splitlines())
        self.assertIn("no arena-collection.moxfield.csv in", printed)
        self.assertNotIn("signed", printed)  # a note's text is not printed

    def test_partial_totals_are_said(self) -> None:
        """The pull says when Moxfield's count of copies could not be used."""
        page = _collection()
        page.answers[-1]["meta"].update(totalOverall=1, areTotalsPartial=True)
        with tempfile.TemporaryDirectory() as tmp:
            status, printed = _pull(page, Path(tmp), "--dry-run")
        self.assertEqual(status, 0)
        self.assertIn("note: Moxfield marks its totals as partial", printed)

    def test_dry_run_writes_nothing(self) -> None:
        """--dry-run reads and reports, and leaves the directory alone."""
        with tempfile.TemporaryDirectory() as tmp:
            status, printed = _pull(_collection(), Path(tmp), "--dry-run")
            self.assertEqual(list(Path(tmp).iterdir()), [])
        self.assertEqual(status, 0)
        self.assertIn("dry run: nothing written to", printed)

    def test_a_second_pull_reports_what_changed(self) -> None:
        """An unchanged collection writes nothing; a changed one says what."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            _pull(_collection(), out)
            _, same = _pull(_collection(), out)
            _, more = _pull(_collection(picked("g7", "Island", 2)), out)
        self.assertIn("no changes", same.splitlines())
        self.assertIn(f"{out}: unchanged", same.splitlines())
        self.assertIn("+2 Island (BLB) 266", more.splitlines())
        self.assertIn("total 10 -> 12 cards", more)

    def test_moxfields_arena_cards_are_compared_with_the_arena_tools_csv(self) -> None:
        """What Moxfield lacks becomes a CSV to import; once it lacks none, it goes."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / render.ARENA_CSV_NAME).write_text(ARENA_CSV, encoding="utf-8")
            status, printed = _pull(_collection(), out)
            missing = out / render.MISSING_NAME
            text = missing.read_text(encoding="utf-8")
            imported = picked("h8", "Typhoon 7", 2, location="arena")
            _, later = _pull(_collection(imported), out)
            gone = not missing.exists()
        self.assertEqual(status, 0)
        self.assertEqual(text.splitlines()[1:], [ARENA_CSV.splitlines()[3]])
        for line in (
            (
                "Moxfield's MTG Arena cards: 5 copies of 2 printings; "
                "arena-collection.moxfield.csv: 7 copies in 3 rows"
            ),
            "  Moxfield lacks 2 copies of 1 printing",
            f"wrote {missing}",
            (
                "Import arena-collection.moxfield-missing.csv into Moxfield once, with "
                "the location MTG Arena, then pull again:"
            ),
        ):
            with self.subTest(line=line):
                self.assertIn(line, printed.splitlines())
        self.assertTrue(gone)
        self.assertIn(
            "  nothing is missing and nothing is too many", later.splitlines()
        )
        self.assertIn(
            f"removed {missing}: Moxfield lacks no MTG Arena card any more",
            later.splitlines(),
        )

    def test_a_printing_that_exists_on_arena_only_is_no_paper_card(self) -> None:
        """An import of MTG Arena cards that landed in paper stops the pull."""
        wrong = picked("g7", "Alchemy Card 9", 2, digital=True)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit) as caught:
                _pull(_collection(wrong), Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()), [])
        message = str(caught.exception)
        self.assertIn("locates 1 printing in paper that were released in a", message)
        self.assertIn("  Alchemy Card 9 (TST) 9", message)

    def test_an_arena_import_that_landed_in_paper_stops_the_pull(self) -> None:
        """The paper rows gained what Moxfield's MTG Arena cards still lack."""
        csv_text = (
            ARENA_CSV + arena_csv(csv_row("Island", "blb", "266", 2)).split("\n", 1)[1]
        )
        landed_in_paper = (picked("g7", "Typhoon 7", 2), picked("h8", "Island", 2))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / render.ARENA_CSV_NAME).write_text(csv_text, encoding="utf-8")
            _pull(_collection(), out)
            before = (out / render.SNAPSHOT_NAME).read_text(encoding="utf-8")
            with self.assertRaises(SystemExit) as caught:
                _pull(_collection(*landed_in_paper), out)
            self.assertEqual(
                (out / render.SNAPSHOT_NAME).read_text(encoding="utf-8"), before
            )
            status, printed = _pull(
                _collection(*landed_in_paper), out, "--paper-is-right"
            )
            after = render.load_snapshot(out / render.SNAPSHOT_NAME)
        message = str(caught.exception)
        self.assertIn(
            "the paper collection gained 4 copies since the last pull", message
        )
        self.assertIn("all of the MTG Arena cards Moxfield lacks", message)
        self.assertIn("  Island (BLB) 266\n  Typhoon 7 (TST) 7", message)
        self.assertIn("--paper-is-right", message)
        self.assertEqual(status, 0)
        self.assertIn(
            "note: 4 paper copies gained since the last pull are also", printed
        )
        if after is None:
            self.fail("pull wrote the snapshot")
        self.assertEqual(after["totals"]["cards"], 14)

    def test_a_few_paper_cards_that_arena_lacks_too_are_a_note(self) -> None:
        """One new paper card that is also missing on MTG Arena is no import."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / render.ARENA_CSV_NAME).write_text(ARENA_CSV, encoding="utf-8")
            _pull(_collection(), out)
            status, printed = _pull(_collection(picked("g7", "Typhoon 7", 1)), out)
        self.assertEqual(status, 0)
        self.assertIn("note: 1 paper copy gained since the last pull is also", printed)

    def test_a_note_that_states_a_price_is_a_warning(self) -> None:
        """The snapshot is written; the graph's check will fail on the note."""
        priced = picked("g7", "Island", notes="bought for 12 EUR")
        with tempfile.TemporaryDirectory() as tmp:
            status, printed = _pull(_collection(priced), Path(tmp))
        self.assertEqual(status, 0)
        self.assertIn("warning: 1 note states a price.", printed)
        self.assertIn("  Island (BLB) 266 (noted)", printed.splitlines())
        self.assertNotIn("12 EUR", printed)

    def test_a_changed_response_stops_before_anything_is_written(self) -> None:
        """A field the tool does not know is not written out as the collection."""
        odd = picked("g7", "Island", condition="mint")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit) as caught:
                _pull(_collection(odd), Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()), [])
        message = str(caught.exception)
        self.assertIn(
            "collection response: page 2, 'Island': condition is 'mint'", message
        )
        self.assertIn("paper_collection.py probe", message)

    def test_a_row_located_elsewhere_stops_the_pull(self) -> None:
        """Neither paper nor MTG Arena: the tool does not guess."""
        with (
            tempfile.TemporaryDirectory() as tmp,
            self.assertRaises(SystemExit) as caught,
        ):
            _pull(_collection(picked("g7", "Island", location="mtgo")), Path(tmp))
        self.assertIn("'mtgo': 1 rows, e.g. Island", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
