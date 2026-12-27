"""Where the character stands, how to earn without needless risk, and what may have killed him.

report(build, players=[], boss=None, part=None)
                             rows: yours, the guide stage, what is asked for, pasted player builds, a status and a sentence
                             part="first" makes one engine run at most and answers with what is known; "pending" says what the full call adds
                             boss is a name from "bosses", or {"name", "level"} for another level of the same fight
farming(build, confirmed=()) what to do now, what he has to confirm first, next, later and not for him. confirmed = ids he ticked off
death(answers)               likely, possible and ruled-out causes from the Death Summary. Nothing is ever called proved

build is a path or {"path", "area_level"}. stage.py prepares it: one penalty, one truth about what is unusable. A cell is {"value", "source", ...};
unknown is None plus "why_unknown". All builds are measured with HIS settings against the same enemy. Monsters and hits survived come through
Reference, prices through Prices: the only places that touch enemies.py, defcheck.py and rates.py.
A row has a status (behind, about right, ahead) when something is really needed, or is compared (below, near, above) with the guide's plan at his
level, never both. An open problem does not blank a row: the rows it changes say "may be lower in the game".
What never happens here: "safe" from numbers alone, a verdict on damage from monster life, a comparison with a guide of another class or skill, or
a goal made from the example hit.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import live
import stage
from stage import FAILED, Pending, problem, usual_area

GUIDES = HERE.parent / "guides"      # empty in this version
FARMING = HERE / "farming.json"
ELEMENTS = ("fire", "cold", "lightning")
TYPES = ("physical",) + ELEMENTS + ("chaos",)
NEAR = 10                 # levels. Further apart, correcting for level would be a guess
BEHIND, AHEAD = 0.9, 1.25  # own marks: within 10% below and 25% above counts as about right
SERIES = 12               # most saved levels measured for the chart
AT_ONCE = 4               # farms offered for confirmation at a time
REPEAT_LEVELS = {"The Arbiter of Ash": 82, "The Arbiter of Divinity": 82}   # the repeatable fights, notes: atlas
MANA_GOAL = 30            # seconds. Own mark: after that a mana flask has had its turn, and a longer fight says more about damage than about mana
TOO_LONG = {"rare_seconds": 180, "boss_seconds": 600}      # own mark: when even the short end takes longer, the damage is too low for an estimate
TOO_WEAK = "Your damage is too low to estimate how long this fight takes."
LANDS_ON = "a monster of your area without resistance"
LIFE_PER_LEVEL = 12
# One example hit: 7 times base monster damage, near the bigger slams that notes: bosses lists at level 79. Own illustration. It is never a goal,
# never a grade and never decides anything: listed boss attacks go up to 27,461.
EXAMPLE = 7


class Reference:
    """The one adapter around enemies.py and defcheck.py. A missing or changed file gives None, never a crash or a guess."""
    PROBLEMS = (ImportError, OSError, LookupError, TypeError, ValueError, AttributeError, ArithmeticError)

    def area(self, level):
        try:
            import enemies
            found = enemies.area(level)
            life = lambda kind: tuple(found["typical"][kind][k] for k in ("life_low", "life", "life_high"))
            return {"level": level, "rare": life("rare"), "boss": life("map_boss"), "damage": found["base"]["damage"], "accuracy": found["base"]["accuracy"]}
        except self.PROBLEMS:
            return None

    def example(self, level):
        found = self.area(level)
        return round(EXAMPLE * found["damage"]) if found else None

    def bosses(self, area=80):
        """Bosses to choose from, each with the levels its fight is known to have."""
        try:
            import enemies
            rows = {}
            for b in enemies.resist_table(area, "fire")["rows"]:
                rows.setdefault(b["name"], {"name": b["name"], "kind": b["kind"], "levels": set()})["levels"].update(b["own_levels"])
            for name in REPEAT_LEVELS.keys() & rows.keys():
                rows[name]["levels"].add(REPEAT_LEVELS[name])
            return [b | {"levels": sorted(b["levels"])} for b in rows.values()]
        except self.PROBLEMS:
            return []

    def boss(self, name, area, level=None):
        """A map boss scales with its area. For a fixed fight use only a known version."""
        row = next((b for b in self.bosses() if b["name"] == name), None)
        out = {"name": str(name)[:60], "level": None, "label": None, "versions": [], "life": None, "resist": None, "why_unknown": None}
        if not row or not row["levels"]:
            return out | {"why_unknown": "No data for this boss. Choose a listed fight."}
        own, chosen = row["levels"], stage.area_number(level)
        repeat = REPEAT_LEVELS.get(name)
        def label(n):
            return f"{'Repeat' if n == repeat else 'Quest'} fight (area level {n})" if repeat else f"Area level {n}"
        if row["kind"] in ("map", "deadly map"):
            if level is None:
                chosen = max(area, own[0])
            elif chosen is None or chosen < own[0]:
                return out | {"why_unknown": "No data for this fight at that level."}
        else:
            if len(own) > 1:
                out["versions"] = [{"level": n, "label": label(n)} for n in own]
                if chosen not in own:
                    return out | {"why_unknown": "Choose a fight version."}
            elif level is None:
                chosen = own[0]
            elif chosen not in own:
                return out | {"why_unknown": "No data for this fight at that level."}
        out |= {"level": chosen, "label": label(chosen)}
        try:
            import enemies
            m = enemies.monster(name, out["level"])
            forms = m["choices"] or [m]
            life = [f["life"] + f["energy_shield"] for f in forms]
            if any(f["resist_capped"] != forms[0]["resist_capped"] for f in forms):
                return out | {"why_unknown": "Versions of this boss differ in resistance, so no time is given."}
            return out | {"life": [min(life), max(life)], "armour": max(f["armour"] for f in forms), "evasion": max(f["evasion"] for f in forms),
                          "resist": dict(forms[0]["resist_capped"]), "source": "game data", "notes": m["notes"]}
        except self.PROBLEMS:
            return out | {"why_unknown": "The monster file could not be read."}

    def evasion_for(self, chance, accuracy):
        """The evasion rating that evades this share of hits."""
        try:
            import defcheck
            low, high = 0.0, 1e6
            for _ in range(60):
                middle = (low + high) / 2
                low, high = (middle, high) if defcheck.evade_chance(middle, accuracy) < chance else (low, middle)
            return round(high)
        except self.PROBLEMS:
            return None

    def builds_on(self, summary, area):
        """stage.defence(): (the kind of defence, or None and why)."""
        try:
            return stage.defence(summary, area)
        except self.PROBLEMS:
            return None, "What you build on could not be worked out, so there is no goal."

    def max_hits(self, stats):
        """{type: {"amount", "status", maybe "at_least" and "note"}}: largest hit survived from full, when the engine did not say. Every input has to be there."""
        try:
            import defcheck
            body = {"life": round(stats["Life"]), "energy_shield": round(stats["EnergyShield"]), "armour": round(stats["Armour"]),
                    "resist": {t: round(stats[t.title() + "Resist"]) for t in TYPES[1:]}}
            return {t: dict(v) for t, v in defcheck.max_hits(body).items()}
        except self.PROBLEMS:
            return {}


reference = Reference()


class Prices:
    """The one adapter around rates.py. No price is ever a guess or a zero."""

    def head(self):
        try:
            import rates
            return rates.head()
        except Exception as exc:                   # whatever goes wrong with prices, the page still works
            return {"divine_in_exalted": None, "why_unknown": "Prices are not available yet." if isinstance(exc, ImportError) else "The saved prices could not be read."}

    def of(self, name):
        unknown = {"name": name, "divine": None, "exalted": None}
        try:
            import rates
            found = rates.price(name)
            if found.get("divine") is None or found.get("exalted") is None:
                return unknown | {"why_unknown": found.get("why_unknown") or "No price is known for this."}
            return {"name": name, **{k: found.get(k) for k in ("divine", "exalted", "text", "checked", "stale")}, "source": found.get("source") or "economy data",
                    "note": "Old quote. Check today's price before you spend." if found.get("stale") else None}
        except Exception as exc:
            return unknown | {"why_unknown": "Prices are not available yet." if isinstance(exc, ImportError) else "The saved prices could not be read."}


prices = Prices()


# Measuring. Everybody gets the same enemies.

def enemy(level, resist=0, boss=None):
    """Engine settings for a plain monster of this level, or for a chosen boss."""
    out = {"enemyIsBoss": "None", "enemyLevel": min(level, 85), **{f"enemy{e.title()}Resist": resist for e in ELEMENTS}, "enemyChaosResist": 0}
    if boss:
        out |= {"enemyIsBoss": "Boss", "enemyArmour": boss["armour"], "enemyEvasion": boss["evasion"], **{f"enemy{e.title()}Resist": v for e, v in boss["resist"].items()}}
    return out


def ask_together(questions):
    """Measure side by side. The one limit for all requests is in stage.py. A failed run is reported where its answer is used."""
    def attempt(question):
        try:
            stage.measure(*question)
        except FAILED:
            pass
    if questions:
        with ThreadPoolExecutor(stage.PARALLEL) as pool:
            list(pool.map(attempt, questions))


NO_SKILL = "No usable main attack was found. Choose your main damage skill in Path of Building and export again."


def numbers(plain, hard, boss, area, chosen, skill):
    """Numbers of one build. Anything the engine did not give stays None, and so does everything worked out from it."""
    get = plain["stats"].get
    out = {"life": get("Life"), "energy_shield": get("EnergyShield"), "evasion": get("Evasion"), "spirit": get("Spirit"),
           **{e: get(e.title() + "Resist") for e in (*ELEMENTS, "chaos")}, **{"max_hit_" + t: get(t.title() + "MaximumHitTaken") for t in TYPES},
           "hit": get("AverageDamage"), "dps": stage.skill_damage(plain["stats"]), "mana_cost": get("ManaCost"), "gem_level": (stage.main_gem(plain) or {}).get("level"),
           "dps_hard": stage.skill_damage(hard["stats"]) if hard else None, "dps_boss": stage.skill_damage(boss["stats"]) if boss else None, "mana_seconds": None}
    out["pool"] = out["life"] + out["energy_shield"] if None not in (out["life"], out["energy_shield"]) else None
    immune = get("ChaosInoculation")
    types = TYPES[:-1] if immune else TYPES
    worked_out = reference.max_hits(plain["stats"]) if any(out["max_hit_" + t] is None for t in types) else {}
    missing = {"max_hit_" + t: worked_out[t] for t in types if out["max_hit_" + t] is None and worked_out.get(t)}
    out["estimated"] = set(missing)
    out["limits"] = {key: no_amount(found) for key, found in missing.items() if found.get("amount") is None}
    out |= {key: found["amount"] for key, found in missing.items() if found.get("amount") is not None}
    if immune:
        out["max_hit_chaos"] = None
        out["limits"]["max_hit_chaos"] = {"status": "immune", "text": "Immune", "why_unknown": stage.CHAOS_IMMUNE}
    drain, pool, back = get("ManaPerSecondCost"), get("ManaUnreserved"), get("ManaRegenRecovery")
    if None not in (drain, pool, back):
        out["mana_seconds"] = pool / (drain - back) if drain > back else math.inf
    if not skill:
        out |= dict.fromkeys(("hit", "dps", "dps_hard", "dps_boss", "mana_cost", "mana_seconds", "gem_level"))
    return out | kill_times(out, area, chosen)


def no_amount(found):
    """What to show for a hit without one number: never empty, and never as if it were fine."""
    status, least = found.get("status") or "not known", found.get("at_least")
    text = "immune in this model" if status == "immune" else (f"not known, at least {math.floor(least):,}" if least else "not known")
    return {"status": status, "at_least": least, "text": text, "why_unknown": " ".join([f"{text[0].upper()}{text[1:]}.", str(found.get("note") or "")]).strip()}


def kill_times(n, area, chosen):
    """[short, long]. Rare and unnamed boss: the lightest typical one without resistance to the heaviest at 75%. A named boss: its own life and
    resistances, a third either way because moving and phases differ from the model."""
    low, high, there = n["dps"], n["dps_hard"], n["dps_boss"]
    span = lambda kind: [area[kind][0] / low, area[kind][2] / high] if area and low and high else None
    named = [chosen["life"][0] / there / 1.33, chosen["life"][1] / there * 1.33] if chosen and chosen["resist"] and there else None
    return {"rare_seconds": span("rare"), "boss_seconds": named if chosen else span("boss")}


def at_level(n, theirs, mine, area, chosen):
    """Another build's numbers moved to his level: a target that grows with the monsters, not what that gear would give at his level.
    Damage follows monster life, energy shield monster damage, evasion monster accuracy; life loses 12 a level and the hits survived follow the pool."""
    if theirs == mine:
        return n
    if abs(theirs - mine) > NEAR:
        return dict.fromkeys(n)
    a, b = reference.area(usual_area(theirs)), reference.area(usual_area(mine))
    scale = {k: b[k] / a[k] for k in ("damage", "accuracy")} | {"life": b["rare"][1] / a["rare"][1]} if a and b else {}
    by = {"hit": "life", "dps": "life", "dps_hard": "life", "dps_boss": "life", "energy_shield": "damage", "evasion": "accuracy"}
    out = {k: v if k not in by or v is None else v * scale[by[k]] if scale else None for k, v in n.items()}
    out["life"] = max(1, n["life"] - LIFE_PER_LEVEL * (theirs - mine)) if n["life"] is not None else None
    out["pool"] = out["life"] + out["energy_shield"] if None not in (out["life"], out["energy_shield"]) else None
    for key in ("max_hit_" + t for t in TYPES):
        out[key] = n[key] * out["pool"] / n["pool"] if n[key] is not None and out["pool"] and n["pool"] else None
    return out | kill_times(out, area, chosen)


def goals(mine, level, area_level, area, stats, builds_on=None):
    """What is asked for: {row: (value, what it means, source)}. Missing rows are explained in WHY_NO_GOAL."""
    asked = {e: stage.resist_goal(e, level, area_level, stats.get("ChaosInoculation")) for e in RESISTS}
    out = {e: (n, "a planning goal for this level" if e == "chaos" else "the normal cap, asked for in maps", "note") for e, n in asked.items() if n is not None}
    if area and mine["evasion"] is not None and builds_on == "evasion":
        rating = reference.evasion_for(50, area["accuracy"])
        if rating:
            out["evasion"] = (rating, "to evade about half of ordinary hits here", "estimate")
    if None not in (stats.get("Spirit"), stats.get("SpiritUnreserved")):
        out["spirit"] = (stats["Spirit"] - stats["SpiritUnreserved"], "what your active buffs reserve", "engine")
    if mine["rare_seconds"]:
        long = math.ceil(mine["rare_seconds"][1])
        out["mana_seconds"] = (long, "the long end of a fight with a rare", "estimate") if long <= MANA_GOAL else (MANA_GOAL, "our own mark for any fight: after that a mana flask has helped", "estimate")
    return out


# id: name, unit, higher or lower is better, advisor topic
ROWS = {
    "life": ("Life", "", "higher", "dying"), "energy_shield": ("Energy shield", "", "higher", "dying"), "pool": ("Life and energy shield together", "", "higher", "dying"),
    "evasion": ("Evasion rating", "", "higher", "dying"),
    **{e: (e.title() + " resistance", "%", "higher", "dying") for e in (*ELEMENTS, "chaos")},
    **{"max_hit_" + t: (f"Biggest {t} hit survived", "", "higher", "dying") for t in TYPES},
    "hit": ("Damage per hit", "", "higher", "low_damage"), "dps": ("Damage per second", "", "higher", "low_damage"),
    "rare_seconds": ("Time to kill a rare", " seconds", "lower", "low_damage"), "boss_seconds": ("Time to kill a map boss", " seconds", "lower", "bosses_slow"),
    "gem_level": ("Main skill gem level", "", "higher", "next_step"), "spirit": ("Spirit", "", "higher", "next_step"),
    "mana_cost": ("Mana per use", "", "lower", "mana"), "mana_seconds": ("How long your mana lasts", " seconds", "higher", "mana")}
RESISTS = (*ELEMENTS, "chaos")
DAMAGE = ("hit", "dps", "rare_seconds", "boss_seconds")
TIMES = ("rare_seconds", "boss_seconds")
HITS = ("pool", *("max_hit_" + t for t in TYPES))
NEEDS_SKILL = (*DAMAGE, "mana_cost", "mana_seconds", "gem_level")
WHY_NO_GOAL = {
    **dict.fromkeys(("life", "energy_shield"), "Monsters do not care which pool you use. See life and energy shield together."),
    **dict.fromkeys(HITS, "No source gives a number that is enough."),
    **dict.fromkeys(ELEMENTS, "No source gives a goal for the campaign. The goal for maps is 75%."), "chaos": "Chaos resistance can wait until maps.",
    "gem_level": "No monster asks for a gem level. The limit is your character level.", "spirit": "It is not known how much your buffs need.",
    "mana_cost": "The cost alone is not good or bad. See how long your mana lasts.", **dict.fromkeys(("hit", "dps"), "Monster life alone cannot say whether damage is enough. See the kill times."),
    **dict.fromkeys(TIMES, "The game sets no kill time.")}
LANDS = {"shown": "damage that lands on a plain monster of this area level, worked out by the engine: after armour and misses, average of normal and critical hits, no resistance",
         "leaves_out": "enemy resistance, several projectiles hitting one enemy, other skills, shock you have not ticked, extra toughness in high maps, and time spent moving"}
ASSUMES = ["one player who never stops, whose mana never runs out and whose buffs are all on", "only the main skill",
           "no life, shield or regeneration modifiers, no waystone modifiers, and the extra toughness of higher tiers left out"]
TYPICAL = ["short end: the lightest tenth of typical monsters, no resistance", "long end: the heaviest tenth, 75% resistance to fire, cold and lightning"]
MOVED = "A target that grows with the monsters, not what that gear would give at your level."
WAIT = "Still being measured."


def show(key, value):
    unit = ROWS[key][1]
    if value == math.inf:
        return "does not run out"
    if isinstance(value, list):
        if value[0] < 1:
            return f"up to {math.ceil(value[1]):,}{unit if value[1] > 1 else ' second'}"
        return f"roughly {math.floor(value[0]):,} to {math.ceil(value[1]):,}{unit}"
    return f"{round(value):,}{unit}" if abs(value) >= 10 or round(value, 1) == round(value) else f"{value:.1f}{unit}"


def plainly(value):
    """The number for the page."""
    if value is None or value == math.inf:
        return None
    if isinstance(value, list):
        return [math.floor(value[0]), math.ceil(value[1])]
    return round(value, 1) if abs(value) < 100 and value != round(value) else round(value)


def source_of(key, estimated=()):
    return "estimate" if key in (*TIMES, "mana_seconds") or key in estimated else "engine"


def cell(key, value, source, why=None, **more):
    out = {"value": plainly(value), "source": source, **more}
    if value is None:
        out["why_unknown"] = why or "The engine did not give this number for this build."
        return out
    out["text"] = show(key, value)
    if value == math.inf:
        out["sustained"] = True                    # there is no number of seconds: it comes back as fast as it goes
        out["why_unknown"] = "It comes back at least as fast as you spend it."
    return out


def ratio(a, b, better):
    """Above 1 means a is better than b."""
    if better == "lower":
        a, b = b, a
    return 1 if a == b else math.inf if b <= 0 or a == math.inf else 0 if b == math.inf else a / b


# Two different things, never mixed. status: rows with a real need. compared: rows set beside the guide's plan at his level.
NEEDED = (*RESISTS, "spirit", "mana_seconds", "evasion", "gem_level")
BESIDE = ("dps", "hit", *TIMES, "life", "energy_shield", "pool", "mana_cost")
CLOSE = 10                # percent. Own mark: less than this is called near


def grade(key, mine, goal, over=0):
    if mine is None or goal is None or key not in NEEDED:
        return None
    if key in RESISTS:
        return "behind" if mine < goal else "ahead" if mine + over >= goal + 10 else "about right"
    if key == "spirit":
        return "behind" if mine < goal else "about right"
    share = ratio(mine, goal, ROWS[key][2])
    return "behind" if share < BEHIND else "ahead" if share >= AHEAD else "about right"


def compare(key, mine, guide):
    """{"is", "percent", "good", "text"} or None."""
    if key not in BESIDE or None in (mine, guide):
        return None
    if isinstance(mine, list):
        mine, guide = sum(mine), sum(guide)
    if guide <= 0 and mine != guide:
        return None
    percent = round((mine / guide - 1) * 100) if guide else 0
    if abs(percent) < CLOSE:
        return {"is": "near", "percent": percent, "good": None, "text": "close to the guide's plan at your level" + (f" ({percent:+d}%)" if percent else "")}
    word = "above" if percent > 0 else "below"
    said = {"above": "longer than", "below": "shorter than"}[word] if key in TIMES else word
    return {"is": word, "percent": percent, "good": (percent > 0) == (ROWS[key][2] == "higher"), "text": f"{abs(percent)}% {said} the guide's plan at your level"}


NOW = "the highest you can use now"      # the gem level his attributes allow, when they allow less than his character level


def sentence(key, name, mine, goal, status, compared, why, points=None, later=None):
    """At most 20 words."""
    if why == TOO_WEAK:
        return f"{name}: your damage is too low to estimate it."
    if mine is None:
        return f"{name}: {why}" if why == WAIT else f"{name}: unknown. {'Choose your main damage skill first.' if why == NO_SKILL else why}"
    words = f"{name}: {show(key, mine)}"
    if compared:
        return f"{words}, {compared['text'].replace(' at your level', '')}."
    if key in ("hit", "dps"):
        return f"{words} against {LANDS_ON}." + (" The comparison is still being worked out." if why == WAIT else "")
    if key in BESIDE:
        return f"{words}. {'The comparison is still being worked out.' if why == WAIT else 'There is no guide to compare with.'}"
    if key in HITS:
        return f"{words}, from full." + (f" {key[8:].title()} resistance still needs {points} points." if points else "")
    if status is None:
        return f"{words}. " + (f"There is no agreed goal in the campaign; maps would show {later}." if later else why)
    asked = show(key, goal[0])
    if key in ELEMENTS:
        return f"{words}, {points} points short of the {asked} that maps ask for." if points else f"{words}, all that maps ask for."
    return words + {
        "chaos": f", {'below' if status == 'behind' else 'at' if mine == goal[0] else 'above'} our planning goal of {asked} for your level.",
        "spirit": f", but your buffs need {asked}." if status == "behind" else f", enough for the {asked} your buffs need.",
        "mana_seconds": f"; {'aim for' if goal[0] == MANA_GOAL else 'a fight with a rare can take'} about {asked}.",
        "evasion": f"; about {asked} evades half of the ordinary hits here.",
        "gem_level": f"; you can use {asked} now." if goal[1].startswith(NOW) else f"; your character level allows {asked}."}[key]


def summary_line(rows, fix, me, waiting, no_skill, partly=False):
    """What is behind, most important first and at most three, and what is fine. partly: something is not checked yet, or could not be."""
    if not me:
        return None
    by = {r["id"]: r for r in rows}
    is_behind = lambda key: by[key]["status"] == "behind" or by[key]["compared"] and by[key]["compared"]["good"] is False
    behind = []
    short = sorted((e for e in ELEMENTS if is_behind(e)), key=lambda e: by[e]["yours"]["value"])
    joined = lambda words: ", ".join(words[:-1]) + " and " + words[-1] if len(words) > 1 else "".join(words)
    if short:
        behind.append((short, f"{joined(short)} resistance ({joined([str(math.ceil(75 - by[e]['yours']['value'])) for e in short])} points short)"))
    if is_behind("spirit"):
        behind.append((["spirit"], f"Spirit ({by['spirit']['yours']['text']} of {by['spirit']['need']['text']})"))
    for keys, word in ((("dps", "hit", *TIMES), "damage"), (("mana_seconds",), "mana"), (("life", "pool"), "life"), (("evasion",), "evasion"), (("gem_level",), "gem level"), (("chaos",), "chaos resistance")):
        bad = [k for k in keys if is_behind(k)]
        if bad:
            c = by[bad[0]]["compared"]
            detail = c["text"].replace(" at your level", "") if c else f"lasts {by[bad[0]]['yours']['text']}" if bad[0] == "mana_seconds" else f"{by[bad[0]]['yours']['text']}, want about {by[bad[0]]['need']['text']}"
            behind.append((bad, f"{word} ({detail})"))
    fine_words = (("fire", "fire resistance"), ("cold", "cold resistance"), ("lightning", "lightning resistance"), ("dps", "damage"), ("life", "life"), ("evasion", "evasion"), ("mana_seconds", "mana"),
                  ("spirit", "Spirit"), ("gem_level", "gem level"), ("chaos", "chaos resistance"))
    fine = [(k, w) for k, w in fine_words if not is_behind(k) and (by[k]["status"] or by[k]["compared"]) and not by[k]["in_game"]]
    fine = [(k, w) for k, w in fine if not any(w in t.split(" (")[0] for _, t in behind)]        # never behind and fine at once
    damage = by["dps"]["compared"]
    more = len(behind) - 3
    text = f"Behind: {'; '.join(t for _, t in behind[:3])}{f'; and {more} more' if more > 0 else ''}." if behind else "Nothing is behind so far, but not everything has been checked." if fine and partly else "Nothing is behind." if fine else "Nothing can be judged yet."
    text += f" Fine: {joined([w for _, w in fine])}." if fine else ""
    if damage and by["dps"]["in_game"] and not is_behind("dps"):
        text += f" Damage: {damage['text'].replace(' at your level', '')}, but it {by['dps']['in_game']['text']}."
    if not damage:
        text += " Damage is still being compared." if waiting else f" Damage is not compared: {no_skill or 'no matching guide near your level'}."
    if by["gem_level"]["held"]:
        text += " Your attributes hold back your gem level."
    return {"text": text[0].upper() + text[1:], "behind": [{"rows": k, "text": t} for k, t in behind[:3]], "more_behind": max(0, more), "fine": [k for k, _ in fine], "fix_first": len(fix)}


# Other builds

def same_kind(build, me):
    """Same class, and the same ascendancy when both have one."""
    return build["class"] == me["class"] and (not build["ascendancy"] or not me["ascendancy"] or build["ascendancy"] == me["ascendancy"])


def guide_files(me):
    found = []
    for path in sorted(GUIDES.glob("*.xml")):
        try:
            build = stage.read_build(path)
        except FAILED:
            continue
        if same_kind(build, me):
            found.append(build)
    return sorted(found, key=lambda g: (abs(g["level"] - me["level"]), -g["level"]))


def measured(build, view, wait):
    """Another build with his settings: (about it, its numbers, the same moved to his level)."""
    plain, hard, there = (stage.measure(build["text"], view["enemies"][k], view["config"], wait) if k in view["enemies"] else None for k in ("plain", "hard", "boss"))
    skill, unusable, warnings = stage.judge(plain)
    n = numbers(plain, hard, there, view["area"], view["chosen"], skill)
    row = {"name": build["name"], "level": build["level"], **stage.who(plain), "main_skill": skill,
           "unusable": unusable, "warnings": warnings, "error": None, "note": None}
    if plain.get("config") != view["seen"].get("config"):
        row["error"] = "The engine used other settings for this build, so its numbers are not comparable."
        n = dict.fromkeys(n)
        return row, n, n
    return row, n, at_level(n, build["level"], view["level"], view["area"], view["chosen"])


def pick_guide(files, skill, view, wait):
    """The nearest guide stage with the same main skill."""
    for build in files:
        plain = stage.measure(build["text"], view["enemies"]["plain"], view["config"], wait)
        if skill and stage.judge(plain)[0] == skill and same_kind(stage.who(plain), view["me"]):
            return measured(build, view, wait)
    return None


def about_it(lines):
    """Remarks that were written for the player, about another build."""
    return " ".join(lines).replace("you have", "it has").replace("your buffs", "its buffs").replace("your support gems", "its support gems")


def not_like_his(row, me, skill):
    """Why this build is no yardstick for his, or None."""
    if row["class"] != me["class"] or row["ascendancy"] and me["ascendancy"] and row["ascendancy"] != me["ascendancy"]:
        return f"This is a {row['ascendancy'] or row['class'] or 'build of unknown class'}, not a {me['ascendancy'] or me['class']}. Compare with care."
    if row["main_skill"] != skill:
        return f"Its main skill is {row['main_skill'] or 'unknown'}, not {skill or 'known for yours'}. Do not compare the damage rows."
    if row["unusable"]:
        return "This file does not work exactly as written: " + about_it(row["unusable"])
    return None


def far(row, level):
    gap = abs(row["level"] - level)
    return f"{gap} levels away from you. That is too far to correct for level, so treat it as a later goal." if gap > NEAR else None


def saved_levels(me):
    """{level: build} of his own saved builds, evenly picked when there are many."""
    files = {}
    for path in (live.STATE / "levels").glob("*.xml"):
        try:
            saved = stage.read_build(path)
        except FAILED:
            continue
        if saved["level"] <= me["level"] and saved["class"] == me["class"]:
            files[saved["level"]] = saved
    levels = sorted(files)
    if len(levels) > SERIES:
        levels = sorted({levels[round(i * (len(levels) - 1) / (SERIES - 1))] for i in range(SERIES)})
    return {level: files[level] for level in levels}


# The report

def report(build, players=(), boss=None, part=None):
    wait, error, pending = part != "first", None, []
    me = chosen = None
    plain, skill, unusable, remarks, files, levels, pasted = {"stats": {}, "config": None}, None, [], [], [], {}, []
    problems, lowered = [], []
    try:
        me = stage.prepare(build)
        want = boss if isinstance(boss, dict) else {"name": boss}
        chosen = reference.boss(want["name"], me["area_level"], want.get("level")) if want.get("name") else None
        enemies = {"plain": enemy(me["area_level"]), "hard": enemy(me["area_level"], 75)}
        if chosen and chosen["resist"]:
            enemies["boss"] = enemy(chosen["level"], boss=chosen)
        plain = stage.measure(me["text"], enemies["plain"])          # first and alone: a dead engine is started once, not once per question
        stage.confirm(me, plain)
        skill, unusable, remarks = stage.judge(plain)
        problems = stage.fix_first(plain)
        me |= stage.who(plain)
    except FAILED as exc:
        error, me, plain = problem(exc), None, {"stats": {}, "config": None}       # numbers that failed the check are not kept
    level, at = (me["level"], me["area_level"]) if me else (None, None)
    area = reference.area(at) if me else None

    def also(what, question, *how):
        """One more answer of the engine, or None. What is not there yet goes on the pending list."""
        try:
            return question(*how)
        except Pending:
            pending.append(what)
        except FAILED:
            pass
        return None

    hard = there = saved = guide = unsure = None
    usable = {}
    others, history = [], []
    if me:
        view = {"me": me, "enemies": enemies, "config": stage.config_of(me["text"]), "area": area, "chosen": chosen, "level": level, "seen": plain}
        try:
            more = [x for x in really(plain, stage.worn(me["text"], plain, wait), unusable) if x not in unusable]
            unusable = unusable + more
            problems = problems + [{"text": x, "sure": not x.startswith(stage.UNCHECKED), "gems": [], "skills": [], "reach": "all"} for x in more]
        except Pending:
            pending.append("what you can use")
        files, levels = guide_files(me) if skill else [], saved_levels(me)
        for path in players:
            try:
                pasted.append(stage.read_build(path))
            except FAILED as exc:
                pasted.append({"name": Path(str(path)).stem[:60], "level": None, "error": problem(exc)})
        if wait:
            ask_together([(me["text"], e) for e in (*list(enemies.values())[1:], {})] + [(stage.without(me["text"], p["gems"]), enemies["plain"]) for p in problems if p["gems"] and skill] + [(b["text"], e, view["config"]) for b in (*files[:1], *(p for p in pasted if "text" in p)) for e in enemies.values()]
                         + [(b["text"], enemies["plain"], view["config"]) for b in levels.values()])
        hard = also("kill times", stage.measure, me["text"], enemies["hard"], None, wait)
        saved = also("your own settings", stage.measure, me["text"], {}, None, wait)
        for p in problems:                                           # what each open problem costs: the same build with those gems off
            less = also("the open problems", stage.measure, stage.without(me["text"], p["gems"]), enemies["plain"], None, wait) if p["gems"] and skill else None
            lowered.append((p["text"], p["reach"], numbers(less, None, None, None, None, skill) if less else None))
        there = also("the chosen boss", stage.measure, me["text"], enemies["boss"], None, wait) if "boss" in enemies else None
        guide = also("the guide stage", pick_guide, files, skill, view, wait)
        for b in pasted:
            blank = {"name": b["name"], "level": b["level"], "class": b.get("class"), "ascendancy": b.get("ascendancy"), "main_skill": None, "unusable": [], "warnings": [], "note": None}
            if "error" in b:
                others.append((blank | {"error": b["error"]}, None, None))
                continue
            try:
                found = measured(b, view, wait)
                found[0]["note"] = not_like_his(found[0], me, skill)
                others.append(found)
            except Pending:
                pending.append(b["name"])
                others.append((blank | {"error": WAIT}, None, None))
            except FAILED as exc:
                others.append((blank | {"error": problem(exc)}, None, None))
        for number, b in levels.items():
            found = also("your earlier levels", stage.measure, b["text"], enemies["plain"], view["config"], wait)
            if found:
                history.append((number, numbers(found, None, None, None, None, stage.judge(found)[0])))
        if skill:
            usable, unsure = also("what you can use", stage.wearing, me["text"], plain, wait) or ({}, WAIT)
        pending = list(dict.fromkeys(pending))

    mine = numbers(plain, hard, there, area, chosen, skill)
    maps, later = bool(me) and at >= 65, "the guide stage" in pending
    builds_on, no_evasion = reference.builds_on(plain, at) if me else (None, None)
    no_evasion = no_evasion or f"You build on {builds_on}, so there is no evasion goal."
    wanted = goals(mine, level, at, area, plain["stats"], builds_on) if me else {}
    if me and (asks := stage.spirit(plain) or {}).get("open"):       # the engine's sum has a stand-in in it, so it is no goal
        wanted.pop("spirit", None)
        if asks["sure"]:
            wanted["spirit"] = (asks["need"], f"what your other buffs reserve, without {' and '.join(asks['open'])}", "engine")
    speak, doubt = plain.get("words") or stage.words(None), next((p["text"] for p in problems if not p["sure"] and not p["text"].startswith(stage.UNCHECKED)), None)      # doubt: about Spirit, not a check that gave no answer
    allowed = stage.usable_gem_level(skill, level) if skill else None
    today, own, held = stage.gem_level_now(skill, level, usable) if allowed and not unsure else None, mine["gem_level"] or 0, False
    stuck = bool(skill) and stage.stuck(stage.main_gem(plain))
    unfit = " ".join(stage.unfit(skill, own, level, None if unsure else usable)) if stuck else ""
    corrupted = f"{unfit} It is corrupted." if unfit else stage.CORRUPTED
    if given := bool(skill) and stage.from_item(plain):
        stuck, unfit, corrupted = True, "", stage.FROM_ITEM
    if allowed and not unsure and not stuck:
        lacks = stage.in_words(stage.gem_lacks(skill, allowed, usable, known_only=True))
        if today and today < allowed and own <= today:       # a gem above it keeps its warning, and nobody is told to lower it
            held = own == today
            wanted["gem_level"] = (today, f"{NOW}. " + (f"Your attributes hold you back: level {allowed} needs {lacks}" if held else f"Next aim: level {allowed}, which your character level allows. It needs {lacks}"), "game data")
        else:
            wanted["gem_level"] = (allowed, "the highest your character level allows" + (f". Level {allowed} also needs {lacks}" if lacks else ""), "game data")
    example = reference.example(at) if me else None
    if later:
        no_guide = WAIT
    elif not me:
        no_guide = "Your own build could not be read."
    elif not skill:
        no_guide = "No matching playable guide, because your main damage skill is not known."
    elif not any(GUIDES.glob("*.xml")):
        no_guide = "This version comes without guide builds to compare with."
    elif not guide:
        no_guide = f"No matching playable guide: none of the saved guides is a {me['ascendancy'] or me['class']} with {skill}."
    else:
        no_guide = guide[0]["error"] or far(guide[0], level)
    unfinished = ({"rare_seconds"} if "kill times" in pending else set()) | ({"boss_seconds"} if ("the chosen boss" if chosen else "kill times") in pending else set())

    rows = []
    for key, (name, unit, better, topic) in ROWS.items():
        if key == "boss_seconds":
            name = f"Time to kill {chosen['name']}" if chosen and chosen["resist"] else "Time to kill this boss" if chosen else name if maps or not me else "Time to kill an act boss"
        name = speak["mana"] if key == "mana_cost" else name
        value, goal, note, coming = mine[key], wanted.get(key), None, None
        endless = key in TIMES and value is not None and value[0] > TOO_LONG[key]
        his, moved = (guide[1][key], guide[2][key]) if guide else (None, None)
        if key == "gem_level" and allowed and moved is not None:
            moved = min(moved, allowed)
        over = plain["stats"].get(name.split()[0] + "ResistOverCap") or 0
        status, compared = grade(key, value, goal and goal[0], over), compare(key, value, moved)
        fixed = key == "gem_level" and stuck
        if fixed:
            moved = compared = None

        missing = None if value is not None else error or (WAIT if key in unfinished else NO_SKILL if not skill and key in NEEDS_SKILL else chosen["why_unknown"] if key == "boss_seconds" and chosen and chosen["why_unknown"]
                                                           else "The engine did not give this number for this build.")
        limit = lambda n: ((n or {}).get("limits") or {}).get(key, {})
        missing = missing and (error or limit(mine).get("why_unknown") or missing)
        if endless:
            value, missing = None, TOO_WEAK
        planned = key == "gem_level" and allowed and value and value > allowed and not stuck
        if key == "chaos" and plain["stats"].get("ChaosInoculation"):
            status, compared, why = None, None, stage.CHAOS_IMMUNE
            note = why
        elif key == "spirit" and doubt:
            status, why = None, doubt
            note = doubt
        elif planned:
            status, why = None, f"Your character level allows only {allowed}, so this is a planned build."
        elif fixed:
            status, why = None, corrupted
        elif key == "gem_level" and allowed and unsure:
            status, why = None, unsure
        elif key == "gem_level" and held:
            status, why = None, "Your attributes hold you back from a higher level."
        elif key in BESIDE:
            why = no_guide or "The guide or the monster file lacks this number."
        elif key in HITS:
            why = "This is not compared, because the guide's resistances are incomplete, and no source says how much is enough."
        elif key in ELEMENTS and not maps:
            coming = show(key, min(value + over - 60 - me["penalty"]["used"], 75)) if value is not None else None
            why = "There is no agreed goal for the campaign. Raise the lowest one when you can."
        elif key == "mana_seconds" and "kill times" in pending:
            why = WAIT
        elif key == "evasion":
            why = no_evasion
        else:
            why = WHY_NO_GOAL.get(key, "There is nothing solid to compare this with yet.")

        if key == "mana_cost" and mine["mana_seconds"] not in (None, math.inf):
            note = f"A full pool lasts about {show('mana_seconds', mine['mana_seconds'])}."
        if key in TIMES and value is not None and mine["mana_seconds"] not in (None, math.inf) and mine["mana_seconds"] < value[1]:
            note = f"Your mana lasts about {show('mana_seconds', mine['mana_seconds'])}, so real fights take longer than this."
        if key == "spirit" and status == "about right" and value - goal[0] >= 30:
            note = f"{show(key, value - goal[0])} Spirit is unused. Another buff may fit."
        if key == "evasion" and goal:
            note = "Sources disagree on how accurate monsters are. If the higher number is right, you would need about twice as much for the same chance."

        more = LANDS | {"enemy": LANDS_ON} if key in ("hit", "dps") else {"assumes": ASSUMES + TYPICAL} if key in TIMES else {}
        if key == "boss_seconds" and chosen:
            more = {"assumes": ASSUMES + [f"{chosen['name']} at level {chosen['level']} with its own resistances", "one form of the fight and no pauses, then a third either way"]} if chosen["resist"] else {}
        if key == "mana_seconds":
            more = {"leaves_out": "mana flask, leech and mana on kill"}
        if key.startswith("max_hit"):
            more = {"leaves_out": "critical hits, penetration, evasion and deflection"}
        row = {"id": key, "kind": "need" if key in NEEDED else "guide" if key in BESIDE else "fact", "name": name, "unit": unit.strip(), "better": better,
               "yours": cell(key, value, source_of(key, mine["estimated"]), missing, **more) | limit(mine),
               "guide": cell(key, his, source_of(key, guide[1].get("estimated") or () if guide else ()), no_guide, name=guide[0]["name"] if guide else None, level=guide[0]["level"] if guide else None,
                             at_your_level=plainly(moved), at_your_level_source="estimate" if moved is not None else None, at_your_level_means=MOVED if moved is not None else None) | limit(guide and guide[1]),
               "need": cell(key, goal and goal[0], goal[2] if goal else "estimate", error or (no_evasion if key == "evasion" and builds_on != "evasion" else corrupted if fixed else unsure if key == "gem_level" and allowed and unsure else stage.CHAOS_IMMUNE if key == "chaos" and plain["stats"].get("ChaosInoculation") else WHY_NO_GOAL.get(key, "The monster file or your own numbers are missing.")), means=goal and goal[1]),
               "players": [], "status": status, "held": key == "gem_level" and held, "corrupted": fixed and not given, "unfit": unfit if fixed and unfit else None, "compared": compared, "in_game": in_game(key, value, better, mine, lowered) if me else None,
               "why_unknown": None if status or compared else missing or why, "note": note, "link": {"text": "What helps", "page": "help", "id": topic},
               "series": [{"level": n, "value": plainly(v[key]), "source": source_of(key, v["estimated"])} for n, v in history if plainly(v[key]) is not None]}
        if his is not None and moved is None:
            row["guide"]["why_unknown"] = no_guide or "The monster file is missing, so this could not be corrected for level."
        for who, theirs, moved_theirs in others:
            c = cell(key, theirs and theirs[key], source_of(key, theirs and theirs.get("estimated") or ()), who["error"] or (NO_SKILL if not who["main_skill"] and key in NEEDS_SKILL else None),
                     name=who["name"], level=who["level"], at_your_level=plainly(moved_theirs and moved_theirs[key])) | limit(theirs)
            c |= {"at_your_level_source": "estimate"} if c["at_your_level"] is not None else {}
            if theirs and theirs[key] not in (None, math.inf) and c["at_your_level"] is None:
                c["why_unknown"] = far(who, level) or "The monster file is missing, so this could not be corrected for level."
            row["players"].append(c)
        if key in ("hit", "dps"):
            own = (saved["stats"].get("AverageDamage") if key == "hit" else stage.skill_damage(saved["stats"])) if saved and skill else None
            target = (saved or {}).get("config", {}).get("enemyIsBoss", "the engine's default enemy")
            row["also"] = [cell(key, own, "engine", WAIT if "your own settings" in pending else missing, name="engine number with your own settings", leaves_out=f"It is aimed at: {target}. It is for comparing items, not for kill times."),
                           cell(key, None, "game data", "It is not in the build file. Read it in the game; it does not know the enemy, so do not compare it with these numbers.", name="the game's tooltip")]
        e = key.removeprefix("max_hit_")
        points = math.ceil(75 - mine[e]) if maps and e in ELEMENTS and mine[e] is not None and mine[e] < 75 else None
        spoken = "Time to kill this boss" if key == "boss_seconds" and chosen and len(chosen["name"].split()) > 4 else name      # some boss names are very long
        row["sentence"] = sentence(key, spoken, value, goal, status, compared, "See the message at the top." if error else missing or why, points, coming)
        if key == "spirit" and doubt and value is not None:
            row["sentence"] = f"Spirit: {show(key, value)} in your file, and " + (f"your buffs need {show(key, goal[0])}" if goal else "how much your buffs need is not known") + ". Check it in the game."
        if limit(mine):
            row["sentence"] = f"{name}: {limit(mine)['text']}."
        rows.append(row)

    fix, check = [], []
    for p, (_, reach, n) in zip(problems, lowered):
        touched = [r["id"] for r in rows if r["in_game"] and p["text"] in r["in_game"]["because"]]
        uses = " and ".join([", ".join(p["skills"][:-1]), p["skills"][-1]] if len(p["skills"]) > 1 else p["skills"])
        means = "The damage rows stay empty until this is fixed." if not skill else WAIT if p["gems"] and not n and "the open problems" in pending else \
            "The marked rows may be worse in the game." if touched else f"No number in this report changes. It concerns {uses}." if n and uses else "Its effect could not be measured."
        (fix if p["sure"] else check).append({"text": p["text"], "means": means, "skills": p["skills"], "rows": touched})
    caveat = None
    if guide:
        bare = maps and any(guide[1][e] is not None and guide[1][e] < 75 for e in ELEMENTS)
        parts = ([about_it(guide[0]["unusable"]) + " So its damage may be too high."] if guide[0]["unusable"] else []) + (["Its gear text is incomplete, so its resistances are too low. Do not copy those."] if bare else [])
        caveat = "The guide is a plan, and this file does not work exactly as written. " + " ".join(parts) if parts else None
    unchecked = any(x.startswith(stage.UNCHECKED) for x in unusable)
    return {"error": error, "complete": not pending, "pending": pending, "summary": summary_line(rows, fix, me, later, None if skill else "your main skill is not known", bool(pending) or unchecked), "unchecked": unchecked, "fix_first": fix, "check": check, "words": speak, "unusable": unusable,
            "character": {"level": level, "class": me and me["class"], "ascendancy": me and me["ascendancy"], "main_skill": skill},
            "area": {"level": at, "known": bool(me and me["area_known"]), "why": me["area_why"] if me else "Area and stage unknown."},
            "stage": {"name": me and me["stage"], "means": None if not me else "Rares and bosses of a map without modifiers." if maps else "In the campaign, rares and act bosses of your area stand in for map rares and map bosses."},
            "penalty": me["penalty"] if me else {"in_file": None, "used": None, "why": "Unknown, because the build could not be read."},
            "warnings": (me["notes"] if me else []) + remarks,
            "guide": guide[0] | {"caveat": caveat} if guide else None, "no_guide": None if guide else no_guide,
            "example": {"value": example, "source": "estimate", "text": f"To show the scale of a big slam: one made-up hit of about {example:,}, taken from full. It is no goal and proves nothing about safety. Many marked attacks hit far harder, so dodge them."} if example else None,
            "players": [o[0] for o in others], "rows": rows,
            "settings": None if error else f"Every build was measured with your engine settings and the penalty of your area, against the same enemy of level {at}{' and the same chosen boss' if chosen and chosen['resist'] else ''}.",
            "boss": chosen, "bosses": reference.bosses(), "equivalents": equivalents(),
            "series": {"levels": [n for n, _ in history], "means": "Your saved levels, all measured against today's enemy with today's settings.",
                       "why_unknown": None if history else WAIT if levels and pending else "No earlier levels are saved yet. One is kept each time your character is imported."}}


def in_game(key, value, better, mine, lowered):
    """The mark for a row that an open problem makes too good, or None. Measured with the gems in question switched off."""
    if value in (None, math.inf) or key == "spirit":
        return None
    because, worst = [], None
    for problem_text, reach, n in lowered:
        if n:
            low = n[key]
            if key in TIMES:                                         # the same fight with the lower damage
                low = [x * mine["dps"] / n["dps"] for x in value] if n["dps"] and mine["dps"] else None
            worse = low is not None and (sum(low) > sum(value) * 1.005 if key in TIMES else low < value - abs(value) * 0.005 if better == "higher" else low > value + abs(value) * 0.005)
            if worse:
                because.append(problem_text)
                worst = low if worst is None or (low < worst if better == "higher" else low > worst) else worst
        if reach == "all" and key != "gem_level" or reach == "damage" and (key in (*DAMAGE, "mana_seconds") or key == "gem_level" and problem_text.startswith("Gem level")):
            because.append(problem_text)
    if not because:
        return None
    return {"text": f"may be {'longer' if key in TIMES else 'lower' if better == 'higher' else 'higher'} in the game", "down_to": cell(key, worst, "estimate", "This could not be measured.", means="The worst case, with every gem behind that problem switched off."), "because": list(dict.fromkeys(because))}


def equivalents(levels=(20, 45, 66)):
    """What stands in for a map rare, a map boss and the 75% goal at other levels."""
    out = []
    for level in levels:
        at = usual_area(level)
        found = reference.area(at)
        span = lambda kind: {"value": [round(found[kind][0]), round(found[kind][2])], "source": "estimate"} if found else {"value": None, "why_unknown": "The monster file could not be read."}
        out.append({"level": level, "stage": stage.stage_name(at), "area_level": at, "rare": "a rare in your current act" if at < 65 else "a rare in a map without modifiers", "rare_life": span("rare"),
                    "boss": "the act boss, estimated from map bosses" if at < 65 else "a map boss", "boss_life": span("boss"), "example_hit": reference.example(at), "penalty": stage.act(at)[1],
                    "resistances": "75% in fire, cold and lightning" if at >= 65 else "no agreed goal yet; from act to act 10 more points are taken, 60 in maps"})
    return out


# Farming

RISK = ("low", "medium", "high")


def really(plain, worn, unusable):
    """The lines of stage.judge() and what only the engine's worn_check knows. worn None: it did not answer, so nothing here may say that all is well."""
    if worn is None:
        return unusable + [f"{stage.UNCHECKED}: whether you can use everything you wear could not be checked. Try again in a moment."]
    import gearplan
    return unusable + gearplan.also_unusable(plain | {"worn": gearplan.rows(worn)}, unusable)


