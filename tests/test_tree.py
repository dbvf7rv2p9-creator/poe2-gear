"""The passive tree as the class of the character sees it."""
import types
import unittest

from common import Case
import gearplan

NODES = {1: {"name": "Pure Energy", "stats": ["more shield"], "isNotable": True, "isSwitchable": True, "near": {2}, "options": {"Witch": {"id": 9, "name": "Raw Destruction", "stats": ["more damage"]}, "Abyssal Lich": {"stats": ["for the ascendancy"]}}},
         2: {"name": "Attribute", "stats": ["+5"], "isAttribute": True, "near": {1}, "options": [{"name": "Strength"}]}}


class Tree(Case):
    def test_a_passive_has_the_words_of_the_class(self):
        self.swap(gearplan, "tree_data", lambda: NODES)
        gearplan.tree_of.cache_clear()
        self.addCleanup(gearplan.tree_of.cache_clear)
        his = lambda cls, asc=None: gearplan.his_tree(types.SimpleNamespace(facts={"class": cls, "ascendancy": asc}))
        self.assertEqual((his("Witch")[1]["name"], his("Witch")[1]["stats"]), ("Raw Destruction", ["more damage"]))
        self.assertTrue(his("Witch")[1]["isNotable"])
        self.assertEqual(his("Witch")[1]["near"], {2})
        self.assertEqual(his("Sorceress")[1]["name"], "Pure Energy")
        self.assertEqual(his("Sorceress", "Abyssal Lich")[1]["stats"], ["for the ascendancy"])
        self.assertEqual(his("Witch")[2], NODES[2])
        self.assertEqual(NODES[1]["name"], "Pure Energy")                       # the general tree stays as it is

    def test_movement_speed_is_shown_in_percent(self):
        b = types.SimpleNamespace(words={"rate": "Attacks per second"}, enemy="an ordinary monster")
        found = gearplan.effects({"EffectiveMovementSpeedMod": 1.31}, {"EffectiveMovementSpeedMod": 1.35}, b)
        self.assertEqual([(e["stat"], e["before"], e["after"]) for e in found], [("move_speed", 131, 135)])


if __name__ == "__main__":
    unittest.main()
