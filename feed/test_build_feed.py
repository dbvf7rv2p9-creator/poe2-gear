"""Tests with made-up answers. Nothing here opens a connection.   python -B -m unittest discover -s feed"""
import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from http.client import IncompleteRead
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "app/pob")]
import build_feed as feed
import economy

START = 1_800_000_000
LEAGUES = [{"id": "Made Up", "name": "Made Up League", "url": "x"}, {"id": "Second", "name": "Second"}]
CONTACT = "https://example.org/project"


def exchange(price=0.5):
    return {"core": {"primary": "divine", "secondary": "chaos", "rates": {"exalted": 400, "chaos": 30.5},
                     "items": [{"id": "divine", "name": "Divine Orb", "image": "/a.png"}, {"id": "exalted", "name": "Exalted Orb"}]},
            "items": [{"id": "thing", "name": "Made Up Thing", "detailsId": "x"}],
            "lines": [{"id": "thing", "primaryValue": price, "volumePrimaryValue": 12, "maxVolumeRate": 3,
                       "sparkline": {"totalChange": -2.5, "data": [0, None, 1, 2, 3, 4, -2.5]}}]}


def uniques():
    return exchange() | {"items": [], "lines": [
        {"id": 7, "name": "Made Up H\u00e4lm", "baseType": "Base", "variant": None, "corrupted": False, "primaryValue": 2, "listingCount": 12, "icon": "https://x/",
         "explicitModifiers": [{"text": "x"}], "sparkLine": {"totalChange": 0, "data": []}}]}


class Site:
    """Stands in for poe.ninja. `special[type]` replaces an answer: (status, headers, bytes) or an exception."""
    def __init__(self):
        self.leagues, self.price, self.special, self.asked = LEAGUES, 0.5, {}, []

    def __call__(self, url, headers):
        parts = urlsplit(url)
        kind = parse_qs(parts.query).get("type", ["leagues"])[0]
        self.asked.append((url, headers))
        found = self.special.get(kind)
        if isinstance(found, Exception):
            raise found
        if found:
            return found
        data = json.dumps(self.leagues if kind == "leagues" else uniques() if kind in feed.UNIQUES else exchange(self.price)).encode()
        etag = f'W/"{hashlib.md5(data).hexdigest()}"'
        if headers.get("If-None-Match") == etag:
            return 304, {"ETag": etag}, b""
        return 200, {"ETag": etag, "Cache-Control": "public, max-age=300"}, data


