"""What Home shows, where each resistance comes from, and why something goes wrong.

first(build)                                          what to fix first, resistances and needs, within seconds
upgrades(build, sort="plan", boss=None, wait=True)    the same and the one list of gearplan.steps(), never a list of its own
resists(build, quick=False)                           every resistance by source; quick leaves out what the list changes
why(topic, build, answers=None, wait=True)            dying, low_damage, bosses_slow, mana, currency, next_step
build is the path of a Path of Building XML, {"path", "level", "area_level"} or a gearplan.Snapshot. boss is {"name", "level"}.

The build is read once (gearplan.Snapshot) and every part of an answer comes from that copy. wait=False answers at once and says in `waiting` what is still measured.
The sort buttons only move steps that do not depend on each other. Monster numbers and defence formulas come from enemies.py and defcheck.py (class Outside). Nothing here asks the network or changes a build.
"""
import importlib
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import gearplan
import stage
from gearplan import SLOTS, called, lacking, link, listed, short

ELEMENTS = ("fire", "cold", "lightning", "chaos")
ELEMENTAL = ELEMENTS[:3]
GOAL = gearplan.CAP
SORTS = ("plan", "value", "gain", "cheap")
TOPICS = ("dying", "low_damage", "bosses_slow", "mana", "currency", "next_step")
NO_SKILL = "The file has no main skill I can measure"
RESISTANT = {"fire": 50, "cold": 50, "lightning": 50, "chaos": 0}      # Path of Building's own pinnacle preset, not a measured boss


def percent(new, old):
    return (new / old - 1) * 100 if old else 0.0


def number(x):
    return f"{x:,.0f}" if abs(x) >= 100 or float(x).is_integer() else f"{x:.1f}"


class Outside:
    """The only door to defcheck.py and enemies.py. When one cannot be used, `lacks` says so and the notes repeat it."""
    NEEDS = {"enemies": ("monster",), "defcheck": ("evade_chance", "max_hits", "shown", "MONSTER_ACCURACY")}

    @classmethod
    def lacks(cls, name):
        """None, or why this file can't be used."""
        try:
            module = importlib.import_module(name)
        except Exception as problem:            # a broken neighbour must cost its own advice only
            return f"{name}.py could not be loaded ({type(problem).__name__})."
        gone = [n for n in cls.NEEDS[name] if not hasattr(module, n)]
        return f"{name}.py doesn't offer {', '.join(gone)}." if gone else None

    @classmethod
    def boss(cls, chosen):
        """([(words, resistances)] of a chosen boss at its level, or None, and why not). Versions that resist differently are all listed."""
        both = " So both cases are shown: an enemy without resistance and one with 50%."
        if not chosen or not chosen.get("name") or not chosen.get("level"):
            return None, "No boss was chosen." + both
        gone = cls.lacks("enemies")
        if gone:
            return None, gone + both
        import enemies
        try:
            level = int(chosen["level"])
            found = enemies.monster(chosen["name"], level, variant=chosen.get("variant"))
        except (ValueError, TypeError) as problem:
            return None, f"{str(problem).rstrip('.?')}." + both
        cases = {}
        for v in found["choices"] or [found]:
            cases.setdefault(tuple(v["resist_capped"][e] for e in ELEMENTS), v)
        name = f"{found['name']} at level {level}"
        return [(name + (f" ({', '.join(v['where']) or v['id']})" if len(cases) > 1 else ""), dict(zip(ELEMENTS, r))) for r, v in cases.items()], None

    @classmethod
    def evade(cls, evasion, area_level):
        if cls.lacks("defcheck"):
            return None
        import defcheck
        return defcheck.evade_chance(evasion, defcheck.MONSTER_ACCURACY[area_level - 1])

    @staticmethod
    def about(amount):
        """A biggest hit as every page shows it."""
        import defcheck
        return defcheck.shown(amount)

    @classmethod
    def max_hits(cls, stats):
        """{type: {"amount", "status", "note", "at_least"?}}: the biggest single hit survived from full life, without penetration. {} when it can't be worked out."""
        if cls.lacks("defcheck"):
            return {}
        import defcheck
        try:
            return defcheck.max_hits({"life": max(1, int(stats["LifeUnreserved"])), "energy_shield": int(stats["EnergyShield"]), "armour": int(stats["Armour"]),
                                       "resist": {e: int(stats[e.title() + "ResistTotal"]) for e in ELEMENTS}, "max_resist": {e: int(stats[e.title() + "ResistMax"]) for e in ELEMENTS}})
        except ValueError:
            return {}


