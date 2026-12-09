"""Moxfield: the addresses, the page's request, the paging and the probe's stats."""

from __future__ import annotations

import json
import unittest
from typing import TYPE_CHECKING, Any, cast
from unittest import mock

from mtgpaper import moxfield
from mtgpaper.tests.fixtures import (
    NOTE,
    REQUEST,
    ROWS,
    STATE,
    FakePage,
    FakeResponse,
    answer,
    owned,
    pages_of,
    picked,
    refusal,
    row,
    three_pages,
)

if TYPE_CHECKING:
    from playwright.sync_api import Page, Response

API = "https://api2.moxfield.com"


def _reader(page: FakePage) -> tuple[moxfield.Reader, list[float]]:
    """Return a reader on *page* and the list its pauses are recorded in."""
    pauses: list[float] = []
    return moxfield.Reader(cast("Page", page), pause=pauses.append), pauses


class UrlTests(unittest.TestCase):
    """The addresses of the collection request and the sign-in pages."""

    def test_the_collection_request_is_recognised_on_the_api_host_only(self) -> None:
        """Only https://api2.moxfield.com/v1/collections/search matches."""
        self.assertTrue(moxfield.is_search_url(f"{API}/v1/collections/search?q=+"))
        for url in (
            "https://moxfield.com/v1/collections/search",
            "http://api2.moxfield.com/v1/collections/search",
            f"{API}/v1/collections/search/abc",
            f"{API}/v1/trade-binders",
            "https://api2.moxfield.com.evil.example/v1/collections/search",
        ):
            with self.subTest(url=url):
                self.assertFalse(moxfield.is_search_url(url))

    def test_sign_in_pages(self) -> None:
        """A redirect to the sign-in page means: not signed in."""
        self.assertTrue(
            moxfield.is_sign_in("https://moxfield.com/account/signin?redirect=%2Fx")
        )
        self.assertTrue(moxfield.is_sign_in("https://moxfield.com/account/login/"))
        self.assertFalse(moxfield.is_sign_in(moxfield.COLLECTION_URL))

    def test_masked_path_hides_ids_and_account_names(self) -> None:
        """Printed API paths keep their words and lose everything else."""
        self.assertEqual(
            moxfield.masked_path("/v1/collections/search"), "/v1/collections/search"
        )
        self.assertEqual(
            moxfield.masked_path("/v1/trade-binders/b5PJ7"), "/v1/trade-binders/<id>"
        )
        self.assertEqual(
            moxfield.masked_path("/v2/users/somebody/decks"), "/v2/users/<id>/decks"
        )
        self.assertEqual(
            moxfield.masked_path("/v3/decks/all/8Dr6F5OcBkCMs1E-WbFdFw"),
            "/v3/decks/all/<id>",
        )


class RequestLogTests(unittest.TestCase):
    """The requests the page made to the API."""

    def test_only_the_api_host_is_recorded_and_paths_are_masked(self) -> None:
        """Other hosts are ignored; equal requests are counted."""
        log = moxfield.ApiLog()
        for response in (
            FakeResponse(f"{API}/v1/collections/search?q=+&pageNumber=1"),
            FakeResponse(f"{API}/v1/collections/search?q=+&pageNumber=2"),
            FakeResponse(f"{API}/v1/trade-binders/b5PJ7", 404),
            FakeResponse("https://moxfield.com/collection"),
            FakeResponse("https://ads.example/v1/collections/search"),
            FakeResponse(f"{API}/v1/account/token/refresh", 200, "POST"),
        ):
            log.note(cast("Response", response))
        self.assertEqual(
            log.summary(),
            [
                "POST /v1/account/token/refresh -> HTTP 200",
                "GET /v1/collections/search -> HTTP 200 (x2)",
                "GET /v1/trade-binders/<id> -> HTTP 404",
            ],
        )


