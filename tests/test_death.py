"""'Why am I dying?': what the answers can and cannot point to."""
import unittest

from common import Case
import progress


def cause(id, **answers):
    return next(c for c in progress.death(answers)["causes"] if c["id"] == id)


class Death(Case):
    def test_critical_hits_need_a_hit(self):
        fire = {"damage_types": ["fire"], "place": "map", "map_tier": 7, "map_modifiers": ["critical hits"]}
        for over in ({"hits": "none"}, {"split": "only over time"}, {"hits": "none", "split": "only over time"}):
            with self.subTest(over):
                found = cause("map_modifiers", **fire, **over)
                self.assertEqual(found["sure"], "possible")
                self.assertIn("no hit is listed", found["because"][0])
        self.assertEqual(cause("map_modifiers", **fire, hits="one", split="only hits")["sure"], "likely")
        for mods in (["penetration"], ["critical hits", "penetration"]):
            self.assertEqual(cause("map_modifiers", **fire | {"map_modifiers": mods}, hits="none")["sure"], "possible")
            self.assertEqual(cause("map_modifiers", **fire | {"map_modifiers": mods}, hits="one", split="only hits")["sure"], "likely")
        for other in ("lower maximum resistance", "extra damage"):                        # these also count for damage over time
            self.assertEqual(cause("map_modifiers", **fire | {"map_modifiers": [other, "penetration"]}, hits="none")["sure"], "likely")

    def test_chaos_takes_twice_as_much_energy_shield(self):
        self.swap(progress.stage, "prepare", lambda path, area=None: {"text": "", "area_level": 60, "penalty": -50})
        self.swap(progress.stage, "measure", lambda *a, **k: {"stats": {"Life": 762, "EnergyShield": 158, "ChaosResist": 0, "FireResist": 75}})
        self.swap(progress.stage, "confirm", lambda *a: None)
        self.swap(progress.stage, "judge", lambda facts: (None, []))
        self.swap(progress, "enemy", lambda level: None)
        hit = lambda amount, *types, **more: cause("pool", build="made up", damage_types=list(types), hits="one", place="campaign", area_level=60, amount=amount, **more or {"split": "only hits"})
        self.assertEqual(hit(880, "chaos")["sure"], "likely")                             # 762 + 158 / 2 = 841
        self.assertIn("twice as much energy shield", hit(880, "chaos")["because"][0])
        self.assertIn("would not have been enough", hit(800, "chaos")["because"][0])
        self.assertIn("would not have been enough", hit(880, "fire")["because"][0])
        self.assertEqual(hit(930, "fire")["sure"], "likely")
        self.assertIn("may have been enough", hit(880, "chaos", "fire", split_chaos="only hits", split_fire="only hits")["because"][0])

    def test_only_damage_over_time_is_no_hit(self):
        for more in ({}, {"damage_types": ["fire"]}, {"hits": "not sure"}):
            self.assertEqual(cause("map_modifiers", place="map", map_tier=7, map_modifiers=["critical hits"], split="only over time", **more)["sure"], "possible", more)

    def test_a_knockdown_needs_a_hit(self):
        for hits, sure in ((None, "possible"), ("not sure", "possible"), ("none", "possible"), ("one", "likely"), ("several", "likely")):
            with self.subTest(hits):
                self.assertEqual(cause("stunned", damage_types=["fire"], sprinting="yes", **({"hits": hits} if hits else {}))["sure"], sure)

    def test_answers_that_do_not_fit_prove_nothing(self):
        found = progress.death({"damage_types": ["fire"], "hits": "one", "place": "campaign", "map_tier": 7, "map_modifiers": ["critical hits"]})
        self.assertTrue(found["conflicts"])
        self.assertEqual(next(c for c in found["causes"] if c["id"] == "map_modifiers")["sure"], "possible")


if __name__ == "__main__":
    unittest.main()