# ---------------------------------------------------------------- the build
def missing(stats, element):
    return max(0, GOAL - stats[element.title() + "ResistTotal"])


def stands(b, element):
    """The goal of this stage and how far he is: the one rule of stage.py."""
    return stage.resist_words(element, b.stats[element.title() + "Resist"], b.level, b.about["area_level"], b.stats.get("ChaosInoculation"))


def place(b):
    return b.about["stage"].split(",")[0]


def unmet(b):
    """What must be right before any number means much, in words. Shown first everywhere. What only the game can tell stands in to_check()."""
    return ([NO_SKILL + "."] if not b.main else []) + [line for line in b.unusable if not line.startswith("No main attack")] + [f"Path of Building could not read your {called(s)}. It is not in any number here, and there is no advice for it." for s in b.unread]


def to_check(b):
    """What he has to look up in the game, because the file cannot tell."""
    found = stage.spirit(b.facts)
    return [found["text"]] if found and not found["sure"] else []


def needs(b):
    """What is missing, before any step is known. A build without a main skill is not graded."""
    out = []

    def put(id, problem, why, name, slot=None):
        out.append({"id": id, "rank": len(out) + 1, "slot": slot, "art": {"kind": "stat", "name": name}, "problem": problem, "why": why, "best": None, "options": [], "score": {"help": 0, "price": None, "value": None}})
    if not b.main:
        put("main-skill", NO_SKILL + ".", "Without one I can't tell what makes you stronger. Choose your main skill in Path of Building, or load your character again.", "skill")
    for what, n in [*gearplan.gaps(b.facts).items(), *((w, n) for w, n in short(b.stats).items() if w == "Spirit")]:
        if what == "Spirit":
            found = stage.spirit(b.facts)
            put("spirit", f"Your skills reserve {found['short'] or n} more Spirit than you have." if found["sure"] else "Check your Spirit in the game.",
                f"{found['text']} " + ("You can't keep all of these buffs on. Choose what to turn off." if found["sure"] else "If it is not enough, choose what to turn off."), "spirit")
        else:
            users = [s for s, w in lacking(b.facts) if w == what and s in b.gear]
            put("attribute-" + what[:3], f"You need {n} more {what}.", f"You can't use your {listed(called(s, b.gear[s]['base']) for s in users)} without it. The numbers count them as usable, but the game won't: an item's own bonus doesn't count." if users else "Your gems need it.", what.lower(), users[0] if users else None)
    for e in ELEMENTAL:
        gap, now = missing(b.stats, e), b.stats[e.title() + "Resist"]
        if gap and stands(b, e)["goal"] is None:
            put("resist-" + e, f"Your {e} resistance is {now:.0f}%.", f"{stands(b, e)['say']} Raise your lowest resistance when you can.", e)
        elif gap:
            put("resist-" + e, f"You need {gap:.0f}% more {e} resistance.", f"You have {now:.0f}% and the goal is {GOAL}%. {e.title()} hits do {(100 - now) / (100 - GOAL):.1f} times the damage they would do at {GOAL}%.", e)
    return out


def enemy_cases(boss):
    """([(words, resistances)], why there is no single boss)"""
    known, why_ = Outside.boss(boss)
    return (known, None) if known else ([("an enemy with 50% elemental resistance", RESISTANT), ("an enemy without resistance", dict.fromkeys(ELEMENTS, 0))], why_)


def file_notes(b):
    out = [] if b.facts.get("quest_rewards") or b.level < 60 else ["This file shows no campaign rewards. They can add up to 15% to each elemental resistance and 100 Spirit, so your real numbers may be higher."]
    return out + [f"Your {called(s, g['base'])}: Path of Building doesn't count \"{line}\"." for s, g in b.gear.items() if s in SLOTS for line in gearplan.rows(g.get("not_counted_by_pob"))[:1]]