class OpenTests(unittest.TestCase):
    """Opening the collection page and waiting for its own request."""

    def test_the_script_is_installed_before_the_page_opens(self) -> None:
        """The page script only sees the requests of pages opened after it."""
        page = FakePage(states=[None, {"seen": False}, STATE])
        reader, _ = _reader(page)
        self.assertEqual(reader.open(), REQUEST)
        self.assertEqual(page.scripts, [moxfield.HOOK_JS])
        self.assertEqual([name for name, _ in page.calls[:2]], ["init", "goto"])
        self.assertEqual(
            page.done("goto"), [(moxfield.COLLECTION_URL, "domcontentloaded")]
        )
        self.assertEqual(page.done("wait"), [moxfield.POLL_MS] * 2)
        self.assertIn("response", page.handlers)

    def test_a_page_that_is_navigating_is_asked_again(self) -> None:
        """An evaluation that fails while the page loads is not the end."""
        page = FakePage()
        calls = iter([RuntimeError("Execution context was destroyed"), STATE])

        def evaluate(_script: str, _arg: object = None) -> object:
            result = next(calls)
            if isinstance(result, Exception):
                raise result
            return result

        with mock.patch.object(page, "evaluate", evaluate):
            reader, _ = _reader(page)
            self.assertEqual(reader.open(), REQUEST)

    def test_the_sign_in_page_stops_the_run(self) -> None:
        """Signed out, Moxfield sends the collection page to its sign-in."""
        page = FakePage(
            states=[None],
            landing="https://moxfield.com/account/signin?redirect=%2Fcollection",
        )
        reader, _ = _reader(page)
        with self.assertRaises(SystemExit) as caught:
            reader.open()
        self.assertEqual(str(caught.exception), moxfield.NOT_SIGNED_IN)
        self.assertEqual(page.done("wait"), [])

    def test_a_page_that_never_asks_for_its_rows_stops_the_run(self) -> None:
        """The message names what the page did ask the API for."""
        page = FakePage(states=[None])
        reader, _ = _reader(page)
        reader.log.note(cast("Response", FakeResponse(f"{API}/v1/account", 401)))
        with self.assertRaises(SystemExit) as caught:
            reader.open()
        message = str(caught.exception)
        self.assertIn("did not ask api2.moxfield.com/v1/collections/search", message)
        self.assertIn("GET /v1/account -> HTTP 401", message)
        self.assertIn("paper_collection.py login", message)
        self.assertEqual(len(page.done("wait")), moxfield.REQUEST_POLLS)


class PagingTests(unittest.TestCase):
    """Reading the collection page by page."""

    def test_every_page_one_pause_apart(self) -> None:
        """The pages come in order; there is a pause between two, none after."""
        page = FakePage(three_pages())
        reader, pauses = _reader(page)
        pages = list(reader.pages())
        self.assertEqual([p.number for p in pages], [1, 2, 3])
        self.assertEqual([r for p in pages for r in p.rows], ROWS)
        self.assertEqual(pauses, [moxfield.PAUSE, moxfield.PAUSE])
        self.assertEqual(pages[0].count("totalResults"), len(ROWS))
        self.assertIn("totalPrices", pages[0].keys)
        self.assertIsNone(pages[0].count("isEmpty"))  # a flag is no count

    def test_the_request_asks_for_the_whole_collection(self) -> None:
        """Every request names the page, the size and the order; no filter."""
        page = FakePage(three_pages())
        reader, _ = _reader(page)
        list(reader.pages(pick=["id", "quantity", "card.name"]))
        self.assertEqual(
            page.done("read")[1],
            {
                "keep": ["playStyle", "pricingProvider"],
                "set": {
                    "pageNumber": 2,
                    "pageSize": 100,
                    "sortType": "cardName",
                    "sortDirection": "ascending",
                },
                "pick": ["id", "quantity", "card.name"],
            },
        )

    def test_a_limit_stops_early(self) -> None:
        """--pages reads that many pages only."""
        page = FakePage(three_pages())
        reader, pauses = _reader(page)
        self.assertEqual(len(list(reader.pages(limit=2))), 2)
        self.assertEqual(pauses, [moxfield.PAUSE])

    def test_a_response_without_paging_is_one_page(self) -> None:
        """Without totalPages there is nothing to ask for next."""
        one = answer(1, ROWS, 1)
        del one["meta"]["totalPages"]
        reader, pauses = _reader(FakePage([one]))
        self.assertEqual(len(list(reader.pages())), 1)
        self.assertEqual(pauses, [])

    def test_an_empty_page_ends_the_reading(self) -> None:
        """A page without rows is the end, whatever the page count says."""
        reader, _ = _reader(FakePage([answer(1, ROWS, 5), answer(2, [], 5)]))
        self.assertEqual(len(list(reader.pages())), 2)

    def test_more_pages_than_a_collection_has_stops_the_run(self) -> None:
        """A page count that never ends is a loop."""
        answers = [answer(n, ROWS[:1], 99) for n in (1, 2, 3)]
        reader, _ = _reader(FakePage(answers))
        with (
            mock.patch.object(moxfield, "MAX_PAGES", 2),
            self.assertRaises(SystemExit) as caught,
        ):
            list(reader.pages())
        self.assertIn("stopped after 2", str(caught.exception))


