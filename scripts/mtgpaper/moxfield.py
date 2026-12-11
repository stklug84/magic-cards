"""Everything that depends on how moxfield.com is built.

Moxfield's collection page loads the collection from the site's private API,
``api2.moxfield.com/v1/collections/search``, a page of rows at a time, and the
API answers only requests that carry the login token the page keeps in memory:
the session cookie alone gets HTTP 401.  So the collection is read by the page
itself.  A script installed before the page loads (``HOOK_JS``) remembers the
collection request the page makes, its address and its headers, and repeats it
page by page with the browser's own ``fetch``.  The token stays in that
script's closure: this module is handed row fields and header *names*, never a
header value.

The collection is read like a person paging through it: one request at a
time, ``PAUSE`` seconds apart.  When the site changes, this is the module to
fix; the ``probe`` command prints what it sees.
"""

from __future__ import annotations

import re
import time
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from playwright.sync_api import Page, Response

ORIGIN = "https://moxfield.com"
COLLECTION_URL = f"{ORIGIN}/collection"
API_HOST = "api2.moxfield.com"
SEARCH_PATH = "/v1/collections/search"
#: the command line of this tool, for the hints in messages
TOOL = "uv run scripts/paper_collection.py"

NOT_SIGNED_IN = (
    "Not signed in to Moxfield on the tool's Chrome profile.\n"
    f"Run `{TOOL} login`, sign in to Moxfield in the window that opens, "
    "quit that window with Cmd+Q, then retry."
)
RUN_PROBE = f"run `{TOOL} probe` to see what the site returns now"

#: rows asked for per request; the API answers 100 at most
PAGE_SIZE = 100
#: seconds between two requests
PAUSE = 1.0
#: seconds to wait before a failed request is tried again, and how often
RETRY_PAUSE = 5.0
RATE_LIMIT_PAUSE = 30.0
ATTEMPTS = 3
#: more pages than this is a loop, not a collection (40,000 rows)
MAX_PAGES = 400
#: how long to wait for the page's own collection request: polls, and the
#: milliseconds between two
REQUEST_POLLS = 120
POLL_MS = 500
#: the paging parameters every request sets; all other parameters keep the
#: page's value when it is blank and are blanked when it is not (a filter)
SORT = {"sortType": "cardName", "sortDirection": "ascending"}
#: parameters that are no filter: they keep the value the page sent
KEEP = ("playStyle", "pricingProvider")
#: the paths of the site's sign-in pages
SIGN_IN_PATHS = ("/account/signin", "/account/login", "/signin", "/login")

#: the fields of a row ``pull`` asks the page for (dotted paths): the page
#: hands over these and nothing else, so no price and no account data
#: leaves it
ROW_ID = "id"
QUANTITY = "quantity"
FINISH = "finish"
CONDITION = "condition"
LOCATION = "game"
NOTES = "notes"
ALTER = "isAlter"
PROXY = "isProxy"
LANGUAGE = "language.code"
BINDER = "tradeBinder.name"
NAME = "card.name"
SET_CODE = "card.set"
NUMBER = "card.cn"
SCRYFALL_ID = "card.scryfall_id"
DIGITAL = "card.digital"
PICK = [
    ROW_ID,
    QUANTITY,
    FINISH,
    CONDITION,
    LOCATION,
    NOTES,
    ALTER,
    PROXY,
    LANGUAGE,
    BINDER,
    NAME,
    SET_CODE,
    NUMBER,
    SCRYFALL_ID,
    DIGITAL,
]
#: Moxfield's words for a finish, a condition and a location -> the tool's
#: (``render.FINISHES``, ``render.CONDITIONS``, ``paper`` / ``arena``)
FINISHES = {"nonFoil": "nonfoil", "foil": "foil", "etched": "etched"}
CONDITIONS = {
    "nearMint": "near_mint",
    "lightlyPlayed": "lightly_played",
    "moderatelyPlayed": "moderately_played",
    "heavilyPlayed": "heavily_played",
    "damaged": "damaged",
}
LOCATIONS = {"paper": "paper", "arena": "arena"}

