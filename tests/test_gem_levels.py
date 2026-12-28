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

    bad = {}                                                                                 # what corruption did to the gem

    def summary(self, level=12, **stats):
        return {"level": 48, "class": "Mercenary", "ascendancy": None, "main_skill": SKILL, "main_kind": "attack", "warnings": [], "gear": [], "config": {},
                "stats": {"AverageDamage": 50, "TotalDPS": 40, "Str": 40, "Dex": 200, "Int": 7} | stats, "skills": [{"main": True, "enabled": True, "gems": [{"name": ROUNDS, "level": level, "support": False} | self.bad]}]}

    def test_nothing_is_bought_for_what_he_cannot_use(self):
        """An amulet he can't wear gives the attributes that his weapon and his main skill need. The plain numbers of the build hide that."""
        facts = self.summary(12, Str=60, Dex=60)
        facts["gear"] = [{"slot": "Weapon 1", "name": "Made-up Bow", "base": "Made-up Bow", "required_level": 1}, {"slot": "Weapon 2", "name": "Made-up Quiver", "base": "Made-up Quiver", "required_level": 1}]
        self.swap(gems, "weapon_bases", lambda: {"Made-up Bow": {}})
        self.assertEqual(gems.first_fixes(facts)[0], [])
        self.assertEqual(gems.not_usable(facts, facts["stats"], [{"slot": "Weapon 1"}, {"slot": "Gems"}], ROUNDS), [])
        found = gems.not_usable(facts, {"Str": 11, "Dex": 60, "Int": 7}, [{"slot": "Weapon 1", "off": True, "stops": True}, {"slot": "Weapon 2", "off": True}], ROUNDS)
        self.assertEqual(len(found), 2)
        self.assertIn("can't use your Made-up Bow yet", found[0])
        self.assertIn("11 Strength", found[0])
        self.assertIn("level 12 needs 46 Strength (you have 11)", found[1])
        self.assertEqual(gems.not_usable(facts, {}, None, ROUNDS), [])                        # not known: the notes say so already

    def test_damage_is_not_for_now_while_the_main_skill_waits(self):
        facts = self.summary(12, Str=60, Dex=60)
        row = {"slot": "Gems", "level": 0, "needs": {"str": 46, "dex": 46, "int": 0}, "has": {"str": 60, "dex": 60, "int": 7}}
        self.assertEqual(gearplan.held_back(facts | {"worn": [row]}), [])
        self.assertEqual(gearplan.held_back(facts | {"worn": []}), [])                        # not known
        less = row | {"has": {"str": 60, "dex": 15, "int": 7}}
        amulet = {"slot": "Amulet", "level": 52, "needs": {"str": 0, "dex": 0, "int": 0}, "has": {"str": 0, "dex": 0, "int": 0}, "off": True}
        found = gearplan.held_back(facts | {"worn": [amulet, less]})
        self.assertIn("level 12 needs 46 Dexterity (you have 15)", found[0])

    def test_the_list_refuses_damage_that_does_nothing_yet(self):
        """List.add() itself: 46 Strength are needed. One more point, paid, is no reason to buy damage."""
        def state(strength):
            has = {"str": strength, "dex": 60, "int": 7}
            worn = [{"slot": "Amulet", "level": 52, "needs": {"str": 0, "dex": 0, "int": 0}, "has": has, "off": True}, {"slot": "Gems", "level": 0, "needs": {"str": 46, "dex": 46, "int": 0}, "has": has}]
            facts = self.summary(12, Str=60, Dex=60) | {"worn": worn}
            return SimpleNamespace(facts=facts, stats=facts["stats"])
        self.swap(gearplan, "State", lambda path: state(path))
        self.swap(gearplan, "broken", lambda old, new: [])
        self.swap(gearplan, "effects", lambda *a: [])
        self.swap(gearplan, "bill", lambda buy: {"exalted": 5, "divine": 0, "text": "5 Exalted", "why_unknown": None})
        for damage, plus, buy, after, stays in ((100, 100, {"x": 1}, 11, False), (100, 100, {"x": 1}, 12, False), (100, 100, {"x": 1}, 46, True), (100, 100, {}, 12, True), (20, 80, {"x": 1}, 12, True)):
            with self.subTest(damage=damage, buy=buy, after=after):
                self.swap(gearplan, "balance", lambda *a: {"gains": [], "small": [], "losses": [], "plus": plus, "minus": 0, "damage": damage, "order": plus})
                plan = object.__new__(gearplan.List)
                plan.b, plan.start, plan.useless = None, state(11), set()
                plan.clear()
                self.assertEqual(plan.add("a", "item", "Made-up step", after, buy=buy, slot="Weapon 1"), stays)
                said = gearplan.kept_because(plan, "Weapon 1")
                self.assertFalse(plan.add("b", "passive", "Made-up passive", after, buy={}) if after < 46 and damage == 100 else False)       # as on Passive tree
                self.assertEqual("until this is fixed" in said, after < 46)                # never "nothing beats it" while damage did not count
                self.assertEqual("Nothing we tried" in said, after == 46)
                self.assertEqual("A better one is possible" in said, not stays)
                self.assertEqual("Nothing we tried" in gearplan.kept_because(plan, "Boots"), after == 46)
                self.assertEqual([s["title"] for s in plan.left_out if s["title"] == "Made-up step"], [] if stays else ["Made-up step"])

    def test_another_copy_of_the_main_gem_stops_nothing(self):
        for extra, stops in (({"enabled": True}, False), ({"enabled": True, "main": True}, True)):
            facts = self.summary(12, Str=60, Dex=60, ReqStr=70)
            copy = {"main": False, "gems": [{"name": ROUNDS, "level": 19, "support": False}]} | extra
            facts["skills"] = [copy, *facts["skills"]] if stops else [*facts["skills"], copy]
            facts["warnings"] = [f"You do not meet the Strength requirement of {ROUNDS}"]
            with self.subTest(extra):
                whole, other = gems.first_fixes(facts)
                self.assertEqual(bool(whole), stops)
                self.assertNotIn(ROUNDS, other)
                self.assertEqual(bool(gems.not_usable(facts, {"Str": 60, "Dex": 60, "Int": 7}, [], ROUNDS)), stops)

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

    worn = None

    def check(self, has, *off, rules=None):
        """An answer of the engine's worn_check: the slots in off hold what he cannot use, has is what is left without it."""
        return [{"slot": s, "level": 0, "needs": {}, "has": {}, "off": s in off} for s in ("Ring 1", "Ring 2", "Belt")] + [{"slot": "Gems", "level": 0, "has": {a.lower(): has.get(a) for a in ("Str", "Dex", "Int")}} | ({"rules": rules} if rules else {})]

    def ring(self, slot="Ring 1", level=52, **more):
        return {"slot": slot, "name": f"Made-up {slot}", "base": "Made-up Ring", "mods": ["+25 to Dexterity"], "required_level": level} | more

    def test_items_he_cannot_use_give_nothing(self):
        stats, clean = {"Str": 40, "Dex": 40, "Int": 7, "Life": 9, "GemNeedsTimes": .5}, {"Str": 40, "Dex": 15, "Int": 7}
        facts = {"level": 48, "stats": stats, "gear": [self.ring(), self.ring("Ring 2", 20)]}
        got, why = stage.usable_stats(facts, self.check(clean, "Ring 1"))
        self.assertEqual((got, why), (clean | {"Life": 9}, None))                            # what the ring says about gems is gone too
        self.assertEqual(stage.gem_level_now(ROUNDS, 48, got), 4)
        got, _ = stage.usable_stats(facts, self.check({"Str": 5, "Dex": 0, "Int": 0}, "Ring 1", "Ring 2", "Belt", rules={"GemNeedsTimes": .9}))
        self.assertEqual((got["Str"], got["Dex"], got["GemNeedsTimes"]), (5, 0, .9))
        self.assertIs(stage.usable_stats(facts | {"gear": [self.ring(level=48)]}, self.check(stats))[0], stats)      # all can be used: the same numbers as before

    def test_an_item_outside_the_usual_slots(self):
        """An unusable weapon in the second set, or a jewel: the engine tells of it only in the row of the gems."""
        facts, worn = {"level": 48, "stats": {"Str": 40, "Dex": 40, "Int": 7}, "gear": []}, self.check({"Str": 40, "Dex": 15, "Int": 7})
        self.assertEqual(stage.gem_level_now(ROUNDS, 48, stage.usable_stats(facts, worn)[0]), 10)
        next(w for w in worn if w["slot"] == "Gems")["more"] = True
        self.assertEqual(stage.gem_level_now(ROUNDS, 48, stage.usable_stats(facts, worn)[0]), 4)
        host = (POB / "host.lua").read_text(encoding="utf-8")
        self.assertIn("for name, slot in pairs(tab.slots) do", host[host.index("local function judged()"):host.index("function cmd.worn_check(a)")])

    def test_a_build_that_could_not_be_read(self):
        for facts in ({}, {"level": 48}, {"level": 48, "stats": {}}):
            stats, why = stage.usable_stats(facts, None)
            self.assertEqual(stats, {})
            self.assertIn("could not be read", why)

    def test_what_is_not_known_names_the_item(self):
        facts, ring = {"level": 48, "stats": {"Str": 40, "Dex": 40, "Int": 7}, "gear": [self.ring()]}, "First fix what you cannot use: Made-up Ring 1."
        for worn in (self.check(facts["stats"]), None, []):                                  # the engine still counts it, or did not answer
            stats, why = stage.usable_stats(facts, worn)
            self.assertEqual((stats, why), ({}, f"It is not known which gem level you can use now. {ring}"))
        self.assertIn("could not be checked", stage.usable_stats(facts | {"gear": []}, None)[1])
        charm = facts | {"gear": [self.ring("Charm 1", mods=["Used when you become Frozen"])]}
        self.assertIsNone(stage.usable_stats(charm, self.check(facts["stats"]))[1])          # it changes no attribute

    def test_the_answer_of_the_engine_is_kept(self):
        summary = {"level": 48, "stats": {"Str": 40, "Dex": 40, "Int": 7}, "gear": []}
        with self.assertRaises(stage.Pending):
            stage.wearing("<a/>", summary, wait=False)
        calls = self.fake_engine({"worn": self.check({"Str": 40, "Dex": 15, "Int": 7}, "Ring 1")})
        for _ in range(2):
            self.assertEqual(stage.wearing("<a/>", summary)[0]["Dex"], 15)
        self.assertEqual(calls, ["worn_check"])
        self.fake_engine({"other": 1})
        for _ in range(2):
            self.assertIsNotNone(stage.wearing("<b/>", summary)[1])

    def test_every_page_with_an_item_he_cannot_use(self):
        raw, clean = {"Str": 40, "Dex": 40, "Int": 7}, {"Str": 40, "Dex": 15, "Int": 7}
        self.worn = self.check(clean, "Ring 1")
        row = self.row(**raw)
        self.assertEqual(row["need"]["value"], 4)
        self.assertIn("46 Dexterity (you have 15)", row["need"]["means"])
        self.assertEqual(self.plan(1, "now", usable=clean, **raw)["level_aim"], 4)
        self.assertIn("gem level 4", self.look(48, clean, None))
        self.worn, why = [], "It is not known which gem level you can use now. Your items could not be checked. Try again in a moment."
        row = self.row(**raw)
        self.assertEqual((row["need"]["value"], row["need"]["why_unknown"], row["status"]), (None, why, None))
        self.worn = None
        for level in (1, 4, 12):
            aim = self.plan(level, "now", usable={}, unsure=why, **raw)
            self.assertEqual((aim["level_aim"], aim["unsure"], aim["level_from"], aim["next_aim"], aim["held"], aim["missing"]), (None, why, None, None, False, []))
            self.assertIsNone(self.plan(level, "next", usable={}, unsure=why, **raw)["unsure"])
        self.assertEqual(self.look(48, {}, why), why)
        me = self.me(1, {}) | {"unsure": why}
        self.assertEqual([[i["level"] for i in gems.level_ideas(me, when, 58, {"skills": {ROUNDS}, "guide": False})] for when in ("now", "next")], [[], [14]])
        self.assertEqual(gems.skill_ideas(me | {"groups": []}, {ROUNDS: {"links": (), "inside": ()}}, "early", "now"), [])

    def look(self, level, stats, why):
        self.swap(stage, "skill_gem", lambda name: stage.skill_gems()[ROUNDS])
        return lookout.gem_text({"level": level, "main_skill": ROUNDS, "usable": (stats, why)})

    def row(self, gem_level=1, **stats):
        file = TEMP / "home/crossbow.xml"
        file.write_text(build(level="48", kind="Mercenary"), encoding="utf-8")
        self.addCleanup(file.unlink, missing_ok=True)
        self.swap(stage, "measure", lambda *a, **k: self.summary(gem_level, **stats))
        self.swap(stage, "confirm", lambda *a: None)
        self.swap(stage, "wearing", lambda text, summary, wait=True: stage.usable_stats(summary, self.check(summary["stats"]) if self.worn is None else self.worn))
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

    def plan(self, gem_level, when, usable=None, unsure=None, **stats):
        mine = {"name": ROUNDS, "level": gem_level, "support": False} | self.bad
        b = SimpleNamespace(skills=[{"gems": [mine]}], gem=lambda name: mine, group=lambda name: None, stats=stats, usable=stats if usable is None else usable, unsure=unsure, measured=bool(stats))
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

    def test_a_corrupted_gem_cannot_be_raised(self):
        """Skills leaves it out. Tracker, Home and Planner name no higher level either, and say why."""
        gem_, why = {"name": ROUNDS, "level": 3, "support": False, "corrupted": True}, "This gem is corrupted, so its level can't be raised."
        self.bad = {"corrupted": True}
        for stats in ({"Str": 200, "Dex": 200}, {"Str": 40, "Dex": 15}):
            row = self.row(3, **stats)
            self.assertEqual((row["need"]["value"], row["need"]["why_unknown"], row["status"], row["compared"], row["held"], row["corrupted"]), (None, why, None, None, False, True))
            self.assertEqual(row["sentence"], f"Main skill gem level: 3. {why}")
            self.assertNotIn("gem level", self.report["summary"]["text"])
            for when in ("now", "next", "endgame"):
                aim = self.plan(3, when, **stats)
                self.assertEqual((aim["level_now"], aim["level_aim"], aim["next_aim"], aim["level_from"], aim["stand_in"], aim["held"], aim["corrupted"]), (3, 3, None, None, None, False, why))
        self.worn = []                                                                       # what he wears could not be checked, and that no longer matters
        self.assertEqual(self.row(3)["need"]["why_unknown"], why)
        self.assertEqual(self.plan(3, "now", usable={}, unsure="Not known.", Str=1)["unsure"], None)
        self.worn, self.bad = None, {}
        self.assertEqual((self.row(3, Dex=200, Str=60)["need"]["value"], self.plan(3, "now", Str=60, Dex=200)["corrupted"]), (12, None))
        two = SimpleNamespace(skills=[{"gems": [gem_]}, {"gems": [{"name": ROUNDS, "level": 2}]}])
        self.assertEqual(gearplan.Build.gem(two, ROUNDS)["level"], 2)                        # of two, the one that can be raised
        self.assertEqual((gearplan.Build.gem(two, "Unheard-of Gem"), gearplan.Build.gem(SimpleNamespace(skills=two.skills[:1]), ROUNDS)), (None, gem_))

    def test_a_corrupted_gem_he_cannot_use(self):
        """The file and the engine give the natural level, and that one is what a gem asks for. What a corruption added is on top, so it excuses nothing."""
        self.bad = {"corrupted": True, "corrupt": 1}
        why = "It needs character level 52, and you are level 48."
        row = self.row(13, Str=60)
        self.assertEqual((row["unfit"], row["status"], row["need"]["value"], row["need"]["why_unknown"]), (why, None, None, f"{why} It is corrupted."))
        self.assertEqual(row["sentence"], f"Main skill gem level: 13. {why} It is corrupted.")
        self.assertEqual([f["text"] for f in self.report["fix_first"]], [f"Gem level: character level 48 is too low for your corrupted {ROUNDS} 13 (needs 52)."])
        aim = self.plan(13, "now", Str=60, Dex=200)
        self.assertEqual((aim["missing"], aim["level_aim"], aim["level_from"], aim["next_aim"], aim["stand_in"], aim["cost"]["why_unknown"]), ([why], 13, None, None, None, "This gem is corrupted, so its level can't be raised."))
        self.assertEqual(self.plan(13, "now")["missing"], [why])                             # the level needs no measuring
        row = self.row(12, Str=40)                                                           # his level is enough, his attributes are not
        self.assertEqual(row["unfit"], "It needs 46 Strength (you have 40).")
        self.assertEqual(self.plan(12, "now", Str=40, Dex=200)["missing"], ["You have 40 Strength. Level 12 needs 46."])
        self.assertIsNone(self.row(12, Str=46)["unfit"])
        self.assertEqual(stage.too_high(self.summary(12))[0], [])
        both = self.summary(13)                                                              # a second copy that is switched off changes no word
        both["skills"][0]["gems"][0].pop("corrupted")
        both["skills"].append({"enabled": False, "gems": [{"name": ROUNDS, "level": 13, "corrupted": True}]})
        self.assertNotIn("corrupted", " ".join(stage.judge(both)[1]))
        self.worn = []                                                                       # his attributes are not known: only the level is said
        self.assertEqual(self.row(13, Str=1)["unfit"], why)
        self.worn, self.bad = None, {}
        self.assertIn("planned build", self.row(20, Str=60)["why_unknown"])                  # one that is not corrupted keeps its words
        self.assertIsNone(self.row(20, Str=60)["unfit"])

    def test_the_file_says_that_a_gem_is_corrupted(self):
        file = build().replace('<SkillSet id="1"/></Skills>', f'<SkillSet id="1"><Skill><Gem nameSpec="{ROUNDS}" level="3" corrupted="true" corruptLevel="0"/><Gem nameSpec="Made-up Strike" level="3" corrupted="false"/></Skill></SkillSet></Skills>')
        found = stage.describe({"level": 48, "skills": [{"gems": [{"name": ROUNDS, "level": 3}, {"name": "Made-up Strike", "level": 3}]}], "gear": []}, file, {})
        self.assertEqual([g.get("corrupted") for g in found["skills"][0]["gems"]], [True, None])
        page = (POB / "app.html").read_text(encoding="utf-8")
        self.assertIn('r.corrupted?["Corrupted"]', page)
        self.assertLess(page.index("""r.unfit?["You can't use it yet","bad"]"""), page.index('r.blocked?["Blocked: "'))
        self.assertIn("g.corrupted?div(", page)

    def test_look_for(self):
        self.swap(stage, "skill_gem", lambda name: stage.skill_gems()[ROUNDS])
        self.assertIn("can use gem level 4 now", lookout.gem_text({"level": 48, "main_skill": ROUNDS, "usable": ({"Str": 40, "Dex": 15}, None)}))
        self.assertIn("can use gem level 12. Look", lookout.gem_text({"level": 48, "main_skill": ROUNDS, "usable": ({"Str": 46, "Dex": 46}, None)}))
        for unknown in ({"main_skill": ROUNDS, "usable": ({}, None)}, {"main_skill": None, "usable": ({"Str": 46, "Dex": 46}, None)}):
            self.assertIn("Check first that you have the attributes", lookout.gem_text({"level": 48} | unknown))

    def test_which_uncut_gem_makes_a_skill(self):
        """Skeletons hold Spirit, and still come from an Uncut Skill Gem. Skills and Planner ask the same function."""
        self.swap(gems, "about", lambda n: {"tier": 1, "family": n, "persistent": True, "support": False, "lineage": False})
        for name in ("Skeletal Sniper", "Skeletal Arsonist", "Skeletal Brute", "Skeletal Cleric", "Skeletal Frost Mage", "Skeletal Reaver", "Skeletal Storm Mage", "Tame Beast"):
            self.assertEqual(gems.uncut(name, 9), "Uncut Skill Gem (Level 9)")
        for name in ("Herald of Thunder", "Raging Spirits", "Made-up Aura"):
            self.assertEqual(gems.uncut(name, 9), "Uncut Spirit Gem (Level 9)")
        self.assertIn("gems.uncut_kind(skill)", (POB / "gearplan.py").read_text(encoding="utf-8"))
        self.assertEqual((lookout.uncut_kind("Raging Spirits"), lookout.uncut_kind("Skeletal Sniper")), ("Uncut Spirit Gem", "Uncut Skill Gem"))
        self.assertIn('name == uncut_kind(facts["main_skill"])', (POB / "lookout.py").read_text(encoding="utf-8"))

    def test_a_main_skill_inside_another_gem(self):
        """Fireball in Cast on Critical is the main skill. The group carries the name of the outer gem, and one from an item may have no support."""
        self.swap(gems, "about", lambda n: {"tier": 1, "family": n, "persistent": False, "support": n.startswith("Link"), "lineage": False})
        page = '<PathOfBuilding2><Build level="70"/><Skills activeSkillSet="1"><SkillSet id="1">{}</SkillSet></Skills></PathOfBuilding2>'
        gem = '<Gem nameSpec="{}" level="12" enabled="true"/>'
        path = TEMP / "inside.xml"
        for source in ("", ' source="Item:1:Made-up Wand"'):
            path.write_text(page.format(f'<Skill enabled="true"{source}>{gem.format("Outer")}{gem.format("Inner")}</Skill>'), encoding="utf-8")
            groups = gems.read_build(path)["groups"]
            self.assertEqual([[a["name"] for a in g["active"]] for g in groups], [["Outer", "Inner"]])

    def test_only_the_chosen_skill_inside_a_gem_is_ranked(self):
        """The engine shows one skill of a group. The others and the outer gem would get its numbers."""
        self.swap(gems, "about", lambda n: {"tier": 1, "family": n, "persistent": False, "support": False, "lineage": False})
        self.swap(stage, "usable_gem_level", lambda *a: 16)
        self.swap(stage, "gem_level_now", lambda *a: 16)
        self.swap(gems.rates, "price", lambda n: {"divine": None, "text": ""})
        gem = lambda n: {"name": n, "level": 9, "quality": 0, "corrupted": False}
        def ranked(names, **more):
            group = {"at": 1, "skill": names[0], "active": [gem(n) for n in names], "supports": [], "corrupted": False} | more
            return [i["gem"] for i in gems.level_ideas({"level": 70, "stats": {}, "groups": [group], "main": group, "spare": []}, "now", 70, {"skills": set(), "guide": False})]
        self.assertEqual(ranked(["Alone"]), ["Alone"])
        self.assertEqual(ranked(["Outer", "Inner"]), ["Outer", "Inner"])
        self.assertEqual(ranked(["Outer", "First", "Second"], chosen="Second"), ["Second"])
        self.assertEqual(ranked(["Outer", "First", "Second"]), [])
        self.assertEqual(gems.whose({}, {"skill": "Outer", "active": [gem("Outer"), gem("First"), gem("Second")], "chosen": "Second"}, {"shows": "TotalDPS"}), "Outer's Second")

    def test_what_was_not_measured_is_no_waste(self):
        """Another gem's damage did not change, or it is a curse whose reach the engine does not check. Neither makes a level worthless."""
        self.swap(gems, "about", lambda n: {"curse": n == "Made-up Curse", "mark": n == "Made-up Leap"})
        def unjudged(gem, of, more, active=("Outer", "Inner"), shows="TotalDPS", kind="level", **rest):
            idea = {"kind": kind, "gem": gem, "have": False, "guided": False, "result": {"TotalDPS": 100 + more} | rest}
            return gems.not_judged(idea, {"skill": active[0], "active": [{"name": a} for a in active]}, {"shows": shows, "of": of, "TotalDPS": 100, "Life": 1000})
        self.assertTrue(unjudged("Outer", "Inner", 0))
        self.assertFalse(unjudged("Inner", "Inner", 0))                      # its own damage: 0% is an answer
        self.assertFalse(unjudged("Outer", "Inner", 10))
        self.assertFalse(unjudged("Outer", "Inner", 0, Life=1100))
        self.assertTrue(unjudged("Made-up Curse", None, 2, ("Made-up Curse",), "none"))
        self.assertTrue(unjudged("Made-up Curse", None, 20, ("Made-up Curse",), "none"))
        self.assertFalse(unjudged("Made-up Leap", "Made-up Leap", 10, ("Made-up Leap",)))
        self.assertFalse(unjudged("Outer", "Inner", 0, kind="support"))

        self.assertTrue(unjudged("Alone", "Alone", 0, ("Alone",), kind="quality"))              # quality can add projectiles or area
        self.assertFalse(unjudged("Alone", "Alone", 12, ("Alone",), kind="quality"))

    def test_a_skill_without_a_name(self):
        """Thorns arrive as a skill without a name. Skills leaves it out instead of failing."""
        group = lambda *names: {"enabled": True, "gems": [{"name": n, "level": 5} for n in names]}
        self.swap(app, "measured", lambda *a: (None, {"skills": [group("Made-up Slam") | {"main": True}, group("")], "stats": {}, "main_skill": "Made-up Slam", "main_gem": "Made-up Slam"}))
        self.swap(app, "gem_words", lambda names, support=False: {n: "words" for n in names})
        self.swap(gems, "sockets", lambda path: {})
        self.assertEqual([r["name"] for r in app.skills(SimpleNamespace(path="x"), {})["skills"]], ["Made-up Slam"])

    def test_quality_goes_to_the_copy_he_chose(self):
        group = lambda at, quality: {"at": at, "skill": "Made-up Strike", "active": [{"name": "Made-up Strike", "quality": quality, "level": 9, "corrupted": False}], "supports": [], "corrupted": False}
        first, other = group(1, 20), group(3, 0)
        for main, have in ((first, True), (other, False)):
            idea = gems.quality_ideas({"groups": [first, other], "main": main}, False)[0]
            self.assertEqual((idea["group"], idea["have"]), (main["at"], have))
        self.swap(gems, "about", lambda n: {"tier": 1, "family": n, "persistent": False, "support": False, "lineage": False})
        self.swap(stage, "usable_gem_level", lambda *a: 16)
        self.swap(stage, "gem_level_now", lambda *a: 16)
        self.swap(gems.rates, "price", lambda n: {"divine": None, "text": ""})
        names = [i["name"] for i in gems.level_ideas({"level": 70, "stats": {}, "groups": [first, other], "main": first, "spare": []}, "now", 70, {"skills": set(), "guide": False})]
        self.assertEqual(names, ["Made-up Strike level 16", "Made-up Strike (your other one) level 16"])

    def test_a_support_that_needs_a_minion(self):
        self.assertTrue(gems.CONDITION.search("Only takes effect if you have a Minion with enough Life to drain the full amount."))

    def test_a_switched_off_support_stays_in_the_file(self):
        """Two are off. Switching one on leaves the other in its socket, so the second costs nothing either."""
        self.swap(gems, "about", lambda n: {"tier": 1, "family": n, "persistent": False, "support": n.startswith("Link"), "lineage": False})
        gem = lambda n, on="true": f'<Gem nameSpec="{n}" level="1" enabled="{on}"/>'
        text = f'<PathOfBuilding2><Build level="70"/><Skills activeSkillSet="1"><SkillSet id="1"><Skill enabled="true">{gem("Strike")}{gem("Link A")}{gem("Link B", "false")}{gem("Link C", "false")}</Skill></SkillSet></Skills></PathOfBuilding2>'
        path = TEMP / "off.xml"
        path.write_text(text, encoding="utf-8")
        start = gems.read_build(path)
        path.write_text(gems.applied(text, {"supports": {1: ["Link A", "Link B"]}}), encoding="utf-8")
        now = gems.read_build(path)
        self.assertEqual((now["groups"][0]["supports"], now["groups"][0]["idle"]), (["Link A", "Link B"], ["Link C"]))
        item = {"change": {"supports": {1: ["Link A", "Link C"]}}, "price": {"items": [], "exalted": 0}, "id": "support/Link C/Strike", "name": "Link C", "for": "Strike", "where": "Switch it on.", "art": None}
        step = gems.step(item, start, now)
        self.assertEqual((step["buy"], step["title"]), ({}, "Link C for Strike"))

    def test_whose_damage_it_is(self):
        group = {"skill": "Strike", "active": [{"name": "Strike"}, {"name": "Made-up Curse"}]}
        self.assertEqual(gems.whose({}, group, {"shows": "TotalDPS", "of": "Strike"}), "Strike")
        self.assertEqual(gems.whose({}, group, {"shows": "TotalDPS", "of": "Made-up Curse"}), "Strike's Made-up Curse")

    def test_no_new_socket_beside_a_skill_inside(self):
        self.swap(gems, "about", lambda n: {"family": n, "tier": 1, "lineage": False})
        self.swap(gems, "cut_from", lambda n: "")
        self.swap(gems, "source_gem", lambda n: n)
        group = lambda n: {"at": 1, "skill": "Strike", "active": [{"name": "Strike"}] * n, "supports": ["A", "B"], "corrupted": False}
        self.assertEqual(gems.row_idea({"spare": [], "groups": []}, group(1), {"name": "C"})["parts"][0][0], "Lesser Jeweller's Orb")
        self.assertIsNone(gems.row_idea({"spare": [], "groups": []}, group(2), {"name": "C"}))
        idle = group(1) | {"idle": ["C"]}                                    # switched off, and it may still be in its socket
        self.assertIsNone(gems.row_idea({"spare": [], "groups": []}, idle, {"name": "D"}))
        me = {"spare": [{"name": "C", "at": 1, "place": "Strike"}], "groups": []}
        self.assertIsNone(gems.row_idea(me, idle, {"name": "C", "replaces": "A"}))      # nothing has to go for it
        free = gems.switch_on(me, idle, "C")
        self.assertEqual((free["parts"], free["alone"]["supports"]), ([], ["A", "B", "C"]))
        self.assertIsNotNone(gems.row_idea({"spare": [], "groups": []}, group(2), {"name": "C", "replaces": "A"}))

    def test_a_gem_too_high_inside_a_granted_skill(self):
        self.swap(stage, "usable_gem_level", lambda *a: 16)
        group = {"granted": True, "enabled": True, "gems": [{"name": "Outer", "level": 18}, {"name": "Inner", "level": 18}]}
        self.assertEqual(stage.too_high({"level": 70, "skills": [group], "gear": []})[0], [("Inner", 18, 16)])

    def test_a_skill_inside_takes_a_socket(self):
        self.swap(gems, "about", lambda n: {"family": n})
        build = lambda n: {"groups": [{"at": 1, "active": [{}] * n, "supports": ["A", "B", "C", "D"], "corrupted": False}]}
        change = {"supports": {1: ["A", "B", "C", "D", "E"]}}
        self.assertIsNotNone(gems.adapted(change, build(1), build(1)))
        self.assertIsNone(gems.adapted(change, build(2), build(2)))

    def test_a_gem_of_his_inside_a_granted_skill(self):
        group = {"main": True, "granted": True, "gems": [{"name": "Outer", "level": 1}, {"name": "Inner", "level": 12}]}
        self.assertFalse(stage.from_item({"skills": [group], "main_skill": "Inner", "main_gem": "Inner"}))
        self.assertTrue(stage.from_item({"skills": [group], "main_skill": "Outer", "main_gem": "Outer"}))

    def test_a_corrupted_main_gem_in_look_for(self):
        facts = {"level": 70, "main_skill": "Made-up Arrow", "usable": ({"Dex": 200}, None), "skill_stuck": True}
        self.assertIn("is corrupted", lookout.gem_text(facts))
        self.assertIn("is corrupted", lookout.gem_hint(facts, 16, "Made-up Arrow"))

    def test_keep_needs_a_finished_test(self):
        page = (POB / "app.html").read_text(encoding="utf-8")
        self.assertIn('verdict:d.working?"Being tested":d.why_unknown?"Not tested":d.unranked?"Not ranked":"Keep"', page)
        self.assertIn('o?.verdict||"Not tested"', page)
        self.assertIn("swap=n=>found(n).find(i=>i.checked&&!i.later)?.name", page)          # a swap the engine did not confirm is no advice to buy
        self.assertIn('d.unchecked?"Nothing is behind the goals so far, but not everything could be checked.', page)

    def test_nothing_is_behind_needs_a_finished_check(self):
        row = lambda key: {"id": key, "status": None, "compared": None, "in_game": None, "held": False, "yours": {"value": 1, "text": "1"}, "need": None}
        rows = [row(k) for k in (*progress.ELEMENTS, "spirit", "dps", "hit", *progress.TIMES, "mana_seconds", "life", "pool", "evasion", "gem_level", "chaos")]
        next(r for r in rows if r["id"] == "spirit")["status"] = "about right"
        self.assertIn("Nothing is behind. Fine", progress.summary_line(rows, [], True, False, None)["text"])
        self.assertIn("so far, but not everything has been checked", progress.summary_line(rows, [], True, False, None, True)["text"])

    def test_not_known_is_never_shown_as_nothing_to_get(self):
        self.assertIn("message:big?null:d.message||d.why_unknown", (POB / "app.html").read_text(encoding="utf-8"))

    def test_skills_and_planner_say_the_same(self):
        group = {"at": 1, "skill": ROUNDS, "active": [{"name": ROUNDS, "level": 1, "quality": 0, "corrupted": False}], "supports": [], "granted": False, "corrupted": False}
        me = {"level": 48, "groups": [group], "main": group, "spare": [], "stats": {"Str": 200, "Dex": 200}}
        ideas = {when: [(i["level"], i.get("from_level")) for i in gems.level_ideas(me, when, 58, {"skills": {ROUNDS}, "guide": False})] for when in ("now", "next", "endgame")}
        self.assertEqual(ideas, {"now": [(12, None)], "next": [(12, None), (14, 58)], "endgame": [(12, None), (20, 90)]})
        mine = {"name": ROUNDS, "level": 1, "support": False}
        b = SimpleNamespace(skills=[{"gems": [mine]}, {"gems": [{"name": "Made-up Gift", "level": 1, "support": False}]}], gem=lambda name: mine if name == ROUNDS else None, group=lambda name: None, stats={"Str": 200, "Dex": 200}, usable={"Str": 200, "Dex": 200}, unsure=None, measured=True)
        rounds, gift = gearplan.gem_plan(b, "now", 48, None, False)[0]
        self.assertEqual((rounds["level_aim"], rounds["level"], rounds["attributes"], rounds["missing"]), (12, 46, {"Strength": 46, "Dexterity": 46}, []))
        self.assertEqual((gift["level_aim"], gift["level_from"], gift["cost"]["divine"], gift["missing"]), (None, None, None, []))
