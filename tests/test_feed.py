"""The price feed, from a small server in this test. A bad answer never replaces a good price. The format is feed/FORMAT.md."""
import contextlib
import hashlib
import http.server
import json
import sqlite3
import threading
import time
import unittest

from common import Case, app, live, rates, web
import economy

LEAGUE = "Made-up League"
RUNES = rates.page("Runes", LEAGUE)


def prices(value=2.0, name="Made-up Rune", **more):
    """One list with one rune. One Divine is 100 Exalted."""
    return {"core": {"primary": "exalted", "rates": {"divine": 0.01}, "items": [{"id": "exalted", "name": "Exalted Orb"}, {"id": "divine", "name": "Divine Orb"}]},
            "items": [{"id": "a", "name": name}], "lines": [{"id": "a", "primaryValue": value} | more]}


class Feed(http.server.BaseHTTPRequestHandler):
    files, asked, code, agents = {}, [], 200, set()

    def log_message(self, *_):
        pass

    def do_GET(self):
        Feed.asked.append(self.path)
        Feed.agents.add(self.headers["User-Agent"])
        what = self.files.get(self.path)
        body, length = what if isinstance(what, tuple) else (what or b"", len(what or b""))
        self.send_response(404 if what is None else self.code)
        self.send_header("Content-Length", str(length))
        self.end_headers()
        self.wfile.write(body)


