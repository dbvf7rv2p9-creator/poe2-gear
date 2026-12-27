"""What to look for: which drops matter for this build, and a ten-second check for a found item. Everything comes from the build and the game data."""
from functools import lru_cache
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

HOST = Path(__file__).resolve().parent
if str(HOST) not in sys.path:
    sys.path.insert(0, str(HOST))
from economy import PAGES
import live
import rates
import market
from stage import mana_first

DATA = json.loads((HOST / "lookout.json").read_text(encoding="utf-8"))
SLOTS = tuple(DATA["slots"])
STAGES = ("now", "next", "endgame")
ELEMENTS = ("fire", "cold", "lightning")
MONEY = 0.05                                    # divines; from here a drop is worth a trip to the exchange

# ---------------------------------------------------------------- game data
CLASSES = {"Bow": "Bows", "Quiver": "Quivers", "Body Armour": "Body Armours", "Helmet": "Helmets", "Gloves": "Gloves", "Boots": "Boots", "Ring": "Rings", "Amulet": "Amulets", "Belt": "Belts", "Jewel": "Jewels", "Charm": "Charms"}
SUFFIX = {"Evasion": "dex", "Armour": "str", "Energy Shield": "int", "Armour/Evasion": "str_dex", "Evasion/Energy Shield": "dex_int", "Armour/Energy Shield": "str_int"}


@lru_cache(maxsize=1)
def bases():
    out = []
    for name in ("bow", "quiver", "body", "helmet", "gloves", "boots", "ring", "amulet", "belt", "jewel", "flask"):
        text = (live.ENGINE / f"Data/Bases/{name}.lua").read_text(encoding="utf-8")
        for body in re.findall(r'itemBases\["[^"]+"\] = \{(.*?)\n\}', text, re.S):
            get = lambda pattern, other=None: (re.search(pattern, body) or [None, other])[1]
            kind, sub = get(r'\ttype = "(.*?)"'), get(r'subType = "(.*?)"')
            cls = f"{sub} Flasks" if kind == "Flask" else CLASSES.get(kind)
            if not cls or not get(r'\tname = "(.*?)"'):
                continue
            base = {"name": get(r'\tname = "(.*?)"'), "class": cls, "sub": sub, "level": int(get(r"req = \{[^}]*level = (\d+)", 1)), "hidden": "hidden = true" in body, "implicit": get(r'implicit = "(.*?)"')}
            base |= {key: int(get(rf"req = \{{[^}}]*\b{key} = (\d+)", 0)) for key in ("str", "dex", "int")}
            if name in ("body", "helmet", "gloves", "boots"):
                base |= {key: float(get(rf"armour = \{{[^}}]*\b{word} = ([\d.]+)", 0)) for key, word in (("armour", "Armour"), ("evasion", "Evasion"), ("energy_shield", "EnergyShield"))}
            if name == "bow":
                base |= {key: float(get(rf"\b{word} = ([\d.]+)", 0)) for key, word in (("low", "PhysicalMin"), ("high", "PhysicalMax"), ("speed", "AttackRateBase"))}
            out.append(base)
    return out


def base_named(name, cls=None):
    return next((b for b in bases() if b["name"] == name and cls in (None, b["class"])), None)


def best_bases(cls, sub, level, count):
    """The strongest ordinary bases he can wear: physical damage per second for bows, the matching defence for armour."""
    plain = [b for b in bases() if b["class"] == cls and b["level"] <= level and not b["hidden"] and not b["name"].startswith(("Runeforged", "Runemastered")) and (cls == "Bows" or b["sub"] == sub)
             and "reduced Projectile Range" not in (b["implicit"] or "")]
    return sorted(plain, key=lambda b: -((b["low"] + b["high"]) * b["speed"] if cls == "Bows" else b["evasion"] + b["energy_shield"] + b["armour"]))[:count]


MISSING = set()                                 # lists that were needed here and are not saved yet. updates.py gets them in the background


@lru_cache(maxsize=None)
def _pool(path, stamp):
    return json.loads(path.read_text(encoding="utf-8"))["mods"]


def pool(name):
    if not PAGES:
        return []
    path = live.STATE / f"craft/{name}.json"
    try:
        return _pool(path, path.stat().st_mtime_ns)
    except (OSError, ValueError, KeyError):
        MISSING.add(name)
        return []


def tiers(name, family, match=""):
    return sorted((m for m in pool(name) if m["group"] == "normal" and m["families"] == [family] and (len(m["lines"]) == 1 or family == "BaseLocalDefences") and match in m["lines"][0]), key=lambda m: m["level"])


RANGE = re.compile(r"\((-?[\d.]+)-(-?[\d.]+)\)|(?<![\w.])(-?\d+(?:\.\d+)?)")


def ranges(line):
    return [(float(a or c), float(b or c)) for a, b, c in RANGE.findall(line)]


