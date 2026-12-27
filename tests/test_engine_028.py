"""Path of Building 0.28 renamed item types and lists fewer weights. The engine files and answers here are made up."""
import json
from types import SimpleNamespace

from common import Case, live
import gearplan
import market


def base(name, kind, sub=None, level=1, **needs):
    extra = f'\tsubType = "{sub}",\n' if sub else ""
    asks = "".join(f"{a} = {n}, " for a, n in needs.items())
    return f'itemBases["Metadata/{name}"] = {{\n\tname = "{name}",\n\ttype = "{kind}",\n{extra}\ttags = {{ default = true, }},\n\treq = {{ level = {level}, {asks}}},\n}}\n'


NEW = "".join((base("Made-up Tower Shield", "Tower Shield", "Armour"), base("Made-up Crest Shield", "Crest Shield", "Armour/Energy Shield"),
               base("Made-up Targe", "Targe", "Armour/Evasion"), base("Made-up Fine Targe", "Targe", "Armour/Evasion", level=60, str=40, dex=40),
               base("Made-up Buckler", "Buckler", "Evasion"), base("Made-up Fine Buckler", "Buckler", "Evasion", level=60, dex=80),
               base("Made-up Quarterstaff", "Quarterstaff", level=40, dex=50), base("Made-up Staff", "Staff", level=50)))
OLD = "".join((base("Made-up Tower Shield", "Shield", "Armour"), base("Made-up Buckler", "Shield", "Evasion").replace("default = true", "default = true, buckler = true"), base("Made-up Fine Buckler", "Shield", "Evasion", level=60, dex=80),
               base("Made-up Quarterstaff", "Staff", "Warstaff", level=40, dex=50), base("Made-up Staff", "Staff", level=50)))
ENGINE, NOTHING = live.engine, "Path of Building gave me no modifier to search for"


class Types(Case):
    def files(self, text):
        self.fake_engine()
        self.swap(live, "engine", ENGINE)
        folder = live.ENGINE / "Data/Bases"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "made-up.lua").write_text("local itemBases = ...\n\n" + text, encoding="utf-8")
        self.swap(market, "DATA", live.ENGINE / "Data")
        self.swap(gearplan, "DATA", live.ENGINE / "Data")
        for cache in (market.bases, gearplan.bases):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)

    def reply(self, **reply):
        self.swap(live, "patient", lambda *_: SimpleNamespace(stdout=json.dumps(reply)))


class NewTypes(Types):
    def setUp(self):
        super().setUp()
        self.files(NEW)

    def test_search_category_and_item_class(self):
        got = market.bases()
        for name in ("Made-up Tower Shield", "Made-up Targe", "Made-up Crest Shield"):
            self.assertEqual(market.category_of(got[name]), "armour.shield", name)
            self.assertIn("Shields", market.CLASSES[got[name]["kind"]], name)
        self.assertEqual(market.category_of(got["Made-up Buckler"]), "armour.buckler")
        self.assertEqual(market.category_of(got["Made-up Quarterstaff"]), "weapon.warstaff")
        self.assertIn("Quarterstaves", market.CLASSES[got["Made-up Quarterstaff"]["kind"]])

    def test_an_empty_hand_with_a_quarterstaff_skill_looks_for_quarterstaves(self):
        self.swap(market, "weapons_for", lambda _: ["Quarterstaff"])
        kind, name = market.empty_hand("Weapon 1", "Made-up Strike", None)
        self.assertEqual((kind, name), ("Staff", "Made-up Quarterstaff"))
        self.assertEqual(market.typical_base("Staff"), "Made-up Staff")

    def test_worn_items_keep_the_names_the_crafting_rules_know(self):
        self.reply(ok=True, result={"items": [{"kind": "Tower Shield", "sub": "Armour"}, {"kind": "Buckler", "sub": "Evasion"}, {"kind": "Quarterstaff"}, {"kind": "Bow"}]})
        self.assertEqual([(i["kind"], i.get("sub")) for i in live.engine("parts")["items"]],
                         [("Shield", "Armour"), ("Shield", "Evasion"), ("Staff", "Warstaff"), ("Bow", None)])

    def test_no_weights_is_not_a_broken_copy(self):
        self.reply(ok=False, error="host.lua:515: Could not generate search, found no mods to search for")
        with self.assertRaisesRegex(market.Problem, NOTHING):
            market.engine("trade")

    def test_a_base_that_asks_for_nothing_stays_with_its_kind(self):
        def first(name, has):
            return gearplan.bases_for(SimpleNamespace(gear={"Weapon 2": {"base": name, "rarity": "RARE"}}), has, "Weapon 2", 80, False)[0]
        self.assertEqual(first("Made-up Buckler", {"str": 200, "dex": 40, "int": 40}), "Made-up Fine Buckler")
        self.assertEqual(first("Made-up Targe", {"str": 200, "dex": 40, "int": 40}), "Made-up Fine Targe")


class OldTypes(Types):
    def test_the_older_engine_reads_as_before(self):
        self.files(OLD)
        got = market.bases()
        self.assertEqual([market.category_of(got[n]) for n in ("Made-up Tower Shield", "Made-up Quarterstaff", "Made-up Staff")], ["armour.shield", "weapon.warstaff", "weapon.staff"])
        self.assertEqual(market.category_of(got["Made-up Buckler"]), "armour.buckler")          # as with 0.28.0
        self.assertEqual(market.typical_base("Staff", "Warstaff"), "Made-up Quarterstaff")
        self.reply(ok=True, result={"items": [{"kind": "Shield", "sub": "Armour"}, {"kind": "Staff", "sub": "Warstaff"}]})
        self.assertEqual([(i["kind"], i["sub"]) for i in live.engine("parts")["items"]], [("Shield", "Armour"), ("Staff", "Warstaff")])