class Prices(Case):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Feed)
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        super().setUp()
        self.swap(economy, "FEED", f"http://127.0.0.1:{self.server.server_port}/")
        self.swap(web, "GAP", {"127.0.0.1": 0})
        rates._book.update(db=None, leagues=(None, []), index=(None, None), lists={})
        Feed.files, Feed.code = {}, 200
        Feed.asked.clear()

    def offer(self, data=None, raw=None, edit=None, **entry):
        """The feed has this list from now on. `raw`: what is sent in its place, `edit`: changes the index, `entry`: what the index says about the list."""
        good = json.dumps(prices() if data is None else data).encode()
        sha = hashlib.sha256(good).hexdigest()
        row = {"path": f"made-up-league/Runes-{sha[:16]}.json", "size": len(good), "sha256": sha, "checked": time.time()} | entry
        index = {"format": 1, "leagues": [{"id": LEAGUE, "name": LEAGUE, "files": {"Runes": row}}]}
        if edit:
            edit(index)
        Feed.files = {"/index.json": json.dumps(index).encode(), "/" + str(row["path"]): good if raw is None else raw}
        return "/" + str(row["path"])

    def refresh(self):
        """One round, as if everything was due."""
        if economy.DB.exists():
            with contextlib.closing(sqlite3.connect(economy.DB)) as db, db:
                db.execute("UPDATE cache SET due=0 WHERE path<>'@refresh'")
        Feed.asked.clear()
        return rates.refresh()

    def price(self):
        rows = rates.table("Runes")["rows"]
        return rows and rows[0]["divine"]

    def test_a_good_feed(self):
        self.offer()
        self.assertEqual(self.refresh()["changed"], 1)
        self.assertAlmostEqual(self.price(), 0.02)
        self.assertEqual((rates.names(), Feed.agents), ([LEAGUE], {economy.AGENT}))
        self.offer(prices(4.0))
        self.refresh()
        self.assertAlmostEqual(self.price(), 0.04)

    def test_only_what_changed_is_asked_for(self):
        self.offer()
        self.refresh()
        self.refresh()
        self.assertEqual(Feed.asked, ["/index.json"])
        Feed.asked.clear()
        rates.refresh()                         # nothing is due
        self.assertEqual(Feed.asked, [])

    def test_the_same_prices_confirmed_again_are_not_downloaded(self):
        self.offer(checked=int(time.time()) - 5000)
        self.refresh()
        self.offer(checked=int(time.time()) - 100)
        self.refresh()
        self.assertEqual(Feed.asked, ["/index.json"])
        with contextlib.closing(sqlite3.connect(economy.DB)) as db:
            newest = db.execute("SELECT max(checked) FROM cache WHERE payload IS NOT NULL").fetchone()[0]
        self.assertGreater(newest, time.time() - 1000)

    def test_a_bad_list_does_not_replace_a_good_one(self):
        self.offer()
        self.refresh()
        new = json.dumps(prices(8.0)).encode()
        for name, raw in {"cut": (new[:50], len(new)), "cut, and says so": new[:50], "one byte changed": new.replace(b"8.0", b"9.0"), "longer": new + b" ", "missing": None, "empty": b""}.items():
            with self.subTest(name):
                path = self.offer(prices(8.0), raw if raw is not None else b"")
                if raw is None:
                    del Feed.files[path]
                self.refresh()
                self.assertEqual(Feed.asked, ["/index.json", path])
                self.assertAlmostEqual(self.price(), 0.02)
        for name, data in {"no prices": {"core": {}, "lines": []}, "no lines": {"core": {}}, "a list": [], "a number": 7, "lines that are none": prices() | {"lines": [None, "text"]}}.items():
            with self.subTest(name):            # the checksum is right here
                path = self.offer(data)
                self.refresh()
                self.assertEqual(Feed.asked, ["/index.json", path])
                self.assertAlmostEqual(self.price(), 0.02)
        self.offer(prices(8.0))
        self.refresh()
        self.assertAlmostEqual(self.price(), 0.08)

    def test_a_bad_index_is_refused_as_a_whole(self):
        self.offer()
        self.refresh()
        good = "made-up-league/Runes-0123456789abcdef.json"
        entries = {"a path out of the folder": {"path": "../x/Runes-0123456789abcdef.json"}, "another site": {"path": "https://example.com/Runes-0123456789abcdef.json"}, "a question in the path": {"path": good + "?x"}, "a path with a new line": {"path": good + "\n"},
                   "no path": {"path": None}, "a size below zero": {"size": -1}, "no size": {"size": True}, "a huge size": {"size": 10 ** 12}, "no checksum": {"sha256": ""}, "a time in the future": {"checked": time.time() + 9e6}, "no time": {"checked": "now"}, "a huge time": {"checked": 1e300}}
        for name, entry in entries.items():
            with self.subTest(name):
                self.offer(prices(8.0), **entry)
                self.refresh()
                self.assertEqual(Feed.asked, ["/index.json"])
                self.assertAlmostEqual(self.price(), 0.02)
        for name, edit in {"another format": lambda i: i.update(format=2), "no leagues": lambda i: i.update(leagues=[]), "leagues without a name": lambda i: i["leagues"][0].pop("name"), "no files": lambda i: i["leagues"][0].update(files=[])}.items():
            with self.subTest(name):
                self.offer(prices(8.0), edit=edit)
                self.refresh()
                self.assertEqual(Feed.asked, ["/index.json"])
                self.assertAlmostEqual(self.price(), 0.02)
        for name, raw in {"no JSON": b"{", "a number": b"1", "deep": b"[" * 100_000, "too long": b" " * (rates.INDEX + 1), "missing": None}.items():
            with self.subTest(name):
                Feed.files = {} if raw is None else {"/index.json": raw}
                self.refresh()
                self.assertAlmostEqual(self.price(), 0.02)

    def test_a_pause_is_kept(self):
        self.offer()
        Feed.code = 429
        self.refresh()
        self.assertEqual(Feed.asked, ["/index.json"])
        Feed.code = 200
        self.assertEqual(self.refresh()["stopped"], "waiting")
        self.assertEqual(Feed.asked, [])

    def test_hostile_names_stay_short_text(self):
        for name in ("<img src=x onerror=alert(1)>", "</script><script>alert(1)</script>", "N" * 200_000, "a\u202eb", "'; DROP TABLE cache; --"):
            with self.subTest(name=name[:20]):
                self.offer(prices(3.0, name, baseType="B" * 200_000, variant="V" * 200_000))
                self.refresh()
                row = rates.table("Runes")["rows"][0]
                self.assertEqual(row["name"], name[:200])
                self.assertLessEqual(max(len(str(value)) for value in row.values()), 400)
        self.assertEqual(rates.table(search="%' OR 1=1 --")["rows"], [])

    def test_names_that_are_no_text(self):
        for name in (7, ["a"], {"a": 1}, None, True, ""):
            with self.subTest(name=name):
                data = prices()
                data["lines"] += [{"name": name, "primaryValue": 3, "baseType": name, "variant": name}, {"id": "b", "primaryValue": 3}]
                data["items"].append({"id": "b", "name": name})
                self.offer(data)
                self.refresh()
                self.assertEqual([row["name"] for row in rates.table("Runes")["rows"]], ["Made-up Rune"])

    def test_numbers_that_cannot_be_used(self):
        """Whatever the feed says, the page gets JSON that every browser reads."""
        odd = {"huge": 1e308, "a huge whole number": 10 ** 400, "tiny": 5e-324, "zero": 0, "below zero": -5, "text": "5", "yes": True, "none": None, "a list": [5]}
        for name, value in odd.items():
            with self.subTest(name):
                data = prices()
                data["items"].append({"id": "b", "name": "Odd Rune"})
                data["lines"].append({"id": "b", "primaryValue": value})
                self.offer(data)
                self.refresh()
                self.assertEqual([row["name"] for row in rates.table("Runes")["rows"]], ["Made-up Rune"])
        for name, value in odd.items():
            with self.subTest("beside a good price: " + name):
                self.offer(prices(volumePrimaryValue=value, listingCount=value, sparkline={"totalChange": value, "data": [value] * 7}))
                self.refresh()
                for sort in ("value", "name", "change"):
                    status, body = app.answer("prices", {"token": "", "category": "Runes", "sort": sort})
                    self.assertEqual((status, body["total"]), (200, 1))
                    json.dumps(body, allow_nan=False)
        data = prices()
        data["core"]["rates"]["divine"] = 1e308
        self.offer(data)
        self.refresh()
        json.dumps(rates.table("Runes"), allow_nan=False)

    def test_which_address_may_be_a_feed(self):
        self.offer()
        for feed in ("http://example.com/", "file:///C:/Windows/", "ftp://127.0.0.1/", "http://127.0.0.1.example.com/", "http://localhost/"):
            with self.subTest(feed=feed):
                self.swap(economy, "FEED", feed)
                self.assertEqual(self.refresh()["stopped"], "no feed")
                self.assertEqual(Feed.asked, [])

    def test_without_a_feed_nobody_is_asked(self):
        self.swap(economy, "FEED", "")
        self.assertFalse(rates.tick(False))
        self.assertEqual(rates.leagues(), economy.LEAGUES)
        status, body = app.answer("prices", {"token": ""})
        self.assertEqual((status, body["rows"], Feed.asked), (200, [], []))
        self.assertIn("not set up", body["why_unknown"])

    def test_not_while_the_game_runs(self):
        self.offer()
        self.swap(rates, "playing", lambda: True)
        self.assertEqual(self.refresh()["stopped"], "the game is running")
        self.assertEqual(Feed.asked, [])

    def test_a_damaged_price_file(self):
        economy.DB.write_bytes(b"this is no database" * 100)
        self.assertIsNotNone(rates.refresh()["stopped"])
        self.assertEqual(rates.table()["rows"], [])
        self.assertEqual(live.stored(), {})


if __name__ == "__main__":
    unittest.main()
