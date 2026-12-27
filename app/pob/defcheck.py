"""What one monster hit does to one character, step by step, and which of the offered changes helps most.

check(character, hit, changes=None) -> dict       one hit in full, and a comparison of real offers
max_hits(character, penetration=None) -> dict     largest hit survived of each damage type; cheap enough to call for every item
shown(amount) -> int                              the number for the page. Never show the exact amount
No game or engine needed. Formulas and their sources: notes: math_defence.
All percentages are whole numbers (75 means 75%); fractions of a percent are refused. Damage types: physical, fire, cold, lightning, chaos.

character: life is required. Optional: level, energy_shield, mana, ward, evasion, armour, deflection (rating),
  resist {type: value shown in brackets on the character sheet, above the cap is fine}, max_resist {type: 75},
  deflect_prevents (40), physical_reduction (Crushed is -15), armour_applies {type: percent}, mana_before_life (percent),
  taken_as {from: {to: percent}}, taken_increased (sum, shock is 20), taken_more (list, 10% less is -10).
  Life, mana and energy shield are what you had when the hit landed.
hit: amount (before your defences and before the critical bonus) is required. Optional: mix {type: share}, level, accuracy, crit,
  crit_bonus (30), penetration {type: percent}, red_flash (cannot be evaded), deflected (this hit was deflected).
changes: real offers, each a partial character that is added on top, with an optional name and price:
  [{"name": "Ruby Ring", "price": "3 exalted", "life": 40, "resist": {"fire": 30}}, {"taken_more": [-10]}]. level is not an offer.

Three separate answers: "this_hit" (deflected or not, as given), "not_deflected" (the worst case) and "average_per_swing".
Every change is compared with the baseline under the same condition. A survival limit is the largest whole "amount" that is survived:
{"amount": 7287, "status": "exact"}, or amount None with status "immune", "beyond search range" or "not known" (several damage types against
mana protection and Runic Ward, where the order of the types would decide). The last two carry "at_least".
"amount" and "at_least" can be a few points too high: Path of Building rounds each part of a hit, this module does not. Use shown() for them.
"""
from fractions import Fraction
import json
import math
import sys

TYPES = ("physical", "fire", "cold", "lightning", "chaos")
# Accuracy of an ordinary monster, levels 1 to 100. https://poe2db.tw/us/Monster and PoB Data/Misc.lua.
MONSTER_ACCURACY = (
    32, 35, 39, 43, 48, 52, 57, 62, 67, 72, 78, 84, 90, 96, 103, 110, 117, 124, 132, 140, 149, 158, 167, 176, 186, 196, 207, 218, 230, 242,
    254, 267, 281, 295, 309, 325, 340, 356, 373, 391, 409, 428, 447, 468, 489, 511, 533, 557, 581, 606, 632, 659, 688, 717, 747, 778, 810,
    844, 878, 914, 951, 990, 1030, 1071, 1114, 1158, 1204, 1251, 1300, 1351, 1403, 1457, 1514, 1572, 1632, 1694, 1758, 1824, 1893, 1964,
    2038, 2114, 2192, 2273, 2357, 2444, 2534, 2626, 2722, 2821, 2923, 3029, 3138, 3251, 3368, 3488, 3613, 3741, 3874, 4011)
GAME, POB, GUESS = "game text", "Path of Building", "assumption"    # game text includes GGG's own patch notes
SEARCH_LIMIT = 10 ** 9
POOLS = ("life", "energy_shield", "mana", "ward", "evasion", "armour", "deflection")
PERCENT = {"deflect_prevents": (40, 0, 100), "physical_reduction": (0, -100, 100), "mana_before_life": (0, 0, 100), "taken_increased": (0, -100, None)}
BY_TYPE = {"resist": (dict.fromkeys(TYPES[1:], 0), None), "max_resist": (dict.fromkeys(TYPES[1:], 75), None),
           "armour_applies": ({**dict.fromkeys(TYPES, 0), "physical": 100}, 0)}
