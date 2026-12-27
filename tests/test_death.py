"""'Why am I dying?': what the answers can and cannot point to."""
import unittest

import common                                             # noqa: F401, sets the paths
import progress


def cause(id, **answers):
    return next(c for c in progress.death(answers)["causes"] if c["id"] == id)


class Death(unittest.TestCase):
    def test_critical_hits_need_a_hit(self):
        fire = {"damage_types": ["fire"], "place": "map", "map_tier": 7, "map_modifiers": ["critical hits"]}
        for over in ({"hits": "none"}, {"split": "only over time"}, {"hits": "none", "split": "only over time"}):
            with self.subTest(over):
                found = cause("map_modifiers", **fire, **over)
                self.assertEqual(found["sure"], "possible")
                self.assertIn("no hit is listed", found["because"][0])
        self.assertEqual(cause("map_modifiers", **fire, hits="one", split="only hits")["sure"], "likely")
        self.assertEqual(cause("map_modifiers", **fire | {"map_modifiers": ["critical hits", "penetration"]}, hits="none")["sure"], "likely")       # the other one still counts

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
