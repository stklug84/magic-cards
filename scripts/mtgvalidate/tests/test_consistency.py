"""The consistency checks of collection entries, placements and binders.

Each test writes a graph root of its own - a small ontology that declares
the terms the checks look at, and one collection graph - and runs every
check over it, as ``check_consistency.py`` does over the repository. The
collection graph is written the way ``generate_individuals.py collection``
writes one, with one thing wrong at a time.
"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from mtgvalidate import consistency
from mtgvalidate.context import ValidationContext

PREFIXES = """\
@prefix rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd:  <http://www.w3.org/2001/XMLSchema#> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix :     <urn:stklug84:MagicCardsOntology:2026-02-27#> .
"""

#: the classes, properties and individuals the checks look at
CLASSES = (
    "Card",
    "CardEntry",
    "Collection",
    "Binder",
    "CollectionPlacement",
    "GamePlatform",
    "Finish",
    "Condition",
)
OBJECT_PROPERTIES = (
    "entryCard",
    "hasFinish",
    "hasCondition",
    "isHeldOn",
    "isAvailableOn",
    "hasCollectionEntry",
    "inCollection",
    "hasBinder",
    "hasPlacement",
    "inBinder",
)
DATATYPE_PROPERTIES = ("quantity", "cardName", "placementQuantity", "collectionNote")
#: the properties an ontology from before the binders does not declare
NEW_PROPERTIES = frozenset(
    {
        "inCollection",
        "hasBinder",
        "hasPlacement",
        "inBinder",
        "placementQuantity",
        "collectionNote",
    },
)


def ontology(*, before_binders: bool = False) -> str:
    """Return the ontology; *before_binders* leaves out what binders brought."""
    skipped = NEW_PROPERTIES if before_binders else frozenset()
    lines = [PREFIXES, "<urn:stklug84:MagicCardsOntology:2026-02-27#> a owl:Ontology ."]
    lines += [f":{name} a owl:Class ." for name in CLASSES]
    lines.append(":CollectionEntry a owl:Class ; rdfs:subClassOf :CardEntry .")
    lines += [
        f":{name} a owl:ObjectProperty ."
        for name in OBJECT_PROPERTIES
        if name not in skipped
    ]
    lines += [
        f":{name} a owl:DatatypeProperty ."
        for name in DATATYPE_PROPERTIES
        if name not in skipped
    ]
    lines += [
        ":PaperMagic a :GamePlatform .",
        ":MTGArena a :GamePlatform .",
        ":Nonfoil a :Finish .",
        ":Foil a :Finish .",
        ":NearMint a :Condition .",
        ':SolRing a :Card ; :cardName "Sol Ring" ; :isAvailableOn :PaperMagic .',
        ':Swamp a :Card ; :cardName "Swamp" ; :isAvailableOn :PaperMagic .',
    ]
    return "\n".join(lines) + "\n"


THREE = ':quantity "3"^^xsd:positiveInteger'
FOUR = ':quantity "4"^^xsd:positiveInteger'
PLACED = "[ rdf:type :CollectionPlacement ;"
TWO_COPIES = ':placementQuantity "2"^^xsd:positiveInteger'
ONE_COPY = ':placementQuantity "1"^^xsd:positiveInteger'
#: the two placements of the Sol Rings: two in a binder, one noted
IN_BINDER = f"{PLACED} :inBinder :BinderTrade ; {TWO_COPIES} ]"
NOTED = f'{PLACED} {ONE_COPY} ; :collectionNote "signed" ]'

HEAD = (
    PREFIXES
    + """
<urn:stklug84:MagicCardCollection:2026-07-19#> a owl:Ontology .

:MagicCardCollection rdf:type owl:NamedIndividual ,
                  :Collection ;
    :isHeldOn :PaperMagic ;
"""
)
LISTED = """\
    :hasCollectionEntry
  :SolRingEntryNonfoilNearMint ,
  :SwampEntryNonfoilNearMint .
"""
SWAMPS = f"""
:SwampEntryNonfoilNearMint rdf:type owl:NamedIndividual ,
                  :CollectionEntry ;
    :inCollection :MagicCardCollection ;
    :entryCard :Swamp ;
    {FOUR} ;
    :hasFinish :Nonfoil ;
    :hasCondition :NearMint .