CHARACTER = {"level", "taken_as", "taken_more", *POOLS, *PERCENT, *BY_TYPE}
HIT = {"amount", "mix", "level", "accuracy", "crit", "crit_bonus", "penetration", "red_flash", "deflected"}
POOL_ORDER = ("chaos", "fire", "cold", "lightning", "physical")         # PoB spends the pools in this order, CalcDefence.lua:28 and 590


def evade_chance(evasion, accuracy):
    """GGG, 0.3.1 notes. Capped at 95%."""
    return min(95.0, 95 * evasion / (evasion + 4 * accuracy)) if evasion > 0 else 0.0


def deflect_chance(rating, accuracy):
    """GGG, 0.5.0 notes. Capped at 95%."""
    return min(95.0, 150 * (1 - accuracy / (accuracy + 0.12 * rating))) if rating > 0 else 0.0


# Reading the input. Numbers become exact, so a limit is never off by one.

def _number(value, name, low=0, high=None, percent=False):
    if isinstance(value, bool) or not isinstance(value, (int, float, Fraction)) or not abs(value) <= 10 ** 12:
        raise ValueError("%s must be an ordinary number, got %.40r" % (name, value))
    exact = Fraction(str(value)) if isinstance(value, float) else value
    if exact == int(exact):
        exact = int(exact)
    elif percent:
        raise ValueError("%s must be a whole percent, got %g" % (name, value))
    if low is not None and exact < low:
        raise ValueError("%s would take damage below zero: %g%%" % (name, value) if name.startswith("taken_") and low == -100 else
                         "%s must be %g or more, got %g" % (name, low, value))
    if high is not None and exact > high:
        raise ValueError("%s must be %g or less, got %g" % (name, high, value))
    return exact


def _fields(given, allowed, what):
    if not isinstance(given, dict):
        raise ValueError("%s must be an object" % what)
    unknown = set(given) - set(allowed)
    if unknown:
        raise ValueError("unknown %s field: %s" % (what, ", ".join(sorted(map(str, unknown)))))
    return given


def _by_type(given, name, low, defaults, percent=True):
    return {**defaults, **{t: _number(v, name + " " + t, low, percent=percent) for t, v in _fields(given, defaults, name).items()}}


def _list(given, name):
    if not isinstance(given, (list, tuple)):
        raise ValueError("%s must be a list" % name)
    return list(given)


def _read_character(given):
    _fields(given, CHARACTER, "character")
    c = {k: _number(given.get(k, 0), k) for k in POOLS}
    if c["life"] <= 0:
        raise ValueError("life is required and must be above 0")
    c["level"] = _number(given.get("level", 66), "level", 1, 100, percent=True)
    for name, (default, low, high) in PERCENT.items():
        c[name] = _number(given.get(name, default), name, low, high, percent=True)
    for name, (defaults, low) in BY_TYPE.items():
        c[name] = _by_type(given.get(name, {}), name, low, defaults)
    c["taken_more"] = [_number(v, "taken_more", -100, percent=True) for v in _list(given.get("taken_more", ()), "taken_more")]
    c["taken_as"] = {}
    for source, moved in _fields(given.get("taken_as", {}), TYPES, "taken_as").items():
        c["taken_as"][source] = moved = _by_type(moved, "taken_as " + source, 0, dict.fromkeys(TYPES, 0))
        if sum(moved.values()) > 100:
            raise ValueError("taken_as moves %d%% of %s damage, more than the 100%% there is" % (sum(moved.values()), source))
    return c


