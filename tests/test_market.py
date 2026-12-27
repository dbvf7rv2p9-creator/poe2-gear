"""A search asks for the item that was measured, says "enough" only when it does, and a damaged copy gets no answer.

The game data here is made up: a few item types and lines in the layout of the real files. No engine is needed."""
import json
import re
import unittest
import urllib.parse

from common import Case, POB, app, live
import craft
import gearplan
import market
import recipes

PAGE = (POB / "app.html").read_text(encoding="utf-8")
KINDS = ("explicit", "fractured", "desecrated", "crafted", "rune", "implicit", "enchant")
# number of the stat, words of the site, group, side, item types, tiers from the lowest: (level, line)
LINES = ((11, "#% increased Physical Damage", "Physical", "Prefix", "weapon", ((1, "(40-49)% increased Physical Damage"), (20, "(60-79)% increased Physical Damage"))),
         (12, "Adds # to # Lightning Damage", "FlatLightning", "Prefix", "weapon", ((1, "Adds 1 to (6-10) Lightning Damage"), (20, "Adds 1 to (20-30) Lightning Damage"))),
         (13, "Adds # to # Fire Damage", "FlatFire", "Prefix", "weapon", ((1, "Adds (5-9) to (9-15) Fire Damage"),)),
         (14, "# to Level of all Melee Skills", "Levels", "Suffix", "weapon", ((1, "+1 to Level of all Melee Skills"), (20, "+2 to Level of all Melee Skills"))),
         (15, "#% to Lightning Resistance", "ResistLightning", "Suffix", "ring", ((1, "+(6-10)% to Lightning Resistance"), (20, "+(16-20)% to Lightning Resistance"))),
         (16, "#% to Cold Resistance", "ResistCold", "Suffix", "ring", ((1, "+(6-10)% to Cold Resistance"), (20, "+(16-20)% to Cold Resistance"))),
         (17, "# to maximum Life", "Life", "Prefix", "ring", ((1, "+(10-19) to maximum Life"), (20, "+(30-39) to maximum Life"))))
BASES = (("Oak Club", "Two Hand Mace", "weapon", 16, None), ("Twig Club", "Two Hand Mace", "weapon", 1, None), ("Storm Ring", "Ring", "ring", 16, "+(20-30)% to Lightning Resistance"),
         ("Wool Cap", "Helmet", "armour", 10, None), ("Straw Hood", "Helmet", "armour", 10, None), ("Runeforged Wool Cap", "Helmet", "armour", 30, None))
UNIQUES = "return {\n[[\nMossbrow\nWool Cap\n+(30-50) to maximum Mana\n]],[[\nTwofold\nVariant: Old\nVariant: Current\n{variant:1}Wool Cap\n{variant:2}Straw Hood\n+(30-50) to maximum Mana\n]],\n}\n"


def lua(kind, stat, text):
    return f'{{\n["id"] = "{kind}.{stat}",\n["text"] = "{text}",\n["type"] = "{kind}",\n}},\n'


class Game(Case):
    """The made-up game data, as files where the engine would be."""

    def setUp(self):
        super().setUp()
        self.forget()
        self.addCleanup(self.forget)
        data = live.ENGINE / "Data"
        for folder in ("Bases", "Uniques", "StatDescriptions"):
            (data / folder).mkdir(parents=True)
        for name in ("ModItemExclusive", "ModRunes", "ModCorrupted", "ModVeiled", "ModJewel", "ModFlask", "ModCharm", "StatDescriptions/stat_descriptions", "RenamedBases_1_0"):
            (data / f"{name}.lua").write_text("return {}\n")
        (data / "FlavourText.lua").write_text('return {\n{ ["name"] = "Mossbrow", },\n{ ["name"] = "Nobase", },\n}\n')
        (data / "CurrencyNames.lua").write_text("return {\n" + "".join(f'\t["Metadata/Items/{place}/{n}"] = "{name}",\n' for n, (place, name) in enumerate((("Currency", "Divine Orb"), ("Currency", "Chaos Orb"), ("SoulCores", "Iron Rune"), ("Currency", "Liquid Envy")))) + "}\n")
        (data / "Gems.lua").write_text("return {\n" + "".join(f'\t["Made/{n}"] = {{\n\t\tname = "{name}",\n\t\tgemType = "{sort}",\n\t}},\n' for n, (name, sort) in enumerate((("Spark", "Spell"), ("Made-up Link", "Support"), ("Made-up Echo", "Support"), ("Made-up Echo", "Spell")))) + "}\n")
        (data / "Uniques/made-up.lua").write_text(UNIQUES)
        (data / "TradeSiteStats.lua").write_text("return {\n" + "".join(lua(kind, f"stat_{n}", words) for n, words, *_ in LINES for kind in KINDS) + "".join(lua(kind, "stat_18", "# to maximum Mana") for kind in KINDS)
                                                 + lua("pseudo", "pseudo_total_lightning_resistance", "+#% total to Lightning Resistance") + lua("pseudo", "pseudo_total_life", "+# total maximum Life") + "}\n")
        (data / "ModItem.lua").write_text("return {\n" + "".join(
            f'\t["{group}{i}"] = {{ type = "{side}", affix = "Made{n}up{i}", "{line}", statOrder = {{ {n} }}, level = {level}, group = "{group}", weightKey = {{ "{tag}", "default", }}, weightVal = {{ 1, 0 }}, tradeHashes = {{ [{n}] = {{ "{line}" }}, }} }},\n'
            for n, _, group, side, tag, tiers in LINES for i, (level, line) in enumerate(tiers)) + "}\n")
        (data / "Bases/made-up.lua").write_text("local itemBases = ...\n" + "".join(
            f'\nitemBases["{name}"] = {{\n\tname = "{name}",\n\ttype = "{kind}",\n\ttags = {{ default = true, {tag} = true, }},\n' + (f'\timplicit = "{own}",\n' if own else "") + f"\treq = {{ level = {level}, }},\n}}\n" for name, kind, tag, level, own in BASES))

    def forget(self):
        for thing in vars(market).values():
            if hasattr(thing, "cache_clear"):
                thing.cache_clear()

    BUILD = {"path": None, "level": 30, "league": "Standard"}


