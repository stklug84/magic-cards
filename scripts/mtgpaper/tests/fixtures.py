"""A scripted collection page and synthetic rows for the offline tests.

``FakePage`` stands in for the Playwright page: it answers the two scripts
the reader evaluates (``STATE_JS`` and ``READ_JS``) from lists, so nothing
starts Chrome and nothing reaches Moxfield.  The rows are made up.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mtgpaper import moxfield

if TYPE_CHECKING:
    from collections.abc import Callable

#: a login token as the page holds it: must never show up in an output
TOKEN = "made-up-login-token-0123456789"  # noqa: S105 - not a login: the tests search the outputs for it  # nosec B105
#: the text of a note: the probe must never show it
NOTE = "bought from Jamie for 12 EUR"

#: what STATE_JS returns once the page has made its collection request
STATE: dict[str, Any] = {
    "seen": True,
    "params": ["q", "setId", "game", "tradeBinderId", "playStyle", "pageNumber"],
    "filled": ["playStyle", "pageNumber"],
    "headers": ["accept", "authorization", "x-moxfield-version"],
    "scheme": "bearer",
}
REQUEST = moxfield.PageRequest(
    params=("q", "setId", "game", "tradeBinderId", "playStyle", "pageNumber"),
    filled=("playStyle", "pageNumber"),
    headers=("accept", "authorization", "x-moxfield-version"),
    scheme="bearer",
)


def row(row_id: str, name: str, quantity: int = 1, **fields: object) -> moxfield.Row:
    """Return one row of the collection as the API lists it."""
    base: moxfield.Row = {
        "id": row_id,
        "quantity": quantity,
        "condition": "nearMint",
        "game": "paper",
        "finish": "nonFoil",
        "isFoil": False,
        "isProxy": False,
        "createdAtUtc": "2026-11-01T10:00:00.000Z",
        "language": {"id": "LD58", "code": "en", "name": "English"},
        "card": {
            "id": f"card-{row_id}",
            "scryfall_id": f"0000-{row_id}",
            "name": name,
            "set": "cmm",
            "cn": "400",
            "digital": False,
            "colors": ["G", "W"],
            "prices": {"usd": 1.23, "eur": 1.05},
            "cardMarketUrl": f"https://www.cardmarket.com/{row_id}",
        },
    }
    base.update(fields)
    return base


ROWS: list[moxfield.Row] = [
    row("a1", "Arcane Signet", 2, tradeBinder={"id": "b5PJ7", "name": "Trade"}),
    row("b2", "Command Tower", notes=NOTE),
    row("c3", "Sol Ring", 3, finish="foil", isFoil=True, game="arena"),
    row("d4", "Swords to Plowshares", condition="lightlyPlayed"),
    row("e5", "Thought Vessel", tradeBinder={"id": "b5PJ7", "name": "Trade"}),
]


def answer(
    number: int,
    rows: list[moxfield.Row],
    total_pages: int,
    **meta: float,
) -> dict[str, Any]:
    """Return what READ_JS hands over for one page of rows."""
    counts: dict[str, float] = {
        "pageNumber": number,
        "pageSize": moxfield.PAGE_SIZE,
        "totalPages": total_pages,
        "totalResults": len(ROWS),
        "totalOverall": sum(int(r["quantity"]) for r in ROWS),
    }
    counts.update(meta)
    return {
        "status": 200,
        "contentType": "application/json; charset=utf-8",
        "retryAfter": None,
        "keys": sorted([*counts, "data", "isEmpty", "totalPrices"]),
        "meta": {**counts, "isEmpty": False},
        "rows": rows,
    }


def refusal(status: int, **fields: object) -> dict[str, Any]:
    """Return what READ_JS hands over for a request the API refused."""
    return {"status": status, "contentType": "text/html", "retryAfter": None, **fields}


def three_pages() -> list[dict[str, Any]]:
    """Return the answers for ROWS on three pages."""
    return [
        answer(1, ROWS[:2], 3),
        answer(2, ROWS[2:4], 3),
        answer(3, ROWS[4:], 3),
    ]


class FakeResponse:
    """A response the page received, as the request log sees it."""

    def __init__(self, url: str, status: int = 200, method: str = "GET") -> None:
        """Answer *url* with *status*."""
        self.url = url
        self.status = status
        self.request = self
        self.method = method


class FakePage:
    """The collection page: the page script's answers, scripted."""

    def __init__(
        self,
        answers: list[dict[str, Any]] | None = None,
        *,
        states: list[object] | None = None,
        landing: str = moxfield.COLLECTION_URL,
    ) -> None:
        """Answer READ_JS from *answers* and STATE_JS from *states*, in order.

        The last state repeats; *landing* is where opening a page ends up.
        """
        self.answers = list(answers or [])
        self.states = list(states) if states is not None else [STATE]
        self.landing = landing
        self.url = "about:blank"
        self.scripts: list[str] = []
        self.handlers: dict[str, Callable[[Any], None]] = {}
        #: what the reader did, in order: ("init" | "goto" | "read" | "wait", detail)
        self.calls: list[tuple[str, Any]] = []

    def on(self, event: str, handler: Callable[[Any], None]) -> None:
        """Register a page event handler."""
        self.handlers[event] = handler

    def add_init_script(self, script: str) -> None:
        """Install a script for the pages opened from now on."""
        self.scripts.append(script)
        self.calls.append(("init", None))

    def goto(self, url: str, wait_until: str | None = None) -> None:
        """Open *url*; the page ends up at the landing address."""
        self.calls.append(("goto", (url, wait_until)))
        self.url = self.landing

    def wait_for_timeout(self, timeout: float) -> None:
        """Let the page work for *timeout* milliseconds."""
        self.calls.append(("wait", timeout))

    def evaluate(self, script: str, arg: object = None) -> object:
        """Run one of the reader's two scripts."""
        if script == moxfield.STATE_JS:
            return self.states.pop(0) if len(self.states) > 1 else self.states[0]
        if script == moxfield.READ_JS:
            self.calls.append(("read", arg))
            return self.answers.pop(0)
        msg = f"unexpected script {script!r}"
        raise AssertionError(msg)

    def done(self, kind: str) -> list[Any]:
        """Return the details of every call of *kind*, in order."""
        return [detail for name, detail in self.calls if name == kind]