def _read_hit(given, level):
    h = {"amount": 0, "mix": {"physical": 1}, "accuracy": None, **_fields(given, HIT, "hit")}
    if "amount" not in given:
        raise ValueError("hit needs an amount")
    h["amount"] = _number(h["amount"], "amount")
    h["mix"] = _by_type(h["mix"], "mix", 0, dict.fromkeys(TYPES, 0), percent=False)
    if not sum(h["mix"].values()):
        raise ValueError("mix needs at least one damage type above 0")
    level = _number(level if h.get("level") is None else h["level"], "monster level", 1, 100, percent=True)
    h["accuracy_given"] = h["accuracy"] is not None
    h["accuracy"] = float(_number(h["accuracy"], "accuracy")) if h["accuracy_given"] else MONSTER_ACCURACY[level - 1]
    h["crit_bonus"] = _number(h.get("crit_bonus", 30), "crit_bonus", percent=True)
    h["penetration"] = _by_type(h.get("penetration", {}), "penetration", 0, dict.fromkeys(TYPES[1:], 0))
    for name in ("crit", "red_flash", "deflected"):
        if not isinstance(h.setdefault(name, False), bool):
            raise ValueError("%s must be true or false" % name)
    return h


def _add(c, change):
    """The character with one offer added on top. c has already been read, so every default is filled in."""
    new = dict(c)
    for key, value in _fields(change, CHARACTER | {"name", "price"}, "change").items():
        if key in ("name", "price"):
            continue
        if key == "level":
            raise ValueError("level cannot be offered as a change: it does not say what the level gives you")
        if key == "taken_more":
            new[key] = c[key] + _list(value, key)
        elif key == "taken_as":
            new[key] = {**c[key], **{source: _plus(c[key].get(source, {}), moved, key) for source, moved in _fields(value, TYPES, key).items()}}
        else:
            new[key] = _plus(c[key], value, key) if key in BY_TYPE else c[key] + _number(value, key, None)
    if not set(change) - {"name", "price"}:
        raise ValueError("this change is empty")
    return _read_character(new)


def _plus(base, extra, name):
    return {**base, **{t: base.get(t, 0) + _number(v, name, None) for t, v in _fields(extra, TYPES, name).items()}}


# The hit.

def _hit_parts(c, h):
    """Per final damage type: share of "amount" that arrives as it (critical bonus included), armour that counts, resistance."""
    total, crit = sum(h["mix"].values()), 100 + (h["crit_bonus"] if h["crit"] else 0)
    share = dict.fromkeys(TYPES, 0)
    for source, part in h["mix"].items():
        if part:
            moved = c["taken_as"].get(source, {})
            for t, percent in moved.items():
                share[t] += part * percent
            share[source] += part * (100 - sum(moved.values()))
    parts = []
    for t in TYPES:
        if share[t]:
            resist = 0
            if t != "physical":
                resist = max(-200, min(c["resist"][t], c["max_resist"][t], 90))
                resist = max(resist - h["penetration"][t], 0) if resist > 0 else resist
            parts.append((t, Fraction(share[t] * crit) / (total * 10000), Fraction(c["armour"] * c["armour_applies"][t], 100),
                          c["physical_reduction"] if t == "physical" else 0, resist))
    return parts


def _taken_factor(c):
    factor = Fraction(100 + c["taken_increased"], 100)
    for more in c["taken_more"]:
        factor *= Fraction(100 + more, 100)
    return factor


def _left_by_armour(armour, flat, damage):
    """Share of the damage that gets past armour and physical damage reduction. Together they stop at 90%."""
    return max(Fraction(1, 10), 1 - Fraction(flat, 100) - (armour / (armour + 10 * damage) if armour and damage else 0))