class RecoveryTests(unittest.TestCase):
    """What a failed request is worth."""

    def test_a_token_that_ran_out_is_worth_one_fresh_page_view(self) -> None:
        """HTTP 401 reloads the collection page once, then asks again."""
        pages = three_pages()
        page = FakePage([pages[0], refusal(401), pages[1], pages[2]])
        reader, _ = _reader(page)
        self.assertEqual([p.number for p in reader.pages()], [1, 2, 3])
        self.assertEqual(len(page.done("goto")), 1)  # the fresh page view

    def test_a_second_401_means_signed_out(self) -> None:
        """A fresh page view that does not help is a missing login."""
        page = FakePage([refusal(401), refusal(401)])
        reader, _ = _reader(page)
        with self.assertRaises(SystemExit) as caught:
            list(reader.pages())
        self.assertEqual(str(caught.exception), moxfield.NOT_SIGNED_IN)

    def test_a_rate_limit_waits_as_long_as_the_server_says(self) -> None:
        """HTTP 429 pauses for Retry-After, or half a minute."""
        answers = [refusal(429, retryAfter="7"), refusal(429), answer(1, ROWS, 1)]
        reader, pauses = _reader(FakePage(answers))
        self.assertEqual(len(list(reader.pages())), 1)
        self.assertEqual(pauses, [7.0, moxfield.RATE_LIMIT_PAUSE])

    def test_a_rate_limit_that_stays_stops_the_run(self) -> None:
        """Three refusals in a row are the end."""
        reader, pauses = _reader(FakePage([refusal(429)] * 3))
        with self.assertRaises(SystemExit) as caught:
            list(reader.pages())
        self.assertIn("rate-limited", str(caught.exception))
        self.assertEqual(len(pauses), moxfield.ATTEMPTS - 1)

    def test_a_server_error_and_a_lost_connection_are_tried_again(self) -> None:
        """HTTP 5xx and a network failure pause, then ask again."""
        answers = [refusal(503), {"error": "network"}, answer(1, ROWS, 1)]
        reader, pauses = _reader(FakePage(answers))
        self.assertEqual(len(list(reader.pages())), 1)
        self.assertEqual(pauses, [moxfield.RETRY_PAUSE, moxfield.RETRY_PAUSE])

    def test_a_connection_that_stays_lost_stops_the_run(self) -> None:
        """Three network failures in a row are the end."""
        reader, _ = _reader(FakePage([{"error": "network"}] * 3))
        with self.assertRaises(SystemExit) as caught:
            list(reader.pages())
        self.assertIn("did not reach Moxfield", str(caught.exception))

    def test_refusals_that_no_retry_helps(self) -> None:
        """HTTP 403, another status, no JSON and a lost page script stop at once."""
        cases: tuple[tuple[dict[str, Any], str], ...] = (
            (refusal(403), "refused the request (HTTP 403)"),
            (refusal(404), "HTTP 404"),
            (refusal(200), "not a JSON object (text/html)"),
            ({"error": "no-hook"}, "page script is gone"),
            ({"error": "no-request"}, "page script is gone"),
        )
        for result, expected in cases:
            with self.subTest(expected=expected):
                reader, pauses = _reader(FakePage([result]))
                with self.assertRaises(SystemExit) as caught:
                    list(reader.pages())
                self.assertIn(expected, str(caught.exception))
                self.assertEqual(pauses, [])

    def test_a_script_that_returns_nothing_stops_the_run(self) -> None:
        """The page script always returns an object."""
        page = FakePage()
        page.answers = cast("list[dict[str, Any]]", [None])
        reader, _ = _reader(page)
        with self.assertRaises(SystemExit):
            list(reader.pages())