MUST = [{"text": "(40-49)% increased Physical Damage", "min": 40}, {"text": "Adds 1 to (6-10) Lightning Damage", "min": 3.5}, {"text": "+2 to Level of all Melee Skills", "min": 2}]
CLUB = {"slot": "Weapon 1", "base": "Oak Club", "item_level": 30, "level": 30, "must": MUST, "nice": [{"text": "Adds (5-9) to (9-15) Fire Damage", "min": 7}], "aim": {"base": "Oak Club", "must": MUST, "after": False}}


def ring(line, least):
    must = [{"text": line, "min": least}]
    return {"slot": "Ring 1", "base": "Storm Ring", "item_level": 30, "level": 30, "must": must, "nice": [], "aim": {"base": "Storm Ring", "must": must, "after": False}}


def asked(tier):
    return json.loads(urllib.parse.unquote(tier["url"].split("?q=")[1]))["query"]


def least(query, stat):
    """{kind: minimum} of one stat among what the search insists on."""
    return {f["id"].split(".")[0]: f["value"]["min"] for g in query["stats"] if g["type"] == "and" or g["value"]["min"] == 1 for f in g["filters"] if f["id"].endswith(f".stat_{stat}")}


class Advised(Game):
    """What was measured is what the search asks for."""

    def draft(self, need=CLUB, **more):
        return market.draft(need | more, build=self.BUILD)

    def test_every_version_asks_for_the_item_type_and_each_minimum(self):
        got = self.draft()
        self.assertEqual([t["name"] for t in got["tiers"]], ["budget", "good", "great"])
        for tier in got["tiers"]:
            query = asked(tier)
            with self.subTest(tier["name"]):
                self.assertEqual(query["type"], "Oak Club")
                for stat, floor in ((11, 40), (12, 3.5), (14, 2)):
                    found = least(query, stat)
                    self.assertIn("explicit", found)
                    self.assertGreaterEqual(min(found.values()), floor)
                self.assertTrue(tier["enough"])

    def test_the_cheapest_search_asks_for_nothing_more(self):
        budget, good = map(asked, self.draft()["tiers"][:2])
        self.assertNotIn("stat_13", json.dumps(budget))
        self.assertEqual(least(budget, 11)["explicit"], 40)
        self.assertIn("stat_13", json.dumps(good))

    def test_what_the_item_type_gives_by_itself_does_not_count(self):
        """A Storm Ring always has 20% lightning resistance. The advice counted 16% on top of it."""
        for tier in self.draft(ring("+(16-20)% to Lightning Resistance", 16))["tiers"]:
            found = least(asked(tier), 15)
            self.assertNotIn("implicit", found)
            self.assertNotIn("pseudo", json.dumps(asked(tier)))
            self.assertGreaterEqual(found["explicit"], 16)

    def test_he_can_loosen_it_and_then_it_no_longer_says_enough(self):
        first = self.draft()
        rows = {"must": first["must"], "nice": first["nice"], "aim": first["aim"], "only_base": first["only_base"]}
        self.assertTrue(all(t["enough"] for t in self.draft(**rows)["tiers"]))
        less = [first["must"][0] | {"min": 30}, *first["must"][1:]]
        off = [first["must"][0] | {"on": False}, *first["must"][1:]]
        moved = {"must": first["must"][1:], "nice": [first["must"][0], *first["nice"]]}
        for change in ({"must": less}, {"must": off}, moved, {"only_base": False}):
            with self.subTest(change=list(change)):
                self.assertFalse(any(t["enough"] for t in self.draft(**rows | change)["tiers"]))
        self.assertNotIn("type", asked(self.draft(**rows | {"only_base": False})["tiers"][0]))
        more = [first["must"][0] | {"min": 60}, *first["must"][1:]]
        self.assertTrue(all(t["enough"] for t in self.draft(**rows | {"must": more})["tiers"]))

    def test_a_line_the_site_does_not_know(self):
        must = [*MUST, {"text": "Your hat sings at dawn", "min": None}]
        got = self.draft(must=must, aim=CLUB["aim"] | {"must": must})
        self.assertEqual(got["unmatched"], ["Your hat sings at dawn"])
        self.assertFalse(any(t["enough"] for t in got["tiers"]))

    def test_a_line_that_only_special_crafting_gives(self):
        """The planner counted it, so the search asks for it. The page says why few items have it."""
        got = self.draft(ring("+2 to Level of all Melee Skills", 2))
        self.assertTrue(got["must"][0]["on"])
        self.assertIn("special crafting", got["must"][0]["note"])
        self.assertTrue(all(t["enough"] for t in got["tiers"]))

    def test_an_item_for_a_later_level(self):
        query = asked(self.draft(level=65)["tiers"][0])
        self.assertEqual(query["filters"]["req_filters"]["filters"]["lvl"]["max"], 65)
        query = asked(self.draft(level=12)["tiers"][0])
        self.assertEqual(query["filters"]["req_filters"]["filters"]["lvl"]["max"], 30)

    def test_a_minimum_between_two_numbers_is_explained(self):
        rows = self.draft()["must"]
        self.assertIn("middle", rows[1]["note"])
        self.assertIsNone(rows[0]["note"])

    def test_damaged_advice_is_refused(self):
        for aim in ({}, {"base": "No such club", "must": MUST}, {"base": ["Oak Club"], "must": MUST}, {"base": "Oak Club", "must": []}, {"base": "Oak Club", "must": ["x"]}, {"base": "Oak Club", "must": [{"text": "x", "min": "40"}]}, "x", 7):
            with self.subTest(aim=aim), self.assertRaises(market.Problem):
                self.draft(aim=aim)

    def test_a_search_without_advice_never_says_enough(self):
        self.swap(market, "slot_wants", lambda *_: (["#% increased Physical Damage"], ["Adds # to # Fire Damage"]))
        self.swap(market, "worn_base", lambda *_: ("Two Hand Mace", "Oak Club"))
        got = market.draft("Weapon 1", build=self.BUILD)
        self.assertFalse(any(t["enough"] for t in got["tiers"]))
        self.assertNotIn("type", asked(got["tiers"][0]))
        only = market.draft({"slot": "Weapon 1", "base": "Oak Club"}, build=self.BUILD)           # a link that knows the item type but no lines
        self.assertEqual([r["text"] for r in only["must"]], ["Increased Physical Damage"])


