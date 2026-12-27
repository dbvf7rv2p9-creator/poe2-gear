"""What a skill gem takes of the Spirit, from the engine's own files: found by the gem's own effect, because that can have another name and stand in any file.
The engine files here are made up."""
from types import SimpleNamespace

from common import Case, POB, app, build, live, nothing_wrong
import gearplan
import gems
import lookout
import progress
import stage

SNIPER, BUFF, HERALD = "Made-up Sniper", "Made-up Rune Buff", "Made-up Herald"


def effect(key, name, costs, *kinds, more=""):
    """costs: {gem level: Spirit or None}."""
    types = " ".join(f"[SkillType.{kind}] = true," for kind in kinds)
    return (f'skills["{key}"] = {{\n\tname = "{name}",\n{more}\tskillTypes = {{ {types} }},\n\tlevels = {{\n'
            + "".join(f"\t\t[{n}] = {{ levelRequirement = {n}, " + (f"spiritReservationFlat = {cost}, " if cost else "") + "},\n" for n, cost in costs.items()) + "\t},\n}\n")


def gem(name, own, kind="Buff"):
    return f'\t["Metadata/{own}"] = {{\n\t\tname = "{name}",\n\t\tgrantedEffectId = "{own}",\n\t\tgemType = "{kind}",\n\t\tnaturalMaxLevel = 20,\n\t}},\n'


SAME = dict.fromkeys(range(1, 21), 30)
TAKES, EACH = "HasReservation", "MultipleReservation"
ACTIVE = (effect("SniperPlayer", SNIPER + " Minion", {1: 90, 2: 65, 7: 35}, TAKES, EACH) + effect("SpectrePlayer", "Spectre: {0} ", dict.fromkeys(range(1, 21), 50), TAKES, EACH)
          + effect("WarriorPlayer", "Made-up Warrior Minion", {1: 60, 7: 23}, TAKES, EACH, more='\tfromItem = true,\n\t-- { "first_X_minions_have_0_base_spirit_reservation", 2 },\n')
          + effect("HeraldPlayer", HERALD, SAME, TAKES) + effect("CursePlayer", "Made-up Curse Aura", {1: None}, TAKES) + effect("BoltPlayer", "Made-up Bolt", {1: None}))
OTHER = effect("BuffPlayer", BUFF, SAME, TAKES) + effect("GiftPlayer", "Made-up Gift", {1: None}, TAKES, more="\tfromItem = true,\n")
GEMS = "return {\n" + "".join((gem(SNIPER, "SniperPlayer", "Minion"), gem("Spectre: {0}", "SpectrePlayer", "Minion"), gem("Made-up Warrior", "WarriorPlayer", "Minion"), gem(HERALD, "HeraldPlayer"),
                               gem("Made-up Curse Aura", "CursePlayer"), gem("Made-up Bolt", "BoltPlayer", "Spell"), gem(BUFF, "BuffPlayer"), gem("Made-up Gift", "GiftPlayer"))) + "}\n"
MONSTERS = "".join(f'minions["Metadata/{n}"] = {{\n\tname = "{name}",\n\tspectreReservation = {cost},\n}}\n' for n, (name, cost) in enumerate((("Made-up Ghoul", 90), ("Made-up Twin", 40), ("Made-up Twin", 60))))


