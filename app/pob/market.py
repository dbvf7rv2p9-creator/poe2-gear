"""Ready-made searches for the official trade site, and prices from what is saved on this PC.

Nothing here opens a page or asks the network. Links are returned and the player opens them. save() and drop() write
state/market/searches.json; everything else only reads (stage.py keeps its own copies of builds). Ids, wordings and tiers come from the data Path of Building ships.
"""
from contextlib import contextmanager
from datetime import date as Date, datetime, timedelta
from functools import lru_cache
import json
import math
import re
import secrets
import statistics
import subprocess
import urllib.parse

import craft
import live
import rates
import stage

DATA = live.ENGINE / "Data"
SITE = "https://www.pathofexile.com/trade2/search/poe2/"
# Likeliest first. When a search gets too big, the last ones are left out first.
KINDS = ("explicit", "fractured", "desecrated", "crafted", "rune", "implicit", "enchant")
LONGEST = 300               # letters of one line; the longest real ones have about 200
LIMIT = 200                 # the trade site refuses bigger searches; a filter costs 4, a group 4 (Path of Building's own numbers)
OTHERS = 13                 # what item type, level, price and so on cost together
TIERS = ("budget", "good", "great")
DEPTH = {"budget": 0.6, "good": 0.3, "great": 0.0}         # how far down the list of real tiers each version starts
SHARE = {"budget": 1 / 3, "good": 1 / 2, "great": 2 / 3}   # how many of the nice-to-haves each version asks for
FRESH_DAYS = 14             # older notes don't make a going rate
FRESH_HOURS = 24            # an older saved price is shown with its age, but decides nothing
ODD = 10                    # a note this many times above or below the others is a slip of the pen
DECENT = 0.5                # a craft is only recommended from this chance on: an added modifier can't be taken back safely, so he gets one try, and it has to work more often than not
AFFIX = ("explicit", "fractured", "desecrated", "crafted")      # an item has a modifier in only one of these forms, so it can match only one of them
CATEGORY = {"Bow": "weapon.bow", "Crossbow": "weapon.crossbow", "Wand": "weapon.wand", "Sceptre": "weapon.sceptre", "Staff": "weapon.staff", "Spear": "weapon.spear", "Flail": "weapon.flail",
            "Talisman": "weapon.talisman", "Dagger": "weapon.dagger", "Claw": "weapon.claw", "One Hand Sword": "weapon.onesword", "One Hand Axe": "weapon.oneaxe", "One Hand Mace": "weapon.onemace",
            "Two Hand Sword": "weapon.twosword", "Two Hand Axe": "weapon.twoaxe", "Two Hand Mace": "weapon.twomace", "Shield": "armour.shield", "Focus": "armour.focus", "Buckler": "armour.buckler",
            "Quiver": "armour.quiver", "Body Armour": "armour.chest", "Helmet": "armour.helmet", "Gloves": "armour.gloves", "Boots": "armour.boots", "Amulet": "accessory.amulet", "Ring": "accessory.ring",
            "Belt": "accessory.belt", "Jewel": "jewel"}
SLOTS = {"Weapon 1": None, "Weapon 2": None, "Helmet": "Helmet", "Body Armour": "Body Armour", "Gloves": "Gloves", "Boots": "Boots", "Amulet": "Amulet", "Ring 1": "Ring", "Ring 2": "Ring", "Belt": "Belt"}
NEEDS = {"life": "# to maximum Life", "mana": "# to maximum Mana", "energy shield": "# to maximum Energy Shield", "evasion": "#% increased Evasion Rating", "fire resistance": "#% to Fire Resistance",
         "cold resistance": "#% to Cold Resistance", "lightning resistance": "#% to Lightning Resistance", "chaos resistance": "#% to Chaos Resistance", "all resistances": "#% to all Elemental Resistances",
         "movement speed": "#% increased Movement Speed", "attack speed": "#% increased Attack Speed", "critical hits": "#% increased Critical Hit Chance", "spirit": "# to Spirit", "accuracy": "# to Accuracy Rating",
         "strength": "# to Strength", "dexterity": "# to Dexterity", "intelligence": "# to Intelligence", "physical damage": "#% increased Physical Damage", "projectile levels": "# to Level of all Projectile Skills",
         "item rarity": "#% increased Rarity of Items found"}
# The site adds these up over every source on an item. Only where such a total exists.
TOTALS = {"# to maximum Life": "total_life", "# to maximum Mana": "total_mana", "# to Strength": "total_strength", "# to Dexterity": "total_dexterity", "# to Intelligence": "total_intelligence",
          "#% to Fire Resistance": "total_fire_resistance", "#% to Cold Resistance": "total_cold_resistance", "#% to Lightning Resistance": "total_lightning_resistance",
          "#% to Chaos Resistance": "total_chaos_resistance", "#% to all Elemental Resistances": "total_all_elemental_resistances"}
# What most buyers look for. General knowledge of the game, not market data.
WANTED = ((3, r"to level of all .*skills|additional arrow|to spirit|increased movement speed"), (3, r"^\+?[\d.#]+ to maximum life|increased (physical|spell) damage$|adds .* physical damage$"),
          (2, r"to (fire|cold|lightning|chaos|all elemental) resistance|to maximum energy shield|increased (critical|attack speed|cast speed|rarity)|critical damage|as extra|damage with bow"),
          (2, r"adds .* (to attacks|damage)$|elemental damage with attacks|increased (evasion|armour|energy shield)"), (1, r"accuracy|to (strength|dexterity|intelligence|all attributes)|maximum mana"))


class Problem(RuntimeError):
    """Something to tell the player in plain words."""


class NoLines(Problem):
    """Path of Building has no line to suggest here. A search for the item type still works."""


# ---------------------------------------------------------------- the build
def opened(build):
    """A build as {"path", "level", "league"}. Accepts a path, (path, level) or a dict with these keys."""
    if isinstance(build, dict):
        out = {"path": build.get("path") or build.get("xml"), "level": build.get("level"), "league": build.get("league"), "area_level": build.get("area_level")}
    elif isinstance(build, (tuple, list)):
        out = {"path": build[0], "level": build[1], "league": None}
    else:
        out = {"path": build, "level": None, "league": None}
    out.setdefault("area_level", None)
    path = live.Path(out["path"]) if out["path"] else None
    if path and path.is_file() and not (out["level"] and out["league"]):
        out |= told(path.read_text(encoding="utf-8", errors="replace"), out, path)
    return out | {"path": str(path) if path else None}


def told(text, build, path):
    """Level and league as given, else as the build's own text has them."""
    level, league = re.search(r'<Build\b[^<>]*\blevel="(\d+)"', text), re.search(r'<Import\b[^<>]*\blastLeague="([^"]+)"', text)
    return {"level": build["level"] or (int(level[1]) if level else None), "league": build["league"] or (league[1] if league else his_league(path))}


def his_league(path=None):
    """The league of the connected character. For a build file only when it is his own."""
    if path is not None and live.Path(path).resolve() != (live.STATE / "Current build.xml").resolve():
        return None
    return getattr(live.snapshot(), "league", None) if hasattr(live, "snapshot") else live.describe().get("league")       # the app's newer live.py has snapshot()


def snapshot(build):
    """A build as it is at this moment. The file is read once, here; everything after works with the text of this reading ("found", from stage.prepare)."""
    if isinstance(build, dict) and "found" in build:
        return build
    if not isinstance(build, dict):
        build = {"path": build[0], "level": build[1]} if isinstance(build, (tuple, list)) else {"path": build}
    path = build.get("path") or build.get("xml")
    try:
        found = stage.prepare({"path": path, "area_level": build.get("area_level")})
    except stage.FAILED as exc:
        raise Problem(stage.problem(exc)) from None
    return {"path": str(path), "area_level": build.get("area_level"), "found": found, **told(found["text"], {"level": found["level"], "league": build.get("league")}, path)}


def measure(text):
    """The engine's whole answer about a build, from its text."""
    try:
        return stage.measure(text)
    except stage.FAILED as exc:
        raise Problem(stage.problem(exc)) from None


@contextmanager
def measured(build):
    """A build that may be measured, from one reading: "text" and "path" of the prepared copy, "summary" of the engine, "level", "league", "penalty", "area_known", "unusable", "main_skill" and "notes"."""
    build = snapshot(build)
    found = build["found"]
    summary = measure(found["text"])
    try:
        stage.confirm(found, summary)
        copy = stage.save_copy(found)
    except stage.FAILED as exc:
        raise Problem(stage.problem(exc)) from None
    main, unusable, warnings = stage.judge(summary)
    yield {k: build[k] for k in ("level", "league", "area_level")} | {"path": copy, "text": found["text"], "summary": summary, "penalty": found["penalty"], "area_known": found["area_known"], "unusable": unusable,
                                                                      "main_skill": main, "notes": [*([] if found["area_known"] else [found["area_why"]]), *unusable, *found["notes"], *warnings]}


def engine(command, timeout=300, **args):
    """One engine answer. It waits in the line that stage.py keeps for all modules, and every failure becomes a Problem."""
    try:
        with stage.Turn():
            return live.engine(command, timeout=timeout, **args)
    except subprocess.TimeoutExpired:
        raise Problem("Path of Building took too long. Try again in a moment.") from None
    except (RuntimeError, OSError, ValueError) as problem:
        if str(problem) == live.NO_LIST:
            raise NoLines(live.NO_LIST) from None
        raise Problem("Path of Building could not read that. Copy the item again in the game.") from None


# ---------------------------------------------------------------- wordings
NUMBER = re.compile(r"\((-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)\)|#|(?<![\w.])-?\d+(?:\.\d+)?")
OPPOSITE = {"reduced": "increased", "increased": "reduced", "less": "more", "more": "less", "slower": "faster", "faster": "slower"}


def shape(text):
    """The wording without its numbers, small letters and singular, so '2 additional Arrows' and '# additional Arrow' agree."""
    text = re.sub(r"\s*\((local|global|jewel)\)", "", text.replace("\u2212", "-").replace("\u2013", "-"), flags=re.I)
    text = NUMBER.sub("#", text).replace("+#", "#").lower()
    return re.sub(r"\s+", " ", re.sub(r"(?<=[a-z])s\b", "", text)).strip()


def numbers(text):
    """Every number of a line as (low, high), or None where the site has its '#'."""
    out = []
    for m in NUMBER.finditer(text.replace("\u2212", "-").replace("\u2013", "-")):
        ends = (float(m[1]), float(m[2])) if m[1] else (None if m[0] == "#" else (float(m[0]), float(m[0])))
        out.append(ends)
    return out


def flips(form):
    """How many of the words that turn a number around ('reduced' for 'increased') a wording has."""
    return len(re.findall(r"\b(?:reduced|les|less|slower)\b", form))


def read(name):
    return (DATA / name).read_text(encoding="utf-8", errors="replace")


def unquote(text):
    return text.replace("\\n", " ").replace('\\"', '"').replace("\\\\", "\\")


HASHES = re.compile(r'\[(\d+)\] = \{((?:\s*"(?:[^"\\]|\\.)*",?)*)\s*\}')
QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')


@lru_cache(1)
def site():
    """The trade site's own list: stat -> {"ids": {kind: id}, "text"}; and wording -> [(stat, site text, turned around, number when the line has none)]."""
    stats, words = {}, {}
    for full, text, _ in re.findall(r'\["id"\] = "((?:[^"\\]|\\.)*)",\s*\["text"\] = "((?:[^"\\]|\\.)*)",\s*\["type"\] = "(\w+)"', read("TradeSiteStats.lua")):
        kind, stat = full.split(".", 1)
        if kind in KINDS or kind == "skill":
            row = stats.setdefault(stat, {"ids": {}, "text": unquote(text)})
            row["ids"][kind] = full
            entry = (stat, unquote(text), False, None)
            if entry not in words.setdefault(shape(unquote(text)), []):
                words[shape(unquote(text))].append(entry)
    # The game's real wordings, each with the number of its stat. They cover 'reduced' for 'increased' and 'an additional' for '# additional'.
    for name in ("ModItem.lua", "ModItemExclusive.lua", "ModRunes.lua", "ModCorrupted.lua", "ModVeiled.lua", "ModJewel.lua", "ModFlask.lua", "ModCharm.lua"):
        for stat, body in HASHES.findall(read(name)):
            stat, line = "stat_" + stat, " ".join(unquote(t) for t in QUOTED.findall(body))
            if stat not in stats or not line.strip():
                continue
            text, form = stats[stat]["text"], shape(line)
            known = words.setdefault(form, [])
            if not any(k[0] == stat for k in known):
                turned = (flips(form) - flips(shape(text))) % 2 == 1
                known.append((stat, text, turned, 1.0 if "#" in shape(text) and "#" not in form else None))
    return stats, words


def lookup(text):
    """Every stat of the site that this wording can mean, as (stat, site text, turned around, number when the line has none)."""
    words, form = site()[1], shape(text)
    if form in words:
        return words[form]
    for word, other in OPPOSITE.items():
        turned = re.sub(rf"\b{word}\b", other, form, count=1)
        turned = re.sub(r"\ble\b", "less", turned)
        if turned != form and shape(turned) in words:
            return [(stat, site_text, not flip, fixed) for stat, site_text, flip, fixed in words[shape(turned)]]
    for one, many in (("an additional", "# additional"), ("a additional", "# additional")):
        if one in form and form.replace(one, many) in words:
            return [(stat, site_text, flip, 1.0) for stat, site_text, flip, _ in words[form.replace(one, many)]]
    return []


def amount(text, site_text, turned=False, fixed=None):
    """(low, high) as the site counts it: the middle of 'Adds 1 to 41', minus for 'reduced'. None without a number, False when a fixed number differs."""
    have, want = numbers(text), numbers(site_text)
    if fixed is not None:
        ends = (fixed, fixed)
    elif None not in want:
        return None if [h for h in have if h] == want or not want else None
    elif len(have) != len(want):
        ends = next((h for h in have if h), None)
    else:
        if any(w is not None and h is not None and h != w for h, w in zip(have, want)):
            return False
        counted = [h for h, w in zip(have, want) if w is None][:2]
        if any(h is None for h in counted):
            return None
        pair = len(counted) == 2 and re.search(r"# to #", site_text)
        ends = tuple(sum(h[k] for h in counted) / 2 for k in (0, 1)) if pair else counted[0]
    if ends is None:
        return None
    return (-ends[1], -ends[0]) if turned else ends


