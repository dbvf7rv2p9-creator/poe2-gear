"""What Farming says about Spirit. The engine's answers are made up."""
import unittest

from common import Case, build, live
import progress
import stage

BUFFS = {"Spirit": 0, "SpiritUnreserved": -30, "AverageDamage": 100, "TotalDPS": 200, "FireResist": 75, "ColdResist": 75, "LightningResist": 75}
MAIN = [{"main": True, "enabled": True, "gems": [{"name": "Lightning Arrow", "level": 1}]}]


class Farming(Case):
    def checks(self, level=70, **stats):
        """{what: (ok, text)} of the lines about the build, and the whole answer."""
        measured = {"level": level, "class": "Ranger", "ascendancy": None, "main_skill": "Lightning Arrow", "main_kind": "attack", "skills": MAIN, "gear": [], "warnings": [], "unread": [], "words": stage.words("attack"),
                    "stats": BUFFS | stats}
        self.swap(stage, "measure", lambda *_: measured)
        self.swap(stage, "confirm", lambda *_: None)
        self.swap(stage, "usable_gem_level", lambda *_: 20)
        self.swap(progress, "enemy", lambda *_: None)
        path = live.STATE / "made up.xml"
        path.write_text(build(str(level)), encoding="utf-8")
        got = progress.farming(str(path))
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

    def test_enough_spirit_asks_nothing(self):
        self.assertEqual(self.checks(Spirit=30, SpiritUnreserved=0)[0], {"build": (True, "Every requirement and the Spirit of your buffs are met.")})


if __name__ == "__main__":
    unittest.main()
