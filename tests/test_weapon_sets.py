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
    return {"level": 20, "stats": {"Str": 57, "Dex": 31, "Int": 29} | stats, "gear": [], "skills": [], "worn": [*worn, row("Gems", set=1, other=other and [{"set": 2, "worn": other}])]}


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

    def test_gems_and_spirit_of_the_other_set_count(self):
        """A ring with Intelligence: the main skill still works with the first set, and not with the second."""
        self.swap(stage, "judge", lambda f: (None, [], []))
        self.swap(stage, "too_high", lambda f: ([], []))
        gem = lambda has, spirit=0: facts(other=[row("Gems", (0, 0, 92), (7, 7, has), spirit_free=spirit)])
        self.assertIn("your gems with your other weapon set: 92 Intelligence needed, 78", " ".join(gearplan.broken(gem(97), gem(78))))
        self.assertEqual(gearplan.broken(gem(97), gem(92)), [])
        self.assertIn("30 Spirit short with your other weapon set", " ".join(gearplan.broken(gem(97), gem(97, -30))))
        self.assertEqual(gearplan.broken(gem(97, -30), gem(97, -30)), [])
        old = gem(97)
        self.assertEqual(gearplan.would_break(SimpleNamespace(facts=old, stats=old["stats"]), "Ring 1", old["stats"] | {"Int": 10}), ["Gems"])

    def test_an_item_that_only_its_own_bonus_lets_him_wear_is_named(self):
        at = facts(row("Weapon 1", (0, 47, 20), (39, 31, 29), instead=39, off=True, stops=True)) | {"gear": [{"slot": "Weapon 1", "name": "Made-up Staff", "base": "Made-up Quarterstaff"}]}
        self.assertIn("needs 47 Dexterity, and you have 31 without this item", progress.really(at, at["worn"], [])[0])
        self.assertEqual(progress.really(at, at["worn"], ["Dexterity: 47 needed (Made-up Quarterstaff)."]), ["Dexterity: 47 needed (Made-up Quarterstaff)."])
        self.assertEqual(progress.really(facts(), facts()["worn"], []), [])
        self.assertTrue(progress.really(facts(), None, [])[0].startswith(stage.UNCHECKED))         # no answer is no all-clear
        gone = facts()
        gone["worn"][-1]["weapon_off"] = ["Made-up Mace"]
        self.assertIn("can't use your Made-up Mace yet", progress.really(gone, gone["worn"], [])[0])

    def test_only_a_weapon_in_use_stops_damage(self):
        self.assertEqual(gems.weapons_off([row("Helmet", off=True), row("Weapon 1", off=True, stops=True, idle=True), row("Weapon 2")]), [])
        self.assertEqual(gems.weapons_off([row("Weapon 2", off=True)]), [])          # a shield that the main skill works without
        self.assertEqual(len(gems.weapons_off([row("Weapon 1", off=True, stops=True)])), 1)

    def test_the_engine_part_keeps_them_apart(self):
        host = (POB / "host.lua").read_text(encoding="utf-8")
        part = host[host.index("local function judged()"):host.index("function cmd.worn_check(a)")]
        self.assertIn("calc({ repSlotName = name }, false)", part)
        self.assertNotIn("weaponSet = set }", part)                                  # half a switch forgets gems, passives and minions of that set
        self.assertIn("row.has[key] = item and asks(item, name, a, out) or 0, bare[a] or 0", part)
        self.assertNotIn("RequirementsOn", part)