# ---------------------------------------------------------------- bases and the modifiers they can roll
@lru_cache(1)
def bases():
    out = {}
    for file in sorted((DATA / "Bases").glob("*.lua")):
        for block in file.read_text(encoding="utf-8", errors="replace").split("\nitemBases[")[1:]:
            name, kind = re.search(r'\bname = "([^"]+)"', block), re.search(r'\btype = "([^"]+)"', block)
            sub, tags = re.search(r'\bsubType = "([^"]+)"', block), re.search(r"\btags = \{([^}]*)\}", block)
            if name and kind and name[1] != kind[1]:                     # a base called just "Ring" is a stand-in, not an item
                # the trade site and the game's copies keep bucklers apart, so that type stays
                kind, sub = (kind[1], sub[1] if sub else None) if kind[1] == "Buckler" else live.old_kind(kind[1], sub[1] if sub else None)
                asks = dict(re.findall(r"\b(level|str|dex|int) = (\d+)", (re.search(r"\breq = \{([^}]*)\}", block) or "  ")[1]))
                needs = {a: int(asks.get(a.lower(), 0)) for a in ("Str", "Dex", "Int")}
                implicit = re.search(r'\bimplicit = "((?:[^"\\]|\\.)*)"', block)
                one = out.setdefault(name[1], {"name": name[1], "kind": kind, "sub": sub, "type": re.search(r'\btype = "([^"]+)"', block)[1], "level": int(asks.get("level", 1)), "needs": needs, "implicit": [],
                                               "tags": {t for t in re.findall(r"(\w+) = true", tags[1] if tags else "") if not t.startswith("genesis_tree")}})
                one["needs"] = {a: min(v, needs[a]) for a, v in one["needs"].items()}      # a few names stand for several bases: the lowest is certain
                one["implicit"] += [re.sub(r"\{[^}]*\}", "", t) for t in implicit[1].split("\\n")] if implicit else []
    return out


def base_of(name):
    """A base by its name, also inside a magic item's longer name."""
    known = bases()
    if name in known:
        return known[name]
    found = [b for b in known if re.search(rf"(?<!\w){re.escape(b)}(?!\w)", name or "")]
    return known[max(found, key=len)] if found else None


def category_of(base):
    """The trade site's name for this item type. It keeps quarterstaves apart from staves, and bucklers from shields, which only their tag does in Path of Building 0.27.0."""
    return "weapon.warstaff" if base["sub"] == "Warstaff" else CATEGORY["Buckler"] if base["kind"] == "Shield" and "buckler" in base["tags"] else CATEGORY.get(base["kind"])


def typical_base(kind, sub=None):
    """A base that stands for its kind when only the slot is known."""
    fit = [b for b in bases().values() if b["kind"] == kind and (b["sub"] == sub if sub else b["sub"] != "Warstaff")]
    return max(fit, key=lambda b: (b["level"], b["name"]))["name"] if fit else None


@lru_cache(1)
def affixes():
    out = []
    for line in read("ModItem.lua").splitlines():
        side, group = re.search(r'\btype = "(Prefix|Suffix)"', line), re.search(r'\bgroup = "([^"]+)"', line)
        keys, weights = re.search(r"\bweightKey = \{([^}]*)\}", line), re.search(r"\bweightVal = \{([^}]*)\}", line)
        if side and group and keys and weights:
            stats = {"stat_" + h: " ".join(unquote(t) for t in QUOTED.findall(body)) for h, body in HASHES.findall(line[line.find("tradeHashes"):])}
            out.append({"side": side[1].lower(), "group": group[1], "name": re.search(r'\baffix = "([^"]*)"', line)[1], "level": int(re.search(r"\blevel = (\d+)", line)[1]), "stats": stats,
                        "weights": list(zip(QUOTED.findall(keys[1]), (float(w) for w in re.findall(r"[\d.]+", weights[1]))))})
    return out


@lru_cache(256)
def rolls(base):
    """The normal modifiers a base can roll. The first tag that fits decides, as in the game."""
    tags = bases()[base]["tags"]
    return [a for a in affixes() if next((w for key, w in a["weights"] if key in tags), 0) > 0]


@lru_cache(4096)
def tiers(stat, base, level=100, name=None):
    """Real tiers of one stat on this base at this item level, best first. `name` keeps only the modifier family that has an affix of this name. `high` and `low` are as large as the text shows them."""
    groups, site_text = {}, site()[0].get(stat, {}).get("text", "")
    for a in rolls(base):
        if stat in a["stats"] and a["level"] <= level:
            text = a["stats"][stat]
            entry = next((w for w in site()[1].get(shape(text), []) if w[0] == stat), (stat, site_text, False, None))
            ends = amount(text, *entry[1:])
            if ends:
                low, high = sorted(abs(e) for e in ends)
                groups.setdefault(a["group"], []).append({"low": low, "high": high, "level": a["level"], "name": a["name"], "side": a["side"], "text": text, "alone": len(a["stats"]) == 1})
    if name:
        groups = {g: found for g, found in groups.items() if any(t["name"] == name for t in found)}
    if not groups:
        return []
    # A stat can come alone or as half of a double modifier. The kind that reaches highest is the one people price.
    return sorted(max(groups.values(), key=lambda g: (max(t["high"] for t in g), g[0]["alone"])), key=lambda t: (-t["high"], -t["low"]))


def place(stat, base, level, value, name=None):
    """Where a roll stands: (number of its tier, how many there are at this item level, its tier). Tier 1 is the best possible here."""
    ladder = tiers(stat, base, level)
    named = [i for i, t in enumerate(ladder) if name and t["name"] == name]
    fit = named or [i for i, t in enumerate(ladder) if t["low"] <= abs(value) + 1e-6]
    return (fit[0] + 1, len(ladder), ladder[fit[0]]) if fit else (len(ladder), len(ladder), ladder[-1]) if ladder else (None, 0, None)


def resolve(text, base=None, kind=None):
    """What a modifier line is on the trade site: {"stats", "ids": {kind: id}, "kinds", "value", "turned", "text"}, or None without a sure match."""
    fits = [(*c, got) for c in lookup(text) for got in [amount(text, *c[1:])] if got is not False]
    if kind in KINDS:
        fits = [f for f in fits if kind in site()[0][f[0]]["ids"]] or fits
    known = base_of(base) if base else None
    if len({f[0] for f in fits}) > 1 and known:
        # The same words can be two stats: one for the weapon or armour itself, one for the character. What this base can roll decides.
        able = {s for a in rolls(known["name"]) for s in a["stats"]}
        rolled = [f for f in fits if f[0] in able]
        local = [f for f in fits if ("(Local)" in f[1]) == bool(known["tags"] & {"weapon", "armour"})]
        fits = rolled or local or fits
    if not fits:
        return None
    stats, all_stats = list(dict.fromkeys(f[0] for f in fits)), site()[0]
    ids = {}
    for stat in stats:
        for k, full in all_stats[stat]["ids"].items():
            ids.setdefault(k, full)
    more = [full for stat in stats for k, full in all_stats[stat]["ids"].items() if ids[k] != full]
    order = [k for k in (*KINDS, "skill") if k in ids]
    ends = fits[0][4]
    return {"stats": stats, "ids": {k: ids[k] for k in order}, "more": more, "kinds": order, "turned": fits[0][2], "text": fits[0][1], "numbered": None in numbers(fits[0][1]),
            "value": (ends[0] + ends[1]) / 2 if ends else None, "total": TOTALS.get(fits[0][1])}


# ---------------------------------------------------------------- reading a copied item
SOURCES = ("implicit", "rune", "enchant", "fractured", "crafted", "desecrated")
ADDED = ("implicit", "rune", "enchant")          # printed apart from the item's own modifiers
MARK = re.compile(r"\s*\((" + "|".join(SOURCES) + r"|augmented)\)\s*$")


def parse(text):
    """The one reader of a pasted item. It answers only for a whole copy; anything else is a Problem for the player."""
    try:
        return parse_item(text)
    except (TypeError, ValueError, LookupError, AttributeError, OverflowError):
        raise Problem("I can't read this copy. Copy the item again in the game.") from None


FLAGS = ("Corrupted", "Twice Corrupted", "Mirrored", "Split", "Unidentified", "Sanctified", "Fractured Item", "Desecrated Prefix", "Desecrated Suffix", "Unmodifiable", "Foil Unique")
RANGE = re.compile(r"(\d)\([+-]?[\d.]+-[+-]?[\d.]+\)")            # 118(100-119)
SCALE = re.compile(r"\s+[\u2014-] Unscalable Value$")
ATTRIBUTE = r"(?:Str(?:ength)?|Dex(?:terity)?|Int(?:elligence)?)"
LEVEL, SMALL, BIG = r"(?:[1-9]\d?|100)", r"[1-9]\d{0,2}", r"(?:0|[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{0,4})"
MET, UP = r"(?: \((?:augmented|unmet)\))?", r"(?: \(augmented\))?"
ASK = rf"(?:Level:? {LEVEL}{MET}|{SMALL}{MET} {ATTRIBUTE}{MET}|Class:? [A-Z][a-z]+)"
HIT = rf"{BIG}-{BIG}(?: \((?:augmented|physical|fire|cold|lightning|chaos)\))*"
WORD = "(?:Master Crafted|Crafted|Fractured|Desecrated|Mutated|Corrupted|Corruption|Vaal|Sanctified|Bonded|Unique|Implicit|Rune|Augment|Enchant|Prefix|Suffix)"
HEADER = re.compile(rf'\{{ ({WORD}(?: {WORD})*) (Modifier|Enhancement)(?: "([^"{{}}?]+)")?(?: \((?:Tier|Rank): [1-9]\d?\))?(?: [\u2014\u2013-] [A-Z][A-Za-z]*(?:,? [A-Z][A-Za-z]*)*)?(?: [\u2014\u2013-] \d+% Increased)? \}}')
# The one table of everything a copy can say apart from modifiers, names and story: (section, the whole line). A line that fits none of these and no wording of the game is damage.
FORMS = [(section, re.compile(form)) for section, form in (
    ("head", r"Item Class: [A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+)*"),
    ("head", "Rarity: (?:Normal|Magic|Rare|Unique|Currency|Gem|Quest|Divination Card)"),
    ("property", rf"Quality(?: \([A-Z][A-Za-z]+ Modifiers\))?: \+[1-9]\d?%{UP}"),
    ("property", rf"(?:Armour|Evasion Rating|Evasion|Energy Shield|Runic Ward|Ward|Spirit): {BIG}{UP}"),
    ("property", rf"(?:Block chance|Chance to Block): [1-9]\d?%{UP}"),
    ("property", rf"(?:Physical|Elemental|Fire|Cold|Lightning|Chaos) Damage: {HIT}(?:, {HIT})*"),
    ("property", rf"Critical Hit Chance: \d{{1,2}}(?:\.\d{{1,2}})?%{UP}"),
    ("property", rf"(?:Attacks per Second|Reload Time|Weapon Range): \d{{1,2}}(?:\.\d{{1,2}})?{UP}"),
    ("property", rf"(?:Charm Slots|Limited to): [1-9]{UP}"),
    ("property", "Radius: (?:Very Small|Small|Medium|Large|Very Large|Massive|Variable)"),
    ("property", r"Recovers \d{1,5}(?:\.\d{1,2})?" + UP + r" (?:Life|Mana) over \d{1,2}(?:\.\d{1,2})?" + UP + " Seconds?"),          # flasks and charms
    ("property", r"Lasts \d{1,2}(?:\.\d{1,2})?" + UP + " Seconds?"),
    ("property", r"Consumes \d{1,3}" + UP + r" of \d{1,3}" + UP + " Charges? on use"),
    ("property", r"Currently has \d{1,3} Charges?"),
    ("requires", "Requirements:"),
    ("requires", rf"Requires: {ASK}(?:, {ASK})*"),
    ("requires", rf"Level{MET}: {LEVEL}{MET}"),
    ("requires", rf"{ATTRIBUTE}{MET}: {SMALL}{MET}"),
    ("requires", "Class: [A-Z][a-z]+"),
    ("sockets", "Sockets: (?:S(?: S){0,5}|J(?: J){0,5})"),
    ("item level", f"Item Level: {LEVEL}"),
    ("note", r"Note: ~(?:skip|(?:price|b/o) \d+(?:\.\d+)?(?:/\d+)? [a-z][a-z-]*)"),
    ("help", r"Can only be equipped if you are wielding an? [A-Z][a-z]+\."),
    ("help", r"(?:Place into|Right click|Shift click|This item can be) [A-Za-z ,'-]+\.(?: [A-Z][A-Za-z ,'-]+\.)*"),
    ("hidden", "Unidentified"), ("flag", "|".join(f for f in FLAGS if f != "Unidentified")))]


def clean(text):
    """The pasted text with one kind of space, no empty ends of lines and a space behind each heading. The game's note on top of an item he can't use yet is left out."""
    text = re.sub(r"[\u200b\ufeff]", "", str(text or "").replace("\r", "")).replace("\u2212", "-")
    text = "\n".join(re.sub(r"[^\S\n]+", " ", line).strip() for line in text.split("\n")).strip()
    text = re.sub(rf"^(Item Class|Rarity|Requires|Item Level|Level|{ATTRIBUTE}|Sockets|Quality)( \([\w ]+\))?:(?=[^\s:])", lambda m: m[0] + " ", text, flags=re.M)
    return re.sub(r"^You cannot use this item\. Its stats will be ignored\.?\n(?:-{4,}\n)?", "", text, flags=re.M)


AMOUNT = r"(?:0|[1-9]\d{0,3})(?:\.\d{1,2})?"
ROLLED = re.compile(rf"(?<![\w.,])([+-]?)({AMOUNT})(?:\(([+-]?{AMOUNT})-([+-]?{AMOUNT})\))?(?![\d.(])")          # on an item: +118 or +118(100-119)
RANGED = re.compile(r"(?<![\w.,])([+-]?)(?:\(([+-]?[\d.]+)-([+-]?[\d.]+)\)|(\d+(?:\.\d+)?))")                      # in the data: +(100-119) or +118


def wording(line, pattern=ROLLED):
    """A line letter for letter, only its numbers are left open. A sign in front of a number is part of the wording."""
    return pattern.sub(lambda m: "+#" if m[1] else "#", line)


def tops(line):
    """[(the highest it can be, does it have decimals)] for every number of a line in the data."""
    return [(max(abs(float(x)) for x in m.groups()[1:] if x), "." in m[0]) for m in RANGED.finditer(line)]


