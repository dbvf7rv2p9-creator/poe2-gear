"""How tough enemies are at any area level, and reference damage for that level. Sources and doubts: notes: enemies.

area(80) | area("T15") | area("Riverside", tier=15, irradiated=True)   a number is always an area level, a tier is written "T15"; tier= is only for a named map
monster("Zekoa, the Headcrusher", 79) | monster("Quadrilla", 79, "rare", mods=["Increased Life"], waystone={"life": 22, "resist": 32})
  Only None as the name is a plain monster of that level. waystone: life, resist, effectiveness, damage, crit_less (percent).
  "choices" is not empty when several versions fit: ask which one, or show them all, and pass variant=choice["id"] or where="area name".
resist_table(80, "lightning")                                           raw and capped resistance of every map, citadel and pinnacle boss at that level
needs(80)                                                               reference damage with its assumptions; it never judges the player

Resistance depends on rarity, and on unique monsters also on the monster's level. "resist" is raw, "resist_capped" is what counts before Exposure.
Percentages are whole numbers. Results are plain dicts, ready for JSON. No network and no engine needed at run time.
After an engine update: python enemies.py build ENGINE_FOLDER   (rereads its Data; the "site" part of enemies_data.json, read from web pages, is kept)
"""
from difflib import get_close_matches
from functools import lru_cache
import json
from math import ceil, floor, inf, isfinite, log10
import os
from pathlib import Path
import re
from statistics import mean, median
import sys

HERE = Path(__file__).resolve().parent
DATA = HERE / "enemies_data.json"
ELEMENTS = ("fire", "cold", "lightning", "chaos")
RARITIES = ("normal", "magic", "rare", "unique")
TABLES = {"life": "Life", "armour": "Armour", "evasion": "Evasion", "accuracy": "Accuracy", "damage": "Damage", "ailment_threshold": "AilmentThreshold"}
WAYSTONE = ("life", "resist", "effectiveness", "damage", "crit_less")
RARE_SECONDS, BOSS_SECONDS = 3, 30
ENDGAME = 65                        # area level of a tier 1 map; campaign versions of a boss are all below it
TABLE_KINDS = ("pinnacle", "citadel", "map", "deadly map")
CHOOSE_BOSS = "No single resistance fits all pinnacle bosses; choose the boss."
BEFORE_PENETRATION = ("Before buying penetration, check the enemy's resistance to your hit after Exposure and curses. At zero or below, normal penetration adds nothing. "
                      "If the target or level is uncertain, compare zero resistance and a resistant target rather than assuming every boss has 50%.")


def whole(x):
    return floor(x + 0.5 + 1e-9)


@lru_cache(1)
def data():
    return json.loads(DATA.read_text(encoding="utf-8"))


def _about(x, digits=2):
    """Rounded so that it does not look measured."""
    if x <= 0:
        return 0
    x = round(x, digits - 1 - floor(log10(x)))
    return int(x) if x == int(x) else x


def _number(value, what, low=-inf, high=inf):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or not low <= value <= high:
        raise ValueError("%s must be a number%s" % (what, " from %g to %g" % (low, high) if isfinite(low) and isfinite(high) else " of at least %g" % low if isfinite(low) else ""))
    return value


def _level(level):
    if isinstance(level, bool) or not isinstance(level, int) or not 1 <= level <= 100:
        raise ValueError("level must be a whole number from 1 to 100")
    return level


def _base(kind, level):
    return data()["engine"]["levels"][kind][level - 1]


def _find(name, names, what):
    lower = {n.lower(): n for n in names}
    key = str(name).strip().lower()
    if key in lower:
        return lower[key]
    near = [lower[k] for k in lower if key and key in k][:3] or [lower[k] for k in get_close_matches(key, lower, 3)]
    raise ValueError("unknown %s: %s%s" % (what, name, ". Did you mean " + "; ".join(near) + "?" if near else ""))


def _place(name):
    places = data()["engine"]["areas"]
    name = _find(name, [a["name"] for a in places], "area")
    return max((a for a in places if a["name"] == name), key=lambda a: (a["map"], a["level"], len(a["monsters"])))


