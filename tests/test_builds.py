"""Pasted codes and saved builds: only a whole build of Path of Exile 2 comes in, and only from the Builds folder."""
import _winapi
import base64
import os
import tracemalloc
import unittest
import zlib

from common import Case, TEMP, app, build, live, nested, packed


class Codes(Case):
    def refused(self, code, words=""):
        with self.assertRaises(app.Problem) as caught:
            app.decode(code)
        self.assertIn(words, str(caught.exception))

    def test_a_right_code(self):
        text = build()
        self.assertEqual(app.decode(packed(text)), text)
        code = packed(text)
        self.assertEqual(app.decode("  " + "\n".join(code[i:i + 40] for i in range(0, len(code), 40)) + "\r\n"), text)
        self.assertEqual(app.decode(code.rstrip("=")), text)

    def test_text_that_is_no_code(self):
        for code in ("hello", "eNo", "####", "a" * 5000, "\u00e9" * 50, base64.b64encode(b"plain text").decode()):
            with self.subTest(code=code[:10]):
                self.refused(code)

    def test_a_link(self):
        self.refused("https://example.com/build/1", "link")

    def test_a_cut_code(self):
        raw = zlib.compress(build(extra="<Notes>" + "some words " * 50 + "</Notes>").encode())
        for size in (1, 10, len(raw) // 2, len(raw) - 1):
            with self.subTest(size=size):
                self.refused(base64.urlsafe_b64encode(raw[:size]).decode())
        self.refused(base64.urlsafe_b64encode(raw + b"more").decode())

    def test_a_bomb_is_stopped_early(self):
        code = packed(b"<PathOfBuilding2>" + b" " * 200_000_000)
        self.assertLess(len(code), 400_000)
        tracemalloc.start()
        try:
            self.refused(code, "too big")
            most = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(most, 60_000_000)

    def test_entities(self):
        text = build(extra="<Notes>&b;</Notes>")
        head, rest = text.split("\n", 1)
        self.refused(packed(head + '<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;">]>' + rest))
        self.refused(packed(head + '<!DOCTYPE x [<!ENTITY b SYSTEM "file:///C:/Windows/win.ini">]>' + rest))

    def test_only_utf_8(self):
        """In UTF-16 the check for a DOCTYPE would not see it. Path of Building writes UTF-8."""
        doctype = '<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">]>'
        plain = '<PathOfBuilding2><Build level="66"/></PathOfBuilding2>'
        self.assertEqual(live.whole(plain.encode()).tag, "PathOfBuilding2")
        for code in ("utf-16", "utf-16-le", "utf-16-be"):
            mark = "" if code == "utf-16" else "\ufeff"
            for text in (doctype + plain, plain):
                with self.subTest(code=code, doctype=text != plain), self.assertRaises(live.Damaged):
                    live.whole((mark + text).encode(code))
        latin = '<?xml version="1.0" encoding="iso-8859-1"?>' + plain.replace("/></Path", "/><Notes>caf\u00e9</Notes></Path")
        self.assertEqual(live.whole(latin.encode()).findtext("Notes"), "caf\u00e9")
        with self.assertRaises(live.Damaged):
            live.whole(latin.encode("iso-8859-1"))

    def test_depth(self):
        self.assertIn("<a>", app.decode(packed(build(extra=nested(20)))))
        for levels in (40, 1000, 200_000):
            with self.subTest(levels=levels):
                self.refused(packed(build(extra=nested(levels))))

    def test_another_game(self):
        self.refused(packed(build(root="PathOfBuilding")), "different game")
        self.refused(packed("<Other/>"), "different game")

    def test_no_whole_build(self):
        for text in (build().replace("</Items>", ""), "<PathOfBuilding2/>", "<PathOfBuilding2><Build></PathOfBuilding2>", build()[:-5]):
            with self.subTest(text=text[-20:]):
                self.refused(packed(text))
        self.refused(packed(build().encode("utf-16")))


class Paste(Case):
    def paste(self, text, **more):
        return app.answer("paste", {"code": packed(text), "name": "Made up"} | more)

    def left(self):
        return sorted(path.name for path in live.STATE.iterdir() if path.name.startswith("incoming")), len(list((live.STATE / "imports").glob("*")))

    def test_a_paste_is_kept(self):
        self.fake_engine()
        self.assertEqual(self.paste(build(), league="Standard"), (200, {"chosen": True}))
        snap = live.snapshot()
        self.assertEqual((snap.name, snap.level, snap.league, snap.path.read_text(encoding="utf-8")), ("Made up", 12, "Standard", build()))
        self.assertEqual(self.left(), ([], 1))

    def test_the_last_league_is_only_suggested(self):
        self.fake_engine()
        self.paste(build(), league="Standard")
        live.keep(build(extra="<Notes>another one</Notes>").encode(), "Other", None, 1_800_000_000, build={"folder": "C:/made up", "file": "Other.xml", "league": None})
        snap = live.snapshot()
        self.assertEqual((snap.league, snap.char["league_suggested"]), (None, "Standard"))

    def test_a_refused_paste_changes_nothing(self):
        calls = self.fake_engine()
        self.paste(build())
        before, asked = live.snapshot().id, len(calls)
        for name, text in (("levels", build(extra=nested(1000))), ("another game", build(root="PathOfBuilding")), ("level 0", build(level="0")), ("level 101", build(level="101")), ("another class", build(kind="Witch")),
                           ("an item that is not there", build(extra='<Slot itemId="9"/>')), ("two sets with one id", build().replace('<ItemSet id="1"/>', '<ItemSet id="1"/><ItemSet id="1"/>'))):
            with self.subTest(name):
                status, body = self.paste(text)
                self.assertEqual(status, 400, body)
                self.assertGreater(len(body["error"]), 15)
                self.assertEqual((live.snapshot().id, self.left()), (before, ([], 1)))
        self.assertLessEqual(len(calls) - asked, 5)
        self.assertEqual(self.paste(build(), league="No such league")[0], 400)

    def test_without_an_engine_he_gets_a_sentence(self):
        status, body = self.paste(build())
        self.assertEqual((status, self.left()), (400, ([], 0)))
        self.assertIn("Path of Building", body["error"])

    def test_a_pasted_build_is_not_followed(self):
        self.fake_engine()
        self.paste(build(), league="Standard")
        live.update(build={"league": "Standard"})
        live.follow()
        self.assertNotIn("problem", live.stored())

    def test_a_damaged_snapshot_counts_as_none(self):
        self.fake_engine()
        self.paste(build())
        path = live.snapshot().path
        path.write_text(build(level="99"), encoding="utf-8")
        self.assertIsNone(live.snapshot())


class Saved(Case):
    def setUp(self):
        super().setUp()
        self.root = (TEMP / f"builds-{self.id().rpartition('.')[2]}").resolve()
        self.folder = self.root / "Builds"
        (self.folder / "Below").mkdir(parents=True)
        self.write(self.folder / "One.xml")
        self.write(self.folder / "Below/Zw\u00f6lf & mehr.xml")
        self.write(self.root / "outside.xml")

    def write(self, path, text=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text or build(), encoding="utf-8")
        return path

    def files(self):
        return sorted(row["file"] for row in live.builds(str(self.folder))["builds"])

    def test_the_list(self):
        self.write(self.folder / "notes.txt")
        self.assertEqual(self.files(), ["Below/Zw\u00f6lf & mehr.xml", "One.xml"])

    def test_only_files_of_the_list_can_be_chosen(self):
        self.fake_engine()
        self.swap(live, "SETTLE", 0)
        for file in ("../outside.xml", "..\\outside.xml", "Below/../../outside.xml", str(self.root / "outside.xml"), "C:/Windows/win.ini", "\\\\server\\share\\x.xml", "One.xml:other", "One", "", ".", "\0", None, 7, ["One.xml"], {}):
            with self.subTest(file=file):
                status, body = app.answer("choose", {"id": file})
                self.assertEqual(status, 400)
                self.assertIsNone(live.snapshot())
                with self.assertRaises(live.Told):
                    live.choose(file, str(self.folder))
        live.choose("One.xml", str(self.folder))
        self.assertEqual(live.snapshot().name, "One")

    def test_links_out_of_the_folder(self):
        self.write(self.root / "secret/hidden.xml")
        _winapi.CreateJunction(str(self.root / "secret"), str(self.folder / "Link"))
        self.addCleanup(os.rmdir, self.folder / "Link")
        os.link(self.root / "outside.xml", self.folder / "Hard.xml")
        self.assertEqual(self.files(), ["Below/Zw\u00f6lf & mehr.xml", "One.xml"])
        for file in ("Link/hidden.xml", "Hard.xml"):
            with self.subTest(file=file), self.assertRaises(live.Told):
                live.inside(self.folder, file)

    def test_the_own_folder_of_path_of_building(self):
        own = self.root / "Own"
        self.write(own / "Settings.xml", "<x/>")
        self.write(own / "Build.xml")
        with self.assertRaisesRegex(live.Told, "own folder"):
            live.home(str(own))
        self.write(self.folder / "Below/settings.xml", "<x/>")
        self.assertEqual(self.files(), ["One.xml"])

    def test_a_folder_that_cannot_be_used(self):
        for folder in (self.root / "nowhere", "\\\\server\\share", "//server/share", "relative", "\\\\?\\C:\\", "C:/Windows/win.ini", "\0"):
            with self.subTest(folder=str(folder)), self.assertRaises(live.Told):
                live.builds(str(folder))

    def test_a_file_that_is_too_big(self):
        self.write(self.folder / "Big.xml", " " * live.MOST)
        found = live.builds(str(self.folder))
        self.assertEqual(found["too_big"], ["Big.xml"])
        self.assertNotIn("Big.xml", [row["file"] for row in found["builds"]])

    def test_a_damaged_file(self):
        self.fake_engine()
        self.swap(live, "SETTLE", 0)
        for name, text in (("cut", build()[:-9]), ("deep", build(extra=nested(500))), ("game", build(root="PathOfBuilding")), ("entity", build().replace("\n", '\n<!DOCTYPE x [<!ENTITY a "b">]>', 1))):
            self.write(self.folder / f"{name}.xml", text)
            with self.subTest(name), self.assertRaises(live.Damaged):
                live.choose(f"{name}.xml", str(self.folder))
        self.assertIsNone(live.snapshot())

    def test_the_chosen_folder_is_remembered(self):
        status, body = app.answer("saved-builds", {"folder": str(self.folder)})
        self.assertEqual((status, len(body["builds"])), (200, 2))
        status, body = app.answer("saved-builds", {})
        self.assertEqual((status, body["folder"]), (200, str(self.folder)))


if __name__ == "__main__":
    unittest.main()