"""

#: the paper collection as the generator writes it: three Sol Rings, two of
#: them in a binder and one noted, and four Swamps nobody sorted
COLLECTION = (
    HEAD
    + "    :hasBinder\n  :BinderTrade ;\n"
    + LISTED
    + f"""
:BinderTrade rdf:type owl:NamedIndividual ,
                  :Binder ;
    rdfs:label "Trade" .

:SolRingEntryNonfoilNearMint rdf:type owl:NamedIndividual ,
                  :CollectionEntry ;
    :inCollection :MagicCardCollection ;
    :entryCard :SolRing ;
    {THREE} ;
    :hasFinish :Nonfoil ;
    :hasCondition :NearMint ;
    :hasPlacement
      {IN_BINDER} ,
      {NOTED} .
"""
    + SWAMPS
)

#: the same collection as the generator wrote it before the binders
OLD_COLLECTION = (
    HEAD
    + LISTED
    + f"""
:SolRingEntryNonfoilNearMint rdf:type owl:NamedIndividual ,
                  :CollectionEntry ;
    :entryCard :SolRing ;
    {THREE} ;
    :hasFinish :Nonfoil ;
    :hasCondition :NearMint .
"""
    + SWAMPS.replace("    :inCollection :MagicCardCollection ;\n", "")
)

SWAMP = {"name": "Swamp", "set": "blb", "collector_number": "270"}


def snapshot_row(**fields: object) -> dict[str, object]:
    """Return a row of paper-collection.json: Sol Rings, unless told otherwise."""
    row: dict[str, object] = {
        "name": "Sol Ring",
        "set": "cmm",
        "collector_number": "400",
        "quantity": 1,
        "finish": "nonfoil",
        "condition": "near_mint",
        "language": "en",
        "binder": None,
        "notes": None,
    }
    row.update(fields)
    return row


#: the snapshot COLLECTION was generated from
SNAPSHOT = [
    snapshot_row(quantity=2, binder="Trade"),
    snapshot_row(notes="signed"),
    snapshot_row(**SWAMP, quantity=4),
]


class ConsistencyTestCase(unittest.TestCase):
    """Runs the checks over a graph root written for the test."""

    def check(
        self,
        collection: str = COLLECTION,
        *,
        before_binders: bool = False,
        snapshot: list[dict[str, object]] | None = None,
    ) -> tuple[list[str], str]:
        """Return the errors of *collection* and what the checks printed."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / consistency.ONTOLOGY_FILE).write_text(
                ontology(before_binders=before_binders), encoding="utf-8"
            )
            (root / "MagicCardCollection.ttl").write_text(collection, encoding="utf-8")
            if snapshot is not None:
                (root / consistency.PAPER_JSON).write_text(
                    json.dumps({"cards": snapshot}), encoding="utf-8"
                )
            printed = io.StringIO()
            with redirect_stdout(printed):
                errors = consistency.run(ValidationContext.from_roots([root]))
        return errors, printed.getvalue()

    def errors_of(self, old: str, new: str) -> list[str]:
        """Return the errors of COLLECTION with *old* replaced by *new*."""
        self.assertIn(old, COLLECTION)
        errors, _ = self.check(COLLECTION.replace(old, new))
        return errors

    def assert_one(self, errors: list[str], *parts: str) -> None:
        """Assert that there is one error and that it says every one of *parts*."""
        self.assertEqual(len(errors), 1, errors)
        for part in parts:
            self.assertIn(part, errors[0])

    def assert_any(self, errors: list[str], *parts: str) -> None:
        """Assert that one of the errors says every one of *parts*."""
        hit = any(all(part in error for part in parts) for error in errors)
        self.assertTrue(hit, errors)


class GeneratedGraphTests(ConsistencyTestCase):
    """A collection graph as the generator writes it passes every check."""

    def test_the_generated_shape_is_consistent(self) -> None:
        """Entries, placements and binders are counted and nothing is wrong."""
        errors, printed = self.check()
        self.assertEqual(errors, [])
        self.assertIn("2 card entries (2 collection, 0 deck), 2 placements", printed)
        self.assertIn("paper-collection.json not found - skipping", printed)

    def test_a_graph_from_before_the_binders_is_still_consistent(self) -> None:
        """An older ontology declares no :inCollection: its entries need none."""
        errors, printed = self.check(OLD_COLLECTION, before_binders=True)
        self.assertEqual(errors, [])
        self.assertIn("0 placements", printed)

    def test_a_new_ontology_holds_an_old_graph_to_its_collection(self) -> None:
        """Once the ontology declares :inCollection, every entry names one."""
        errors, _ = self.check(OLD_COLLECTION)
        self.assertEqual(len(errors), 2, errors)
        self.assert_any(errors, "SolRingEntryNonfoilNearMint names 0 collections")
        self.assert_any(errors, "SwampEntryNonfoilNearMint names 0 collections")


