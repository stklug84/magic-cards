"""Read the paper collection from Moxfield with the Chrome browser.

Moxfield's CSV export leaves out what the collection page shows next to a
card: the binder it is in, its location (paper or MTG Arena) and its notes.
The page loads all of that from Moxfield's private API, which answers the
signed-in page only.  So this drives a real Chrome on a dedicated profile:
``login`` opens a plain window to sign in once; ``probe`` attaches to that
profile over CDP, opens the collection page and lets the page itself read
the collection, one request a second.  The login never leaves Chrome.

    uv run scripts/paper_collection.py login   # once: sign in, then Cmd+Q
    uv run scripts/paper_collection.py probe   # signed in? the rows' fields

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
from mtgpaper import moxfield

#: the tool's Chrome profile and the probe's files, outside the repository
STATE_DIR = Path("~/.cache/moxfield-collection").expanduser()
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
        "profile, so it keeps the Moxfield session only. Then run `probe`.",
    )
    if not args.wait:
        say(
            "Not waiting: the next `probe` deletes the sign-in providers' cookies",
            "from the profile.",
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


# -------------------------------------------------------------------------- main


def _parser() -> argparse.ArgumentParser:
    """Return the command-line parser."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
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
        "leaves that to the next probe",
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
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run one command; return the exit status."""
    args = _parser().parse_args(argv)
    status: int = args.func(args)
    return status