def _mitigate(c, h, deflected, steps):
    """Damage by type that reaches the pools."""
    parts = _hit_parts(c, h)
    now = {t: share * h["amount"] for t, share, *_ in parts}

    def note(step, detail, basis):
        steps.append({"step": step, "amount": float(sum(now.values())), "detail": detail, "basis": basis})
    if h["crit"]:
        note("critical hit", "+%d%% damage" % h["crit_bonus"], POB if h["crit_bonus"] == 30 else GUESS)
    if any(h["mix"][t] and sum(moved.values()) for t, moved in c["taken_as"].items()):
        note("taken as", "part of the hit changes type before anything reduces it", GAME)
    left = {t: _left_by_armour(armour, flat, now[t]) if armour or flat else 1 for t, share, armour, flat, resist in parts}
    if any(v != 1 for v in left.values()):
        now = {t: v * left[t] for t, v in now.items()}
        note("armour", ", ".join("%s %+.1f%%" % (t, 100 * (left[t] - 1)) for t in left if left[t] != 1) + ", judged on the hit before resistance", POB)
    resist = {t: r for t, share, armour, flat, r in parts if t != "physical"}
    if resist:
        now = {t: v * (100 - resist.get(t, 0)) / 100 for t, v in now.items()}
        note("resistance", ", ".join("%s %d%%" % x for x in resist.items()) + ", after the cap and penetration", GAME)
    factor = _taken_factor(c)
    if factor != 1:
        now = {t: v * factor for t, v in now.items()}
        note("damage taken", "x%.3f from increased, more and less damage taken" % factor, POB)
    if deflected:
        now = {t: v * (100 - c["deflect_prevents"]) / 100 for t, v in now.items()}
        note("deflected", "%d%% prevented" % c["deflect_prevents"], GAME)
    return {t: now.get(t, 0) for t in TYPES}


def _mana_for(c, life):
    """Most mana that can be spent before this much life is gone. As in PoB, mana protects life only and not Runic Ward."""
    share = c["mana_before_life"]
    return c["mana"] if share == 100 else min(c["mana"], Fraction(life * share, 100 - share))


def _pools(c, taken, steps, mana_again=False):
    """Energy shield, then mana if a passive says so, then life down to 1, then Runic Ward, then the last point of life.

    mana_again copies a quirk of PoB: each damage type may draw mana for the life left at that moment, also for the last point of life while Runic Ward is spent."""
    left = {k: c[k] for k in ("life", "energy_shield", "mana", "ward")}
    overkill, for_life = 0, _mana_for(c, c["life"])
    for t in POOL_ORDER:
        rest, cost = taken[t], 2 if t == "chaos" else 1
        for pool, limit in (("energy_shield", left["energy_shield"] / Fraction(cost)), ("mana", None), ("life", left["life"] - 1), ("ward", left["ward"]), ("life", None)):
            if limit is None:
                unspent = min(left["mana"], _mana_for(c, left["life"])) if mana_again else for_life - (c["mana"] - left["mana"])
                limit = min(rest * c["mana_before_life"] / 100, unspent) if pool == "mana" else left["life"]
            part = min(rest, max(limit, 0))
            rest -= part
            left[pool] -= part * (cost if pool == "energy_shield" else 1)
        overkill += rest
    mixed = taken["chaos"] and sum(map(bool, taken.values())) > 1
    for pool, detail, basis in (("energy_shield", "lost; chaos removes twice as much" + (", and is counted first" if mixed else ""), POB if mixed else GAME),
                                ("mana", "lost before life because of a passive; it does not protect Runic Ward", POB), ("life", "lost", GAME), ("ward", "lost once life is down to 1", GAME)):
        if left[pool] != c[pool]:
            steps.append({"step": {"energy_shield": "energy shield", "ward": "runic ward"}.get(pool, pool), "amount": float(c[pool] - left[pool]), "detail": detail, "basis": basis})
    if overkill:
        steps.append({"step": "overkill", "amount": float(overkill), "detail": "more than you had left", "basis": GAME})
    return left, overkill


