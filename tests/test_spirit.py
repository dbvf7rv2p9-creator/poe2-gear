"""What a skill gem takes of the Spirit, from the engine's own files: found by the gem's own effect, because that can have another name and stand in any file.
The engine files here are made up."""
from types import SimpleNamespace

from common import Case, POB, app, live
import gearplan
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

    def test_the_page_shows_it(self):
        self.assertIn("g.spirit_text", (POB / "app.html").read_text(encoding="utf-8"))
