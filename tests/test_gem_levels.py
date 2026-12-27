"""The highest gem level a character can use: one answer on Home, Tracker, Planner and Skills, from the gem's own data. The engine files here are made up."""
from types import SimpleNamespace

from common import Case, TEMP, app, build, live
import gearplan
import gems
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

    def row(self, **stats):
        file = TEMP / "home/crossbow.xml"
        file.write_text(build(level="48", kind="Mercenary"), encoding="utf-8")
        self.addCleanup(file.unlink, missing_ok=True)
        self.swap(stage, "measure", lambda *a, **k: self.summary(1, **stats))
        self.swap(stage, "confirm", lambda *a: None)
        return next(r for r in progress.report(str(file))["rows"] if r["id"] == "gem_level")

    def test_home_and_tracker(self):
        need = self.row(Str=60)["need"]
        self.assertEqual((need["value"], need["means"]), (12, "the highest your character level allows"))
        need = self.row(Str=40, Dex=15)["need"]
        self.assertEqual(need["value"], 12)
        self.assertEqual(need["means"], "the highest your character level allows. Level 12 also needs 46 Strength (you have 40) and 46 Dexterity (you have 15)")

    def test_skills_and_planner_say_the_same(self):
        group = {"at": 1, "skill": ROUNDS, "active": [{"name": ROUNDS, "level": 1, "quality": 0, "corrupted": False}], "supports": [], "granted": False, "corrupted": False}
        me = {"level": 48, "groups": [group], "main": group, "spare": []}
        ideas = {when: [(i["level"], i.get("from_level")) for i in gems.level_ideas(me, when, 58, {"skills": {ROUNDS}, "guide": False})] for when in ("now", "next", "endgame")}
        self.assertEqual(ideas, {"now": [(12, None)], "next": [(12, None), (14, 58)], "endgame": [(12, None), (20, 90)]})
        mine = {"name": ROUNDS, "level": 1, "support": False}
        b = SimpleNamespace(skills=[{"gems": [mine]}, {"gems": [{"name": "Made-up Gift", "level": 1, "support": False}]}], gem=lambda name: mine if name == ROUNDS else None, group=lambda name: None, stats={"Str": 40, "Dex": 200}, measured=True)
        rounds, gift = gearplan.gem_plan(b, "now", 48, None, False)[0]
        self.assertEqual((rounds["level_aim"], rounds["level"], rounds["attributes"]), (12, 46, {"Strength": 46, "Dexterity": 46}))
        self.assertEqual(rounds["missing"], ["You have 40 Strength. Level 12 needs 46."])
        self.assertEqual((gift["level_aim"], gift["level_from"], gift["cost"]["divine"], gift["missing"]), (None, None, None, []))