class NoSuggestion(Game):
    """Path of Building can have nothing to suggest. Then the search asks for the item type, says why, and he can name lines himself."""

    def nothing(self, base="Oak Club", kind="Two Hand Mace"):
        def none(*_):
            raise market.NoLines("Path of Building has no list of lines for clubs.")
        self.swap(market, "slot_wants", none)
        self.swap(market, "worn_base", lambda *_: (kind, base))
        return market.draft("Weapon 1", build=self.BUILD)

    def refused(self, words, **more):
        with self.assertRaisesRegex(market.Problem, words):
            market.draft({"slot": "Weapon 1", "base": "Oak Club", "must": [], "nice": []} | more, build=self.BUILD)

    def test_a_search_for_the_item_type(self):
        got = self.nothing()
        self.assertEqual((len(got["tiers"]), got["must"], got["nice"], got["why_no_link"]), (1, [], [], None))
        query = asked(got["tiers"][0])
        self.assertEqual(query["filters"]["type_filters"]["filters"]["category"]["option"], "weapon.twomace")
        self.assertEqual(query["filters"]["req_filters"]["filters"]["lvl"]["max"], 30)
        self.assertEqual((query["stats"], query["status"]["option"]), ([], "securable"))
        self.assertNotIn("type", query)
        self.assertIn("/Standard?", got["tiers"][0]["url"])
        self.assertFalse(got["tiers"][0]["enough"])
        self.assertIn("no list of lines", got["lines_note"])
        self.assertIn("item type only", got["lines_note"])

    def test_without_a_league_the_reason_stands_there(self):
        self.BUILD = self.BUILD | {"league": None}
        got = self.nothing()
        self.assertIsNone(got["tiers"][0]["url"])
        self.assertIn("league", got["why_no_link"])

    def test_every_line_switched_off(self):
        rows = market.draft({"slot": "Weapon 1", "base": "Oak Club", "must": MUST}, build=self.BUILD)["must"]
        got = market.draft({"slot": "Weapon 1", "base": "Oak Club", "must": [r | {"on": False} for r in rows]}, build=self.BUILD)
        self.assertTrue(got["tiers"][0]["url"])
        self.assertIn("switched on", got["lines_note"])
        got = market.draft(CLUB | {"must": [], "nice": []}, build=self.BUILD)
        self.assertEqual(asked(got["tiers"][0])["type"], "Oak Club")
        self.assertFalse(got["tiers"][0]["enough"])

    def test_he_names_a_line(self):
        for text in ("Increased Physical Damage", "#% increased Physical Damage", "increased physical damage", "physical damage", "55% increased Physical Damage", "  INCREASED physical  damage "):
            with self.subTest(text):
                got = market.draft({"slot": "Weapon 1", "base": "Oak Club", "must": [], "nice": [], "add": {"text": text, "min": 55}}, build=self.BUILD)
                self.assertEqual([(r["text"], r["min"], r["on"]) for r in got["must"]], [("Increased Physical Damage", 55, True)])
                self.assertEqual([least(asked(t), 11)["explicit"] for t in got["tiers"]], [55] * 3)          # his number counts in every search
                self.assertIsNone(got["lines_note"])

    def test_the_number_can_stand_in_the_line_or_be_left_out(self):
        need = {"slot": "Weapon 1", "base": "Oak Club", "must": [], "nice": []}
        got = market.draft(need | {"add": {"text": "55% increased Physical Damage"}}, build=self.BUILD)
        self.assertEqual(got["must"][0]["min"], 55)
        got = market.draft(need | {"add": {"text": "Increased Physical Damage", "min": None}}, build=self.BUILD)
        self.assertTrue(got["must"][0]["on"])
        self.assertIn(got["must"][0]["min"], (40, 60))

    def test_beside_lines_that_are_there(self):
        first = market.draft(CLUB, build=self.BUILD)
        got = market.draft(CLUB | {"must": first["must"], "nice": first["nice"], "add": {"text": "Added Fire Damage (average)", "min": 9}} | {"nice": []}, build=self.BUILD)
        self.assertEqual(got["must"][:3], first["must"])
        self.assertTrue(all(least(asked(t), 13)["explicit"] == 9 and least(asked(t), 11)["explicit"] >= 40 and t["enough"] for t in got["tiers"]))
        again = market.draft(CLUB | {"must": got["must"], "nice": []}, build=self.BUILD)         # the page hands the answer back
        self.assertEqual([t["url"] for t in again["tiers"]], [t["url"] for t in got["tiers"]])

    def test_what_is_refused(self):
        self.refused("don't know a line", add={"text": "sings at dawn"})
        self.refused("don't know a line", add={"text": "<img src=x>"})
        self.refused("Oak Club can't normally have", add={"text": "# to maximum Life"})
        self.refused("Oak Club can't normally have", add={"text": "life"})
        self.refused("Oak Club can't normally have", add={"text": "Cold Resistance"})          # the name of a line that others have
        self.refused("already", must=MUST, add={"text": "Increased Physical Damage"})
        self.refused("already", nice=[MUST[0]], add={"text": "Increased Physical Damage"})
        self.refused("Several lines", add={"text": "damage"})
        self.refused("too long", add={"text": "life " * 100})
        self.refused("Type the line", add={"text": "  "})
        for bad in ("5", True, float("nan"), float("inf"), -3, [], 1e9):
            self.refused("minimum", add={"text": "Increased Physical Damage", "min": bad})
        for bad in ("x", 7, [], {}, {"text": 7}, {"text": None}):
            self.refused("Type the line", add=bad)

    def test_the_lines_to_pick_from(self):
        got = self.nothing()
        self.assertEqual(got["can_add"], ["Added Fire Damage (average)", "Added Lightning Damage (average)", "Increased Physical Damage", "Level of all Melee Skills"])
        for name in got["can_add"]:
            self.assertEqual(market.draft({"slot": "Weapon 1", "base": "Oak Club", "must": [], "add": {"text": name}}, build=self.BUILD)["must"][0]["text"], name)

    def test_a_line_that_lowers_something_is_asked_for_the_right_way(self):
        """The site calls it 'increased Attribute Requirements', but what an item gets is less of it."""
        data = live.ENGINE / "Data"
        text = (data / "TradeSiteStats.lua").read_text()
        (data / "TradeSiteStats.lua").write_text(text[:-2] + lua("explicit", "stat_19", "#% increased Attribute Requirements") + "}\n")
        text = (data / "ModItem.lua").read_text()
        (data / "ModItem.lua").write_text(text[:-2] + '\t["Req1"] = { type = "Suffix", affix = "of Ease", "(15-20)% reduced Attribute Requirements", statOrder = { 9 }, level = 1, group = "Req", weightKey = { "weapon", "default", }, weightVal = { 1, 0 }, tradeHashes = { [19] = { "(15-20)% reduced Attribute Requirements" }, } },\n}\n')
        self.forget()
        self.assertIn("Reduced Attribute Requirements", self.nothing()["can_add"])
        got = market.draft({"slot": "Weapon 1", "base": "Oak Club", "must": [], "add": {"text": "Reduced Attribute Requirements", "min": 15}}, build=self.BUILD)
        self.assertEqual(got["must"][0]["text"], "Reduced Attribute Requirements")
        self.assertEqual(asked(got["tiers"][0])["stats"][0]["filters"][0], {"id": "explicit.stat_19", "value": {"max": -15}})
        for text in ("15% reduced Attribute Requirements", "-15% increased Attribute Requirements", "reduced attribute requirements 15", "attribute requirements"):
            with self.subTest(text=text):
                got = market.draft({"slot": "Weapon 1", "base": "Oak Club", "must": [], "add": {"text": text, "min": 15}}, build=self.BUILD)
                self.assertEqual(asked(got["tiers"][0])["stats"][0]["filters"][0], {"id": "explicit.stat_19", "value": {"max": -15}})
        for text in ("15% increased Attribute Requirements", "-15% reduced Attribute Requirements"):
            self.refused("other way round: Reduced Attribute Requirements", add={"text": text})
        row = got["must"][0]
        self.refused("from 0 to 1,000,000", must=[row | {"min": -15}])
        edited = market.draft(CLUB | {"must": [row | {"min": 25}], "nice": []}, build=self.BUILD)
        for tier in edited["tiers"]:
            self.assertEqual(asked(tier)["stats"][0]["filters"][0]["value"], {"max": -25})

    def test_he_never_gets_the_opposite(self):
        for text in ("55% reduced Physical Damage", "#% reduced Physical Damage", "-55% increased Physical Damage", "-55 physical damage", "  55% REDUCED physical damage"):
            for least_ in (None, 40):
                with self.subTest(text=text, least=least_):
                    self.refused("other way round: Increased Physical Damage", add={"text": text, "min": least_})
        self.refused("don't know a line", add={"text": "reduced physical damage"})
        self.assertEqual(market.named("Adds 3 to 7 Fire Damage", "Oak Club")[0], "Added Fire Damage (average)")

    def test_he_never_gets_another_line(self):
        self.refused("plain number, not a percentage", add={"text": "3% to Level of all Melee Skills"})
        self.refused("is a percentage", add={"text": "55 increased Physical Damage"})
        local = any("(Local)" in market.site()[0][stat]["text"] for stat in market.resolve("#% increased Physical Damage", "Oak Club")["stats"])
        self.refused("line counts for", add={"text": f"55% increased Physical Damage ({'Global' if local else 'Local'})"})
        for text in ("Adds 7 to 3 Fire Damage", "Adds 7 TO 3 Fire Damage", "Adds +7 to +3 Fire Damage"):
            with self.subTest(text=text):
                self.refused("first number is higher", add={"text": text})
        self.refused("which number", add={"text": "physical damage 35 70"})
        for text in ("9999999999999999999% increased Physical Damage", "2000000% increased Physical Damage"):
            self.refused("too large", add={"text": text})

    def test_a_changed_minimum_is_checked(self):
        rows = market.draft(CLUB, build=self.BUILD)["must"]
        for bad in (-8, 2e6):
            self.refused("from 0 to 1,000,000", must=[rows[0] | {"min": bad}])
        got = market.draft(CLUB | {"must": [rows[0] | {"min": 0}], "nice": []}, build=self.BUILD)
        self.assertEqual(got["must"][0]["min"], 0)

    def test_added_and_edited_minimums_refuse_the_same_bad_values(self):
        line = "Increased Physical Damage"
        seed = market.draft(CLUB | {"must": [], "nice": [], "add": {"text": line, "min": 40}}, build=self.BUILD)["must"][0]
        for bad in (-0.1, 1_000_001, True, float("inf"), 10**400):
            with self.subTest(value=bad):
                with self.assertRaises(market.Problem) as added:
                    market.added({"text": line, "min": bad}, "Oak Club", 30, [])
                with self.assertRaises(market.Problem) as edited:
                    market.wants_rows([seed | {"min": bad}], "Oak Club", 30)
                self.assertEqual(str(added.exception), str(edited.exception))
        for good in (0, 0.5, 1_000_000):
            with self.subTest(value=good):
                self.assertEqual(market.wants_rows([seed | {"min": good}], "Oak Club", 30)[0]["min"], good)

    def test_the_true_reason(self):
        def why(base, listed):
            (live.ENGINE / "Data/QueryMods.lua").write_text('return {\n\t["Explicit"] = {\n' + "".join(f'\t\t["{stat}"] = {{\n\t\t\t["{key}"] = {{\n\t\t\t}},\n\t\t}},\n' for stat, key in listed) + '\t},\n\t["Rune"] = {\n\t\t["17"] = {\n\t\t\t["Buckler"] = {\n\t\t\t},\n\t\t},\n\t},\n}\n')
            self.forget()
            return market.no_lines(base)
        with (live.ENGINE / "Data/Bases/made-up.lua").open("a") as file:
            for name, kind in (("Hide Buckler", "Buckler"), ("Long Stick", "Quarterstaff"), ("Big Wall", "Tower Shield")):
                file.write(f'\nitemBases["{name}"] = {{\n\tname = "{name}",\n\ttype = "{kind}",\n\ttags = {{ default = true, ring = true, }},\n\treq = {{ }},\n}}\n')
        self.assertIn("no list of lines for bucklers", why("Hide Buckler", [("15", "Ring")]))
        self.assertIn("no list of lines for quarterstaves", why("Long Stick", [("99", "Quarterstaff")]))          # 0.28.0 has a few there that no normal one can have
        self.assertIn("no list of lines for shields", why("Big Wall", [("15", "Ring")]))
        for base, listed in (("Hide Buckler", [("15", "Buckler")]), ("Oak Club", []), (None, [])):                  # there is a list, or I can't tell
            self.assertNotIn("no list", why(base, listed))

    def test_a_missing_file_does_not_end_the_search(self):
        self.swap(market, "worn_base", lambda *_: ("Two Hand Mace", "Oak Club"))
        got = market.draft("Weapon 1", build=self.BUILD)
        self.assertTrue(got["tiers"][0]["url"])
        self.assertIn("file is missing", got["lines_note"])

    def test_the_page_has_the_field(self):
        self.assertIn("add:{text:", PAGE)
        self.assertIn('el("datalist"', PAGE)
        self.assertIn("d.lines_note", PAGE)
        self.assertNotIn("Name what you need instead", PAGE + live.NO_LIST)