class RowPageTests(unittest.TestCase):
    """A page of rows, checked before it is used."""

    def test_a_changed_response_is_a_format_error(self) -> None:
        """No row list, a row that is no object, another page than asked for."""
        no_rows = answer(1, ROWS, 1)
        del no_rows["rows"]
        bad: tuple[tuple[dict[str, Any], str], ...] = (
            (no_rows, "expected a 'data' list of rows"),
            (answer(1, cast("list[moxfield.Row]", ["x"]), 1), "data[0] is not an"),
            (answer(2, ROWS, 3), "the response is page 2"),
        )
        for result, expected in bad:
            with (
                self.subTest(expected=expected),
                self.assertRaises(moxfield.CollectionFormatError) as caught,
            ):
                moxfield.row_page(1, result)
            self.assertIn(expected, str(caught.exception))
        # the message names the fields the response did have
        with self.assertRaises(ValueError) as caught_fields:
            moxfield.row_page(1, no_rows)
        self.assertIn("totalResults", str(caught_fields.exception))


class OwnedRowTests(unittest.TestCase):
    """One picked row in the tool's own words."""

    def test_a_row_in_the_tools_own_words(self) -> None:
        """Moxfield's finish, condition and location become the tool's."""
        raw = picked(
            "r1",
            quantity=2,
            finish="etched",
            condition="lightlyPlayed",
            language="DE",
            location="arena",
            binder=" Trade ",
            notes="signed  \r\nby the artist\r",
            alter=True,
            proxy=True,
            digital=True,
        )
        self.assertEqual(
            moxfield.owned_row(raw),
            owned(
                quantity=2,
                finish="etched",
                condition="lightly_played",
                language="de",
                location="arena",
                binder="Trade",
                notes="signed\nby the artist",
                alter=True,
                proxy=True,
                digital=True,
            ),
        )

    def test_what_a_row_may_leave_out(self) -> None:
        """No binder, no note, no flag: none, and no three times."""
        raw = picked(
            "r1",
            binder=None,
            notes=None,
            alter=None,
            proxy=None,
            digital=None,
            scryfall_id=None,
        )
        row_ = moxfield.owned_row(raw)
        self.assertEqual((row_.binder, row_.notes, row_.scryfall_id), (None,) * 3)
        self.assertEqual((row_.alter, row_.proxy, row_.digital), (False,) * 3)
        blank = moxfield.owned_row(picked("r1", binder="  ", notes="\n"))
        self.assertEqual((blank.binder, blank.notes), (None, None))

    def test_every_word_of_moxfield_has_one_of_the_tool(self) -> None:
        """Each finish and condition Moxfield names is one the snapshot knows."""
        for raw_word, word in moxfield.FINISHES.items():
            with self.subTest(finish=raw_word):
                self.assertEqual(
                    moxfield.owned_row(picked("r1", finish=raw_word)).finish, word
                )
        for raw_word, word in moxfield.CONDITIONS.items():
            with self.subTest(condition=raw_word):
                made = moxfield.owned_row(picked("r1", condition=raw_word))
                self.assertEqual(made.condition, word)

    def _without(self, path: str) -> moxfield.Row:
        """Return a picked row that lacks the field at *path*."""
        raw = picked("r1")
        del raw[path]
        return raw

    def test_a_field_the_tool_does_not_know_is_a_format_error(self) -> None:
        """A changed response is never written out as the collection."""
        bad: tuple[tuple[moxfield.Row, str], ...] = (
            (picked("r1", finish="glossy"), "finish is 'glossy', none of nonFoil"),
            (picked("r1", condition="mint"), "condition is 'mint', none of nearMint"),
            (picked("r1", finish=None), "finish is None"),
            (picked("r1", quantity=0), "quantity is 0, not a count"),
            (self._without(moxfield.QUANTITY), "quantity is None"),
            (self._without(moxfield.NAME), "no card.name"),
            (picked("r1", set_code=None), "no card.set"),
            (picked("r1", number=""), "no card.cn"),
            (picked("r1", language=None), "no language.code"),
            (picked("r1", notes=["a", "b"]), "notes is not text"),
            (picked("r1", proxy="no"), "isProxy is not true or false"),
            (picked("r1", location=None), "game is None"),
        )
        for raw, expected in bad:
            with (
                self.subTest(expected=expected),
                self.assertRaises(moxfield.CollectionFormatError) as caught,
            ):
                moxfield.owned_row(raw)
            self.assertIn(expected, str(caught.exception))
        for wrong in ("2", True, 1.5):
            raw = picked("r1")
            raw[moxfield.QUANTITY] = wrong
            with self.subTest(quantity=wrong), self.assertRaises(ValueError):
                moxfield.owned_row(raw)


