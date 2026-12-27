"""What Farming says about Spirit, and how the gem list speaks of mana. The engine's answers are made up."""
import unittest

from common import Case, build, live, nothing_wrong
import gems
import progress
import stage

BUFFS = {"Spirit": 0, "SpiritUnreserved": -30, "AverageDamage": 100, "TotalDPS": 200, "FireResist": 75, "ColdResist": 75, "LightningResist": 75}
MAIN = [{"main": True, "enabled": True, "gems": [{"name": "Lightning Arrow", "level": 1}]}]


class Farming(Case):
    def checks(self, level=70, area_level=None, **stats):
        """{what: (ok, text)} of the lines about the build, and the whole answer."""
        measured = {"level": level, "class": "Ranger", "ascendancy": None, "main_skill": "Lightning Arrow", "main_kind": "attack", "skills": MAIN, "gear": [], "warnings": [], "unread": [], "words": stage.words("attack"),
                    "stats": BUFFS | stats}
        self.swap(stage, "measure", lambda *_: measured)
        self.swap(stage, "confirm", lambda *_: None)
        self.swap(stage, "worn", nothing_wrong)
        self.swap(stage, "usable_gem_level", lambda *_: 20)
        self.swap(progress, "enemy", lambda *_: None)
        path = live.STATE / "made up.xml"
        path.write_text(build(str(level)), encoding="utf-8")
        got = progress.farming({"path": str(path), "area_level": area_level})
        return {c["what"]: (c["ok"], c["text"]) for c in got["checks"] if c["what"] in ("build", "spirit")}, got

    def test_an_open_question_stands_beside_a_certain_fault(self):
        checks, got = self.checks(Str=7, ReqStr=15)
        self.assertEqual(checks["build"], (False, "Strength: 15 needed, you have 7."))
        self.assertIsNone(checks["spirit"][0])
        self.assertIn("check it in the game", checks["spirit"][1])
        self.assertEqual(got["state"], "fix_build")

    def test_an_open_question_alone(self):
        checks, got = self.checks()
        self.assertEqual(checks["build"], (True, "Every requirement of your gear and gems is met."))
        self.assertIsNone(checks["spirit"][0])
        self.assertEqual(got["state"], "basic_checks_met")

    def test_a_certain_shortage_stays_a_fault(self):
        checks, got = self.checks(SpiritUnreserved=-130)
        self.assertEqual(checks.keys(), {"build"})
        self.assertIs(checks["build"][0], False)
        self.assertIn("30 are missing", checks["build"][1])
        self.assertEqual(got["state"], "fix_build")

    def test_big_goals_show_their_own_requirements_without_a_hidden_checklist(self):
        _, got = self.checks(level=95, Spirit=30, SpiritUnreserved=0)
        goals = {g["id"]: g for g in got["goals"]}
        self.assertEqual(goals["tier_ten"]["state"], "confirm")
        self.assertEqual(goals["repeat_bosses"]["state"], "confirm")
        self.assertEqual(goals["repeat_bosses"]["waiting_for"], [])
        self.assertTrue(goals["repeat_bosses"]["needs"])

    def test_a_goal_above_the_planning_level_still_says_why(self):
        _, got = self.checks(level=70, Spirit=30, SpiritUnreserved=0)
        repeat = next(g for g in got["goals"] if g["id"] == "repeat_bosses")
        self.assertEqual(repeat["state"], "later")
        self.assertTrue(any("level 90" in s for s in repeat["waiting_for"]))

    def test_explicit_campaign_area_keeps_its_penalty_on_a_high_level_build(self):
        _, got = self.checks(level=67, area_level=60, FireResist=58)
        self.assertTrue(got["area_known"])
        self.assertEqual(got["area_level"], 60)
        self.assertEqual(got["state"], "campaign")
        self.assertEqual(got["penalty"]["used"], -50)
        self.assertTrue(all(r["area_level"] < 65 for r in got["now"]))
        fire = next(c for c in got["checks"] if c["what"] == "fire")
        self.assertIsNone(fire["ok"])

    def test_explicit_and_inferred_maps_keep_the_map_penalty(self):
        for area in (None, 65):
            with self.subTest(area=area):
                _, got = self.checks(level=67, area_level=area, FireResist=58)
                self.assertEqual(got["penalty"]["used"], -60)
                self.assertEqual(got["area_known"], area is not None)

    def test_enough_spirit_asks_nothing(self):
        self.assertEqual(self.checks(Spirit=30, SpiritUnreserved=0)[0], {"build": (True, "Every requirement and the Spirit of your buffs are met.")})


class Mana(unittest.TestCase):
    def test_the_words_follow_the_measured_skill(self):
        for kind, words in (("attack", "Mana per attack"), ("spell", "Mana per cast"), ("other", "Mana per use"), (None, "Mana per use")):
            with self.subTest(kind=kind):
                got = gems.effects({"shows": "TotalDPS", "kind": kind, "ManaCost": 10}, {"ManaCost": 12}, "Spark")
                self.assertEqual([(e["name"], e["before"], e["after"], e["good"]) for e in got], [(f"{words} of Spark", 10, 12, False)])


if __name__ == "__main__":
    unittest.main()