@lru_cache(1)
def printed():
    """({wording: [(highest number, does it have decimals)] or None when no number is known}, the wordings of runes, every line of story text, {unique: the wordings it can have}).
    From the game's own table of wordings and every line Path of Building ships as printed text."""
    forms, stories = {}, {re.sub(r"\s+", " ", unquote(t)).strip() for t in QUOTED.findall(read("FlavourText.lua"))}
    for t in re.findall(r'\btext="((?:[^"\\]|\\.)*)"', read("StatDescriptions/stat_descriptions.lua")):
        t = re.sub(r"\{\d*(:?)([^}]*)\}", lambda m: "+1" if "+" in m[2] else "1", unquote(t.replace("\\n", "\n")))
        forms.update((wording(line.strip(), RANGED), None) for line in t.split("\n") if " " in line.strip())
    for stat in site()[0].values():                                      # the site leaves out the plus
        forms.setdefault(wording(re.sub(r"(^|: )#(?=%? to )", r"\1+#", stat["text"]).replace("#", "1"), RANGED).replace("++", "+"), None)

    def learn(text):
        out = set()
        for line in text.split("\n"):
            line = re.sub(r"\{[^}]*\}", "", line).strip()
            if " " not in line:
                continue
            form, ends = wording(line, RANGED), tops(line)
            old = forms.get(form)
            forms[form] = [(max(a[0], b[0]), a[1] or b[1]) for a, b in zip(old, ends)] if old else ends
            out.add(form)
        return out
    for base in bases().values():
        learn("\n".join(base["implicit"]))
    lines = lambda name: "\n".join(unquote(t.replace("\\n", "\n")) for body in [read(name)] for m in QUOTED.finditer(body) for t in [m[1]] if body[m.start() - 1] != "[")
    for name in ("ModItem.lua", "ModItemExclusive.lua", "ModCorrupted.lua", "ModVeiled.lua", "ModJewel.lua"):
        learn(lines(name))
    runes = learn(lines("ModRunes.lua"))
    names = {name: set() for name in re.findall(r'\["name"\] = "([^"]+)"', read("FlavourText.lua"))}
    for file in (DATA / "Uniques").rglob("*.lua"):
        for block in re.findall(r"\[\[\s*\n(.*?)\]\]", file.read_text(encoding="utf-8", errors="replace").replace("\r", ""), re.S):
            names.setdefault(block.split("\n")[0].strip(), set()).update(learn("\n".join(block.split("\n")[2:])))
    return forms, runes | {f"Bonded: {r}" for r in runes}, stories, names


@lru_cache(256)
def usual(base):
    """{wording: tops()} of everything this item type can have by itself or as a normal modifier."""
    out = {}
    for t in [*bases()[base]["implicit"], *(t for a in rolls(base) for t in a["stats"].values())]:
        form = wording(t, RANGED)
        out[form] = [(max(a[0], b[0]), a[1] or b[1]) for a, b in zip(out.get(form) or tops(t), tops(t))]
    return out


@lru_cache(1)
def unusual():
    """The wordings that come from somewhere else: essences, desecration, corruption. No list says which item types can have them."""
    found = [t for a in affixes() if not any(w for _, w in a["weights"]) for t in a["stats"].values()]
    found += [unquote(t) for name in ("ModVeiled.lua", "ModCorrupted.lua") for _, body in HASHES.findall(read(name)) for t in QUOTED.findall(body)]
    return {wording(t, RANGED) for t in found}


def bare(line):
    """A modifier line without its mark, its range and the note about scaling."""
    return SCALE.sub("", RANGE.sub(r"\1", MARK.sub("", line)))


def fits(line, base, free=False, stretch=1.0, unique=None):
    """Is this a whole line of the game, from its first to its last letter, with numbers it can have? A number is wrong when it leaves the range printed behind it,
    or is more than twice the highest one known for this wording (two sources can add up)."""
    mark = MARK.search(line)
    text = SCALE.sub("", MARK.sub("", line))
    form, (forms, runes, *_) = wording(text), printed()
    if form not in forms and "-" in text:                               # a number below zero where the wording has no sign
        form = wording(re.sub(r"(?<!\S)-(?=\d)", "", text))
    if form not in forms or mark and mark[1] == "rune" and form not in runes:
        return False
    found, normal = list(ROLLED.finditer(text)), usual(base)
    known = normal.get(form) if not unique and (not mark or mark[1] in ("implicit", "fractured")) else None
    for m in found:
        if m[3]:
            low, high = sorted(abs(float(x)) for x in m.groups()[2:])
            if not free and not low - 0.06 <= float(m[2]) <= high * stretch + 1:
                return False
    for m, (top, decimals) in zip(found, known or forms[form] or ()):
        if float(m[2]) > 2 * top * stretch or float(m[2]) == 0 < top or "." in m[2] and not decimals and not re.search("second|eech|egenerat", text):
            return False
    able = {*normal, *printed()[3].get(unique, ())}
    # Not the rest of a longer line that this item can have, while it can't have this one.
    return form in able or bool(mark and mark[1] not in ("implicit", "fractured")) or form in unusual() and not unique or not any(form in other for other in able)


@lru_cache(1)
def named_affixes():
    """{name: [(side or None, its lines)]} of every prefix and suffix Path of Building ships."""
    out = {}
    for file in sorted(DATA.glob("Mod*.lua")):
        for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
            name, side = re.search(r'\baffix = "([^"]+)"', line), re.search(r'\btype = "(Prefix|Suffix)"', line)
            if name and "statOrder" in line:
                own = [t.replace("\\n", "\n") for t in QUOTED.findall(line[name.end():line.index("statOrder")])]
                out.setdefault(name[1], []).append((side and side[1].lower(), [unquote(x) for t in own for x in t.split("\n")]))
    return out


ROLL = re.compile(r"(?<![\w.])(-?\d+(?:\.\d+)?)(?:\(([+-]?[\d.]+)-([+-]?[\d.]+)\))?")


def belongs(name, side, lines, stretch, free, special=False):
    """Can the affix of this name have printed these lines? `stretch`: what quality does to the numbers of jewellery. `free`: corruption may have moved a number out of its range.
    `special`: crafted or desecrated. Path of Building does not list all of those, so there only a wrong range counts against it."""
    near = lambda a, b: abs(a - b) < 0.06 or stretch > 1 and abs(a - b * stretch) <= 1

    def same(line, known):
        mine, theirs = ROLL.findall(SCALE.sub("", MARK.sub("", line))), numbers(known)
        if len(mine) != len(theirs):
            return False
        for (value, *ends), real in zip(mine, theirs):
            low, high = sorted(map(abs, real))
            if ends[0]:
                a, b = sorted(abs(float(e)) for e in ends)
                if not (near(a, low) and near(b, high)):
                    return False
            if not free and not low - 0.06 <= abs(float(value)) <= high * stretch + (1 if stretch > 1 else 0.06):
                return False
        return True
    for its, known in named_affixes().get(name, ()):
        left = list(lines)
        for text in known if its in (side, None) and len(known) == len(lines) else ():
            hit = next((x for x in left if shape(bare(x)) == shape(text) and same(x, text)), None)
            if hit is None:
                break
            left.remove(hit)
        else:
            if not left and len(known) == len(lines):
                return True
    return special and len(lines) == 1 and name in named_affixes() and not any(shape(bare(lines[0])) == shape(t) for _, known in named_affixes()[name] for t in known)


@lru_cache(1)
def unique_bases():
    """{unique: every item type it can have}. Item types that got another name count under both. A unique without a known item type is not in here."""
    out, other = {}, {}
    for old, new in re.findall(r'^\s*\["([^"]+)"\] = "([^"]+)"', read("RenamedBases_1_0.lua"), re.M):
        other.setdefault(old, set()).add(new)
        other.setdefault(new, set()).add(old)
    for file in (DATA / "Uniques").rglob("*.lua"):
        for block in re.findall(r"\[\[\s*\n(.*?)\]\]", file.read_text(encoding="utf-8", errors="replace").replace("\r", ""), re.S):
            name, *lines = [re.sub(r"\{[^}]*\}", "", line).strip() for line in block.split("\n")]
            for base in {line for line in lines if line in bases()}:
                out.setdefault(name, set()).update({base}, other.get(base, ()))
    return out


CLASSES = {"Shield": {"Shields", "Bucklers"}, "Staff": {"Staves", "Quarterstaves", "Warstaves"}, "Focus": {"Foci"}, "Flask": {"Life Flasks", "Mana Flasks"}, "Boots": {"Boots"}, "Gloves": {"Gloves"}}
BEFORE, AFTER = ("property", "requires", "sockets", "item level"), ("hidden", "story", "help", "flag", "note")          # the sections around the modifiers


def sort_of(line):
    """Which section of a copy this line belongs to, by its whole form. None: a modifier, or nothing the game prints."""
    if line in printed()[2]:
        return "story"
    if line.startswith("Grants Skill: ") and wording(line) in printed()[0]:
        return "skill"
    return next((section for section, form in FORMS if form.fullmatch(line)), None)


LOCKED = ("fractured", "crafted", "desecrated")


def disagree(found):
    """The first line whose header and own mark tell two stories about what is fractured, desecrated or crafted, or None. craft.read_item() asks the same before a craft."""
    said, own = {}, {}
    for n, (header, _, lines) in enumerate(found):
        marks = {mark[1] for line in lines for mark in [MARK.search(line)] if mark}
        for name in LOCKED:
            said.setdefault(name, set()).update([n] if header and name in header[1].lower() else [])
            own.setdefault(name, set()).update([n] if name in marks else [])
    apart = [n for name in LOCKED if said[name] and own[name] for n in said[name] ^ own[name]]
    only_header, only_line = {n for name in LOCKED for n in said[name] - own[name]}, {n for name in LOCKED for n in own[name] - said[name]}
    wrong = apart or (only_line if any(header for header, *_ in found) and only_header else None)
    return found[min(wrong)][2][0] if wrong else None


def modifiers(part, right):
    """[(header or None, kind, its printed lines)] of one section with modifiers. Raises Torn at what the game never prints."""
    out, i, open_, marks = [], 0, None, set()
    known = lambda text: wording(text) in printed()[0]
    while i < len(part):
        line, i = part[i], i + 1
        top = HEADER.fullmatch(line)
        if top:
            if open_ and not open_[2]:
                raise Torn(f'"{open_[3]}" has no line')
            words = top[1].lower()
            marks, open_ = set(), (top, "enchant" if top[2] == "Enhancement" else next((k for k in ADDED if k in words), "own"), [], line)
            out.append(open_[:3])
        elif re.match(r"\([A-Za-z]", line) and not MARK.fullmatch(line):   # what the game explains, perhaps over several lines
            if not out or not out[-1][2]:
                raise Torn(line)
            while not line.endswith(")"):
                if i == len(part) or HEADER.fullmatch(part[i]) or re.search(r"\?\?|\((?:[a-z]+)\)$", part[i]) or sort_of(part[i]) or known(bare(part[i])) or known(bare(part[i].rstrip(")"))):
                    raise Torn(f'"{line}" has no end')
                line, i = part[i], i + 1
        else:
            if not right(line):
                raise Torn(line)
            mark, lines = MARK.search(line), [line]
            kind = mark[1] if mark and mark[1] in ADDED else None
            if open_:
                last = MARK.search(lines[-1])
                marks.add(last and last[1])
                if len(marks) > 1 or kind and kind != open_[1]:           # a line of another kind slipped under this header
                    raise Torn(f'"{lines[0]}" has lost its header')
                open_[2].extend(lines)
            else:
                out.append((None, kind or "own", lines))
    if open_ and not open_[2]:
        raise Torn(f'"{open_[3]}" has no line')
    return out


class Torn(ValueError):
    """What is wrong with a copy, in words that may be shown."""


