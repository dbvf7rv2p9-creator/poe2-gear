"""What to craft next. Odds come from PoE2DB's modifier weights, values from Path of Building, prices from poe.ninja's public economy feed."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from html import unescape
from http.client import HTTPException
from itertools import combinations, islice, permutations, product
import json
import random
import re
import sqlite3
import sys
import time
from urllib.request import Request

import live
from economy import AGENT, PAGES
from web import body, urlopen
import rules
from recipes import NOTES, RECIPES
from rules import ACTIONS, BOOK, MARK, ODDS, OMENS, SIDES, capacity, chosen, faults, loss, most_crafted, removable, rule_for, spare

SITE = "https://poe2db.tw/us/"
WEEK = 7 * 86400
PLAIN = {"Bow": "Bows", "Quiver": "Quivers", "Ring": "Rings", "Amulet": "Amulets", "Belt": "Belts"}
ARMOUR = {"Helmet": "Helmets", "Body Armour": "Body_Armours", "Gloves": "Gloves", "Boots": "Boots"}
SUB = {"Evasion": "dex", "Armour": "str", "Energy Shield": "int", "Armour/Evasion": "str_dex", "Evasion/Energy Shield": "dex_int", "Armour/Energy Shield": "str_int"}
MARKETS = ("Currency", "Essences", "Abyss", "Ritual", "Runes", "Verisium", "Breach")
RUNES = ("Greater Iron Rune", "Greater Storm Rune", "Greater Glacial Rune", "Greater Desert Rune", "Greater Body Rune")
OTHER = {hint: why for why, hints in {"loot": ("rarity of items",), "speed": ("movement speed",), "spirit": ("to spirit",), "mana": ("maximum mana", "mana regeneration", "mana on kill"),
         "requirements": ("to strength", "to dexterity", "to intelligence", "all attributes"), "projectiles": ("additional arrow", "additional projectile", "projectile speed")}.items() for hint in hints}
NUMBER = re.compile(r"\(?[+-]?\d+(?:\.\d+)?(?:\s*-\s*\d+(?:\.\d+)?\))?|\([+-]?\d+(?:\.\d+)?\s*-\s*-?\d+(?:\.\d+)?\)")


class Unknown(RuntimeError):
    """A reason, in plain words, why no advice is possible."""


# ---------------------------------------------------------------- modifiers
NO_ODDS = "Crafting odds are not in this version."      # config.json has "poe2db": false


def shape(line):
    """'+45 to maximum Life' -> ('# to maximum life', [(45, 45)]); ranges keep both ends."""
    found = []

    def swap(match):
        text = match.group(0).strip("()")
        ends = re.match(r"([+-]?\d+(?:\.\d+)?)(?:\s*-\s*(-?\d+(?:\.\d+)?))?$", text)
        low = float(ends[1])
        high = float(ends[2]) if ends[2] else low
        found.append((min(low, high), max(low, high)))
        return "#"
    text = NUMBER.sub(swap, line.replace("\u2014", "-").replace("\u2013", "-"))
    return re.sub(r"\s+", " ", text.replace("+#", "#")).strip().lower(), found


def middle(line, end=None):
    """A typical roll of a modifier line, or its first (0) or last (1) possible one."""
    def swap(match):
        low, high = float(match[2]), float(match[3])
        value = (low + high) / 2
        value = (low, high)[end] if end is not None else round(value, 1) if "." in match[2] + match[3] else round(value)
        return f"{match[1]}{value:g}"
    return re.sub(r"(\+?)\((-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)\)", swap, line)


def tidy(markup):
    text = re.sub(r"<br\s*/?>", "\n", str(markup))
    text = unescape(re.sub(r"<[^>]+>", "", text)).replace("\u2014", "-").replace("\u2013", "-").replace("\u2212", "-")
    return [re.sub(r"\s+", " ", line).strip() for line in text.splitlines() if line.strip()]


def parse(page):
    start = page.index("new ModsView(") + len("new ModsView(")
    raw, _ = json.JSONDecoder().raw_decode(page[start:])
    out = []
    for group in ("normal", "desecrated", "essence", "perfect_essence"):
        for row in raw.get(group) or []:
            side = {"1": "prefix", "2": "suffix"}.get(str(row.get("ModGenerationTypeID")))
            lines = tidy(row.get("str", ""))
            if side and lines:
                out.append({"group": group, "name": (tidy(row.get("Name", "")) or [""])[0], "level": int(row.get("Level") or 1), "side": side, "families": row.get("ModFamilyList") or [],
                            "weight": int(row.get("DropChance") or 0) if group == "normal" else 0, "lines": lines})
    if not any(mod["weight"] for mod in out):
        raise ValueError("no weights")
    return out


def page_for(kind, sub):
    if kind in PLAIN:
        return PLAIN[kind]
    if kind in ARMOUR and sub in SUB:
        return f"{ARMOUR[kind]}_{SUB[sub]}"
    raise Unknown("Crafting advice covers bows, quivers, armour, rings, amulets and belts.")


def out_of_date(checked, now=None):
    """Older than a week, or from before the last game or league change."""
    saved = live.read(live.STATE / "updates.json")
    return (now or time.time()) - checked >= WEEK or checked < (saved.get("pages_since", 0) if isinstance(saved, dict) else 0)


def fetch_page(page, now=None):
    """Asks PoE2DB for one page and saves it. web.py decides when that may happen."""
    if not PAGES:
        raise Unknown(NO_ODDS)
    now = now or time.time()
    request = Request(SITE + page, headers={"User-Agent": AGENT + " (one page per item type per week)"})
    with urlopen(request, timeout=25) as reply:
        data = {"checked": now, "source": SITE + page, "mods": parse(body(reply, 6_000_000).decode("utf-8"))}
    live.write(live.STATE / "craft" / f"{page}.json", json.dumps(data))
    return data


def pool(page, now=None):
    """The modifiers an item type can roll. A saved page answers at once, even an old one: updates.py replaces those in the background."""
    if not PAGES:
        raise Unknown(NO_ODDS)
    store = live.STATE / "craft" / f"{page}.json"
    try:
        return live.read(store) or fetch_page(page, now)
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        if old := live.read(store):            # another process saved it meanwhile
            return old
        raise Unknown("PoE2DB did not answer, so the odds are missing. Try again in a few minutes.") from None


def corrected(mods, kind):
    """Where GGG's own notes and PoE2DB disagree on a number, GGG's is used."""
    fixes = [c for c in BOOK["corrections"] if c["kind"] == kind]
    for c in fixes:
        mods = [m | {"lines": [line.replace(c["from"], c["to"]) for line in m["lines"]]} for m in mods]
    return mods


# ---------------------------------------------------------------- reading an item
MARKS = {"fractured": (), "desecrated": ("desecrated",), "crafted": ("essence", "perfect_essence")}   # flag on a modifier -> the PoE2DB lists that always have it


def advanced(text):
    """Ctrl+Alt+C adds { Prefix Modifier "Hale" } headers and (40-49) ranges. Returns plain item text and what the headers say."""
    tagged, tag, keep, reminder = [], None, [], False
    for line in text.replace("\r", "").split("\n"):
        head = re.match(r'\{\s*(.*?)\s*\b(?:(Prefix|Suffix)\s+)?Modifier\b(?:\s+"([^"]*)")?.*\}\s*$', " ".join(line.split()))      # long runs of spaces would take this pattern minutes
        if head:
            tag = {"side": head[2].lower(), "name": head[3] or "", "marks": [m for m in MARKS if m in head[1].lower()], "texts": []} if head[2] else None
            if tag:
                tagged.append(tag)
            continue
        if line.startswith("---"):
            tag = None
        plain = re.sub(r"(\d)\([+-]?\d+(?:\.\d+)?-[+-]?\d+(?:\.\d+)?\)", r"\1", line)
        keep.append(plain)
        reminder = reminder or bool(re.match(r"\([A-Za-z]", plain.strip()))
        if reminder:                      # explains a modifier, over one or more lines
            reminder = not plain.rstrip().endswith(")")
        elif tag and plain.strip():
            tag["marks"] += [m for m in MARKS if f"({m})" in plain and m not in tag["marks"]]
            tag["texts"].append(re.sub(r"\s+(\((" + "|".join(MARKS) + r")\)|[\u2014-] Unscalable Value)", "", plain.strip()))
    return "\n".join(keep), tagged


def fill(text, numbers):
    """A modifier's text with these numbers in place of its ranges."""
    numbers = iter(numbers)
    return NUMBER.sub(lambda m: ("+" if m[0].startswith("+") else "") + f"{next(numbers):g}", text)