class Spirit(Case):
    def summary(self, spirit, need=90, level=34, on=True):
        gem = {"name": "Made-up Minion", "level": 7, "support": False, "booked": need}
        self.swap(stage, "spirit_cost", lambda *a: {"spirit": need, "each": True, "free": 0, "text": f"Takes {need} Spirit for each minion.", "why_unknown": None})
        self.swap(stage, "main_gem", lambda s: gem)
        self.swap(stage, "judge", lambda s: ("Made-up Minion", [], []))
        self.swap(stage, "too_high", lambda s: ([], []))
        self.swap(stage, "gem_needs", lambda *a: {})
        return {"level": level, "worn": [row("Gems")], "stats": {"Spirit": spirit, "SpiritUnreserved": spirit - need, "TotalDPS": 40, "Life": 400}, "skills": [{"main": True, "enabled": on, "gems": [gem]}],
                "gear": [{"slot": "Weapon 2", "base_spirit": spirit, "mods": []}] if spirit else []}

    def test_no_damage_for_minions_that_cannot_be_summoned(self):
        self.assertIn("needs 90, and you have 60 with all the campaign's quests", stage.cannot_summon(self.summary(0)))
        self.assertIsNone(stage.cannot_summon(self.summary(100)))
        self.assertIsNone(stage.cannot_summon(self.summary(0, need=60)))            # the quests may have given it

    def test_what_makes_one_minion_cheaper_counts(self):
        """69 for one minion with that unique, and another buff or a second minion on top."""
        at = self.summary(10)
        gem = at["skills"][0]["gems"][0]
        gem |= {"booked": 138, "booked_each": 69}
        at["stats"]["SpiritUnreserved"] = 10 - 138
        self.assertIsNone(stage.cannot_summon(at))
        self.assertIn("Takes 69 Spirit for each minion", stage.gem_spirit(gem)["text"])        # Planner shows the same number
        self.assertIn("it would be 90", stage.gem_spirit(gem)["text"])
        gem["booked_each"] = 71
        self.assertIn("needs 71, and you have 70", stage.cannot_summon(at))

    def test_a_sceptre_of_the_other_set_gives_nothing_now(self):
        """60 Spirit from quests in the file. The other set's sceptre has 100: the quests are not missing."""
        at = self.summary(60)
        at["gear"] = [{"slot": "Weapon 2 Swap", "base_spirit": 100, "mods": []}]
        self.assertTrue(stage.campaign_missing(at))
        at["gear"][0]["idle"] = True
        self.assertFalse(stage.campaign_missing(at))

    def test_the_damage_stays_out_of_the_choice(self):
        at = self.summary(0)
        state = SimpleNamespace(path="x", facts=at, stats=at["stats"])
        for spirit, damage in ((0, 40), (100, 80)):
            self.swap(gearplan, "trying", lambda path, items: [{"stats": at["stats"] | {"TotalDPS": 80, "Spirit": spirit, "SpiritUnreserved": spirit - 90}}, {"failed": "x"}])
            with self.subTest(spirit=spirit):
                got = gearplan.tries(state, [{"slot": "Amulet"}, {"slot": "Amulet"}], True)
                self.assertEqual(got[0]["stats"]["TotalDPS"], damage)
                self.assertEqual(got[1], {"failed": "x"})
                self.assertEqual(gearplan.tries(state, [{"slot": "Amulet"}] * 2, False)[0]["stats"]["TotalDPS"], 80)          # an aim for later may count it
        said = gearplan.kept_because(SimpleNamespace(waits={}, later=set(), at=state), "Amulet")
        self.assertIn("Damage was left out of the comparison", said)
        self.assertNotIn("Nothing we tried", said)


    def test_a_sceptre_he_cannot_use_gives_no_spirit(self):
        """100 Spirit from a sceptre that needs 17 Strength, and he has 7."""
        at = self.summary(100)
        at["gear"][0]["slot"] = "Weapon 2"
        off = [row("Weapon 2", (17, 0, 0), (7, 7, 61), off=True), row("Gems", (0, 0, 41), (7, 7, 61), spirit=0, spirit_free=-90)]
        self.assertIsNone(stage.cannot_summon(at))
        self.assertIn("needs 90, and you have 60 with all the campaign's quests and without what you can't use", stage.cannot_summon(at, off))
        self.assertIsNone(stage.cannot_summon(at, off, 30))
        self.assertIn("needs 90", gems.first_fixes(at, off)[0][0])
        state = SimpleNamespace(facts=at | {"worn": off}, stats=at["stats"])
        self.assertFalse(gearplan.still_stuck(state, "Weapon 2", at["stats"]))               # another sceptre with 100, one that he can use
        self.assertTrue(gearplan.still_stuck(state, "Ring 1", at["stats"]))