def whole(sections, item, base):
    """Raises Torn unless this is built like the game builds a copy: the head, then what stands before the modifiers, one block for each kind of modifier, and what stands after them.
    Not seen from a text alone: a whole line that is missing without a trace, such as one modifier of a copy without headers, or the word Corrupted."""
    head = sections[0]
    if len(head) < 3 or not head[0].startswith("Item Class: ") or not head[1].startswith("Rarity: ") or {sort_of(line) for line in head[:2]} != {"head"}:
        raise Torn("its first lines are not whole")
    flags = [line for part in sections[1:] for line in part if line in FLAGS]
    hidden, names = "Unidentified" in flags, head[2:]
    if len(names) != (2 if item["rarity"] in ("RARE", "UNIQUE") and not hidden else 1) or any(re.search(r"[?{}()\[\]:]", n) for n in names):
        raise Torn("its name or item type is not whole")
    if not (item["rarity"] == "MAGIC" and not hidden) and re.sub(r"^(?:Superior|Exceptional) ", "", names[-1]) != base["name"]:
        raise Torn(f'"{names[-1]}" is no item type')
    kind = base["kind"]
    if item["rarity"] == "UNIQUE" and not hidden and names[0] not in printed()[3]:
        raise Torn(f'I know no unique item called "{names[0]}"')
    if item["rarity"] == "UNIQUE" and not hidden and re.sub("^(?:Runeforged|Runemastered) ", "", base["name"]) not in {re.sub("^(?:Runeforged|Runemastered) ", "", b) for b in unique_bases().get(names[0], [base["name"]])}:
        raise Torn(f"{names[0]} is never a {base['name']}")
    if item["rarity"] == "RARE" and not hidden and not re.fullmatch(r"[^\W\d_][^\W\d_'\u2019-]*(?: [^\W\d_][^\W\d_'\u2019-]*)*", names[0]):
        raise Torn(f'"{names[0]}" is no name')
    if item["rarity"] == "MAGIC" and not hidden:                         # Hale Topaz Ring of the Fox
        first, _, last = re.sub("^(?:Superior|Exceptional) ", "", names[0]).partition(base["name"])
        if any(x and x.strip() not in named_affixes() for x in (first, last)) or first and not first.endswith(" ") or last and not last.startswith(" "):
            raise Torn(f'"{names[0]}" is no name of a magic item')
    if item["class"] not in CLASSES.get(kind, {kind + "s"}):
        raise Torn(f'"{item["class"]}" does not fit {base["name"]}')
    if len(set(flags)) != len(flags):
        raise Torn("a line stands there twice")

    free = bool({"Corrupted", "Twice Corrupted", "Sanctified"} & set(flags))
    quality = next((int(q[1]) for part in sections for line in part for q in [re.match(r"Quality.*?: \+(\d+)%", line)] if q), 0)
    stretch = 1 + quality / 100 if kind in ("Ring", "Amulet", "Belt", "Jewel") else 1.0
    right = lambda line: fits(line, base["name"], free, stretch, names[0] if item["rarity"] == "UNIQUE" and not hidden else None)
    seen, place, own = [], 0, []
    for part in sections[1:]:
        if part == ["Unmodifiable"]:                                     # its place in a copy is not confirmed, and it means the same anywhere
            continue
        sorts = {sort_of(line) for line in part}
        if None in sorts and len(sorts) > 1 or any(HEADER.fullmatch(line) for line in part) or sorts == {None}:
            sorts, found = {"modifiers"}, modifiers(part, right)
            kinds = {k for _, k, _ in found}
            block = next(iter(kinds - {"enchant"}), "enchant")
            if len(kinds - {"enchant"}) > 1:
                raise Torn("two blocks of lines ran together")
            each = [(k, bare(line)) for _, k, lines in found for line in lines]
            if len(set(each)) != len(each):                              # whatever its headers say
                raise Torn("a line stands there twice")
            if line := disagree(found):
                raise Torn(f'the header above "{line}" and the line itself disagree')
            if block == "own":
                own = found
                if any(h for h, _, _ in found) and any(h is None for h, k, _ in found if k == "own"):
                    raise Torn(f'"{next(lines[0] for h, k, lines in found if h is None and k == "own")}" has lost its header')
        elif len(sorts) > 1:
            raise Torn(f'"{part[1]}" stands in the wrong place')
        else:
            block = next(iter(sorts))
            if block == "head" or block in ("sockets", "item level", "hidden", "note") and len(part) > 1:
                raise Torn(f'"{part[0]}" stands in the wrong place')
            titles = [line.partition(":")[0] for line in part] if block in ("property", "requires") else part
            if len(set(part if block == "requires" else titles)) != len(part):
                raise Torn("a line stands there twice")
            if block == "requires" and (part[0] == "Requirements:") != (len(part) > 1) or block == "requires" and part[0] != "Requirements:" and not part[0].startswith("Requires"):
                raise Torn("its requirements are not whole")
        rank = 0 if block in BEFORE else 3 if block in AFTER else 2 if block == "own" else 1
        if rank < place or rank and "item level" not in seen or block in seen and block not in ("skill", "flag", "help") or rank == 0 and "item level" in seen:
            raise Torn(f'"{part[0]}" stands in the wrong place')
        seen.append(block)
        place = rank
    if "item level" not in seen:
        raise Torn("the item level is missing")
    if "requires" not in seen and (base["level"] > 1 or any(base["needs"].values())):
        raise Torn("what it requires is missing")
    if base["level"] > 1 and not any(re.match(r"(?:Requires: .*)?\bLevel\b", line) for part in sections for line in part):
        raise Torn("the level it requires is missing")
    if hidden and "own" in seen or item["rarity"] == "NORMAL" and "own" in seen:
        raise Torn("it has modifiers that it can't have")
    if not hidden and item["rarity"] != "NORMAL" and "own" not in seen:
        raise Torn("its modifiers are missing")
    if "rune" in seen and "sockets" not in seen:
        raise Torn("it has a rune but no socket")

    if not free and any(h and "Corruption" in h[1] for h, _, _ in own):
        raise Torn("the word Corrupted is missing")
    if "Fractured Item" in flags and not any(h and "Fractured" in h[1] or any(line.endswith("(fractured)") for line in lines) for h, _, lines in own):
        raise Torn("it is fractured, but no line says so")
    sides = [(next((s for s in craft.SIDES if s in h[1].lower()), None), h[3], lines, bool(re.search("Crafted|Desecrated", h[1]))) for h, _, lines in own if h]
    for side, name, lines, special in sides:
        if side and name is not None and not belongs(name, side, lines, stretch, free, special):
            raise Torn(f'"{lines[0]}" does not fit the name "{name}" above it')
    more_room = free or any("Modifier" in line and "allowed" in line for part in sections for line in part)
    if not more_room and any(sum(s == side for s, *_ in sides) > craft.rules.capacity(item["rarity"], kind) for side in craft.SIDES if item["rarity"] in ("RARE", "MAGIC")):
        raise Torn("it has more modifiers than an item can hold")


def highest(lines, pattern):
    return max((int(next(filter(None, found.groups()))) for line in lines for found in re.finditer(pattern, line)), default=None)


def plainer(sections):
    """The same copy in words the engine knows: it takes the older layout of the requirements and "Can only be equipped ..." for modifiers. Only for sections that whole() has checked."""
    out = []
    for part in sections:
        if part[0] == "Requirements:":                                   # Level: 60 / Dex: 60 (unmet) becomes the newer Requires: Level 60, 60 Dex
            asks = [re.sub(MET, "", line).split(": ") for line in part[1:]]
            part = ["Requires: " + ", ".join(sorted((f"{b} {a}" if re.fullmatch(ATTRIBUTE, a) else f"{a} {b}" for a, b in asks), key=lambda ask: not ask.startswith("Level")))]
        if not all(line.startswith("Can only be equipped ") for line in part):
            out.append(part)
    return out


def parse_item(text):
    """A copied item, with or without the Ctrl+Alt+C details: {"name", "base", "kind", "rarity", "item_level", "level", "needs", "lines": [{"text", "kind", "side", "affix"}], flags}.
    "level" and "needs" are the highest of the text and the item type. "text" is the copy as it was checked: whoever reads it again must take this one, not what was pasted."""
    text = clean(text)
    if not 15 < len(text) < 8000 or "Rarity:" not in text:
        raise Problem("That does not look like an item. In the game, hover over it and press Ctrl+Alt+C, then paste here.")
    if re.search(r"\d{7}", text):
        raise Problem("This copy has a number no item can have. Copy the item again in the game.")
    rarity = re.search(r"^Rarity: ([A-Z][a-z]+)(?: Card)?$", text, re.M)
    if not rarity or sort_of(rarity[0]) != "head":
        raise Problem("The start of this copy is damaged: it doesn't say how rare the item is. Copy the item again in the game.")
    sections = [[line.strip() for line in part.split("\n") if line.strip()] for part in re.split(r"\n-{4,}\s*(?:\n|$)", text)]
    head = [line for line in sections[0] if not re.match(r"(Item Class|Rarity):", line)]
    cls = re.search(r"^Item Class: *(.+)$", text, re.M)
    out = {"class": cls[1].strip() if cls else None, "rarity": rarity[1].upper(), "name": head[0] if head else "", "lines": [], "text": text}
    base = next((b for b in (base_of(line) for line in reversed(head)) if b), None)
    if not base:
        what = out["class"] or out["rarity"].title()
        raise Problem(f"{out['name'] or 'This'} is not a piece of gear I can compare ({what}). Weapons, armour, jewellery, belts and quivers work.")
    try:
        whole([part for part in sections if part], out, base)
    except Torn as why:
        raise Problem(f"I can't trust this copy: {why}. Copy the item again in the game. If it stays the same, I don't know this item yet, so I give no advice on it.") from None
    told = [part for part in sections if part]
    if plainer(told) != told:
        out["text"] = "\n--------\n".join("\n".join(part) for part in plainer(told))
    flags = {line for part in sections for line in part}
    number = lambda pattern: next((int(m[1]) for m in [re.search(pattern, text, re.M)] if m), None)
    out |= {"base": base["name"], "kind": base["kind"], "sub": base["sub"], "unidentified": "Unidentified" in flags, "corrupted": bool(flags & {"Corrupted", "Twice Corrupted"}),
            "mirrored": bool(flags & {"Mirrored", "Split"}), "sanctified": "Sanctified" in flags, "item_level": number(r"^Item Level: *(\d+)"),
            "quality": number(r"^Quality.*?: *\+?(\d+)%"), "sockets": len(re.findall(r"S", (re.search(r"^Sockets: *(.*)$", text, re.M) or [0, ""])[1]))}
    lines = [line for part in sections for line in part]
    asks = [line for line in lines if re.match(rf"(?:Requires|Level|{ATTRIBUTE})\b[^:]*:", line)]
    eased = any("Requirement" in line and not line.startswith("Requirements:") for line in lines)          # then the item type alone no longer says what it asks for
    out["needs"] = {a[:3]: max(highest(asks, rf"(\d+)(?: \([^)]*\))? {a[:3]}(?:{a[3:]})?\b|^{a[:3]}(?:{a[3:]})?(?: \([^)]*\))?: (\d+)") or 0, 0 if eased else base["needs"][a[:3]]) or None for a in ("Strength", "Dexterity", "Intelligence")}
    out["level"] = max(highest(asks, r"\bLevel(?: \([^)]*\))?:? (\d+)") or 0, base["level"] if base["level"] > 1 else 0) or None
    started = False
    for part in sections[1:]:
        found, header, reminder, i = [], {}, False, 0
        part = [line for line in part if not re.match(r"[A-Z][A-Za-z' ()]*: ?(?!.*\bModifier\b)", line) or line.startswith("Grants Skill:")]
        part = [line for line in part if sort_of(line) not in ("property", "story", "help")]
        while i < len(part):
            line, i = part[i], i + 1
            top = HEADER.match(line)
            if top:
                words = top[1].lower()
                header = {"kind": "enchant" if top[2] == "Enhancement" else next((k for k in SOURCES if k in words), "explicit"), "side": next((s for s in craft.SIDES if s in words), None), "affix": top[3]}
                continue
            if reminder or re.match(r"\([A-Za-z]", line):
                reminder = not line.endswith(")")
                continue
            if line in FLAGS:
                continue
            mark = MARK.search(line)
            kind = mark[1] if mark and mark[1] != "augmented" else header.get("kind", "explicit")
            plain = bare(line)
            got = resolve(plain, base["name"], kind)
            for extra in (1, 2):                 # one modifier can be printed over several lines
                if got or i + extra > len(part):
                    break
                joined = " ".join([plain, *map(bare, part[i:i + extra])])
                got = resolve(joined, base["name"], kind)
                if got:
                    plain, i = joined, i + extra
            found.append({"text": plain, "kind": kind, "side": header.get("side"), "affix": header.get("affix"), "match": got})
        # The first block of the item's own modifiers counts whole. In later blocks (help and story text) only what the site knows does.
        out["lines"] += [f for f in found if f["match"] or f["kind"] in ADDED or not started]
        started = started or any(f["match"] and f["kind"] not in ADDED for f in found)
    return out


# ---------------------------------------------------------------- rows
def neat(value):
    return None if value is None else int(value) if float(value).is_integer() else round(value, 2)


def filled(site_text, value):
    return re.sub(r"\+?#", ("+" if site_text.startswith("+") and value >= 0 else "") + f"{neat(value):g}", site_text, count=1)


def floor(value):
    """A minimum just under the real number, so rounding never hides the item itself."""
    return neat(math.floor(value * 10 + 1e-6) / 10)


def unmatched(text):
    return {"text": text, "min": None, "kinds": [], "on": False, "ids": [], "matched": False, "side": None, "tier_min": {}, "note": "This line could not be matched to the trade site's list, so the search leaves it out. Look for it on the site by hand."}


def row(text, got, base, level, want=None, side=None, own=None, measured=False):
    """One line of a search. `want` is a minimum the player named, `own` the number on an item to match exactly.
    `measured`: the engine counted this line at this minimum, on top of what the item type gives by itself. So no version asks for less, and the item type's own line does not count."""
    ladder = next((t for t in (tiers(s, base, level) for s in got["stats"]) if t), []) if base else []
    mins = {}
    for name in TIERS:
        real = ladder[round(DEPTH[name] * (len(ladder) - 1))]["low"] if ladder else None
        if want is not None:                        # what he asked for is "good"; the others never cross it
            real = want if name == "good" or real is None or measured and name == "budget" else min(want, real) if name == "budget" else max(want, real)
        mins[name] = neat(real)
    if own is not None:                             # an exact copy: the bottom of its own tier, its own number, the top of its tier
        spot = place(got["stats"][0], base, level, own)[2] if base else None
        inside = spot and spot["low"] <= abs(own) <= spot["high"] and not got["turned"]
        mins = {"budget": floor(min(own, spot["low"])) if inside else floor(own * 0.9 if own > 0 else own), "good": floor(own), "great": floor(max(own, spot["high"])) if inside else floor(own)}
        if got["turned"]:
            mins = {name: neat(abs(own)) for name in TIERS}
    if not got["numbered"]:
        mins = dict.fromkeys(TIERS)
    if measured:
        got = got | {"total": None, "ids": {k: i for k, i in got["ids"].items() if k != "implicit"}, "more": [i for i in got["more"] if not i.startswith("implicit.")], "kinds": [k for k in got["kinds"] if k != "implicit"]}
    ids = [f"pseudo.pseudo_{got['total']}"] if got["total"] else [*got["ids"].values(), *got["more"]]
    unset = got["numbered"] and mins["good"] is None          # without a minimum it would only ask "has any of it"
    out = {"text": text, "min": mins["good"], "kinds": got["kinds"], "on": not unset, "numbered": got["numbered"], "ids": ids, "matched": True, "total": bool(got["total"]), "turned": got["turned"],
           "side": side or (ladder[0]["side"] if ladder else None), "tier_min": mins, "note": None}
    if unset:
        out["note"] = "This item type does not normally have this, so I know no minimum. Type one to switch it on."
    elif got["total"]:
        out["note"] = "Counts this stat from every source on the item together."
    elif not got["numbered"]:
        out["note"] = "The trade site has no number for this line, so any amount counts."
    elif measured and "# to #" in got["text"]:
        out["note"] = "The site counts the middle of the two numbers."
    elif got["turned"]:
        out["note"] = "The site counts this below zero, so the search asks for at least this much less."
    return out


# ---------------------------------------------------------------- the search itself
def one_filter(row, full, least):
    if least is None:
        return {"id": full}
    return {"id": full, "value": {"max": -least} if row.get("turned") else {"min": least}}


def effective(row, name):
    """The minimum of a row in one version. A number the player changed counts in all three."""
    return row["min"] if row.get("min") != row["tier_min"].get("good") else row["tier_min"].get(name)


def weigh(groups):
    return sum(4 + 4 * len(g["filters"]) for g in groups)


def still_fit(must, nice, limit):
    """How many of the nice-to-haves one item can have beside the must-haves, with `limit` modifiers on each side."""
    count = lambda rows, side: sum(r["side"] == side for r in rows)
    room = sum(min(max(0, limit - count(must, side)), count(nice, side)) for side in craft.SIDES) + count(nice, None)
    return min(room, max(0, 2 * limit - len(must)))