def farming(build, confirmed=()):
    book = json.loads(FARMING.read_text(encoding="utf-8"))
    error, me, skill, unusable, plain = None, None, None, [], None
    try:
        me = stage.prepare(build)
        reached = me["area_level"] >= 65
        plain = stage.measure(me["text"], enemy(me["area_level"]))
        stage.confirm(me, plain)
        skill, unusable, _ = stage.judge(plain)
        unusable = really(plain, stage.worn(me["text"], plain), unusable)
    except FAILED as exc:
        error, me, reached = problem(exc), None, False
    level = me["level"] if me else 0
    n = numbers(plain or {"stats": {}}, None, None, None, None, skill)
    immune = (plain or {}).get("stats", {}).get("ChaosInoculation")
    dying = {"text": "Why am I dying?", "page": "help", "id": "dying"}

    goal = stage.resist_goal("fire", level, me["area_level"]) if me else None      # the same for all three
    asks = f"Maps ask for {stage.RESIST_GOAL}%." if goal or not me else f"The campaign has no goal yet; maps ask for {stage.RESIST_GOAL}%."
    checks = [{"what": e, "ok": None if None in (n[e], goal) else n[e] >= goal, "text": f"{e.title()} resistance is unknown." if n[e] is None else f"{e.title()} resistance is {math.floor(n[e])}%. {asks}"} for e in ELEMENTS]
    doubt = stage.spirit(plain) if plain else None
    ask = "Does your character panel show enough Spirit for all of them?" if doubt and doubt.get("open") else "Does your character panel show that much?"
    doubt = doubt["text"] if doubt and not doubt["sure"] else ""
    checks.append({"what": "build", "ok": None if not plain or unusable and all(x.startswith(stage.UNCHECKED) for x in unusable) else not unusable,
                   "text": "Your build could not be checked." if not plain else " ".join(unusable) or ("Every requirement of your gear and gems is met." if doubt else "Every requirement and the Spirit of your buffs are met.")})
    if doubt:
        checks.append({"what": "spirit", "ok": None, "text": doubt})          # a line of its own: only the game can tell, so it is never red
    points = [f"{e} by {math.ceil(goal - n[e])}" for e in ELEMENTS if goal and n[e] is not None and n[e] < goal]
    unknown = [e for e in ELEMENTS if n[e] is None]
    raise_first = f"Raise {', '.join(points[:-1]) + ' and ' + points[-1] if len(points) > 1 else points[0]} first." if points else ""
    if unknown:
        raise_first = (raise_first + f" Check your {' and '.join(unknown)} resistance in the game.").strip()
    fix_first = "Fix your build first. " + " ".join(unusable) if unusable else ""
    met = bool(me and reached and not raise_first and not fix_first)
    if error:
        state, answer = "unreadable", error + " Nothing here is fitted to you."
    elif not reached:
        state, answer = "campaign", "Finish the campaign first. Until then pick up and sell the small things on the way; levels, quest rewards and maps are worth more than stopping to farm."
    elif not met:
        state = "fix_build" if fix_first else "raise_resistance"
        answer = " ".join(x for x in (fix_first, raise_first) if x) + " Until then, only repeat a tier you already survive. If there is none, start with the town options."
    else:
        state, answer = "basic_checks_met", "You meet the basic defence checks. They cannot say that a farm is safe for you. Confirm the listed points before you spend a key or a tablet, and try a plain map first."

    def dressed(entry):
        out = {**entry, "source": [{**book["sources"][s["id"]], "note": s["note"]} for s in entry["source"]], "checked": book["checked"], "prices": [prices.of(name) for name in entry["price_of"]],
               "from_level_note": f"About level {entry['from_level']} is our own planning mark. No source gives one.", "needs": [{"kind": x["kind"], "text": text} for x in entry["needs"] if (text := x.get("immune", x["text"]) if immune else x["text"])]}         # "immune": the words for Chaos Inoculation, or null
        out["confirm"] = list(out["needs"])
        if "reports" in entry:
            out["reports"] = [r | {"warning": "One player's result. It is not what you will make."} for r in entry["reports"]]
        if entry.get("where", "map") == "map":
            out["confirm"] += [{"kind": "spirit", "text": doubt.removeprefix("Spirit: check it in the game. ") + f" {ask}"}] if doubt else []
            if not immune:
                out["confirm"].append({"kind": "resistance", "text": f"Your chaos resistance is {math.floor(n['chaos'])}%. Is that enough for what this area throws at you?" if n["chaos"] is not None else "Check your chaos resistance."})
            out["confirm"] += [{"kind": "survival", "text": "You usually finish maps of this tier with revives left."}, {"kind": "clear_speed", "text": "Ordinary rares there die without a long fight."}]
        out["waiting_for"] = []
        if error:
            out["waiting_for"].append("A build that can be read.")
        elif level < entry["from_level"]:
            out["waiting_for"].append(f"About character level {entry['from_level']} (our own planning mark, no source gives one).")
        if not error and entry["area_level"] >= 65 and not reached:
            out["waiting_for"].append("The end of the campaign.")
        if entry.get("where", "map") == "map" and not error and not entry.get("repeat"):
            out["waiting_for"] += [x for x in (raise_first, fix_first) if x]
        return out

    groups = {"now": [], "confirm": [], "next": [], "later": [], "not_for_you": []}
    for entry in book["activities"]:
        row = dressed(entry)
        if skill in entry.get("avoid", {}).get("skills", ()):
            row["waiting_for"] = [entry["avoid"]["why"]]
            groups["not_for_you"].append(row)
        elif level < entry["from_level"] - NEAR:
            groups["later"].append(row)
        elif row["waiting_for"]:
            groups["next"].append(row)
        else:
            groups["now" if entry["where"] != "map" or entry["id"] in confirmed else "confirm"].append(row)
    danger = lambda a: RISK.index(a["risk"]["dying"])
    groups["confirm"].sort(key=lambda a: (not a.get("repeat"), danger(a), -a["from_level"]))      # a plain map first
    for row in groups["confirm"][AT_ONCE:]:
        row["waiting_for"] = ["One step at a time: try the ones above first."]
    groups["later"] += groups["confirm"][AT_ONCE:]
    groups["confirm"] = groups["confirm"][:AT_ONCE]
    town_last = {"town": 1, "any": 1, "map": 0} if met else {"town": 0, "any": 1, "map": 2}
    groups["now"].sort(key=lambda a: town_last[a["where"]])           # inside a kind the order of farming.json counts: selling first
    for name in ("next", "later"):
        groups[name].sort(key=lambda a: (a["from_level"], danger(a)))

    steps = []
    for goal in book["goals"]:
        row = dressed(goal)
        row["state"] = "done" if goal["id"] in confirmed else "later" if row["waiting_for"] else "confirm"
        steps.append(row)

    return {"error": error, "level": level or None, "main_skill": skill, "area_level": me and me["area_level"], "area_known": bool(me and me["area_known"]), "area_why": me["area_why"] if me else "Area and stage unknown.",
            "stage": me and me["stage"], "penalty": me and me["penalty"], "state": state, "answer": answer, "checks": checks, "warnings": me["notes"] if me else [], **groups, "goals": steps,
            "damage_check": "No source gives a damage number for these farms. Check it yourself: if ordinary rares in a map with few modifiers die without a long fight, you are ready for the next step.",
            "life_check": "No source gives a life total that is enough." + (f" You have {round(n['pool']):,} life and energy shield together." if n["pool"] else ""),
            "rates": prices.head(), "reports_warning": book["reports_warning"], "checked": book["checked"], "patch": book["patch"],
            "links": [{"text": "Where you should be", "page": "tracker", "id": "progress"}, {"text": "What sells", "page": "help", "id": "currency"}, dying]}


