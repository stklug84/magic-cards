"""Read the paper collection from Moxfield with the Chrome browser.

Moxfield's CSV export leaves out what the collection page shows next to a
card: the binder it is in, its location (paper or MTG Arena) and its notes.
The page loads all of that from Moxfield's private API, which answers the
signed-in page only.  So this drives a real Chrome on a dedicated profile:
``login`` opens a plain window to sign in once; ``probe`` and ``pull`` attach
to that profile over CDP, open the collection page and let the page itself
read the collection, one request a second.  The login never leaves Chrome.

    uv run scripts/paper_collection.py login           # once: sign in, then Cmd+Q
    uv run scripts/paper_collection.py probe           # signed in? the rows' fields
    uv run scripts/paper_collection.py pull --dry-run  # read, check, show changes
    uv run scripts/paper_collection.py pull            # write the snapshot

``pull`` writes ``paper-collection.json`` to the repository root: the rows
Moxfield locates in paper, with their binders and notes; the generator's
input, local and untracked.  It is sorted and carries no id, timestamp, price
or account data, so an unchanged collection gives no diff.  The pull stops
rather than write a collection that is not the paper one: when the pages do
not hold the rows and copies Moxfield counts, when a row is located neither in
paper nor on MTG Arena, when a paper row is a printing that exists on MTG
Arena only, and when the paper rows gained what Moxfield's MTG Arena cards
lack (an import that landed with the wrong location).

The rows Moxfield locates on MTG Arena are its copy of the MTG Arena
collection, imported from ``arena-collection.moxfield.csv``.  ``pull``
compares them with that file and writes what Moxfield lacks to
``arena-collection.moxfield-missing.csv``: import it into Moxfield once, with
the location MTG Arena, and the copy is up to date; the next pull removes the
file.  What Moxfield holds beyond the MTG Arena collection is listed, to be
removed there by hand: the tool only reads.

``probe`` reads every row and prints the names and types of its fields, how
many rows carry each, and the values of the fields that are a choice (a
condition, a finish, a location).  It shows no text of a note, no price, no
account and no id, and writes the same to a file next to the Chrome profile,
outside the repository.

The API is private and undocumented: Moxfield can change or close it at any
time.  The tool only reads, and only the signed-in account's own collection.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from mtgbrowser.chrome import (
    DEFAULT_BINARY,
    ChromeConfig,
    chrome_session,
    forget_provider_logins,
    launch_chrome,
    profile_owner,
    recorded_chrome,
)
from mtgbrowser.script import say
from mtgpaper import moxfield, render
from mtgpaper.render import counted

REPO = Path(__file__).resolve().parents[2]
#: where the files go: the repository root, where the generator reads them
OUT_DIR = REPO
#: the tool's Chrome profile and the probe's files, outside the repository
STATE_DIR = Path("~/.cache/moxfield-collection").expanduser()
#: messages list at most this many cards, then say how many more there are
SAMPLE = 12
#: paper copies gained that are also MTG Arena cards Moxfield lacks: from this
#: many on, when they are this share of all it lacks, they are an import that
#: landed in paper
LOOKALIKE_COPIES = 3
LOOKALIKE_SHARE = 0.8
#: numbers next to the rows that are no count: never printed
_VALUED = ("price", "value", "usd", "eur", "tix")


def chrome_config(args: argparse.Namespace) -> ChromeConfig:
    """Return the Chrome configuration of the command line."""
    return ChromeConfig(
        binary=args.chrome_binary,
        state_dir=args.state_dir,
        profile_dir=args.profile_dir,
    )


# ---------------------------------------------------------------------- commands


def cmd_login(args: argparse.Namespace) -> int:
    """Open a plain Chrome on the tool's profile to sign in to Moxfield."""
    cfg = chrome_config(args)
    if profile_owner(cfg) or recorded_chrome(cfg):
        say(
            "A Chrome window on the tool's profile is already open; sign in there, "
            "then quit it with Cmd+Q.",
        )
        return 0
    proc = launch_chrome(cfg, moxfield.COLLECTION_URL, debug=False)
    say(
        "A separate Chrome window opened on the tool's own profile",
        f"({cfg.profile_dir}). Sign in to Moxfield there. Once the collection",
        "page shows your cards, QUIT THAT CHROME WITH Cmd+Q -- Chrome only saves",
        "the login on a clean quit (not when the window is closed by this tool).",
        "The tool then deletes any Google / Discord / Twitch cookies from the",
        "profile, so it keeps the Moxfield session only. Then run `probe` or `pull`.",
    )
    if not args.wait:
        say(
            "Not waiting: the next `probe` or `pull` deletes the sign-in providers'",
            "cookies from the profile.",
        )
        return 0
    say("waiting for that Chrome to quit ...")
    proc.wait()
    say(
        "Chrome quit; the login is saved if you were signed in. Deleting the sign-in",
        "providers' cookies (a Chrome window opens for a moment) ...",
    )
    forget_provider_logins(cfg, say)
    return 0