def crowded(must, nice, limit):
    """Switches off the lines that no item can have together with the must-haves before them, and says so."""
    taken = lambda rows, side: sum(x["on"] and x["side"] == side for x in rows)
    for i, r in enumerate(must):
        if r["on"] and r["side"] and taken(must[:i], r["side"]) >= limit:
            r |= {"on": False, "note": f"An item has room for only {limit} {r['side']}es, and the lines above already need them all."}
    for r in nice:
        if r["on"] and (r["side"] and taken(must, r["side"]) >= limit or sum(x["on"] for x in must) >= 2 * limit):
            r |= {"on": False, "note": "The must-haves already need every place on an item for this, so the search leaves it out."}


def stats_in(row, base):
    """The stats a row asks for, also behind one of the site's totals."""
    total = next((text for text, name in TOTALS.items() if f"pseudo.pseudo_{name}" in row["ids"]), None)
    return set(resolve(total, base)["stats"]) if total else {i.split(".", 1)[1] for i in row["ids"]}


def can_have(row, base):
    """Can this item type have the line, as a normal modifier at any item level or by itself? A row made from a real item ("found_as") is on that item, so it can."""
    if not base or row.get("found_as") or not row["ids"]:
        return True
    stats = stats_in(row, base)
    return any(tiers(stat, base) for stat in stats) or any(stats & set((resolve(line, base) or {"stats": ()})["stats"]) for line in bases()[base]["implicit"])


def checked(must, nice, base, measured=False):
    """Switches off what this item type can't have, and a line that is asked for already. The row says why. What an advice measured stays on: the planner also counts lines from special crafting, such as the Genesis Tree."""
    seen = set()
    for r in [*must, *nice]:
        if measured and r["on"] and not can_have(r, base):
            r["note"] = "Only special crafting gives this item type this line, so few items have it."
        elif r["on"] and not can_have(r, base):
            r |= {"on": False, "note": f"{bases()[base]['kind']}: this item type does not normally have this line, so no search can find it."}
    for r in [*must, *nice]:
        if r["on"] and seen & set(r["ids"]):
            r |= {"on": False, "note": "This is asked for already, so it does not count twice."}
        seen |= set(r["ids"]) if r["on"] else set()


PRICE_IDS = {"Exalted Orb": None, "Divine Orb": "divine", "Chaos Orb": "chaos"}       # None: any currency, counted in Exalted Orbs (Path of Building's own table)


def price_limit(need):
    """{"max", "currency"} from what was asked, or None. A limit that can't go into the link is refused, never left out in silence."""
    asked = need["max_price"] if need.get("max_price") is not None else need.get("price")
    if asked is None:
        return None
    asked = asked if isinstance(asked, dict) else {"max": asked}
    most, currency = asked.get("max", asked.get("amount")), asked.get("currency") or need.get("currency") or "Exalted Orb"
    if isinstance(most, bool) or not isinstance(most, (int, float)) or not math.isfinite(most) or neat(most) <= 0 or currency not in PRICE_IDS:
        raise Problem(f"I can't use this price limit. Type a number above 0, in {', '.join(PRICE_IDS)}.")
    return {"max": neat(most), "currency": currency}


def query(must, nice, name, category, level, special=None, corrupted=None, limit=3, most=None, only=None):
    """One search in the layout Path of Building's own generator uses. A stat with several kinds is a counted group: any one will do."""
    singles, groups = [], []
    for r in must:
        found = [one_filter(r, full, effective(r, name)) for full in r["ids"]]
        if len(found) == 1:
            singles += found
        else:
            groups.append({"type": "count", "value": {"min": 1}, "filters": found})
    if singles:
        groups.insert(0, {"type": "and", "filters": singles})
    room, sets = still_fit(must, nice, limit), {}
    for r in nice:
        sets.setdefault(str(r.get("of", ""))[:20], []).append(r)            # a recipe starts from one line of each set
    for of, rows_ in sets.items():
        least = 1 if of else min(max(1, round(len(rows_) * SHARE[name])), max(1, room - sum(map(bool, sets))))          # never more than the set has, or than fits beside the other sets
        if room:
            groups.append({"type": "count", "value": {"min": least}, "filters": [one_filter(r, full, effective(r, name)) for r in rows_ for full in r["ids"]]})
    kinds = {"rarity": {"option": "unique" if special else "nonunique"}}
    named = {k: special[k] for k in ("name", "type")} if special else {"type": only} if only else {}
    if category:
        kinds = {"category": {"option": category}} | kinds
    filters = {"type_filters": {"filters": kinds}, "misc_filters": {"disabled": False, "filters": {"mirrored": False}}}
    if corrupted is not None:
        filters["misc_filters"]["filters"]["corrupted"] = {"option": "true" if corrupted else "false"}
    if most:
        filters["trade_filters"] = {"filters": {"price": {"max": most["max"]} | ({"option": PRICE_IDS[most["currency"]]} if PRICE_IDS[most["currency"]] else {})}}
    if level:
        filters["req_filters"] = {"disabled": False, "filters": {"lvl": {"max": level}}}
    return {"query": {"status": {"option": "securable"}, "stats": groups, "filters": filters} | named, "sort": {"price": "asc"}}


def link(search, league):
    raw = json.dumps(search, separators=(",", ":"), ensure_ascii=False)
    return f"{SITE}{urllib.parse.quote(league, safe='')}?q={urllib.parse.quote(raw, safe='')}"


def once(row):
    """A nice-to-have is counted, and the site counts every matching filter. So one line may match only one of them:
    the forms of a modifier that shut each other out, or the one source it has on the item."""
    keep = [i for i in row["ids"] if i.split(".")[0] in AFFIX] if not row.get("found_as") or set(row["found_as"]) & set(AFFIX) else []
    keep = keep or [i for i in row["ids"] if i.split(".")[0] in (row.get("found_as") or ())][:1] or row["ids"][:1]
    if len(keep) < len(row["ids"]):
        row["ids"], kinds = keep, {i.split(".")[0] for i in keep}
        row["kinds"] = [k for k in row["kinds"] if k in kinds]


def fit(must, nice):
    """Leaves out the least likely kinds until the site accepts the search, and says so on the row. Nice-to-haves give way first."""
    def cost():
        return OTHERS + sum(4 + 4 * len(r["ids"]) for r in must) + (4 + 4 * sum(len(r["ids"]) for r in nice) if nice else 0)
    while cost() > LIMIT:
        long = max(nice, key=lambda r: len(r["ids"]), default=None)
        if not long or len(long["ids"]) < 3:
            long = max(must + nice, key=lambda r: len(r["ids"]))
        if len(long["ids"]) < 2:
            raise Problem("This search asks for more lines than the trade site allows. Switch a few off.")
        long["ids"].pop()
        left = {i.split(".")[0] for i in long["ids"]}
        long["left_out"] = [*long.get("left_out", []), *(k for k in long["kinds"] if k not in left)]
        long["kinds"] = [k for k in long["kinds"] if k in left]
        long["note"] = "Too many filters for the trade site, so it does not look for this as: " + ", ".join(long["left_out"]) + "."


@lru_cache(1)
def known_ids():
    """Every modifier id the trade site lists."""
    return frozenset(re.findall(r'\["id"\] = "([^"]+)"', read("TradeSiteStats.lua")))


MOST = 1_000_000          # no line of an item reaches this


def minimum(value, signed=False):
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not (-MOST if signed else 0) <= value <= MOST):
        raise Problem("Type a minimum from 0 to 1,000,000, or leave it blank.")


def wants_rows(wants, base, level, measured=False):
    out = []
    for want in wants or ():
        if isinstance(want, dict) and "ids" in want and "tier_min" in want:      # a row of an earlier draft, perhaps changed on the page
            safe = [i for i in want["ids"] if isinstance(i, str) and i in known_ids()]
            least = want.get("min")
            before = want["tier_min"].get("good") if isinstance(want["tier_min"], dict) else None
            # Keep an unchanged signed stat from the app, but never turn a reduction around.
            minimum(least, signed=least == before and not want.get("turned"))
            row_ = want | {"ids": safe, "on": bool(want.get("on") and want.get("matched") and safe)}
            if row_["on"] and least is None and want.get("numbered", True):
                row_ |= {"on": False, "note": "Type a minimum to switch this on."}
            if len(safe) < len(want["ids"]):
                row_ |= {"on": False, "note": "A modifier id of this line does not exist on the trade site, so the line is switched off. Add it again by name."}
            out.append(row_)
            continue
        want = want if isinstance(want, dict) else {"text": want}
        text = str(want.get("text", ""))
        if len(text) > LONGEST:
            raise Problem("This line is too long to be one line of an item.")
        text = NEEDS.get(text.strip().lower(), text.strip())
        got = resolve(text, base)
        if not got:
            out.append(unmatched(text))
            continue
        least = want.get("min") if want.get("min") is not None else abs(got["value"]) if got["value"] is not None and got["turned"] else got["value"]
        out.append(row(label(text) if "#" in text else text, got, base, level, least, measured=measured))
        out[-1]["on"] = out[-1]["on"] and want.get("on", True) is not False
        if want.get("of"):
            out[-1]["of"] = want["of"]
        if want.get("sure") and out[-1]["min"] is not None:             # a recipe always gives this much, so no version compares with less
            out[-1]["tier_min"]["budget"] = max(out[-1]["tier_min"]["budget"], out[-1]["min"])
    return out


def label(text):
    """'# to maximum Life' as a heading, because its minimum stands beside it."""
    if text.startswith("Adds # to #"):
        return "Added" + text[len("Adds # to #"):] + " (average)"
    short = re.sub(r"^\+?#%?\s*(to\s+)?", "", text)
    return short[:1].upper() + short[1:]


@lru_cache(64)
def lines_of(base):
    """{name on the page: wording for the site} of every line this item type can roll, by name."""
    out = {}
    for stat in {s for a in rolls(base) for s in a["stats"]} & set(site()[0]):
        ladder = tiers(stat, base)
        if ladder:
            text = re.sub(r" \((Local|Global)\)", "", site()[0][stat]["text"])
            if resolve(ladder[0]["text"], base)["turned"]:             # the site says "increased", what an item gets is "reduced"
                text = NUMBER.sub("#", ladder[0]["text"])
            out[label(text)] = text
    return dict(sorted(out.items()))


@lru_cache(1)
def site_names():
    """The name of every line the trade site lists, in small letters."""
    return frozenset(label(re.sub(r" \((Local|Global)\)", "", s["text"])).lower() for s in site()[0].values())


def words_of(text):
    """What a line says, without its numbers, signs and the small words nobody types."""
    return [w for w in re.findall(r"[a-z]+", text.lower()) if w not in ("to", "of", "the", "average")]


CANNOT = "{} can't normally have this line, so no search for it would find anything."


def ways(words, base):
    """{does it lower the number of the site?} of every tier of a line, as this item type can roll it."""
    found = [resolve(t["text"], base) for stat in resolve(words, base)["stats"] for t in tiers(stat, base) or ()]
    return {got["value"] < 0 for got in found if got and got["value"]}


def named(text, base):
    """(name, wording, number in the text or None) of the line he means. Only what this item type can roll, so the search can find something."""
    can, plain = lines_of(base), " ".join(text.split())
    found = next((name for name, words in can.items() if plain.lower() in (name.lower(), words.lower())), None)
    known = NEEDS.get(plain.lower(), plain)
    got = None if found else resolve(known, base)
    if got:
        found = next((name for name, words in can.items() if set(resolve(words, base)["stats"]) & set(got["stats"])), None)
        if not found:
            raise Problem(CANNOT.format(base))
    if not found:
        typed_ = set(words_of(plain))
        fit = [name for name in can if typed_ and set(words_of(name)) == typed_] or [name for name in can if typed_ and typed_ <= set(words_of(name))]
        if len(fit) > 1:
            raise Problem(f"Several lines fit: {', '.join(fit[:4])}{' and more' if len(fit) > 4 else ''}. Pick the one you mean.")
        if not fit:
            if plain.lower() in site_names():
                raise Problem(CANNOT.format(base))
            raise Problem(f"I don't know a line like this for {base}. Pick one from the list, or type it as it stands on an item.")
        found = fit[0]
    ends = [n for n in numbers(plain) if n]
    # "reduced" is the same stat as "increased", and -23 the same as +23. Never search for the opposite of what he typed.
    lower = (got["value"] < 0 if got["value"] else bool(got["turned"])) if got else True if ends and ends[0][0] < 0 else None
    able = ways(can[found], base)
    if lower is not None and able and lower not in able:
        raise Problem(f"On this item type the line only comes the other way round: {found}. So there is no search for what you typed.")
    other_line(plain, can[found], base)
    return found, can[found], abs(got["value"]) if got and got["value"] is not None else ends[0][0] if len(ends) == 1 else None


def other_line(plain, words, base):
    """Refuses what he typed when it is another line than the one found: percent for a plain number, the whole character for the item alone, or numbers that can't be."""
    typed_, unit = [m for m in NUMBER.finditer(plain)], "%" in words
    if typed_ and "#" in words:
        after = [plain[m.end():].lstrip()[:1] == "%" for m in typed_]
        if any(after) and not unit:
            raise Problem(f"On this item type the line has a plain number, not a percentage: {words}.")
        if unit and not any(after) and not plain[:typed_[0].start()].strip(" +-"):
            raise Problem(f"On this item type the line is a percentage: {words}. Type it with %.")
    if part := re.search(r"\((local|global)\)", plain, re.I):
        local = any("(Local)" in site()[0][s]["text"] for s in resolve(words, base)["stats"])
        if local != (part[1].lower() == "local"):
            raise Problem(f"On this item type the line counts for {'the item itself' if local else 'your whole character'}, not for {'your whole character' if local else 'the item itself'}.")
    if (pair := re.search(r"([+-]?\d+(?:\.\d+)?) to ([+-]?\d+(?:\.\d+)?)", plain, re.I)) and float(pair[1]) > float(pair[2]):
        raise Problem("The first number is higher than the second. Check what you typed.")