class Links(Game):
    """Every way from advice to the market carries what the advice is about."""

    def test_an_aim_carries_what_was_measured(self):
        mod = {"text": "(40-49)% increased Physical Damage", "lines": ["(40-49)% increased Physical Damage"], "side": "Prefix", "group": "Physical"}
        self.swap(gearplan, "nice_lines", lambda *_: ([], []))
        search = gearplan.aim_of(None, {"slot": "Weapon 1", "base": "Oak Club", "mods": [mod]}, "next", 40)["search"]
        self.assertEqual((search["base"], search["level"], search["aim"]["base"], search["aim"]["must"]), ("Oak Club", 40, "Oak Club", [{"text": mod["text"], "min": 40}]))
        self.assertEqual(gearplan.slot_links("Weapon 1", {"recipe": None}, search)[0]["search"], search)
        self.assertNotIn("search", gearplan.slot_links("Weapon 1", {"recipe": None})[0])

    def test_a_minimum_counts_as_the_site_counts_it(self):
        for text, low in (("Adds 1 to (6-10) Lightning Damage", 3.5), ("+(16-20)% to Cold Resistance", 16), ("(20-30)% chance to gain Onslaught for 4 seconds on Kill", 20), ("+(1.5-2)% to Critical Hit Chance", 1.5), ("Cannot be Frozen", None)):
            with self.subTest(text):
                self.assertEqual(gearplan.ask_for({"text": text})["min"], low)

    def test_craft_links_carry_the_item_type(self):
        got = craft.to_market({"kind": "Two Hand Mace", "base": "Oak Club", "slot": ""})
        self.assertEqual((got["id"], got["search"]["base"]), ("Weapon 1", "Oak Club"))
        self.assertIsNone(craft.to_market({"kind": "Jewel", "base": "Ruby", "slot": ""})["id"])            # the market page has no place for it

    def test_a_recipe_carries_its_result(self):
        for recipe in recipes.RECIPES:
            if recipe["id"].endswith("-budget") and recipe["id"] != "bow-budget":
                with self.subTest(recipe["id"]):
                    self.assertNotIn("level", recipe["finished"])          # the search asks for what he can wear at his level, not at the item level
                    self.assertEqual(recipe["finished"]["item_level"], recipe["item_level"])
                    self.assertTrue(recipe["finished"]["must"])
                    self.assertIn(recipe["finished"]["base"], recipe["bases"])

    def test_what_a_recipe_always_gives_is_in_every_search(self):
        sure = market.draft({"slot": "Ring 1", "base": "Storm Ring", "item_level": 30, "must": [{"text": "# to maximum Life", "min": 30, "sure": True}], "nice": []}, build=self.BUILD)
        loose = market.draft({"slot": "Ring 1", "base": "Storm Ring", "item_level": 30, "must": [{"text": "# to maximum Life", "min": 30}], "nice": []}, build=self.BUILD)
        self.assertEqual([t["rows"][0]["min"] for t in sure["tiers"]][:2], [30, 30])
        self.assertEqual(loose["tiers"][0]["rows"][0]["min"], 10)
        for recipe in recipes.RECIPES:
            self.assertEqual([m["sure"] for m in recipe["finished"]["must"]], [m["min"] is not None for m in recipe["finished"]["must"]])

    def test_one_line_of_each_set(self):
        """A recipe that starts from a damage line and a resistance never compares with a ring that has two resistances only."""
        nice = [{"text": "# to maximum Mana", "of": "damage"}, {"text": "#% to Lightning Resistance", "of": "resistance"}]
        life = {"slot": "Ring 1", "base": "Storm Ring", "item_level": 30, "must": [{"text": "# to maximum Life", "min": 30}]}
        sets = lambda got: [[(g["value"]["min"], len(g["filters"])) for g in asked(t)["stats"] if g["type"] == "count"] for t in got["tiers"]]
        got = market.draft(life | {"nice": nice}, build=self.BUILD)
        on = sum(r["on"] for r in got["nice"])
        self.assertEqual(sets(got), [[(1, 1)] * on] * 3)
        again = market.draft(life | {"must": got["must"], "nice": got["nice"]}, build=self.BUILD)         # as the page hands it back
        self.assertEqual(sets(again), sets(got))
        moved = market.draft(life | {"must": [], "nice": [*nice, {"text": "# to maximum Life"}]}, build=self.BUILD)         # he switched Life to "nice to have"
        self.assertEqual([[g[0] for g in tier] for tier in sets(moved)], [[1] * (on + 1)] * 3)
        for tier in sets(moved) + sets(market.draft(life | {"must": [], "nice": [n | {"of": ""} for n in nice]}, build=self.BUILD)):
            self.assertTrue(all(least <= there for least, there in tier), tier)                 # a search that something can match
        ring = next(r for r in recipes.RECIPES if r["id"] == "ring-budget")["finished"]
        self.assertEqual({n["of"] for n in ring["nice"]}, {"damage", "resistance"})

    def test_an_item_type_without_a_category_is_named(self):
        """The site has no category for flasks, charms and traps, so the search must name the type, with a line and without."""
        self.swap(market, "category_of", lambda base: None)
        self.assertEqual(asked(market.estimate("Item Class: Rings\nRarity: Rare\nViper Coil\nStorm Ring\n--------\nRequires: Level 16\n--------\nItem Level: 40\n--------\n+25% to Lightning Resistance (implicit)\n--------\n+35 to maximum Life", self.BUILD)["search"]["tiers"][0])["type"], "Storm Ring")
        self.assertEqual(asked(market.draft({"slot": "Ring 1", "base": "Storm Ring", "must": [{"text": "# to maximum Life", "min": 30}], "nice": []}, build=self.BUILD)["tiers"][0])["type"], "Storm Ring")

    def test_the_page_hands_it_on(self):
        self.assertIn("shop(s,l.search)", PAGE)
        self.assertIsNone(re.search(r'go\("market",(?!"sell"|""|slot\))', PAGE))         # only shop() opens a search
        self.assertNotIn("Fixes the problem", PAGE)


