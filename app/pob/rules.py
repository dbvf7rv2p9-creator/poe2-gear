"""What the crafting rules allow and what a step can cost, read from craft_rules.json. That file is the only place for legality."""
import json
from pathlib import Path
import re

BOOK = json.loads((Path(__file__).resolve().parent / "craft_rules.json").read_text(encoding="utf-8"))
ACTIONS = {a["name"]: a for a in BOOK["actions"]}
OMENS = {o["name"]: o for o in BOOK["omens"]}
LIMITS, ODDS, PAIRS = BOOK["limits"], BOOK["odds"], BOOK["omen_pairs"]
SIDES = ("prefix", "suffix")
MARK = "EssenceAbyss"
UNSURE = "Not verified: "            # a reason from faults() that starts with this means nobody can say, not that it is forbidden


def rule_for(name):
    """The entry that covers a currency. Essences, catalysts and runes share one."""
    return ACTIONS.get(name) or next((a for a in ACTIONS.values() if "match" in a and re.search(a["match"], name)), None)


def capacity(rarity, kind=None):
    """Modifiers a side."""
    return {"NORMAL": 0, "MAGIC": LIMITS["MAGIC"]}.get(rarity, LIMITS["RARE_JEWEL"] if kind == "Jewel" else LIMITS["RARE"])


def spare(found, limit=LIMITS["RARE"]):
    return {side: max(0, limit - sum(m["side"] == side for m in found)) for side in SIDES}


def runes_in(item):
    return [r for r in item.get("runes") or () if r and r != "None"]


LOOK = "Look at the item in the game: is a socket empty? A rune in a full socket destroys the old one."


def maybe_full(item):
    """A copy shows what runes add up to, not how many there are. Only an item without any rune line proves an empty socket."""
    return (item.get("sockets") or 0) > len(runes_in(item)) and bool(runes_in(item) or item.get("rune_lines"))


def most_crafted(item):
    return 2 if "Astrid's Creativity" in runes_in(item) else 1


def crafted(found):
    """A line that may have come from an Essence counts, because a second one could cost the first."""
    return sum(bool(m["crafted"] or m.get("maybe_crafted")) for m in found)


def effects(omens):
    return [OMENS[o]["effect"] for o in omens]


def chosen(omens, what):
    return next((e[what] for e in effects(omens) if what in e), None)


def removable(found, omens=()):
    """The modifiers this step could remove."""
    out, side = [m for m in found if not m["fractured"]], chosen(omens, "remove")
    if side:
        out = [m for m in out if (m["desecrated"] if side == "desecrated" else m["side"] == side)]
    return out                       # Whittling too: a copied item doesn't prove any modifier's level, so every line may be the one


def clash(mod, kept):
    return any(set(mod["families"]) & set(k["families"]) for k in kept)


def stuck(item):
    """Why nothing here may be planned for this item at all."""
    for state in ("corrupted", "mirrored", "sanctified"):
        if item.get(state):
            return f"This item is {state}, so normal crafting no longer works on it."
    return next((LIMITS["unplanned_runes"][r] for r in runes_in(item) if r in LIMITS["unplanned_runes"]), None)


