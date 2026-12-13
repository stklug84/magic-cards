"""The snapshot this tool writes is the snapshot the generator and validator read.

``generate_individuals.py`` and ``mtgvalidate.consistency`` cannot import
this package: magic-decks downloads the generator alone and imports it, and
the validator ships in the wheel without it. They restate the snapshot's
file name, read its entries themselves and name its finishes and conditions
on their own, and the tool restates the validator's pattern for a note that
states a price. These tests pin that both sides agree, as
``mtgarena/tests/test_contract.py`` does for the MTG Arena snapshot.
"""

from __future__ import annotations

import ast
import importlib
import json
import unittest
from pathlib import Path
from typing import TYPE_CHECKING

from mtgarena import render as arena_render
from mtgpaper import render
from mtgpaper.tests.fixtures import owned

if TYPE_CHECKING:
    from types import ModuleType

SCRIPTS = Path(__file__).resolve().parents[2]
CONSISTENCY = SCRIPTS / "mtgvalidate" / "consistency.py"


def _constant(path: Path, name: str) -> object:
    """Return the literal a module assigns to *name*, read without importing it."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == name
        ):
            return ast.literal_eval(node.value)
    msg = f"{path.name} assigns no {name}"
    raise AssertionError(msg)


def _generator() -> ModuleType:
    """Import the generator script that sits next to this package."""
    return importlib.import_module("generate_individuals")


class FileNameTests(unittest.TestCase):
    """One file name for the snapshot, in all three places."""

    def test_generator_reads_the_file_the_tool_writes(self) -> None:
        """generate_individuals.PAPER_JSON_NAME is the tool's snapshot."""
        self.assertEqual(_generator().PAPER_JSON_NAME, render.SNAPSHOT_NAME)

    def test_validator_mirrors_the_file_the_tool_writes(self) -> None:
        """mtgvalidate.consistency.PAPER_JSON is the tool's snapshot."""
        self.assertEqual(_constant(CONSISTENCY, "PAPER_JSON"), render.SNAPSHOT_NAME)

    def test_the_tools_do_not_write_each_others_files(self) -> None:
        """The missing-copies CSV is none of the MTG Arena tool's three files."""
        arena_files = {
            arena_render.SNAPSHOT_NAME,
            arena_render.CSV_NAME,
            arena_render.TXT_NAME,
        }
        self.assertNotIn(render.MISSING_NAME, arena_files)
        self.assertNotIn(render.SNAPSHOT_NAME, arena_files)
        self.assertEqual(render.ARENA_CSV_NAME, arena_render.CSV_NAME)


class VocabularyTests(unittest.TestCase):
    """The words of the snapshot, known on both sides."""

    def test_the_generator_knows_every_finish_and_condition(self) -> None:
        """What the tool may write is what the generator has an individual for."""
        generator = _generator()
        self.assertEqual(set(generator.FINISH), set(render.FINISHES))
        self.assertEqual(set(generator.CONDITION), set(render.CONDITIONS))
        # best first on both sides
        self.assertEqual(
            [generator.FINISH[name] for name in render.FINISHES],
            generator.FINISH_ORDER,
        )
        self.assertEqual(
            [generator.CONDITION[name] for name in render.CONDITIONS],
            generator.CONDITION_ORDER,
        )

    def test_one_pattern_for_a_note_that_states_a_price(self) -> None:
        """The tool warns about exactly the notes the validator fails on."""
        self.assertEqual(_constant(CONSISTENCY, "PRICE_PATTERN"), render.PRICE_PATTERN)


class SnapshotContractTests(unittest.TestCase):
    """The generator's reading of a snapshot the tool wrote."""

    def test_generator_reads_the_rows_and_how_they_are_kept(self) -> None:
        """Printing, copies, finish, condition, language, binder and note."""
        snapshot = render.build_snapshot(
            [
                owned(quantity=2),
                owned(
                    finish="etched",
                    condition="heavily_played",
                    language="de",
                    binder="Trade",
                    notes="signed",
                ),
                owned("Swamp", quantity=4, proxy=True),
            ],
        )
        generator = _generator()
        rows = generator.paper_rows(json.loads(render.dump_snapshot(snapshot)))
        self.assertEqual(
            rows,
            [
                generator.PaperRow(
                    name="Sol Ring",
                    set_code="cmm",
                    collector_number="400",
                    language="English",
                    finish="Nonfoil",
                    condition="NearMint",
                    quantity=2,
                ),
                generator.PaperRow(
                    name="Sol Ring",
                    set_code="cmm",
                    collector_number="400",
                    language="German",
                    finish="EtchedFoil",
                    condition="HeavilyPlayed",
                    quantity=1,
                    binder="Trade",
                    note="signed",
                ),
                generator.PaperRow(
                    name="Swamp",
                    set_code="blb",
                    collector_number="270",
                    language="English",
                    finish="Nonfoil",
                    condition="NearMint",
                    quantity=4,
                ),
            ],
        )
        printings = generator.paper_printings(rows)
        self.assertEqual(
            {key: p["count"] for key, p in printings.items()},
            {("cmm", "400"): 3, ("blb", "270"): 4},
        )


if __name__ == "__main__":
    unittest.main()
