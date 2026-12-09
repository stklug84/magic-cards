"""The page script, run by Node.js against a made-up page.

``HOOK_JS`` is the one part of the tool that runs inside Moxfield's page, so
it is run here for real: Node.js stands in for the browser, with an
``XMLHttpRequest`` and a ``fetch`` that record what they are asked to send
and answer from a list.  Nothing reaches the network.  The tests are skipped
where Node.js is not installed.
"""

from __future__ import annotations

import json
import shutil
import subprocess  # Node.js only, no shell  # nosec B404
import unittest
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from mtgpaper import moxfield
from mtgpaper.tests.fixtures import NOTE, TOKEN

NODE = shutil.which("node")
SEARCH = "https://api2.moxfield.com/v1/collections/search"
BINDERS = "https://api2.moxfield.com/v1/trade-binders"
#: the collection request as the page sends it: one filter set, the rest blank
PAGE_REQUEST = (
    f"{SEARCH}?q=+&setId=&game=&tradeBinderId=b5PJ7&playStyle=paperEuros"
    "&pageNumber=1&pageSize=50&sortType=price&sortDirection=descending"
)

# The browser the page script expects: a top-level window on moxfield.com
# whose XMLHttpRequest and fetch record what they send (``sent``) and answer
# from ``answers``.  LOCATION and FRAMED are set by the test.
BROWSER_JS = """
const sent = [];
const answers = [];
globalThis.window = globalThis;
globalThis.top = FRAMED ? {} : globalThis;
globalThis.location = new URL(LOCATION);
globalThis.XMLHttpRequest = class {
  open(method, url) {
    this.request = { via: 'xhr', method, url: String(url), headers: {} };
  }
  setRequestHeader(name, value) { this.request.headers[name.toLowerCase()] = value; }
  send() { sent.push(this.request); }
};
globalThis.fetch = async (input, init) => {
  const request = input instanceof Request ? input : null;
  const headers = {};
  const source = (init && init.headers) || (request && request.headers) || {};
  new Headers(source).forEach((value, name) => { headers[name] = value; });
  sent.push({
    via: 'fetch',
    method: (init && init.method) || (request && request.method) || 'GET',
    url: request ? request.url : String(input),
    headers,
    credentials: init ? init.credentials : undefined,
  });
  const answer = answers.shift() || { status: 200, body: {} };
  if (answer.fail) throw new TypeError('Failed to fetch');
  const body = answer.body;
  const text = typeof body === 'string' ? body : JSON.stringify(body);
  const type = answer.type || 'application/json; charset=utf-8';
  const answered = { 'content-type': type };
  return new Response(text, { status: answer.status, headers: answered });
};
const pageRequest = (url, headers) => {
  const request = new XMLHttpRequest();
  request.open('GET', url);
  for (const [name, value] of Object.entries(headers)) {
    request.setRequestHeader(name, value);
  }
  request.send();
};
"""

#: the request headers the page sends with its collection request
PAGE_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Authorization": f"Bearer {TOKEN}",
    "x-moxfield-version": "2026.12.01.1",
}
#: one page of the API's answer: two rows, a total and the prices
BODY = {
    "pageNumber": 2,
    "pageSize": 100,
    "totalPages": 2,
    "totalResults": 102,
    "totalOverall": 140,
    "isEmpty": False,
    "totalPrices": {"usd": 1077.24},
    "data": [
        {
            "id": "r1",
            "quantity": 2,
            "notes": NOTE,
            "tradeBinder": {"id": "b5PJ7", "name": "Trade"},
            "card": {"name": "Sol Ring", "set": "cmm", "prices": {"usd": 1.5}},
        },
        {"id": "r2", "quantity": 1, "card": {"name": "Swamp", "set": "blb"}},
    ],
}
READ = {
    "keep": ["playStyle", "pricingProvider"],
    "set": {
        "pageNumber": 2,
        "pageSize": 100,
        "sortType": "cardName",
        "sortDirection": "ascending",
    },
    "pick": None,
}


def _js(value: object) -> str:
    """Write *value* as a JavaScript literal."""
    return json.dumps(value)


