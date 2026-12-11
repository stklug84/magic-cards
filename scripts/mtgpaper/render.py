"""The snapshot, the file derived from Moxfield's MTG Arena cards, the reports.

``paper-collection.json``                  one entry per group of paper copies
                                           kept alike; the generator's input
``arena-collection.moxfield-missing.csv``  the MTG Arena cards Moxfield still
                                           lacks, in Moxfield's collection CSV
                                           format

The snapshot holds the rows Moxfield locates in paper. Rows that differ in
nothing the snapshot records are one entry with their copies summed; the
entries are sorted by card name and carry no id, no timestamp, no price and
no account data, so an unchanged collection produces no diff and each diff
lists what changed.

Moxfield also holds a copy of the MTG Arena collection: the rows it locates
on MTG Arena, imported from ``arena-collection.moxfield.csv``. They stay out
of the snapshot - the MTG Arena collection's source is Untapped.gg - and are
compared with that CSV instead. What Moxfield lacks is written as a CSV of
the same format: importing it adds exactly the missing copies, where
importing the whole collection again would double the rest.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from mtgarena import render as arena_render

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from mtgpaper.moxfield import Owned

#: a collection snapshot: ``source``, ``totals``, ``binders`` and ``cards``
Snapshot = dict[str, Any]
#: one entry of a snapshot's ``cards`` list
CardRecord = dict[str, Any]
#: (lower-case set code, collector number): one printing
PrintKey = tuple[str, str]

SNAPSHOT_NAME = "paper-collection.json"
MISSING_NAME = "arena-collection.moxfield-missing.csv"
#: the CSV the MTG Arena tool writes for Moxfield: what Moxfield should hold
ARENA_CSV_NAME = arena_render.CSV_NAME

#: what the snapshot calls a finish and a condition, best first. The
#: generator maps exactly these to the ontology's individuals
#: (tests/test_contract.py)
FINISHES = ("nonfoil", "foil", "etched")
CONDITIONS = (
    "near_mint",
    "lightly_played",
    "moderately_played",
    "heavily_played",
    "damaged",
)
MAX_LINES_PER_KIND = 60
#: how many cards held as another printing the report names
ELSEWHERE_SAMPLE = 5

#: a note that states a price: an amount next to a currency sign, code or
#: name. The graph models no valuation data and check_consistency.py fails
#: on such a note; restated from mtgvalidate.consistency, which the tool
#: cannot import without rdflib (tests/test_contract.py keeps them equal)
PRICE_PATTERN = (
    r"[$€£¥]\s?\d|\d\s?[$€£¥]|\b(?:eur|usd|gbp|chf)\s?\d"
    r"|\d\s?(?:euros?|eur|usd|dollars?|gbp|chf|cents?|ct)\b"
)
_PRICE = re.compile(PRICE_PATTERN, re.IGNORECASE)

#: the fields that tell two entries of one printing apart
_KEPT_ALIKE = (
    "finish",
    "condition",
    "language",
    "binder",
    "notes",
    "alter",
    "proxy",
)


def counted(count: int, noun: str, plural: str | None = None) -> str:
    """Write a count with its noun: ``1 copy``, ``2 copies``."""
    return f"{count} {noun if count == 1 else plural or noun + 's'}"


# ------------------------------------------------------------------ the snapshot


def card_record(row: Owned, quantity: int) -> CardRecord:
    """Return the snapshot entry of *quantity* copies kept like *row*."""
    return {
        "name": row.name,
        "set": row.set_code,
        "collector_number": row.collector_number,
        "scryfall_id": row.scryfall_id,
        "quantity": quantity,
        "finish": row.finish,
        "condition": row.condition,
        "language": row.language,
        "binder": row.binder,
        "notes": row.notes,
        "alter": row.alter,
        "proxy": row.proxy,
    }


def entry_key(card: CardRecord) -> tuple[Any, ...]:
    """Return what identifies a snapshot entry: the printing and how it is kept."""
    kept = tuple(card.get(name) for name in _KEPT_ALIKE)
    return (card["set"], card["collector_number"], *kept)


def _rank(values: tuple[str, ...], value: object) -> int:
    """Return the place of *value* among *values*; the last place if unknown."""
    return values.index(value) if value in values else len(values)


def sort_key(card: CardRecord) -> tuple[Any, ...]:
    """Order snapshot entries: by name, printing, finish, condition, the rest."""
    return (
        card["name"].casefold(),
        card["set"],
        arena_render.natural_key(card["collector_number"]),
        _rank(FINISHES, card["finish"]),
        _rank(CONDITIONS, card["condition"]),
        card["language"],
        card["binder"] or "",
        card["notes"] or "",
        card["alter"],
        card["proxy"],
    )


def build_snapshot(rows: Iterable[Owned]) -> Snapshot:
    """Return the snapshot of the paper rows, with its totals.

    Rows that agree in everything the snapshot records - Moxfield lists two
    purchases of the same card as two rows - become one entry.
    """
    merged: dict[tuple[Any, ...], CardRecord] = {}
    for row in rows:
        record = card_record(row, row.quantity)
        known = merged.setdefault(entry_key(record), record)
        if known is not record:
            known["quantity"] += row.quantity
    cards = sorted(merged.values(), key=sort_key)
    binders = sorted({c["binder"] for c in cards if c["binder"]}, key=str.casefold)

    def copies(wanted: str) -> int:
        return sum(c["quantity"] for c in cards if c[wanted])

    totals = {
        "cards": sum(c["quantity"] for c in cards),
        "rows": len(cards),
        "printings": len({(c["set"], c["collector_number"]) for c in cards}),
        "names": len({c["name"] for c in cards}),
        "foil_cards": sum(c["quantity"] for c in cards if c["finish"] != "nonfoil"),
        "binders": len(binders),
        "cards_in_binders": copies("binder"),
        "cards_with_notes": copies("notes"),
    }
    return {
        "source": "moxfield.com",
        "totals": totals,
        "binders": binders,
        "cards": cards,
    }


def dump_snapshot(snapshot: Snapshot) -> str:
    """Serialise a snapshot as written to ``paper-collection.json``."""
    return json.dumps(snapshot, indent=1, ensure_ascii=False) + "\n"


def load_snapshot(path: Path) -> Snapshot | None:
    """Return the snapshot in *path*; None when the file does not exist."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        msg = f"{path}: not valid JSON ({exc}); fix or delete it"
        raise SystemExit(msg) from None
    if not isinstance(data, dict) or not isinstance(data.get("cards"), list):
        msg = f"{path}: not a collection snapshot (no 'cards' list)"
        raise SystemExit(msg)
    return data