@gearplan.answered
def beginning(snap, boss=None):
    """What is known before any step is checked: what to fix first, the resistances by source and the needs."""
    b = gearplan.Build(snap)
    cases, why_both = enemy_cases(boss)
    return b.head() | {"items": needs(b), "partial": True, "area_level": b.about["area_level"], "area_known": b.about["area_known"], "penalty": b.about["penalty"], "first": unmet(b), "check": to_check(b), "words": b.words, "resists": sources(b), "rule": gearplan.RULE, "enemy_steps": b.enemy,
                       "enemy": {"shown": [{"name": name, "resist": resist} for name, resist in cases], "why": why_both, "source": "note" if why_both else "game data"},
                       "notes": [n for n in [b.about["penalty"]["why"], None if b.about["area_known"] else b.about["area_why"], *b.warnings, *file_notes(b)] if n] + [f"Some advice is missing: {x}" for x in map(Outside.lacks, Outside.NEEDS) if x],
                       "together": None, "keep": {}, "waiting": None}


# ---------------------------------------------------------------- the list
def first(build, sort="plan", boss=None):
    """The early part of upgrades() alone. Show it at once, then ask for upgrades(): the engine work done here is kept for it."""
    got = beginning(build, boss)
    if not got["ok"]:
        raise ValueError(got["why_unknown"])
    return got | {"sort": sort}


def shown(step, rank):
    """One step of gearplan.py in the shape of a row on Home."""
    cost, points = step["cost"], step.get("points")
    cost = {"amount": points, "currency": "passive points", "text": f"{points} passive point{'s' * (points > 1)}"} if points else None if cost.get("exalted") is None else {"amount": cost["exalted"], "currency": "Exalted Orb"} | cost
    option = {"kind": step["kind"], "title": step["title"], "why": step["why"], "steps": step["steps"], "chance": None if step["kind"] == "buy" else 1.0, "cost": cost, "effects": step["effects"], "breaks": [f"Costs {x}." for x in step["losses"]] + [f"Worse: {x}." for x in step["small"]] + [f"You give up: {x}." for x in step["gives_up"]],
              "risk": "none", "links": step["links"], "action": step["action"], "why_unknown": step["cost"].get("why_unknown"), "free": step["free"]} | {k: step[k] for k in ("aim", "stand_in", "gem", "runes", "gives_up") if k in step}
    return {"id": step["id"], "rank": rank, "step": step["step"], "needs": step["needs"], "slot": step["slot"], "art": step["art"], "problem": step["title"], "why": step["why"], "best": option, "options": [option], "score": score(step)}


def score(step):
    price = 0 if step["free"] else step["cost"].get("exalted")
    return {"help": step["worth"], "price": price, "value": None if price is None else round(step["worth"] / (1 + price), 2)}


def ordered(steps, sort):
    """The plan's own order, or another one in which every step still comes after those it needs. An unknown price is never treated as cheap."""
    key = {"plan": lambda s: s["step"], "gain": lambda s: (-s["worth"], s["step"]), "cheap": lambda s: (score(s)["price"] is None, score(s)["price"] or 0, s["step"]), "value": lambda s: (score(s)["value"] is None, -(score(s)["value"] or 0), s["step"])}[sort]
    left, out = list(steps), []
    while left:
        done = {s["id"] for s in out}
        pick = min((s for s in left if done.issuperset(s["needs"])), key=key)
        left.remove(pick)
        out.append(pick)
    return out


def upgrades(build, sort="plan", boss=None, wait=True):
    """What to fix first and the one list. wait=False leaves out what is still measured and says so in `waiting`: ask again."""
    if sort not in SORTS:
        raise ValueError("sort must be " + ", ".join(SORTS))
    try:
        snap = gearplan.Snapshot.of(build)
    except gearplan.Unmeasured as problem:
        raise ValueError(str(problem)) from None
    out = beginning(snap, boss, wait=wait)
    if not out["ok"]:
        raise ValueError(out["why_unknown"])
    if not out["measured"]:
        area = snap.about
        return {"ok": True, "items": [], "partial": True, "sort": sort, "level": snap.level, "area_level": area["area_level"], "area_known": area["area_known"], "penalty": area["penalty"], "first": [], "check": [], "resists": None, "notes": area["notes"], "together": None, "keep": {}, "enemy": None,
                "waiting": out["why_unknown"], "working": out["working"]}
    todo = gearplan.steps(snap, wait=wait)
    out["sort"] = sort
    if not todo["ok"] or not todo["measured"]:
        return out | {"waiting": "Your next steps are still being measured." if todo.get("working") else None, "notes": out["notes"] + ([] if todo.get("working") else [todo["why_unknown"]])}
    rows = ordered(todo["steps"], sort)
    notes = ["The numbers belong to the plan's own order. In another order each step gives a little more or less, and the end is the same."] if [s["step"] for s in rows] != sorted(s["step"] for s in rows) else []
    return out | {"items": [shown(s, n) for n, s in enumerate(rows, 1)], "partial": False, "none": todo["none"], "keep": todo["keep"], "notes": out["notes"] + todo["notes"] + notes,
                  "together": todo["after"] and {"text": f"All of it: {todo['cost']['text']}. {todo['after']['text']}", "cost": todo["cost"], **{k: todo["after"][k] for k in ("effects", "still_missing")}}, "resists": sources(gearplan.Build(snap), todo)}