def splits(printed, texts):
    """The game shows one total when modifiers share a stat. Every way to share it out at the extremes, each roll inside its own range."""
    if len(texts) == 1:
        return [[printed]]
    ranges, ways = [shape(t)[1] for t in texts], []
    for order in permutations(range(len(texts))):
        rolls = [[] for _ in texts]
        for i, (left, _) in enumerate(shape(printed)[1]):
            for at, n in enumerate(order):         # the first gets all it can hold, the last what is left
                low, high = ranges[n][i]
                roll = round(max(low, min(high, left - sum(ranges[k][i][0] for k in order[at + 1:]))), 2)
                rolls[n].append(roll if at < len(order) - 1 else round(left, 2))
                left -= roll
        way = [fill(text, own) for text, own in zip(texts, rolls)]
        if way not in ways:
            ways.append(way)
    return ways


def marked(lines, chosen, crafted):
    """Which modifiers can carry the item's marks, as {mark: modifiers}. Several answers when a marked line is shared."""
    choices = []
    for mark, group in MARKS.items():
        at = {i for i, line in enumerate(lines) if line.get(mark)}
        always = frozenset(n for n, (mod, _, _) in enumerate(chosen) if mod["group"] in group)
        if at <= {i for n in always for i in chosen[n][1]}:
            choices.append([always])
            continue
        able = [n for n, (_, spots, _) in enumerate(chosen) if set(spots) <= at and n not in always]
        most = crafted if mark == "crafted" else 1
        ways = [always | set(some) for size in range(1, max(most - len(always), 1) + 1) for some in combinations(able, size)
                if at <= {i for n in always | set(some) for i in chosen[n][1]}]
        choices.append(ways or [frozenset(n for n, (_, spots, _) in enumerate(chosen) if at & set(spots)) | always])
    return [dict(zip(MARKS, way)) for way in product(*choices)]


def explain(lines, mods, limit=3, crafted=1):
    """Every set of modifiers that adds up to these lines, at most `limit` a side, likeliest first. Returns (readings, what is in doubt).
    Each modifier in a reading has its own rolled text in "now" and its own marks."""
    need = [shape(line["text"]) for line in lines]
    options, seen = [], set()
    for mod in mods:
        # A normal and a crafted modifier can read the same. They are kept apart because only one of each marked kind fits on an item.
        # An essence that reads like an ordinary modifier is not a reading of its own: settle() marks that doubt.
        same = (mod["side"], mod["group"] in ("desecrated", "perfect_essence") and mod["group"], tuple(mod["lines"]))
        if same in seen:
            continue
        seen.add(same)
        parts = [shape(text) for text in mod["lines"]]
        for spots in product(*([i for i, (key, values) in enumerate(need) if key == part and len(values) == len(ends)] for part, ends in parts)):
            if len(set(spots)) == len(spots):
                options.append((mod, spots, {at: ends for at, (_, ends) in zip(spots, parts)}))
    solutions = []

    def fits(at, chosen):
        parts = [ends[at] for _, _, ends in chosen if at in ends]
        return bool(parts) and all(sum(p[i][0] for p in parts) - slack <= low and high <= sum(p[i][1] for p in parts) + slack for i, (low, high) in enumerate(need[at][1]))

    def allowed(chosen):
        families = [f for mod, _, _ in chosen for f in mod["families"]]
        count = lambda key, value: sum(mod[key] == value for mod, _, _ in chosen)
        return len(families) == len(set(families)) and all(count("side", side) <= limit for side in SIDES) and count("group", "desecrated") <= 1 and count("group", "perfect_essence") + count("group", "essence") <= crafted

    def solve(left, closed, chosen):
        if len(solutions) > 3000:
            raise Unknown("Too many different modifiers could add up to these lines.")
        if not left:
            solutions.append(chosen)
            return
        fresh = [o for o in options if left[0] in o[1] and not closed & set(o[1]) and o not in chosen]
        for size in range(4):
            for extra in combinations(fresh, size):
                new = chosen + list(extra)
                if allowed(new) and fits(left[0], new):
                    solve(left[1:], closed | {left[0]}, new)
    # Exact rolls win. One point outside a range is accepted only when nothing fits, and is never certain.
    for slack in (1e-6, 1):
        # Lines shared by fewer candidate modifiers first keeps the search short.
        solve(sorted(range(len(need)), key=lambda at: sum(at in o[1] for o in options)), set(), [])
        if solutions:
            break
    solutions.sort(key=lambda s: (len(s), -sum(mod["weight"] for mod, _, _ in s)))
    first, rest, seen = [], [], set()
    for chosen in solutions:
        shared = []
        for at, line in enumerate(lines):
            users = [(n, spots.index(at)) for n, (_, spots, _) in enumerate(chosen) if at in spots]
            shared.append([dict(zip(users, way)) for way in splits(line["text"], [chosen[n][0]["lines"][k] for n, k in users])])
        for parts, marks in product(islice(product(*shared), 60), marked(lines, chosen, crafted)):
            texts = {key: text for part in parts for key, text in part.items()}
            found = [mod | {"now": [texts[n, k] for k in range(len(spots))]} | {mark: n in who for mark, who in marks.items()} for n, (mod, spots, _) in enumerate(chosen)]
            # Overlapping tiers with the same roll make the same item, so they count as one reading.
            kind = tuple(sorted((m["side"], tuple(m["families"]), *(m[mark] for mark in MARKS)) for m in found))
            exact = kind, tuple(sorted(t for m in found for t in m["now"]))
            if exact not in seen:
                (rest if kind in seen else first).append(found)
                seen |= {kind, exact}
    readings = first + rest
    return readings, "One roll is just outside the range PoE2DB lists, so this reading is a guess." if slack == 1 and readings else differ(readings)


def differ(readings):
    """What several readings of one item disagree about, in plain words."""
    if len(readings) < 2:
        return None
    unlike = lambda what: len({tuple(sorted(what(m) for m in found)) for found in readings}) > 1
    about = [words for words, what in (("how many spots are open", lambda m: m["side"]), ("which modifiers it has", lambda m: (m["side"], *m["families"])),
                                       ("which modifier is locked, desecrated or crafted", lambda m: (*m["families"], *(m[mark] for mark in MARKS)))) if unlike(what)]
    return f"It can be read in {len(readings)} ways. They differ in {' and '.join(about[:2]) or 'how much each modifier adds to a shared stat'}."