def _largest(c, h, deflected):
    """Largest whole amount that is survived, solved backwards from the pools instead of by trying hits.

    With x chaos and y other damage, energy shield e and mana that pays the share m, life goes below 1 exactly when both
    x + y >= room + e / 2 and 2x + y >= room + e, where room is what mana, life and Runic Ward take together.
    """
    after = _taken_factor(c) * (100 - (c["deflect_prevents"] if deflected else 0)) / 10000
    parts = [(t, share, armour, flat, after * (100 - resist)) for t, share, armour, flat, resist in _hit_parts(c, h)]
    if not after:
        return {"amount": None, "status": "immune"}
    room = c["life"] + _mana_for(c, c["life"]) + c["ward"]
    best, limits = 0, [(1, room + Fraction(c["energy_shield"], 2)), (2, room + c["energy_shield"])]
    if len(parts) == 1:                                 # one type alone: the other limit is never the larger one
        limits = limits[:1] if parts[0][0] == "chaos" else limits[1:]
    for chaos_cost, budget in limits:
        lines = [(share, armour, flat, keep * (chaos_cost if t == "chaos" else 1)) for t, share, armour, flat, keep in parts]
        slope = sum(share * keep * _left_by_armour(0, flat, 0) for share, armour, flat, keep in lines)
        low = math.ceil(budget / slope) - 1             # survived even without armour
        stopped = sum(armour * keep for share, armour, flat, keep in lines) / 10
        if stopped:                                     # armour never stops more than a tenth of itself, and never more than 90%
            high = min(math.ceil((budget + stopped) / slope), math.ceil(budget / sum(share * keep / 10 for share, armour, flat, keep in lines)))
            while high - low > 1:
                middle = (low + high) // 2
                if sum(share * middle * keep * _left_by_armour(armour, flat, share * middle) for share, armour, flat, keep in lines) < budget:
                    low = middle
                else:
                    high = middle
        best = max(best, low)
    if best > SEARCH_LIMIT:
        return {"amount": None, "status": "beyond search range", "at_least": SEARCH_LIMIT}
    if len(parts) > 1 and c["ward"] and c["mana"] and 0 < c["mana_before_life"] < 100:
        # Where PoB's quirk moves the limit by more than its rounding, the two readings differ and none is confirmed.
        if _pools(c, _mitigate(c, {**h, "amount": best + 2}, deflected, []), [], mana_again=True)[0]["life"] > 0:
            return {"amount": None, "status": "not known", "at_least": best}
    return {"amount": best, "status": "exact"}


def _outcome(c, h, deflected):
    steps = []
    taken = _mitigate(c, h, deflected, steps)
    left, overkill = _pools(c, taken, steps)
    return {"deflected": deflected, "total_taken": float(sum(taken.values())), "survives": left["life"] > 0, "overkill": float(overkill),
            "left": {k: float(v) for k, v in left.items()}, "largest_survived": _largest(c, h, deflected),
            "taken": {t: float(v) for t, v in taken.items()}, "steps": steps}


def _answers(c, h):
    """The three answers. The average is over swings like this one; block is not included."""
    worst = _outcome(c, h, False)
    evade = 0.0 if h["red_flash"] else evade_chance(float(c["evasion"]), h["accuracy"])
    deflect = deflect_chance(float(c["deflection"]), h["accuracy"])
    average = worst["total_taken"] * (1 - evade / 100) * (1 - deflect / 100 * c["deflect_prevents"] / 100)
    return {"this_hit": _outcome(c, h, True) if h["deflected"] else worst, "not_deflected": worst,
            "average_per_swing": {"average_taken": average, "evade_chance": evade, "deflect_chance": deflect, "accuracy": h["accuracy"]}}


# Comparing offers.

def _label(change):
    words = []
    for key, value in change.items():
        name = key.replace("_", " ")
        if key == "taken_as":
            words += ["%+g%% of %s taken as %s" % (v, source, t) for source, moved in value.items() for t, v in moved.items()]
        elif isinstance(value, dict):
            words += ["%+g %s %s" % (v, t, name) for t, v in value.items()]
        elif key not in ("name", "price"):
            words += ["%+g %s" % (v, name) for v in (value if isinstance(value, (list, tuple)) else [value])]
    return (str(change["name"]) + ": " if change.get("name") else "") + ", ".join(words)


def _size(limit, unknown=-1):
    return {"immune": math.inf, "beyond search range": SEARCH_LIMIT + 1, "not known": unknown}.get(limit["status"], limit["amount"])


def _percent(new, old):
    return round((new / old - 1) * 100, 1) if new is not None and old else None