# ---------------------------------------------------------------- resistances
def resists(build, quick=False):
    """Every resistance by source. The parts always add up to the engine's uncapped total. quick: without what the list changes."""
    return first(build)["resists"] if quick else upgrades(build)["resists"]


def sources(b, todo=None):
    """todo: the finished list, or None while it is worked out."""
    owners, out = {str(g["id"]): s for s, g in b.gear.items() if g.get("id")}, {}
    for e in ELEMENTS:
        row, worn, other = b.facts["resist"][e], {}, []
        for part in gearplan.rows(row["rows"]):
            source = part["source"].split(":")
            slot = owners.get(source[1]) if source[0] == "Item" else None
            if slot in SLOTS:
                worn[slot] = worn.get(slot, 0) + part["value"]
            else:
                other.append({"name": source_name(part, source, b), "amount": part["value"], "source": "engine"})
        rest = row["total"] - sum(worn.values()) - sum(x["amount"] for x in other)
        if abs(rest) > 1e-6:
            other.append({"name": "Multipliers and rounding", "amount": round(rest, 2), "source": "engine"})
        change = next((x for x in (todo or {}).get("after", {}).get("effects", ()) if x["stat"] == e), None) if todo and todo.get("after") else None
        by = [s["title"] for s in (todo or {}).get("steps", ()) if any(x["stat"] == e and x["good"] for x in s["effects"])]
        out[e] = {"now": row["now"], "uncapped": row["total"], "cap": row["cap"], **stands(b, e), "after": {"value": change["after"], "by": listed(by) if by else "the whole list"} if change else None,
                  "from": [{"slot": s, "item": gearplan.title(b.gear[s]), "base": b.gear[s]["base"], "amount": worn[s]} for s in SLOTS if s in worn],
                  "other": round(row["total"] - sum(worn.values()), 2), "other_from": other, "source": "engine"} | ({"not_counted": f"Your {listed(called(s) for s in b.unread)} could not be read, so this total leaves it out."} if b.unread else {})
        if not change:
            out[e]["why_unknown"] = "Not worked out yet." if todo is None and row["total"] < GOAL else "Nothing to fix." if row["total"] >= GOAL or e == "chaos" else "No step in the list changes it."
    return out


def source_name(part, source, b):
    if source[0] == "Base":
        return f"Penalty in {place(b)}" if part["value"] == b.about["penalty"]["used"] else "Base value"
    if part.get("quest"):
        return "Quest reward: " + part["name"]
    if source[0] == "Tree":
        return "Passive: " + (part.get("name") or "unknown")
    return {"Item": "Jewel, flask or charm", "Skill": "Skill", "Config": "Setting in Path of Building", "Custom": "Setting in Path of Building", "Quest": "Quest reward"}.get(source[0], source[0])


# ---------------------------------------------------------------- why
QUESTIONS = {
    "killed_by": ("What does the Death Summary show as the biggest damage type?", ["physical", "fire", "cold", "lightning", "chaos", "don't know"]),
    "how": ("How did you die?", ["one hit", "many hits", "could not move", "after the rare died", "don't know"]),
    "area_level": ("What area level was it? A tier 1 map is 65.", None),
    "where": ("Where does it happen?", ["packs", "rares", "bosses", "everywhere"]),
    "shock": ("Do normal enemies show the shock icon when you hit them?", ["yes", "no", "don't know"]),
    "rods": ("How many Lightning Rods are under the boss when you start shooting?", ["0 to 3", "4 or 5", "6 or more"]),
    "boss": ("Which boss, and at what area level?", None),
    "mana_jewel": ("Do you have a jewel that recovers mana when you kill?", ["yes", "no", "don't know"]),
    "budget": ("How many Exalted Orbs can you spend?", None),
    "spends": ("Where does most of your currency go?", ["crafting", "buying gear", "I don't find much", "don't know"]),
}
ASKS = {"dying": ("killed_by", "how", "area_level"), "low_damage": ("where", "shock", "boss"), "bosses_slow": ("rods", "boss"), "mana": ("where", "mana_jewel"), "currency": ("spends", "budget"), "next_step": ("budget",)}
UNKNOWN = (None, "", "don't know")
ONLY_WITH = {"rods": ("Lightning Rod",), "shock": ("Herald of Thunder", "Innervate")}      # a question about one skill is asked only when the build uses it