class CollectTests(unittest.TestCase):
    """Every row of the collection once, checked against Moxfield's totals."""

    def _pages(self, answers: list[dict[str, Any]]) -> list[moxfield.RowPage]:
        """Return the pages of READ_JS's *answers*."""
        return [
            moxfield.row_page(number, result)
            for number, result in enumerate(answers, start=1)
        ]

    ROWS = (
        picked("a1", "Arcane Signet", 2, binder="Trade"),
        picked("b2", "Sol Ring", 3, location="arena"),
        picked("c3", "Swamp", 4),
    )

    def test_every_row_in_the_tools_words(self) -> None:
        """Paper and MTG Arena rows alike; the cli tells them apart."""
        rows = moxfield.collect(self._pages(pages_of(list(self.ROWS))))
        self.assertEqual(
            [(r.name, r.quantity, r.location, r.binder) for r in rows],
            [
                ("Arcane Signet", 2, "paper", "Trade"),
                ("Sol Ring", 3, "arena", None),
                ("Swamp", 4, "paper", None),
            ],
        )

    def test_a_row_listed_on_two_pages_is_one_row(self) -> None:
        """A row that moved to the next page while reading is kept once."""
        answers = pages_of([self.ROWS[0], self.ROWS[1], self.ROWS[1], self.ROWS[2]])
        for result in answers:
            result["meta"].update(totalResults=3, totalOverall=9)
        self.assertEqual(len(moxfield.collect(self._pages(answers))), 3)

    def test_the_pages_hold_what_moxfield_counts(self) -> None:
        """A row or a copy short is a collection that changed while it was read."""
        for totals in ({"totalResults": 4}, {"totalOverall": 10}):
            answers = pages_of(list(self.ROWS))
            answers[-1]["meta"].update(totals)
            with (
                self.subTest(totals=totals),
                self.assertRaises(SystemExit) as caught,
            ):
                moxfield.collect(self._pages(answers))
            self.assertIn("the pages held 3 rows and 9 copies", str(caught.exception))
            self.assertIn("changed while it was read", str(caught.exception))

    def test_partial_totals_hold_the_rows_only(self) -> None:
        """Where Moxfield marks its totals as partial, the copies are not checked."""
        answers = pages_of(list(self.ROWS))
        answers[-1]["meta"].update(totalOverall=1, areTotalsPartial=True)
        pages = self._pages(answers)
        self.assertTrue(moxfield.totals_are_partial(pages))
        self.assertEqual(len(moxfield.collect(pages)), 3)
        answers[-1]["meta"].update(totalResults=4)  # a row short still stops
        with self.assertRaises(SystemExit):
            moxfield.collect(self._pages(answers))
        whole = self._pages(pages_of(list(self.ROWS)))
        self.assertFalse(moxfield.totals_are_partial(whole))
        self.assertFalse(moxfield.totals_are_partial([]))

    def test_a_response_without_totals_is_a_format_error(self) -> None:
        """No count to check against is a changed response."""
        answers = pages_of(list(self.ROWS))
        del answers[-1]["meta"]["totalOverall"]
        with self.assertRaises(moxfield.CollectionFormatError):
            moxfield.collect(self._pages(answers))
        with self.assertRaises(moxfield.CollectionFormatError):
            moxfield.collect([])

    def test_a_row_without_an_id_is_a_format_error(self) -> None:
        """The id tells a row listed twice from two rows alike."""
        answers = pages_of([picked("")])
        with self.assertRaises(moxfield.CollectionFormatError) as caught:
            moxfield.collect(self._pages(answers))
        self.assertIn("page 1: a row has no id", str(caught.exception))

    def test_a_format_error_names_the_page_and_the_card(self) -> None:
        """The message says where to look."""
        answers = pages_of([*self.ROWS, picked("d4", "Island", finish="glossy")])
        with self.assertRaises(moxfield.CollectionFormatError) as caught:
            moxfield.collect(self._pages(answers))
        self.assertIn("page 2, 'Island': finish is 'glossy'", str(caught.exception))

    def test_a_row_located_elsewhere_stops_the_run(self) -> None:
        """Neither in paper nor on MTG Arena: no collection of this graph."""
        rows = [
            *self.ROWS,
            picked("d4", "Island", location="mtgo"),
            picked("e5", "Forest", location="mtgo"),
        ]
        with self.assertRaises(SystemExit) as caught:
            moxfield.collect(self._pages(pages_of(rows)))
        message = str(caught.exception)
        self.assertIn("'mtgo': 2 rows, e.g. Forest, Island", message)
        self.assertIn("it knows paper and arena", message)