# Installed in the page before its own scripts run.  It wraps the two ways a
# page sends requests (XMLHttpRequest and fetch) to remember the collection
# request and the latest Authorization header sent to the API, both in this
# closure, and offers two functions: ``state`` (names only) and ``read`` (one
# page of rows).  No function returns a header value.
HOOK_JS = """
(() => {
  if (window.top !== window || window.__mtgPaper) return;
  const host = location.hostname;
  if (host !== 'moxfield.com' && !host.endsWith('.moxfield.com')) return;

  const API_HOST = 'api2.moxfield.com';
  const SEARCH_PATH = '/v1/collections/search';
  const SCHEMES = ['bearer', 'basic', 'token', 'jwt'];
  const seen = { search: null, authorization: null };

  const parse = (url) => {
    try { return new URL(String(url), location.href); } catch (error) { return null; }
  };
  const note = (method, url, headers) => {
    const target = parse(url);
    if (!target || target.protocol !== 'https:' || target.host !== API_HOST) return;
    if (headers.authorization) seen.authorization = headers.authorization;
    if (method === 'GET' && target.pathname === SEARCH_PATH) {
      seen.search = { url: target.href, headers: Object.assign({}, headers) };
    }
  };

  const requests = new WeakMap();
  const xhr = XMLHttpRequest.prototype;
  const xhrOpen = xhr.open;
  const xhrSetRequestHeader = xhr.setRequestHeader;
  const xhrSend = xhr.send;
  xhr.open = function open(method, url) {
    try {
      const verb = String(method).toUpperCase();
      requests.set(this, { method: verb, url: url, headers: {} });
    } catch (error) { /* never break the page */ }
    return xhrOpen.apply(this, arguments);
  };
  xhr.setRequestHeader = function setRequestHeader(name, value) {
    try {
      const request = requests.get(this);
      if (request) request.headers[String(name).toLowerCase()] = String(value);
    } catch (error) { /* never break the page */ }
    return xhrSetRequestHeader.apply(this, arguments);
  };
  xhr.send = function send() {
    try {
      const request = requests.get(this);
      if (request) note(request.method, request.url, request.headers);
    } catch (error) { /* never break the page */ }
    return xhrSend.apply(this, arguments);
  };

  const pageFetch = window.fetch;
  window.fetch = function fetch(input, init) {
    try {
      const request = input instanceof Request ? input : null;
      const headers = {};
      const add = (source) => {
        if (!source) return;
        new Headers(source).forEach((value, name) => {
          headers[name.toLowerCase()] = value;
        });
      };
      if (request) add(request.headers);
      if (init) add(init.headers);
      const method = (init && init.method) || (request && request.method) || 'GET';
      note(String(method).toUpperCase(), request ? request.url : input, headers);
    } catch (error) { /* never break the page */ }
    return pageFetch.apply(this, arguments);
  };

  const state = () => {
    const search = seen.search ? new URL(seen.search.url) : null;
    const names = search ? Array.from(new Set(search.searchParams.keys())) : [];
    const word = String(seen.authorization || '').split(' ')[0].toLowerCase();
    let scheme = null;
    if (seen.authorization) scheme = SCHEMES.includes(word) ? word : 'other';
    return {
      seen: Boolean(search),
      params: names,
      filled: names.filter((name) => search.searchParams.get(name).trim() !== ''),
      headers: seen.search ? Object.keys(seen.search.headers).sort() : [],
      scheme: scheme,
    };
  };

  const pick = (row, paths) => {
    const out = {};
    for (const path of paths) {
      let value = row;
      for (const key of path.split('.')) {
        value = value !== null && typeof value === 'object' ? value[key] : undefined;
        if (value === undefined) break;
      }
      if (value !== undefined) out[path] = value;
    }
    return out;
  };

  const read = async (args) => {
    if (!seen.search) return { error: 'no-request' };
    const url = new URL(seen.search.url);
    for (const name of Array.from(new Set(url.searchParams.keys()))) {
      const blank = url.searchParams.get(name).trim() === '';
      if (!blank && !args.keep.includes(name)) url.searchParams.set(name, '');
    }
    for (const [name, value] of Object.entries(args.set)) {
      url.searchParams.set(name, String(value));
    }
    const headers = Object.assign({}, seen.search.headers);
    if (seen.authorization) headers.authorization = seen.authorization;
    let response;
    try {
      response = await pageFetch.call(window, url.href, {
        method: 'GET',
        headers: headers,
        credentials: 'include',
      });
    } catch (error) {
      return { error: 'network' };
    }
    const result = {
      status: response.status,
      contentType: response.headers.get('content-type') || '',
      retryAfter: response.headers.get('retry-after'),
    };
    let body = null;
    try { body = JSON.parse(await response.text()); } catch (error) { body = null; }
    const object = body !== null && typeof body === 'object' && !Array.isArray(body);
    if (!response.ok || !object) return result;
    result.keys = Object.keys(body).sort();
    result.meta = {};
    for (const [name, value] of Object.entries(body)) {
      const counted = typeof value === 'number' || typeof value === 'boolean';
      if (counted) result.meta[name] = value;
    }
    if (Array.isArray(body.data)) {
      const rows = body.data;
      result.rows = args.pick ? rows.map((row) => pick(row, args.pick)) : rows;
    }
    return result;
  };

  const offered = Object.freeze({ state, read });
  Object.defineProperty(window, '__mtgPaper', { value: offered });
})();
"""