def uses(b, *skills):
    return [n for n in skills if b.gem(n) and any(g["enabled"] for g in b.skills if any(x["name"] == n for x in g["gems"]))]


def why(topic, build, answers=None, wait=True):
    """Causes with their evidence. The build alone never proves what happened in a fight, so it gives "possible" at most there."""
    if topic not in TOPICS:
        raise ValueError("topic must be one of " + ", ".join(TOPICS))
    said = {k: v for k, v in (answers or {}).items() if v not in UNKNOWN}
    for key in ("area_level", "budget"):
        if key in said:
            try:
                said[key] = float(said[key])
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be a number") from None
    if "area_level" in said and not (isinstance(build, dict) and build.get("area_level")):
        build = (build if isinstance(build, dict) else {"path": build}) | {"area_level": max(1, min(100, int(said["area_level"])))}
    snap = gearplan.Snapshot.of(build)
    boss = said.get("boss") if isinstance(said.get("boss"), dict) else None
    up = upgrades(snap, boss=boss, wait=wait)
    if up["resists"] is None:                       # nothing is measured yet
        return {"topic": topic, "first": [], "ask": None, "causes": [], "notes": up["notes"], "enemy": None, "partial": True, "waiting": up["waiting"]}
    b = gearplan.Build(snap)
    ask_for = [{"id": q, "text": QUESTIONS[q][0], "choices": QUESTIONS[q][1]} for q in ASKS[topic] if q not in (answers or {}) and (q not in ONLY_WITH or uses(b, *ONLY_WITH[q]))][:3]
    if not b.main and topic in ("low_damage", "bosses_slow", "mana"):
        causes, ask_for = [cause(NO_SKILL, "likely", ["So I can't judge damage or mana. Choose your main skill in Path of Building, or load your character again."])], []
    else:
        causes = {"dying": dying, "low_damage": low_damage, "bosses_slow": bosses_slow, "mana": mana, "currency": currency, "next_step": next_step}[topic](b, up, said)
    place = {"likely": 0, "possible": 1, "ruled out": 2}
    causes.sort(key=lambda c: place[c["sure"]])
    return {"topic": topic, "first": up["first"], "ask": ask_for or None, "causes": causes, "notes": up["notes"], "enemy": up["enemy"], "partial": up["partial"], "waiting": up["waiting"]}


def cause(title, sure, because, fix=(), links=()):
    return {"title": title, "sure": sure, "because": because, "fix": [o for o in fix if o][:4], "links": list(links)}


def with_effect(up, *stats):
    """The steps of the list that improve one of these."""
    return [i["best"] for i in up["items"] if i["best"] and any(e["stat"] in stats and e["good"] for e in i["best"]["effects"])]


def hit_words(kind, found):
    """The biggest hit survived, in words. Without a number it is said to be unknown."""
    if not found or found["status"] == "not known" and not found.get("at_least"):
        return f"The biggest {kind} hit you survive is not known."
    if found["amount"] is not None:
        return f"From full life you survive one {kind} hit of about {number(Outside.about(found['amount']))}, if nothing penetrates your resistance."
    if found.get("at_least"):
        return f"The biggest {kind} hit you survive is not known exactly: at least about {number(Outside.about(found['at_least']))}, if nothing penetrates your resistance."
    return f"The calculation says {kind} hits do nothing to you ({found['status']}). Something in the game can still get past that."