def named(tagged, mods, level, stretch=1.0):
    """The same as explain(), when the copied text already says which lines belong together and on which side. A copy that contradicts PoE2DB is refused."""
    ways, strange = [], []
    for tag in tagged:
        have, fit, line = dict(shape(t) for t in tag["texts"]), [], " and ".join(tag["texts"])
        for mod in mods:
            ends = dict(shape(t) for t in mod["lines"])
            if mod["side"] == tag["side"] and {k: len(v) for k, v in ends.items()} == {k: len(v) for k, v in have.items()}:
                inside = all(low - 1e-6 <= a and b <= high * (stretch if high > 0 else 1) + (1 if stretch > 1 else 1e-6) for key in have for (a, b), (low, high) in zip(have[key], ends[key]))
                fit.append((inside, not level or mod["level"] <= level or mod["group"] != "normal", mod))
        fit = [f for f in fit if f[2]["name"] == tag["name"]] or fit
        if fit and not any(inside for inside, _, _ in fit):
            raise Unknown(f'"{line}" is outside the range PoE2DB lists for {tag["name"] or "this modifier"}, so I won\'t give advice on this copy.')
        if fit and not any(inside and able for inside, able, _ in fit):
            raise Unknown(f'"{line}" needs a higher item level than {level}, so I won\'t give advice on this copy.')
        fit = [mod for inside, able, mod in fit if inside and able]
        if not fit:
            strange += tag["texts"]
            fit = [{"side": tag["side"], "name": tag["name"], "level": 0, "families": [], "weight": 0, "lines": tag["texts"], "group": "unknown"}]
        if "crafted" in tag["marks"]:
            fit = [m for m in fit if m["group"] in MARKS["crafted"]] or fit
        kinds = {}
        for mod in fit:
            marks = {mark: mark in tag["marks"] or mod["group"] in group for mark, group in MARKS.items()}
            kinds.setdefault((tuple(mod["families"]), mod["group"] in ("desecrated", "perfect_essence"), marks["crafted"] and mod["name"] == tag["name"]), mod | marks | {"now": tag["texts"]})
        ways.append(list(kinds.values()))
    readings = [list(way) for way in islice(product(*ways), 200)]
    readings = [r for r in readings if not any(set(a["families"]) & set(b["families"]) for a, b in combinations(r, 2))]
    if not readings:
        raise Unknown("Two of these modifiers are of the same type, and an item can't hold both. Copy the item again.")
    return readings, "PoE2DB doesn't list " + " or ".join(f'"{t}"' for t in strange) + ", so I can't give odds." if strange else differ(readings)


def settle(readings, mods, rarity, tagged=()):
    """Special essences, and lines that may have come from an Essence although the copy doesn't say so."""
    special = {n: s for a in ACTIONS.values() for n, s in a.get("special", {}).items()}
    names = {tag["name"] for tag in tagged}
    essences = [m for m in mods if m["group"] == "essence"] if rarity == "RARE" else []

    def like(mod, essence):
        parts, own = dict(shape(t) for t in essence["lines"]), [shape(t) for t in mod["now"]]
        return essence["side"] == mod["side"] and essence["families"] == mod["families"] and all(key in parts and all(low <= a and b <= high for (a, b), (low, high) in zip(values, parts[key])) for key, values in own)
    return [[m | {"fractured": m["fractured"] or special.get(m["name"], {}).get("fractured", False),
                  "maybe_crafted": not m["crafted"] and m["name"] not in names and any(like(m, e) for e in essences)} for m in found] for found in readings]


def misfit(lines, mods, limit=3):
    """Why no modifiers add up to these lines, naming the line at fault when there is a clear one."""
    known = {shape(text)[0] for mod in mods for text in mod["lines"]}
    strange = [line["text"] for line in lines if shape(line["text"])[0] not in known]
    if strange:
        return "PoE2DB lists no modifier for this item type that reads " + " or ".join(f'"{line}"' for line in strange) + "."
    alone = [line["text"] for i, line in enumerate(lines) if explain(lines[:i] + lines[i + 1:], mods, limit)[0]]
    if len(alone) == 1:
        return f'"{alone[0]}" doesn\'t match any roll PoE2DB lists for this item.'
    return "I couldn't tell this item's prefixes and suffixes apart."


def read_item(item, mods, tagged=()):
    """Every way to read an item's prefixes and suffixes and what is in doubt, or why they cannot be told apart."""
    if item["rarity"] == "UNIQUE":
        raise Unknown("Unique items can't be crafted with orbs. Only sockets, runes, quality and Divine Orbs change them.")
    if rules.stuck(item):
        raise Unknown(rules.stuck(item))
    if any(re.search(r"(prefix|suffix) modifiers? allowed", line["text"], re.I) for line in item["lines"]):
        raise Unknown("This item has a line that changes how many modifiers it can hold, and I can't plan for that yet.")
    level, lines = item.get("item_level"), item["lines"]
    if not lines:
        return [[]], None
    for mark in ("fractured", "desecrated") if tagged else ():
        said, own = {t for tag in tagged if mark in tag["marks"] for t in tag["texts"]}, {line["text"] for line in lines if line.get(mark)}
        if said and own and said != own:                # two answers to what is locked: neither is believed
            raise Unknown(f"The headers of this copy call another line {mark} than the line itself does. Copy it again.")
    if tagged:
        if sorted(shape(t)[0] for tag in tagged for t in tag["texts"]) == sorted(shape(line["text"])[0] for line in lines):
            stretch = 1 + (item.get("quality") or 0) / 100 if item.get("kind") in ("Ring", "Amulet") else 1.0      # catalysts raise the printed numbers
            readings, doubt = named(tagged, mods, level, stretch)
            if any(sum(m["side"] == side for m in readings[0]) > capacity(item["rarity"], item.get("kind")) for side in SIDES):
                raise Unknown("This copy has more modifiers on one side than the item can hold. Copy it again.")
            return settle(readings, mods, item["rarity"], tagged), doubt
        lines = [line | {mark: True for tag in tagged if line["text"] in tag["texts"] for mark in tag["marks"]} for line in lines]
    limit = capacity(item["rarity"], item.get("kind"))
    # Whether an essence works below its listed item level is unconfirmed, so one that is already on the item is believed.
    able = [m for m in mods if not level or m["level"] <= level or m["group"] in ("essence", "perfect_essence")]
    try:
        readings, doubt = explain(lines, able, limit, most_crafted(item))
        why = None if readings else misfit(lines, able, limit)
        if why and level and explain(lines, mods, limit, most_crafted(item))[0]:
            why = f"This says item level {level}, but PoE2DB lists one of its modifiers only for higher item levels."
    except Unknown as problem:
        why = str(problem)
    if why:
        raise Unknown(why + " In the game, copy it with Ctrl+Alt+C instead and paste that.")
    return settle(readings, mods, item["rarity"]), doubt


# ---------------------------------------------------------------- every legal next step
def fresh(rolls, kept, sides, least=0):
    """What can still roll: on these sides, high enough, and from no family the item already has."""
    taken = {f for m in kept for f in m["families"]}
    return [m for m in rolls if m["side"] in sides and m["level"] >= least and not taken & set(m["families"])]


def open_sides(kept, limit=3):
    return {side for side, free in spare(kept, limit).items() if free}