STATE_JS = "() => (window.__mtgPaper ? window.__mtgPaper.state() : null)"
READ_JS = (
    "(args) => (window.__mtgPaper ? window.__mtgPaper.read(args) "
    ": { error: 'no-hook' })"
)

#: how many distinct values of a field the probe counts before it gives up
VALUE_CAP = 12
#: a value the probe may show: a short word or label, not a sentence
_PLAIN = re.compile(r"^[\w .&'/+-]{1,40}$")
#: field names whose values the probe never shows, whatever they look like
_PRIVATE_WORDS = (
    "note",
    "annot",
    "comment",
    "descr",
    "memo",
    "remark",
    "text",
    "mail",
    "user",
    "display",
    "token",
    "secret",
    "password",
    "price",
    "url",
    "uri",
)
_ID_LIKE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-|^\d{4,}$|^[0-9a-f]{16,}$", re.IGNORECASE
)
#: a path segment of the API that names a thing, not an account or a card
_WORD = re.compile(r"^(?:v\d+|[a-z]+(?:-[a-z]+)*)$")
#: path segments followed by an account's name
_PEOPLE = frozenset({"users", "user", "u", "profiles", "profile"})

#: one row of the collection as the page hands it over: every field of the
#: API's row, or the picked paths only
Row = dict[str, Any]


class CollectionFormatError(ValueError):
    """The collection response is not shaped as this tool expects."""


@dataclass(frozen=True)
class Owned:
    """One row of the Moxfield collection: copies of one printing kept alike.

    In the tool's own words, whatever Moxfield calls them: the finish is
    one of ``render.FINISHES``, the condition one of ``render.CONDITIONS``,
    the location ``paper`` or ``arena``.
    """

    #: the card name as Scryfall writes it
    name: str
    #: the printing: Scryfall's set code, lower-case, and collector number
    set_code: str
    collector_number: str
    scryfall_id: str | None
    quantity: int
    finish: str
    condition: str
    #: the language's code, lower-case (en, de)
    language: str
    #: where the copies are: ``paper`` or ``arena``
    location: str
    #: the name of the binder the copies are kept in; None for none
    binder: str | None = None
    #: the collector's note on the copies; None for none
    notes: str | None = None
    alter: bool = False
    proxy: bool = False
    #: the printing exists in a video game only: nobody holds it in paper
    digital: bool = False