def dying(b, up, said):
    s, out, by, how = b.stats, [], said.get("killed_by"), said.get("how")
    immune = s.get("ChaosInoculation")
    by_mana = stage.mana_first(s, [by] if s.get((by or "").title() + "MaximumHitTaken") else None)
    by_mana = by_mana == "all" or by_mana and not immune
    biggest = None if by == "chaos" and immune else hit_words(by, Outside.max_hits(s).get(by)) if by else None
    recap = link("How to read the Death Summary", "help", "death-summary")
    for e in ELEMENTAL:
        now = s[e.title() + "Resist"]
        goal = stands(b, e)["goal"]
        if missing(s, e):
            sure = "likely" if by == e else "possible"
            out.append(cause(f"Your {e} resistance is too low", sure, [f"You have {now:.0f}%. {e.title()} hits do {(100 - now) / (100 - GOAL):.1f} times what they do at {GOAL}%." + ("" if goal else " The campaign has no goal yet; maps ask for that much.")]
                             + ([f"You said {by} did the most damage" + (", which fits." if by == e else ", so this gap was not the main reason. It can have added to it.")] if by else ["The file can't show which damage killed you."]), with_effect(up, e), [recap]))
        else:
            out.append(cause(f"Your {e} resistance is too low", "ruled out" if b.about["area_known"] else "possible", [f"It is {now:.0f}%, which is {'the goal' if goal else 'what maps ask for'}." + ("" if b.about["area_known"] else " That is unlikely to be it, but I had to guess your area.")]))
    chaos = s["ChaosResist"]
    if immune and by == "chaos":
        out.append(cause("Chaos damage", "ruled out", [stage.CHAOS_IMMUNE, "Check the damage type in the Death Summary."]))
    elif not immune and (by == "chaos" or chaos < 30):
        out.append(cause("Chaos damage", "likely" if by == "chaos" and chaos < 60 else "possible", [f"Your chaos resistance is {chaos:.0f}%." + (" You said chaos did the most damage." if by == "chaos" else "")], with_effect(up, "chaos")))
    low, high = (1600, 2000) if b.level < 75 else (2000, 2500) if b.level < 85 else (2500, 3000) if b.level < 90 else (2800, 4000)
    pool, one = s["Life"] + s["EnergyShield"], how == "one hit"
    text = f"Life and energy shield together are {number(pool)}. The target in my notes for your level is {number(low)} to {number(high)}."
    out.append(cause("Too little life and energy shield", "likely" if one and pool < low and not by_mana else "possible", [text + (" Your mana takes damage before your life, so these two alone do not show what you survive." if by_mana else "")] + ([biggest] if biggest else []) + (["You said one hit did it. Evasion doesn't help once a hit lands."] if one else []), with_effect(up, "life", "energy_shield")))
    area = said.get("area_level")
    evade = Outside.evade(s["Evasion"], max(1, min(100, int(area)))) if area else s.get("EvadeChance")
    text = f"You evade about {evade:.0f}% of hits" + (f" at area level {area:.0f}." if area else " in Path of Building's comparison.") if evade is not None else f"Your evasion is {number(s['Evasion'])}."
    builds_on, _ = stage.defence(b.facts, b.about["area_level"])
    if builds_on != "evasion":
        text += f" You {'build on ' + builds_on if builds_on else 'do not build on evasion alone'}, so there is no evasion goal for you."
        out.append(cause("You get hit too often", "possible", [text, "Fewer hits still help: fight from range, and do not stand in packs."]))
    else:
        out.append(cause("You get hit too often", "likely" if how == "many hits" and (evade or 0) < 50 else "possible", [text, "Fifty to sixty percent is a sensible target." if not one else "Evading that hit would have saved you, but evasion doesn't make a hit smaller."], with_effect(up, "evasion")))
    charms = "The file can't show whether you were frozen or stunned."
    out.append(cause("You were frozen or stunned", "likely" if how == "could not move" else "possible", ["You said you could not move." if how == "could not move" else charms, "A Thawing Charm ends freeze and a Stone Charm helps against stun."], links=[link("Charms", "gear", "Charm 1")]))
    out.append(cause("An explosion or bad ground after the kill", "likely" if how == "after the rare died" else "possible", ["You said the rare was already dead." if how == "after the rare died" else "Only you can see this. Nothing in the file shows it.", "Step away from a rare as it dies. Evasion doesn't stop ground damage."], links=[recap]))
    return out