class Feed(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out, self.state = Path(folder.name, "out"), Path(folder.name, "state.json")
        self.site, self.now, self.slept = Site(), START, []

    def run_it(self, hours=1, **more):
        """One run, an hour after the last. (did it publish, what it said)"""
        self.now += hours * 3600
        self.site.asked.clear()
        said = io.StringIO()
        with redirect_stdout(said):
            good = feed.build(self.out, self.state, CONTACT, send=self.site, sleep=self.slept.append, clock=lambda: self.now, **more)
        return good, said.getvalue()

    def index(self):
        return json.loads((self.out / "index.json").read_bytes())

    def files(self):
        return self.index()["leagues"][0]["files"]

    def snapshot(self):
        return {p.relative_to(self.out).as_posix(): p.read_bytes() for p in self.out.rglob("*") if p.is_file()}

    def check_set(self):
        """What the app relies on, for every file in the index."""
        for league in self.index()["leagues"]:
            self.assertIn(len(league["files"]), (0, len(feed.TYPES)))
            for entry in league["files"].values():
                data = (self.out / entry["path"]).read_bytes()
                self.assertRegex(entry["path"], r"^[a-z0-9-]+/[A-Za-z]+-[0-9a-f]{16}\.json$")
                self.assertEqual((len(data), hashlib.sha256(data).hexdigest()), (entry["size"], entry["sha256"]))

    # ---- a normal run
    def test_first_run_publishes_whole_set(self):
        self.assertTrue(self.run_it()[0])
        self.check_set()
        index = self.index()
        self.assertEqual([(x["id"], x["name"], len(x["files"])) for x in index["leagues"]], [("Made Up", "Made Up League", 23), ("Second", "Second", 0)])
        self.assertEqual((index["format"], index["made"], index["leagues_checked"]), (1, self.now, self.now))
        self.assertIn("isn't affiliated with or endorsed by Grinding Gear Games", index["notice"])

    def test_keeps_only_what_the_app_reads(self):
        self.run_it()
        money = json.loads((self.out / self.files()["Currency"]["path"]).read_bytes())
        self.assertEqual(money, {
            "core": {"primary": "divine", "rates": {"exalted": 400, "chaos": 30.5}, "items": [{"id": "divine", "name": "Divine Orb"}, {"id": "exalted", "name": "Exalted Orb"}]},
            "items": [{"id": "thing", "name": "Made Up Thing"}],
            "lines": [{"id": "thing", "primaryValue": 0.5, "volumePrimaryValue": 12, "sparkline": {"totalChange": -2.5, "data": [0, None, 1, 2, 3, 4, -2.5]}}]})
        helm = json.loads((self.out / self.files()["UniqueArmours"]["path"]).read_bytes())["lines"]
        self.assertEqual(helm, [{"id": 7, "name": "Made Up H\u00e4lm", "baseType": "Base", "corrupted": False, "primaryValue": 2, "listingCount": 12,
                                 "sparkLine": {"totalChange": 0, "data": []}}])

    def test_asks_only_documented_lists_one_by_one(self):
        self.run_it()
        self.assertEqual(len(self.site.asked), 24)
        for url, headers in self.site.asked:
            self.assertRegex(url, r"^https://poe\.ninja/poe2/api/economy/(leagues|(exchange/current|stash/current/item)/overview\?league=Made\+Up&type=[A-Za-z]+)$")
            self.assertIn(CONTACT, headers["User-Agent"])
        self.assertEqual(self.slept, [feed.GAP] * 23)

    def test_unchanged_lists_keep_file_and_get_new_time(self):
        self.run_it()
        before = self.files()
        self.assertTrue(self.run_it()[0])
        self.assertTrue(all("If-None-Match" in headers for _, headers in self.site.asked))
        for kind, entry in self.files().items():
            self.assertEqual(entry, before[kind] | {"checked": self.now})

    def test_files_of_the_last_index_stay_one_round(self):
        self.run_it()
        first = self.files()["Currency"]["path"]
        self.site.price = 0.6
        self.run_it()
        self.assertNotEqual(self.files()["Currency"]["path"], first)
        self.assertTrue((self.out / first).exists())
        self.run_it()
        self.assertFalse((self.out / first).exists())
        self.check_set()

    def test_strange_files_in_the_folder_are_left_alone(self):
        (self.out / "notes").mkdir(parents=True)
        (self.out / "notes" / "mine.json").write_text("x")
        self.run_it()
        self.assertTrue((self.out / "notes" / "mine.json").exists())

    def test_all_leagues(self):
        self.run_it(leagues=0)
        self.assertEqual([len(x["files"]) for x in self.index()["leagues"]], [23, 23])
        self.assertEqual(len(self.site.asked), 47)

    # ---- bad answers
    def bad_answers(self):
        good = json.dumps(exchange()).encode()
        def changed(**line):
            data = exchange()
            data["lines"][0] |= line
            return json.dumps(data).encode()
        yield "nothing", (200, {}, b"")
        yield "cut", (200, {}, good[:-20])
        yield "cut on the way", IncompleteRead(b"x")
        yield "no lines", (200, {}, json.dumps(exchange() | {"lines": []}).encode())
        yield "a page", (200, {}, b"<html>")
        yield "another shape", (200, {}, b"[]")
        yield "no core", (200, {}, json.dumps({"lines": exchange()["lines"]}).encode())
        yield "a word as price", (200, {}, changed(primaryValue="5"))
        yield "truth as price", (200, {}, changed(primaryValue=True))
        yield "no number", (200, {}, changed(primaryValue=float("nan")))
        yield "endless number", (200, {}, good.replace(b"0.5", b"1e999"))
        yield "giant whole number", (200, {}, good.replace(b"0.5", b"9" * 400))
        yield "a line that is no line", (200, {}, json.dumps(exchange() | {"lines": [3]}).encode())
        yield "a name that is no text", (200, {}, changed(name={"x": 1}))
        yield "a bad trend", (200, {}, changed(sparkline={"totalChange": 1, "data": ["x"]}))
        yield "too deep", (200, {}, b"[" * 200_000)
        yield "gone", (404, {}, b"")
        yield "server error", (500, {}, b"")
        yield "moved", (302, {"Location": "https://elsewhere.example/"}, b"")
        yield "not changed, but never asked so", (304, {}, b"")

    def test_bad_answer_keeps_former_file_and_time(self):
        self.run_it()
        self.site.price = 0.6
        for name, answer in self.bad_answers():
            if name.startswith("not changed"):
                continue
            with self.subTest(name):
                old = self.files()["Runes"]
                self.site.special = {"Runes": answer}
                good, said = self.run_it()
                self.assertTrue(good)
                self.assertIn("Runes", said)
                self.assertEqual(self.files()["Runes"], old)
                self.assertEqual(self.files()["Currency"]["checked"], self.now)
                self.assertEqual(len(self.site.asked), 24)           # the other lists are still asked for
                self.check_set()

    def test_bad_answer_in_first_run_publishes_nothing(self):
        for name, answer in self.bad_answers():
            if name == "no lines":
                continue
            with self.subTest(name):
                self.site.special = {"Runes": answer}
                self.assertFalse(self.run_it()[0])
                self.assertFalse((self.out / "index.json").exists())

    def test_list_that_was_always_empty_may_be_empty(self):
        self.site.special = {"Idols": (200, {}, json.dumps(exchange() | {"lines": []}).encode())}
        self.assertTrue(self.run_it()[0])
        self.check_set()

    def test_currency_without_rate_is_refused(self):
        data = exchange()
        data["core"].update(primary="chaos", rates={"exalted": 3})
        self.site.special = {"Currency": (200, {}, json.dumps(data).encode())}
        self.assertFalse(self.run_it()[0])

    def test_prices_the_app_refuses_keep_the_former_list(self):
        self.assertTrue(self.run_it()[0])
        old = self.files()["Currency"]
        self.assertTrue(economy.priced((self.out / old["path"]).read_bytes()))
        tiny_rate, missing_name = exchange(), exchange()
        tiny_rate["core"].update(primary="chaos", rates={"divine": 1e-10})
        missing_name["items"].append({"id": "thing"})  # the last entry for an id wins in the app
        for data in (exchange(1e-10), exchange(1e12), tiny_rate, missing_name):
            with self.subTest(data=data):
                self.assertFalse(economy.priced(data))
                self.site.special = {"Currency": (200, {}, json.dumps(data).encode())}
                self.assertTrue(self.run_it()[0])
                self.assertEqual(self.files()["Currency"], old)

    def test_list_that_grows_past_the_size_limit_keeps_the_former_file(self):
        self.assertTrue(self.run_it()[0])
        old = self.files()["Runes"]
        body = b'{"core":{"primary":"divine"},"lines":[{"name":"Made Up Thing","primaryValue":0.25}]}'
        self.site.special = {"Runes": (200, {}, body)}
        with mock.patch.object(feed, "LIMIT", len(body)):
            self.assertTrue(self.run_it()[0])
        self.assertEqual(self.files()["Runes"], old)

    def test_new_league_waits_until_it_is_whole(self):
        self.run_it()
        self.site.leagues = [{"id": "New", "name": "New"}, *LEAGUES]
        self.site.special = {"UniqueTablets": (500, {}, b"")}
        before = self.snapshot()
        self.assertFalse(self.run_it()[0])                            # only one league is made, and it is not whole
        self.assertEqual(self.snapshot(), before)
        self.run_it(leagues=0)
        self.assertEqual([len(x["files"]) for x in self.index()["leagues"]], [0, 23, 0])
        self.check_set()

    def test_bad_league_list_keeps_former_one(self):
        self.run_it()
        for data in (b"[]", b"{}", b'[{"id": 3, "name": "x"}]', b'[{"id": "", "name": "x"}]', b'[{"id": "a", "name": "a"}, {"id": "a", "name": "b"}]'):
            with self.subTest(data):
                old = self.index()["leagues_checked"]
                self.site.special = {"leagues": (200, {}, data)}
                self.assertTrue(self.run_it()[0])
                self.assertEqual(self.index()["leagues_checked"], old)
                self.assertEqual(self.files()["Currency"]["checked"], self.now)

    def test_odd_league_names_stay_inside_the_folder(self):
        self.site.leagues = [{"id": "../../x&type=y", "name": "..\\C:"}, {"id": "\u65e5\u672c", "name": "\u65e5\u672c"}]
        self.assertTrue(self.run_it(leagues=0)[0])
        self.check_set()
        self.assertTrue(all(parse_qs(urlsplit(url).query)["type"][0] in feed.TYPES for url, _ in self.site.asked[1:]))

    # ---- stopping
    def test_stops_at_once_when_told_to_wait(self):
        for name, answer in {"429": (429, {}, b""), "503": (503, {"Retry-After": "7200"}, b""), "403": (403, {}, b""), "no connection": OSError("x")}.items():
            with self.subTest(name):
                self.site.special = {}
                self.run_it(hours=30)
                old = self.files()
                self.site.special = {"Runes": answer}
                self.assertTrue(self.run_it()[0])
                self.assertEqual(len(self.site.asked), 3)             # leagues, Currency, Runes
                self.assertEqual(self.files()["Currency"]["checked"], self.now)
                self.assertEqual({k: v for k, v in self.files().items() if k != "Currency"}, {k: v for k, v in old.items() if k != "Currency"})
                self.check_set()

    def test_first_connection_failure_still_leaves_a_cooldown(self):
        self.site.special = {"leagues": OSError("offline")}
        self.assertFalse(self.run_it()[0])
        self.assertEqual(len(self.site.asked), 1)
        self.assertFalse((self.out / "index.json").exists())
        self.site.special = {}
        self.assertFalse(self.run_it(hours=0)[0])
        self.assertEqual(self.site.asked, [])
        self.assertFalse(self.run_it(hours=feed.REST / 7200)[0])
        self.assertEqual(self.site.asked, [])
        self.assertTrue(self.run_it(hours=feed.REST / 7200)[0])
        self.assertEqual(len(self.site.asked), 24)

    def test_pause_lasts_over_runs(self):
        self.run_it()
        self.site.special = {"leagues": (429, {"Retry-After": "9000"}, b"")}
        before = self.snapshot()
        self.assertFalse(self.run_it()[0])
        self.assertEqual((len(self.site.asked), self.snapshot()), (1, before))
        self.site.special = {}
        self.run_it(hours=2)
        self.assertEqual(self.site.asked, [])
        self.run_it(hours=1)
        self.assertEqual(len(self.site.asked), 24)

    def test_pause_header_on_a_good_answer(self):
        self.run_it()
        for header in ({"Retry-After": "60"}, {"X-RateLimit-Remaining": "0"}, {"RateLimit-Remaining": "0"}):
            with self.subTest(header):
                self.site.price += 0.1
                self.site.special = {"Currency": (200, header, json.dumps(exchange(self.site.price)).encode())}
                self.assertTrue(self.run_it(hours=2)[0])
                self.assertEqual(len(self.site.asked), 2)
                self.assertEqual(self.files()["Currency"]["checked"], self.now)

    def test_oversized_answer_keeps_retry_after(self):
        self.assertTrue(self.run_it()[0])
        before = self.snapshot()

        class Answer(io.BytesIO):
            status, headers = 200, {"Retry-After": "7200"}

        class OfflineSite(Site):
            def __call__(self, url, headers):
                self.asked.append((url, headers))
                if url.endswith("/leagues"):
                    return feed.send(url, headers)
                return 500, {}, b""

        self.site = OfflineSite()
        with mock.patch.object(feed, "LIMIT", 10), mock.patch.object(feed, "build_opener") as opener:
            opener.return_value.open.return_value = Answer(b"x" * 11)
            self.assertFalse(self.run_it()[0])
        self.assertEqual([url for url, _ in self.site.asked], [feed.API + "leagues"])
        self.assertEqual(self.snapshot(), before)
        self.site = Site()
        self.run_it(hours=1)
        self.assertEqual(self.site.asked, [])
        self.assertTrue(self.run_it(hours=1)[0])
        self.assertEqual(len(self.site.asked), 24)

    def test_never_more_requests_than_allowed(self):
        self.run_it()
        self.assertTrue(self.run_it(limit=5)[0])
        self.assertEqual(len(self.site.asked), 5)
        self.check_set()

    def test_gives_up_after_several_bad_answers_in_a_row(self):
        self.run_it()
        self.site.special = {kind: (500, {}, b"") for kind in feed.TYPES}
        self.assertFalse(self.run_it()[0])
        self.assertEqual(len(self.site.asked), 1 + feed.GIVE_UP)

    def test_second_run_right_away_asks_nothing(self):
        self.run_it()
        self.assertTrue(self.run_it(hours=0)[0])
        self.assertEqual(self.site.asked, [])

    # ---- damage at home
    def test_damaged_file_is_fetched_again(self):
        self.run_it()
        path = self.out / self.files()["Runes"]["path"]
        path.write_bytes(b"{")
        self.assertTrue(self.run_it()[0])
        self.assertEqual([url for url, headers in self.site.asked if "If-None-Match" not in headers], [url for url, _ in self.site.asked if "type=Runes" in url])
        self.check_set()

    def test_damaged_index_or_state_starts_afresh(self):
        for path, texts in ((self.out / "index.json", ("{", "[]", '{"format": 1, "leagues": [3]}', '{"format": 1, "leagues": [{"id": "Made Up", "name": "x", "files": {"Runes": {"path": "../state.json"}}}]}')),
                            (self.state, ("{", "[]", '{"etags": 3, "not_before": "x"}', '{"format": 1, "etags": {"leagues": 3, "x": [1]}}'))):
            for text in texts:
                with self.subTest(text):
                    self.run_it()
                    path.write_text(text)
                    self.assertTrue(self.run_it()[0])
                    self.check_set()

    def test_crash_while_writing_leaves_the_old_set(self):
        self.run_it()
        old, self.site.price = self.index(), 0.6
        real = feed.put
        def put(path, data):
            if path.name == "index.json":
                raise OSError("disk full")
            real(path, data)
        with mock.patch.object(feed, "put", put), self.assertRaises(OSError):
            self.run_it()
        self.assertEqual(self.index(), old)
        self.check_set()
        self.assertTrue(self.run_it()[0])
        self.check_set()

    # ---- the request itself
    def test_reading_an_answer(self):
        class Answer(io.BytesIO):
            length = 0
        self.assertEqual(feed.body(Answer(b"abc")), b"abc")
        cut = Answer(b"abc")
        cut.length = 5
        with self.assertRaises(IncompleteRead):
            feed.body(cut)
        with mock.patch.object(feed, "LIMIT", 2), self.assertRaises(ValueError):
            feed.body(Answer(b"abc"))
        with mock.patch.object(feed, "PATIENCE", -1), self.assertRaises(TimeoutError):
            feed.body(Answer(b"abc"))

    def test_redirects_are_not_followed(self):
        self.assertIsNone(feed.Stay().redirect_request(None, None, 302, "", {}, "https://elsewhere.example/"))

    def test_contact_is_needed_and_checked(self):
        for contact in ("", "me", "http://x.example/a", "https://x.example/a\r\nX: y", "https://OWNER.example/a b"):
            with self.subTest(contact), self.assertRaises(ValueError):
                feed.build(self.out, self.state, contact, send=self.site)
        self.assertEqual(self.site.asked, [])


class Workflow(unittest.TestCase):
    def test_example_is_pinned_and_not_active(self):
        here = Path(feed.__file__).parent
        text = (here / "publish-feed.yml.example").read_text(encoding="utf-8")
        used = re.findall(r"uses:\s*(\S+)", text)
        self.assertTrue(used)
        for action in used:
            self.assertRegex(action, r"^actions/[a-z-]+(/[a-z]+)?@[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main()