@dataclass(frozen=True)
class PageRequest:
    """The collection request the page made, by its names: no value of a header."""

    #: the names of its query parameters, and those that carried a value
    params: tuple[str, ...]
    filled: tuple[str, ...]
    #: the names of its request headers
    headers: tuple[str, ...]
    #: the scheme of its Authorization header (``bearer``); None without one
    scheme: str | None


@dataclass(frozen=True)
class ApiCall:
    """One request the page made to Moxfield's API."""

    method: str
    #: the path with account names and ids replaced
    path: str
    status: int


@dataclass(frozen=True)
class RowPage:
    """One page of the collection."""

    number: int
    rows: list[Row]
    #: the numbers and flags next to the rows (totals, the paging)
    meta: dict[str, int | float | bool]
    #: the names of every field next to the rows
    keys: tuple[str, ...]

    def count(self, name: str) -> int | None:
        """Return the whole number the response gives for *name*, else None."""
        value = self.meta.get(name)
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        return value


# --------------------------------------------------------------------- addresses


def is_search_url(url: str) -> bool:
    """Tell whether *url* is the collection request of the collection page."""
    parts = urllib.parse.urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.netloc == API_HOST
        and parts.path == SEARCH_PATH
    )


def is_sign_in(url: str) -> bool:
    """Tell whether *url* is one of the site's sign-in pages."""
    path = urllib.parse.urlsplit(url).path.rstrip("/").lower()
    return path.endswith(SIGN_IN_PATHS)


def masked_path(path: str) -> str:
    """Return an API path with account names and ids replaced, for printing."""
    out: list[str] = []
    for segment in path.split("/"):
        names_a_person = bool(out) and out[-1] in _PEOPLE
        word = _WORD.match(segment) is not None and not names_a_person
        out.append(segment if not segment or word else "<id>")
    return "/".join(out)


class ApiLog:
    """The requests the page made to Moxfield's API: method, path and status."""

    def __init__(self) -> None:
        """Start with no request seen."""
        self.calls: list[ApiCall] = []

    def note(self, response: Response) -> None:
        """Record *response* when it comes from the API (a page event handler)."""
        parts = urllib.parse.urlsplit(response.url)
        if parts.netloc != API_HOST:
            return
        call = ApiCall(
            response.request.method, masked_path(parts.path), response.status
        )
        self.calls.append(call)

    def summary(self) -> list[str]:
        """Return one line per distinct request, with how often it was made."""
        counts = Counter(self.calls)
        return [
            f"{call.method} {call.path} -> HTTP {call.status}"
            + (f" (x{count})" if count > 1 else "")
            for call, count in sorted(
                counts.items(),
                key=lambda item: (item[0].path, item[0].method, item[0].status),
            )
        ]


# ---------------------------------------------------------- the page's own request


def parse_state(state: object) -> PageRequest | None:
    """Return the request ``STATE_JS`` describes; None while the page made none."""
    if not isinstance(state, dict) or not state.get("seen"):
        return None

    def names(key: str) -> tuple[str, ...]:
        values = state.get(key)
        return tuple(str(v) for v in values) if isinstance(values, list) else ()

    scheme = state.get("scheme")
    return PageRequest(
        params=names("params"),
        filled=names("filled"),
        headers=names("headers"),
        scheme=str(scheme) if scheme else None,
    )


def _no_request(log: ApiLog) -> str:
    """Say that the collection page did not load its rows, and what it did."""
    made = log.summary()
    seen = (
        "The page made these requests to Moxfield's API:\n  " + "\n  ".join(made)
        if made
        else "The page made no request to Moxfield's API at all."
    )
    return (
        f"The collection page did not ask {API_HOST}{SEARCH_PATH} for its rows "
        f"within {REQUEST_POLLS * POLL_MS // 1000}s. {seen}\n"
        f"If you are not signed in, or the page asks whether you are human, run "
        f"`{TOOL} login`, get the collection page to show your cards in that "
        "window, quit it with Cmd+Q and retry."
    )