def one(kept, options):
    """Results are (chance, modifiers that stay, modifiers that arrive)."""
    total = sum(m["weight"] for m in options)
    return [(m["weight"] / total, kept, (m,)) for m in options]


def two(kept, rolls, limit=3):
    """Two rolls in a row. The second cannot share a family with the first or overfill a side."""
    first, free = fresh(rolls, kept, open_sides(kept, limit)), spare(kept, limit)
    total, out = sum(m["weight"] for m in first), {}
    for i, a in enumerate(first):
        family = set(a["families"])
        left = [(j, b) for j, b in enumerate(first) if (b["side"] != a["side"] or free[a["side"]] > 1) and not family & set(b["families"])]
        weight = sum(b["weight"] for _, b in left)
        for j, b in left:
            pair = (i, j) if i < j else (j, i)
            out[pair] = out.get(pair, 0) + a["weight"] / total * b["weight"] / weight
        if not left:
            out[i, i] = a["weight"] / total
    return [(chance, kept, (first[i],) if i == j else (first[i], first[j])) for (i, j), chance in out.items()]


def swap(found, leaving, arrive):
    """A random modifier leaves, then `arrive(the rest)` gives the results."""
    ways = [w for w in (arrive([m for m in found if m is not gone]) for gone in leaving) if w]
    return [(chance / len(ways), kept, new) for way in ways for chance, kept, new in way]


def best_of(options, looks):
    """The best of several reveals. Repeats are ignored, which slightly understates the odds."""
    ranked, total, below, out = sorted(options, key=lambda o: o[1]), sum(o[0] for o in options), 0, []
    for chance, gain, new in ranked:
        out.append((min(1, (below + chance) / total) ** looks - (below / total) ** looks, gain, new))
        below += chance
    return out


def reroll(first):
    """One reroll of three choices. The first three are given up, so it is used only when they are worse than an average second look."""
    mean = sum(p * g for p, g, _ in first)
    again = sum(p for p, g, _ in first if g < mean)
    return [(p * ((g >= mean) + again), g, new) for p, g, new in first]


def rollable(mods, level, least=0, best_only=False):
    """What can roll. A minimum level never shuts out a whole modifier type. Whether all its lower tiers come back or only the best isn't known."""
    kin = lambda m: (m["side"], *m["families"])
    able = [m for m in mods if m["group"] == "normal" and m["weight"] > 0 and m["level"] <= level]
    there, top = {kin(m) for m in able if m["level"] >= least}, {}
    for m in able:
        top[kin(m)] = max(top.get(kin(m), 0), m["level"])
    return [m for m in able if m["level"] >= least or kin(m) not in there and (not best_only or m["level"] == top[kin(m)])]


SIDED = {"add": "Add {} random {}", "swap": "Swap {} random {}", "remove": "Remove {} random {}"}


def title(op, rarity, side, count, omens, does):
    """What the step is, in a few words."""
    what = (side or "modifier") + ("" if count == 1 else "es" if side else "s")
    if op == "upgrade_add":
        return "Make it magic" if does["becomes"] == "MAGIC" else f"Make it rare with a random {side}" if side else "Make it rare"
    if op == "add" and rarity == "MAGIC":
        return "Add the second modifier"
    if side == "desecrated":
        return "Remove the desecrated modifier"
    if "Omen of Whittling" in omens:
        return "Swap the modifier with the lowest level"
    if op in SIDED:
        return SIDED[op].format("two" if count == 2 else "a", what) + (", using up catalyst quality" if chosen(omens, "unknown") else "")
    if op == "desecrate":
        lich = chosen(omens, "lich")
        return f"Choose a {side or 'hidden modifier'} from three" + (", with one reroll" if chosen(omens, "looks") else f", one of them {lich}'s" if lich else "")
    return {"essence": "Make it rare with a guaranteed modifier", "perfect_essence": "Swap for a guaranteed modifier" + (f", removing a {side}" if side else ""), "alchemy": "Make it rare with four random modifiers",
            "fracture": "Lock one random modifier for good", "forgemark": "Replace a modifier you choose with a random locked one", "flux": f"Turn a resistance into {does.get('to')} resistance",
            "reroll": "Roll the numbers again", "corrupt": "Corrupt it for good"}.get(op, op)


def outcomes(op, does, omens, found, mods, level, limit, gives=(), best_only=False):
    """Every result of one step as (chance, modifiers that stay, modifiers that arrive)."""
    add, gone = chosen(omens, "add"), removable(found, omens)
    rolls = [m for m in rollable(mods, level, does.get("least", 0), best_only) if add in (None, m["side"])]
    if op in ("add", "upgrade_add", "desecrate"):
        if chosen(omens, "count"):
            return two(found, rolls, limit)
        options = fresh(rolls, found, open_sides(found, capacity(does["becomes"]) if "becomes" in does else limit))
        return one(found, options) if options else []
    if op == "swap":
        return swap(found, gone, lambda kept: one(kept, options) if (options := fresh(rolls, kept, open_sides(kept, limit))) else [])
    if op == "remove":
        ways = list(combinations(gone, chosen(omens, "count") or 1))
        return [(1 / len(ways), [m for m in found if all(m is not g for g in way)], ()) for way in ways]
    if op == "essence":
        return [(1 / len(gives), found, (m,)) for m in gives]
    if op == "perfect_essence":
        return swap(found, gone, lambda kept: [(1, kept, (m,)) for m in gives[:1] if m["side"] in open_sides(kept, limit)])
    if op == "flux":
        return [(1 / len(turned), [m for m in found if m is not old], (new,)) for turned in [flux(does, found)] for old, new in turned]
    return []


def flux(does, found):
    """The resistance a Flux makes, with the equivalent roll from the rule table. A middle value stands for the new roll."""
    table, out = BOOK["flux_equivalents"], []
    for m in rules.fluxed({"does": does}, found):
        low, high = shape(m["lines"][0])[1][0]
        at = table["elemental"].index([low, high]) if [low, high] in table["elemental"] else None
        if at is None:
            return []
        low, high = table["chaos" if does["to"] == "chaos" else "elemental"][at]
        out.append((m, m | {"families": [does["to"].title() + "Resistance"], "lines": [f"+({low}-{high})% to {does['to'].title()} Resistance"]}))
    return out


def no_odds(op, does, omens, item, found, mods, level, limit, gives, options):
    """Why no honest number exists for this step, or None."""
    side, rolls = chosen(omens, "add"), op in ("add", "upgrade_add", "swap", "desecrate")
    if op != "remove" and set(rules.runes_in(item)) & set(ODDS["pool_runes"]):
        return ODDS["pool"]
    if any(m["group"] == "unknown" for m in found):
        return "PoE2DB doesn't list one of its modifiers, so what else can roll isn't clear."
    if op == "alchemy":
        return "How the four modifiers are picked is not stated."
    if op in ("fracture", "forgemark"):
        return "It adds no damage by itself." if op == "fracture" else "Which side the new modifier lands on is not stated."
    if chosen(omens, "unknown"):
        return chosen(omens, "unknown")
    if chosen(omens, "lowest") and len(removable(found, omens)) > 1:
        return "Several modifiers share the lowest level, and which of them leaves is not stated."
    if rolls and not item.get("item_level"):
        return ODDS["no_level"]
    if op == "desecrate":
        if any(MARK in m["families"] for m in found):
            return "The bone replaces the Mark with a better hidden modifier, and nobody lists the odds."
        if not side:
            return "Nothing says which side the bone picks without a Necromancy omen."
        if level >= ODDS["hidden_level"] and any(m["group"] == "desecrated" and m["side"] == side for m in mods):
            return ODDS["hidden"]
    if op in ("essence", "perfect_essence") and len({(m["side"], *m["families"]) for m in gives}) > 1:
        return "It can give one of several modifiers, and how it picks is not stated."
    if op == "perfect_essence" and any(not spare(kept, limit)[gives[0]["side"]] or rules.clash(gives[0], kept) for kept in ([m for m in found if m is not g] for g in removable(found, omens))):
        return "Some of the modifiers it could remove leave no room for the new one, and what happens then is not stated."
    if not options:
        return "The result isn't listed."
    if rolls and any(m["weight"] <= ODDS["placeholder_weight"] for _, _, new in options for m in new):
        return ODDS["placeholder"]
    return None