# Death. Fixed choices only. What is not one of them counts as not answered and is asked again.

NOT_SURE = ("not sure", "Not sure")
YES_NO = (("yes", "Yes"), ("no", "No"), NOT_SURE)
INTRO = "Open the Death Summary in the game and look at it."
QUESTIONS = {
    "damage_types": (INTRO + " Which damage types have a bar? Tick all of them.", "many", (*((t, t.title()) for t in TYPES), NOT_SURE)),
    "hits": ("How many hits does it list?", "one", (("none", "None"), ("one", "One"), ("several", "Two or more"), NOT_SURE)),
    "split": ("Hover the biggest bar. What is it made of?", "one", (("only hits", "Only hit damage"), ("mostly hits", "Mostly hit damage"), ("mostly over time", "Mostly damage over time"),
                                                                      ("only over time", "Only damage over time"), NOT_SURE)),
    "amount": ("How much damage is the total at the top?", "number", (NOT_SURE,)),
    "debuffs": ("Which debuffs are listed? Tick all of them.", "many", (("frozen", "Frozen"), ("shocked", "Shocked"), ("chilled", "Chilled"), ("ignited", "Ignited"), ("poisoned", "Poisoned"),
                                                                        ("bleeding", "Bleeding"), ("corrupted blood", "Corrupted Blood"), ("none of these", "None of these"), NOT_SURE)),
    "boss": ("Was a boss fighting you?", "one", YES_NO),
    "place": ("Where was it?", "one", (("campaign", "In the campaign"), ("map", "In a map"), ("other", "Somewhere else"), NOT_SURE)),
    "map_tier": ("Which map tier, 1 to 16?", "number", (NOT_SURE,)),
    "area_level": ("Which area level? The map overview shows it.", "number", (NOT_SURE,)),
    "map_modifiers": ("What did the waystone have? Tick all of them.", "many", (
        ("lower maximum resistance", "Lower maximum resistance"), ("penetration", "Monsters penetrate resistance"), ("extra damage", "Monsters deal extra damage"), ("critical hits", "More critical hits"),
        ("less recovery", "Less recovery or fewer flask charges"), ("fast or accurate monsters", "Faster or more accurate monsters"), ("more monster life", "More monster life"),
        ("none of these", "None of these"), NOT_SURE)),
    "rare_dead": ("Had you killed a rare in the last few seconds?", "one", YES_NO), "sprinting": ("Were you sprinting?", "one", YES_NO)}