class Spirit(Case):
    def setUp(self):
        super().setUp()
        self.fake_engine()
        (live.ENGINE / "Data/Skills").mkdir(parents=True)
        for file, text in (("Skills/act_int", ACTIVE), ("Skills/other", OTHER), ("Gems", GEMS), ("Spectres", MONSTERS)):
            (live.ENGINE / f"Data/{file}.lua").write_text(text, encoding="utf-8")
        app.forget()
        self.addCleanup(app.forget)

    def plan(self, name, level=7, spec=None, measured=True):
        mine = {"name": name, "level": level, "support": False} | ({"spec": spec} if spec else {})
        stats = {"Spirit": 100, "SpiritUnreserved": 30} if measured else {}
        b = SimpleNamespace(skills=[{"gems": [mine], "enabled": True}], gem=lambda name: mine, group=lambda name: None, stats=stats, usable=stats, unsure=None, measured=measured, level=20, facts={"level": 20, "stats": stats, "gear": []})
        return gearplan.gem_plan(b, "now", 20, None, False)[0][0], gearplan.spirit_plan(b, "now", 20, None, False)

    def test_a_minion_and_a_buff_take_spirit(self):
        for name, cost, text in ((HERALD, 30, "Takes 30 Spirit."), (BUFF, 30, "Takes 30 Spirit."), (SNIPER, 35, "Takes 35 Spirit for each minion at gem level 7."),
                                 ("Made-up Warrior", 23, "Takes 23 Spirit for each minion at gem level 7. The first 2 are free.")):
            with self.subTest(name):
                gem_, spirit = self.plan(name)
                self.assertEqual((gem_["spirit"], gem_["spirit_text"]), (cost, text))
                self.assertIn(f"set aside {cost} Spirit", gem_["why"])
                self.assertEqual([(s["name"], s["spirit"]) for s in spirit["skills"]], [(name, cost)])
                self.assertEqual(spirit["need"], 70)                 # his own need still comes from the engine

    def test_the_cost_belongs_to_the_level_of_the_gem(self):
        self.assertEqual([self.plan(SNIPER, n)[0]["spirit"] for n in (1, 2, 7)], [90, 65, 35])

    def test_a_spectre_costs_what_its_monster_costs(self):
        for name, spec in (("Summon Spectre", "Spectre: Made-up Ghoul"), ("Spectre: Made-up Ghoul", None)):
            self.assertEqual(self.plan(name, spec=spec)[0]["spirit"], 90)
        for name, spec in (("Summon Spectre", "Spectre: Made-up Twin"), ("Summon Spectre", "Summon Spectre"), ("Spectre: {0}", None)):
            with self.subTest(spec=spec):
                gem_ = self.plan(name, spec=spec)[0]
                self.assertIsNone(gem_["spirit"])
                self.assertIn("depends on the monster", gem_["spirit_text"])
                self.assertIn("depends on the monster", gem_["why"])

    def test_what_is_not_known_is_said(self):
        self.assertIn("not known here", self.plan("Made-up Curse Aura")[0]["spirit_text"])
        self.assertIn("depends on the gem level", self.plan(SNIPER, 9)[0]["spirit_text"])
        for name in ("Made-up Bolt", "Made-up Gift", "Unheard-of Gem"):
            with self.subTest(name):
                gem_ = self.plan(name)[0]
                self.assertEqual((gem_["spirit"], gem_["spirit_text"]), (None, None))

    def test_before_it_is_measured(self):
        for name, text in ((HERALD, "need 30 Spirit"), (SNIPER, "need at least 35 Spirit"), ("Made-up Warrior", "need at least 0 Spirit"), ("Made-up Curse Aura", "need at least 0 Spirit")):
            with self.subTest(name):
                self.assertIn(text, self.plan(name, measured=False)[1]["text"])

    def facts(self, *gems, have=0, free=0, level=45, gear=()):
        """A measured build. gems: (name, what the engine set aside, more of the gem)."""
        return {"level": level, "class": "Witch", "ascendancy": None, "main_skill": "Made-up Bolt", "main_kind": "spell", "gear": list(gear), "warnings": [], "unread": [], "words": stage.words("spell"),
                "stats": {"Spirit": have, "SpiritUnreserved": free, "AverageDamage": 100, "TotalDPS": 100, "FireResist": 75, "ColdResist": 75, "LightningResist": 75},
                "skills": [{"main": True, "enabled": True, "gems": [{"name": "Made-up Bolt", "level": 1}]}] + [{"enabled": True, "gems": [{"name": name, "level": 7, "booked": booked, "support": False} | more]} for name, booked, more in gems]}

    UNKNOWN = ("Summon Spectre", 50, {})
    CHOSEN = ("Summon Spectre", 90, {"spec": "Spectre: Made-up Ghoul", "monster": 90})

    def test_an_unknown_cost_is_never_enough(self):
        """The engine's stand-in of 50 fits into the 60 of the campaign, and into any Spirit he has. Both prove nothing."""
        for facts in (self.facts(self.UNKNOWN, free=-50), self.facts(self.UNKNOWN, have=100, free=50), self.facts(("Made-up Curse Aura", None, {"level": 1}), have=100, free=100),
                      self.facts((HERALD, 30, {}), self.UNKNOWN, free=-80), self.facts(("Summon Spectre", 50, {"spec": "Spectre: Made-up Ghoul"}), have=100, free=50)):
            found = stage.spirit(facts)
            with self.subTest(found["text"]):
                self.assertFalse(found["sure"])
                self.assertIn(f"{found['open'][0]} takes Spirit.", found["text"])
                self.assertNotIn("that is enough", found["text"])
                self.assertEqual((stage.judge(facts)[1], stage.judge(facts)[2]), ([], [found["text"]]))
        self.assertIn("does not say which one", stage.spirit(self.facts(self.UNKNOWN))["text"])
        self.assertIn("Your other buffs need 30.", stage.spirit(self.facts((HERALD, 30, {}), self.UNKNOWN, free=-80))["text"])

    def test_what_is_known_can_be_too_much_alone(self):
        found = stage.spirit(self.facts((HERALD, 90, {}), self.UNKNOWN, free=-140))
        self.assertEqual((found["sure"], found["short"], found["need"]), (True, 30, 90))
        self.assertIn("at least 90, and what Summon Spectre takes comes on top", found["text"])

    def test_a_sceptres_base_is_not_a_campaign_reward(self):
        gear = ({"base": "Made-up Sceptre", "base_spirit": 100, "mods": ["+30 to Spirit"]},)
        facts = self.facts(self.CHOSEN, have=130, free=-80, level=61, gear=gear)
        self.assertFalse(stage.spirit(facts)["sure"])
        self.assertIn("With the three quests for Spirit it would be 230. Check your character panel", stage.spirit(facts)["text"])
        self.assertNotIn("is enough", stage.spirit(facts)["text"])
        b = SimpleNamespace(skills=facts["skills"], stats=facts["stats"], facts=facts, measured=True, level=61)
        plan = gearplan.spirit_plan(b, "now", 61, None, False)
        self.assertFalse(plan["sure"])
        self.assertIn("Check your character panel", plan["text"])
        self.assertNotIn("is enough", plan["text"])

    def test_even_all_quests_cannot_cover_a_large_sceptre_shortage(self):
        facts = self.facts(have=100, free=-140, level=61, gear=({"base_spirit": 100, "mods": []},))
        self.assertEqual((stage.spirit(facts)["sure"], stage.spirit(facts)["short"]), (True, 40))

    def test_a_chosen_monster_counts(self):
        self.assertEqual(stage.spirit(self.facts(self.CHOSEN, free=-90))["short"], 30)
        self.assertIsNone(stage.spirit(self.facts(self.CHOSEN, have=100, free=10)))
        twin = {"name": "Summon Spectre", "level": 7, "spec": "Spectre: Made-up Twin", "monster": 60}      # the name alone would not say which of the two
        self.assertEqual(stage.gem_spirit(twin)["spirit"], 60)

    def test_only_what_is_on_and_his_own(self):
        off = self.facts(self.UNKNOWN, have=100, free=100)
        for change in ({"enabled": False}, {"granted": True}):
            self.assertIsNone(stage.spirit(off | {"skills": [off["skills"][0], off["skills"][1] | change]}))
        off["skills"][1]["gems"][0]["off"] = True
        self.assertIsNone(stage.spirit(off))

    def test_the_file_with_the_name_of_the_monster(self):
        """The engine calls the gem Summon Spectre, whatever the file does."""
        facts = {"level": 45, "skills": [{"gems": [{"name": "Summon Spectre", "level": 3}]}], "gear": []}
        file = build().replace('<SkillSet id="1"/></Skills>', '<SkillSet id="1"><Skill><Gem nameSpec="Spectre: Made-up Ghoul" level="3" enabled="false"/></Skill></SkillSet></Skills>')
        self.assertTrue(stage.describe(facts, file, {})["skills"][0]["gems"][0].get("off"))

    def test_planner_says_the_same(self):
        for facts, sure, short, said in ((self.facts(self.UNKNOWN, free=-50), False, 0, "not say which one"), (self.facts(self.UNKNOWN, have=100, free=50), False, 0, "You have 100."),
                                         (self.facts((HERALD, 90, {}), self.UNKNOWN, free=-140), True, 90, "at least 30 are missing"), (self.facts(self.CHOSEN, free=-90), True, 90, "30 are missing")):
            with self.subTest(said):
                b = SimpleNamespace(skills=facts["skills"], stats=facts["stats"], facts=facts, measured=True, level=45)
                got = gearplan.spirit_plan(b, "now", 45, None, False)
                self.assertEqual((got["sure"], got["short"]), (sure, short))
                self.assertIn(said, got["text"])
                self.assertNotIn("is enough", got["text"])
        self.assertIn("d.spirit?.open?.length", (POB / "app.html").read_text(encoding="utf-8"))

    def page(self, facts):
        self.swap(stage, "measure", lambda *_: facts)
        self.swap(stage, "confirm", lambda *_: None)
        self.swap(stage, "worn", nothing_wrong)
        self.swap(stage, "wearing", lambda *_: (facts["stats"], None))
        for name in ("enemy", "pick_guide"):
            self.swap(progress, name, lambda *_: None)
        path = live.STATE / "made up.xml"
        path.write_text(build(str(facts["level"])), encoding="utf-8")
        return str(path)

    def test_tracker_farming_and_what_to_look_for(self):
        path = self.page(self.facts(self.UNKNOWN, have=100, free=50, level=70))
        row = next(r for r in progress.report(path)["rows"] if r["id"] == "spirit")
        self.assertEqual((row["need"]["value"], row["status"]), (None, None))
        self.assertIn("how much your buffs need is not known", row["sentence"])
        farm = progress.farming(path)
        self.assertEqual([c["ok"] for c in farm["checks"] if c["what"] in ("build", "spirit")], [True, None])
        self.assertIsNone(lookout.read(path)["spirit"])

    def test_a_check_without_an_answer_is_no_doubt_about_spirit(self):
        """The engine does not say what he can wear. Tracker says so, but his Spirit is known and enough."""
        path = self.page(self.facts((HERALD, 90, {}), have=100, free=10, level=70))
        good = next(r for r in progress.report(path)["rows"] if r["id"] == "spirit")
        self.swap(stage, "worn", lambda *_: None)
        got = progress.report(path)
        row = next(r for r in got["rows"] if r["id"] == "spirit")
        self.assertIn(stage.UNCHECKED, " ".join(got["unusable"]))
        self.assertIsNotNone(good["status"])
        self.assertEqual((row["status"], row["note"], row["sentence"]), (good["status"], good["note"], good["sentence"]))

    def test_an_item_that_gives_spirit(self):
        """Taking it off is never called safe while only the game knows how much he has free."""
        slot, place = next((s, d["worn"][0]) for s, d in lookout.DATA["slots"].items() if s in lookout.SLOTS and len(d["worn"]) == 1)
        base = {"level": 1, "implicit": "", "str": 0, "dex": 0, "int": 0}
        facts = {"checked": True, "why_unknown": None, "level": 45, "attributes": dict.fromkeys(lookout.ATTRIBUTES, (50, 10)), "worn": {place: {"name": "Made-up Item", "base": base, "why_not": None, "gives": lookout.gives(["+30 to Spirit"])}}}
        for spirit, open_, now, said in ((None, True, False, "You lose 30 Spirit"), (-10, False, False, "40 Spirit short"), (100, False, True, "")):
            with self.subTest(said):
                got = lookout.swap(facts | {"spirit": spirit, "spirit_open": open_}, base, slot)
                self.assertEqual(got["now"], now)
                self.assertIn(said, " ".join(got["why"]))
        for facts in (self.facts(self.UNKNOWN, have=100, free=50), self.facts((HERALD, 30, {}), free=-30)):      # an unknown gem, or a file without the campaign
            self.assertTrue(lookout.read(self.page(facts))["spirit_open"])

    def test_tracker_when_the_known_part_is_too_much(self):
        path = self.page(self.facts((HERALD, 130, {}), self.UNKNOWN, free=-180, level=70))
        got = progress.report(path)
        row = next(r for r in got["rows"] if r["id"] == "spirit")
        self.assertEqual((row["need"]["value"], row["status"]), (130, "behind"))
        self.assertIn("at least 130", got["fix_first"][0]["text"])
        self.assertEqual(lookout.read(path)["spirit"], -30)

    def test_skills_promises_no_room(self):
        self.assertEqual(gems.missing({"SpiritUnreserved": 50}, {"SpiritUnreserved": 20}, None, {"Summon Spectre": ("", 50)}), ["once you know how much Spirit Summon Spectre takes"])
        self.assertEqual(gems.missing({"SpiritUnreserved": 50}, {"SpiritUnreserved": 50}, None, {"Summon Spectre": ("", 50)}), [])
        me = {"main": {"at": 1}, "groups": [{"at": 2, "skill": "Summon Spectre"}], "open": {"Summon Spectre": ("", 50)}}
        self.assertEqual(gems.spirit_idea(me, {"base": {"1": {"SpiritUnreserved": -20}}, "trials": {"off 2": {"SpiritUnreserved": 30}}}, False), [])

    def test_the_page_shows_it(self):
        """Also for a gem he has and that is not raised now. Such a row names no place and no price."""
        page = (POB / "app.html").read_text(encoding="utf-8")
        self.assertIn('g.spirit_text?div("small",g.spirit_text)', page)
        kept = page[page.index("gems:[...(d.gems||[]),...(d.supports||[])].filter("):]
        self.assertIn("g.spirit_text||", kept[:kept.index("jewels:")])
        self.assertIn("(!g.have||g.level_aim>g.level_now)", page)
        self.assertIn("buy(g)?cost(g.cost):null", page)
        gem_, _ = self.plan(SNIPER, 20)                      # a gem that is as high as his level allows, or higher, still says it
        self.assertTrue(gem_["have"] and gem_["level_aim"] <= gem_["level_now"] and gem_["spirit_text"])