def _effect(new, old):
    """What a change does to this hit. "no effect", "immune", "beyond search range" and "not known" are different answers."""
    same = all(new[k] == old[k] for k in ("total_taken", "overkill", "left", "largest_survived"))
    now, before = _size(new["largest_survived"]), _size(old["largest_survived"])
    if same or now == before == math.inf:
        return "no effect"
    if new["largest_survived"]["status"] != "exact":
        return new["largest_survived"]["status"]
    if old["largest_survived"]["status"] == "not known":
        return "not known"
    return "larger hit survived" if now > before else "smaller hit survived" if now < before else "too small to change the largest whole hit"


def _compare(c, h, base, changes):
    ranked, refused = [], []
    for change in changes:
        try:
            new = _answers(_add(c, change), h)
        except ValueError as exc:
            refused.append({"change": change, "reason": str(exc)})
            continue
        ranked.append({"change": _label(change), "price": change.get("price"), "effect_on_this_hit": _effect(new["this_hit"], base["this_hit"]),
                       "largest_hit_pct": _percent(new["this_hit"]["largest_survived"]["amount"], base["this_hit"]["largest_survived"]["amount"]),
                       "average_taken_pct": _percent(new["average_per_swing"]["average_taken"], base["average_per_swing"]["average_taken"]), **new})
    compared = [g["change"] for g in ranked]
    size, average = (lambda g: _size(g["this_hit"]["largest_survived"])), (lambda g: g["average_per_swing"]["average_taken"])
    top, low = max(map(size, ranked), default=0), min(map(average, ranked), default=0)
    note = "Only these changes were compared, in order of the largest hit of this kind you survive."
    if not ranked:
        note = "Nothing was compared. Pass the real offers you can get; a fixed list of amounts would not cost the same."
    elif any(g["price"] is None for g in ranked):
        note += " Not every price is known, so this is the size of the effect, not value for money."
    return {"compared": compared, "ranked": sorted(ranked, key=lambda g: (-size(g), g["this_hit"]["total_taken"], average(g))), "refused": refused, "note": note,
            "best_for_this_hit": [g["change"] for g in ranked if size(g) == top > _size(base["this_hit"]["largest_survived"], SEARCH_LIMIT)],
            "best_on_average": [g["change"] for g in ranked if average(g) == low < average(base)]}


def _by_damage_type(c, h):
    result = {t: _largest(c, {**h, "mix": {**dict.fromkeys(TYPES, 0), t: 1}}, False) for t in TYPES}
    result["chaos"]["note"] = ""                        # always empty, kept for the callers
    return result


def shown(amount):
    """The number for the page: 5 or 0.5% less, whichever is more, then down to a full 10, never below 0. The exact amount can be a few points too high.

    PoB rounds the damage that is left after resistances, so the error grows with them; the share covers that."""
    return max(0, math.floor(amount - max(5, amount * 0.005)) // 10 * 10)


def max_hits(character, penetration=None):
    """{type: largest whole hit of only that type that is survived, not deflected and not critical}. The amounts can be a few points too high; see shown()."""
    c = _read_character(character)
    return _by_damage_type(c, _read_hit({"amount": 0, "penetration": penetration or {}}, c["level"]))


def check(character, hit, changes=None):
    c = _read_character(character)
    h = _read_hit(hit, c["level"])
    result = _answers(c, h)
    result["max_hit"] = _by_damage_type(c, h)
    result["comparison"] = _compare(c, h, result, _list(changes or [], "changes"))
    result["notes"] = []                                # always empty, kept for the callers
    result["basis"] = {"evade_chance": GAME, "deflect_chance": GAME, "accuracy": GUESS if h["accuracy_given"] else POB,
                       "largest_survived": POB, "max_hit": POB, "average_per_swing": GUESS}
    return result


if __name__ == "__main__":
    # stdin: {"character": {...}, "hit": {...}, "changes": [...]}. JSON to stdout.
    try:
        request = _fields(json.load(sys.stdin), ("character", "hit", "changes"), "request")
        answer = check(request.get("character"), request.get("hit"), request.get("changes"))
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
        sys.exit(1)
    print(json.dumps(answer))