class InCollectionTests(ConsistencyTestCase):
    """An entry and its collection name each other."""

    ENTRY = "    :inCollection :MagicCardCollection ;\n    :entryCard :Swamp ;"

    def test_an_entry_that_names_no_collection(self) -> None:
        """Every entry names its collection once the ontology knows the property."""
        errors = self.errors_of(self.ENTRY, "    :entryCard :Swamp ;")
        self.assert_one(errors, "SwampEntryNonfoilNearMint names 0 collections")

    def test_an_entry_that_names_another_collection(self) -> None:
        """The collection an entry names is the one that lists it."""
        other = self.ENTRY.replace(":MagicCardCollection", ":OtherCollection")
        errors = self.errors_of(self.ENTRY, other)
        self.assert_any(
            errors,
            "SwampEntryNonfoilNearMint names",
            "OtherCollection as its collection, but",
            "MagicCardCollection lists it",
        )

    def test_an_entry_no_collection_lists(self) -> None:
        """An entry that names a collection is listed by it."""
        errors = self.errors_of(
            "  :SolRingEntryNonfoilNearMint ,\n  :SwampEntryNonfoilNearMint .",
            "  :SolRingEntryNonfoilNearMint .",
        )
        self.assert_one(errors, "SwampEntryNonfoilNearMint", "no collection lists it")

    def test_an_entry_two_collections_list(self) -> None:
        """An entry belongs to one collection."""
        second = (
            "\n:SecondCollection rdf:type owl:NamedIndividual , :Collection ;\n"
            "    :isHeldOn :PaperMagic ;\n"
            "    :hasCollectionEntry :SwampEntryNonfoilNearMint .\n"
        )
        errors, _ = self.check(COLLECTION + second)
        self.assert_any(errors, "is listed by two collections")


class PlacementTests(ConsistencyTestCase):
    """Where the copies of an entry are kept."""

    def test_placements_hold_no_more_copies_than_the_entry(self) -> None:
        """Two in a binder and one noted are all three; a fourth is one too many."""
        two = THREE.replace('"3"', '"2"')
        self.assert_one(self.errors_of(THREE, two), "hold 3 copies, the entry 2")

    def test_a_placement_counts_its_copies(self) -> None:
        """One positive :placementQuantity: not none, not zero, not two."""
        for wrong, said in (
            (IN_BINDER.replace(f" ; {TWO_COPIES}", ""), "has none"),
            (IN_BINDER.replace('"2"', '"0"'), "has '0'"),
            (IN_BINDER.replace(TWO_COPIES, f'{TWO_COPIES} , "x"'), "'x'"),
        ):
            with self.subTest(said=said):
                errors = self.errors_of(IN_BINDER, wrong)
                self.assert_one(errors, "needs one positive :placementQuantity", said)

    def test_a_placement_names_a_binder_or_a_note(self) -> None:
        """Copies that are in no binder and carry no note have no placement."""
        bare = NOTED.replace(' ; :collectionNote "signed"', "")
        errors = self.errors_of(NOTED, bare)
        self.assert_one(errors, "names neither a binder nor a note")

    def test_a_placement_is_a_collection_placement(self) -> None:
        """The anonymous individual is typed."""
        untyped = NOTED.replace("rdf:type :CollectionPlacement ; ", "")
        errors = self.errors_of(NOTED, untyped)
        self.assert_one(errors, "is not typed as a CollectionPlacement")

    def test_a_binder_of_another_collection(self) -> None:
        """A placement's binder is one of the binders of the entry's collection."""
        errors = self.errors_of("    :hasBinder\n  :BinderTrade ;\n", "")
        self.assert_any(errors, "is not a binder of the entry's collection")
        self.assert_any(errors, "BinderTrade belongs to no collection")

    def test_the_same_binder_and_note_twice(self) -> None:
        """Two placements alike are one placement with the summed copies."""
        self.assertEqual(self.errors_of(THREE, FOUR), [])  # room for one more
        twice = f"{NOTED} ,\n      {NOTED}"
        errors, _ = self.check(COLLECTION.replace(THREE, FOUR).replace(NOTED, twice))
        self.assert_one(errors, "two placements with the same binder and note")

    def test_a_note_states_no_price(self) -> None:
        """The graph models no valuation data, in a note either."""
        for note in ("bought for 12 EUR", "5,50€", "$3 at the LGS", "USD 20", "2 Euro"):
            with self.subTest(note=note):
                errors = self.errors_of('"signed"', f'"{note}"')
                self.assert_one(errors, "a note that states a price")
        for note in ("signed 2019", "#12 of 50", "Eureka 5", "3 centaurs", "top 8"):
            with self.subTest(note=note):
                self.assertEqual(self.errors_of('"signed"', f'"{note}"'), [])

    def test_an_empty_note(self) -> None:
        """A note says something."""
        errors = self.errors_of('"signed"', '" "')
        self.assert_one(errors, "carries an empty note")