class Weapons(Game):
    """The weapons that a skill works with. Some gems stand in the data once for each kind of weapon, all under one name."""

    def table(self, *gems):
        (live.ENGINE / "Data/Gems.lua").write_text("return {\n" + "".join(f'\t["Made/{n}"] = {{\n\t\tname = "{name}",\n\t\tgrantedEffectId = "Made{n}",\n' + (f'\t\tweaponRequirements = "{needs}",\n' if needs else "") + "\t},\n"
                                                                            for n, (name, needs) in enumerate(gems)) + "}\n")
        self.forget()

    def test_variants_with_one_name_are_merged(self):
        self.table(("Made-up Parry", "Buckler, Targe"), ("Made-up Parry", "One Hand Sword, Two Hand Sword"), ("Made-up Parry", "Dagger"), ("Made-up Parry", "One Hand Sword, Two Hand Sword"), ("Made-up Shot", "Bow"), ("Spark", None))
        self.assertEqual(market.weapons_for("Made-up Parry"), ["Buckler", "Targe", "One Hand Sword", "Two Hand Sword", "Dagger"])
        self.assertEqual((market.weapons_for("Made-up Shot"), market.weapons_for("Spark"), market.weapons_for("Unheard-of Gem")), (["Bow"], [], None))
        with self.assertRaisesRegex(market.Problem, "needs one of: Buckler, Targe, One Hand Sword, Two Hand Sword, Dagger"):
            market.empty_hand("Weapon 1", "Made-up Parry", None)

    def test_a_variant_that_does_not_say_its_weapon(self):
        self.table(("Made-up Parry", None), ("Made-up Parry", "Dagger"))
        self.assertEqual(market.weapons_for("Made-up Parry"), [])