def enemy_cause(b, up, said):
    title = "The enemy resists your damage"
    if up["enemy"]["why"]:
        return cause(title, "possible", [f"Damage per second against {b.enemy}: {number(b.stats['TotalDPS'])}.", up["enemy"]["why"], "I don't suggest penetration or Exposure until the boss and its resistance are known. Penetration stops at zero resistance. Exposure can go below zero."])
    # The engine says how much the resistance costs this build, its own penetration included.
    shown = [(e["name"], e["resist"]) for e in up["enemy"]["shown"]]
    try:
        plain, *against = [gearplan.ask(b.path, "plan_damage", resist=r)["dps"] for r in [dict.fromkeys(ELEMENTS, 0)] + [r for _, r in shown]]
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return cause(title, "possible", ["Path of Building stopped before this was checked."])
    lost = [-percent(x, plain) for x in against]
    lines = [f"{name}: " + ", ".join(f"{v}% {e}" for e, v in r.items()) + f" resistance. You do {number(x)} damage per second, {'about the same as' if abs(l) < 1 else f"{abs(l):.0f}% {'less' if l > 0 else 'more'} than"} without it." for (name, r), x, l in zip(shown, against, lost)]
    return cause(title, "likely" if min(lost) >= 20 else "possible", lines + (["That is unlikely to be the reason, unless a map modifier adds resistance."] if max(lost) < 5 else []))


def slot_cause(b, up, slot):
    """What the list says about this slot."""
    noun = called(slot, b.gear.get(slot, {}).get("base"))
    fix = [i["best"] for i in up["items"] if i["slot"] == slot and i["best"]]
    if fix:
        gain = next((percent(e["after"], e["before"]) for e in fix[0]["effects"] if e["stat"] == "dps"), 0)
        return cause(f"Your {noun} is behind", "likely" if gain >= 15 else "possible", [fix[0]["why"]], fix)
    if slot not in b.gear:
        return None
    return cause(f"Your {noun} is behind", "possible", [up["waiting"] or f"Unlikely: {up['keep'].get(slot) or 'it is not among the next steps.'}"])


def setup_causes(b, up):
    out = []
    for (slot, name), (need, have) in lacking(b.facts).items():
        if slot not in b.gear:
            continue
        out.append(cause("You don't meet the requirement of something you wear", "likely", [b.cannot_use(slot)],
                         [i["best"] for i in up["items"] if any(name in x for x in [i["problem"]])]))
    hit = b.stats.get("HitChance")
    if hit is not None and hit < 100:                # spells and sure hits never miss
        out.append(cause("Your attacks miss", "likely" if hit < 85 else "possible", [f"Path of Building gives a {hit:.0f}% chance to hit an enemy of its own choice." + (" So this is unlikely to be it." if hit >= 95 else "")], with_effect(up, "dps") if hit < 95 else ()))
    return out


def low_damage(b, up, said):
    shock, lives_on_it = said.get("shock"), uses(b, "Herald of Thunder", "Innervate")
    other = [i["best"] for i in up["items"] if i["best"] and i["best"]["kind"] in ("gem", "passive", "rune", "quality") and i["best"] in with_effect(up, "dps")]
    return [c for c in setup_causes(b, up) + [
        slot_cause(b, up, "Weapon 1"), slot_cause(b, up, "Weapon 2"),
        cause("Enemies are rarely shocked", "likely" if shock == "no" else "ruled out" if shock == "yes" else "possible", ["You said normal enemies don't show the shock icon." if shock == "no" else "You said enemies do get shocked." if shock == "yes" else "The file can't show how often you shock."]
              + ([f"{listed(lives_on_it)} need{'s' * (len(lives_on_it) == 1)} shock."] if lives_on_it else []), links=[link("Shock", "word", "shock")]) if lives_on_it or shock else None,
        cause("There are better gems, runes or passives", "possible", [up["waiting"] or ("Each step is measured with the ones before it done." if other else "Unlikely: the list has none that adds damage now.")], other),
        enemy_cause(b, up, said)] if c]


def bosses_slow(b, up, said):
    rods, out = said.get("rods"), []
    if uses(b, "Lightning Rod"):
        text = {"0 to 3": "You said there are three or fewer.", "4 or 5": "You said four or five. About six is a sensible habit.", "6 or more": "You said six or more, which is enough."}.get(rods, "The file can't show how you fight.")
        then = [f"then {n}" for n in uses(b, "Electrocuting Arrow", "Voltaic Mark")]
        out.append(cause("Too few Lightning Rods under the boss", {"0 to 3": "likely", "6 or more": "ruled out"}.get(rods, "possible"), [text, f"Place the rods first, {', '.join([*then, f'then use {b.main}'])}."], links=[link("Lightning Rod", "skill", "Lightning Rod")]))
    return [c for c in out + setup_causes(b, up) + [slot_cause(b, up, "Weapon 1"), enemy_cause(b, up, said), cause("You must stop attacking to dodge", "possible", ["The file can't show this. Path of Building counts as if you never stop."])] if c]