class BinderTests(ConsistencyTestCase):
    """A collection's binders are typed and named apart."""

    def test_a_binder_has_one_name(self) -> None:
        """No name and two names are both no name."""
        label = '    rdfs:label "Trade" .'
        for wrong, said in (
            ('    rdfs:comment "a binder" .', "none"),
            ('    rdfs:label "Trade" , "Tausch" .', "['Tausch', 'Trade']"),
        ):
            with self.subTest(said=said):
                errors = self.errors_of(label, wrong)
                self.assert_one(errors, "needs one name (rdfs:label), has", said)

    def test_two_binders_with_one_name(self) -> None:
        """Binder names are unique within a collection, whatever their case."""
        second = (
            "\n:BinderTrade2 rdf:type owl:NamedIndividual , :Binder ;\n"
            '    rdfs:label "trade" .\n'
        )
        collection = COLLECTION.replace(
            "    :hasBinder\n  :BinderTrade ;",
            "    :hasBinder\n  :BinderTrade ,\n  :BinderTrade2 ;",
        )
        errors, _ = self.check(collection + second)
        self.assert_one(errors, "BinderTrade", "BinderTrade2", "share the name")

    def test_a_listed_binder_is_a_binder(self) -> None:
        """What a collection lists with :hasBinder is typed as one."""
        errors = self.errors_of(
            ":BinderTrade rdf:type owl:NamedIndividual ,\n                  :Binder ;",
            ":BinderTrade rdf:type owl:NamedIndividual ;",
        )
        self.assert_any(errors, "BinderTrade", "is not typed as a Binder")


class PaperMirrorTests(ConsistencyTestCase):
    """The paper collection graph against the snapshot it was generated from."""

    def test_the_graph_mirrors_its_snapshot(self) -> None:
        """Entries, copies, placed copies and binders all agree."""
        errors, printed = self.check(snapshot=SNAPSHOT)
        self.assertEqual(errors, [])
        self.assertNotIn("paper-collection.json not found", printed)

    def test_rows_of_a_variant_are_one_entry(self) -> None:
        """Rows that differ in nothing the graph groups by collapse."""
        split = [
            *SNAPSHOT[:2],
            snapshot_row(**SWAMP, quantity=3),
            snapshot_row(**SWAMP, language="de"),
        ]
        errors, _ = self.check(snapshot=split)
        self.assertEqual(errors, [])

    def test_a_snapshot_the_graph_does_not_mirror(self) -> None:
        """A variant, a copy, a placed copy and a binder too many are each named."""
        cases: tuple[tuple[list[dict[str, object]], str], ...] = (
            (
                [*SNAPSHOT, snapshot_row(finish="foil")],
                "2 physical collection entries but 3 distinct",
            ),
            (
                [*SNAPSHOT[:2], snapshot_row(**SWAMP, quantity=5)],
                "quantities sum to 7 but paper-collection.json holds 8 copies",
            ),
            (
                [snapshot_row(quantity=2, binder="Trade"), snapshot_row(), SNAPSHOT[2]],
                "placements hold 3 copies but paper-collection.json keeps 2",
            ),
            (
                [snapshot_row(quantity=2, binder="Sell"), *SNAPSHOT[1:]],
                "name the binders ['Trade'] but paper-collection.json names ['Sell']",
            ),
        )
        for snapshot, expected in cases:
            with self.subTest(expected=expected):
                errors, _ = self.check(snapshot=snapshot)
                self.assert_any(errors, expected)


if __name__ == "__main__":
    unittest.main()