def needs(need, item, found, room, gone):
    """What the item lacks for one entry's needs."""
    kind, rarity, level = item["kind"], item["rarity"], item.get("item_level")
    sockets, runes, quality = item.get("sockets") or 0, runes_in(item), item.get("quality") or 0
    most = LIMITS["sockets"].get(kind, 0)
    for state in ("corrupted", "mirrored", "sanctified"):
        if need.get(state) is False and item.get(state):
            yield f"It doesn't work on a {state} item."
    if rarity not in need.get("rarity", [rarity]):
        yield f"It needs a {' or '.join(r.lower() for r in need['rarity'])} item."
    if kind not in need.get("kinds", [kind]):
        yield f"It works on {', '.join(need['kinds']).lower()} only."
    if not level and {"min_item_level", "max_item_level", "unconfirmed_above_item_level"} & set(need):
        yield UNSURE + "the copy doesn't show the item level, and this depends on it."
    if level and level < need.get("min_item_level", 0):
        yield f"It needs item level {need['min_item_level']}."
    if level and level > need.get("max_item_level", 999):
        yield f"It only works up to item level {need['max_item_level']}."
    if level and level > need.get("unconfirmed_above_item_level", 999):
        yield UNSURE + f"whether it works above item level {need['unconfirmed_above_item_level']}."
    if "max_bloodmarks" in need and item.get("bloodmarks") is None:
        yield UNSURE + "the copy doesn't show whether it already has a Bloodmark. An item can hold only one."
    elif (item.get("bloodmarks") or 0) > need.get("max_bloodmarks", 99):
        yield "It already has a Bloodmark."
    checks = (("open", sum(room.values()), "All its spots are full."), ("modifiers", len(found), "It has no modifiers."), ("removable", len(gone), "Nothing on it can be removed."),
              ("fracturable", sum(not m["fractured"] and not m["desecrated"] for m in found), "It needs four modifiers that can be locked. Desecrated ones don't count."))
    yield from (why for key, have, why in checks if have < need.get(key, 0))
    if need.get("fractured") is False and any(m["fractured"] for m in found):
        yield "It already has a locked modifier."
    if sum(m["desecrated"] for m in found) > need.get("max_desecrated", 99):
        yield "It already has a desecrated modifier."
    if "max_crafted" in need and crafted(found) >= most_crafted(item):
        yield "It already has a crafted modifier, or may have one. An item normally holds only one."
    if need.get("removable_side") and not any(m["side"] == need["removable_side"] for m in gone):
        yield f"It has no {need['removable_side']} that can be replaced."
    for key, fine, why in (("socket_below_limit", sockets < most, "It already has every socket it can normally have."), ("empty_socket", sockets > len(runes), "It has no empty socket."), ("rune", bool(runes), "It has no rune."),
                           ("quality_below_limit", quality < LIMITS["quality"], "Its quality is already at the normal maximum."), ("quality_at_limit", quality >= LIMITS["quality"], "Its quality must reach the maximum first."),
                           ("quality_at_limit", quality < LIMITS["quality"] + LIMITS["quality_over"], "Its quality is already as high as an infuser can take it."),
                           ("catalyst_below_limit", quality < LIMITS["quality"], UNSURE + "its quality is full, and the copy doesn't show which type it is. This would replace another type."),
                           ("catalyst_quality", quality > 0, "It has no catalyst quality to use up.")):
        if need.get(key) and not fine:
            yield why
    if need.get("empty_socket") and maybe_full(item):
        yield UNSURE + "the copy doesn't prove an empty socket. " + LOOK
    if {"quality_below_limit", "quality_at_limit", "catalyst_below_limit"} & set(need) and any("maximum quality" in line.lower() for m in found for line in m["lines"]):
        yield UNSURE + "one of its lines changes the maximum quality."


def faults(uses, item, found, gives=()):
    """Reasons why one step is not allowed or not safe to plan. `uses` is one currency and its omens, `gives` what an essence may add."""
    names, omens = [u for u in uses if u not in OMENS], [u for u in uses if u in OMENS]
    if len(names) != 1:
        return ["A step uses exactly one currency."]
    rule = rule_for(names[0])
    if not rule:
        return [f"{names[0]} is not in the rules."]
    retired = [rule["never"][0]] if rule["status"] != "confirmed" else [OMENS[o]["why"] for o in omens if OMENS[o]["status"] != "confirmed"]
    if retired:
        return retired
    op, room, gone = rule["does"]["op"], spare(found, capacity(item["rarity"], item["kind"])), removable(found, omens)
    why = [stuck(item)] if stuck(item) and rule["needs"].get("corrupted") is False else []
    why += needs(rule["needs"], item, found, room, gone)
    if item["kind"] not in rule.get("tools", {}).get(names[0], [item["kind"]]):
        why.append(f"It works on {', '.join(rule['tools'][names[0]]).lower()} only.")
    for o in omens:
        if o not in rule["omens"]:
            why.append(f"{o} does nothing for this currency.")
        why += needs(OMENS[o].get("needs", {}), item, found, room, gone)
        if {"destroys", "sanctify"} & set(OMENS[o]["effect"]):
            why.append(OMENS[o]["warn"][0])
    keys = sorted(next(iter(e)) for e in effects(omens))
    if len(omens) > 1 and sorted(keys) not in PAIRS.get(op, []):          # only listed pairs, so never three
        why.append("These omens contradict each other, or nobody has shown that they work together.")
    if chosen(omens, "lowest") and len(gone) > 1:
        why.append(UNSURE + "which line has the lowest modifier level. Any of them may go.")
    if op == "rune" and rule["does"].get("bound") and names[0] in runes_in(item):
        why.append(f"It already has {names[0]}, and only one works.")
    if op == "alchemy" and any(m["fractured"] for m in found):
        why.append(UNSURE + "what it does to a locked line.")
    if op in ("essence", "perfect_essence"):
        low, level = min((m["level"] for m in gives), default=0), item.get("item_level")
        if not gives or any(m["name"] != names[0] for m in gives):
            why.append(UNSURE + f"whether {names[0]} has a modifier for this item type.")
        elif low > (level or 1):
            why.append(UNSURE + f"PoE2DB lists it from item level {low}, and " + (f"this item is level {level}." if level else "the copy doesn't show the item level."))
        if any(not m["families"] for m in found):
            why.append(UNSURE + "one of its lines isn't listed, so it may already have a modifier of that type.")
    side, count = chosen(omens, "add"), chosen(omens, "count") or 1
    if op == "add" and (room[side] if side else sum(room.values())) < count:
        why.append(f"It needs {count} free {side + ' ' if side else ''}spot{'s' * (count > 1)}.")
    if op == "remove" and count > len(gone):
        why.append("It needs two modifiers that can be removed.")
    after = spare([m for m in found if MARK not in m["families"]], capacity(item["rarity"], item["kind"]))     # the bone always takes the Mark
    if op == "desecrate" and not (after[side] if side else all(after.values())):
        why.append(f"Its {side} spots are full, so the bone could cost you a modifier." if side else "One side is full. Without a Necromancy omen the bone may pick that side and cost you a modifier.")
    if gives and op == "essence" and all(clash(m, found) for m in gives):
        why.append("It already has a modifier of that type.")
    if gives and op == "perfect_essence" and gone and not any(spare(kept, capacity(item["rarity"], item["kind"]))[m["side"]] and not clash(m, kept) for kept in ([k for k in found if k is not g] for g in gone) for m in gives):
        why.append("Nothing it could remove makes room for its modifier.")
    if op == "flux" and not fluxed(rule, found):
        why.append("It has no matching resistance to change, or it already has the new type.")
    return list(dict.fromkeys(why))


