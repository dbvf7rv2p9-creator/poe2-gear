"""The passive tree as the class of the character sees it."""
import json
import types
import unittest

from common import Case
import gearplan

NODES = {1: {"name": "Pure Energy", "stats": ["more shield"], "isNotable": True, "isSwitchable": True, "near": {2}, "options": {"Witch": {"id": 9, "name": "Raw Destruction", "stats": ["more damage"]}, "Abyssal Lich": {"stats": ["for the ascendancy"]}}},
         2: {"name": "Attribute", "stats": ["+5"], "isAttribute": True, "near": {1}, "options": [{"name": "Strength"}]}}


class Tree(Case):
    def test_a_passive_has_the_words_of_the_class(self):
        self.swap(gearplan, "tree_data", lambda _: NODES)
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

    def test_drawing_uses_the_forecast_and_saved_attribute_choices(self):
        first = NODES[2] | {"options": [{"name": "Strength", "stats": ["+5 to Strength"]}]}
        self.swap(gearplan, "his_tree", lambda *_: {2: first, 3: first})
        self.swap(gearplan, "tree_places", lambda _: {2: (10, 20), 3: (30, 40)})
        saved = gearplan.live.STATE / "made-up.xml"
        saved.write_text('<PathOfBuilding2><Tree><Spec><Overrides><AttributeOverride strNodes="2"/>'
                         '</Overrides></Spec></Tree></PathOfBuilding2>', encoding="utf-8")
        character = types.SimpleNamespace(path=saved, nodes={2})
        pick = {"order": 1, "path": [{"id": 3, "name": "Attribute: choose Dexterity", "gives": ["+5 to Dexterity"]}]}
        found = gearplan.tree_map(character, [pick])["nodes"]
        self.assertEqual([(x["name"], x["stats"]) for x in found],
                         [("Strength", ["+5 to Strength"]), ("Attribute: choose Dexterity", ["+5 to Dexterity"])])

    def test_unusable_main_skill_is_named_before_any_forecast(self):
        why = "Your made-up bow needs 20 more Dexterity."
        self.tree_file("0_4", "Old name", 10)
        b = self.saved_old_build()
        b.main = "Made-up Shot"
        b.stats, b.words = {}, {"rate": "Attacks per second"}
        self.swap(gearplan, "Build", lambda _: b)
        self.swap(gearplan, "held_back", lambda _: [why])
        self.swap(gearplan, "tree_map", lambda *_: {"nodes": [], "links": []})
        calls = []
        self.swap(gearplan, "tree_picks", lambda *_: (calls.append("forecast") or [], {}, {}))
        result = gearplan.tree_next.__wrapped__(None)
        self.assertEqual(calls, [])
        self.assertIn(why, result["none"])
        self.assertEqual((result["picks"], result["after"]), ([], []))

    def tree_file(self, version, name, x):
        folder = gearplan.live.ENGINE / "TreeData" / version
        folder.mkdir(parents=True)
        tree = {"nodes": {"2": {"name": name, "stats": [name + " line"], "group": 1, "orbit": 0, "orbitIndex": 0}},
                "groups": [{"x": x, "y": 20}], "constants": {"orbitRadii": [0], "orbitAnglesByOrbit": [[0]]}}
        (folder / "tree.json").write_text(json.dumps(tree), encoding="utf-8")
        for cache in (gearplan.tree_of, gearplan.tree_data, gearplan.tree_places, gearplan.raw_tree):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)

    def saved_old_build(self):
        saved = gearplan.live.STATE / "old.xml"
        saved.write_text('<PathOfBuilding2><Tree activeSpec="2"><Spec treeVersion="1_0"/>'
                         '<Spec treeVersion="0_4" nodes="2"/></Tree></PathOfBuilding2>', encoding="utf-8")
        return types.SimpleNamespace(path=saved, nodes={2}, facts={}, main=None, unusable=["No main skill."],
                                     fits=lambda: (False, None), head=lambda: {"ok": True})

    def test_an_older_active_spec_has_its_own_tree(self):
        self.tree_file("1_0", "New name", 60)
        self.tree_file("0_4", "Old name", 10)
        node, = gearplan.tree_map(self.saved_old_build(), [])["nodes"]
        self.assertEqual((node["name"], node["stats"], node["x"]), ("Old name", ["Old name line"], 10))

    def test_a_missing_old_tree_does_not_show_the_newest_one(self):
        self.tree_file("1_0", "New name", 60)
        self.swap(gearplan, "Build", lambda _: self.saved_old_build())
        result = gearplan.tree_next.__wrapped__(None)
        self.assertEqual(result["nodes"], [])
        self.assertIn("can't read the version", result["none"])

    def test_a_path_changing_jewel_is_named_instead_of_no_notable(self):
        self.tree_file("0_4", "Old name", 10)
        b = self.saved_old_build()
        b.main, b.stats, b.words, b.general = "Made-up Shot", {}, {"rate": "Attacks per second"}, b.nodes
        self.swap(gearplan, "Build", lambda _: b)
        self.swap(gearplan, "held_back", lambda _: [])
        self.swap(gearplan, "ask", lambda *_, **kw: {"nodes": [], "path_jewels": ["Made-up Radius Jewel"]})
        found = gearplan.tree_next.__wrapped__(None, 1)
        self.assertIn("Made-up Radius Jewel", found["not_counted"])
        self.assertIn("on the ordinary paths", found["none"])
        pick = {"order": 1, "cost": 1, "path": []}
        self.swap(gearplan, "tree_picks", lambda *a, **k: ([pick], {}, {}))                # the ordinary advice stays
        found = gearplan.tree_next.__wrapped__(None, 1)
        self.assertEqual((found["picks"], found["none"]), ([pick], None))
        self.assertIn("Made-up Radius Jewel", found["not_counted"])
        self.swap(gearplan, "ask", lambda *_, **kw: {"nodes": [], "path_jewels": []})
        self.assertIsNone(gearplan.tree_next.__wrapped__(None, 1)["not_counted"])

    def test_weapon_set_only_points_are_marked_as_such(self):
        self.tree_file("0_4", "Passive", 10)
        b = self.saved_old_build()
        b.path.write_text('<PathOfBuilding2><Tree><Spec treeVersion="0_4" nodes="2">'
                          '<WeaponSet2 nodes="2"/></Spec></Tree></PathOfBuilding2>', encoding="utf-8")
        self.assertEqual(gearplan.allocated(b.path), ({2}, set()))
        point, = gearplan.tree_map(b, [])["nodes"]
        self.assertEqual((point["state"], point.get("weapon_set")), ("have", 2))

    def test_movement_speed_is_shown_in_percent(self):
        b = types.SimpleNamespace(words={"rate": "Attacks per second"}, enemy="an ordinary monster")
        found = gearplan.effects({"EffectiveMovementSpeedMod": 1.31}, {"EffectiveMovementSpeedMod": 1.35}, b)
        self.assertEqual([(e["stat"], e["before"], e["after"]) for e in found], [("move_speed", 131, 135)])


if __name__ == "__main__":
    unittest.main()