class Reader:
    """Reads the collection through the signed-in collection page."""

    def __init__(
        self,
        page: Page,
        pause: Callable[[float], None] | None = None,
    ) -> None:
        """Watch *page*'s requests to the API and install the page script.

        Call this before the page loads Moxfield: the script only sees the
        requests of pages opened after it.  *pause* waits the given seconds
        (``time.sleep`` unless a test says otherwise).
        """
        self.page = page
        self.pause = pause if pause is not None else time.sleep
        self.log = ApiLog()
        self._renewed = False
        page.on("response", self.log.note)
        page.add_init_script(HOOK_JS)

    def open(self) -> PageRequest:
        """Open the collection page and wait for its own collection request."""
        self.page.goto(COLLECTION_URL, wait_until="domcontentloaded")
        for _ in range(REQUEST_POLLS):
            try:
                state: object = self.page.evaluate(STATE_JS)
            except Exception:  # noqa: BLE001 - the page is navigating; ask again
                state = None
            request = parse_state(state)
            if request is not None:
                return request
            if is_sign_in(self.page.url):
                raise SystemExit(NOT_SIGNED_IN)
            self.page.wait_for_timeout(POLL_MS)
        raise SystemExit(_no_request(self.log))

    def _read(self, number: int, pick: list[str] | None) -> dict[str, Any]:
        """Ask the page for one page of rows; return the page script's result."""
        args = {
            "keep": list(KEEP),
            "set": {"pageNumber": number, "pageSize": PAGE_SIZE, **SORT},
            "pick": pick,
        }
        result: object = self.page.evaluate(READ_JS, args)
        if not isinstance(result, dict):
            msg = f"the page script returned no result for page {number}; {RUN_PROBE}"
            raise SystemExit(msg)
        return result

    def _recover(self, number: int, result: dict[str, Any], attempt: int) -> None:
        """Get ready to ask for page *number* again, or stop the run.

        A request that failed for a passing reason (the network, a rate
        limit, a server error) is worth ATTEMPTS requests, each after a
        pause; a token that ran out is worth one fresh page view per run.
        Everything else stops the run: signed out, refused, a changed site.
        """
        if result.get("error") in {"no-hook", "no-request"}:
            msg = (
                "The collection page was replaced while it was read (the page "
                f"script is gone); retry, or {RUN_PROBE}"
            )
            raise SystemExit(msg)
        last = attempt >= ATTEMPTS
        if result.get("error") == "network":
            if last:
                msg = f"page {number}: the request did not reach Moxfield; retry later"
                raise SystemExit(msg)
            self.pause(RETRY_PAUSE)
            return
        status = int(result.get("status", 0))
        if status == HTTPStatus.UNAUTHORIZED:
            if self._renewed:
                raise SystemExit(NOT_SIGNED_IN)
            # the page's token ran out: a fresh page view gets a new one
            self._renewed = True
            self.open()
            return
        if status == HTTPStatus.TOO_MANY_REQUESTS and not last:
            self.pause(_retry_after(result.get("retryAfter")))
            return
        if status >= HTTPStatus.INTERNAL_SERVER_ERROR and not last:
            self.pause(RETRY_PAUSE)
            return
        raise SystemExit(_refused(number, status, result))

    def page_of_rows(self, number: int, pick: list[str] | None = None) -> RowPage:
        """Return page *number* of the collection, asking again after a failure."""
        attempt = 0
        while True:
            attempt += 1
            result = self._read(number, pick)
            if result.get("status") == HTTPStatus.OK and "meta" in result:
                return row_page(number, result)
            self._recover(number, result, attempt)

    def pages(
        self,
        pick: list[str] | None = None,
        limit: int | None = None,
    ) -> Iterator[RowPage]:
        """Yield the pages of the collection in order, ``PAUSE`` seconds apart.

        *pick* names the row fields to hand over (dotted paths); without it a
        row comes with every field.  *limit* stops after that many pages.
        """
        number = 1
        while True:
            page = self.page_of_rows(number, pick)
            yield page
            total = page.count("totalPages")
            if total is None or number >= total or not page.rows:
                return
            if limit is not None and number >= limit:
                return
            if number >= MAX_PAGES:
                msg = (
                    f"Moxfield lists {total} pages; stopped after {MAX_PAGES} "
                    f"({MAX_PAGES * PAGE_SIZE} rows). {RUN_PROBE}"
                )
                raise SystemExit(msg)
            number += 1
            self.pause(PAUSE)


