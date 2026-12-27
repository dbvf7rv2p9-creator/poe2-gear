"""Getting Path of Building: false answers, broken downloads and harmful zips. GitHub is played by the tests."""
import hashlib
import io
import json
import stat
import time
import unittest
from unittest import mock
from urllib.error import HTTPError, URLError
from urllib.request import Request
import warnings
import zipfile

from common import Case, live, web
import updates


class Reply(io.BytesIO):
    headers = {}


def release(raw=b"x", **changes):
    """What GitHub says about a release that holds `raw`."""
    asset = {"name": updates.ASSET, "size": len(raw), "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
             "browser_download_url": f"https://github.com/{updates.REPO}/releases/download/v9.8.7/{updates.ASSET}"}
    asset |= changes.pop("asset", {})
    return {"tag_name": "v9.8.7", "draft": False, "prerelease": False, "assets": [asset]} | changes


def zipped(files):
    """[(name or ZipInfo, bytes)] as a zip."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as pack, warnings.catch_warnings():
        warnings.simplefilter("ignore")               # two files with one name are on purpose
        for name, data in files:
            pack.writestr(name, data)
    return out.getvalue()


def engine(version="9.8.7", *more):
    return [("Launch.lua", b"made up"), ("lua51.dll", b"made up"), ("manifest.xml", f'<PoBVersion><Version number="{version}"/></PoBVersion>'.encode()), *more]


REST = (("Classes/a.lua", b"x"), ("Modules/a.lua", b"x"), ("Data/Bases/a.lua", b"x"), ("Data/Gems.lua", b"x"))          # with them it is whole


class Net(Case):
    def answers(self, said, raw=None):
        """GitHub answers with these. Returns the addresses that were asked."""
        asked = []

        def get(url, timeout=20):
            asked.append(url)
            what = said if url == updates.RELEASE else raw
            if isinstance(what, Exception):
                raise what
            return Reply(what if isinstance(what, bytes) else json.dumps(what).encode())
        self.swap(updates, "get", get)
        return asked

    def left(self):
        return sorted(path.name for folder in (live.DATA, live.STATE) for path in folder.iterdir() if path.name.startswith("engine"))


class Release(Net):
    def test_a_right_answer(self):
        self.answers(release(b"abc"))
        found = updates.read_release()
        self.assertEqual((found["version"], found["asset"]["size"]), ("9.8.7", 3))

    def test_answers_that_are_no_release(self):
        for name, said in {"a web page": b"<html>sorry</html>", "nothing": b"", "a list": [], "deep": b"[" * 100_000, "too long": b" " * (updates.LIMIT + 1), "a draft": release(draft=True), "a test version": release(prerelease=True),
                           "an odd tag": release(tag_name="v9.8.7/../../x"), "no tag": release(tag_name=None), "no list of files": release(assets=None)}.items():
            with self.subTest(name):
                self.answers(said)
                with self.assertRaises(updates.WRONG):
                    updates.read_release()

    def test_a_download_that_may_not_be_used(self):
        for name, asset in {"no checksum": {"digest": None}, "another kind of checksum": {"digest": "md5:" + "0" * 32}, "a short checksum": {"digest": "sha256:00"}, "another site": {"browser_download_url": "https://example.com/" + updates.ASSET},
                            "another project": {"browser_download_url": f"https://github.com/other/project/releases/download/v9.8.7/{updates.ASSET}"}, "no safe address": {"browser_download_url": f"http://github.com/{updates.REPO}/releases/download/v9.8.7/{updates.ASSET}"},
                            "no size": {"size": None}, "a size below zero": {"size": -1}, "a size as text": {"size": "5"}, "too big": {"size": updates.ZIPPED + 1}, "another file": {"name": "other.zip"}}.items():
            with self.subTest(name):
                self.answers(release(asset=asset))
                self.assertIsNone(updates.read_release()["asset"])

    def test_an_older_version_is_not_offered(self):
        self.fake_engine()
        (live.ENGINE / "manifest.xml").write_text('<PoBVersion><Version number="9.8.7"/></PoBVersion>')
        for version, newer in (("9.8.6", None), ("9.8.7", None), ("9.10.0", "9.10.0")):
            with self.subTest(version), updates.change() as state:
                state["engine"]["latest"] = {"version": version, "asset": {"size": 1}}
            self.assertEqual(updates.status()["newer"], newer)

    def test_nobody_is_asked_without_an_engine(self):
        asked = self.answers(release())
        updates.check()
        updates.tick(False, {"Boots"})
        self.assertEqual(asked, [])


class Redirects(unittest.TestCase):
    """Where a request may be sent on to."""
    def go(self, start, to):
        request = Request(start)
        with mock.patch.object(web, "GAP", {}), mock.patch.object(web, "turn", mock.MagicMock()):
            return web.Careful().redirect_request(request, None, 302, "Found", {}, to)

    def test_only_to_the_file_hosts_of_github(self):
        self.assertIsNotNone(self.go("https://github.com/a", "https://release-assets.githubusercontent.com/b"))
        for start, to in (("https://github.com/a", "https://example.com/b"), ("https://github.com/a", "https://githubusercontent.com.example.com/b"), ("https://github.com/a", "https://xgithubusercontent.com/b"),
                          ("https://github.com/a", "http://release-assets.githubusercontent.com/b"), ("https://github.com/a", "https://name" + "@release-assets.githubusercontent.com/b"),
                          ("https://api.github.com/a", "https://release-assets.githubusercontent.com/b"), ("https://github.com/a", "file:///C:/Windows/win.ini")):
            with self.subTest(to=to), self.assertRaises(URLError):
                self.go(start, to)


class Download(Net):
    RAW = b"0123456789" * 50_000

    def fetch(self, raw, job=None):
        self.answers(release(self.RAW), raw)
        updates.download(updates.read_release()["asset"], job or updates.Job())

    def test_a_whole_file(self):
        self.fetch(self.RAW)
        self.assertEqual((updates.ZIP.read_bytes(), self.left()), (self.RAW, [updates.ZIP.name]))

    def test_a_broken_file_is_thrown_away(self):
        for name, raw, why in (("cut", self.RAW[:-1], "download"), ("empty", b"", "download"), ("one byte changed", b"X" + self.RAW[1:], "checksum"), ("too long", self.RAW + b"X", "checksum")):
            with self.subTest(name):
                with self.assertRaises(updates.Stop) as caught:
                    self.fetch(raw)
                self.assertEqual((caught.exception.key, self.left()), (why, []))

    def test_stop(self):
        job = updates.Job()
        job.halt.set()
        with self.assertRaises(updates.Stop) as caught:
            self.fetch(self.RAW, job)
        self.assertEqual((caught.exception.key, self.left()), ("stopped", []))

    def test_no_space(self):
        self.swap(updates.shutil, "disk_usage", lambda _: mock.Mock(free=1000))
        with self.assertRaises(updates.Stop) as caught:
            self.fetch(self.RAW)
        self.assertEqual(caught.exception.key, "disk")


class Unpack(Net):
    def unpack(self, raw):
        updates.ZIP.write_bytes(raw)
        updates.unpack(updates.ZIP, updates.Job())
        return sorted(path.relative_to(updates.NEW).as_posix() for path in updates.NEW.rglob("*"))

    def unsafe(self, raw):
        with self.assertRaises(updates.Stop) as caught:
            self.unpack(raw)
        self.assertEqual(caught.exception.key, "unsafe")
        self.assertEqual([path.name for path in live.DATA.iterdir()], ["state"])
        self.assertFalse(list(live.DATA.parent.rglob("outside*")))

    def test_a_right_zip(self):
        self.assertEqual(self.unpack(zipped(engine("1.0", ("Data/a.lua", b"x")))), ["Data", "Data/a.lua", "Launch.lua", "lua51.dll", "manifest.xml"])

    def test_the_updater_mark_is_removed(self):
        """With first.run beside it, Path of Building would update itself when it starts."""
        for name in ("first.run", "First.Run"):
            with self.subTest(name):
                self.assertEqual(self.unpack(zipped(engine("1.0", (name, b"")))), ["Launch.lua", "lua51.dll", "manifest.xml"])
        inside = [("PoB/" + name, data) for name, data in engine("1.0", ("first.run", b""))]
        self.assertEqual(self.unpack(zipped(inside)), ["Launch.lua", "lua51.dll", "manifest.xml"])

    def test_names_that_lead_somewhere_else(self):
        for name in ("../outside.txt", "a/../../outside.txt", "/outside.txt", "C:/outside.txt", "C:outside.txt", "..\\outside.txt", "//server/outside.txt", "a//b.txt", "./a.txt", "a/.", "a.txt:outside", "CON", "nul.txt", "a/Com1.lua", "COM\u00b9",
                     "a.txt.", "a.txt ", "a\x01b", "a?b", "x" * 250):
            with self.subTest(name=name[:30]):
                self.unsafe(zipped(engine("1.0", (name, b"x"))))

    def test_links_and_doubles(self):
        link = zipfile.ZipInfo("link")
        link.create_system, link.external_attr = 3, (stat.S_IFLNK | 0o777) << 16
        self.unsafe(zipped(engine("1.0", (link, b"../../outside.txt"))))
        self.unsafe(zipped(engine("1.0", ("Data/a.lua", b"1"), ("data/A.lua", b"2"))))
        self.unsafe(zipped(engine("1.0", ("Launch.lua", b"2"))))

    def test_too_much(self):
        self.swap(updates, "UNPACKED", 1000)
        self.unsafe(zipped(engine("1.0", ("big", bytes(2000)))))
        self.swap(updates, "FILES", 3)
        self.unsafe(zipped(engine("1.0", ("one more", b""))))

    def test_what_is_no_engine(self):
        for raw in (b"", b"no zip", zipped([]), zipped([("readme.txt", b"x")]), zipped(engine())[:-30], zipped([("Launch.lua", b"x")])):
            with self.subTest(size=len(raw)):
                self.unsafe(raw)


class Install(Net):
    def run_job(self, raw, said=None, works=True):
        """One press of the button, from the question to the engine in its place."""
        self.answers(said or release(raw), raw)
        self.swap(updates, "passes", lambda folder: works)
        job = updates.Job()
        job.start()
        job.thread.join(60)
        self.assertFalse(job.busy())
        return job.problem

    def test_the_first_engine(self):
        self.assertIsNone(self.run_job(zipped(engine("9.8.7", *REST))))
        self.assertEqual((updates.engine_version(), live.engine_ready(), self.left()), ("9.8.7", True, ["engine"]))

    def test_a_damaged_engine_is_offered_again(self):
        pack = zipped(engine("9.8.7", *REST))                      # once: a ZIP holds the time it was made
        self.run_job(pack)
        for name in ("Modules", "Data"):
            with self.subTest(name):
                updates.clear(live.ENGINE / name)
                self.assertFalse(updates.status()["ready"])
                self.assertIsNone(self.run_job(pack))          # the button repairs it at once
                self.assertTrue(updates.status()["ready"])

    def test_an_engine_of_zeros_is_offered_again(self):
        pack = zipped(engine("9.8.7", *REST))
        self.run_job(pack)
        for name in ("manifest.xml", "Launch.lua"):
            with self.subTest(name):
                file = live.ENGINE / name
                for damaged in (bytes(file.stat().st_size or 9), b""):
                    file.write_bytes(damaged)
                    self.assertFalse(updates.status()["ready"])
                self.assertIsNone(self.run_job(pack))
                self.assertTrue(updates.status()["ready"])

    def test_what_is_not_put_in_place(self):
        good = zipped(engine())
        for name, raw, said, works, words in (("another version than the page says", zipped(engine("1.0.0")), None, True, "another version"), ("one that does not start", good, None, False, "did not start"), ("no checksum", good, release(good, asset={"digest": None}), True, "checksum"),
                                              ("a web page", good, b"<html>", True, "did not understand"), ("offline", good, URLError("no way"), True, "could not be reached"), ("a harmful zip", zipped(engine("9.8.7", ("../outside", b"x"))), None, True, "unsafe")):
            with self.subTest(name):
                self.clean()
                self.assertIn(words, self.run_job(raw, said, works))
                self.assertFalse(live.engine_ready())
                self.assertNotIn("engine-new", self.left())

    def test_a_pause_is_kept(self):
        error = HTTPError(updates.RELEASE, 403, "no", {"Retry-After": "1800"}, None)
        self.assertIn("asked for a pause", self.run_job(b"", error))
        asked = self.answers(release())
        job = updates.Job()
        job.start()
        job.thread.join(60)
        self.assertIn("asked for a pause", job.problem)
        self.assertEqual(asked, [])

    def test_a_newer_engine_waits_for_the_next_start(self):
        self.run_job(zipped(engine("9.8.7", *REST)))
        newer = zipped(engine("9.9.0", *REST))
        said = release(newer, tag_name="v9.9.0", asset={"browser_download_url": f"https://github.com/{updates.REPO}/releases/download/v9.9.0/{updates.ASSET}"})
        with updates.change() as state:
            state["engine"] = {}
        self.assertIsNone(self.run_job(newer, said))
        self.assertEqual((updates.engine_version(), updates.status()["waits"]), ("9.8.7", "9.9.0"))
        updates.settle()
        self.assertEqual(updates.engine_version(), "9.9.0")
        until = time.monotonic() + 20
        while self.left() != ["engine"] and time.monotonic() < until:
            time.sleep(0.05)
        self.assertEqual(self.left(), ["engine"])

    def test_half_a_file_goes_away_at_the_start(self):
        part = updates.ZIP.with_suffix(".part")
        part.write_bytes(b"half")
        updates.settle()
        self.assertFalse(part.exists())

    def test_only_one_at_a_time(self):
        with updates.alone():
            self.assertIn("something else", self.run_job(zipped(engine())))


if __name__ == "__main__":
    unittest.main()