def _request_lines(request: moxfield.PageRequest) -> list[str]:
    """Describe the page's collection request by its names."""
    headers = [
        f"{name} ({request.scheme})"
        if name == "authorization" and request.scheme
        else name
        for name in request.headers
    ]
    address = f"https://{moxfield.API_HOST}{moxfield.SEARCH_PATH}"
    return [
        f"the page's collection request: GET {address}",
        "  parameters: " + (", ".join(request.params) or "none"),
        "  with a value: " + (", ".join(request.filled) or "none"),
        "  request headers (names only): " + (", ".join(headers) or "none"),
    ]


def _counts(page: moxfield.RowPage) -> dict[str, int | bool]:
    """Return the counts and flags next to the rows: nothing that is a value."""
    return {
        name: value
        for name, value in sorted(page.meta.items())
        if isinstance(value, (bool, int))
        and not any(word in name.lower() for word in _VALUED)
    }


def _copies(rows: list[moxfield.Row]) -> int | None:
    """Return the copies the rows hold; None when a row carries no count."""
    total = 0
    for row in rows:
        quantity = row.get("quantity")
        if isinstance(quantity, bool) or not isinstance(quantity, int):
            return None
        total += quantity
    return total


def _read_for_probe(
    reader: moxfield.Reader,
    limit: int | None,
) -> tuple[list[moxfield.RowPage], str | None]:
    """Read the collection's pages; return them and what stopped the reading."""
    pages: list[moxfield.RowPage] = []
    try:
        for page in reader.pages(limit=limit):
            if not pages:
                total = page.count("totalPages")
                say(
                    "response fields next to the rows: "
                    + (", ".join(page.keys) or "none"),
                    "  " + ", ".join(f"{k}={v}" for k, v in _counts(page).items()),
                    f"reading {limit or total or 1} of {total or '?'} pages, "
                    f"{moxfield.PAUSE:g} s apart ...",
                )
            pages.append(page)
    except moxfield.CollectionFormatError as exc:
        return pages, str(exc)
    return pages, None


def cmd_probe(args: argparse.Namespace) -> int:
    """Check the login; print the fields of the collection's rows."""
    cfg = chrome_config(args)
    with chrome_session(cfg, "about:blank") as page:
        reader = moxfield.Reader(page)
        request = reader.open()
        say(
            "signed in: yes (the collection page asked for its rows)",
            *_request_lines(request),
        )
        pages, problem = _read_for_probe(reader, args.pages)
    rows = [row for page in pages for row in page.rows]
    stats = moxfield.FieldStats()
    for row in rows:
        stats.add(row)
    ids = {str(row["id"]) for row in rows if row.get("id") is not None}
    copies = _copies(rows)
    say(
        f"read {len(pages)} pages: {len(rows)} rows, {len(ids)} distinct row ids, "
        + (f"{copies} copies" if copies is not None else "no count of copies"),
    )
    if problem:
        say(f"validation: FAILED -- {problem}")
    say(f"row fields ({stats.total} rows):", *(f"  {line}" for line in stats.lines()))
    say(
        f"requests the page made to {moxfield.API_HOST}:",
        *(f"  {line}" for line in reader.log.summary()),
    )
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    dump = cfg.state_dir / f"probe-{datetime.now(tz=UTC):%Y%m%d-%H%M%S}.json"
    record = {
        "request": {
            "params": request.params,
            "filled": request.filled,
            "headers": request.headers,
            "scheme": request.scheme,
        },
        "pages": len(pages),
        "rows": len(rows),
        "row_ids": len(ids),
        "copies": copies,
        "meta": _counts(pages[0]) if pages else {},
        "meta_keys": pages[0].keys if pages else (),
        "problem": problem,
        "fields": stats.record(),
        "api_calls": reader.log.summary(),
    }
    dump.write_text(json.dumps(record, indent=1), encoding="utf-8")
    say(f"field names, types and counts written to {dump}")
    return 1 if problem else 0