class Attributes(Case):
    def test_a_line_for_damage_waits_for_the_attribute_too(self):
        """49 Intelligence, and the main skill needs 74: a ring with spell levels does nothing yet, one that closes the gap does."""
        at = facts(Int=49, TotalDPS=40) | {"main_skill": "Made-up Bolt"}
        self.swap(stage, "judge", lambda s: ("Made-up Bolt", ["Intelligence: 74 needed, you have 49 (Made-up Bolt)."], []))
        self.swap(stage, "too_high", lambda s: ([], []))
        self.swap(stage, "main_gem", lambda s: {"name": "Made-up Bolt", "level": 9})
        self.swap(stage, "cannot_summon", lambda *a: None)
        self.swap(stage, "gem_needs", lambda *a: {"Intelligence": 74})
        state = SimpleNamespace(path="x", facts=at, stats=at["stats"])
        for more, damage in ((0, 40), (24, 40), (25, 80)):
            self.swap(gearplan, "trying", lambda path, items: [{"stats": at["stats"] | {"TotalDPS": 80, "Int": 49 + more}}])
            with self.subTest(more=more):
                self.assertEqual(gearplan.tries(state, [{"slot": "Ring 2"}], True)[0]["stats"]["TotalDPS"], damage)

    def test_a_new_weapon_that_he_can_use_counts(self):
        at = facts(row("Weapon 1", (0, 47, 20), (7, 31, 29), off=True, stops=True), Str=7, TotalDPS=40)
        at["worn"][-1]["has"] = {"str": 7, "dex": 31, "int": 29}
        self.swap(gearplan, "held_back", lambda f: ["fix it"])
        self.swap(stage, "judge", lambda s: ("Made-up Strike", [], []))
        self.swap(stage, "too_high", lambda s: ([], []))
        self.swap(stage, "main_gem", lambda s: {"name": "Made-up Strike", "level": 3})
        self.swap(stage, "cannot_summon", lambda *a: None)
        self.swap(stage, "gem_needs", lambda *a: {"Dexterity": 10})
        state = SimpleNamespace(path="x", facts=at, stats=at["stats"])
        self.assertFalse(gearplan.still_stuck(state, "Weapon 1", at["stats"]))
        self.assertTrue(gearplan.still_stuck(state, "Ring 1", at["stats"]))
        self.assertTrue(gearplan.still_stuck(state, "Ring 1", at["stats"] | {"Dex": 46}))
        self.assertFalse(gearplan.still_stuck(state, "Ring 1", at["stats"] | {"Dex": 47}))


    def test_his_own_bonus_is_not_taken_away_twice(self):
        """The staff he can't use gives 20 Dexterity. A new one that needs 31 is fine: he has 31 without it."""
        at = facts(row("Weapon 1", (0, 47, 20), (7, 31, 29), off=True, stops=True), Str=7, Dex=51, TotalDPS=40)
        at["worn"][-1] |= {"has": {"str": 7, "dex": 31, "int": 29}, "spirit": 0, "spirit_free": 0}
        self.swap(gearplan, "held_back", lambda f: ["fix it"])
        self.swap(stage, "judge", lambda s: ("Made-up Strike", [], []))
        self.swap(stage, "too_high", lambda s: ([], []))
        self.swap(stage, "main_gem", lambda s: {"name": "Made-up Strike", "level": 3})
        self.swap(stage, "cannot_summon", lambda *a: None)
        self.swap(stage, "gem_needs", lambda *a: {"Dexterity": 24})
        self.assertFalse(gearplan.still_stuck(SimpleNamespace(path="x", facts=at, stats=at["stats"]), "Weapon 1", at["stats"] | {"Dex": 31}))

    def test_a_weapon_in_the_second_set_is_judged_like_any_other(self):
        """Set 2 is in use: its wand stands in `also`. A ring with Intelligence may not go when the wand needs it."""
        at = facts(Int=140) | {"gear": [{"slot": "Weapon 1 Swap", "name": "Made-up Wand", "base": "Made-up Wand"}]}
        at["worn"][-1]["also"] = [row("Weapon 1 Swap", (0, 0, 108), (7, 7, 110))]
        state = SimpleNamespace(facts=at, stats=at["stats"])
        self.assertEqual(gearplan.would_break(state, "Ring 1", at["stats"] | {"Int": 108}), ["Weapon 1 Swap"])
        self.assertEqual(progress.really(at, at["worn"], []), [])
        at["worn"][-1]["also"] = [row("Weapon 1 Swap", (0, 0, 108), (7, 7, 78), off=True, stops=True)]
        self.assertIn("needs 108 Intelligence, and you have 78 without this item", progress.really(at, at["worn"], [])[0])
        self.assertEqual(len(gems.weapons_off(at["worn"])), 1)

    def test_a_gem_level_has_to_work_with_every_set(self):
        """119 Intelligence with the first set and 97 with the second. The next gem level needs 116."""
        at = facts(other=[row("Gems", (0, 0, 92), (7, 7, 97))], Str=7, Dex=7, Int=119)
        at["worn"][-1]["has"] = {"str": 7, "dex": 7, "int": 119}
        both, one = stage.usable_stats(at, at["worn"])[0], stage.usable_stats(at, at["worn"], False)[0]
        self.assertEqual((both["Int"], one["Int"]), (97, 119))
        self.assertEqual(stage.in_words(stage.unmet({"Intelligence": 116}, both)), "116 Intelligence (you have 97 with your other weapon set)")
        self.assertEqual(stage.unmet({"Intelligence": 116}, one), {})
        self.assertEqual(gems.missing({}, {"Int": 97, "need": {"Int": 116}, "OtherSet": ["Int"]}), ["with 116 Intelligence (you have 97 with your other weapon set)"])

    def test_a_skill_from_an_item_has_no_gem_to_raise(self):
        group = {"main": True, "enabled": True, "gems": [{"name": "Made-up Bolt", "level": 13, "support": False}]}
        self.assertFalse(stage.from_item({"skills": [group]}))
        self.assertTrue(stage.from_item({"skills": [group | {"granted": True}]}))
        self.assertEqual(lookout.gem_text({"main_skill": "Made-up Bolt", "level": 84, "usable": ({}, None), "skill_given": True}), stage.FROM_ITEM)
        self.swap(gems, "about", lambda n: {"tier": 1, "family": n, "persistent": False, "support": False, "lineage": False})
        plan = lambda **more: gearplan.gem_plan(SimpleNamespace(skills=[group | more], gem=lambda n: group["gems"][0], group=lambda n: group, usable={}, stats={}, unsure=None, measured=False), "next", 84, None, False)[0]
        self.assertEqual((len(plan()), len(plan(granted=True))), (1, 0))

    def test_no_currency_for_a_skill_from_an_item(self):
        """A wand gives the skill. Supports can be swapped, but no orb, prism or uncut gem works on something that is no gem."""
        self.swap(gems, "about", lambda n: {"tier": 1, "family": n, "persistent": False, "support": n.startswith("Link"), "lineage": False})
        self.swap(gems, "cut_from", lambda n: "")
        self.swap(gems, "source_gem", lambda n: n)
        self.swap(stage, "usable_gem_level", lambda *a: 16)
        self.swap(stage, "gem_level_now", lambda *a: 16)
        self.swap(gems.rates, "price", lambda n: {"divine": None, "text": ""})
        group = {"at": 1, "skill": "Made-up Bolt", "active": [{"name": "Made-up Bolt", "level": 13, "quality": 0, "corrupted": False}], "supports": ["Link A", "Link B"], "granted": False, "corrupted": False}
        for granted in (False, True):
            mine = group | {"granted": granted}
            me = {"level": 60, "stats": {}, "groups": [mine], "main": mine, "spare": []}
            with self.subTest(granted=granted):
                self.assertEqual(bool(gems.level_ideas(me, "now", 60, {"skills": {"Made-up Bolt"}, "guide": False})), not granted)
                self.assertEqual(bool(gems.quality_ideas(me, False)), not granted)
                self.assertEqual(gems.row_idea(me, mine, {"name": "Link C"}) is None, granted)
                self.assertEqual(gems.row_idea(me, mine, {"name": "Link C", "replaces": "Link A"})["kind"], "support")
                self.assertEqual(gems.adapted({"supports": {1: ["Link A", "Link B", "Link C"]}}, me, me) is None, granted)

    def test_only_an_attack_needs_its_weapon(self):
        host = (POB / "host.lua").read_text(encoding="utf-8")
        self.assertIn("row.weapon and attack or stopped", host)
        self.assertIn("main_works() ~= worked", host)


