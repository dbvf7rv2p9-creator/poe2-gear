"""What he can use: both weapon sets, Strength in place of another attribute, Spirit for the main skill, and mana that takes damage before life."""
from types import SimpleNamespace

from common import Case, POB
import advisor
import gearplan
import gems
import lookout
import progress
import stage


def row(slot, needs=(0, 0, 0), has=(0, 0, 0), **more):
    names = ("str", "dex", "int")
    return {"slot": slot, "name": f"Made-up {slot}", "level": 1, "needs": dict(zip(names, needs)), "has": dict(zip(names, has)), "off": False} | more


def facts(*worn, other=None, **stats):
    return {"level": 20, "stats": {"Str": 57, "Dex": 31, "Int": 29} | stats, "gear": [], "skills": [], "worn": [*worn, row("Gems", other=other)]}


class Sets(Case):
    def test_strength_may_stand_for_it_but_is_not_called_dexterity(self):
        staff = row("Weapon 1", (0, 47, 20), (39, 31, 29), instead=39)
        self.assertEqual(stage.misses(staff), {"dex": (47, 31)})                    # 39 would be wrong: 8 more Dexterity do not help
        self.assertEqual(gearplan.gaps(facts(staff)), {"Dexterity": 16})
        self.assertEqual(stage.misses(staff | {"instead": 47}), {})
        self.assertEqual(stage.misses(staff | {"instead": 46}), {"dex": (47, 31)})
        self.assertEqual(stage.misses({k: v for k, v in staff.items() if k != "instead"}), {"dex": (47, 31)})

    def test_strength_that_stands_for_it_is_not_sold(self):
        """A ring with Strength that he wears: without it the weapon stops working, or gets further away from it."""
        for strength, change, breaks in ((57, -20, ["Weapon 1"]), (57, -10, []), (39, -20, ["Weapon 1"]), (39, 0, [])):
            with self.subTest(strength=strength, change=change):
                at = facts(row("Weapon 1", (0, 47, 20), (strength, 31, 29), instead=strength))
                state = SimpleNamespace(facts=at, stats=at["stats"])
                self.assertEqual(gearplan.would_break(state, "Ring 1", at["stats"] | {"Str": 57 + change}), breaks)

    def test_a_purchase_has_to_work_with_both_sets(self):
        now = row("Weapon 1 Swap", (0, 30, 14), (57, 31, 29))
        other = [row("Gloves", (0, 42, 0), (7, 31, 29)), row("Weapon 1", (0, 47, 20), (57, 31, 29), instead=57)]
        at = facts(row("Gloves", (0, 0, 0), (7, 51, 29)), now, other=other)
        self.assertEqual(gearplan.room_for(at, "Gloves"), {"str": 7, "dex": 31, "int": 29})
        self.assertEqual(gearplan.would_break(SimpleNamespace(facts=at, stats=at["stats"]), "Ring 1", at["stats"] | {"Str": 37}), ["Weapon 1"])
        self.assertEqual(len(gearplan.both_sets(facts(now))), 1)

    def test_the_last_proof_looks_at_the_other_set_too(self):
        self.swap(stage, "judge", lambda f: (None, [], []))
        self.swap(stage, "too_high", lambda f: ([], []))
        old = facts(other=[row("Weapon 1", (0, 47, 20), (57, 31, 29), instead=57)])
        new = facts(other=[row("Weapon 1", (0, 47, 20), (37, 31, 29), instead=37)])
        self.assertIn("with your other weapon set: 47 Dexterity needed, 31", " ".join(gearplan.broken(old, new)))
        self.assertEqual(gearplan.broken(old, old), [])
        self.assertEqual(gearplan.broken(new, new), [])                              # it did not work before either

    def test_only_a_weapon_in_use_stops_damage(self):
        self.assertEqual(gems.weapons_off([row("Helmet", off=True), row("Weapon 1", off=True, idle=True), row("Weapon 2")]), [])
        self.assertEqual(len(gems.weapons_off([row("Weapon 1", off=True)])), 1)

    def test_the_engine_part_keeps_them_apart(self):
        host = (POB / "host.lua").read_text(encoding="utf-8")
        part = host[host.index("local function judged(set)"):host.index("function cmd.worn_check(a)")]
        self.assertIn("calc({ weaponSet = set, repSlotName = name }", part)
        self.assertIn("row.has[key] = item and asks(item, name, a, out) or 0, bare[a] or 0", part)
        self.assertNotIn("RequirementsOn", part)