def _shown(path: Path) -> Path:
    """Return *path* relative to the repository when it lies inside it."""
    return path.relative_to(REPO) if path.is_relative_to(REPO) else path


def _sample(items: list[str]) -> list[str]:
    """Return the first SAMPLE items, and how many more there are."""
    rest = len(items) - SAMPLE
    return [*items[:SAMPLE], *([f"... and {rest} more"] if rest > 0 else [])]


def _printing(row: moxfield.Owned) -> str:
    """Write ``Name (SET) num`` of a row, for messages."""
    return f"{row.name} ({row.set_code.upper()}) {row.collector_number}"


def _read_collection(reader: moxfield.Reader) -> list[moxfield.RowPage]:
    """Read every page of the collection, with the fields ``pull`` needs."""
    pages: list[moxfield.RowPage] = []
    for page in reader.pages(pick=moxfield.PICK):
        if not pages:
            total = page.count("totalPages")
            say(
                f"reading {counted(total or 1, 'page')} of the collection, "
                f"{moxfield.PAUSE:g} s apart ...",
            )
        pages.append(page)
    return pages


def _refuse_digital_paper(paper: list[moxfield.Owned]) -> None:
    """Stop when Moxfield locates a printing in paper that was never printed."""
    digital = sorted({_printing(row) for row in paper if row.digital})
    if not digital:
        return
    msg = (
        f"Moxfield locates {counted(len(digital), 'printing')} in paper that "
        "were released in a video game only:\n  "
        + "\n  ".join(_sample(digital))
        + "\nNobody holds these in paper: an import of MTG Arena cards landed "
        "with the wrong location. Give them the location MTG Arena in Moxfield "
        "(or remove them), then retry."
    )
    raise SystemExit(msg)


def _price_note_lines(snapshot: render.Snapshot) -> list[str]:
    """Warn about the notes that state a price: the graph may not carry them."""
    noted = [render.label(card) for card in render.price_notes(snapshot)]
    if not noted:
        return []
    return [
        (
            f"warning: {counted(len(noted), 'note states', 'notes state')} a price. "
            "The graph models no valuation data, and check_consistency.py fails on "
            "such a note once the collection graph is generated; reword them in "
            "Moxfield:"
        ),
        *(f"  {line}" for line in _sample(noted)),
    ]


def _arena_import_in_paper(
    args: argparse.Namespace,
    snapshot: render.Snapshot,
    previous: render.Snapshot | None,
    gap: render.ArenaGap,
) -> list[str]:
    """Report paper copies gained that are also MTG Arena cards Moxfield lacks.

    Importing the missing-copies CSV with the location left at paper adds the
    MTG Arena cards to the paper collection: Moxfield's MTG Arena cards then
    lack what they lacked before, and the paper rows gained exactly that.
    Enough of them stop the run, unless --paper-is-right says they are held
    in paper too; a few are a note.
    """
    lacking = gap.missing_by_printing()
    gained = render.gained_copies(snapshot, previous)
    both = {key: min(n, lacking[key]) for key, n in gained.items() if key in lacking}
    copies = sum(both.values())
    if not copies:
        return []
    names = sorted(
        {
            f"{card['name']} ({card['set'].upper()}) {card['collector_number']}"
            for card in snapshot["cards"]
            if (card["set"], card["collector_number"]) in both
        },
    )
    listed = [f"  {line}" for line in _sample(names)]
    alike = copies >= LOOKALIKE_COPIES and copies >= LOOKALIKE_SHARE * (
        gap.missing_copies
    )
    if alike and not args.paper_is_right:
        msg = (
            f"\nrefusing to write: the paper collection gained "
            f"{counted(copies, 'copy', 'copies')} since the last pull that are "
            f"{'all' if copies == gap.missing_copies else 'most'} of the MTG Arena "
            "cards Moxfield lacks:\n" + "\n".join(listed) + "\n"
            f"This looks like an import of {render.MISSING_NAME} that landed with "
            "the location paper. Give those rows the location MTG Arena in "
            "Moxfield and retry, or pass --paper-is-right if you hold them in "
            "paper too."
        )
        raise SystemExit(msg)
    gained_copies = counted(copies, "paper copy", "paper copies")
    also = "is also an MTG Arena card" if copies == 1 else "are also MTG Arena cards"
    note = (
        f"note: {gained_copies} gained since the last pull {also} Moxfield lacks "
        "(fine if held in paper too):"
    )
    return [note, *listed]