def _pick(name, level, variant=None, place=None):
    """The record, whether it is a boss, and every version that fits when their numbers differ. A boss is taken from its own part of the game: campaign or endgame."""
    d = data()
    bosses, monsters = d["site"]["bosses"], d["engine"]["monsters"]
    name = _find(name, [x["name"] for x in bosses + monsters], "monster")
    fit = [b for b in bosses if b["name"] == name]
    is_boss = bool(fit)
    fit = fit or [m for m in monsters if m["name"] == name]
    if variant is not None:
        exact = [r for r in fit if r["id"].strip("_") == str(variant).strip("_")]
        if not exact:
            raise ValueError("unknown version of %s: %s. Known: %s" % (name, variant, "; ".join(dict.fromkeys(r["id"] for r in fit))))
        return exact[0], is_boss, []
    if is_boss:
        fit = [b for b in fit if place and place["name"] in b["areas"]] or fit
        endgame = place["map"] if place else level >= ENDGAME
        fit = [b for b in fit if (b["level"] >= ENDGAME) == endgame] or fit
        nearest = min(abs(b["level"] - level) for b in fit)
        fit = [b for b in fit if abs(b["level"] - level) == nearest]
    different = {}
    for r in fit:
        different.setdefault(json.dumps([r[k] for k in ("life", "damage", "armour", "evasion", "energy_shield", "resist")]), r)
    different = list(different.values())
    return different[0], is_boss, different if len(different) > 1 else []


def _resist(ladder, rarity, level):
    """ladder is [normal, magic, rare, unique at the highest level]. Only the unique value has level steps."""
    if rarity != "unique":
        return ladder[RARITIES.index(rarity)]
    return [value for start, value in data()["site"]["unique_resist"]["/".join(map(str, ladder))] if level >= start][-1]


def monster(name=None, level=80, rarity=None, mods=(), waystone=None, variant=None, where=None):
    """One enemy. "base" is what PoE2DB's page shows; the top-level numbers include rarity, modifiers and waystone."""
    level, way, mods, rare_mods = _level(level), dict(waystone or {}), list(mods), data()["site"]["rare_mods"]
    if name is None:
        kind, is_boss, choices = {"name": "Plain monster", "id": None, "life": 1, "armour": 0, "evasion": 0, "energy_shield": 0, "damage": 1,
                                  "resist": {e: [0] * 4 for e in ELEMENTS}, "source": "engine"}, False, []
    elif not isinstance(name, str) or not name.strip():
        raise ValueError("a monster needs a name; only None means a plain monster")
    else:
        kind, is_boss, choices = _pick(name, level, variant, _place(where) if where is not None else None)
    rarity = ("unique" if is_boss else "normal") if rarity is None else rarity
    if rarity not in RARITIES:
        raise ValueError("rarity must be one of " + ", ".join(RARITIES))
    if set(way) - set(WAYSTONE):
        raise ValueError("unknown waystone field: " + ", ".join(sorted(set(way) - set(WAYSTONE))))
    for key, value in way.items():
        _number(value, "waystone " + key, {"life": -99, "damage": -100, "crit_less": 0}.get(key, -inf), 100 if key == "crit_less" else inf)
    effects = [rare_mods[_find(m, rare_mods, "monster modifier")] for m in mods]
    total = lambda key: sum(e.get(key, 0) for e in effects)
    bonus = data()["site"]["rarity"][rarity]
    base = {"life": _base("life", level) * kind["life"], "armour": _base("armour", level) * (1 + kind["armour"]), "evasion": _base("evasion", level) * (1 + kind["evasion"]),
            "accuracy": _base("accuracy", level), "damage": _base("damage", level) * kind["damage"]}
    base["energy_shield"] = base["life"] * kind["energy_shield"]
    life = base["life"] * (1 + bonus["life"] / 100) * (1 + total("life") / 100) * (1 + way.get("life", 0) / 100)
    resist = {e: _resist(kind["resist"][e], rarity, level) + total(e) + (way.get("resist", 0) if e != "chaos" else 0) for e in ELEMENTS}
    max_resist = {e: data()["engine"]["max_resist"] + total("max_" + e) for e in ELEMENTS}
    notes = []
    if choices:
        notes.append("%d versions fit. These numbers are the first; show them all or ask which one." % len(choices))
    if kind.get("summon"):
        notes.append("Only the summoned copy is on record. The enemy itself may have other numbers.")
    if is_boss:
        notes.append("Life is an estimate for one form, alone, before other phases and map modifiers. It was not measured in play.")
        if (kind["level"] >= ENDGAME) != (level >= ENDGAME):
            notes.append("Only a level %d version is on record here; its numbers are scaled to level %d." % (kind["level"], level))
        if rarity != "unique":
            notes.append("Simulation only: this boss is a unique monster.")
    if rarity == "unique" and any(len(data()["site"]["unique_resist"]["/".join(map(str, v))]) > 1 for v in kind["resist"].values()):
        notes.append("Its resistance changes with the monster's level, so check the level of the fight itself.")
    return {
        "name": kind["name"], "id": kind["id"], "level": level, "rarity": rarity, "life": whole(life),
        "energy_shield": whole(base["energy_shield"] * (1 + bonus["energy_shield"] / 100) + life * total("energy_shield") / 100),
        "armour": whole(_base("armour", level) * (1 + kind["armour"] + total("armour") / 100)), "evasion": whole(_base("evasion", level) * (1 + kind["evasion"] + total("evasion") / 100)),
        "accuracy": base["accuracy"], "accuracy_note": "Path of Building and PoE2DB's level table say this. PoE2DB's own monster pages show twice as much ({:,}); unresolved.".format(2 * base["accuracy"]),
        "damage": whole(base["damage"] * (1 + bonus["damage"] / 100) * (1 + (total("damage") + way.get("damage", 0)) / 100) * (1 + total("gain") / 100)),
        "damage_note": "A generic hit before the skill's own multiplier and damage type. Do not use it for survival advice.",
        "resist": resist, "resist_capped": {e: min(resist[e], max_resist[e]) for e in ELEMENTS}, "max_resist": max_resist,
        "toughness": way.get("effectiveness", 0) + total("toughness"), "regen": total("regen"),
        "crit_less": 100 - 100 * (1 - total("crit_less") / 100) * (1 - way.get("crit_less", 0) / 100), "debuff_less": bonus["debuff_less"],
        "base": {k: whole(v) for k, v in base.items()}, "life_multiplier": kind["life"], "resist_source": kind["source"], "where": kind.get("areas", []), "notes": notes,
        "choices": [{k: v for k, v in monster(name, level, rarity, mods, waystone, c["id"]).items()
                     if k in ("id", "where", "life", "energy_shield", "armour", "evasion", "damage", "resist", "resist_capped")} for c in choices],
        "life_steps": [["level %d" % level, _base("life", level)], ["this monster", kind["life"]], [rarity, 1 + bonus["life"] / 100],
                       ["modifiers", 1 + total("life") / 100], ["waystone", 1 + way.get("life", 0) / 100]],
    }


