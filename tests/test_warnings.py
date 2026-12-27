"""What can cost an item is said before he uses it, and an engine with a missing file is not called ready."""
import unittest

from common import Case, POB, live
import lookout
import rules
import stage

PAGE = (POB / "app.html").read_text(encoding="utf-8")


class Said(Case):
    def test_every_bone_names_the_loss_first(self):
        bones = [name for name in rules.ACTIONS if name.split()[-1] in ("Jawbone", "Rib", "Collarbone", "Cranium")]
        self.assertEqual(len(bones), 10)
        for name in bones:
            with self.subTest(name):
                self.assertIn("On a full item it also removes a random modifier", rules.ACTIONS[name]["warn"][0])

    def test_the_page_shows_the_warnings(self):
        self.assertIn('a.warn?.length?tiny(tidy(a.warn.join(" ")))', PAGE)
        self.assertNotIn("Only modifiers of level $1", PAGE)
        self.assertIn("Perfect and corrupted ones first remove a random line.", PAGE)

    def test_a_gem_level_he_cannot_use_yet_is_for_later(self):
        self.swap(stage, "gem_level_now", lambda name, level, stats: 13 if stats["Dex"] < 157 else 20)
        facts = lambda dex: {"level": 92, "usable": ({"Dex": dex}, None)}
        self.assertIn("can use level 13 now. Level 20 is for later", lookout.gem_hint(facts(100), 20, True))
        self.assertIn("allows gem level 20", lookout.gem_hint(facts(250), 20, True))
        for other in (lookout.gem_hint(facts(100), 20, False), lookout.gem_hint({"level": 92, "usable": ({}, "not known")}, 20, True), lookout.gem_hint({"level": 92}, 20, False)):
            self.assertIn("Check first that you have the attributes", other)


class Whole(Case):
    def test_one_missing_file_is_noticed(self):
        for name in ("Classes", "Modules", "Data/Bases", "TreeData", "runtime"):
            (live.ENGINE / name).mkdir(parents=True, exist_ok=True)
        for name in ("Launch.lua", "lua51.dll", "Data/Gems.lua", "Modules/Main.lua", "TreeData/tree.json"):
            (live.ENGINE / name).write_text("made up")
        (live.ENGINE / "manifest.xml").write_text('<PoBVersion>\n<File name="Modules/Main.lua" part="program" sha1="1" />\n<File part="tree" name="TreeData/tree.json" sha1="1" />\n<File name="only its window.dll" part="runtime" sha1="1" />\n</PoBVersion>')
        self.assertTrue(live.engine_ready())
        for name in ("Modules/Main.lua", "TreeData/tree.json", "manifest.xml", "lua51.dll"):
            with self.subTest(name):
                kept = (live.ENGINE / name).read_bytes()
                (live.ENGINE / name).unlink()
                self.assertFalse(live.engine_ready())
                (live.ENGINE / name).write_bytes(kept)
                self.assertTrue(live.engine_ready())


if __name__ == "__main__":
    unittest.main()