def fluxed(rule, found):
    kinds = {f: f.title() + "Resistance" for f in ("fire", "cold", "lightning", "chaos")}
    if any(kinds[rule["does"]["to"]] in m["families"] for m in found):
        return []
    return [m for m in found if not m["fractured"] and any(m["families"] == [kinds[f]] for f in rule["does"]["from"])]


# ---------------------------------------------------------------- what a step can cost
KEEPS = {"add": "It removes nothing.", "upgrade_add": "It removes nothing.", "essence": "It removes nothing.", "desecrate": "With a free spot on its side it removes nothing.",
         "reroll": "It removes no line, but every number that isn't locked is rolled again and can go down.", "corrupt": "It can change or replace any line, or do nothing, and it ends normal crafting."}


def loss(uses, found):
    """{"lines": [{"text", "chance"}], "text"}: what this step can take away, for one way to read the item. Chances are percent, each removable modifier being equally likely."""
    name, omens = next(u for u in uses if u not in OMENS), [u for u in uses if u in OMENS]
    rule = rule_for(name)
    op, label = rule["does"]["op"], lambda m: " and ".join(m["now"])
    if op == "alchemy":
        lines, words = [(label(m), 100) for m in found], "It wipes every modifier the item has now."
    elif op in ("swap", "remove", "perfect_essence"):
        gone, count = removable(found, omens), chosen(omens, "count") or 1
        lines = [(label(m), min(100, 100 * count / len(gone))) for m in gone]
        if chosen(omens, "lowest") and len(gone) > 1:
            lines, words = [(text, None) for text, _ in lines], "Any one of these may go, and which one is not known."
        else:
            words = f"It removes {'two' if count == 2 else 'one'} of these at random." if len(gone) > count else "If it works, this line is at risk." if len(gone) == 1 else "If it works, these lines are at risk."
    elif op == "desecrate" and any(MARK in m["families"] for m in found):
        lines, words = [(label(m), 100) for m in found if MARK in m["families"]], "The bone always replaces the Mark, so this line goes."
    elif op == "fracture":
        able = [m for m in found if not m["fractured"] and not m["desecrated"]]
        lines, words = [(label(m), 100 / len(able)) for m in able], "It removes nothing, but locks one of these for good."
    elif op == "flux":
        gone = fluxed(rule, found)
        lines, words = [(label(m), 100 / len(gone)) for m in gone], "It changes one of these."
    elif op in ("forgemark", "bloodmark"):
        lines, words = [], "You lose the modifier you choose. The new one is random and locked for good."
    else:
        lines, words = [], KEEPS.get(op, "")
    if any(OMENS[o].get("needs", {}).get("catalyst_quality") for o in omens):
        words = words.replace("It removes nothing.", "It removes no modifier, but it uses up all catalyst quality on the item.")
    if op == "desecrate" and any("Unstable Desecration" in " ".join(m["now"]) for m in found):
        lines, words = [(label(m), None) for m in found], "This can destroy the jewel, and the risk grows with each use."
    return {"lines": [{"text": text, "chance": chance and round(chance, 1)} for text, chance in lines], "text": words}


def warnings(uses):
    """What to say before use, from the entries of the currency and its omens."""
    name = next(u for u in uses if u not in OMENS)
    rule = rule_for(name)
    more = rule.get("special", {}).get(name, {}).get("warn")
    return list(dict.fromkeys([*([more] if more else []), *(w for o in uses if o in OMENS for w in OMENS[o].get("warn", ())), *rule.get("warn", ())]))