def summary_lines(snapshot: Snapshot) -> list[str]:
    """Summarise a snapshot's totals in a few lines."""
    t = snapshot["totals"]
    counts = (
        f"{counted(t['cards'], 'card')}, {counted(t['rows'], 'row')}, "
        f"{counted(t['printings'], 'printing')}, "
        f"{counted(t['names'], 'distinct name')}; {t['foil_cards']} of the cards "
        "foil or etched"
    )
    lines = [counts]
    if t["binders"] or t["cards_with_notes"]:
        lines.append(
            f"{counted(t['cards_in_binders'], 'card')} in "
            f"{counted(t['binders'], 'binder')}, "
            f"{counted(t['cards_with_notes'], 'card')} with a note",
        )
    return lines


def label(card: CardRecord) -> str:
    """Write ``Name (SET) num`` and how the copies are kept, for messages."""
    text = f"{card['name']} ({card['set'].upper()}) {card['collector_number']}"
    details = [
        value.replace("_", " ")
        for value, usual in (
            (card["finish"], "nonfoil"),
            (card["condition"], "near_mint"),
            (card["language"], "en"),
        )
        if value != usual
    ]
    details += [name for name in ("alter", "proxy") if card.get(name)]
    if details:
        text += f", {', '.join(details)}"
    if card.get("binder"):
        text += f" [{card['binder']}]"
    if card.get("notes"):
        text += " (noted)"
    return text