def added(want, base, level, rows):
    """One more must-have, named by the player. What can't work is refused with the reason, so nothing he typed gets lost in silence."""
    text, least = (want.get("text"), want.get("min")) if isinstance(want, dict) else (None, None)
    if not isinstance(text, str) or not text.strip():
        raise Problem("Type the line you want, or pick one from the list.")
    if len(text) > LONGEST:
        raise Problem("This is too long to be one line of an item.")
    minimum(least)
    if base not in bases():
        raise Problem("I don't know the item type yet, so I can't add a line.")
    name, words, number = named(text, base)
    got = resolve(words, base)
    if least is None:
        if number is None and got["numbered"] and any(numbers(text)):
            raise Problem("I can't tell which number you mean. Type the minimum in the field beside the line.")
        if number is not None and not 0 <= number <= MOST:
            raise Problem("The number is too large for a line of an item.")
        least = number
    if any(stats_in(r, base) & set(got["stats"]) for r in rows):
        raise Problem(f"{name} is in the list already. Switch it on or change its number there.")
    made = row(name, got, base, level, least)
    if made["numbered"] and made["min"] is None:
        raise Problem("Items for your level do not normally have this line, so I know no usual number. Type a minimum.")
    return made | {"tier_min": dict.fromkeys(TIERS, made["min"])} if least is not None else made          # his number counts in all three searches


def appeal(text):
    """How much most buyers care about a line, 0 to 3."""
    return next((score for score, pattern in WANTED if re.search(pattern, text, re.I)), 0)


def item_rows(item, mode, level):
    """An item's lines as rows. The same stat from several sources becomes one row."""
    merged, lost = {}, []
    for line in item["lines"]:
        got = line["match"]
        if not got:
            lost.append(unmatched(line["text"]))
        elif "skill" not in got["ids"] or len(got["ids"]) > 1:
            merged.setdefault(tuple(got["stats"]), []).append(line)
    rows = []
    for lines in merged.values():
        got, values = lines[0]["match"], [line["match"]["value"] for line in lines if line["match"]["value"] is not None]
        # A total adds the sources up. Other stats are compared one source at a time, so the biggest one counts.
        value = (sum(values) if got["total"] else max(values, key=abs)) if values else None
        text = lines[0]["text"] if len(lines) == 1 else filled(site_total(got), value) if got["total"] else max(lines, key=lambda x: abs(x["match"]["value"] or 0))["text"]
        side = next((line["side"] for line in lines if line["side"]), None)
        if mode == "exact":
            made = row(text, got, item["base"], level, own=value, side=side)
        else:
            spot = place(got["stats"][0], item["base"], level, value)[2] if value is not None else None
            least = min(spot["low"], abs(value)) if spot else abs(value) if value is not None else None
            made = row(text, got, item["base"], level, want=least, side=side)
        listed = {line["kind"] for line in lines}
        if not got["total"] and not listed & set(got["ids"]):
            made |= {"on": False, "note": f"The trade site does not list this as {' or '.join(sorted(listed))}, so asking for it would hide this very item."}
        rows.append(made | {"found_as": sorted(listed), "wanted": appeal(text), "only": {line["kind"] for line in lines} & {"implicit"} and len({line["kind"] for line in lines}) == 1})
    return rows, lost


def site_total(got):
    return next((t for i, t in re.findall(r'\["id"\] = "pseudo\.pseudo_(\w+)",\s*\["text"\] = "([^"]*)"', read("TradeSiteStats.lua")) if i == got["total"]), got["text"])


def slot_wants(slot, build, base, level):
    """What would help this slot most, from Path of Building's own weights with the whole build in place. Only what this base can normally roll, and life whenever it can. With Chaos Inoculation energy shield instead."""
    if not (DATA / "QueryMods.lua").is_file():               # without it Path of Building's generator would ask the network
        raise NoLines("A Path of Building file is missing, so I can't suggest lines for this slot.")
    with measured(build) as facts:
        top = engine("trade", timeout=180, xml=facts["path"], slot=slot, max_level=facts["level"])["top"]
        immune = (facts["summary"].get("stats") or {}).get("ChaosInoculation")
    helps = [w["id"].split(".", 1)[-1] for w in top if w["value"] > 0]
    texts = [re.sub(r" \((Local|Global)\)", "", site()[0][stat]["text"]) for stat in helps if stat in site()[0] and tiers(stat, base, level)]
    can = lambda text: any(tiers(stat, base, level) for stat in resolve(text, base)["stats"])
    first = [NEEDS["movement speed"]] if slot == "Boots" and can(NEEDS["movement speed"]) else []
    texts = list(dict.fromkeys(first + texts))
    health = NEEDS["energy shield" if immune else "life"]          # with Chaos Inoculation his Life stays 1
    texts = [t for t in texts if not (immune and t == NEEDS["life"])]
    if health not in texts[:8] and can(health):
        texts.insert(min(2, len(texts)), health)
    if not texts:
        raise NoLines(live.NO_LIST)          # not "nothing helps": 0.28.0 weighs no ordinary quarterstaff modifier
    return texts[:2], texts[2:8]


LISTS = {"Shield": "shields", "Tower Shield": "shields", "Crest Shield": "shields", "Targe": "shields", "Buckler": "bucklers", "Quarterstaff": "quarterstaves"}


def no_lines(base):
    """Why there is no suggestion. "No list" only when Path of Building's file really has no line for this type that a normal item can have, as in 0.28.0."""
    known = bases().get(base)
    kind = known and ("Quarterstaff" if known["sub"] == "Warstaff" else known["type"])
    try:
        text = read("QueryMods.lua").replace("\r", "") if kind in LISTS else ""
    except OSError:
        text = ""
    part = re.search(r'^\t\["Explicit"\] = \{\n(.*?)^\t\}', text, re.S | re.M)
    if part:
        able = {s for a in rolls(base) for s in a["stats"]}
        keys = [f'\n\t\t\t["{key}"] = ' for key in {kind.replace(" ", ""), "Quarterstaff" if kind == "Quarterstaff" else "Shield"}]
        if not any("stat_" + entry.split('"', 1)[0] in able and any(key in entry for key in keys) for entry in ("\n" + part[1]).split('\n\t\t["') if entry[:1].isdigit()):
            return f"Path of Building has no list of lines for {LISTS[kind]}, so I can't suggest any."
    return "Path of Building named no line for this slot, so I can't suggest any."


def advice(need):
    """What the app measured before it said "buy this": {"base", "must": [{"text", "min"}], "after"}, or None for a search that no advice stands behind."""
    if "aim" not in need or need["aim"] is None:
        return None
    aim, number = need["aim"], lambda x: x is None or isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
    must = aim.get("must") if isinstance(aim, dict) else None
    if not isinstance(must, list) or not must or not isinstance(aim.get("base"), str) or aim["base"] not in bases() or not all(isinstance(m, dict) and isinstance(m.get("text"), str) and number(m.get("min")) for m in must):
        raise Problem("This advice did not arrive whole. Go back to it and open the search again.")
    return {"base": aim["base"], "must": [{"text": m["text"], "min": m.get("min")} for m in must], "after": bool(aim.get("after"))}


def enough(aim, only, asked, name):
    """Does this version ask for all that was measured: the item type, and each line with at least the number that was counted?"""
    found = {r["text"]: effective(r, name) for r in asked}
    return bool(aim) and only == aim["base"] and all(m["text"] in found and (m["min"] is None or (found[m["text"]] or 0) >= m["min"]) for m in aim["must"])


def draft(what, mode="flexible", build=None, item_level=None, item=None):
    """A search for a slot name, a copied item, or a need: {"slot" or "kind", "must": [...], "nice": [...], "item_level"}.
    An earlier answer can be handed back with rows switched off or minimums changed. `item` is one that parse() has read already."""
    if mode not in ("flexible", "exact"):
        raise Problem("Pick flexible or exact.")
    build = opened(build)
    slot = category = base = special = aim = only = nothing = None
    need = what if isinstance(what, dict) else {}
    most = price_limit(need)
    corrupted = need["corrupted"] if isinstance(need.get("corrupted"), bool) else None          # None: either will do
    text = need.get("item") if need else what if isinstance(what, str) and what not in SLOTS else None
    if text is not None or item:
        item = item or parse(text)
        if item["unidentified"]:
            raise Problem("Identify the item first, then copy it again.")
        base, category = item["base"], category_of(bases()[item["base"]])
        only = None if category else base               # flasks and charms have no category here, so the exact type is asked for
        level = item_level or item["item_level"] or build["level"] or 100
        rows, lost = item_rows(item, mode, level)
        corrupted = item["corrupted"] if mode == "exact" else None          # estimate() asks for a unique this way
        if item["rarity"] == "UNIQUE":
            special = {"name": item["name"], "type": base, "corrupted": item["corrupted"]}
            rows = [r | {"on": False} for r in rows]               # the name finds it; the lines are there to switch on
            must, nice = rows, []
        elif mode == "exact":
            must, nice = rows, []
        else:
            rows.sort(key=lambda r: (-r["wanted"], bool(r["only"])))
            must, nice = rows[:2], rows[2:]
        must = must + lost
        for r in rows:
            r.pop("wanted"), r.pop("only")
        lvl = max(filter(None, (item["level"], build["level"])), default=None)
    else:
        slot = what if isinstance(what, str) else need.get("slot")
        if slot is not None and slot not in SLOTS:
            raise Problem("Pick a gear slot first.")
        base = need.get("base") if need.get("base") in bases() else None
        kind = need.get("kind") or (bases()[base]["kind"] if base else None)
        if slot and not kind:
            kind, base = worn_base(slot, build)
        base = base or (typical_base(kind) if kind else None)
        category = need.get("category") or (category_of(bases()[base]) if base in bases() else CATEGORY.get(kind))
        level = item_level or need.get("item_level") or build["level"] or 100
        aim = advice(need)
        only = aim["base"] if aim and base == aim["base"] and need.get("only_base") is not False else None
        if not category and base in bases():
            only = base                             # the site has no category for a few item types, such as traps: then only the exact one is asked for
        try:
            first, second = (need.get("must"), need.get("nice")) if "must" in need or "nice" in need or not slot else slot_wants(slot, build, base, level)
        except NoLines as why:
            first, second, nothing = (), (), no_lines(base) if str(why) == live.NO_LIST else str(why)
        must, nice = wants_rows(first, base, level, bool(aim)), wants_rows(second, base, level, bool(aim))
        if "add" in need:
            must.append(added(need["add"], base, level, must + nice))
        special = need.get("special")
        later = need.get("level")                   # the advice may be for a later level than his
        lvl = max(build["level"] or 1, later) if isinstance(later, int) and 0 < later <= 100 else build["level"]
    limit = craft.rules.capacity("RARE", bases()[base]["kind"] if base in bases() else None)
    if not item and not special and need.get("mode") != "exact":           # a real item has what it has
        checked(must, nice, base if base in bases() else None, bool(aim))
        crowded(must, nice, limit)
    asked, liked = [r for r in must if r["on"] and r["ids"]], [r for r in nice if r["on"] and r["ids"]]
    for r in liked:
        once(r)
    fit(asked, liked)
    why, bare_ = None, not (asked or liked or special)
    if bare_:                                               # the item type alone is still a search
        only = item["base"] if item else only
        nothing = " ".join((nothing or ("This item has no line to search for." if item else "No line is switched on." if must or nice else "No line is named."), f"Until a line is added, the search asks for the item type only{': ' + only if only else ''}."))
    if not build["league"]:
        why = "I don't know which league you play in, so there is no link. Import your character first."
    elif bare_ and not (category or only):
        why = "No line is left to search for, and I don't know the item type."
    out = []
    for name in ("good",) if special or bare_ else TIERS:           # the name finds a unique, and without lines all three would be the same search
        extra = [] if aim and name == "budget" else liked           # the measured item has none of the nice-to-haves
        search = query(asked, extra, name, category, lvl, special, corrupted, limit, most, only)
        url = None if why else link(search, build["league"])
        if url and weigh(search["query"]["stats"]) + OTHERS > LIMIT:
            raise Problem("This search asks for more lines than the trade site allows. Switch a few off.")
        price = rate(special["name"], build["league"], special["type"], corrupted=special.get("corrupted")) if special else going(url, build["league"])
        out.append({"name": name, "rows": [{"text": r["text"], "min": effective(r, name) if r["matched"] else None, "on": r["on"]} for r in must + (nice if extra or not aim else [])], "enough": enough(aim, only, asked, name), "extra": bool(extra), "price": price if price["amount"] is not None else None,
                    "why_unknown": price["why_unknown"], "choices": price["choices"], "url": url})
    can_add = [name for name, words in lines_of(base).items() if any(tiers(s, base, level) for s in resolve(words, base)["stats"])] if slot and base in bases() else []
    return {"mode": mode, "slot": slot, "category": category, "base": base, "lines_note": nothing if bare_ else None, "can_add": can_add, "item_level": level, "league": build["league"], "must": must, "nice": nice, "tiers": out, "why_no_link": why, "special": special, "corrupted": corrupted, "max_price": most, "aim": aim, "only_base": bool(only) if aim else None, "level": lvl,
            "unmatched": [r["text"] for r in must + nice if not r["matched"]], "buyout": "Instant buyout only, cheapest first."}


def worn_base(slot, build):
    """(kind, base or None) of a slot, from what he wears there."""
    hand, skill = slot.startswith("Weapon"), None
    if build["path"]:
        try:
            with measured(build) as facts:
                skill = facts["summary"].get("main_skill")          # also when it has no damage, because the hand is empty
                worn = engine("parts", timeout=120, xml=facts["path"], items=[{"slot": s} for s in ([slot, "Weapon 1"] if hand else [slot])])["items"]
        except Problem:
            if hand:                                    # unread hands are not empty hands
                raise
            worn = []
        here = {w["slot"]: w for w in worn if w["base"] in bases()}
        if slot in here:
            return here[slot]["kind"], here[slot]["base"]
        if hand:
            return empty_hand(slot, skill, here.get("Weapon 1"))
    elif hand:
        raise Problem("I don't know what you hold, so I can't tell which weapon to look for. Import your character first.")
    return SLOTS[slot], None


def weapons_for(skill):
    """The weapons a skill works with, in the game's words. []: any, such as a spell, or one of its variants does not say. None: no such skill gem."""
    return weapon_table().get(skill)


@lru_cache(1)
def weapon_table():
    """Some gems stand there once for each kind of weapon, all under one name, such as Parry. Together they say what works. When one of them does not say it,
    as in Path of Building 0.27.0, the others would be only some of the weapons, so none is named."""
    out = {}
    for block in re.split(r'\n\t\["', read("Gems.lua")):
        name, needs = re.search(r'\n\t\tname = "([^"]+)"', block), re.search(r'\n\t\tweaponRequirements = "([^"]*)"', block)
        if name and "grantedEffectId" in block:
            out.setdefault(name[1], []).append(needs[1].split(", ") if needs else [])
    return {name: list(dict.fromkeys(weapon for needs in variants for weapon in needs)) if all(variants) else [] for name, variants in out.items()}