def _retry_after(value: object) -> float:
    """Return the seconds to wait after HTTP 429: the server's, or our own."""
    if isinstance(value, str) and value.strip().isdigit():
        return float(min(max(int(value), 1), 300))
    return RATE_LIMIT_PAUSE


def _refused(number: int, status: int, result: dict[str, Any]) -> str:
    """Say why page *number* could not be read."""
    if status == HTTPStatus.TOO_MANY_REQUESTS:
        return (
            f"page {number}: Moxfield rate-limited the requests (HTTP 429); wait a "
            "while and retry"
        )
    if status == HTTPStatus.FORBIDDEN:
        return (
            f"page {number}: Moxfield refused the request (HTTP 403). Run `{TOOL} "
            "login`, check that the collection page shows your cards in that "
            "window, quit it with Cmd+Q and retry."
        )
    if status == HTTPStatus.OK:
        kind = result.get("contentType") or "no content type"
        return (
            f"page {number}: the response was not a JSON object ({kind}); {RUN_PROBE}"
        )
    return f"page {number}: HTTP {status}; {RUN_PROBE}"


def row_page(number: int, result: dict[str, Any]) -> RowPage:
    """Return the page of rows in the page script's *result*, checked."""
    keys = result.get("keys")
    names = tuple(str(k) for k in keys) if isinstance(keys, list) else ()
    rows = result.get("rows")
    if not isinstance(rows, list):
        msg = (
            f"page {number}: expected a 'data' list of rows in the response "
            f"(its fields: {', '.join(names) or 'none'})"
        )
        raise CollectionFormatError(msg)
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            msg = f"page {number}: data[{index}] is not an object"
            raise CollectionFormatError(msg)
    raw = result.get("meta")
    meta = (
        {
            str(name): value
            for name, value in raw.items()
            if isinstance(value, (int, float))
        }
        if isinstance(raw, dict)
        else {}
    )
    answered = meta.get("pageNumber")
    if answered is not None and answered != number:
        msg = f"page {number}: the response is page {answered}"
        raise CollectionFormatError(msg)
    return RowPage(number=number, rows=rows, meta=meta, keys=names)


# --------------------------------------------------- the rows in the tool's words


def _text(raw: Row, path: str) -> str | None:
    """Return the text of a picked field, tidied; None for none or a blank one.

    Line ends are made alike and trailing blanks go, so a note reads the
    same whatever system it was typed on.
    """
    value = raw.get(path)
    if value is None:
        return None
    if not isinstance(value, str):
        msg = f"{path} is not text"
        raise CollectionFormatError(msg)
    lines = value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip() or None


def _needed(raw: Row, path: str) -> str:
    """Return the text of a picked field every row carries."""
    text = _text(raw, path)
    if text is None:
        msg = f"no {path}"
        raise CollectionFormatError(msg)
    return text


def _flag(raw: Row, path: str) -> bool:
    """Return a yes/no field; a row without it says no."""
    value = raw.get(path, False)
    if not isinstance(value, bool):
        msg = f"{path} is not true or false"
        raise CollectionFormatError(msg)
    return value


def _word(raw: Row, path: str, known: dict[str, str]) -> str:
    """Return the tool's word for one of Moxfield's (a finish, a condition)."""
    value = raw.get(path)
    if not isinstance(value, str) or value not in known:
        msg = f"{path} is {value!r}, none of {', '.join(known)}"
        raise CollectionFormatError(msg)
    return known[value]