def resist_table(level, element):
    """One row per boss and resistance; versions with the same resistance share a row. level is the monster level of the fight."""
    level = _level(level)
    if element not in ELEMENTS:
        raise ValueError("element must be one of " + ", ".join(ELEMENTS))
    rows, cap, places = {}, data()["engine"]["max_resist"], [a for a in data()["engine"]["areas"] if a["map"]]
    for b in data()["site"]["bosses"]:
        if b["kind"] in TABLE_KINDS:
            raw = _resist(b["resist"][element], "unique", level)
            row = rows.setdefault((b["name"], b["kind"], raw), {"name": b["name"], "kind": b["kind"], "raw": raw, "capped": min(raw, cap), "own_levels": set(), "ids": [], "areas": []})
            row["ids"].append(b["id"])
            row["areas"] += [a for a in b["areas"] if a not in row["areas"]]
            row["own_levels"] |= {a["level"] for a in places if a["name"] in b["areas"] and b["name"] in a["bosses"]} or {b["level"]}
    rows = sorted(rows.values(), key=lambda r: (TABLE_KINDS.index(r["kind"]), r["name"]))
    for row in rows:
        row["own_levels"] = sorted(row["own_levels"])
        row["below_own_level"] = level < row["own_levels"][0]
    return {"level": level, "element": element, "cap": cap, "message": CHOOSE_BOSS, "rows": rows,
            "note": "Before map modifiers. The steps at monster levels 64 and 76 come from game data shown on third-party sites, not from a fight. Below its own level a boss is not normally met."}