FIRST_VERSION = True                 # rank only steps that can't remove a line. Everything else is information, without odds. False brings the advanced odds back
OPS = ("upgrade_add", "add", "essence", "alchemy", "swap", "remove", "desecrate", "perfect_essence", "fracture", "forgemark", "flux", "reroll", "corrupt")


def ranked(op, omens):
    """Whether the first version may recommend this: Transmutation, Augmentation, Regal, an Essence on a blue item, or an Exalted Orb with at most one omen for its side or number."""
    return not FIRST_VERSION or op in ("add", "upgrade_add", "essence") and (not omens or op == "add" and len(omens) == 1 and not chosen(omens, "unknown"))


def told(op, uses, lost, found):
    """What a step that is only information may take: every line by name, no chances."""
    lines = [{"text": " and ".join(m["now"]), "chance": None} for m in (found if op == "corrupt" else removable(found) if op == "forgemark" else ())] or [line | {"chance": None} for line in lost["lines"]]
    count = f"It removes one of {len(lines)} lines, if all are equally likely." if len(lines) > 1 else "Only one line isn't locked, so that line is at risk."
    plain = uses[0] in ("Orb of Annulment", "Chaos Orb")              # only for these two does the game's text stop at 'random'
    if len(lines) > 1 and not plain:
        count = f"It removes one of {len(lines)} lines. Any of them can go."
    return {"text": count if op in ("swap", "remove") and len(uses) == 1 else lost["text"], "lines": lines}


def steps(item, found, mods, level):
    """Every legal next step for one reading of an item. "results" lists every complete result, "unknown" says why it has no honest odds."""
    out, limit = [], capacity(item["rarity"], item["kind"])
    for name, rule in ACTIONS.items():
        does, op = rule["does"], rule["does"]["op"]
        if op not in OPS or rule["status"] != "confirmed":
            continue
        offers = {name: ()}
        if op in ("essence", "perfect_essence"):
            offers = {}
            for m in mods:
                if m["group"] == does["group"] and rule_for(m["name"]) is rule and all(m["lines"] != k["lines"] or m["families"] != k["families"] or m["side"] != k["side"] for k in offers.get(m["name"], ())):
                    offers.setdefault(m["name"], []).append(m)
        able = [o for o in rule["omens"] if OMENS[o]["status"] == "confirmed" and not {"destroys", "sanctify", "implicit"} & set(OMENS[o]["effect"])]
        for (uses, gives), omens in product(offers.items(), [(), *((o,) for o in able), *combinations(able, 2)]):
            why = faults([uses, *omens], item, found, gives)
            if any(not w.startswith(rules.UNSURE) for w in why):
                continue
            info = not ranked(op, omens)
            side, room, gone = chosen(omens, "add") or chosen(omens, "remove"), open_sides(found, limit), removable(found, omens)
            # A side omen that changes nothing is a waste, so only the step without it is listed. A bone always needs its omen.
            if op == "add" and chosen(omens, "add") and len(room) < 2 or chosen(omens, "remove") in SIDES and len(gone) == len(removable(found)):
                continue
            results = lambda best_only=False, a=(op, does, omens, found, mods, level, limit, gives): outcomes(*a, best_only)
            options, lost = [] if info else results(), loss([uses, *omens], found)
            if op in ("add", "upgrade_add", "swap") and not options and not info:
                continue
            unknown = " ".join((["Not recommended by this app yet."] if info else []) + why)
            out.append({"name": title(op, item["rarity"], side, chosen(omens, "count") or 1, omens, does), "uses": [uses, *omens], "op": op, "results": results, "floor": bool(does.get("least")), "info": info,
                        "effect": ". ".join([rule["text"], *(OMENS[o]["text"] for o in omens)]), "unknown": unknown or no_odds(op, does, omens, item, found, mods, level, limit, gives, options),
                        "loss": told(op, [uses, *omens], lost, found) if info else lost, "warn": rules.warnings([uses, *omens]),
                        "looks": 3 if op == "desecrate" else None, "reroll": bool(chosen(omens, "looks")), "worthwhile": bool(gives)})
    return out


# ---------------------------------------------------------------- value of each complete result
GOOD = 2.0                           # percent of damage plus toughness that counts as a real gain
BAD = -0.5
TRIES = 1500                         # up to this many different results, every one is valued. Above it, this many are drawn at their real odds, always the same ones
READINGS = 4                         # an item that can be read in more ways than this gets no numbers. Up to this many share those tries
SHARE = 300                          # results valued by one PoB process, so that a paused or dropped job ends quickly


def use(mod):
    text = " ".join(mod["lines"]).lower()
    return next((why for hint, why in OTHER.items() if hint in text), None)


def percent(new, old):
    return (new / old - 1) * 100 if old else (100.0 if new else 0.0)


def typical(mod, end=None):
    """A modifier as it would arrive, with middle rolls, or with its lowest (0) or highest (1)."""
    attribute = mod["families"][0].removeprefix("Percentage") if mod["families"] else ""
    return [middle(text, end).replace("Strength, Dexterity or Intelligence", attribute) for text in mod["lines"]]