def price_notes(snapshot: Snapshot) -> list[CardRecord]:
    """Return the entries whose note states a price.

    The graph models no valuation data: ``check_consistency.py`` fails on
    such a note once the collection graph is generated.
    """
    return [c for c in snapshot["cards"] if c["notes"] and _PRICE.search(c["notes"])]


# --------------------------------------------------------- changes between runs


def _by_key(snapshot: Snapshot | None) -> dict[tuple[Any, ...], CardRecord]:
    """Return the snapshot's entries by what identifies them."""
    return {entry_key(c): c for c in snapshot["cards"]} if snapshot else {}


def _capped(lines: list[str]) -> list[str]:
    """Keep MAX_LINES_PER_KIND lines at most, and say how many more there were."""
    if len(lines) <= MAX_LINES_PER_KIND:
        return lines
    rest = len(lines) - MAX_LINES_PER_KIND
    return [*lines[:MAX_LINES_PER_KIND], f"... and {rest} more"]


def changes(new: Snapshot, old: Snapshot | None) -> list[str]:
    """Report what changed from *old* to *new*: one line per entry, a total.

    Copies moved to another binder leave one entry and join another.
    """
    if old is None:
        totals = new["totals"]
        rows = counted(totals["rows"], "row")
        return [f"first snapshot: {rows}, {counted(totals['cards'], 'card')}"]
    before, after = _by_key(old), _by_key(new)
    added = sorted((after[k] for k in after if k not in before), key=sort_key)
    removed = sorted((before[k] for k in before if k not in after), key=sort_key)
    kept = sorted((k for k in after if k in before), key=lambda k: sort_key(after[k]))
    up = [k for k in kept if after[k]["quantity"] > before[k]["quantity"]]
    down = [k for k in kept if after[k]["quantity"] < before[k]["quantity"]]
    if not (added or removed or up or down):
        return ["no changes"]

    def moved(key: tuple[Any, ...]) -> str:
        was, now = before[key]["quantity"], after[key]["quantity"]
        return f"{now - was:+d} {label(after[key])}  ({was} -> {now})"

    lines = _capped([f"+{c['quantity']} {label(c)}" for c in added])
    lines += _capped([moved(k) for k in up])
    lines += _capped([moved(k) for k in down])
    lines += _capped([f"-{c['quantity']} {label(c)}  (gone)" for c in removed])
    gained = sum(c["quantity"] for c in added) + sum(
        after[k]["quantity"] - before[k]["quantity"] for k in up
    )
    lost = sum(c["quantity"] for c in removed) + sum(
        before[k]["quantity"] - after[k]["quantity"] for k in down
    )
    lines.append(
        f"{counted(len(added), 'row')} added, {len(up)} increased "
        f"(+{counted(gained, 'card')}); {len(down)} decreased, {len(removed)} gone "
        f"(-{counted(lost, 'card')}); "
        f"total {old['totals']['cards']} -> {new['totals']['cards']} cards",
    )
    return lines


def gained_copies(new: Snapshot, old: Snapshot | None) -> Counter[PrintKey]:
    """Return the paper copies each printing gained from *old* to *new*."""
    if old is None:
        return Counter()

    def per_printing(snapshot: Snapshot) -> Counter[PrintKey]:
        held: Counter[PrintKey] = Counter()
        for card in snapshot["cards"]:
            held[card["set"], card["collector_number"]] += card["quantity"]
        return held

    return per_printing(new) - per_printing(old)


# ------------------------------------------- Moxfield's copy of the Arena cards