def empty_hand(slot, skill, weapon):
    """What belongs in a hand that holds nothing: only what the main skill or the bow beside it makes certain."""
    needs = weapons_for(skill) or []
    if slot == "Weapon 2":
        if weapon and weapon["kind"] == "Bow" or not weapon and needs == ["Bow"]:
            return "Quiver", None
        raise Problem("Your file has nothing in the off hand, so I can't tell what to look for. Copy an item you like in the game and paste it under \"What is mine worth?\".")
    if len(needs) == 1 and needs[0] in ("Quarterstaff", *CATEGORY):
        return ("Staff", typical_base("Staff", "Warstaff")) if needs[0] == "Quarterstaff" else (needs[0], None)
    raise Problem("Your file has no weapon in this hand" + (f", and {skill} needs one of: {', '.join(needs)}" if needs else "") + ". Copy a weapon you like in the game and paste it under \"What is mine worth?\".")


# ---------------------------------------------------------------- prices
RARE = "Rare items have no permitted automatic price source. Open one of the searches, look at the cheapest similar items and note what you see."


def blank(why, name=None, choices=()):
    return {"name": name, "amount": None, "currency": None, "divine": None, "exalted": None, "text": "no price", "why_unknown": why, "choices": list(choices), "source": None}


def no_prices(league):
    """Why the saved prices say nothing about this league, or None. rates.py keeps one league only."""
    if not league:
        return "I don't know which league you play in."
    known = rates.book()
    if not rates.economy.FEED:
        return rates.why_empty(known)
    return None if league in (known["wanted"], known["league"]) and known["units"] else f"No prices are saved for {league}."


def rate(name, league=None, base=None, variant=None, corrupted=None):
    """The saved going rate of a currency, stackable or unique, in both units and with its age. Several versions come back as `choices`, and none is picked. Nothing is fetched."""
    league = league or his_league()
    if why := no_prices(league):
        return blank(why, name)
    found = rates.price(name, base, variant, corrupted)
    if found["divine"] is None:
        why = found["why_unknown"]
        return blank(why if found["choices"] else f"{why} {RARE}", name, found["choices"])
    divines = found["divine"] >= 1 and name != "Divine Orb"
    return {k: found[k] for k in ("name", "base", "variant", "divine", "exalted", "text", "listings", "thin", "why_thin", "checked", "age_minutes", "stale", "source")} | {
        "amount": found["divine"] if divines else found["exalted"], "currency": "Divine Orb" if divines else "Exalted Orb", "league": league, "choices": [],
        "old": found["age_minutes"] is None or found["age_minutes"] > 60 * FRESH_HOURS, "why_unknown": None}


def aged(names=(), league=None):
    """'The saved prices are 48 hours old.' when the exchange rate or one of these prices is too old to decide anything, else None."""
    ages = [rates.head()["age_minutes"], *(found["age_minutes"] for found in (rate(name, league) for name in names) if found["amount"] is not None)]
    if None in ages:
        return "The age of the saved prices is not known."
    hours = max(ages) // 60
    return f"The saved prices are {hours} hour{'' if hours == 1 else 's'} old." if max(ages) > 60 * FRESH_HOURS else None


def worth(amount, currency, league):
    """An amount of money in both units: {"amount", "currency", "divine", "exalted", "text"}. None when it is unknown or from a league without saved prices."""
    if amount is None or no_prices(league):
        return None
    got = rates.cost(amount, currency)
    return got if got["divine"] is not None else None


def exalted(amount, currency, league):
    """A price in Exalted Orbs, or None when the saved data can't convert it."""
    if currency == "Exalted Orb":
        return amount
    got = worth(amount, currency, league)
    return got and got["exalted"]


MONEY = ("Exalted Orb", "Divine Orb", "Chaos Orb")


def store():
    return live.STATE / "market" / "searches.json"


def readable(note):
    """Is this a whole note, as save() writes it?"""
    try:
        Date.fromisoformat(note["date"])
        return not isinstance(note["price"], bool) and 0 < note["price"] < 1e7 and note["currency"] in MONEY and isinstance(note["league"], str) and isinstance(note["url"], str)
    except (TypeError, ValueError, LookupError):
        return False


def put(shelves):
    """Writes the kept searches. If damaged notes were skipped, the old file stays beside it, so nothing is lost."""
    shelves.pop("damaged", None)
    if shelves.pop("skipped", None):
        live.write(store().with_name(f"searches.damaged-{datetime.now():%Y%m%d-%H%M%S-%f}.json"), store().read_text(encoding="utf-8"))
    live.write(store(), json.dumps(shelves, indent=1, ensure_ascii=False))


def shelf(strict=False):
    """The kept searches. A damaged file reads as empty, but before anything is written over it (`strict`) it is set aside.
    A damaged note is left out by itself, and "skipped" names its search."""
    try:
        found = json.loads(store().read_text(encoding="utf-8"))
        if isinstance(found, dict) and isinstance(found.get("searches"), list) and all(isinstance(s, dict) and s.get("id") and isinstance(s.get("links"), dict) and isinstance(s.get("notes"), list) for s in found["searches"]):
            skipped = [str(s.get("title") or s["id"]) for s in found["searches"] if not all(map(readable, s["notes"]))]
            for s in found["searches"]:
                s["notes"] = [n for n in s["notes"] if readable(n)]
            return found | ({"skipped": skipped} if skipped else {})
    except FileNotFoundError:
        return {"searches": [], "dropped": []}
    except ValueError:
        pass
    except OSError:
        if strict:
            raise Problem("The file with your saved searches is busy. Try again in a moment.") from None
    if strict:
        store().replace(store().with_name(f"searches.damaged-{datetime.now():%Y%m%d-%H%M%S-%f}.json"))
    return {"searches": [], "dropped": [], "damaged": True}


def from_notes(notes, league):
    """The middle of the player's own fresh notes for one exact search. Asking prices, so buyers often pay less. "left_out" names each note that can't be right."""
    since, today, left_out = (Date.today() - timedelta(days=FRESH_DAYS)).isoformat(), Date.today().isoformat(), []
    fresh = []
    for n in notes:
        value = exalted(n["price"], n["currency"], league) if n["league"] == league and n["date"] >= since else None
        if value is not None and n["date"] > today:
            left_out.append(f"{n['price']:g} {n['currency']} is dated {n['date']}, and that day has not come yet")
        elif value is not None:
            fresh.append((n, value))
    odd = []
    for i, (n, value) in enumerate(fresh):
        others = [v for k, (_, v) in enumerate(fresh) if k != i]
        if others and max(value / statistics.median(others), statistics.median(others) / value) > ODD:
            odd.append(i)
            left_out.append(f"{value:.4g} ex is more than ten times away from your other notes")
    fresh = [f for i, f in enumerate(fresh) if i not in odd]
    values = [value for _, value in fresh]
    if not values:
        return blank("; ".join(left_out)[:1].upper() + "; ".join(left_out)[1:] + "." if left_out else RARE if not notes else f"Your notes for this search are older than {FRESH_DAYS} days or from another league.") | {"left_out": left_out}
    middle = statistics.median(values)
    both = worth(middle, "Exalted Orb", league)
    divines = bool(both) and both["divine"] >= 1
    unit = middle / both["divine"] if divines else 1
    return {"name": None, "amount": neat(round(middle / unit, 2)), "currency": "Divine Orb" if divines else "Exalted Orb", "divine": both and both["divine"], "exalted": neat(round(middle, 2)),
            "text": both["text"] if both else f"{middle:g} ex", "low": neat(round(min(values) / unit, 2)), "high": neat(round(max(values) / unit, 2)), "notes": len(values), "newest": max(n["date"] for n, _ in fresh), "left_out": left_out,
            "league": league, "source": "note", "sure": len(values) >= 3, "choices": [], "why_unknown": None}


def going(url, league):
    """His notes for exactly this search. The link holds the league, every line and every limit, so any other search has its own notes."""
    return from_notes([n for s in shelf()["searches"] for n in s["notes"] if url and n.get("url") == url], league)


def saved():
    """The searches he kept. Each has "going_rates": one going rate for each of its versions, made from his notes."""
    found = shelf()
    rows = [s | {"going_rates": {name: from_notes([n for n in s["notes"] if n.get("url") == url], s.get("league")) for name, url in s["links"].items()}} for s in found["searches"]]
    why = "The file with your saved searches is damaged. It is kept aside when you save the next one." if found.get("damaged") else None
    if found.get("skipped"):
        why = "A damaged price note was left out of: " + ", ".join(f'"{title}"' for title in found["skipped"]) + ". Everything else still works."
    odd = [f'"{s.get("title") or s["id"]}": {text}.' for s in rows for text in dict.fromkeys(t for going_ in s["going_rates"].values() for t in going_.get("left_out") or [])]
    if odd:
        why = " ".join([why or "", "Price notes that are not used. In", *odd]).strip()
    return {"searches": rows, "why_unknown": why}


def save(draft=None, title=None, id=None, price=None, currency=None, league=None, date=None, version=None):
    """Keeps a search (`draft`), or notes a price he saw for a kept one (`id`, `version` budget, good or great, `price`, `currency`, `date` as 2026-12-21).
    A note belongs to that one version. `league` may be left out; when given it must be the one the search is for."""
    if id is None:
        links = {t["name"]: t["url"] for t in (draft or {}).get("tiers", []) if t.get("url")}
        if not links or not all(isinstance(u, str) and u.startswith(SITE) for u in links.values()):
            raise Problem("Only searches on the official trade site can be kept.")
        title = re.sub(r"[\x00-\x1f<>]", "", str(title or draft.get("slot") or draft.get("base") or "Search")).strip()[:60]
        kept = {"id": secrets.token_hex(4), "title": title, "links": links, "league": draft.get("league"), "slot": draft.get("slot"),
                "lines": ([draft["base"]] if draft.get("only_base") else []) + [r["text"] for r in draft.get("must", []) + draft.get("nice", []) if r.get("on")] or (["Item type only"] if draft.get("lines_note") else []), "added": Date.today().isoformat(), "notes": []}
    else:
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or not 0 < price < 1e7:
            raise Problem("Type the price as a number above 0.")
        if currency not in MONEY:
            raise Problem("Pick Exalted Orb, Divine Orb or Chaos Orb.")
        try:
            day = Date.fromisoformat(date) if date else Date.today()
        except (TypeError, ValueError):
            raise Problem("Write the day like 2026-12-21.") from None
        if day > Date.today():
            raise Problem("That day has not come yet.")
    with live.exclusive(store().with_suffix(".lock")):
        shelves = shelf(strict=True)
        if id is None:
            shelves["searches"].append(kept)
        else:
            kept = next((s for s in shelves["searches"] if s["id"] == id), None)
            if not kept:
                raise Problem("That search is not saved here.")
            if league and league != kept.get("league"):
                raise Problem(f"This search is for {kept.get('league')}. Make a new one for {league}.")
            if version is None and len(set(kept["links"].values())) == 1:
                version = next(iter(kept["links"]))
            if version not in kept["links"]:
                raise Problem("Say which search the price is from: " + ", ".join(kept["links"]) + ".")
            kept["notes"].append({"price": price, "currency": currency, "league": kept["league"], "date": day.isoformat(), "version": version, "url": kept["links"][version]})
        put(shelves)
    return kept


def drop(id):
    """Takes a search off the list. It stays in the file under "dropped"."""
    with live.exclusive(store().with_suffix(".lock")):
        shelves = shelf()                       # nothing is written unless the search is really there
        gone = [s for s in shelves["searches"] if s["id"] == id]
        if not gone:
            raise Problem("That search is not saved here.")
        shelves["searches"] = [s for s in shelves["searches"] if s["id"] != id]
        shelves["dropped"] = [*shelves.get("dropped", []), *(s | {"dropped": datetime.now().isoformat(timespec="seconds")} for s in gone)]
        put(shelves)
    return {"dropped": True}


# ---------------------------------------------------------------- selling, and craft or buy
def wanted(item, level=None):
    """The lines buyers look for, strongest first, with how good each roll is."""
    level, out = level or 100, []                      # buyers compare with every item, not only with those of this item level
    for line in item["lines"]:
        score, got = appeal(line["text"]), line["match"]
        if not got or not score or line["kind"] == "rune":
            continue
        number, count, spot = place(got["stats"][0], item["base"], level, got["value"], line["affix"]) if got["value"] is not None and line["kind"] not in ("implicit", "enchant") else (None, 0, None)      # only modifiers have tiers
        if number and abs(got["value"]) + 1e-6 < min(t["low"] for t in tiers(got["stats"][0], item["base"], level)):
            number = None                                                      # lower than any roll, so it has no tier
        strong = number is not None and number <= max(1, math.ceil(count / 3))
        out.append({"text": line["text"], "tier": f"tier {number} of {count}" if number else None, "strong": strong, "score": score + (2 if strong else 0),
                    "why": "Many buyers look for this" + (", and it is a high roll." if strong else ", but this roll is modest." if number else ".")})
    return sorted(out, key=lambda w: -w["score"])


def estimate(item_text, build=None):
    """For selling: a price only when one is really known, and where to look. "kind" says which: a "stack" and a "unique" stand in the price list, "gear" never does."""
    if len(item_text) > 8000:
        raise Problem("That is too long to be one item. Copy the item again in the game.")
    if is_stack(item_text):
        return stack(item_text, build)
    item = parse(item_text)
    if item["rarity"] == "UNIQUE":
        return unique(item, build)
    search = draft(None, build=build, item=item)
    if item["rarity"] == "RARE" and search["category"] and not search["lines_note"] and not search["why_no_link"]:
        search["lines_note"] = "The search includes every base of this kind."
    good = next(t for t in search["tiers"] if t["name"] == "good")               # "great" asks for more than this item has
    why = good["why_unknown"]
    if why == RARE:                                                            # the sentence fits what stands on the page
        why = f"{item['rarity'].title()} items have no permitted automatic price source."
        why += " " + search["why_no_link"] if search["why_no_link"] else RARE[RARE.index(".") + 1:].replace("one of the searches", "the search" if len(search["tiers"]) == 1 else "one of the searches")
    return {"kind": "gear", "not_covered": [], "name": item["name"], "rarity": item["rarity"].title(), "wanted": wanted(item), "wanted_source": "General knowledge of what players buy, not market data.", "search": search, "price": good["price"],
            "why_unknown": None if good["price"] else why, "choices": good["choices"]}