def owned_row(raw: Row) -> Owned:
    """Return one picked row in the tool's own words, checked.

    Raises CollectionFormatError for a field that is missing or not what
    the tool knows: a changed response must never be written out as the
    collection.
    """
    quantity = raw.get(QUANTITY)
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
        msg = f"{QUANTITY} is {quantity!r}, not a count of one or more"
        raise CollectionFormatError(msg)
    return Owned(
        name=_needed(raw, NAME),
        set_code=_needed(raw, SET_CODE).lower(),
        collector_number=_needed(raw, NUMBER),
        scryfall_id=_text(raw, SCRYFALL_ID),
        quantity=quantity,
        finish=_word(raw, FINISH, FINISHES),
        condition=_word(raw, CONDITION, CONDITIONS),
        language=_needed(raw, LANGUAGE).lower(),
        location=_word(raw, LOCATION, LOCATIONS),
        binder=_text(raw, BINDER),
        notes=_text(raw, NOTES),
        alter=_flag(raw, ALTER),
        proxy=_flag(raw, PROXY),
        digital=_flag(raw, DIGITAL),
    )


def _elsewhere(strangers: dict[str, list[str]]) -> str:
    """Say which rows are located where the tool knows no collection."""
    lines = [
        f"  {where!r}: {len(names)} rows, e.g. {', '.join(sorted(names)[:3])}"
        for where, names in sorted(strangers.items())
    ]
    return (
        "Moxfield locates rows where this tool knows no collection (it knows "
        f"{' and '.join(LOCATIONS)}):\n" + "\n".join(lines) + "\n"
        "Give them one of these locations in Moxfield, then retry."
    )


def totals_are_partial(pages: list[RowPage]) -> bool:
    """Tell whether Moxfield marks the totals of its response as partial.

    The response then counts its rows, which the paging rests on, but its
    number of copies may not cover the whole collection.
    """
    return bool(pages) and pages[-1].meta.get("areTotalsPartial") is True


def collect(pages: list[RowPage]) -> list[Owned]:
    """Return every row of the collection once, in the tool's own words.

    The pages must hold exactly the rows and copies Moxfield counts: a row
    that moved from one page to the next while the collection was read is
    kept once, and a missing one stops the run. So does a row located
    somewhere else than in paper or on MTG Arena. Where Moxfield marks its
    totals as partial (totals_are_partial), only the rows are held to them.
    """
    rows: dict[str, Owned] = {}
    strangers: dict[str, list[str]] = {}
    for page in pages:
        for raw in page.rows:
            row_id = raw.get(ROW_ID)
            if not isinstance(row_id, str) or not row_id:
                msg = f"page {page.number}: a row has no {ROW_ID}"
                raise CollectionFormatError(msg)
            where = raw.get(LOCATION)
            if isinstance(where, str) and where not in LOCATIONS:
                strangers.setdefault(where, []).append(str(raw.get(NAME)))
                continue
            try:
                rows.setdefault(row_id, owned_row(raw))
            except CollectionFormatError as exc:
                msg = f"page {page.number}, {raw.get(NAME)!r}: {exc}"
                raise CollectionFormatError(msg) from None
    if strangers:
        raise SystemExit(_elsewhere(strangers))
    listed = pages[-1].count("totalResults") if pages else None
    counted = pages[-1].count("totalOverall") if pages else None
    if listed is None or counted is None:
        msg = "the response counts neither its rows (totalResults) nor its copies"
        raise CollectionFormatError(msg)
    copies = sum(row.quantity for row in rows.values())
    copies_differ = copies != counted and not totals_are_partial(pages)
    if len(rows) != listed or copies_differ:
        msg = (
            f"Moxfield counts {listed} rows and {counted} copies, the pages held "
            f"{len(rows)} rows and {copies} copies: the collection changed while "
            "it was read, or the site changed. Retry; if it stays, "
            f"{RUN_PROBE}."
        )
        raise SystemExit(msg)
    return list(rows.values())


