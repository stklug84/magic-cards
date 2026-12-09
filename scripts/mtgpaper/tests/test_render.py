"""The snapshot, the change report and Moxfield's copy of the MTG Arena cards."""

from __future__ import annotations

import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from mtgarena import render as arena_render
from mtgpaper import moxfield, render
from mtgpaper.tests.fixtures import arena_csv, csv_row, owned

SOL_RING = "scryfall-sol-ring"


def arena(name: str, set_code: str, number: str, quantity: int = 1) -> moxfield.Owned:
    """Return a row Moxfield locates on MTG Arena."""
    return owned(
        name,
        quantity,
        set_code=set_code,
        collector_number=number,
        location="arena",
    )


class SnapshotTests(unittest.TestCase):
    """The snapshot: one entry per group of copies kept alike."""

    def test_rows_kept_alike_are_one_entry(self) -> None:
        """Two purchases of the same card add up; a binder or a note splits."""
        snapshot = render.build_snapshot(
            [
                owned(quantity=2),
                owned(),
                owned(binder="Trade"),
                owned(notes="signed"),
                owned(finish="foil"),
            ],
        )
        self.assertEqual(
            [
                (c["quantity"], c["finish"], c["binder"], c["notes"])
                for c in snapshot["cards"]
            ],
            [
                (3, "nonfoil", None, None),
                (1, "nonfoil", None, "signed"),
                (1, "nonfoil", "Trade", None),
                (1, "foil", None, None),
            ],
        )

    def test_an_entry_records_the_printing_and_how_it_is_kept(self) -> None:
        """No id, no timestamp, no price: an unchanged collection gives no diff."""
        snapshot = render.build_snapshot([owned(binder="Trade", proxy=True)])
        self.assertEqual(
            snapshot["cards"],
            [
                {
                    "name": "Sol Ring",
                    "set": "cmm",
                    "collector_number": "400",
                    "scryfall_id": SOL_RING,
                    "quantity": 1,
                    "finish": "nonfoil",
                    "condition": "near_mint",
                    "language": "en",
                    "binder": "Trade",
                    "notes": None,
                    "alter": False,
                    "proxy": True,
                },
            ],
        )
        self.assertEqual(snapshot["source"], "moxfield.com")
        self.assertEqual(snapshot["binders"], ["Trade"])

    def test_sorted_by_name_printing_finish_and_condition(self) -> None:
        """The order does not depend on the order Moxfield lists the rows in."""
        rows = [
            owned("Swamp"),
            owned(condition="damaged"),
            owned(finish="etched"),
            owned("Arcane Signet", collector_number="12a"),
            owned(collector_number="100"),
            owned(collector_number="99"),
            owned(),
        ]
        ordered = render.build_snapshot(rows)["cards"]
        self.assertEqual(ordered, render.build_snapshot(reversed(rows))["cards"])
        self.assertEqual(
            [
                (c["name"], c["collector_number"], c["finish"], c["condition"])
                for c in ordered
            ],
            [
                ("Arcane Signet", "12a", "nonfoil", "near_mint"),
                ("Sol Ring", "99", "nonfoil", "near_mint"),
                ("Sol Ring", "100", "nonfoil", "near_mint"),
                ("Sol Ring", "400", "nonfoil", "near_mint"),
                ("Sol Ring", "400", "nonfoil", "damaged"),
                ("Sol Ring", "400", "etched", "near_mint"),
                ("Swamp", "270", "nonfoil", "near_mint"),
            ],
        )

    def test_totals_and_summary(self) -> None:
        """Cards, rows, printings, names, foils, binders and notes are counted."""
        snapshot = render.build_snapshot(
            [
                owned(quantity=2),
                owned(binder="trade", quantity=3),
                owned(binder="Commander", finish="foil", notes="signed"),
                owned("Swamp", quantity=4),
            ],
        )
        self.assertEqual(
            snapshot["totals"],
            {
                "cards": 10,
                "rows": 4,
                "printings": 2,
                "names": 2,
                "foil_cards": 1,
                "binders": 2,
                "cards_in_binders": 4,
                "cards_with_notes": 1,
            },
        )
        self.assertEqual(snapshot["binders"], ["Commander", "trade"])
        self.assertEqual(
            render.summary_lines(snapshot),
            [
                (
                    "10 cards, 4 rows, 2 printings, 2 distinct names; 1 of the cards "
                    "foil or etched"
                ),
                "4 cards in 2 binders, 1 card with a note",
            ],
        )
        plain = render.build_snapshot([owned()])
        self.assertEqual(len(render.summary_lines(plain)), 1)

    def test_round_trip_through_the_file(self) -> None:
        """The snapshot reads back as it was written; a missing file is None."""
        snapshot = render.build_snapshot([owned("Jötun Grunt", notes="für später")])
        text = render.dump_snapshot(snapshot)
        self.assertIn("Jötun Grunt", text)  # not escaped
        self.assertTrue(text.endswith("\n"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / render.SNAPSHOT_NAME
            self.assertIsNone(render.load_snapshot(path))
            path.write_text(text, encoding="utf-8")
            self.assertEqual(render.load_snapshot(path), snapshot)
            for broken in ("{", json.dumps({"cards": "none"}), json.dumps([1])):
                path.write_text(broken, encoding="utf-8")
                with self.subTest(broken=broken), self.assertRaises(SystemExit):
                    render.load_snapshot(path)

    def test_a_note_that_states_a_price_is_found(self) -> None:
        """The graph models no valuation data, in a note either."""
        snapshot = render.build_snapshot(
            [
                owned(notes="bought for 12 EUR"),
                owned("Swamp", notes="signed 2019"),
                owned("Island"),
            ],
        )
        self.assertEqual(
            [c["name"] for c in render.price_notes(snapshot)], ["Sol Ring"]
        )


class LabelTests(unittest.TestCase):
    """How a message names an entry."""

    def test_only_what_is_unusual_is_said(self) -> None:
        """Near mint, non-foil and English go without saying."""
        plain = render.build_snapshot([owned()])["cards"][0]
        self.assertEqual(render.label(plain), "Sol Ring (CMM) 400")
        odd = render.build_snapshot(
            [
                owned(
                    finish="etched",
                    condition="lightly_played",
                    language="de",
                    proxy=True,
                    binder="Trade",
                    notes="signed",
                ),
            ],
        )["cards"][0]
        self.assertEqual(
            render.label(odd),
            "Sol Ring (CMM) 400, etched, lightly played, de, proxy [Trade] (noted)",
        )


class ChangesTests(unittest.TestCase):
    """What changed between two pulls."""

    def test_first_snapshot_and_no_changes(self) -> None:
        """Without a previous snapshot there is nothing to compare."""
        snapshot = render.build_snapshot([owned(quantity=2)])
        self.assertEqual(
            render.changes(snapshot, None), ["first snapshot: 1 row, 2 cards"]
        )
        self.assertEqual(render.changes(snapshot, snapshot), ["no changes"])

    def test_added_increased_decreased_and_gone(self) -> None:
        """One line per entry, then the totals."""
        old = render.build_snapshot(
            [
                owned(quantity=2),
                owned("Swamp", quantity=4),
                owned("Island"),
            ],
        )
        new = render.build_snapshot(
            [
                owned(quantity=3),
                owned("Swamp", quantity=1),
                owned("Forest", quantity=2, finish="foil"),
            ],
        )
        self.assertEqual(
            render.changes(new, old),
            [
                "+2 Forest (BLB) 280, foil",
                "+1 Sol Ring (CMM) 400  (2 -> 3)",
                "-3 Swamp (BLB) 270  (4 -> 1)",
                "-1 Island (BLB) 266  (gone)",
                (
                    "1 row added, 1 increased (+3 cards); 1 decreased, 1 gone "
                    "(-4 cards); total 7 -> 6 cards"
                ),
            ],
        )

    def test_a_copy_moved_to_a_binder_leaves_one_entry_and_joins_another(self) -> None:
        """The collection is as large as before."""
        old = render.build_snapshot([owned(quantity=2)])
        new = render.build_snapshot([owned(), owned(binder="Trade")])
        self.assertEqual(
            render.changes(new, old),
            [
                "+1 Sol Ring (CMM) 400 [Trade]",
                "-1 Sol Ring (CMM) 400  (2 -> 1)",
                (
                    "1 row added, 0 increased (+1 card); 1 decreased, 0 gone "
                    "(-1 card); total 2 -> 2 cards"
                ),
            ],
        )

    def test_long_lists_are_capped(self) -> None:
        """Sixty lines of a kind, then how many more there were."""
        old = render.build_snapshot([owned()])
        many = [owned(f"Card {n:03}") for n in range(render.MAX_LINES_PER_KIND + 5)]
        lines = render.changes(render.build_snapshot([owned(), *many]), old)
        self.assertEqual(len(lines), render.MAX_LINES_PER_KIND + 2)
        self.assertEqual(lines[-2], "... and 5 more")

    def test_gained_copies_by_printing(self) -> None:
        """Copies a printing gained, wherever they are kept; losses are no gain."""
        old = render.build_snapshot([owned(quantity=2), owned("Swamp", quantity=3)])
        new = render.build_snapshot(
            [
                owned(quantity=2),
                owned(binder="Trade", quantity=2),
                owned("Swamp"),
                owned("Island"),
            ],
        )
        self.assertEqual(
            render.gained_copies(new, old),
            {("cmm", "400"): 2, ("blb", "266"): 1},
        )
        self.assertEqual(render.gained_copies(new, None), {})


class ArenaGapTests(unittest.TestCase):
    """Moxfield's MTG Arena cards against the CSV written for Moxfield."""

    CSV = (
        csv_row("Sol Ring", "cmm", "400", 2),
        csv_row("Dragon Typhoon", "ytdm", "12", 4),
        csv_row("Byway Barterer", "blb", "129"),
    )

    def test_what_moxfield_lacks_is_missing(self) -> None:
        """A printing Moxfield lacks, and one it has too few copies of."""
        gap = render.compare_arena(
            [arena("Sol Ring", "cmm", "400", 2), arena("Dragon Typhoon", "ytdm", "12")],
            list(self.CSV),
        )
        self.assertEqual(
            (gap.csv_rows, gap.csv_copies, gap.held_printings, gap.held_copies),
            (3, 7, 2, 3),
        )
        self.assertEqual(
            [(row["Name"], n) for row, n in gap.missing],
            [("Dragon Typhoon", 3), ("Byway Barterer", 1)],
        )
        self.assertEqual((gap.extra, gap.elsewhere, gap.missing_copies), ([], [], 4))
        self.assertEqual(
            gap.missing_by_printing(), {("ytdm", "12"): 3, ("blb", "129"): 1}
        )

    def test_the_missing_copies_as_a_csv_for_moxfield(self) -> None:
        """The CSV's own rows, with the count of the copies missing."""
        gap = render.compare_arena(
            [arena("Dragon Typhoon", "ytdm", "12")], list(self.CSV)
        )
        text = render.dump_missing_csv(gap)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(list(rows[0]), arena_render.MOXFIELD_COLUMNS)
        self.assertEqual(
            [
                (r["Count"], r["Name"], r["Edition"], r["Collector Number"])
                for r in rows
            ],
            [
                ("2", "Sol Ring", "cmm", "400"),
                ("3", "Dragon Typhoon", "ytdm", "12"),
                ("1", "Byway Barterer", "blb", "129"),
            ],
        )
        self.assertEqual({r["Tags"] for r in rows}, {"mtga"})
        self.assertEqual(
            text.splitlines()[1],
            '"2","0","Sol Ring","cmm","Near Mint","English","","mtga","","400",'
            '"False","False",""',
        )

    def test_what_moxfield_has_beyond_the_csv_is_extra(self) -> None:
        """A printing the collection does not hold, and a copy too many."""
        gap = render.compare_arena(
            [
                arena("Sol Ring", "cmm", "400", 3),
                arena("Dragon Typhoon", "ytdm", "12", 4),
                arena("Byway Barterer", "blb", "129"),
                arena("Forest", "dom", "266", 9),
            ],
            list(self.CSV),
        )
        self.assertEqual(gap.missing, [])
        self.assertEqual(
            gap.extra, [("Forest (DOM) 266", 9), ("Sol Ring (CMM) 400", 1)]
        )

    def test_a_card_held_as_another_printing_is_neither(self) -> None:
        """Moxfield filed the row under another printing: a second import doubles it."""
        gap = render.compare_arena(
            [
                arena("Sol Ring", "c21", "263", 1),
                arena("Dragon Typhoon", "ytdm", "12", 4),
                arena("Byway Barterer", "blb", "129"),
            ],
            list(self.CSV),
        )
        self.assertEqual(gap.elsewhere, [("Sol Ring", 1)])
        self.assertEqual(
            [(row["Name"], n) for row, n in gap.missing], [("Sol Ring", 1)]
        )
        self.assertEqual(gap.extra, [])

    def test_rows_of_one_printing_add_up_on_both_sides(self) -> None:
        """Two CSV rows and two Moxfield rows of a printing are compared as one."""
        gap = render.compare_arena(
            [arena("Sol Ring", "cmm", "400"), arena("Sol Ring", "CMM".lower(), "400")],
            [csv_row("Sol Ring", "CMM", "400"), csv_row("Sol Ring", "cmm", " 400 ", 2)],
        )
        self.assertEqual([n for _, n in gap.missing], [1])

    def test_the_report(self) -> None:
        """Counts first, then what is elsewhere, too many and missing."""
        gap = render.compare_arena(
            [
                arena("Sol Ring", "c21", "263", 1),
                arena("Forest", "dom", "266", 9),
                arena("Byway Barterer", "blb", "129"),
            ],
            list(self.CSV),
        )
        self.assertEqual(
            render.arena_lines(gap),
            [
                (
                    "Moxfield's MTG Arena cards: 11 copies of 3 printings; "
                    "arena-collection.moxfield.csv: 7 copies in 3 rows"
                ),
                (
                    "  1 copy of 1 card in Moxfield as another printing than the CSV "
                    "names (neither missing nor too many): Sol Ring"
                ),
                (
                    "  Moxfield has 9 copies more than the MTG Arena collection, of 1 "
                    "printing (remove them in Moxfield by hand):"
                ),
                "    +9 Forest (DOM) 266",
                "  Moxfield lacks 5 copies of 2 printings",
            ],
        )
        same = render.compare_arena(
            [
                arena("Sol Ring", "cmm", "400", 2),
                arena("Dragon Typhoon", "ytdm", "12", 4),
                arena("Byway Barterer", "blb", "129"),
            ],
            list(self.CSV),
        )
        self.assertEqual(
            render.arena_lines(same)[1], "  nothing is missing and nothing is too many"
        )

    def test_the_csv_is_read_from_the_file_the_arena_tool_writes(self) -> None:
        """No file is no comparison; a file that is no collection CSV stops."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / render.ARENA_CSV_NAME
            self.assertIsNone(render.load_arena_csv(path))
            snapshot: dict[str, Any] = {"cards": []}
            path.write_text(arena_render.dump_moxfield_csv(snapshot), encoding="utf-8")
            self.assertEqual(render.load_arena_csv(path), [])
            path.write_text(arena_csv(*self.CSV), encoding="utf-8")
            self.assertEqual(render.load_arena_csv(path), list(self.CSV))
            path.write_text('"Count","Name"\n"1","Sol Ring"\n', encoding="utf-8")
            with self.assertRaises(SystemExit):
                render.load_arena_csv(path)


class OutputTests(unittest.TestCase):
    """The files a pull writes."""

    def test_the_snapshot_is_written_once(self) -> None:
        """An unchanged snapshot is not written again; the file is private."""
        snapshot = render.build_snapshot([owned()])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            written, removed = render.write_outputs(out, snapshot, None)
            self.assertEqual((written, removed), ([out / render.SNAPSHOT_NAME], []))
            self.assertEqual(render.load_snapshot(written[0]), snapshot)
            self.assertEqual(written[0].stat().st_mode & 0o777, 0o600)
            self.assertEqual(render.write_outputs(out, snapshot, None), ([], []))

    def test_the_missing_copies_file_exists_while_moxfield_lacks_copies(self) -> None:
        """Written while something is missing, removed once nothing is."""
        snapshot = render.build_snapshot([owned()])
        rows = [csv_row("Sol Ring", "cmm", "400", 2)]
        lacking = render.compare_arena([], rows)
        complete = render.compare_arena([arena("Sol Ring", "cmm", "400", 2)], rows)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            missing = out / render.MISSING_NAME
            written, _ = render.write_outputs(out, snapshot, lacking)
            self.assertIn(missing, written)
            self.assertIn('"2","0","Sol Ring"', missing.read_text(encoding="utf-8"))
            # no comparison (no CSV of the MTG Arena tool): the file is left alone
            self.assertEqual(render.write_outputs(out, snapshot, None), ([], []))
            self.assertTrue(missing.exists())
            # nothing is missing any more: importing the file again would double
            written, removed = render.write_outputs(out, snapshot, complete)
            self.assertEqual((written, removed), ([], [missing]))
            self.assertFalse(missing.exists())

    def test_the_files_are_ignored_by_git(self) -> None:
        """Both are private: the snapshot by its own rule, the CSV by the arena one."""
        root = Path(__file__).resolve().parents[3]
        ignore = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("paper-collection.*", ignore)
        self.assertIn("arena-collection.*", ignore)
        self.assertTrue(render.SNAPSHOT_NAME.startswith("paper-collection."))
        self.assertTrue(render.MISSING_NAME.startswith("arena-collection."))


if __name__ == "__main__":
    unittest.main()
