"""Tracker chooses a known fight, not an inferred difficulty."""
from common import Case
import enemies
import progress


class Bosses(Case):
    def setUp(self):
        super().setUp()
        rows = [{"name": "The Arbiter of Ash", "kind": "pinnacle", "own_levels": [74]},
                {"name": "One fight", "kind": "pinnacle", "own_levels": [79]},
                {"name": "A map fight", "kind": "map", "own_levels": [65]}]
        self.swap(enemies, "resist_table", lambda *_: {"rows": rows})
        self.swap(enemies, "monster", lambda name, level: {"choices": [], "life": level * 100,
                  "energy_shield": 0, "armour": 0, "evasion": 0, "resist_capped": {"fire": 0}, "notes": []})

    def test_both_arbiter_versions_need_an_explicit_choice(self):
        get = lambda area, level=None: progress.reference.boss("The Arbiter of Ash", area, level)
        for area in (70, 74, 80, 82):
            with self.subTest(area=area):
                unpicked = get(area)
                self.assertIsNone(unpicked["life"])
                self.assertEqual(unpicked["why_unknown"], "Choose a fight version.")
                self.assertEqual(unpicked["versions"], [{"level": 74, "label": "Quest fight (area level 74)"},
                                                        {"level": 82, "label": "Repeat fight (area level 82)"}])
        for level, label in ((74, "Quest"), (82, "Repeat")):
            with self.subTest(level=level):
                picked = get(80, level)
                self.assertEqual(picked["level"], level)
                self.assertEqual(picked.get("label"), f"{label} fight (area level {level})")
                self.assertEqual(picked["life"], [level * 100] * 2)
        self.assertIsNone(get(80, 75)["life"])
        self.assertIsNone(get(80, "broken")["life"])

    def test_one_fight_and_a_map_fight_state_their_level(self):
        get = progress.reference.boss
        self.assertEqual(get("One fight", 70).get("label"), "Area level 79")
        self.assertEqual(get("A map fight", 77).get("label"), "Area level 77")
        self.assertIsNone(get("Not a real fight", 77)["life"])