@dataclass
class ArenaGap:
    """How Moxfield's MTG Arena cards differ from the CSV written for Moxfield."""

    #: the rows and copies of the CSV, and the printings and copies Moxfield
    #: locates on MTG Arena
    csv_rows: int = 0
    csv_copies: int = 0
    held_printings: int = 0
    held_copies: int = 0
    #: the CSV's rows Moxfield lacks copies of, each with the copies missing
    missing: list[tuple[dict[str, str], int]] = field(default_factory=list)
    #: what Moxfield holds beyond the CSV: (label, copies), to fix by hand
    extra: list[tuple[str, int]] = field(default_factory=list)
    #: the copies Moxfield holds under another printing of the same card:
    #: (card name, copies); neither missing nor extra
    elsewhere: list[tuple[str, int]] = field(default_factory=list)

    @property
    def missing_copies(self) -> int:
        """Return the copies Moxfield lacks."""
        return sum(n for _, n in self.missing)

    def missing_by_printing(self) -> Counter[PrintKey]:
        """Return the copies Moxfield lacks, by printing."""
        lacking: Counter[PrintKey] = Counter()
        for row, n in self.missing:
            lacking[_csv_key(row)] += n
        return lacking


def _csv_key(row: dict[str, str]) -> PrintKey:
    """Return the printing a row of Moxfield's collection CSV names."""
    return (row["Edition"].strip().lower(), row["Collector Number"].strip())


def load_arena_csv(path: Path) -> list[dict[str, str]] | None:
    """Return the rows of the CSV the MTG Arena tool wrote; None without one."""
    if not path.exists():
        return None
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    wanted = {"Count", "Name", "Edition", "Collector Number"}
    if rows and not wanted <= set(rows[0]):
        msg = f"{path}: not a Moxfield collection CSV (no {', '.join(sorted(wanted))})"
        raise SystemExit(msg)
    return rows


def _settle(
    lacking: dict[PrintKey, int],
    spare: dict[PrintKey, int],
    name_of: dict[PrintKey, str],
) -> list[tuple[str, int]]:
    """Set copies held under another printing of a card against those it lacks.

    Moxfield may file a CSV row under another printing of the same card than
    the row names. Such copies are neither missing nor too many: importing
    them again would double them. Both dicts are reduced in place; returns
    (card name, copies) for the copies set against each other.
    """
    by_name: dict[str, tuple[list[PrintKey], list[PrintKey]]] = defaultdict(
        lambda: ([], [])
    )
    for key in sorted(lacking):
        by_name[name_of[key].casefold()][0].append(key)
    for key in sorted(spare):
        by_name[name_of[key].casefold()][1].append(key)
    settled: list[tuple[str, int]] = []
    for short, over in by_name.values():
        moved = 0
        for wanted in short:
            for held in over:
                take = min(lacking[wanted], spare[held])
                lacking[wanted] -= take
                spare[held] -= take
                moved += take
        if moved:
            settled.append((name_of[short[0]], moved))
    return sorted(settled)


def compare_arena(arena: Iterable[Owned], csv_rows: list[dict[str, str]]) -> ArenaGap:
    """Compare the rows Moxfield locates on MTG Arena with the CSV's rows.

    Printing by printing: what the CSV lists and Moxfield lacks is missing,
    what Moxfield holds beyond the CSV is extra. A finish or a condition
    plays no part; digital copies have neither.
    """
    wanted: Counter[PrintKey] = Counter()
    first_row: dict[PrintKey, dict[str, str]] = {}
    name_of: dict[PrintKey, str] = {}
    for row in csv_rows:
        key = _csv_key(row)
        wanted[key] += int(row["Count"])
        first_row.setdefault(key, row)
        name_of.setdefault(key, row["Name"])
    held: Counter[PrintKey] = Counter()
    for owned in arena:
        key = (owned.set_code, owned.collector_number)
        held[key] += owned.quantity
        name_of.setdefault(key, owned.name)
    lacking = dict(wanted - held)
    spare = dict(held - wanted)
    gap = ArenaGap(
        csv_rows=len(csv_rows),
        csv_copies=sum(wanted.values()),
        held_printings=len(held),
        held_copies=sum(held.values()),
    )
    gap.elsewhere = _settle(lacking, spare, name_of)
    gap.missing = [
        (first_row[key], lacking[key])
        for key in first_row  # the CSV's own order
        if lacking.get(key)
    ]
    gap.extra = sorted(
        (f"{name_of[key]} ({key[0].upper()}) {key[1]}", n)
        for key, n in spare.items()
        if n
    )
    return gap