class FieldStatsTests(unittest.TestCase):
    """The probe's view of the rows: names, types, counts, a few values."""

    def _stats(self, rows: list[moxfield.Row]) -> moxfield.FieldStats:
        """Return the stats of *rows*."""
        stats = moxfield.FieldStats()
        for one in rows:
            stats.add(one)
        return stats

    def test_names_types_and_counts(self) -> None:
        """Every field is listed with its types and the rows that carry it."""
        lines = self._stats(ROWS).lines()
        self.assertIn("quantity: int, in 5 of 5 rows", lines)
        self.assertIn("tradeBinder: object, in 2 of 5 rows", lines)
        self.assertIn("card.colors: list, in 5 of 5 rows", lines)
        self.assertIn("card.prices.usd: float, in 5 of 5 rows", lines)

    def test_the_values_of_a_choice_are_shown(self) -> None:
        """A condition, a finish, a location: few values, with their counts."""
        lines = self._stats(ROWS).lines()
        self.assertIn("game: str, in 5 of 5 rows: paper (4), arena (1)", lines)
        self.assertIn(
            "condition: str, in 5 of 5 rows: nearMint (4), lightlyPlayed (1)", lines
        )
        self.assertIn("isFoil: bool, in 5 of 5 rows: false (4), true (1)", lines)
        self.assertIn("card.colors[]: str, in 5 of 5 rows: G (5), W (5)", lines)
        self.assertIn("tradeBinder.name: str, in 2 of 5 rows: Trade (2)", lines)

    def test_text_accounts_prices_and_ids_are_never_shown(self) -> None:
        """A note stays hidden even when it is the only one."""
        stats = self._stats(ROWS)
        text = "\n".join(stats.lines()) + json.dumps(stats.record())
        self.assertIn("notes: str, in 1 of 5 rows", stats.lines())
        self.assertNotIn(NOTE, text)
        self.assertNotIn("Jamie", text)
        self.assertNotIn("b5PJ7", text)  # a binder's id
        self.assertNotIn("0000-a1", text)  # a card's Scryfall id
        self.assertNotIn("1.23", text)  # a price
        self.assertNotIn("cardmarket.com", text)
        for name in (
            "notes",
            "annotation",
            "id",
            "tradeBinderId",
            "scryfall_id",
            "userName",
        ):
            with self.subTest(name=name):
                self.assertTrue(moxfield.is_private(name))
        for name in ("game", "condition", "name", "location", "set"):
            with self.subTest(name=name):
                self.assertFalse(moxfield.is_private(name))

    def test_a_sentence_is_never_a_choice(self) -> None:
        """A field with an unsuspicious name still hides what reads like text."""
        self.assertFalse(moxfield.is_private("extra"))
        rows = [row("a1", "Sol Ring", extra="a gift, do not trade!")]
        lines = self._stats(rows).lines()
        self.assertIn("extra: str, in 1 of 1 rows", lines)

    def test_many_values_are_no_choice(self) -> None:
        """More distinct values than a choice has are counted, not shown."""
        rows = [row(f"r{n}", f"Card {n}") for n in range(moxfield.VALUE_CAP + 1)]
        stats = self._stats(rows)
        self.assertIn("card.name: str, in 13 of 13 rows", stats.lines())
        self.assertIsNone(stats.fields["card.name"].values)
        record = cast("dict[str, dict[str, Any]]", stats.record())
        self.assertIsNone(record["card.name"]["values"])
        self.assertEqual(record["game"]["values"], {"paper": 13})

    def test_a_key_that_is_an_id_is_masked(self) -> None:
        """An object keyed by ids is one field, not one per id."""
        rows = [row("a1", "Sol Ring", byDeck={"1234567": 2, "89012345": 1})]
        lines = self._stats(rows).lines()
        self.assertIn("byDeck.<id>: int, in 1 of 1 rows", lines)


if __name__ == "__main__":
    unittest.main()