@lru_cache(1)
def _typical():
    """Middle, low and high multipliers over the distinct monsters that live in maps, and the middle map boss."""
    names = sorted({n for a in data()["engine"]["areas"] if a["map"] for n in a["monsters"]})
    kinds = [_pick(n, 80)[0] for n in names]
    bosses = [b for b in data()["site"]["bosses"] if b["kind"] == "map"]
    spread = lambda rows, key: (lambda v: (v[len(v) // 10], median(v), v[len(v) * 9 // 10]))(sorted(r[key] for r in rows))
    return {"monsters": kinds, "bosses": bosses, "monster": {k: spread(kinds, k) for k in ("life", "damage", "armour", "evasion")},
            "boss": {k: spread(bosses, k) for k in ("life", "damage", "armour", "evasion")}}


def _resist_count(kinds, rarity, level, sample):
    out = {"monsters": len(kinds), "rarity": rarity, "sample": sample}
    for e in ELEMENTS:
        v = [_resist(k["resist"][e], rarity, level) for k in kinds]
        out[e] = {"resistant": sum(x > 0 for x in v), "none": v.count(0), "weak": sum(x < 0 for x in v), "average": round(mean(v), 1) if v else None}
    return out


def _tier(tier):
    m = re.fullmatch(r"(?:t|tier)?\s*(\d+)", str(tier).strip().lower())
    if not m or not 1 <= int(m[1]) <= 16:
        raise ValueError("map tiers go from 1 to 16")
    return 64 + int(m[1])


def area(where, tier=None, irradiated=False, corrupted=False):
    """What lives at an area level, map tier or named area. A map without a tier is shown at its lowest level. "tier" stays the map's own tier when the level is raised."""
    text, place = str(where).strip(), None
    if re.fullmatch(r"(?i)(t|tier)?\s*\d+", text):
        if tier is not None:
            raise ValueError("give a level or a tier, not both; tier= goes with the name of a map")
        level = _level(int(text)) if text.isdigit() else _tier(text)
    else:
        place = _place(text)
        level = place["level"]
        if tier is not None:
            if not place["map"]:
                raise ValueError(place["name"] + " is not a map")
            if _tier(tier) < level:
                raise ValueError("%s starts at level %d, tier %s is only level %d" % (place["name"], level, tier, _tier(tier)))
            level = _tier(tier)
    own_tier = level - 64 if 65 <= level <= 80 and (not place or place["map"]) else None
    level = _level(level + bool(irradiated) + bool(corrupted))
    t, rows = _typical(), {}
    for rarity in RARITIES + ("map_boss",):
        spread, bonus = t["boss" if rarity == "map_boss" else "monster"], data()["site"]["rarity"]["unique" if rarity == "map_boss" else rarity]
        life = [whole(_base("life", level) * x * (1 + bonus["life"] / 100)) for x in spread["life"]]
        rows[rarity] = {"life": life[1], "life_low": life[0], "life_high": life[2], "armour": whole(_base("armour", level) * (1 + spread["armour"][1])),
                        "evasion": whole(_base("evasion", level) * (1 + spread["evasion"][1])), "damage": whole(_base("damage", level) * spread["damage"][1] * (1 + bonus["damage"] / 100))}
    out = {"name": place["name"] if place else None, "level": level, "tier": own_tier,
           "also_at_levels": sorted({a["level"] for a in data()["engine"]["areas"] if place and a["name"] == place["name"]} - {place and place["level"]}),
           "base": {k: _base(k, level) for k in TABLES}, "typical": rows, "monsters": place["monsters"] if place else [], "bosses": []}
    known = {b["name"] for b in data()["site"]["bosses"]}
    for name in place["bosses"] if place else ():
        out["bosses"].append({k: v for k, v in monster(name, level, where=place["name"]).items()
                              if k in ("name", "id", "life", "energy_shield", "armour", "evasion", "damage", "resist", "resist_capped", "notes", "choices")}
                             if name in known else {"name": name, "life": None, "why_unknown": "no record of this boss was read"})
    here = [_pick(b["name"], level, place=place)[0] for b in out["bosses"] if b["life"]]
    out["resist"] = _resist_count([_pick(n, level)[0] for n in out["monsters"]] if place else t["monsters"], "normal", level, "monsters of this area" if place else "monsters found in maps")
    out["boss_resist"] = _resist_count(here if place else t["bosses"], "unique", level, "bosses of this area" if place else "all map bosses, not a forecast for one boss") if here or not place else None
    return out


def needs(level):
    """Reference damage that has to LAND, after resistance and misses, for an example monster in an unmodified map. It says nothing about whether a player is strong enough."""
    where = area(_level(level))
    normal, rare, boss = (where["typical"][k]["life"] for k in ("normal", "rare", "map_boss"))
    hard, extra = data()["site"]["hard_map"], data()["site"]["rare_mods"]["Increased Life"]["life"]
    harder = (1 + hard["life"] / 100) * (1 + hard["effectiveness"] / 100) * (1 + extra / 100)
    references = [
        {"label": "6-second reference", "dps": ceil(rare / 6), "means": "removes the life of an unmodified example rare in 6 seconds"},
        {"label": "%d-second reference" % RARE_SECONDS, "dps": ceil(rare / RARE_SECONDS), "means": "removes the same life in %d seconds" % RARE_SECONDS},
        {"label": "harder-map example", "dps": ceil(rare * harder / RARE_SECONDS),
         "means": "%d seconds again, for a rare with Increased Life in a map with %g%% more life and %g%% effectiveness" % (RARE_SECONDS, hard["life"], hard["effectiveness"])}]
    return {
        "level": level, "references": references, "range": {"low": _about(references[0]["dps"]), "high": _about(references[2]["dps"])},
        "text": ("{} example, not a gear check. An unmodified example rare has about {:,} life. Around {:,} damage per second actually reaching it would remove that life in about {} seconds of "
                 "uninterrupted attacking. Shields, modifiers, extra toughness and dodging can make the fight much longer. This is not your tooltip DPS. Try a few ordinary rares in a low-mod map "
                 "before changing gear. If only some take much longer, check their resistances and modifiers first.").format(
                     "Tier %d" % where["tier"] if where["tier"] else "Level %d" % level, _about(rare), _about(rare / RARE_SECONDS, 3), RARE_SECONDS),
        "before_buying_penetration": BEFORE_PENETRATION, "pinnacle_bosses": CHOOSE_BOSS,
        "normal": {"life": normal, "one_hit": normal, "two_hits": ceil(normal / 2)}, "rare": {"life": rare, "seconds": RARE_SECONDS, "dps": references[1]["dps"]},
        "map_boss": {"life": boss, "seconds": BOSS_SECONDS, "dps": ceil(boss / BOSS_SECONDS)},
        "tier_toughness": {"percent": None, "why_unknown": "Higher map tiers make normal, magic and rare monsters tougher. How much on 1.0 is not published, so it is left out here."},
        "if_target_resists": {str(r): round(100 / (100 - r), 2) for r in (30, 45, 75)},
        "assumes": ["one player", "example = the middle of all monster names found in maps, not weighted by how often they appear", "rare without life modifiers", "every second is spent hitting",
                    "damage counted after resistance, armour and misses", "energy shield not included"],
    }


def _lua_blocks(text, table):
    return re.findall(r'^%s\["([^"]+)"\] = \{(.*?)^\}' % table, text, re.S | re.M)


def _lua_list(body, key):
    m = re.search(r"^\t" + key + r" = \{(.*?)^\t\}", body, re.S | re.M)
    return [x.strip() for x in re.findall(r'"((?:[^"\\]|\\.)*)"', m[1])] if m else []


def build(engine):
    """Read the engine's Lua tables again. Returns the new data and writes nothing; stops if the files no longer look as expected."""
    engine, site = Path(engine), json.loads(DATA.read_text(encoding="utf-8"))["site"]
    misc, places, spectres = ((engine / "Data" / (n + ".lua")).read_text(encoding="utf-8") for n in ("Misc", "WorldAreas", "Spectres"))
    levels, seen = {}, {}
    for key, lua in TABLES.items():
        m = re.search(r"data\.monster%sTable = \{([^}]*)\}" % lua, misc)
        levels[key] = [round(float(x), 2) if key == "damage" else int(x) for x in m[1].split(",") if x.strip()] if m else []
        if len(levels[key]) != 100 or levels[key] != sorted(levels[key]):
            raise ValueError("monster%sTable is not 100 rising numbers" % lua)
    cap = re.search(r'monsterConstants = \{.*?\["base_maximum_all_resistances_%"\] = (\d+)', misc, re.S)
    areas = []
    for _, body in _lua_blocks(places, "worldAreas"):
        name, monsters, bosses = re.search(r'^\tbaseName = "(.*)",', body, re.M)[1], _lua_list(body, "monsterVarieties"), _lua_list(body, "bossVarieties")
        if monsters or bosses:
            areas.append({"name": name, "level": int(re.search(r"^\tlevel = (\d+)", body, re.M)[1]), "map": "isMap = true" in body, "monsters": monsters, "bosses": bosses})
    in_maps, monsters, hostile = {n for a in areas if a["map"] for n in a["monsters"]}, [], site["hostile"]
    for key, body in _lua_blocks(spectres, "minions"):
        number = lambda k: float((re.search(r"^\t%s = (-?[\d.]+)," % k, body, re.M) or (0, 0))[1])
        name, short = re.search(r'^\tname = "(.*)",', body, re.M)[1], key.split("/")[-1]
        ladder = site["monster_resist"].get(short)
        monsters.append({"name": name, "id": short, "family": (re.search(r'monsterCategory = "(.*)"', body) or (0, ""))[1], "maps": name in in_maps, "life": number("life"),
                         "damage": number("damage"), "armour": number("armour"), "evasion": number("evasion"), "energy_shield": number("energyShield"),
                         "resist": ladder or _ladders({e: (int(number(e + "Resist")), int(number("companion" + e.title() + "Resist"))) for e in ELEMENTS}, site["unique_resist"]),
                         "source": "poe2db" if ladder else "engine"})
        if re.search(r"Spectre_*$", short) and short not in site["spectre_checked"]:
            monsters[-1]["summon"] = True
    for m in monsters:                                          # the engine lists what you summon; two of those are weaker than the enemy
        m.update(next(({k: v for k, v in h.items() if k != "replaces"} | {"source": "poe2db"} for h in hostile if h["replaces"] == m["id"]), {}))
    for h in hostile:
        same = next((m for m in monsters if m["name"] == h["name"]), None)
        if same and h["id"] not in {m["id"] for m in monsters}:
            monsters.append(same | {k: v for k, v in h.items() if k != "replaces"} | {"source": "poe2db"})
    if len(monsters) < 300 or len(areas) < 200 or not cap or any(m["life"] <= 0 or m["damage"] < 0 for m in monsters) or in_maps - {m["name"] for m in monsters}:
        raise ValueError("Spectres.lua, WorldAreas.lua or Misc.lua changed shape, %d monsters and %d areas read" % (len(monsters), len(areas)))
    version = re.search(r'<Version number="([^"]+)"', (engine / "manifest.xml").read_text(encoding="utf-8"))
    return {"engine": {"version": version[1] if version else "unknown", "max_resist": int(cap[1]), "levels": levels, "areas": areas, "monsters": monsters}, "site": site}


def _ladders(pairs, families):
    """The engine holds the normal and rare values; the families, read from web pages, add magic and unique. Equal fire, cold and lightning is a family of its own."""
    out, trio = {}, len({pairs[e] for e in ELEMENTS[:3]}) == 1
    for e, pair in pairs.items():
        fit = [f for f in ([int(x) for x in key.split("/")] for key in families) if (f[0], f[2]) == pair]
        if len(fit) > 1:
            if pair[0] > 0:                                     # 30/30/30/15 and 75/60/50/30 belong to monsters that resist all three
                fit = [f for f in fit if (len(families["/".join(map(str, f))]) == 1) == (trio and e != "chaos")]
            else:                                               # major weakness: -15 for fire, -30 for the others
                fit = [f for f in fit if (f[3] == -15) == (e == "fire")]
        if len(fit) != 1:
            raise ValueError("no known resistance family for %s %d/%d" % ((e,) + pair))
        out[e] = fit[0]
    return out


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "build":
        fresh = build(sys.argv[2])
        spare = DATA.with_suffix(".tmp")
        spare.write_text(json.dumps(fresh, ensure_ascii=False, separators=(",", ":")).replace('},{"name"', '},\n{"name"') + "\n", encoding="utf-8")
        os.replace(spare, DATA)
        print("Path of Building %s: %d monsters, %d areas" % (fresh["engine"]["version"], len(fresh["engine"]["monsters"]), len(fresh["engine"]["areas"])))
    elif len(sys.argv) == 2:
        print(json.dumps(area(sys.argv[1]) | {"needs": needs(area(sys.argv[1])["level"])}, indent=1, ensure_ascii=False))
    else:
        sys.exit(__doc__)