def unlisted(why, name):
    """Why this thing has no price, without the words about rare items."""
    return f"The public price list does not have {name}." if why.startswith(rates.ABSENT) else why


def unique(item, build):
    """One dated price for this version, what it leaves out, and one search. The list has one price for every roll, so the lines are not graded."""
    search = draft(None, "exact", build=build, item=item)
    found = search["tiers"][0]
    price, why, choices = found["price"], found["why_unknown"], found["choices"]
    if not price:
        why = unlisted(why, item["name"])
        if choices and item["corrupted"] and not any(c["corrupted"] for c in choices):
            why = f"The list has no price for a corrupted {item['name']}. Look at the others with care."
    leaves_out = []
    if price or choices:
        changed = [("corrupted", "Yours is corrupted. No price here counts what the corruption changed on it."), ("mirrored", "Yours is mirrored or split, and the list does not price those apart."),
                   ("sanctified", "Yours is sanctified, and the list does not price that apart."), ("quality", "The list does not count the quality of yours.")]
        kinds = {line["kind"] for line in item["lines"]}
        leaves_out = ["The list has one price for every roll of this item. A very good or poor roll can sell for more or less.", *(text for key, text in changed if item[key]),
                      *(["The list does not count the runes in yours."] if "rune" in kinds else []), *(["The list does not count the enchantment on yours."] if "enchant" in kinds else [])]
    return {"kind": "unique", "name": item["name"], "rarity": "Unique", "wanted": [], "wanted_source": None, "search": search, "price": price, "why_unknown": None if price else why, "choices": choices, "not_covered": leaves_out}


COUNT = r"(?:[1-9]\d{0,2}(?:(?:,\d{3})+|(?:\.\d{3})+|(?: \d{3})+)|[1-9]\d{0,5})"          # one kind of separator in a number
SIZE = re.compile(f"Stack Size: ({COUNT})/({COUNT})")
UNCUT = r"(?:[1-9]|1\d|20)"                            # the levels an uncut gem can have


@lru_cache(1)
def stack_names():
    """(the names of stacks, the names of gems) that the game data here and the crafting rules know. Never complete: a new league brings new ones, and a few old ones are missing."""
    def listed(file, form):
        try:
            return set(re.findall(form, read(file).replace("\r", ""), re.M))
        except OSError:
            return set()
    known, cut = listed("CurrencyNames.lua", r'^\s*\["[^"]+"\] = "([^"]+)"'), listed("Gems.lua", r'^\t\tname = "([^"]+)"')
    if not known or not cut:                            # half a list would doubt good names
        return frozenset(), frozenset()
    known |= listed("ModRunes.lua", r'^\t\["([^"]+)"\] = ') | {omen["name"] for omen in craft.rules.BOOK["omens"]}
    return frozenset(re.sub(r" \(Level \d+\)$", "", name) for name in known), frozenset(cut)


# Classes that no currency has. A class that is not here can be a new one, so nothing is concluded from it.
NOT_CURRENCY = {"Runes", "Soul Cores", "Idols", "Omen", "Omens", "Waystones", "Tablet", "Tablets", "Relics"}


@lru_cache(1)
def stack_sorts():
    """(the names of currency, {gem: {"Support", "Skill"}}), as far as the game data here says it. A few supports have the name of a skill."""
    currency = set(re.findall(r'^\s*\["Metadata/Items/Currency/[^"]+"\] = "([^"]+)"', read("CurrencyNames.lua").replace("\r", ""), re.M))
    gems = {}
    for block in re.split(r'\n\t\["', read("Gems.lua").replace("\r", "")):
        name, sort = re.search(r'\n\t\tname = "([^"]+)"', block), re.search(r'\n\t\tgemType = "([^"]+)"', block)
        if name and sort:
            gems.setdefault(name[1], set()).add("Support" if sort[1] == "Support" else "Skill")
    return currency, gems


def cannot_be(name, cls, rarity):
    """Whether this known name never has such an item class or rarity. A name that is not known can have any."""
    stacks, gems = stack_names()
    gear, gem = set().union(*CLASSES.values(), (b["kind"] + "s" for b in bases().values())), re.search(r"\bGems?$", cls)
    if name in gems:
        sorts = stack_sorts()[1].get(name)
        return not gem or rarity != "Gem" or cls.startswith("Uncut ") or bool(sorts) and cls in ("Support Gems", "Skill Gems") and cls.split()[0] not in sorts
    if name in stacks:
        return bool(gem) or rarity == "Gem" or cls in gear or name in stack_sorts()[0] and (rarity != "Currency" or cls in NOT_CURRENCY)
    return False


def one_off(a, b):
    """Whether one letter that is lost, added or wrong makes the one word out of the other."""
    a, b = sorted((a, b), key=len)
    same = next((i for i, x in enumerate(a) if x != b[i]), len(a))
    return a != b and (a[same:] == b[same + 1:] or len(a) == len(b) and a[same + 1:] == b[same + 1:])


def nearest(name):
    """The known name that is one letter off in one word, or in several words that no known name has, or None. It is only a hint and never a reason to refuse a copy:
    "Divne Or" is a damaged Divine Orb, but a new league could just as well bring a "Sivine Oru"."""
    names = frozenset().union(*stack_names())
    words, used = name.split(), {word for known in names for word in known.split()}
    for known in sorted(names):
        pairs = [(a, b) for a, b in zip(words, known.split()) if a != b] if len(known.split()) == len(words) else []
        if pairs and all(one_off(a, b) for a, b in pairs) and (len(pairs) == 1 or not used & {a for a, _ in pairs}):
            return known
    return None


def is_stack(text):
    """Whether a copy is currency, a gem, a rune or another thing that is not worn. Everything else is for parse()."""
    text = clean(text)
    rarity, cls = (re.search(rf"^{word}: (.+)$", text, re.M) for word in ("Rarity", "Item Class"))
    if not rarity or rarity[1] in ("Currency", "Gem"):
        return bool(rarity)
    gear = set().union(*CLASSES.values(), (b["kind"] + "s" for b in bases().values()))
    return bool(rarity[1] == "Normal" and cls and cls[1] not in gear and not base_of(text.split("\n----")[0].split("\n")[-1]))


def stack(text, build):
    """The going rate of one and of the whole stack. Only the name, the count and the level of an uncut gem are used, so only their lines must be whole.
    More than one stack holds is no damage: a currency tab keeps thousands in one place, and its copies say "1,234/20". No list here says how much such a tab can hold."""
    text = clean(text)
    parts = [[line for line in part.split("\n") if line] for part in re.split(r"\n-{4,}\s*(?:\n|$)", text)]
    head, lines = parts[0], [line for part in parts[1:] for line in part]
    sizes = [line for line in lines if line.startswith("Stack")]
    size = SIZE.fullmatch(sizes[0]) if len(sizes) == 1 else None
    if len(text) > 8000 or len(head) != 3 or not head[0].startswith("Item Class: ") or not head[1].startswith("Rarity: ") or {sort_of(line) for line in head[:2]} != {"head"} or not re.fullmatch(r"[^\W\d_][\w' ,:.!?&\u2019-]*(?: \((?:Level|Tier) [1-9]\d?\))?", head[2]) or sizes and not size:
        raise Problem("I can't trust this copy: its name or its stack size is not whole. Copy the item again in the game.")
    levels = [line for line in lines if re.match(r"(?:Item )?Level\b", line)]
    if re.match(r"Uncut (?:Skill|Support|Spirit) Gem\b", head[2]) and not (re.fullmatch(rf"[^()]+(?: \(Level {UNCUT}\))?", head[2]) and len(levels) < 2 and all(re.fullmatch(rf"(?:Item )?Level: {UNCUT}", line) for line in levels)):
        raise Problem("I can't trust this copy: the level of this gem is not whole. Copy the item again in the game.")
    if uncut := re.match(r"Uncut (Skill|Support|Spirit) Gem(?: \(Level (\d+)\))?", head[2]):
        if uncut[2] and any(line.startswith("Level: ") and line != f"Level: {uncut[2]}" for line in levels) or head[0].startswith("Item Class: Uncut S") and ("Support" in head[0]) != (uncut[1] == "Support"):
            raise Problem("I can't trust this copy: the name of this gem does not fit its level or its item class. Copy the item again in the game.")
    name, rarity, single = head[2], head[1].split(": ")[1], re.search(r"\bGems?$", head[0])
    (stacks, gems), plain, cls = stack_names(), re.sub(r" \(Level \d+\)$", "", name), head[0].split(": ")[1]
    if cannot_be(plain, cls, rarity):
        raise Problem(f"I can't trust this copy: {name} can't have this item class and rarity. Copy the item again in the game.")
    level = next((m[1] for line in lines if (m := re.fullmatch(r"(?:Item )?Level: ([1-9]\d?)", line))), None)
    if name.startswith("Uncut ") and "(" not in name and level:           # the list has one price for each level
        name += f" (Level {level})"
    league = opened(build)["league"]
    found = rate(name, league)
    price = found if found["amount"] is not None else None
    why = None if price else unlisted(found["why_unknown"], name)
    if stacks and not price and not found["choices"] and plain not in stacks | gems and not re.fullmatch(r"Uncut (?:Skill|Support|Spirit) Gem|Waystone \(Tier \d+\)", plain):
        near = nearest(plain)
        why = f'I don\'t know the name "{name}". It may be new, or a letter is wrong.' + (f" The closest name I know is {near}." if near else "")
    count, holds = (int(re.sub(r"\D", "", n)) for n in size.groups()) if size else (None, None)
    note = f"This is more than one stack holds ({holds}). That is right for a copy from a currency stash tab. From anywhere else, copy it again." if size and count > holds else None
    return {"kind": "stack", "name": name, "rarity": rarity, "wanted": [], "wanted_source": None, "search": None, "price": price, "why_unknown": why, "choices": found["choices"],
            "count": count, "total": worth(count, name, league or his_league()) if price and count else None,
            "count_note": note or ("This copy does not say how many you have, so this is the price of one." if price and not count and not single else None),
            "not_covered": ["Yours is corrupted, and the list does not price that apart."] if price and "Corrupted" in lines else []}


def usable(price, league):
    """(what it costs in Exalted Orbs or None, why it can't decide anything)."""
    if not price or price.get("amount") is None:
        return None, "I don't know what this costs to buy."
    if price.get("league") and price["league"] != league:
        return None, f"The price is from {price['league']}, not from your league."
    if outdated(price) or price.get("newest", "9999") < (Date.today() - timedelta(days=FRESH_DAYS)).isoformat():
        return None, "The price I know is too old to decide."
    if price.get("thin"):
        return None, price.get("why_thin") or "Hardly anyone sells this, so its price is not reliable."
    known = exalted(price["amount"], price["currency"], league)
    return known, None if known is not None else "I can't convert that price."


def said(chance):
    """A chance in words that never rounds up over the limit."""
    whole = round(chance * 100)
    return f"a little less than {whole}%" if chance < DECENT <= whole / 100 else f"about {whole}%"


def outdated(given):
    """Why one of the prices anywhere inside `given` is too old to decide anything, or None."""
    if isinstance(given, (list, tuple)):
        return next((why for x in given if (why := outdated(x))), None)
    if not isinstance(given, dict):
        return None
    minutes = given.get("age_minutes", 0)
    if minutes is None and given.get("amount", given.get("divine")) is not None:
        return "The age of one of these prices is not known."
    if given.get("old") or (minutes or 0) > 60 * FRESH_HOURS:
        return given["old"] if isinstance(given.get("old"), str) else f"One of these prices is {minutes // 60} hours old." if minutes else "One of these prices is old."
    return outdated(list(given.values()))


def craft_or_buy(route, price, league=None):
    """`route` is a craft option with "chance", "cost" and "breaks"; `price` is a rate, a going rate or None. Compares what each costs on average.
    A route that can lose something ("risk", "loss") or has an unknown part ("missing", "unpriced", "unknown", "why_unknown") is never recommended."""
    league, route = league or (price or {}).get("league"), route or {}
    old = aged() or outdated([route, price])
    if old:                                             # no comparison at all, only the age
        return {"choice": "look", "craft": None, "buy": None, "source": "estimate", "reason": f"{old} That is too old to compare crafting with buying."}
    known, doubt = usable(price, league)
    chance = route.get("chance")
    if isinstance(chance, bool) or not isinstance(chance, (int, float)) or not 0 <= chance <= 1:
        chance = None
    cost = route.get("cost") and exalted(route["cost"].get("amount"), route["cost"].get("currency"), league)
    average = cost / chance if cost and chance else None
    works = route.get("chance_text") or (said(chance) if chance is not None else None)
    out = {"craft": worth(average, "Exalted Orb", league), "buy": worth(known, "Exalted Orb", league), "source": "estimate"}
    if known is None:
        return out | {"choice": "look", "reason": f"{doubt} Look at this search first, note the cheapest price you see, and ask again."}
    other = next((x["league"] for x in (route, route.get("cost") or {}) if x.get("league") not in (None, league)), None)
    if other:
        return out | {"choice": "look", "reason": f"The cost of this craft is from {other}, not from your league."}
    if any(route.get(k) for k in ("missing", "unpriced", "unknown", "why_unknown")):
        return out | {"choice": "look", "reason": "A part of this craft or its price is unknown, so it can't be compared with buying."}
    if route.get("risk") not in (None, "none") or (route.get("loss") or {}).get("lines"):
        return out | {"choice": "buy", "reason": "This craft can cost you something the item already has. Buying is the safe way."}
    if average is None:
        return out | {"choice": "buy", "reason": "No craft with a known cost and chance gets you there, so buying is the clear way."}
    if route.get("breaks"):
        return out | {"choice": "buy", "reason": f"The craft would not fit your build: {route['breaks'][0]} Buy one that does."}
    if chance < DECENT:
        return out | {"choice": "buy", "reason": f"The craft works {works} of the time, so it may well fail more often than it works."}
    choice = "craft" if average < known * 0.8 else "buy"         # a failed try costs a new item too, so crafting must be clearly cheaper
    texts = [both["text"] if both else f"{value:.0f} ex" for both, value in ((out["craft"], average), (out["buy"], known))]
    return out | {"choice": choice, "reason": f"Crafting costs about {texts[0]} on average, because it works {works} of the time. Buying costs about {texts[1]}."}