@unittest.skipIf(NODE is None, "Node.js is not installed")
class HookTests(unittest.TestCase):
    """What the page script records, repeats and hands over."""

    def _run(
        self,
        scenario: str,
        *,
        location: str = moxfield.COLLECTION_URL,
        framed: bool = False,
    ) -> Any:  # noqa: ANN401 - whatever JSON the scenario returns
        """Run *scenario* after the page script; return what it returns.

        The scenario is the body of an async function with ``sent``,
        ``answers`` and ``pageRequest`` in scope.
        """
        program = "\n".join(
            (
                f"const LOCATION = {_js(location)};",
                f"const FRAMED = {_js(framed)};",
                BROWSER_JS,
                moxfield.HOOK_JS,
                "(async () => {",
                scenario,
                "})().then((out) => {",
                "  console.log(JSON.stringify(out === undefined ? null : out));",
                "});",
            ),
        )
        if NODE is None:  # the class is skipped; this narrows the type
            self.fail("Node.js is not installed")
        done = subprocess.run(  # noqa: S603 - the installed Node.js, fixed arguments, no shell  # nosec B603
            [NODE, "-"],
            input=program,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def _read(self, pick: list[str] | None = None, **extra: object) -> str:
        """Return the scenario lines that queue BODY and read page 2."""
        answer = {"status": 200, "body": BODY, **extra}
        args = {**READ, "pick": pick}
        return (
            f"pageRequest({_js(PAGE_REQUEST)}, {_js(PAGE_HEADERS)});\n"
            f"answers.push({_js(answer)});\n"
            f"const result = await window.__mtgPaper.read({_js(args)});\n"
        )

    def test_the_state_names_the_request_and_shows_no_value(self) -> None:
        """Parameter and header names, the scheme: never the token."""
        out = self._run(
            "const before = window.__mtgPaper.state();\n"
            f"pageRequest({_js(PAGE_REQUEST)}, {_js(PAGE_HEADERS)});\n"
            "return { before, after: window.__mtgPaper.state(), sent };",
        )
        self.assertEqual(
            out["before"],
            {"seen": False, "params": [], "filled": [], "headers": [], "scheme": None},
        )
        query = urlsplit(PAGE_REQUEST).query
        params = [name for name, _ in parse_qsl(query, keep_blank_values=True)]
        self.assertEqual(
            out["after"],
            {
                "seen": True,
                "params": params,
                "filled": [
                    "tradeBinderId",
                    "playStyle",
                    "pageNumber",
                    "pageSize",
                    "sortType",
                    "sortDirection",
                ],
                "headers": ["accept", "authorization", "x-moxfield-version"],
                "scheme": "bearer",
            },
        )
        self.assertNotIn(TOKEN, json.dumps(out["after"]))
        # the page's own request went out unchanged
        self.assertEqual(out["sent"][0]["url"], PAGE_REQUEST)
        self.assertEqual(out["sent"][0]["headers"]["authorization"], f"Bearer {TOKEN}")

    def test_a_token_without_a_known_scheme_is_never_named(self) -> None:
        """An Authorization header that is the bare token names no scheme."""
        out = self._run(
            f"pageRequest({_js(PAGE_REQUEST)}, {_js({'Authorization': TOKEN})});\n"
            "return window.__mtgPaper.state();",
        )
        self.assertEqual(out["scheme"], "other")
        self.assertNotIn(TOKEN, json.dumps(out))

    def test_the_request_is_repeated_for_the_whole_collection(self) -> None:
        """Same address and headers; the page's filter and order are replaced."""
        out = self._run(
            self._read() + "return { result, last: sent[sent.length - 1] };"
        )
        last = out["last"]
        self.assertEqual(last["via"], "fetch")
        self.assertEqual(last["method"], "GET")
        self.assertEqual(last["credentials"], "include")
        self.assertEqual(last["url"].split("?")[0], SEARCH)
        self.assertEqual(
            dict(parse_qsl(urlsplit(last["url"]).query, keep_blank_values=True)),
            {
                "q": " ",  # blank already: sent as the page sent it
                "setId": "",
                "game": "",
                "tradeBinderId": "",  # the page's filter is gone
                "playStyle": "paperEuros",  # no filter: kept
                "pageNumber": "2",
                "pageSize": "100",
                "sortType": "cardName",
                "sortDirection": "ascending",
            },
        )
        self.assertEqual(
            last["headers"],
            {
                "accept": "application/json, text/plain, */*",
                "authorization": f"Bearer {TOKEN}",
                "x-moxfield-version": "2026.12.01.1",
            },
        )

    def test_a_page_of_rows_with_every_field(self) -> None:
        """Without a pick the rows come as the API sent them."""
        result = self._run(self._read() + "return result;")
        self.assertEqual(result["status"], 200)
        self.assertEqual(result["rows"], BODY["data"])
        self.assertEqual(
            result["meta"],
            {
                "pageNumber": 2,
                "pageSize": 100,
                "totalPages": 2,
                "totalResults": 102,
                "totalOverall": 140,
                "isEmpty": False,
            },
        )
        self.assertEqual(result["keys"], sorted(BODY))
        self.assertTrue(result["contentType"].startswith("application/json"))
        self.assertNotIn(TOKEN, json.dumps(result))

    def test_a_pick_hands_over_the_named_fields_only(self) -> None:
        """Dotted paths; a field a row lacks is left out, not invented."""
        pick = ["id", "quantity", "tradeBinder.name", "card.name", "card.digital"]
        result = self._run(self._read(pick) + "return result;")
        self.assertEqual(
            result["rows"],
            [
                {
                    "id": "r1",
                    "quantity": 2,
                    "tradeBinder.name": "Trade",
                    "card.name": "Sol Ring",
                },
                {"id": "r2", "quantity": 1, "card.name": "Swamp"},
            ],
        )
        text = json.dumps(result)
        self.assertNotIn(NOTE, text)  # not picked: stays in the page
        self.assertNotIn("1.5", text)  # a price
        self.assertNotIn("1077.24", text)  # the collection's value

    def test_the_latest_token_is_used(self) -> None:
        """A token the page renewed replaces the one of its collection request."""
        renewed = {"headers": {"Authorization": "Bearer RENEWED"}}
        out = self._run(
            f"pageRequest({_js(PAGE_REQUEST)}, {_js(PAGE_HEADERS)});\n"
            f"await fetch(new Request({_js(BINDERS)}, {_js(renewed)}));\n"
            f"await window.__mtgPaper.read({_js(READ)});\n"
            "return sent[sent.length - 1];",
        )
        self.assertEqual(out["headers"]["authorization"], "Bearer RENEWED")
        self.assertEqual(out["headers"]["x-moxfield-version"], "2026.12.01.1")

    def test_a_request_the_page_makes_with_fetch_is_remembered_too(self) -> None:
        """Both ways a page sends requests are watched."""
        out = self._run(
            f"await fetch({_js(PAGE_REQUEST)}, {{ headers: {_js(PAGE_HEADERS)} }});\n"
            "return window.__mtgPaper.state();",
        )
        self.assertTrue(out["seen"])
        self.assertEqual(out["scheme"], "bearer")

    def test_only_the_collection_request_of_the_api_is_remembered(self) -> None:
        """Another host, another path and another method are not the request."""
        elsewhere = PAGE_REQUEST.replace(
            "api2.moxfield.com", "api2.moxfield.com.evil.example"
        )
        posted = {"method": "POST", "headers": PAGE_HEADERS}
        out = self._run(
            f"pageRequest({_js(elsewhere)}, {_js(PAGE_HEADERS)});\n"
            f"pageRequest({_js(BINDERS)}, {_js(PAGE_HEADERS)});\n"
            f"await fetch({_js(PAGE_REQUEST)}, {_js(posted)});\n"
            f"const result = await window.__mtgPaper.read({_js(READ)});\n"
            "return { state: window.__mtgPaper.state(), result, count: sent.length };",
        )
        self.assertFalse(out["state"]["seen"])
        self.assertEqual(out["state"]["scheme"], "bearer")  # sent to the API
        self.assertEqual(out["result"], {"error": "no-request"})
        self.assertEqual(out["count"], 3)  # nothing was sent for the read

    def test_refusals_and_failures_carry_no_rows(self) -> None:
        """A status, a body that is no JSON object, a lost connection."""
        cases: tuple[tuple[dict[str, Any], dict[str, Any]], ...] = (
            (
                {"status": 401, "body": {"message": "Unauthorized"}},
                {"status": 401},
            ),
            (
                {"status": 200, "body": "<html>hello</html>", "type": "text/html"},
                {"status": 200, "contentType": "text/html"},
            ),
            ({"status": 200, "body": [1, 2]}, {"status": 200}),
            ({"fail": True}, {"error": "network"}),
        )
        for answer, expected in cases:
            with self.subTest(answer=answer):
                result = self._run(
                    f"pageRequest({_js(PAGE_REQUEST)}, {_js(PAGE_HEADERS)});\n"
                    f"answers.push({_js(answer)});\n"
                    f"return await window.__mtgPaper.read({_js(READ)});",
                )
                self.assertNotIn("rows", result)
                self.assertNotIn("meta", result)
                self.assertEqual({k: result[k] for k in expected}, expected)

    def test_the_script_keeps_out_of_other_pages(self) -> None:
        """A frame, and a page that is not Moxfield's, get no script."""
        probe = "return typeof window.__mtgPaper;"
        self.assertEqual(self._run(probe), "object")
        self.assertEqual(self._run(probe, framed=True), "undefined")
        for location in ("https://example.com/collection", "https://notmoxfield.com/"):
            with self.subTest(location=location):
                self.assertEqual(self._run(probe, location=location), "undefined")
        self.assertEqual(
            self._run(probe, location="https://www.moxfield.com/collection"),
            "object",
        )


if __name__ == "__main__":
    unittest.main()