def stack(name="Divine Orb", size="Stack Size: 2/10", cls="Stackable Currency", rarity="Currency"):
    return "\n--------\n".join(p for p in (f"Item Class: {cls}\nRarity: {rarity}\n{name}", size) if p)


def helmet(name, base):
    return f"Item Class: Helmets\nRarity: Unique\n{name}\n{base}\n--------\nRequires: Level 30\n--------\nItem Level: 40\n--------\n+40 to maximum Mana"


class Worth(Game):
    AGAIN = "Copy the item again"

    def worth(self, text):
        return market.estimate(text, self.BUILD)

    def test_a_unique_on_an_item_type_it_never_has(self):
        for name, base in (("Mossbrow", "Wool Cap"), ("Mossbrow", "Runeforged Wool Cap"), ("Twofold", "Wool Cap"), ("Twofold", "Straw Hood"), ("Nobase", "Straw Hood")):
            with self.subTest(name=name, base=base):
                self.assertEqual(self.worth(helmet(name, base))["name"], name)
        with self.assertRaisesRegex(market.Problem, self.AGAIN):
            self.worth(helmet("Mossbrow", "Straw Hood"))

    def ring_copy(self, line, level=40):
        return f"Item Class: Rings\nRarity: Rare\nViper Coil\nStorm Ring\n--------\nRequires: Level 16\n--------\nItem Level: {level}\n--------\n+25% to Lightning Resistance (implicit)\n--------\n{line}"

    def test_rare_price_comparison_says_when_it_includes_other_bases(self):
        found = self.worth(self.ring_copy("+35 to maximum Life"))["search"]
        self.assertTrue(found["tiers"])
        for tier in found["tiers"]:
            self.assertNotIn("type", asked(tier))
        self.assertEqual(found["lines_note"], "The search includes every base of this kind.")

    def test_the_tier_counts_among_all_rolls(self):
        """The item level of his item doesn't make a low roll a high one, and what is lower than every roll has no tier."""
        for level in (16, 40):
            with self.subTest(level):
                tiers = {w["text"]: (w["tier"], w["strong"]) for w in self.worth(self.ring_copy("+15 to maximum Life", level))["wanted"]}
                self.assertEqual(tiers["+15 to maximum Life"], ("tier 2 of 2", False))
                self.assertEqual(tiers["+25% to Lightning Resistance"], (None, False))          # the ring always has it
        self.assertEqual(self.worth(self.ring_copy("+35 to maximum Life"))["wanted"][0]["tier"], "tier 1 of 2")
        self.assertEqual([w["tier"] for w in self.worth(self.ring_copy("+7 to maximum Life"))["wanted"]], [None, None])

    def test_the_lines_of_flasks_and_charms(self):
        for good in ("Recovers 50 Life over 3.00 Seconds", "Recovers 1205 Mana over 3 (augmented) Seconds", "Lasts 3.00 Seconds", "Consumes 10 of 60 Charges on use", "Currently has 1 Charge"):
            self.assertEqual(market.sort_of(good), "property", good)
        for bad in ("Recovers Life over 3.00 Seconds", "Recovers 50 Life over Seconds", "Lasts Seconds", "Consumes 10 of Charges on use", "Currently has Charges"):
            self.assertIsNone(market.sort_of(bad), bad)

    def test_pocket_item_properties_are_not_modifier_rows(self):
        cases = (("Life Flasks", "Glass Life Flask", "Flask", "Recovers 50 Life over 3.00 Seconds"),
                 ("Charms", "Ice Charm", "Charm", "Lasts 3.00 Seconds"))
        with (live.ENGINE / "Data/Bases/made-up.lua").open("a") as file:
            for _, base, kind, _ in cases:
                file.write(f'\nitemBases["{base}"] = {{\n\tname = "{base}",\n\ttype = "{kind}",\n\ttags = {{ default = true, }},\n\treq = {{ level = 10, }},\n}}\n')
        for cls, base, _, duration in cases:
            with self.subTest(base=base):
                text = f"Item Class: {cls}\nRarity: Normal\n{base}\n--------\n{duration}\nConsumes 10 of 60 Charges on use\nCurrently has 1 Charge\n--------\nRequires: Level 10\n--------\nItem Level: 40"
                self.assertEqual(market.parse(text)["lines"], [])
                found = self.worth(text)["search"]
                self.assertEqual(found["unmatched"], [])
                self.assertEqual(asked(found["tiers"][0])["type"], base)

    def test_an_uncut_gem_that_contradicts_itself(self):
        gem = lambda line, name, cls="Uncut Skill Gems": stack(name, line, cls)
        self.refused(gem("Level: 1", "Uncut Skill Gem (Level 20)"), gem("Level: 20", "Uncut Skill Gem", "Uncut Support Gems"), gem("Level: 2", "Uncut Support Gem"))
        self.assertEqual(self.worth(gem("Level: 20", "Uncut Skill Gem (Level 20)"))["name"], "Uncut Skill Gem (Level 20)")
        self.assertEqual(self.worth(gem("Level: 2", "Uncut Support Gem", "Uncut Support Gems"))["name"], "Uncut Support Gem (Level 2)")

    def test_a_number_has_one_kind_of_separator(self):
        self.refused(stack(size="Stack Size: 1,234.567/20"))
        self.assertEqual(self.worth(stack(size="Stack Size: 1,234,567/20"))["count"], 1234567)

    def test_the_level_of_an_uncut_gem(self):
        gem = lambda line, name="Uncut Skill Gem": stack(name, line, "Uncut Skill Gems")
        self.assertEqual(self.worth(gem("Level: 15"))["name"], "Uncut Skill Gem (Level 15)")
        self.assertEqual(self.worth(gem("Item Level: 15"))["name"], "Uncut Skill Gem (Level 15)")
        self.assertEqual(self.worth(gem("", "Uncut Skill Gem (Level 20)"))["name"], "Uncut Skill Gem (Level 20)")
        for bad in (gem("Level: 1x"), gem("Level:"), gem("Level: 0"), gem("Level: 21"), gem("Level: 15\nLevel: 16"), gem("Item Level: ?"), gem("Level: x", "Uncut Skill Gem (Level 15)"), gem("", "Uncut Skill Gem (Level 45)")):
            with self.subTest(bad), self.assertRaisesRegex(market.Problem, self.AGAIN):
                self.worth(bad)

    def test_more_than_one_stack_holds(self):
        """A copy from a currency tab has more than the game puts on one stack, so it is no damage. The page says so, and the count stays."""
        got = self.worth(stack(size="Stack Size: 20/10"))
        self.assertEqual((got["name"], got["count"]), ("Divine Orb", 20))
        self.assertIn("more than one stack", got["count_note"])
        self.assertIn("stash tab", got["count_note"])
        self.assertEqual(self.worth(stack(size="Stack Size: 1,234/20"))["count"], 1234)
        self.assertIsNone(self.worth(stack())["count_note"])
        for bad in ("Stack Size: 20/", "Stack Size: 20/0", "Stack Size: 0/10", "Stack Size: 2//10", "Stack Size: x/10"):
            with self.subTest(bad), self.assertRaisesRegex(market.Problem, self.AGAIN):
                self.worth(stack(size=bad))

    def refused(self, *texts):
        for text in texts:
            with self.subTest(text), self.assertRaisesRegex(market.Problem, self.AGAIN):
                self.worth(text)

    def test_the_header_has_one_order(self):
        for good in (stack(), stack("Spark", "Level: 10", "Skill Gems", "Gem")):
            first, second, rest = good.split("\n", 2)
            self.assertTrue(self.worth(good))
            self.refused("\n".join((second, first, rest)), "\n".join((second, second, rest)))

    def test_an_item_class_that_cannot_be(self):
        self.refused(stack(cls="Skill Gems"), stack(cls="Uncut Skill Gems"), stack(cls="Rings"), stack(rarity="Gem"), stack(cls="Skill Gems", rarity="Gem"),
                     stack("Spark", "Level: 10"), stack("Spark", "Level: 10", "Skill Gems"), stack("Spark", "Level: 10", rarity="Gem"))
        for text in (stack("Spark", "Level: 10", "Skill Gems", "Gem"), stack("Iron Rune", cls="Runes"), stack("Iron Rune", cls="Some New Class"), stack("Uncut Skill Gem", "Level: 15", "Skill Gems", "Gem"), stack("Uncut Skill Gem", "Level: 15", "Uncut Skill Gems")):
            with self.subTest(text):
                self.assertTrue(self.worth(text)["name"])

    def test_currency_under_another_known_class_or_rarity(self):
        self.refused(stack(cls="Runes"), stack(cls="Omen"), stack(rarity="Normal"), stack("Chaos Orb", cls="Soul Cores"))
        for text in (stack(cls="Some New Class"), stack("Iron Rune", cls="Runes", rarity="Normal")):
            with self.subTest(text):
                self.assertTrue(self.worth(text)["name"])

    def test_a_skill_is_no_support(self):
        gem = lambda name, cls: stack(name, "Level: 1", cls, "Gem")
        self.refused(gem("Spark", "Support Gems"), gem("Spark", "Uncut Skill Gems"), gem("Made-up Link", "Skill Gems"))
        for text in (gem("Spark", "Skill Gems"), gem("Spark", "Some New Gems"), gem("Made-up Link", "Support Gems"), gem("Made-up Echo", "Support Gems"), gem("Made-up Echo", "Skill Gems")):
            with self.subTest(text):
                self.assertTrue(self.worth(text)["name"])

    def test_a_name_nobody_knows_is_not_called_damaged(self):
        for name, near in (("Orb of Tomorrow", None), ("Greater Divine Orb", None), ("Divne Orb", "Divine Orb"), ("Liquid Envoy", "Liquid Envy"), ("Iron Tune", "Iron Rune"), ("Chaos Rune", None), ("Sparc", "Spark"),
                           ("Sivine Oru", "Divine Orb"), ("Divne Or", "Divine Orb"), ("Chaoss Orv", "Chaos Orb"), ("Irn Rne", "Iron Rune"), ("Made-up Map (Tier 15)", None), ("Uncut Made-up Gem (Level 25)", None), ("Seal: Part 2", None)):
            with self.subTest(name):
                got = self.worth(stack(name))
                self.assertEqual((got["name"], got["count"], got["price"]), (name, 2, None))
                self.assertIn(f'I don\'t know the name "{name}"', got["why_unknown"])
                self.assertEqual(near is not None, "closest" in got["why_unknown"])
                self.assertIn(near or "", got["why_unknown"])

    def test_a_new_item_can_have_any_class_and_rarity(self):
        for cls, rarity in (("Runes", "Currency"), ("Runes", "Normal"), ("Support Gems", "Gem"), ("Some New Class", "Gem"), ("Stackable Currency", "Normal")):
            with self.subTest(cls=cls, rarity=rarity):
                self.assertIn("I don't know the name", self.worth(stack("Sivine Oru", cls=cls, rarity=rarity))["why_unknown"])

    def test_a_known_name_is_not_doubted(self):
        for name in ("Divine Orb", "Omen of Whittling", "Uncut Spirit Gem (Level 3)"):
            with self.subTest(name):
                self.assertNotIn("know the name", self.worth(stack(name))["why_unknown"])
        priced = {"amount": 3, "currency": "Exalted Orb", "choices": [], "why_unknown": None}         # the list can be newer than the game data here
        self.swap(market, "rate", lambda *_, **__: priced)
        self.swap(market, "worth", lambda *_: None)
        got = self.worth(stack("Divne Or"))
        self.assertEqual((got["price"], got["why_unknown"]), (priced, None))

    def test_without_the_lists_no_name_is_judged(self):
        for name in ("CurrencyNames", "Gems"):
            (live.ENGINE / f"Data/{name}.lua").unlink()
        self.forget()
        got = self.worth(stack("Divne Or"))
        self.assertEqual(got["name"], "Divne Or")
        self.assertNotIn("know the name", got["why_unknown"])

    def test_an_item_without_lines(self):
        got = self.worth("Item Class: Helmets\nRarity: Normal\nWool Cap\n--------\nRequires: Level 10\n--------\nItem Level: 40")
        self.assertEqual(asked(got["search"]["tiers"][0])["type"], "Wool Cap")
        self.assertIn("Wool Cap", got["search"]["lines_note"])
        self.assertIn("Normal items have no", got["why_unknown"])
        self.assertIn("Open the search", got["why_unknown"])
        self.assertNotIn("one of the searches", got["why_unknown"])
        self.BUILD = self.BUILD | {"league": None}
        got = self.worth("Item Class: Helmets\nRarity: Normal\nWool Cap\n--------\nRequires: Level 10\n--------\nItem Level: 40")
        self.assertIsNone(got["search"]["tiers"][0]["url"])
        self.assertIn("which league", got["why_unknown"])
        self.assertNotIn("Open", got["why_unknown"])

    def test_the_words_for_a_rare_item_with_lines_stay(self):
        got = self.worth("Item Class: Two Hand Maces\nRarity: Rare\nDire Bane\nOak Club\n--------\nRequires: Level 16\n--------\nItem Level: 40\n--------\n45% increased Physical Damage")
        self.assertEqual((len(got["search"]["tiers"]), got["why_unknown"]), (3, market.RARE))

    def test_without_a_price_the_count_is_still_told(self):
        got = self.worth(stack())
        self.assertIsNone(got["price"])
        self.assertEqual((got["name"], got["count"]), ("Divine Orb", 2))
        self.assertIn("c?null:soft(v.why_unknown)", PAGE)


if __name__ == "__main__":
    unittest.main()