def dump_missing_csv(gap: ArenaGap) -> str:
    """Write the copies Moxfield lacks as Moxfield's collection CSV.

    Each row is the row of ``arena-collection.moxfield.csv`` with the count
    of the copies missing.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writerow(arena_render.MOXFIELD_COLUMNS)
    for row, n in gap.missing:
        counted = {**row, "Count": str(n)}
        writer.writerow([counted.get(c, "") for c in arena_render.MOXFIELD_COLUMNS])
    return buffer.getvalue()


def arena_lines(gap: ArenaGap) -> list[str]:
    """Report how Moxfield's MTG Arena cards compare with the CSV."""
    counts = (
        f"Moxfield's MTG Arena cards: {counted(gap.held_copies, 'copy', 'copies')} "
        f"of {counted(gap.held_printings, 'printing')}; {ARENA_CSV_NAME}: "
        f"{counted(gap.csv_copies, 'copy', 'copies')} in "
        f"{counted(gap.csv_rows, 'row')}"
    )
    lines = [counts]
    if gap.elsewhere:
        copies = sum(n for _, n in gap.elsewhere)
        lines.append(
            f"  {counted(copies, 'copy', 'copies')} of "
            f"{counted(len(gap.elsewhere), 'card')} in Moxfield as another printing "
            "than the CSV names (neither missing nor too many): "
            + ", ".join(name for name, _ in gap.elsewhere[:ELSEWHERE_SAMPLE])
            + (", ..." if len(gap.elsewhere) > ELSEWHERE_SAMPLE else ""),
        )
    if gap.extra:
        copies = sum(n for _, n in gap.extra)
        lines.append(
            f"  Moxfield has {counted(copies, 'copy', 'copies')} more than the MTG "
            f"Arena collection, of {counted(len(gap.extra), 'printing')} (remove "
            "them in Moxfield by hand):",
        )
        lines += _capped([f"    +{n} {name}" for name, n in gap.extra])
    if gap.missing:
        lines.append(
            f"  Moxfield lacks {counted(gap.missing_copies, 'copy', 'copies')} of "
            f"{counted(len(gap.missing), 'printing')}",
        )
    elif not gap.extra:
        lines.append("  nothing is missing and nothing is too many")
    return lines


# ------------------------------------------------------------------------- files


def write_outputs(
    out_dir: Path,
    snapshot: Snapshot,
    gap: ArenaGap | None,
) -> tuple[list[Path], list[Path]]:
    """Write the snapshot and the missing-copies CSV; return (written, removed).

    Only files whose content changed are written. The CSV exists while
    Moxfield lacks copies: once it lacks none the file is removed, so that it
    is never imported a second time. Without a comparison (*gap* is None)
    the CSV is left as it is.
    """
    written: list[Path] = []
    removed: list[Path] = []
    files = [(SNAPSHOT_NAME, dump_snapshot(snapshot))]
    missing = out_dir / MISSING_NAME
    if gap is not None and gap.missing:
        files.append((MISSING_NAME, dump_missing_csv(gap)))
    elif gap is not None and missing.exists():
        missing.unlink()
        removed.append(missing)
    for name, text in files:
        path = out_dir / name
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        arena_render.write_atomic(path, text)
        written.append(path)
    return written, removed