class Mana(Case):
    def death(self, **more):
        stats = {"Life": 1, "EnergyShield": 0, "Mana": 1073, "ChaosInoculation": True, "FireResist": 75, "ColdResist": 75, "LightningResist": 75, "ChaosResist": 0} | more
        self.swap(stage, "prepare", lambda *a: {"text": "", "area_level": 80, "penalty": 0})
        self.swap(stage, "measure", lambda *a: {"stats": stats})
        self.swap(stage, "confirm", lambda *a: None)
        self.swap(stage, "judge", lambda *a: (None, [], []))
        got = progress.death({"build": "x", "place": "map", "area_level": 80, "hits": "one", "split": "only hits", "damage_types": ["physical"], "amount": 500})
        return next(c for c in got["causes"] if c["id"] == "pool")

    def share(self, **parts):
        return {"ManaTakes" + t: parts.get(t.lower(), parts.get("every", 0)) for t in ("Physical", "Fire", "Cold", "Lightning", "Chaos")}

    def test_mana_in_front_of_life_counts(self):
        found = self.death(**self.share(every=100))
        self.assertEqual(found["sure"], "possible")
        self.assertIn("Your mana takes damage before your life", found["because"][0])
        self.assertEqual(self.death()["sure"], "likely")

    def test_a_part_of_it_or_another_type_is_not_all_of_it(self):
        for more, says in ((self.share(every=10), False), (self.share(fire=50, cold=50, lightning=50), False), (self.share(every=10) | {"ChaosInoculation": None, "Life": 900}, True)):
            with self.subTest(more):
                self.assertEqual("some of the damage" in self.death(**more)["because"][0], says)
        self.assertEqual(stage.mana_first(self.share(fire=100), ["fire"]), "all")
        self.assertEqual(stage.mana_first(self.share(fire=100)), "some")
        self.assertIsNone(stage.mana_first(self.share(fire=100), ["physical"]))
        self.assertIsNone(stage.mana_first({}))

    def test_look_for_says_what_keeps_him_alive(self):
        text = (POB / "lookout.py").read_text(encoding="utf-8")
        self.assertIn('if facts.get("mana_first") else "Energy shield is what keeps you alive."', text)
        self.assertIn('mana_first(stats) == "all"', text)
        self.assertTrue(callable(advisor.dying) and callable(lookout.judge))