def _write_outputs(
    args: argparse.Namespace,
    snapshot: render.Snapshot,
    gap: render.ArenaGap | None,
) -> int:
    """Write the snapshot and the missing-copies CSV, unless --dry-run."""
    if args.dry_run:
        say(f"\ndry run: nothing written to {args.out_dir}")
        return 0
    written, removed = render.write_outputs(args.out_dir, snapshot, gap)
    say(
        "",
        *(f"wrote {_shown(path)}" for path in written),
        *(
            f"removed {_shown(path)}: Moxfield lacks no MTG Arena card any more"
            for path in removed
        ),
    )
    if not written and not removed:
        say(f"{args.out_dir}: unchanged")
    if gap is not None and gap.missing:
        say(
            f"Import {render.MISSING_NAME} into Moxfield once, with the location "
            "MTG Arena, then pull again:",
            "it lists what Moxfield lacked at this pull, so a second import would "
            "double those copies.",
        )
    return 0


def cmd_pull(args: argparse.Namespace) -> int:
    """Read the collection from Moxfield; write the snapshot and what is missing."""
    cfg = chrome_config(args)
    previous = render.load_snapshot(args.out_dir / render.SNAPSHOT_NAME)
    arena_csv = render.load_arena_csv(args.out_dir / render.ARENA_CSV_NAME)
    with chrome_session(cfg, "about:blank") as page:
        reader = moxfield.Reader(page)
        reader.open()
        pages = _read_collection(reader)
    try:
        rows = moxfield.collect(pages)
    except moxfield.CollectionFormatError as exc:
        msg = f"collection response: {exc}; {moxfield.RUN_PROBE}"
        raise SystemExit(msg) from None
    paper = [row for row in rows if row.location == "paper"]
    arena = [row for row in rows if row.location == "arena"]
    say(
        f"Moxfield lists {counted(len(rows), 'row')}: {len(paper)} located in "
        f"paper, {len(arena)} on MTG Arena",
    )
    if moxfield.totals_are_partial(pages):
        say(
            "note: Moxfield marks its totals as partial: the rows read were held "
            "to its count of rows, the copies to nothing",
        )
    _refuse_digital_paper(paper)
    snapshot = render.build_snapshot(paper)
    say("", *render.summary_lines(snapshot), *_price_note_lines(snapshot))
    say("", *render.changes(snapshot, previous))
    gap = None
    if arena_csv is None:
        say(
            "",
            f"no {render.ARENA_CSV_NAME} in {args.out_dir}: Moxfield's MTG Arena "
            "cards were not compared (run the MTG Arena tool's pull first)",
        )
    else:
        gap = render.compare_arena(arena, arena_csv)
        say(
            "",
            *render.arena_lines(gap),
            *_arena_import_in_paper(args, snapshot, previous, gap),
        )
    return _write_outputs(args, snapshot, gap)


# -------------------------------------------------------------------------- main


def _parser() -> argparse.ArgumentParser:
    """Return the command-line parser."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=OUT_DIR,
        help="where the snapshot goes (default: the repository root)",
    )
    parser.add_argument("--chrome-binary", type=Path, default=DEFAULT_BINARY)
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=STATE_DIR,
        help="Chrome profile, PID file and the probe's files (outside the repo)",
    )
    parser.add_argument(
        "--profile-dir",
        type=Path,
        default=None,
        help="override the Chrome profile directory",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_login = sub.add_parser(
        "login",
        help="open a plain Chrome window on the tool's profile to sign in",
    )
    p_login.add_argument(
        "--wait",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="wait for that Chrome to quit, then delete the sign-in providers' "
        "cookies from the profile (default); --no-wait returns at once and "
        "leaves that to the next probe or pull",
    )
    p_login.set_defaults(func=cmd_login)

    p_probe = sub.add_parser(
        "probe",
        help="check the login: the fields of the collection's rows and their counts",
    )
    p_probe.add_argument(
        "--pages",
        type=int,
        default=None,
        help="read this many pages of 100 rows only (default: the whole collection)",
    )
    p_probe.set_defaults(func=cmd_probe)

    p_pull = sub.add_parser(
        "pull",
        help="read the collection and write the snapshot and the missing copies",
    )
    p_pull.add_argument("--dry-run", action="store_true", help="write nothing")
    p_pull.add_argument(
        "--paper-is-right",
        action="store_true",
        help="write even if the paper collection gained what Moxfield's MTG Arena "
        "cards lack: those cards are held in paper too",
    )
    p_pull.set_defaults(func=cmd_pull)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run one command; return the exit status."""
    args = _parser().parse_args(argv)
    status: int = args.func(args)
    return status