class Spirit(Case):
    def summary(self, spirit, need=90, level=34, on=True):
        gem = {"name": "Made-up Minion", "level": 7, "support": False, "booked": need}
        self.swap(stage, "gem_spirit", lambda g: {"spirit": need, "each": True, "free": 0, "text": "", "why_unknown": None})
        self.swap(stage, "main_gem", lambda s: gem)
        return {"level": level, "stats": {"Spirit": spirit, "SpiritUnreserved": spirit - need, "TotalDPS": 40, "Life": 400}, "skills": [{"main": True, "enabled": on, "gems": [gem]}],
                "gear": [{"slot": "Weapon 2", "base_spirit": spirit, "mods": []}] if spirit else []}

    def test_no_damage_for_minions_that_cannot_be_summoned(self):
        self.assertIn("needs 90, and you have 60 with all the campaign's quests", stage.cannot_summon(self.summary(0)))
        self.assertIsNone(stage.cannot_summon(self.summary(100)))
        self.assertIsNone(stage.cannot_summon(self.summary(0, need=60)))            # the quests may have given it

    def test_the_damage_stays_out_of_the_choice(self):
        at = self.summary(0)
        state = SimpleNamespace(path="x", facts=at, stats=at["stats"])
        for spirit, damage in ((0, 40), (100, 80)):
            self.swap(gearplan, "trying", lambda path, items: [{"stats": at["stats"] | {"TotalDPS": 80, "Spirit": spirit, "SpiritUnreserved": spirit - 90}}, {"failed": "x"}])
            with self.subTest(spirit=spirit):
                got = gearplan.tries(state, [1, 2])
                self.assertEqual(got[0]["stats"]["TotalDPS"], damage)
                self.assertEqual(got[1], {"failed": "x"})
        said = gearplan.kept_because(SimpleNamespace(waits={}, later=set(), at=state), "Amulet")
        self.assertIn("Damage was left out of the comparison", said)
        self.assertNotIn("Nothing we tried", said)


class Mana(Case):
    def death(self, **more):
        stats = {"Life": 1, "EnergyShield": 0, "Mana": 1073, "ChaosInoculation": True, "FireResist": 75, "ColdResist": 75, "LightningResist": 75, "ChaosResist": 0} | more
        self.swap(stage, "prepare", lambda *a: {"text": "", "area_level": 80, "penalty": 0})
        self.swap(stage, "measure", lambda *a: {"stats": stats})
        self.swap(stage, "confirm", lambda *a: None)
        self.swap(stage, "judge", lambda *a: (None, [], []))
        got = progress.death({"build": "x", "place": "map", "area_level": 80, "hits": "one", "split": "only hits", "damage_types": ["physical"], "amount": 500})
        return next(c for c in got["causes"] if c["id"] == "pool")

    def test_mana_in_front_of_life_counts(self):
        found = self.death(ManaTakesDamage=True)
        self.assertEqual(found["sure"], "possible")
        self.assertIn("Your mana takes damage before your life", found["because"][0])
        self.assertNotIn("whole 1 life", found["because"][0])
        self.assertEqual(self.death()["sure"], "likely")

    def test_look_for_says_what_keeps_him_alive(self):
        text = (POB / "lookout.py").read_text(encoding="utf-8")
        self.assertIn('if facts.get("mana_first") else "Energy shield is what keeps you alive."', text)
        self.assertTrue(callable(advisor.dying) and callable(lookout.judge))