def mana(b, up, said):
    s, out, where = b.stats, [], said.get("where")
    pool, regen, cost, rate = s.get("ManaUnreserved", 0), s.get("ManaRegenRecovery", 0), s.get("ManaCost", 0), s.get("Speed", 0)
    drain = cost * rate - regen
    if cost:
        lasts = pool / drain if drain > 0 else None
        text = f"One use costs {cost:.0f} mana. At {rate:.1f} {b.words['a_second']} that is {number(cost * rate)} a second, and you regenerate {number(regen)}."
        out.append(cause("Your main skill costs more than you recover", "likely" if lasts and lasts < 10 else "possible" if lasts else "ruled out",
                         [text, f"A full {number(pool)} mana lasts about {lasts:.0f} second{'s' * (round(lasts) != 1)} without flask or kills." if lasts else "Regeneration alone pays for it."],
                         with_effect(up, "mana_cost")))
    else:
        out.append(cause("Your main skill costs more than you recover", "possible", ["The file doesn't show a mana cost for your main skill."]))
    jewel = said.get("mana_jewel")
    out.append(cause("Nothing gives mana back when you kill", "ruled out" if jewel == "yes" else "possible" if where == "bosses" else "likely" if jewel == "no" and where else "possible",
                     ["A lone boss gives no kills, so this can't help there. A better flask or a cheaper skill can." if where == "bosses" else "You have a jewel for it." if jewel == "yes" else "A jewel with \"recover 2% of maximum mana on kill\" is the usual cheap fix for packs. I haven't checked your jewels."]))
    reserved = s.get("Mana", 0) - pool
    out.append(cause("Buffs reserve your mana", "likely" if reserved > 0.3 * s.get("Mana", 1) else "possible" if reserved > 0 else "ruled out", [f"{number(reserved)} of {number(s.get('Mana', 0))} mana is reserved." if reserved > 0 else "None of your mana is reserved."]))
    out.append(cause("Your mana flask is old", "possible", ["Compare it with the best flask for your level. The numbers here don't include flasks."], links=[link("Flasks", "gear", "Flask 2")]))
    return out


def currency(b, up, said):
    spends = said.get("spends")
    cheap = sorted((o for i in up["items"] for o in i["options"] if o["cost"] and o["cost"]["currency"] == "Exalted Orb" and not o["free"]), key=lambda o: o["cost"]["amount"])
    return [cause("Crafting eats your currency", {"crafting": "likely", None: "possible"}.get(spends, "ruled out"), ["You said most of it goes into crafting." if spends == "crafting" else "The file can't show what you spend." if not spends else "You said it goes elsewhere.", "Set a limit before you start. When you reach it, buy the item."], links=[link("Craft", "craft")]),
            cause("You pay for upgrades that do little", {"buying gear": "likely", None: "possible"}.get(spends, "ruled out"), ["You said most of it goes into buying gear." if spends == "buying gear" else "The file can't show what you paid." if not spends else "You said it goes elsewhere."]
                  + ([f"Your cheapest priced fix costs about {cheap[0]['cost']['text']}."] if cheap else []), affordable(cheap, said)),
            cause("You find too little", {"I don't find much": "likely", None: "possible"}.get(spends, "ruled out"), ["The file can't show your income. The farming page can compare maps."], links=[link("Farming", "farming")])]


def affordable(options, said):
    budget = said.get("budget")
    return [o for o in options if budget is None or o["free"] or o["cost"] and (o["cost"]["currency"] != "Exalted Orb" or o["cost"]["amount"] <= budget)]


def next_step(b, up, said):
    out = []
    for i in up["items"]:
        fix = affordable(i["options"], said)
        if len(out) < 3 and (fix or i["id"] == "main-skill"):
            out.append(cause(i["problem"], "likely", [i["why"]], fix))
    if out:
        return out
    left = [i["problem"] for i in up["items"]]
    return [cause("Nothing fits your budget" if left else "Nothing cheap or realistic clearly helps now", "possible", [up["waiting"] or ("Still open: " + " ".join(left[:3]) if left else "I tried attributes, gems, runes, gear, quality and passives. That can't promise you won't die.")], links=[link("Farming", "farming")])]