class Bench:
    """One item on the table: its legal next steps, and every complete item they can lead to."""

    def __init__(self, item, readings, doubt, mods, level):
        self.item, self.readings, self.found, self.doubt, self.mods = item, readings, readings[0], doubt, mods
        self.ilvl, self.level = item.get("item_level") or level, level
        self.variants, self.index, self.rolled = [], {}, {}
        self.base = self.result(self.found)
        self.without = [self.result([m for m in self.found if m is not gone]) for gone in self.found]
        # A step counts only when every reading of the item allows it.
        plans = [{(s["name"], *s["uses"]): s for s in steps(item, found, mods, self.ilvl)} for found in readings]
        # Readings that differ only in what may be crafted give the same results.
        same = {}
        for found, plan in zip(readings, plans):
            same.setdefault(tuple(sorted((m["side"], *m["families"], *m["now"], m["fractured"], m["desecrated"]) for m in found)), plan)
        self.averages = [self.result([m for m in found if m["fractured"]], [m for m in found if not m["fractured"]]) for found in readings[:READINGS]]
        valued, self.steps = list(same.values()), []
        for key, step in plans[0].items():
            if all(key in plan for plan in plans):
                unknown = next((plan[key]["unknown"] for plan in plans if plan[key]["unknown"]), None)
                if len(valued) > READINGS:
                    unknown = unknown or f"This item can be read in {len(valued)} ways, too many to give an honest number."
                losses = [plan[key]["loss"] for plan in plans]
                worst, widest = {}, max(losses, key=lambda lost: len(lost["lines"]))
                for line in (line for lost in losses for line in lost["lines"]):
                    worst[line["text"]] = None if line["chance"] is None or worst.get(line["text"], 0) is None else max(worst.get(line["text"], 0), line["chance"])
                words = widest["text"]
                if step["info"] and len(worst) > min(len(lost["lines"]) for lost in losses):
                    words = "Any of these may go. The copy can be read in more than one way, so how many lines it has isn't clear."
                models = (False, True) if step["floor"] else (False,)
                self.steps.append(step | {"unknown": unknown, "loss": {"text": words, "lines": [{"text": k, "chance": v} for k, v in worst.items()]},
                                          "ways": [] if unknown else [self.way(key, plan[key]["results"](model), TRIES // len(valued)) for plan in valued for model in models]})
        # Finishing touches: quality and runes never risk a modifier.
        self.touches = []
        kind, runes, able = item["kind"], rules.runes_in(item), lambda *uses: not faults(list(uses), item, self.found)
        tool = "Blacksmith's Whetstone" if kind == "Bow" else "Armourer's Scrap"
        if able(tool):
            most = rules.LIMITS["quality"]
            self.touch(f"Raise quality to {most}%", [tool], f"It usually takes several until it reaches {most}%. How many isn't known.", quality=most)
        for rune in RUNES if level >= 30 else ():
            if able(rune):
                self.touch(f"Put a {rune} in the empty socket", [rune], "It can't be taken out again, only overwritten.", runes=runes + [rune])
            elif not rules.maybe_full(item) and able("Artificer's Orb"):
                self.touch(f"Use an Artificer's Orb first, then put a {rune} in the new socket", ["Artificer's Orb", rune],
                       "Only in the new, empty socket: a rune in a full socket destroys the old one." if runes else "It can't be taken out again, only overwritten.", runes=runes + [rune])

    def result(self, kept, new=(), end=None, **more):
        """The number of a complete item: what stays with its own rolls, what arrives with typical ones, or with its lowest (0) or highest (1)."""
        for mod in new:
            if (id(mod), end) not in self.rolled:
                self.rolled[id(mod), end] = typical(mod, end)
        lines = sorted([t for m in kept for t in m["now"]] + [t for m in new for t in self.rolled[id(m), end]])
        key = (*lines, str(more))
        if key not in self.index:
            self.index[key] = len(self.variants)
            self.variants.append({"lines": lines, **more})
        return self.index[key]

    def way(self, key, results, size):
        """One step under one reading: which complete items to value, how often each happens, and how that was decided."""
        reach = {}
        for chance, _, new in results:
            for mod in new:
                reach[id(mod)] = reach.get(id(mod), 0) + chance
        drawn = None
        if len(results) > size:
            drawn = size
            picks = random.Random("|".join((*key, *self.variants[self.base]["lines"]))).choices(range(len(results)), [r[0] for r in results], k=size)
            counts = Counter(picks)
            chosen = [(count / size, *results[at][1:]) for at, count in counts.items()]
        else:
            chosen = results
        return {"results": [(chance, self.result(kept, new), new) for chance, kept, new in chosen], "reach": reach, "possible": len(results), "drawn": drawn,
                "ends": [self.result(kept, new, end) for _, kept, new in chosen for end in (0, 1)] if FIRST_VERSION else []}

    def touch(self, name, uses, note="", **more):
        self.touches.append((name, uses, self.result(self.found, **more), note))

    def values(self, results):
        base = results[self.base]
        self.gain = [(percent(r["dps"], base["dps"]), percent(r["ehp"], base["ehp"])) for r in results]


def summarise(way, gain, looks=None, again=False):
    """Average, helps and hurts of one step, all from the same complete items."""
    options = [(chance, sum(gain[at]), new) for chance, at, new in way["results"]]
    if looks:
        options = best_of(options, looks)
        options = reroll(options) if again else options
    average = sum(p * g for p, g, _ in options)
    good, worse = sum(p for p, g, _ in options if g >= GOOD), sum(p for p, g, _ in options if g < BAD)
    arrived = {}
    for p, g, new in options:
        for mod in new:
            seen = arrived.setdefault(id(mod), [mod, 0, 0, 0])
            seen[1] += p; seen[2] += p * g; seen[3] += p * (way["drawn"] or 0)
    best, families = [], set()
    # Each line is one exact modifier with its own chance, and the average of the complete items it is part of.
    for mod, p, total, times in sorted(arrived.values(), key=lambda a: -a[2] / a[1] if a[1] else 0):
        if len(best) < 6 and p > 0 and total / p >= GOOD and tuple(mod["families"]) not in families and not (way["drawn"] and times < 4.5):
            families.add(tuple(mod["families"]))
            best.append({"text": " and ".join(mod["lines"]), "side": mod["side"], "gain": round(total / p, 1), "chance": round((way["reach"][id(mod)] if way["drawn"] else p) * 100, 2)})
    out = {"average": average, "good": good, "worse": worse, "other": sum(p for p, g, new in options if BAD <= g < GOOD and any(use(m) for m in new)), "best": best,
           "basis": {"possible": way["possible"], "drawn": way["drawn"]}}
    if way.get("ends"):                   # from the worst result with its lowest rolls to the best one with its highest
        every = [g for _, g, _ in options] + [sum(gain[at]) for at in way["ends"]]
        out |= {"low": min(every), "high": max(every)}
    if way["drawn"]:                      # 95% margins of the draw. Four pretend draws keep a chance of 0% or 100% from looking exact.
        n = way["drawn"]
        spread = sum(p * (g - average) ** 2 for p, g, _ in options)
        close = [(share * n + 2) / (n + 4) for share in (good, worse)]
        out["basis"] |= {"average_margin": round(1.96 * (spread / (n - 1)) ** 0.5, 1), "chance_margin": round(196 * max((s * (1 - s) / (n + 4)) ** 0.5 for s in close), 1)}
    return out


def actions(bench):
    """Every step with its odds. An unclear item, or an unclear rule, gets the least favourable of every number on its own."""
    out = []
    for step in bench.steps:
        row = {k: step[k] for k in ("name", "uses", "op", "loss", "warn", "unknown", "info", "effect")}
        if step["unknown"]:
            out.append(row | {"average": None, "low": None, "high": None, "good": None, "worse": None, "other": None, "best": [], "basis": None})
            continue
        ways = [summarise(way, bench.gain, step["looks"], step["reroll"]) for way in step["ways"]]
        least = {key: pick(w[key] for w in ways) for key, pick in (("average", min), ("good", min), ("worse", max), ("other", min))}
        shared = set.intersection(*({b["text"] for b in w["best"]} for w in ways))
        best = [b | {k: min(o[k] for w in ways for o in w["best"] if o["text"] == b["text"]) for k in ("gain", "chance")} for b in ways[0]["best"] if b["text"] in shared]
        widest = max((w["basis"] for w in ways), key=lambda b: (b.get("chance_margin", 0), b.get("average_margin", 0)))
        least |= {key: min(w[key] for w in ways) for key in ("low", "high") if key in ways[0]}
        if least["good"] or least.get("high", 0) >= GOOD or not step["worthwhile"]:
            out.append(row | least | {"best": best, "basis": widest | {"cases": len(ways)}})
    return out


# ---------------------------------------------------------------- prices and what he owns
def prices(league):
    """({name: Exalted Orbs}, when they were checked), as rates.py has them, so every page counts with the same set. Nothing is asked here."""
    import rates
    now, found = rates.book(), {}
    if not now["units"] or not league or league not in (now["wanted"], now["league"]):
        return {}, None
    for category in MARKETS:
        for row in now["lists"].get(category, {}).get("rows", ()):
            found.setdefault(row["name"], row["divine"] * now["units"]["exalted"])
    return found, now["units"]["checked"]


def wallet(league=None):
    """Counts typed into the app."""
    own = live.read(live.STATE / "craft" / "wallet.json")
    return {name: count for name, count in own.items() if isinstance(count, int) and count > 0}


def set_wallet(name, count, league=None):
    path = live.STATE / "craft" / "wallet.json"
    if not isinstance(name, str) or not name.strip() or len(name) > 60:
        raise ValueError("name")
    if isinstance(count, str) and count.strip().isascii() and count.strip().isdigit():
        count = int(count)
    if type(count) is not int or not 0 <= count <= 99999:
        raise ValueError("count")
    with live.exclusive(path.with_suffix(".lock")):
        own = live.read(path)
        own = own if isinstance(own, dict) else {}
        own[name.strip()] = count
        live.write(path, json.dumps(own))
    return wallet(league)


def several(name):
    """Quality takes more than one use, and how many isn't known."""
    return (rule_for(name) or {"does": {}})["does"].get("op") in ("quality", "catalyst")


def cost(uses, market, own):
    """(exalted to spend, exalted value used up, what must be bought at an unknown total, everything without a known value). What he owns is counted piece by piece."""
    buy = value = 0.0
    unknown, unvalued = [], []
    for name, need in Counter(uses).items():
        price, short = market.get(name), max(0, need - own.get(name, 0))
        if price is None or several(name):
            unvalued.append(name)
            unknown += [name] * bool(short or several(name))
        else:
            value += price * need
            buy += price * short
    return buy, value, unknown, unvalued


def costs(uses, market, own):
    buy, value, unknown, unvalued = cost(uses, market, own)
    return {"buy": round(buy, 1), "value": round(value, 1), "unpriced": unknown, "unvalued": unvalued, "several": any(map(several, uses)), "each": {n: market[n] for n in uses if several(n) and n in market},
            "have": bool(uses) and not unknown and all(own.get(n, 0) >= need for n, need in Counter(uses).items())}


# ---------------------------------------------------------------- advice
def workbench(xml, wants, level, described=None):
    """Reads items, values every complete result with PoB, returns ready Benches or reasons."""
    described = described or live.engine("parts", timeout=120, xml=str(xml), items=wants)["items"]
    ready, blocked = [], []
    for want, item in zip(wants, described):
        try:
            data = pool(page_for(item["kind"], item.get("sub")))
            mods = corrected(data["mods"], item["kind"])
            readings, doubt = read_item(item, mods, want.get("tagged") or ())
            bench = Bench(item, readings, doubt, mods, level)
            bench.want, bench.source, bench.checked = want, data["source"], data["checked"]
            ready.append(bench)
        except Unknown as why:
            blocked.append({"slot": item["slot"], "name": item["name"], "why": str(why)})
    if ready:
        # Small shares: live.engine runs two at a time, and one that is paused or dropped loses little work.
        share = 1 + sum(len(b.variants) for b in ready) // SHARE

        def value(n):
            jobs = [{"slot": b.item["slot"], **({"item": b.want["item"]} if b.want.get("item") else {}), "variants": b.variants[n::share]} for b in ready]
            return live.engine("variants", timeout=300, xml=str(xml), items=jobs)["items"]
        with ThreadPoolExecutor(live.PROCESSES) as pool_of:
            waiting = [pool_of.submit(copy_context().run, value, n) for n in range(share)]
            try:
                replies = [w.result() for w in waiting]
            except BaseException:
                for w in waiting:
                    w.cancel()
                raise
        for at, bench in enumerate(ready):
            results = [None] * len(bench.variants)
            for n, reply in enumerate(replies):
                results[n::share] = reply[at]["results"]
            bench.values(results)
    return ready, blocked


def shown(share, down):
    """A whole percent that never turns "almost" into "always" or "never"."""
    whole = round(share * 100)
    return whole - 1 if whole == 100 and share < 1 - 1e-9 and down else whole + 1 if whole == 0 and share > 1e-9 and not down else whole


def unwearable(item, level):
    """What the character is missing to wear this item, or None. Worn items have no "needs"."""
    asks = [("level", item.get("required_level") if item.get("needs") else 0, level)] + [(name, need, (item.get("has") or {}).get(name)) for name, need in sorted((item.get("needs") or {}).items())]
    short = [f"{need} {name}, you have {have:g} ({need - have:g} missing)" if name != "level" else f"level {need}, you are {have} ({need - have} missing)" for name, need, have in asks if need and have is not None and have < need]
    return f"It needs {' and '.join(short)}." if short else None


def gain_text(average, low=None, high=None):
    """What a percentage of this page measures, in one sentence. None without a number."""
    if average is None:
        return None
    say = lambda value: f"{round(value, 1) + 0.0:+.1f}%".replace("-", "\u2212").replace("+0.0%", "0%")
    return "Damage and survival added together: " + (f"about {say(average)}." if low is None or low == high else f"between {say(low)} and {say(high)}, typically {say(average)}.")


def place_of(kind):
    """The slot of the market page for an item type, or None for one it has no place for, such as a jewel."""
    if kind in ("Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Belt"):
        return kind
    if kind in ("Quiver", "Shield", "Focus", "Buckler"):
        return "Weapon 2"
    return "Ring 1" if kind == "Ring" else "Weapon 1" if re.match(r"(One|Two) Hand |(Bow|Crossbow|Wand|Sceptre|Staff|Spear|Flail|Talisman|Dagger|Claw)$", kind or "") else None


def to_market(item, must=()):
    """The way to buy a finished one instead. The search is for this item type, and for these lines when the question was about them."""
    kind, slot = item["kind"].lower(), item.get("slot") or place_of(item["kind"])
    if not slot:
        return {"text": "Open the market", "page": "market", "id": None}
    low = lambda text: re.sub(r"\((-?[\d.]+)[-\u2013]-?[\d.]+\)", r"\1", text)         # the lowest roll of the line is enough
    return {"text": f"Search the market for {kind if kind in ('boots', 'gloves', 'body armour') else kind + 's'}", "page": "market", "id": slot,
            "search": {"slot": slot, "kind": item["kind"], "base": item.get("base")} | ({"must": [{"text": low(t)} for t in must], "nice": []} if must else {})}


def advise(bench, market, own):
    rows = []
    for row in actions(bench):
        row |= costs(row["uses"], market, own) | {"own": [n for n in dict.fromkeys(row["uses"]) if own.get(n)]}
        if not row["unknown"]:
            row |= {"average": round(row["average"], 1), "good": shown(row["good"], True), "worse": shown(row["worse"], False), "other": shown(row["other"], True)}
            if "low" in row:              # a gain and its range. How often it helps would also depend on the roll, so no such number is given
                row |= {"low": round(row["low"], 1) + 0.0, "high": round(row["high"], 1) + 0.0, "good": None, "worse": None, "other": None}
        row |= {"gain_text": gain_text(row["average"], row.get("low"), row.get("high")), "best_value": False, "links": [to_market(bench.item)] if row["info"] or row["loss"]["lines"] else []}
        rows.append(row)
    rows.sort(key=lambda r: (bool(r["unknown"]), r["info"], -(r["average"] or 0)))
    gains = [r for r in rows if not r["unknown"] and r["average"] >= 1]
    # Without full prices, only steps that miss the same price can be compared by the cost that is known.
    priced = [r for r in gains if not r["unpriced"]] or [r for r in gains if r["unpriced"] == gains[0]["unpriced"] and r["value"]]
    picks = {}
    if priced:
        picks["value"] = max(priced, key=lambda r: r["average"] / (r["buy"] + 1))
        picks["value"]["best_value"] = True
    if gains:
        picks["strongest"] = gains[0]     # shown without a price too; "unpriced" says so
        safe = [r for r in gains if not FIRST_VERSION and r["worse"] + r["basis"].get("chance_margin", 0) <= 10]
        if safe:
            picks["safest"] = max(safe, key=lambda r: (r["good"], r["average"]))
    item = bench.item
    finish = [{"name": name, "uses": uses, "note": note, "gain": round(sum(bench.gain[at]), 1), "unknown": None, "warn": [], "loss": {"text": "It removes nothing.", "lines": []},
               "basic": all((rule_for(u) or {"does": {}})["does"].get("op") in ("quality", "socket") for u in uses), **costs(uses, market, own)} for name, uses, at, note in bench.touches]
    best_rune = sorted((f for f in finish if not f["several"]), key=lambda f: -f["gain"])[:1]
    finish = [f | {"gain_text": gain_text(f["gain"]), "best_value": False} for f in finish if f["several"] or f in best_rune]
    names, rooms = {"prefix": [], "suffix": []}, [spare(found, capacity(item["rarity"], item["kind"])) for found in bench.readings]
    for mod, at in zip(bench.found, bench.without):
        names[mod["side"]].append({"text": " and ".join(mod["now"]), "tier": mod["name"], "worth": round(-sum(bench.gain[at]), 1) if not bench.doubt else None, "use": use(mod),
                                   "kind": " and ".join(k for k in MARKS if mod[k]) or None, "maybe_crafted": mod["maybe_crafted"]})
    return {"slot": item["slot"], "name": item["name"], "base": item["base"], "rarity": item["rarity"], "item_level": bench.ilvl, "known_level": bool(item.get("item_level")),
            "certain": not bench.doubt, "doubt": bench.doubt, "affixes": names,
            "room": {side: min(r[side] for r in rooms) for side in SIDES}, "actions": rows, "picks": picks, "finish": [f for f in finish if f["gain"] >= 0.5],
            "divine": round(min(sum(bench.gain[at]) for at in bench.averages), 1) if not FIRST_VERSION and bench.found and item["rarity"] == "RARE" and len(bench.readings) <= READINGS else None,
            "quality": item.get("quality") if item["kind"] not in ("Ring", "Amulet", "Belt", "Quiver") else None, "sockets": item["sockets"], "empty": None if rules.maybe_full(item) else item["sockets"] - len(rules.runes_in(item)),
            "look": rules.LOOK if rules.maybe_full(item) else None, "wear": unwearable(item, bench.level), "text": item.get("text") or "",
            "odds": {"source": bench.source, "checked": live.when(bench.checked)}, "recipes": recipes_for(bench), "links": [to_market(item)]}


# ---------------------------------------------------------------- where an item stands in a recipe
def holds(item, found, word, least=0):
    """Whether the item has a line with one of these words and at least this roll. "locked:" asks for a fractured line, "rune:" for a rune."""
    if word.startswith("rune:"):
        return word[5:] in rules.runes_in(item)
    locked, word = word.startswith("locked:"), word.removeprefix("locked:").replace("+#", "#")
    for m in found:
        for key, values in (shape(text) for text in m["now"]):
            if (m["fractured"] or not locked) and any(re.fullmatch(".*" + re.escape(w).replace(r"\#", "#") + ".*", key) for w in word.split("|")) and (not least or values and values[0][0] >= least):
                return True
    return False


def stands(item, found, on):
    """Whether the item looks like one of these states, such as "RARE nc/n". Which plain line is the crafted one is left to the rules."""
    for state in on:
        rarity, _, lines = state.partition(" ")
        if rarity != item["rarity"]:
            continue
        if lines.startswith("#"):
            if len(found) == int(lines[1:]):
                return True
            continue
        have = ["".join(sorted("f" if m["fractured"] else "d" if m["desecrated"] else "n" for m in found if m["side"] == side)) for side in SIDES]
        if have == ["".join(sorted(part.replace("c", "n"))) for part in lines.split("/")]:
            return True
    return False


def position(recipe, item, found, mods):
    """The one step whose item, lines and rules all fit. Anything less gets no position."""
    fits = []
    for n, s in enumerate(recipe["steps"]):
        for a in s.get("acts", ()):           # a recipe without this data is listed without a position
            proven = s["has"] is not None or a["on"][0].startswith("NORMAL")
            if proven and stands(item, found, a["on"]) and all(holds(item, found, w, least) for w, least in (s["has"] or {}).items()) and not any(holds(item, found, w) for w in s["lacks"]):
                name = next(u for u in a["uses"] if u not in OMENS)
                if not faults(a["uses"], item, found, [m for m in mods if m["name"] == name]):
                    fits.append(n)
                    break
    return fits[0] if len(fits) == 1 else None


def recipes_for(bench):
    """Where this exact item stands in each matching recipe. Only claims a step that every reading of the item proves."""
    out, item = [], bench.item            # with an unknown item level no essence step is proven
    for recipe in RECIPES:
        if recipe["kind"] != item["kind"]:
            continue
        if recipe.get("sub") and recipe["sub"] != item.get("sub"):
            at, why = None, f"This recipe needs a pure {recipe['sub']} base."
        else:
            spots = {position(recipe, item, found, getattr(bench, "mods", ())) for found in bench.readings}
            at = spots.pop() if len(spots) == 1 else None
            single = item["rarity"] == "RARE" and all(sum(spare(found).values()) == 1 for found in bench.readings)
            why = None if at is not None else ("Only one spot is open, so a step that fills two spots doesn't fit. " if single else "") + "I can't prove where your item is in this recipe. Compare it with the steps yourself, and read each check first."
        low = recipe.get("item_level") if bench.item.get("item_level") and bench.ilvl < recipe.get("item_level", 0) else None
        out.append({"id": recipe["id"], "title": recipe["title"], "step": at, "why": why, "low_level": low})
    return out


def recipe_book(market, own):
    """Every recipe with the cost of one try of each step it always needs, and "full" with one of everything optional on top."""
    out = []
    for recipe in RECIPES:
        left, rows = dict(own), []
        for s in recipe["steps"]:
            row = {k: v for k, v in s.items() if k not in ("acts", "has", "lacks")} | costs(s["uses"], market, left)
            for name in s["uses"]:        # one orb he owns can't pay for two steps
                left[name] = max(0, left.get(name, 0) - 1)
            rows.append(row | {"optional": costs(s.get("extra", ()), market, left)})
            for name in s.get("extra", ()):
                left[name] = max(0, left.get(name, 0) - 1)
        whole = costs([name for s in recipe["steps"] for name in s["uses"]], market, own)
        full = costs([name for s in recipe["steps"] for name in (*s["uses"], *s.get("extra", ()))], market, own)
        out.append(recipe | {"steps": rows, "full": full, "once": whole["value"], "once_buy": whole["buy"], "unpriced": whole["unpriced"], "unvalued": whole["unvalued"]})
    return {"recipes": out, "notes": NOTES}