# With several bars each one is asked for by itself: one answer about the biggest bar says nothing about the others.
BARS = {f"split_{t}": (f"Hover the {t} bar. What is it made of?", *QUESTIONS["split"][1:]) for t in TYPES}
HIT, OVER = {"only hits", "mostly hits"}, {"mostly over time", "only over time"}
LIMITS = {"amount": (1, 10 ** 7), "map_tier": (1, 16), "area_level": (1, 100)}
MAP_ONLY = ("map_tier", "map_modifiers")


def _number(value, low, high):
    """2600, "2,600" or "2.6k". Anything else is no answer."""
    if isinstance(value, bool) or value is None:
        return None
    found = re.fullmatch(r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k?)", str(value).strip().lower())
    number = float(found[1].replace(",", "")) * (1000 if found[2] else 1) if found else None
    return number if number is not None and low <= number <= high and (high > 100 or number == int(number)) else None


def _answers(given):
    """({question: valid answer, None for not sure}, [questions without a valid answer])"""
    out, ask = {}, []
    for key, (_, kind, choices) in (QUESTIONS | BARS).items():
        value, words = given.get(key), {c[0] for c in choices}
        if isinstance(value, bool) and choices is YES_NO:
            value = "yes" if value else "no"
        picked = [str(v).strip().lower() for v in (value if isinstance(value, (list, tuple)) else [value]) if isinstance(v, (str, int, float)) and not isinstance(v, bool)]
        if picked == ["not sure"]:
            out[key] = None
        elif kind == "number":
            out[key] = _number(value, *LIMITS[key])
            ask += [key] if out[key] is None else []
        elif picked and set(picked) <= words - {"not sure"} and (kind == "many" or len(picked) == 1) and not ("none of these" in picked and len(picked) > 1):
            out[key] = set(picked) if kind == "many" else picked[0]
        else:
            out[key] = None
            ask.append(key)
    return out, ask


