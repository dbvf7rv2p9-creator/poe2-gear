"""The highest gem level a character can use, by his level and by his attributes: one answer on Home, Tracker, Planner and Skills, from the gem's own data.
The engine files here are made up."""
from types import SimpleNamespace

from common import Case, POB, TEMP, app, build, live
import gearplan
import gems
import lookout
import progress
import stage

STEPS = (0, 3, 6, 10, 14, 18, 22, 26, 31, 36, 41, 46, 52, 58, 64, 66, 72, 78, 84, 90)
ROUNDS, SKILL = "Made-up Rounds", "Made-up Rounds"


def effect(key, name, asks):
    """An effect as the engine writes it. asks: {gem level: character level}."""
    return f'skills["{key}"] = {{\n\tname = "{name}",\n\tlevels = {{\n' + "".join(f"\t\t[{n}] = {{ levelRequirement = {need}, cost = {{ Mana = 1, }}, }},\n" for n, need in asks.items()) + "\t},\n}\n"


def gem(key, name, own, second=None, kind="Attack", most=20, **needs):
    extra = f'\t\tadditionalGrantedEffectId1 = "{second}",\n' if second else ""
    return (f'\t["Metadata/{key}"] = {{\n\t\tname = "{name}",\n\t\tgrantedEffectId = "{own}",\n{extra}\t\ttags = {{\n\t\t\tattack = true,\n\t\t}},\n\t\tgemType = "{kind}",\n'
            + "".join(f"\t\treq{a} = {needs.get(a, 0)},\n" for a in ("Str", "Dex", "Int")) + f"\t\tTier = 1,\n\t\tnaturalMaxLevel = {most},\n\t}},\n")


ladder = lambda needs=STEPS: dict(enumerate(needs, 1))
free = dict.fromkeys(range(1, 41), 0)
SKILLS = (effect("ShotPlayer", ROUNDS, free) + effect("AmmoPlayer", "Load " + ROUNDS, ladder() | dict.fromkeys(range(21, 41), 90))      # the shot stands first and has the gem's name
          + effect("PlainPlayer", "Made-up Strike", ladder()) + effect("OtherNamePlayer", "Made-up Helper Minion", ladder())
          + effect("SupportTwin", "Made-up Twin", {1: 0}) + effect("TwinPlayer", "Made-up Twin", ladder())
          + effect("FirstPlayer", "Made-up Double", ladder()) + effect("SecondPlayer", "Made-up Double", ladder(range(1, 21)))
          + effect("FixedPlayer", "Made-up Gift", free) + effect("SpectrePlayer", "Spectre: {0} ", ladder()) + effect("LonePlayer", "Made-up Effect", ladder()))
GEMS = ("return {\n" + gem("Rounds", ROUNDS, "AmmoPlayer", "ShotPlayer", Str=50, Dex=50) + gem("Strike", "Made-up Strike", "PlainPlayer", Str=100) + gem("Helper", "Made-up Helper", "OtherNamePlayer")
        + gem("TwinSupport", "Made-up Twin", "SupportTwin", kind="Support", most=1) + gem("Twin", "Made-up Twin", "TwinPlayer")
        + gem("First", "Made-up Double", "FirstPlayer") + gem("Second", "Made-up Double", "SecondPlayer")
        + gem("Fixed", "Made-up Gift", "FixedPlayer", most=1) + gem("Spectre", "Spectre: {0}", "SpectrePlayer") + "}\n")