def plain(value):
    return f"{value:g}"


def words(line):
    if line.startswith("Adds"):
        return RANGE.sub("#", line)
    return re.sub(r"\s+", " ", RANGE.sub("", line)).replace("+%", "%").strip("+ ").strip()


def span(line):
    parts = [plain(a) if a == b else f"{plain(a)}-{plain(b)}" for a, b in ranges(line)]
    return " to ".join(parts[:2]) if line.startswith("Adds") else parts[0] if parts else ""


def least(line):
    lows = [a for a, _ in ranges(line)]
    return sum(lows[:2]) / len(lows[:2]) if line.startswith("Adds") else lows[0]


def row(name, family, match, cap, on=True):
    """One line to look for, with what counts as low, fine and great among the tiers that open at item level `cap`. A benchmark, never a reason to drop an item."""
    every = tiers(name, family, match)
    found = [t for t in every if t["level"] <= cap]
    if not found:
        return None
    join = lambda tier, part: " and ".join(part(line) for line in tier["lines"])
    great, fine = found[-1], found[-2 if len(found) > 1 else -1]
    out = {"text": join(great, words), "min": round(least(fine["lines"][0]), 1), "kinds": ["explicit"], "on": on, "side": great["side"], "low": None, "fine": join(fine, span), "great": join(great, span),
           "opens_at": great["level"], "at_item_level": cap, "source": "game data"}
    if len(every) == 1:                          # one tier only: judge the roll inside it
        low, high = ranges(great["lines"][0])[0]
        middle = -(-(low + high) // 2)
        out |= {"min": low, "fine": None, "great": plain(high)} if low == high else {"min": low, "fine": plain(low), "great": plain(high)} if middle >= high else {"min": middle, "fine": f"{plain(middle)} or more", "great": plain(high)}
    if out["fine"] and not (len(every) == 1 and out["min"] == ranges(great["lines"][0])[0][0]):
        out["low"] = "under " + (f"an average of {plain(out['min'])}" if great["lines"][0].startswith("Adds") else plain(out["min"]))
    out["min"] = int(out["min"]) if float(out["min"]).is_integer() else out["min"]
    return out


# ---------------------------------------------------------------- the build
ATTRIBUTES = {"str": "Strength", "dex": "Dexterity", "int": "Intelligence"}
ARMOUR = ("helmet", "body", "gloves", "boots")


def gives(lines):
    """What the lines of an item add to resistances, attributes and Spirit."""
    out = dict.fromkeys((*ELEMENTS, "chaos", *ATTRIBUTES, "spirit"), 0.0)
    for line in lines:
        found = re.fullmatch(r"\+?(-?\d+(?:\.\d+)?)%? to (.+)", line)
        if not found or "aximum" in found[2]:
            continue
        value, target = float(found[1]), found[2]
        if target == "Spirit":
            out["spirit"] += value
        elif "Resistance" in target:
            for e in (*ELEMENTS, "chaos"):
                out[e] += value if e.title() in target or ("all Elemental" in target and e in ELEMENTS) else 0
        else:
            for key, name in ATTRIBUTES.items():
                out[key] += value if name in re.split(r", | and ", target) or target == "all Attributes" else 0
    return out


def character(given):
    """(facts, stats, build text, why not). The only place that knows stage.py: it prepares the build and measures that copy, never the raw file."""
    try:
        import stage
    except ImportError:
        return None, {}, None, "The character check is not installed yet."
    try:
        found = stage.facts({k: given[k] for k in ("path", "level", "area_level") if given.get(k) is not None})
        if not found["ok"]:
            return None, {}, None, found.get("why_unknown") or "This build could not be checked."
        text = Path(found["xml"]).read_bytes().decode("utf-8")
        summary = stage.measure(text)
        doubt = stage.spirit(summary)
        free = summary["stats"].get("SpiritUnreserved") if not doubt else -doubt["short"] if doubt["sure"] and doubt["short"] else None       # None: only the game knows
        return found | {"skill": summary.get("main_skill"), "usable": stage.wearing(text, summary), "skill_given": stage.from_item(summary), "skill_stuck": stage.stuck(stage.main_gem(summary)), "free_spirit": free, "spirit_open": bool(doubt) and free is None}, summary["stats"], text, None
    except Exception:
        return None, {}, None, "This build could not be checked. Try again in a moment."


def read(build):
    """The facts this page needs. Takes a path, {"path", "level", "area_level"} or facts read before. What could not be measured is None."""
    if isinstance(build, dict) and "resist" in build:
        return build
    given = dict(build) if isinstance(build, dict) else {"path": build}
    try:
        head = ET.parse(given["path"]).getroot().find("Build").attrib
        file_level = int(head.get("level") or 1)
    except (OSError, ET.ParseError, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("This build file cannot be read.") from exc
    found, stats, text, why = character(given)
    named = lambda *keys: next((v for v in keys if v and v != "None"), None)
    facts = {"path": str(given["path"]), "checked": bool(found), "why_unknown": why, "level": int(found["level"] if found else given.get("level") or file_level), "class": named(head.get("ascendClassName"), head.get("className")),
             "resist": dict.fromkeys((*ELEMENTS, "chaos")), "doubt": {}, "attributes": {a: (None, None) for a in ATTRIBUTES}, "spirit": None, "area_level": None, "area_known": False, "main_skill": None, "unusable": [], "notes": [], "worn": {}, "weapon": None, "skill": None}
    if not found:
        return facts
    facts["chaos_immune"], facts["mana_first"] = stats.get("ChaosInoculation", False), mana_first(stats) == "all" and ("both" if stats.get("EnergyShield") else "mana")
    facts |= {"usable": found["usable"], "class": named(found["ascendancy"], found["class"]), "area_level": found["area_level"], "area_known": found["area_known"], "main_skill": found["main_skill"], "skill": found["main_skill"] or (found.get("skill") if market.weapons_for(found.get("skill")) is not None else None), "unusable": list(found["unusable"]), "notes": list(found["warnings"]),
              "attributes": {a: (stats.get(a.title()), stats.get(f"Req{a.title()}")) for a in ATTRIBUTES}, "skill_given": found.get("skill_given"), "skill_stuck": found.get("skill_stuck"), "spirit": found["free_spirit"], "spirit_open": found["spirit_open"]}
    if not found["area_known"]:
        facts["notes"].append(found.get("area_why") or "Your area is unknown, so this assumes the usual one for your level.")
    root = ET.fromstring(text)
    texts = {i.get("id"): [x.strip() for x in (i.text or "").strip().splitlines()] for i in root.iter("Item")}
    chosen = root.find("Items")
    sets = chosen.findall("ItemSet") if chosen is not None else []
    current = next((s for s in sets if s.get("id") == chosen.get("activeItemSet")), sets[0] if sets else None)
    for slot in current.findall("Slot") if current is not None else []:
        lines = texts.get(slot.get("itemId"))
        if lines:
            if slot.get("name") == "Weapon 1":          # every weapon type, also under the longer name of a magic item
                facts["weapon"] = next((b["kind"] for line in lines[1:4] if (b := market.base_of(line))), None)
            base = next((b for line in lines[1:4] if (b := base_named(line))), None)
            start = next((n for n, line in enumerate(lines) if line.startswith("Implicits:")), len(lines))
            mods = [re.sub(r"\{[^}]*\}", "", line) for line in lines[start + 1:]]
            facts["worn"][slot.get("name")] = {"base": base, "name": base["name"] if base else lines[min(2, len(lines) - 1)], "lines": mods, "head": lines[:start], "gives": gives(mods), "why_not": why_not(base, lines, facts)}
    # A resistance that partly comes from gear he can't use is not his.
    for e in facts["resist"]:
        value, guilty = stats.get(f"{e.title()}Resist"), [w["name"] for w in facts["worn"].values() if w["why_not"] and w["gives"][e]]
        facts["resist"][e] = None if guilty else value
        if guilty:
            facts["doubt"][e] = guilty
    return facts


def why_not(base, lines, facts):
    """Why he can't use this item, or None."""
    if not base:
        return None
    less = 1 - sum(float(m[1]) for line in lines if (m := re.fullmatch(r"(\d+)% reduced Attribute Requirements", line))) / 100
    named = next((int(m[1]) for line in lines if (m := re.fullmatch(r"LevelReq: (\d+)", line))), 0)
    out = [f"level {max(base['level'], named)}"] if max(base["level"], named) > facts["level"] else []
    for key, name in ATTRIBUTES.items():
        have = facts["attributes"][key][0]
        if have is not None and base[key] * less > have:
            out.append(f"{base[key] * less:g} {name} (you have {have:g})")
    return "It needs " + " and ".join(out) + "." if out else None


def short_of(facts):
    """Known resistances under 75, the largest gap first."""
    return sorted(((75 - v, e) for e in ELEMENTS if (v := facts["resist"].get(e)) is not None and v < 75), reverse=True)


def for_him(facts):
    """Whether this page is written for his build. None when that is not known."""
    if facts.get("chaos_immune"):
        return False                             # its lists count Life, and his stays 1
    if facts["class"] not in ("Deadeye", "Ranger"):
        return False if facts["class"] else None
    bow, needs = facts.get("weapon") == "Bow", market.weapons_for(facts.get("skill"))
    if facts.get("weapon") and not bow or needs == [] or needs and "Bow" not in needs and not any(n.startswith("Any ") for n in needs):
        return False                             # another weapon in his hand, or a main skill that no bow shoots
    return True if bow or needs and "Bow" in needs else None


def suited(text, facts):
    """The same advice for Chaos Inoculation, where Life does nothing."""
    return DATA["immune"].get(text, text) if facts.get("chaos_immune") else text


def warnings(facts):
    out = []
    if for_him(facts) is not True:
        what = f"main skill is {facts['skill']}" if facts.get("skill") else f"weapon is a {facts['weapon']}" if facts.get("weapon") else ""
        out.append(DATA["only_for"] + (f" Your {what}" if what else " I can't see your main skill") + (f", and your class is {facts['class']}" if facts["class"] not in (None, "Deadeye", "Ranger") else "") + ". So you see only what helps every character.")
    if facts["why_unknown"]:
        out.append(facts["why_unknown"])
    if facts.get("chaos_immune"):
        out.append("With Chaos Inoculation, Life does nothing for you. " + ({"mana": "Your mana takes the damage, so mana is what keeps you alive.", "both": "Energy shield and mana are what keep you alive."}[facts["mana_first"]] if facts.get("mana_first") else "Energy shield is what keeps you alive."))
    out += facts["unusable"]
    heavy = [f"{w['name']}: {w['why_not']}" for w in facts["worn"].values() if w["why_not"]]
    if heavy:
        out.append("You can't use some gear in your file, so nothing is compared with it. " + " ".join(dict.fromkeys(heavy)))
    return out + facts["notes"]


def swap(facts, base, slot):
    """Can he wear this base right now, after losing what the old item gave? {"now": true|false|null, "why": [text], "source"}. The new item's own modifiers are not counted."""
    out = {"now": None, "why": [], "source": "estimate"}
    if not facts["checked"] or not base or slot not in SLOTS or any(have is None for have, _ in facts["attributes"].values()):
        return out | {"why": ["Not checked: " + (facts["why_unknown"] or "your attributes are not known.")]}
    best = None
    own = gives([re.sub(r"\((-?[\d.]+)-(-?[\d.]+)\)", r"\1", line) for line in (base["implicit"] or "").split("\\n")])      # built in, at its lowest roll
    for place in DATA["slots"][slot]["worn"] or [""]:
        old, why = facts["worn"].get(place), []
        lost = {k: v - own[k] for k, v in (old["gives"] if old else gives([])).items()}
        if base["level"] > facts["level"]:
            why.append(f"It needs level {base['level']}.")
        for key, name in ATTRIBUTES.items():
            have, need = facts["attributes"][key]
            left = have - lost[key]
            others = max([w["base"][key] for p, w in facts["worn"].items() if p != place and w["base"] and not w["why_not"]] or [0])
            gear = max([w["base"][key] for w in facts["worn"].values() if w["base"]] or [0])
            if (need or 0) > gear:               # the highest demand comes from a gem
                others = max(others, need)
            took = f" after you take off {old['name']}" if old and lost[key] > 0 else ""
            if base[key] > left:
                why.append(f"It needs {base[key]} {name}. You would have {left:g}{took}, {base[key] - left:g} short.")
            elif others > left and lost[key] > 0:
                why.append(f"Your other gear or gems need {others:g} {name}. You would have {left:g}{took}, {others - left:g} short unless the new one gives it.")
        if facts["spirit"] is not None and lost["spirit"] > 0 and facts["spirit"] - lost["spirit"] < 0:
            why.append(f"You would be {lost['spirit'] - facts['spirit']:g} Spirit short after you take off {old['name']}, unless the new one gives it.")
        elif facts.get("spirit_open") and lost["spirit"] > 0:
            why.append(f"You lose {lost['spirit']:g} Spirit when you take off {old['name']}, unless the new one gives it. Check in the game that your buffs still fit.")
        if best is None or len(why) < len(best):
            best = why
    return out | {"now": not best, "why": best}


# ---------------------------------------------------------------- prices
def price(name, base=None):
    """Going rate in both units, from rates.py. An old one says so in its text."""
    unknown = lambda why: {"divine": None, "exalted": None, "text": "price unknown", "why_unknown": why}
    try:
        got = rates.price(name, base=base)
    except Exception:
        return unknown("The price list could not be read.")
    if got.get("divine") is None:
        return unknown(got.get("why_unknown") or "No saved price.")
    return got | {"text": f"{got['text']}, old estimate: check again"} if got.get("stale") else got


# ---------------------------------------------------------------- which lines belong to which item
SLOT_OF = {spec["class"]: slot for slot, spec in DATA["slots"].items() if spec["class"]}


def recipes():
    from recipes import RECIPES
    return {r["id"]: r for r in RECIPES}


def defence_of(slot, facts, stage="now"):
    """The defence type of a slot: the guide's for a later stage, else that of the item he wears there."""
    planned = DATA["defence"][stage].get(slot)
    worn = facts["worn"].get((DATA["slots"][slot]["worn"] or [""])[0]) or {}
    return planned or (stage == "now" and worn.get("base") and worn["base"]["sub"]) or "Evasion"


def rows_for(slot, facts, cap, base=None, families=None):
    """(first lines, other lines) from the pool of exactly this base. `families` replaces the usual first lines."""
    spec = DATA["slots"][slot]
    part, name = spec, spec["pool"]
    if "pools" in spec:
        name = base["name"] if base else name
        part = spec["pools"].get(name)
    elif slot in ARMOUR:
        name = f"{name}_{SUFFIX.get(base['sub'] if base else defence_of(slot, facts))}"
    if not name or not part:
        return [], []
    use = lambda some: [(f, m) for f, m in some if not (f == "IncreasedLife" and facts.get("chaos_immune"))]
    first = [row(name, f, m, cap) for f, m in use(families or part["look_for"])]
    other = [row(name, f, m, cap, on=False) for f, m in use(part["good"])]
    if spec.get("resist"):
        lacking = [e for _, e in short_of(facts)]
        first += [row(name, f"{e.title()}Resistance", "", cap) for e in lacking]
        chaos = facts["resist"].get("chaos")
        rest = [e for e in ELEMENTS if e not in lacking] + (["chaos"] if not facts.get("chaos_immune") and (chaos is None or chaos < 30) else [])
        other += [row(name, f"{e.title()}Resistance", "", cap, on=False) for e in rest]
    for key, family in ATTRIBUTES.items():
        have, need = facts["attributes"][key]
        if have is not None and need and have < need:
            other.append(row(name, family, "", cap, on=False))
    seen, out = set(), ([], [])
    for place, found in zip(out, (first, other)):
        for r in found:
            if r and r["text"] not in seen:
                seen.add(r["text"])
                place.append(r)
    return out


def limits(slot, rarity="Rare"):
    if rarity == "Magic":
        return "A blue item holds at most one prefix and one suffix."
    return f"Some of these, never all. A rare one holds at most {'2 prefixes and 2 suffixes' if slot == 'jewel' else '3 prefixes and 3 suffixes'}."


def wants(slot, facts, cap, base, rarity, families=None):
    first, other = rows_for(slot, facts, cap, base, families)
    say = lambda r: f"{r['text']}: " + (f"{r['fine']} is fine, {r['great']} is great" if r["fine"] else f"{r['great']} is the only value")
    if rarity == "Magic":
        side = lambda s: [say(r) for r in first + ([] if families else other) if r["side"] == s][:2]
        return [f"{s.title()}: " + ", or ".join(side(s)) for s in ("prefix", "suffix") if side(s)]
    return [say(r) for r in (first + other)[:6]] if rarity == "Rare" else []


# ---------------------------------------------------------------- the watch list
def stage_of(facts, stage):
    """(character level, area level, highest item level to expect)"""
    if stage not in STAGES:
        raise ValueError("The stage must be now, next or endgame.")
    level = facts["level"]
    if stage == "now":
        area = facts["area_level"] or max(1, min(80, level))
        return level, area, area
    level = max(85, level) if stage == "endgame" else max(75, min(level + 6, 84)) if level < 84 else level
    return level, 80 if stage == "endgame" else min(80, level), 82 if stage == "endgame" else min(80, level)


def entries(facts, stage):
    """Every (rule, base or name, class, rarity, more) of the list, before prices and filter."""
    level, _, _ = stage_of(facts, stage)
    lacking = [e for _, e in short_of(facts)] + [e for e in ELEMENTS if facts["resist"].get(e) is None]
    mine = for_him(facts) is True
    for rule in DATA["drops"]:
        slot, everyone = rule["slot"], rule.get("all")          # true: holds for every character. A text: holds for them in these words
        if stage not in rule.get("stage", STAGES) or not (mine or everyone):
            continue
        if not mine and everyone is not True:
            rule = rule | {"why": everyone}
        cls = rule.get("class") or DATA["slots"].get(slot, {}).get("class") or "Stackable Currency"
        if rule.get("auto"):
            found = [(b["name"], cls, {"defence": "Evasion"}) for b in best_bases(cls, "Evasion", level, rule["auto"])]
        elif rule.get("resist_rings"):
            found = [({"fire": "Ruby", "cold": "Sapphire", "lightning": "Topaz"}[e] + " Ring", cls, {"element": e}) for e in lacking]
        elif rule.get("essence_resist"):
            found = [("Greater Essence of " + {"fire": "Insulation", "cold": "Thawing", "lightning": "Grounding"}[e], cls, {"element": e}) for e in lacking]
        elif rule.get("gem"):
            found = [(rule["gem"], None, {} if "Support" in rule["gem"] else {"gem_level": next(gem for need, gem in DATA["gem_levels"] if level >= need)})]
        elif slot == "unique":
            found = [(base, kind, {"names": names}) for base, kind, names in DATA["uniques"]]
        else:
            names = rule["below"][1] if rule.get("below") and level < rule["below"][0] else rule.get("bases") or rule["names"]
            found = [(name, "Mana Flasks" if "Mana Flask" in name else cls, {}) for name in names]
        for name, kind, more in found:
            for rarity in ["Unique"] if slot == "unique" else rule.get("rarity") or [None]:
                yield rule, name, kind, rarity, more


def watch(build, stage="now"):
    facts = read(build)
    level, area, cap = stage_of(facts, stage)
    known, items = {} if facts.get("chaos_immune") else recipes(), {}                # the recipes are built around Life
    for rule, name, cls, rarity, more in entries(facts, stage):
        if (name, cls, rarity) in items:         # one row per drop, with every reason
            old = items[name, cls, rarity]
            old["why"] += " " + rule["why"].format(defence="", element="")
            continue
        if name.endswith("Life Flask") and facts.get("chaos_immune"):
            continue
        if rule["use"] == "craft" and rule.get("recipe") and rule["recipe"] not in known:
            continue                             # only a base for a recipe that this version does not have
        slot, base = rule["slot"], base_named(name, cls)
        why = rule["why"].format(defence=more.get("defence", "Evasion").lower(), element=more.get("element", ""))
        if rule.get("arrow") and for_him(facts) is True and facts.get("main_skill") in ARROW:
            why += rule["arrow"]
        if rarity is None and (uses := [r["title"] for r in known.values() if any(name in s["uses"] + s["extra"] for s in r["steps"])]):
            why += f" Used in: {'; '.join(uses)}."
        if slot == "essence" and (name.startswith("Perfect ") or name == "Essence of Hysteria"):
            why += " It first removes a random line from a rare item."           # as in Help
        floor, unlocks = rule.get("min"), None
        if rule.get("gate"):
            pool_name = DATA["slots"][slot]["pool"] + (f"_{SUFFIX[base['sub']]}" if slot in ARMOUR else "")
            open_now = [t for t in tiers(pool_name, *rule["gate"]) if t["level"] <= max(cap, floor or 0)]
            if open_now:
                floor = floor or open_now[-1]["level"]
                at_floor = [t for t in open_now if t["level"] <= floor][-1]
                unlocks = f"From item level {at_floor['level']}: {at_floor['lines'][0]}."
                if open_now[-1] is not at_floor:
                    unlocks += f" Better from item level {open_now[-1]['level']}: {open_now[-1]['lines'][0]}."
        recipe = known.get(rule.get("recipe"))
        if recipe and floor and recipe["item_level"] > floor:
            why += f" The linked recipe asks for item level {recipe['item_level']}."
        wear = {"now": None, "why": [], "source": "game data"}
        if base and slot in SLOTS and rule["use"] in ("wear", "craft"):
            if base["level"] > level:
                why += f" You can wear it from level {base['level']}."
            if stage == "now":
                wear = swap(facts, base, slot)
            else:
                needs = ([f"level {base['level']}"] if base["level"] > facts["level"] else []) + [f"{base[k]} {n}" for k, n in ATTRIBUTES.items() if base[k]]
                wear["why"] = ["For a later stage." + (f" It needs {' and '.join(needs)}." if needs else "") + " Compare it with what you wear then."]
        where = max(area, min(80, floor or 0))    # a level 81 item is not found in a level 65 map
        if "gem_level" in more:
            why += gem_hint(facts, more["gem_level"], facts.get("main_skill") if stage == "now" and facts.get("main_skill") and name == uncut_kind(facts["main_skill"]) else None)
        links = [{"text": recipe["title"], "page": "craft", "id": recipe["id"]}] if recipe else []
        if rarity is None:
            links += [{"text": r["title"], "page": "craft", "id": r["id"]} for r in known.values() if r["kind"] in ("Bow", "Quiver") and any(name in s["uses"] for s in r["steps"])][:2]
        if slot in SLOTS:
            links.append({"text": f"Check a {slot}", "page": "lookout", "id": slot})
        prices = [{"name": n, **price(n, name)} for n in more["names"]] if slot == "unique" else [{"name": name, **price(name)}] if rarity is None else []
        fresh = [p["divine"] for p in prices if p["divine"] is not None and not p.get("stale")]
        gear = rule["use"] in ("wear", "craft") and slot in SLOTS
        want = wants(slot, facts, cap, base, rarity, rule.get("want")) if gear and base else []
        items[name, cls, rarity] = {
            "art": {"kind": "item" if base else "currency", "name": name}, "base": name, "class": cls or "Uncut gem", "slot": slot, "use": rule["use"], "why": why, "want": want, "want_note": limits(slot, rarity) if want else None,
            "min_item_level": floor, "level_is": ("needed" if rule.get("min") else "priority") if floor else None, "unlocks": unlocks, "rarity": [rarity] if rarity else [], "area_level": where, "wear": wear,
            "prices": prices,
            "worth_money": any(v >= MONEY for v in fresh) if fresh else None,
            "why_unknown": None if fresh else "The saved price is old. Check it again." if any(p["divine"] is not None for p in prices) else prices[0]["why_unknown"] if prices else "Single rare, magic and white items have no automatic price. Use a trade search.",
            "source": "game data", "links": links}
    items = list(items.values())
    return {"stage": stage, "level": level, "area_level": area, "area_known": facts["area_known"], "for_you": for_him(facts), "items": items, "check": list(SLOTS) if for_him(facts) is True else DATA["other_build"]["check"], "tips": DATA["tips"] if for_him(facts) is True else [suited(t, facts) for t in DATA["other_build"]["tips"]], "unidentified": DATA["unidentified"], "warnings": warnings(facts)}


# ---------------------------------------------------------------- the ten-second check
def weapon_text(facts):
    """Damage per second of the bow he wears, from its own lines. Only for a bow he can use."""
    worn = facts["worn"].get("Weapon 1")
    base = worn and worn["base"]
    if not base or "speed" not in base or worn["why_not"]:
        return ""
    total = lambda pattern, lines=worn["lines"]: sum(float(m[1]) for line in lines if (m := re.fullmatch(pattern, line)))
    flat = lambda kind: sum((float(m[1]) + float(m[2])) / 2 for line in worn["lines"] if (m := re.fullmatch(rf"Adds ([\d.]+) to ([\d.]+) (?:{kind}) Damage", line)))
    speed = base["speed"] * (1 + total(r"([\d.]+)% increased Attack Speed") / 100)
    physical = ((base["low"] + base["high"]) / 2 + flat("Physical")) * (1 + total(r"([\d.]+)% increased Physical Damage") / 100) * (1 + total(r"Quality: \+?([\d.]+)%?", worn["head"]) / 100)
    return f" It makes about {physical * speed:.0f} physical and {flat('Fire|Cold|Lightning') * speed:.0f} elemental damage per second (estimate from its own lines, without runes)."


def wearing(slot, facts):
    if not DATA["slots"][slot]["worn"]:
        return ""
    if not facts["checked"]:
        return f"I can't say what you wear now. {facts['why_unknown']}"
    out = []
    for place in DATA["slots"][slot]["worn"]:
        worn = facts["worn"].get(place)
        if worn and worn["why_not"]:
            out.append(f"Your file has {worn['name']} here, but you can't use it. {worn['why_not']} So nothing is compared with it.")
        elif worn:
            out.append((f"{place} now: {worn['name']}" if len(DATA["slots"][slot]["worn"]) > 1 else f"You wear {worn['name']} now") + (": " + ", ".join(worn["lines"][:6]) if worn["lines"] else "") + ".")
    return " ".join(out) + (weapon_text(facts) if slot == "bow" else "") if out else "Your file has nothing here."


def need_text(facts):
    lacking, out = short_of(facts), []
    if lacking:
        out.append("You lack " + ", ".join(f"{gap:g}% {e}" for gap, e in lacking) + " resistance to reach 75%.")
    full = [e for e in ELEMENTS if (facts["resist"].get(e) or 0) >= 75]
    if full:
        out.append(f"{', '.join(full).capitalize()} resistance is at the cap now.")
    unknown = [e for e in ELEMENTS if facts["resist"].get(e) is None]
    if unknown:
        guilty = sorted({n for e in unknown for n in facts["doubt"].get(e, [])})
        out.append(f"Your {', '.join(unknown)} resistance is not known here" + (f", because part of it comes from {', '.join(guilty)}, which you can't use" if guilty else "") + ". Look at it on your character sheet, inside the area you play.")
    return " ".join(out)


# The skills the bow part of lookout.json was written for.
ARROW = ("Lightning Arrow", "Lightning Rod")


def uncut_kind(skill):
    """The uncut gem his main skill is cut from: the same answer as in Skills and Planner."""
    import gems
    return gems.uncut_kind(skill)


def gem_hint(facts, gem, skill):
    """Which level of an uncut gem is worth picking up. His attributes count only for his main skill, when it is known."""
    import stage
    stats, unsure = facts.get("usable") or ({}, None)
    if facts.get("skill_given"):
        return ""                                  # his main skill has no gem
    if skill and facts.get("skill_stuck"):
        return f" Your {skill} is corrupted, so its level can't be raised."
    can = stage.gem_level_now(skill, facts["level"], stats) if skill and not unsure else None
    if can:
        return f" With your attributes {skill} can use level {can} now." + (f" Level {gem} is for later." if can < gem else "")
    return f" Your level allows gem level {gem}. Check first that you have the attributes the skill needs for it."


def gem_text(facts):
    """Which uncut gem helps his main skill today: the level that he and his attributes allow, and what is missing for the next aim."""
    import stage
    skill, level = facts.get("main_skill"), facts["level"]
    gem = next(gem for need, gem in DATA["gem_levels"] if level >= need)
    stats, unsure = facts.get("usable") or ({}, None)
    if facts.get("skill_given"):
        return stage.FROM_ITEM
    if skill and facts.get("skill_stuck"):
        return f"Your {skill} is corrupted, so its level can't be raised."
    if unsure:
        return unsure
    can = stage.gem_level_now(skill, level, stats) if skill else None
    if can is None:
        return gem_hint(facts, gem, None).strip()
    if can < gem:
        return f"With your attributes {skill} can use gem level {can} now. Look for uncut gems of level {can} or lower that are above what you have. Level {gem} needs {stage.in_words(stage.gem_lacks(skill, gem, stats))}."
    return f"At level {level} {skill} can use gem level {gem}. Look for uncut gems of level {gem} or lower that are above what you have."


def judge(slot, build, base=None, item_level=None):
    """The ten-second check. `base` picks the right list of lines, `item_level` the right tiers; without them it uses the slot he wears and his area."""
    if slot not in DATA["slots"]:
        raise ValueError("This item type is not known here.")
    facts, spec = read(build), DATA["slots"][slot]
    known = base_named(base, spec["class"]) if base else None
    cap, mine = item_level or facts["area_level"] or min(80, facts["level"]), for_him(facts) is True
    ours = mine or slot in DATA["other_build"]["check"]          # what is said about a flask or a charm holds for everyone
    defence = (known["sub"] if known else defence_of(slot, facts)).lower() if slot in ARMOUR else ""
    defence = defence.replace("/", " and ")
    spirit = facts["spirit"]
    fill = {"need": need_text(facts), "wearing": wearing(slot, facts), "defence": defence,
            "spirit": f"Your build is {-spirit:g} Spirit short. Check which lasting skills are on." if spirit is not None and spirit < 0 else "",
            "gem": gem_text(facts)}
    texts = lambda key: [t for line in spec[key] if (t := suited(line, facts).format(**fill).strip())]
    unknown_base = bool(base) and not known
    first, other = rows_for(slot, facts, cap, known) if mine and not unknown_base else ([], [])
    traps = texts("traps")
    if spec.get("resist"):
        for e in (*ELEMENTS, "chaos"):
            if e == "chaos" and facts.get("chaos_immune"):
                continue
            old = [(p, w["gives"][e]) for p in spec["worn"] if (w := facts["worn"].get(p)) and w["gives"][e]]
            if (facts["resist"].get(e) or 0) >= 75 and old:
                traps.append(f"Check your {e} resistance after the swap; it should stay at 75%. Now: " + ", ".join(f"{p} {gives:g}%" for p, gives in old) + ".")
    if slot in ARMOUR:
        traps.append(f"\"% increased\" {defence} on this item only raises this item. The same words on an amulet or jewel count for everything you wear.")
    if slot in ("bow", *ARMOUR):
        dex = facts["attributes"]["dex"][0]
        traps.append(f"Check the requirements. You are level {facts['level']}" + (f" with {dex:g} Dexterity" if dex is not None else "") + ", and a swap can take Dexterity away.")
    results = [[t for line in spec[k] if (t := suited(line, facts).format(**fill))] for k in ("closer", "compare", "vendor")] if ours else [[suited(t, facts) for t in some] for some in DATA["other_build"]["results"]]
    recipe = recipes().get(spec["recipe"]) if spec["recipe"] and mine else None
    out = {"slot": slot, "base": known["name"] if known else None, "level": facts["level"], "item_level": cap, "for_you": for_him(facts), "worn": [w["name"] for p in spec["worn"] if (w := facts["worn"].get(p))], "wearing": fill["wearing"],
           "quick": texts("quick") if ours else DATA["other_build"]["quick"], "pick": limits(slot) if first else None, "look_for": first, "good": other,
           "results": [{"result": name, "when": when} for name, when in zip(("look closer", "compare in the app", "probably vendor or sell")[:3 if mine else 2], results)],
           "keep_base": texts("keep_base") if ours else [], "sell": texts("sell"), "traps": traps if ours else ["Lines that help one build can be worth nothing to another."],
           "numbers": f"Low, fine and great are benchmarks for item level {cap}. A low number is no reason to skip an item." if first else None,
           "source": "Lines and tiers: game data. Your values: Path of Building engine. Advice: our notes.", "links": [{"text": recipe["title"], "page": "craft", "id": recipe["id"]}] if recipe else [], "warnings": warnings(facts)}
    if "pools" in spec and not base and mine:
        out["other_bases"] = [{"base": name, "look_for": rows_for(slot, facts, cap, base_named(name))[0]} for name in spec["pools"] if name != spec["pool"]]
    return out
