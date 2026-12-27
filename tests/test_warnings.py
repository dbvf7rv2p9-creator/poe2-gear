"""What can cost an item is said before he uses it, and an engine with a missing file is not called ready."""
import os
import re
import unittest

from common import Case, POB, live
import lookout
import recipes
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
        self.assertIn("Made-up Shot can use level 13 now. Level 20 is for later", lookout.gem_hint(facts(100), 20, "Made-up Shot"))
        self.assertTrue(lookout.gem_hint(facts(250), 20, "Made-up Shot").endswith("Made-up Shot can use level 20 now."))
        for other in (lookout.gem_hint(facts(100), 20, None), lookout.gem_hint({"level": 92, "usable": ({}, "not known")}, 20, "Made-up Shot"), lookout.gem_hint({"level": 92}, 20, None)):
            self.assertIn("Check first that you have the attributes", other)

    def look(self, **more):
        """{name: why} of the list for a level 92 Deadeye with a bow, and the warnings."""
        self.swap(stage, "gem_level_now", lambda name, level, stats: 18)
        self.swap(lookout, "price", lambda *a: {"divine": None, "why_unknown": "made up"})
        facts = {"level": 92, "class": "Deadeye", "weapon": "Bow", "skill": more.get("main_skill"), "usable": ({"Dex": 200}, None), "why_unknown": None, "unusable": [], "worn": {}, "notes": [], "area_known": True, "area_level": 80,
                 "resist": {}, "doubt": {}, "attributes": {a: (None, None) for a in lookout.ATTRIBUTES}, "spirit": None, "checked": True}
        self.swap(lookout, "read", lambda build: facts | more)
        real = lookout.for_him
        self.swap(lookout, "for_him", lambda facts: real(facts) if facts.get("chaos_immune") else True)
        self.swap(lookout, "base_named", lambda *a: None)
        self.swap(lookout, "entries", lambda facts, stage: [(r, n, r.get("class"), None, {"gem_level": 20} if r.get("gem") else {}) for r in lookout.DATA["drops"] if r["slot"] in ("gem", "omen", "essence", "flask") and r["use"] != "money" for n in r.get("names") or r.get("bases") or [r.get("gem")] if n])
        got = lookout.watch(None)
        return {i["base"]: i["why"] for i in got["items"]}, got["warnings"]

    def test_look_for_names_his_own_skill_and_real_recipes(self):
        arrow, other = (self.look(main_skill=name)[0] for name in ("Lightning Arrow", "Tornado Shot"))
        self.assertIn("Lightning Rod", arrow["Uncut Skill Gem"])
        self.assertNotIn("Lightning", other["Uncut Skill Gem"] + other["Uncut Spirit Gem"])
        self.assertIn("Tornado Shot can use level 18 now", other["Uncut Skill Gem"])
        titles = {r["title"] for r in lookout.recipes().values()}
        for name, why in arrow.items():
            used = re.search(r"Used in: (.*)\.", why)
            self.assertTrue(set(used[1].split("; ")) <= titles if used else "recipe" not in why, (name, why))
        self.assertIn("Used in: ", arrow["Greater Essence of the Body"])
        for name, why in arrow.items():
            self.assertEqual("first removes a random line" in why, name in ("Perfect Essence of Battle", "Essence of Hysteria"), name)

    def test_life_is_nothing_for_who_is_immune_to_chaos(self):
        allowed = ("With Chaos Inoculation, Life does nothing for you. Energy shield is what keeps you alive.", "More recovery helps on the mana flask. A life flask can't help you, because your Life is always 1.")
        for immune in (True, False):
            found, said = self.look(main_skill="Lightning Arrow", chaos_immune=immune)
            self.assertEqual("Ultimate Life Flask" in found, not immune)
            self.assertIn("Ultimate Mana Flask", found)
            self.assertEqual(allowed[0] in said, immune)
            self.assertEqual("Used in: " in " ".join(found.values()), not immune)              # the recipes are built around Life
            texts = [*found.values(), *said, *lookout.watch(None)["tips"]]
            for slot in lookout.DATA["slots"]:
                got = lookout.judge(slot, None)
                self.assertFalse(immune and got["links"], slot)
                texts += [*got["quick"], *got["keep_base"], *got["traps"], *got["warnings"], *(t for r in got["results"] for t in r["when"])]
            about_life = [t for t in texts if re.search(r"\blife\b", t, re.I) and t not in allowed]
            self.assertEqual(about_life == [], immune, about_life[:3])

    def test_life_texts_have_a_twin(self):
        """Every general text about Life has its words for Chaos Inoculation, and none is left over."""
        other, slots = lookout.DATA["other_build"], lookout.DATA["slots"]
        shown = [*other["tips"], *other["quick"], *sum(other["results"], []), *(t for s in other["check"] for k in ("quick", "closer", "compare", "vendor", "traps") for t in slots[s][k])]
        self.assertEqual({t for t in shown if re.search(r"\blife\b", t, re.I)}, set(lookout.DATA["immune"]))

    def test_the_recipes_page_says_it(self):
        self.assertIn("(b.notes||[]).filter(t=>/Chaos Inoculation/.test(t))", PAGE)
        self.assertEqual(sum("Chaos Inoculation" in t for t in recipes.NOTES), 1)


class Whole(Case):
    def whole(self):
        for name in ("Classes", "Modules", "Data/Bases", "TreeData", "runtime"):
            (live.ENGINE / name).mkdir(parents=True, exist_ok=True)
        for name in ("Launch.lua", "lua51.dll", "Data/Gems.lua", "Modules/Main.lua", "TreeData/tree.json"):
            (live.ENGINE / name).write_text("made up")
        (live.ENGINE / "manifest.xml").write_text('<PoBVersion>\n<File name="Modules/Main.lua" part="program" sha1="1" />\n<File part="tree" name="TreeData/tree.json" sha1="1" />\n<File name="only its window.dll" part="runtime" sha1="1" />\n</PoBVersion>')
        self.assertTrue(live.engine_ready())

    def test_one_missing_file_is_noticed(self):
        self.whole()
        for name in ("Modules/Main.lua", "TreeData/tree.json", "manifest.xml", "lua51.dll"):
            with self.subTest(name):
                kept = (live.ENGINE / name).read_bytes()
                (live.ENGINE / name).unlink()
                self.assertFalse(live.engine_ready())
                (live.ENGINE / name).write_bytes(kept)
                self.assertTrue(live.engine_ready())

    def test_a_file_of_zeros_is_noticed(self):
        """After a power failure files can keep their size and hold only zeros."""
        self.whole()
        for name in ("Modules/Main.lua", "Launch.lua", "TreeData/tree.json", "manifest.xml"):
            for damaged in (bytes(7), b""):
                with self.subTest(name, size=len(damaged)):
                    file = live.ENGINE / name
                    kept, made = file.read_bytes(), file.stat().st_mtime_ns
                    file.write_bytes(damaged)
                    os.utime(file, ns=(made + 10**9, made + 10**9))
                    self.assertFalse(live.engine_ready())
                    file.write_bytes(kept)
                    os.utime(file, ns=(made + 2 * 10**9, made + 2 * 10**9))
                    self.assertTrue(live.engine_ready())
        (live.ENGINE / "Modules/Main.lua").unlink()
        self.assertFalse(live.engine_ready())                       # the list is still the whole one


if __name__ == "__main__":
    unittest.main()