class GemLevels(Case):
    def setUp(self):
        super().setUp()
        self.fake_engine()
        (live.ENGINE / "Data/Skills").mkdir(parents=True)
        (live.ENGINE / "Data/Skills/act_str.lua").write_text(SKILLS, encoding="utf-8")
        (live.ENGINE / "Data/Gems.lua").write_text(GEMS, encoding="utf-8")
        app.forget()
        self.addCleanup(app.forget)

    def test_the_gem_counts_and_not_its_shot(self):
        for level, highest in ((1, 1), (3, 2), (45, 11), (46, 12), (48, 12), (89, 19), (90, 20), (100, 20)):
            with self.subTest(level=level):
                self.assertEqual(stage.usable_gem_level(ROUNDS, level), highest)
                self.assertEqual(stage.usable_gem_level("Made-up Strike", level), highest)

    def test_an_effect_with_another_name(self):
        self.assertEqual(stage.usable_gem_level("Made-up Helper", 48), 12)
        self.assertEqual(stage.usable_gem_level("Spectre: Made-up Monster", 48), 12)

    def test_a_support_with_the_same_name(self):
        self.assertEqual(stage.usable_gem_level("Made-up Twin", 48), 12)

    def test_nothing_is_guessed(self):
        """Two gems with one name and other levels, a gem with one fixed level, an effect that is no gem, an unknown name, no name."""
        for name in ("Made-up Double", "Made-up Gift", "Made-up Effect", "Load " + ROUNDS, "Unheard-of Gem", "", None):
            with self.subTest(name=name):
                self.assertIsNone(stage.usable_gem_level(name, 48))

    def summary(self, level=12, **stats):
        return {"level": 48, "class": "Mercenary", "ascendancy": None, "main_skill": SKILL, "main_kind": "attack", "warnings": [], "gear": [], "config": {},
                "stats": {"AverageDamage": 50, "TotalDPS": 40, "Str": 40, "Dex": 200, "Int": 7} | stats, "skills": [{"main": True, "enabled": True, "gems": [{"name": ROUNDS, "level": level, "support": False}]}]}

    def test_a_level_that_is_too_high_is_a_problem(self):
        self.assertEqual(stage.too_high(self.summary(12))[0], [])
        self.assertEqual(stage.too_high(self.summary(20))[0], [(ROUNDS, 20, 12)])

    def test_attributes_count_for_today(self):
        now = lambda **stats: stage.gem_level_now(ROUNDS, 48, stats)
        self.assertEqual(stage.gem_needs(ROUNDS, 12), {"Strength": 46, "Dexterity": 46})
        for want, have in ((12, {"Str": 200, "Dex": 200}), (12, {"Str": 46, "Dex": 46}), (11, {"Str": 45, "Dex": 46}), (4, {"Str": 40, "Dex": 15}), (4, {"Str": 200, "Dex": 13}), (3, {"Str": 200, "Dex": 12}), (2, {"Str": 0, "Dex": 0})):
            with self.subTest(have=have):
                self.assertEqual(now(**have), want)
                self.assertEqual(stage.gem_lacks(ROUNDS, want, have), {})
                if want < 12:
                    self.assertTrue(stage.gem_lacks(ROUNDS, want + 1, have))
        self.assertEqual(stage.gem_level_now(ROUNDS, 13, {"Str": 200, "Dex": 200}), 4)       # here his character level is the limit
        self.assertEqual(stage.in_words(stage.gem_lacks(ROUNDS, 12, {"Str": 40, "Dex": 15})), "46 Strength (you have 40) and 46 Dexterity (you have 15)")

    def test_unknown_attributes_are_not_guessed(self):
        for stats in ({}, None, {"Str": 200}, {"Dex": 5}):
            with self.subTest(stats=stats):
                self.assertIsNone(stage.gem_level_now(ROUNDS, 48, stats))
        self.assertEqual(stage.gem_level_now("Made-up Strike", 48, {"Str": 200}), 12)        # this gem asks for no Dexterity
        for name in ("Made-up Double", "Made-up Gift", "Unheard-of Gem", None):
            self.assertIsNone(stage.gem_level_now(name, 48, {"Str": 200, "Dex": 200, "Int": 200}))
        need = self.row(1, Dex=None)["need"]
        self.assertEqual((need["value"], need["means"]), (12, "the highest your character level allows. Level 12 also needs 46 Strength (you have 40)"))

    def test_passives_that_change_what_gems_ask_for(self):
        poor = {"Str": 40, "Dex": 15, "Int": 60}
        self.assertEqual(stage.gem_level_now(ROUNDS, 48, poor | {"GemNeedsTimes": 0}), 12)
        self.assertEqual(stage.gem_level_now(ROUNDS, 48, poor | {"GemNeedsTimes": .9}), 5)
        self.assertEqual(stage.gem_level_now(ROUNDS, 48, poor | {"GemNeedsHighest": 1}), 12)
        self.assertEqual(stage.gem_level_now(ROUNDS, 48, poor | {"GemNeedsMelee": 1}), 4)    # it is no melee skill

    def row(self, gem_level=1, **stats):
        file = TEMP / "home/crossbow.xml"
        file.write_text(build(level="48", kind="Mercenary"), encoding="utf-8")
        self.addCleanup(file.unlink, missing_ok=True)
        self.swap(stage, "measure", lambda *a, **k: self.summary(gem_level, **stats))
        self.swap(stage, "confirm", lambda *a: None)
        self.report = progress.report(str(file))
        return next(r for r in self.report["rows"] if r["id"] == "gem_level")

    def test_home_and_tracker(self):
        row = self.row(Str=60)
        need = row["need"]
        self.assertEqual((row["status"], row["held"]), ("behind", False))
        self.assertEqual((need["value"], need["means"]), (12, "the highest your character level allows"))
        lacks = "46 Strength (you have 40) and 46 Dexterity (you have 15)"
        row = self.row(Str=40, Dex=15)
        self.assertEqual((row["need"]["value"], row["status"], row["held"]), (4, "behind", False))
        self.assertEqual(row["need"]["means"], f"the highest you can use now. Next aim: level 12, which your character level allows. It needs {lacks}")
        self.assertIn("you can use 4 now", row["sentence"])

    def test_nothing_higher_today_is_not_done(self):
        lacks = "46 Strength (you have 40) and 46 Dexterity (you have 15)"
        row = self.row(4, Str=40, Dex=15)
        self.assertEqual((row["need"]["value"], row["status"], row["held"]), (4, None, True))
        self.assertEqual(row["need"]["means"], f"the highest you can use now. Your attributes hold you back: level 12 needs {lacks}")
        self.assertIn("Your attributes hold back your gem level.", self.report["summary"]["text"])
        self.assertNotIn("gem_level", self.report["summary"]["fine"])
        self.assertFalse(self.row(12, Str=60)["held"])

    def test_a_gem_above_what_he_can_use_keeps_its_warning(self):
        lacks = "46 Strength (you have 40) and 46 Dexterity (you have 15)"
        row = self.row(8, Str=40, Dex=15)
        self.assertEqual((row["need"]["value"], row["held"], row["need"]["means"]), (12, False, f"the highest your character level allows. Level 12 also needs {lacks}"))
        self.assertEqual(self.levels(8, "now", Str=40, Dex=15), [(12, None)])
        self.assertEqual(self.plan(8, "now", Str=40, Dex=15)["level_aim"], 12)

    def me(self, gem_level, stats):
        group = {"at": 1, "skill": ROUNDS, "active": [{"name": ROUNDS, "level": gem_level, "quality": 0, "corrupted": False}], "supports": [], "granted": False, "corrupted": False}
        return {"level": 48, "groups": [group], "main": group, "spare": [], "stats": stats}

    def levels(self, gem_level, when, **stats):
        self.ideas = gems.level_ideas(self.me(gem_level, stats), when, 58, {"skills": {ROUNDS}, "guide": False})
        return [(i["level"], i.get("from_level")) for i in self.ideas if not i["have"]]

    def plan(self, gem_level, when, **stats):
        mine = {"name": ROUNDS, "level": gem_level, "support": False}
        b = SimpleNamespace(skills=[{"gems": [mine]}], gem=lambda name: mine, group=lambda name: None, stats=stats, measured=bool(stats))
        return gearplan.gem_plan(b, when, 48, None, False)[0][0]

    def test_skills_offers_the_step_for_today(self):
        self.assertEqual(self.levels(1, "now", Str=40, Dex=15), [(4, None), (12, None)])
        today, later = self.ideas
        self.assertEqual((today["parts"], today["change"]["level"], today["alone"]["level"]), ([("Uncut Skill Gem (Level 4)", 1)], 4, 4))
        self.assertIn("Uncut Skill Gem (Level 4)", today["where"])
        self.assertIn("the highest level your attributes allow today", today["why"])
        self.assertIn("today you can use level 4 at most", later["why"])
        self.assertEqual((today.get("today"), later["today"]), (None, f"level/{ROUNDS} level 4/{ROUNDS}"))
        self.assertEqual(self.levels(4, "now", Str=40, Dex=15), [(12, None)])
        self.assertIn("Your attributes hold you back", self.ideas[-1]["why"])
        self.assertEqual(self.levels(1, "next", Str=40, Dex=15), [(4, None), (12, None), (14, 58)])
        self.assertEqual([i.get("today") for i in self.ideas], [None] * 3)                   # the order of later aims stays as it is
        self.assertEqual(self.levels(1, "endgame", Str=40, Dex=15), [(4, None), (12, None), (20, 90)])
        for stats in ({}, {"Str": 46, "Dex": 46}):
            self.assertEqual(self.levels(1, "now", **stats), [(12, None)])

    def test_the_step_for_today_is_not_hidden(self):
        item = lambda name, group, score, today=None: {"id": name, "name": name, "for": "x", "kind": "level", "group": group, "when": None, "need": False, "_score": score, "_slot": 0, "_today": today}
        items = [item(f"later {n}", "save up for", 50 - n, f"step {n}") for n in range(6)] + [item(f"step {n}", gems.PRICELESS, 9 - n) for n in range(6)] + [item(f"other {n}", "save up for", 20 - n) for n in range(4)]
        shown, more = [[i["id"] for i in part] for part in gems.ranked(items)[:2]]
        self.assertEqual((len(shown), len(shown) + len(more), len({*shown, *more})), (gems.SHOWN, 16, 16))
        self.assertEqual([i for i in shown if i.startswith("later") and i.replace("later", "step") not in shown], [])
        self.assertTrue({f"step {n}" for n in range(6)} <= {*shown})
        plain = [i | {"_today": None} for i in items]
        self.assertEqual([i["id"] for i in gems.ranked(plain)[0]], [f"step {n}" for n in range(6)] + ["later 0", "later 1"])

    def test_what_he_can_use_today_stands_first(self):
        """This version has no prices, so every step for today is one without a known price."""
        item = lambda name, group, score, today=None: {"id": name, "name": name, "for": "x", "kind": "level", "group": group, "when": None, "need": False, "_score": score, "_slot": 0, "_today": today}
        shown = gems.ranked([item("level 12", "save up for", 50, "level 4"), item("level 4", gems.PRICELESS, 1), item("cheap", "do now", 1), item("bad", "not worth it", 90)])[0]
        self.assertEqual([(i["rank"], i["id"]) for i in shown], [(1, "cheap"), (2, "level 4"), (3, "level 12"), (None, "bad")])
        page = (POB / "app.html").read_text(encoding="utf-8")
        self.assertLess(page.index('["price not known","'), page.index('["save up for","'))

    def test_a_new_skill_is_one_for_today(self):
        me = self.me(1, {"Str": 40, "Dex": 15}) | {"groups": [], "main": None}
        wanted = {ROUNDS: {"links": (), "inside": ("Made-up Strike",)}}
        level = lambda when: [(i["level"], i["parts"], i["change"]["inside"]) for i in gems.skill_ideas(me, wanted, "early", when)]
        self.assertEqual(level("now"), [(4, [("Uncut Skill Gem (Level 4)", 1)] * 2, [("Made-up Strike", 4)])])
        self.assertEqual(level("next"), [(12, [("Uncut Skill Gem (Level 12)", 1)] * 2, [("Made-up Strike", 12)])])

    def test_planner(self):
        now = self.plan(1, "now", Str=40, Dex=15)
        self.assertEqual((now["level_aim"], now["level"], now["missing"], now["held"], now["level_from"]["name"]), (4, 10, [], False, "Uncut Skill Gem (Level 4)"))
        self.assertEqual(now["next_aim"], {"level": 12, "text": "Next aim: level 12. It needs 46 Strength (you have 40) and 46 Dexterity (you have 15)."})
        held = self.plan(4, "now", Str=40, Dex=15)
        self.assertEqual((held["level_aim"], held["held"], held["level_from"]), (4, True, None))
        self.assertIn("Your attributes hold you back", held["next_aim"]["text"])
        for when in ("next", "endgame"):
            aim = self.plan(1, when, Str=40, Dex=15)
            self.assertEqual((aim["level_aim"], len(aim["missing"]), aim["next_aim"]), (12, 2, None))
        self.assertEqual(self.plan(1, "now")["level_aim"], 12)                               # nothing is measured yet
        self.assertEqual(self.plan(1, "now", Str=46, Dex=46)["next_aim"], None)

    def test_look_for(self):
        self.swap(stage, "skill_gem", lambda name: stage.skill_gems()[ROUNDS])
        self.assertIn("can use gem level 4 now", lookout.gem_text({"level": 48, "stats": {"Str": 40, "Dex": 15}}))
        for stats in ({"Str": 46, "Dex": 46}, {}):
            self.assertIn("can use gem level 12. Look", lookout.gem_text({"level": 48, "stats": stats}))

    def test_skills_and_planner_say_the_same(self):
        group = {"at": 1, "skill": ROUNDS, "active": [{"name": ROUNDS, "level": 1, "quality": 0, "corrupted": False}], "supports": [], "granted": False, "corrupted": False}
        me = {"level": 48, "groups": [group], "main": group, "spare": [], "stats": {"Str": 200, "Dex": 200}}
        ideas = {when: [(i["level"], i.get("from_level")) for i in gems.level_ideas(me, when, 58, {"skills": {ROUNDS}, "guide": False})] for when in ("now", "next", "endgame")}
        self.assertEqual(ideas, {"now": [(12, None)], "next": [(12, None), (14, 58)], "endgame": [(12, None), (20, 90)]})
        mine = {"name": ROUNDS, "level": 1, "support": False}
        b = SimpleNamespace(skills=[{"gems": [mine]}, {"gems": [{"name": "Made-up Gift", "level": 1, "support": False}]}], gem=lambda name: mine if name == ROUNDS else None, group=lambda name: None, stats={"Str": 200, "Dex": 200}, measured=True)
        rounds, gift = gearplan.gem_plan(b, "now", 48, None, False)[0]
        self.assertEqual((rounds["level_aim"], rounds["level"], rounds["attributes"], rounds["missing"]), (12, 46, {"Strength": 46, "Dexterity": 46}, []))
        self.assertEqual((gift["level_aim"], gift["level_from"], gift["cost"]["divine"], gift["missing"]), (None, None, None, []))