def death(answers):
    given = dict(answers) if isinstance(answers, dict) else {}
    a, ask = _answers(given)
    types, hits, split, amount, debuffs, boss, place, mods = (a[k] for k in ("damage_types", "hits", "split", "amount", "debuffs", "boss", "place", "map_modifiers"))
    tier, area_level = a["map_tier"], a["area_level"]
    base_map = 64 + tier if tier else None
    at = area_level or base_map
    odd = []                                                          # answers that cannot both be right: they rule nothing out
    several = len(types or ()) > 1
    if several:
        split = None                                                  # an answer from before the other bars were ticked
    parts = {t: a[f"split_{t}"] if several else split or a[f"split_{t}"] for t in sorted(types or (), key=TYPES.index)}
    shape = [f"split_{t}" for t in parts] if several else ["split"]                                               # the questions about bars that fit him
    every = lambda *words: bool(parts) and set(parts.values()) <= set(words)                                      # true only when each bar is answered
    with_hits = HIT | {"mostly over time"}
    hit_bar = next((key for key, part in zip(shape, parts.values()) if part in with_hits), "split" if split in with_hits else None)
    if hits == "none" and hit_bar or hits in ("one", "several") and every("only over time"):
        odd.append(("hits", hit_bar or shape[0], "The hit count and damage bars do not match. Check both again."))
        hits = split = None
        parts = dict.fromkeys(parts)
    if place == "campaign" and (tier or (area_level or 0) >= 65 or mods and mods != {"none of these"}) or place == "map" and area_level and area_level < 65:
        other = "map_tier" if place == "campaign" and tier else "map_modifiers" if place == "campaign" and not (area_level and area_level >= 65) else "area_level"
        odd.append(("place", other, "The place does not fit the tier, the area level or the modifiers. Look at it again."))
        place = at = mods = None
    elif place == "map" and base_map and area_level and not base_map <= area_level <= base_map + 2:  # irradiated and corrupted each add one (enemies.area)
        odd.append(("map_tier", "area_level", "The waystone tier and area level do not match. Check both again."))
        place = at = mods = None
    needless = MAP_ONLY if place == "campaign" else ("area_level",) if a["map_tier"] else ("map_tier",) if a["area_level"] else ()     # one of the two is enough
    fitting = [k for q in QUESTIONS for k in (shape if q == "split" else [q])]
    ask = [k for k in fitting if k in ask and k not in needless]
    where_first = place == "campaign" and not at                      # each act has its own penalty
    if where_first and "area_level" in ask:
        ask = ["area_level", *(k for k in ask if k != "area_level")]

    # His own numbers, at the penalty of the place where he died.
    resist, life, shield, facts, immune, by_mana, all_mana = {}, None, None, None, False, None, False
    if given.get("build"):
        try:
            me = stage.prepare(given["build"], int(at) if at else 65 if place == "map" else None)
            plain = stage.measure(me["text"], enemy(me["area_level"]))
            stage.confirm(me, plain)
            stats = plain["stats"]
            if at or place == "map":                                 # otherwise the penalty is not known, so neither is the resistance
                resist = {t: stats[t.title() + "Resist"] for t in RESISTS if stats.get(t.title() + "Resist") is not None}
            life, shield, immune = stats.get("Life"), stats.get("EnergyShield"), stats.get("ChaosInoculation")
            by_mana = stage.mana_first(stats, sorted(types) if types else None)
            all_mana = by_mana == "all"
            by_mana = all_mana or by_mana and not immune              # a part of a Life of 1 changes nothing
            facts = {"area_level": me["area_level"], "penalty": me["penalty"], "unusable": stage.judge(plain)[1]}
            if not resist:
                facts |= {"area_level": None, "penalty": None, "why_unknown": "Your resistance there depends on the area. Give the area level first."}
        except FAILED as exc:
            facts = {"error": problem(exc)}
    pool = life + shield if None not in (life, shield) and not by_mana else None        # with mana in front of life, the two do not say what he survives
    if immune and debuffs and "bleeding" in debuffs:
        odd.append(("debuffs", "debuffs", "Chaos Inoculation makes you immune to bleeding. Look at the list again, or import the build you had when you died."))
    if immune and types and "chaos" in types:                                               # it can't have been chaos: its bar proves nothing
        odd.append(("damage_types", "damage_types", stage.CHAOS_IMMUNE + " Look at the damage types again, or import the build you had when you died."))
        types = types - {"chaos"} or None
        hits = split = amount = None
        parts = dict.fromkeys(parts)
    causes = []

    def cause(id, title, sure, because, check, step):
        causes.append({"id": id, "title": title, "sure": sure, "because": [because], "check": [check], "first_step": step, "fix": [], "source": "note",
                       "links": [{"text": "What helps", **({"page": "farming", "id": "easy_maps"} if id == "map_modifiers" else {"page": "help", "id": "dying"})}]})

    elements = sorted(types - {"physical"}, key=TYPES.index) if types else []
    weak = [t for t in elements if resist.get(t, 75) < 75]
    if types == {"physical"}:
        sure, why = "ruled out", "Physical is the only type with a bar, and resistance does not reduce it."
    elif weak:
        sure, why = "likely", " ".join(f"Your {t} resistance is {math.floor(resist[t])}% there. At 75% you would take {round(100 - 2500 / (100 - resist[t]))}% less." for t in weak)
    elif elements and all(t in resist for t in elements):
        sure, why = "possible", "Your build shows 75% or more, but a map modifier, a curse or a different number inside the map can still leave you short."
    else:
        sure, why = "possible", "Your resistance there depends on the area. Give the area level first." if where_first else "Your resistance to what hit you is not known here."
    cause("resistance", "Too little resistance", sure, why, "Read each resistance on the character sheet inside that area, not in town.",
          "Raise the lowest one for good with gear or runes. A charged charm can only cover later hits.")

    whole = hits == "one" and every("only hits")                      # then the total is that one hit
    share = amount / pool if amount and pool else None
    least = life + shield / 2 if pool and types and "chaos" in types else pool                      # chaos damage takes twice as much energy shield
    if whole and share and (share >= 1 or types == {"chaos"} and amount >= least):
        sure, why = "likely", f"One hit of about {round(amount):,} is more than your whole {round(pool):,} life and energy shield." if share >= 1 else \
            f"Chaos damage takes twice as much energy shield. So one hit of about {round(amount):,} is enough for your {round(life):,} life and {round(shield):,} energy shield."
    elif whole and share and amount >= least:
        sure, why = "possible", f"The one hit was about {round(amount):,} and you have {round(pool):,} in all. Its chaos part takes twice as much energy shield, so it may have been enough."
    elif whole and amount and pool:
        sure, why = "possible", f"The one hit was about {round(amount):,} and you have {round(pool):,} in all, so from full it would not have been enough by itself."
    elif by_mana:
        sure, why = "possible", f"Your mana takes {'' if all_mana else 'some of the '}damage before your life, so life and energy shield alone do not show what you survive."
    else:
        sure, why = "possible", "The summary covers several seconds, so its total does not show how big the last hit was."
    cause("pool", "Too little life and energy shield for what hit you", sure, why, "Compare the last hit, not the total, with the biggest hit you survive on this page. Evasion does not make a hit smaller." if by_mana else "Compare the last hit, not the total, with your life plus energy shield. Evasion does not make a hit smaller.",
          "Look at what your biggest hit survived is made of first: your mana counts, too." if by_mana else f"Add {'energy shield' if immune else 'life or energy shield'} on the oldest armour piece, without losing resistance.")

    skips = debuffs and debuffs & {"poisoned", "bleeding"}
    full = ("energy shield and mana" if shield else "mana") if all_mana else "energy shield" if immune else "life"
    if whole and share and share < 0.7 and "chaos" not in (types or {"chaos"}):
        sure, why = "likely", f"One hit of about {round(amount):,} killed you although you have {round(pool):,} in all, so you were probably hurt already."
    else:
        sure, why = "possible", "Poison and bleeding go past your energy shield, so only your life counted." if skips and not immune and not all_mana else f"The summary does not say how much {full} you had when the last hit came."
    cause("not_full", f"You were not at full {full}", sure, why, f"Look at the seconds the summary covers and remember how much {full} you had left.", f"Let your {full} refill before the next pack." if immune or all_mana else "Use the life flask earlier, before the next pack.")

    if boss == "no":
        sure, why = "ruled out", "You said that no boss was fighting you."
    elif every("only over time"):
        sure, why = "possible", "There was a boss, but only damage over time is listed. The ground it left may still be the cause." if boss else "It is not known whether a boss was there."
    elif boss == "yes" and hits == "one":
        sure, why = "likely", "One hit with a boss there fits a marked attack. Evasion does nothing against a red flash."
    else:
        sure, why = "possible", "A boss was there, but it was not clearly one hit." if boss else "It is not known whether a boss was there."
    cause("boss_attack", "A big marked boss attack", sure, why, "The summary does not name the attack. Remember, or watch a replay: was there a red flash and a sound?",
          "Learn where to stand for that attack and keep your dodge roll for it.")

    if hits in ("one", "none"):
        sure, why = "ruled out", "It lists one hit." if hits == "one" else "It lists no hit."
    elif hits == "several" and every(*HIT):
        sure, why = "likely", "Several hits are listed and they did most of the damage. If Tailwind or Wind Dancer was active, the first hit removed it, and the next ones land more often."
    else:
        sure, why = "possible", "Several hits are listed, but it is not clear that they did most of the damage." if hits else "The number of hits is not known."
    cause("many_hits", "Several hits, one after another", sure, why, "Count the attackers in the ring, and look for a rare that is Accurate or Hasted.", "Fight from range and near doorways, and do not run through packs.")

    burning = sorted((debuffs or set()) & ({"ignited"} if immune else {"ignited", "poisoned", "bleeding"}))
    slow = [t for t, made_of in parts.items() if made_of in OVER]
    if every("only hits") and not burning:
        sure, why = "ruled out", "Every bar shows only hit damage."
    elif split in OVER or every(*OVER):
        sure, why = "likely", "Most of the biggest bar is damage over time. Evasion and deflection do nothing against that."
    elif slow:
        sure, why = "possible", f"The {' and '.join(slow)} bar is mostly damage over time. Compare how long it is with the others."
    else:
        sure, why = "possible", f"You were {' and '.join(burning)}, but the bar has to show how much that did." if burning else "The split between hits and damage over time is not clear yet."
    cause("over_time", "Burning or bad ground" if immune else "Burning, poison, bleeding or bad ground", sure, why, "Hover every bar. Fire suggests ignite. Chaos Inoculation makes you immune to chaos damage and bleeding, so it was neither." if immune else "Hover every bar. Fire suggests ignite, chaos suggests poison or bad ground, physical suggests bleeding.",
          "Step out of the ground effect" + (". A life flask can't help you, because your Life is always 1." if immune else " and use the life flask early."))

    listed = lambda word: debuffs is not None and word in debuffs
    cause("frozen", "Frozen, so you could not get away", *(("likely", "Frozen is in the debuff list, and you cannot move or dodge then.") if listed("frozen") else
          ("possible", "Frozen is not in the list, but a freeze can end before the last hit." if debuffs else "The debuff list is not known.")),
          "Look for freeze in the debuff list, and whether your Thawing Charm had its charges.", "Wear a Thawing Charm.")
    cause("shock", "Shock made the damage bigger", *(("likely", "Shocked is in the debuff list. It means 20% increased damage taken, next to another cause.") if listed("shocked") else
          ("possible", "Shocked is not in the list, but it may have ended before." if debuffs else "The debuff list is not known.")),
          "Look for shock in the debuff list.", "Leave shocked ground, and wear a Grounding Charm if it happens often.")
    if listed("corrupted blood"):
        cause("corrupted_blood", "Corrupted Blood took extra life", *(("possible", "It is in the debuff list. It makes damage cost extra life. What it does to a Life of 1 is not known here.", "Look at which enemy put it on you.", "Let your energy shield refill before the next pack.") if immune else ("likely", "It is in the debuff list. In 1.0 it makes damage cost extra life, up to half of your maximum. It is not damage over time.",
              "Look at which enemy put it on you.", "Recover past full life to clear it.")))
    ran = a["sprinting"] == "yes" and hits in ("one", "several") and not every("only over time")
    cause("stunned", "Stunned or knocked down", "likely" if ran else "possible", "A hit while sprinting normally knocks you down, and then you cannot evade." if ran else f"A {'big hit' if immune else 'hit that is big for your life'} can stun. The answers do not settle it.",
          "Remember whether you fell over or stood still for a moment.", "Do not sprint near enemies. A Stone Charm helps against stun.")

    dead = a["rare_dead"]
    cause("after_kill", "Something the dead rare left behind", *(("likely", "A rare had just died. Some leave something that explodes a moment later.") if dead == "yes" else
          ("ruled out", "You said that no rare had just died.") if dead == "no" else ("possible", "It is not known whether a rare had just died.")),
          "Read the next rare's modifiers. Volatile Crystals explode where they lie when it dies. Volatile Plants and Volatile Crag send orbs that chase you.", "Step back and wait 3 to 5 seconds before you loot.")

    names = lambda found: " and ".join(sorted(found))
    lowering, bigger = (mods or set()) & {"lower maximum resistance", "penetration"}, (mods or set()) & {"extra damage", "critical hits"}
    no_hit = hits == "none" or split == "only over time" or every("only over time")
    only_hits = (mods or set()) & {"critical hits", "penetration"} if no_hit else set()          # neither does anything to damage over time
    bigger, lowering = bigger - only_hits, lowering - only_hits
    if place == "campaign":
        sure, why = "ruled out", "Campaign areas have no waystone modifiers."
    elif bigger or lowering and elements:
        sure, why = "likely", f"The waystone had {names(bigger | (lowering if elements else set()))}, which makes such hits bigger."
    elif mods and mods & {"less recovery", "fast or accurate monsters"}:
        sure, why = "possible", f"The waystone had {names(mods & {'less recovery', 'fast or accurate monsters'})}. That makes mistakes cost more."
    elif only_hits:
        sure, why = "possible", f"The waystone had {names(only_hits)}, but that only makes hits bigger, and no hit is listed."
    elif mods == {"more monster life"}:
        sure, why = "possible", "More monster life does not make hits bigger, but fights last longer."
    else:
        sure, why = "possible", "None of the usual dangerous ones was there, but others exist." if mods == {"none of these"} else "The waystone's modifiers are not known here."
    cause("map_modifiers", "A dangerous waystone modifier", sure, why, "Read the waystone: lower maximum resistance, penetration, critical hits or extra damage.", "Run the same tier with two modifiers or fewer.")

    causes.sort(key=lambda c: ("likely", "possible", "ruled out").index(c["sure"]))
    known = QUESTIONS | BARS
    question = lambda key: {"id": key, "text": known[key][0], "kind": known[key][1], "choices": [{"value": v, "text": t} for v, t in known[key][2]],
                            **({"from": LIMITS[key][0], "to": LIMITS[key][1]} if key in LIMITS else {})}
    out = [c["title"][0].lower() + c["title"][1:] for c in causes if c["sure"] == "ruled out"]
    return {"topic": "dying", "intro": INTRO, "ruled_out": f"Ruled out for this death: {'; '.join(out)}." if out else None, "questions": [question(k) for k in fitting], "ask": [question(k) for k in ask] or None, "conflicts": [{"questions": list(o[:2]), "text": o[2]} for o in odd],
            "causes": causes if any(v is not None for v in a.values()) else [], "proved": False, "build": facts,
            "means": "These are clues from your answers. The summary covers several seconds. Check the split between hits and damage over time, your life or energy shield before the hit and your resistance inside the map. Change one thing and see whether the next deaths look different.",
            "source": "note: defence.md and bosses.md, checked 2026-12-21"}