# ----------------------------------------------------------------- probe support


def _kind(value: object) -> str:
    """Name the JSON type of a scalar."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    return type(value).__name__


def is_private(name: str) -> bool:
    """Tell whether the values of a field called *name* stay unshown.

    Free text (notes), account data, prices and ids, by the field's name.
    """
    lowered = name.lower()
    return (
        lowered == "id"
        or name.endswith(("Id", "_id", "ID"))
        or any(word in lowered for word in _PRIVATE_WORDS)
    )


@dataclass
class FieldStat:
    """What the probe learned about one field of the rows."""

    #: rows that carry the field
    rows: int = 0
    #: the JSON types of its values
    kinds: set[str] = field(default_factory=set)
    #: its distinct text and yes/no values with their counts; None once there
    #: are more than VALUE_CAP
    values: Counter[str] | None = field(default_factory=Counter)

    def shown(self, name: str) -> dict[str, int] | None:
        """Return the values to show for a field called *name*; None for none.

        Only the few distinct values of a field that is a choice (a
        condition, a finish, a location) are shown: never text, a price, an
        account or an id.
        """
        if self.values is None or not self.values or is_private(name):
            return None
        if not self.kinds <= {"str", "bool", "null"}:
            return None
        if not all(_PLAIN.match(value) for value in self.values):
            return None
        return dict(sorted(self.values.items(), key=lambda item: (-item[1], item[0])))


class FieldStats:
    """The names, types and counts of the fields of the collection's rows."""

    def __init__(self) -> None:
        """Start with no row seen."""
        self.total = 0
        self.fields: dict[str, FieldStat] = {}

    def add(self, row: Row) -> None:
        """Count the fields of one row."""
        self.total += 1
        seen: set[str] = set()
        for key, value in row.items():
            self._walk(_key(key), value, seen)
        for path in seen:
            self.fields[path].rows += 1

    def _walk(self, path: str, value: object, seen: set[str]) -> None:
        """Count *value* at *path* and everything below it."""
        stat = self.fields.setdefault(path, FieldStat())
        seen.add(path)
        if isinstance(value, dict):
            stat.kinds.add("object")
            for key, item in value.items():
                self._walk(f"{path}.{_key(key)}", item, seen)
        elif isinstance(value, list):
            stat.kinds.add("list")
            for item in value:
                self._walk(f"{path}[]", item, seen)
        else:
            stat.kinds.add(_kind(value))
            if isinstance(value, (str, bool)) and stat.values is not None:
                stat.values[
                    str(value).lower() if isinstance(value, bool) else value
                ] += 1
                if len(stat.values) > VALUE_CAP:
                    stat.values = None

    def lines(self) -> list[str]:
        """Return one line per field: its types, how many rows carry it, values."""
        out = []
        for path in sorted(self.fields):
            stat = self.fields[path]
            line = (
                f"{path}: {'/'.join(sorted(stat.kinds))}, in {stat.rows} of "
                f"{self.total} rows"
            )
            shown = stat.shown(_leaf(path))
            if shown is not None:
                line += ": " + ", ".join(f"{value} ({n})" for value, n in shown.items())
            out.append(line)
        return out

    def record(self) -> dict[str, object]:
        """Return the stats as written to the probe's file: no hidden value."""
        return {
            path: {
                "rows": stat.rows,
                "kinds": sorted(stat.kinds),
                "values": stat.shown(_leaf(path)),
            }
            for path, stat in sorted(self.fields.items())
        }


def _key(key: object) -> str:
    """Return a field name, or ``<id>`` for a key that is an id."""
    name = str(key)
    return "<id>" if _ID_LIKE.match(name) else name


def _leaf(path: str) -> str:
    """Return the last name of a dotted field path."""
    return path.rsplit(".", 1)[-1].removesuffix("[]")
