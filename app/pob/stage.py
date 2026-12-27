"""One truth about the character. Every module asks here first and measures the prepared copy, never the raw file.

facts(build, area_level=None) -> {"ok", "class", "ascendancy", "level", "area_level", "area_known", "area_why", "stage", "penalty": {"in_file", "used", "why"},
                                  "main_skill"|None, "unusable": [text], "warnings": [text], "xml": path of the prepared copy, "why_unknown"}
    ok false:       the file could not be read or measured. Every number is None and why_unknown says why.
    unusable:       what stops this build from working as written. While it is not empty, grade nothing as fine.
    area_known false: area_level is assumed from the character level. Say so.
measure(text, inputs=None, config=None)   one engine answer, kept in memory and on disk. All engine runs go through one limit shared by every request:
                                          three side by side, one while the game is open.

build is a path, or {"path", "level", "area_level"}. A level that differs from the file's is refused: the engine cannot level a character up.
Path of Building uses -60 when a file names no penalty, and keeps whatever a file names. Neither is trusted. The penalty of the area is written once
into every settings page of the copy, and a custom line that repeats it is taken out, so it is never subtracted twice. Afterwards confirm() compares it
with the penalty the engine says it used; when they differ there are no numbers at all.
Builds are read and changed as XML, so the way a file is spelled does not matter.
"""
from collections import OrderedDict
from functools import lru_cache
import hashlib
import json
from math import ceil, floor
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import live

# Elemental penalty by area level: notes: defence, from PoE2DB.
ACTS = ((65, "maps", -60), (60, "Act 6", -50), (54, "Act 5", -40), (45, "Act 4", -30), (33, "Act 3", -20), (16, "Act 2", -10), (1, "Act 1", 0))
AREA_BY_LEVEL = ((65, 65), (66, 66), (75, 74), (85, 79), (90, 80), (100, 80))     # usual map for a character level, own estimate
HIGHEST_AREA = 100
KEEP = 300                # engine answers kept on disk
IN_MEMORY = 60            # and in memory
COPIES = 60               # prepared builds kept on disk
ANSWER = b"12"             # change it when describe() adds something: older saved answers are not used then
PARALLEL = 3              # engine runs side by side; one while the game is open
# The attacks every weapon has without a gem: the PlayerDefault gems in the engine's Data/Gems.lua, and bare hands.
BASIC = {"Punch", "Bow Shot", "Crossbow Shot", "Dagger Stab", "Grenade", "Mace Strike", "Quarterstaff Strike", "Spear Stab", "Spear Throw", "Sword Slash"}
# One goal for resistances, the same on every page: 75% from the first maps on, none in the campaign, because no source gives one there.
RESIST_GOAL = 75
CHAOS_BY_LEVEL = ((65, 0), (66, 0), (75, 30), (85, 40), (90, 50), (100, 50))  # planning goals of notes: defence
CAMPAIGN_SPIRIT = ((11, 30), (33, 30), (54, 40))       # from this area level on a quest gives this much: sources.json, Act 1, 3 and 5
PENALTY = "resistancePenalty"
ENGINE_DEFAULT = -60      # what Path of Building uses when nothing is set: engine/Modules/CalcSetup.lua
PENALTY_LINE = re.compile(r"-(?:10|20|30|40|50|60)% to all Elemental Resistances(?:\r?\n)?", re.I)
TAG = re.compile(r"""<!--.*?-->|<!\[CDATA\[.*?\]\]>|<(?:[^<>"']|"[^"]*"|'[^']*')*>""", re.S)
LOWERED = re.compile(r"-\d+% to (?:all Elemental|Fire|Cold|Lightning)[\w ]* Resistances?", re.I)
FAILED = (OSError, ValueError, RuntimeError, live.subprocess.TimeoutExpired)


class Unreadable(ValueError):
    """Its text is written here and may be shown."""


def between(table, level):
    for (a, x), (b, y) in zip(table, table[1:]):
        if a <= level <= b:
            return round(x + (y - x) * (level - a) / (b - a))
    return table[0][1] if level < table[0][0] else table[-1][1]


def usual_area(level):
    return max(1, level) if level < 65 else between(AREA_BY_LEVEL, level)


def act(area):
    return next((name, penalty) for start, name, penalty in ACTS if area >= start)


CHAOS_IMMUNE = "Chaos Inoculation makes you immune to chaos damage."


def resist_goal(element, level, area, chaos_immune=False):
    """The one rule. None: no goal in this stage, or already immune."""
    return None if area < 65 or element == "chaos" and chaos_immune else between(CHAOS_BY_LEVEL, level) if element == "chaos" else RESIST_GOAL


def resist_words(element, now, level, area, chaos_immune=False):
    """{"goal", "short", "good", "say"}: how a resistance stands, in the words every page uses."""
    goal = resist_goal(element, level, area, chaos_immune)
    out = {"goal": goal, "short": None, "good": None}
    if element == "chaos" and chaos_immune:
        return out | {"say": CHAOS_IMMUNE}
    if goal is None:
        return out | {"say": "Can wait until maps" if element == "chaos" else f"No goal yet. Maps ask for {RESIST_GOAL}%."}
    out |= {"short": max(0, ceil(goal - now)), "good": now >= goal}
    if element != "chaos":
        return out | {"say": "At the goal" if now >= goal else f"{out['short']}% short"}
    if now < goal:
        return out | {"say": f"Aim for {goal}% for now"}
    return out | {"say": f"Enough for now, the goal is {goal}%"} if goal else out | {"good": None, "say": "Can wait until later maps"}


def stage_name(area):
    name, _ = act(area)
    return name if name != "maps" else f"maps, tier {min(area - 64, 16)}"


def area_number(value):
    """A usable area level, or None."""
    if isinstance(value, bool) or not re.fullmatch(r"\d{1,3}", str(value).strip()):
        return None
    return int(value) if 1 <= int(value) <= HIGHEST_AREA else None


# Reading and preparing a build. No engine yet.

def parse(text):
    """The file as a tree. Raises Unreadable when it is damaged."""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)         # Path of Building lets them through, XML does not
    # Path of Building writes line breaks inside attributes as they are. XML would turn them into spaces and join the lines.
    keep = lambda tag: tag[0] if tag[0].startswith("<!") else re.sub(r"""=\s*("[^"]*"|'[^']*')""", lambda v: re.sub(r"\r?\n", "&#10;", v[0]).replace("\t", "&#9;"), tag[0])
    try:
        return ET.fromstring(TAG.sub(keep, text))
    except (ET.ParseError, ValueError):
        raise Unreadable("This build file is damaged or cut off. Export it again.") from None


def write(tree):
    """The spelling that Path of Building reads: it drops numeric entities, so line breaks stand as they are. Every & of the content is already escaped."""
    text = ET.tostring(tree, encoding="unicode")
    return text.replace("&#10;", "\n").replace("&#13;", "").replace("&#09;", "\t").replace(" />", "/>")


def number(text):
    try:
        found = float(text)
        return int(found) if found == int(found) else found
    except (TypeError, ValueError, OverflowError):
        return None


def tidy_config(config):
    """(<Config> with nothing but settings pages, the page in use), read the way Path of Building does: a second page with the same number replaces
    the first, and settings outside a page belong to page 1. None gives an empty one."""
    pages = {}
    for child in config if config is not None else ():
        if child.tag == "ConfigSet":
            pages[number(child.get("id")) or 1] = child
        else:
            pages.setdefault(1, ET.Element("ConfigSet", id="1")).append(child)
    pages = pages or {1: ET.Element("ConfigSet", id="1")}
    active = number(config.get("activeConfigSet")) if config is not None else None
    active = active if active in pages else 1 if active is None and 1 in pages else next(iter(pages))
    out = ET.Element("Config", {**(config.attrib if config is not None else {}), "activeConfigSet": str(active)})
    for name, page in pages.items():
        page.set("id", str(name))
        out.append(page)
    return out, pages[active]


def own_config(tree):
    """The <Config> in use: Path of Building reads one after the other, so the last one counts."""
    found = tree.findall("Config")
    return found[-1] if found else None


def set_inputs(config, inputs):
    for page in config:
        for old in [e for e in page if e.tag in ("Input", "Placeholder") and e.get("name") in inputs]:
            page.remove(old)
        for at, (name, value) in enumerate(inputs.items()):
            page.insert(at, ET.Element("Input", {"name": name, "string" if isinstance(value, str) else "number": str(value)}))


def put_config(tree, config):
    for old in tree.findall("Config"):
        tree.remove(old)
    tree.append(config)


def with_settings(text, config, inputs):
    """The build with this <Config> block (None keeps its own) and these inputs in every settings page."""
    tree = parse(text)
    new, _ = tidy_config(own_config(tree) if config is None else parse(config) if config else None)
    set_inputs(new, inputs)
    put_config(tree, new)
    return write(tree)


def config_of(text):
    found = own_config(parse(text))
    return write(found).strip() if found is not None else ""


def custom_lines(page):
    """[(element, attribute or None for its text, the custom lines)] that are switched on in a settings page."""
    return [(e, None, e.text or "") for e in page if e.tag == "CustomModifierBlock" and e.get("enabled", "true") == "true"] \
        + [(e, "string", e.get("string") or "") for e in page if e.tag == "Input" and e.get("name") == "customMods"]


def read_build(path):
    try:
        text = Path(path).read_bytes().decode("utf-8-sig")
    except (OSError, ValueError, TypeError):
        raise Unreadable("The build file could not be read.") from None
    if not re.search(r"<PathOfBuilding2?\b", text):
        raise Unreadable("This is not a Path of Building file with a character level.")
    head = parse(text).find("Build")
    level = number(head.get("level")) if head is not None else None
    if not isinstance(level, int) or not 1 <= level <= 100:
        raise Unreadable("This is not a Path of Building file with a character level.")
    word = lambda key: head.get(key) if head.get(key) not in ("", "None") else None
    return {"path": str(path), "name": Path(path).stem, "text": text, "level": level, "class": word("className"), "ascendancy": word("ascendClassName")}


def _area(build, given):
    """(area level, known, why)"""
    wrong = ""
    if given is not None:
        level = area_number(given)
        if level:
            return level, True, "You gave this area."
        wrong = "That is not an area level from 1 to 100. "
    level = usual_area(build["level"])
    where = f"maps because of level {build['level']}" if level >= 65 else f"{act(level)[0]} because of level {build['level']}"
    return level, False, wrong + f"Your area is unknown: assumed {where}."


def prepare(build, area_level=None):
    """The build with the one right penalty. Raises Unreadable."""
    given = build if isinstance(build, dict) else {"path": build}
    if not given.get("path"):
        raise Unreadable("No build was given.")
    found = read_build(given["path"])
    asked = given.get("level")
    if asked is not None and asked != found["level"]:
        raise Unreadable(f"This file is a level {found['level']} character. Export it again to see level {str(asked)[:5]}.")
    area, known, why = _area(found, given.get("area_level") if area_level is None else area_level)
    name, used = act(area)
    tree, notes, removed = parse(found["text"]), [], 0
    config, page = tidy_config(own_config(tree))
    named = [number(e.get("number", e.get("string"))) for e in page if e.tag == "Input" and e.get("name") == PENALTY]
    in_file = named[-1] if named else None
    for each in config:
        for element, attribute, lines in custom_lines(each):
            left, count = PENALTY_LINE.subn("", lines)
            if count:
                removed += count
                if attribute:
                    element.set(attribute, left)
                else:
                    element.text = left
    where = "In maps" if name == "maps" else f"In {name}"
    text = f"{where} fire, cold and lightning resistance are {-used} lower." if used else "Act 1 has no resistance penalty."
    if in_file is not None and in_file != used:
        text += f" Your file says {-in_file}; that is not used."
        notes.append(f"Your file uses a different resistance penalty ({in_file}). This page uses {used}. Compare the resistances in the game, inside the area.")
    if removed:
        notes.append("Your file also had a line of its own that lowers all resistances like the penalty does. It was left out, so that it does not count twice.")
    if any(LOWERED.search(lines) for _, _, lines in custom_lines(page)):
        notes.append("Your file has a line of its own that lowers a resistance. It is counted on top of the penalty.")
    if name != "maps" and found["level"] >= 65:
        notes.append("In maps your fire, cold and lightning resistance will be lower than shown here, because the penalty there is 60.")
    set_inputs(config, {PENALTY: used})
    put_config(tree, config)
    return {**found, "text": write(tree), "area_level": area, "area_known": known, "area_why": why,
            "stage": stage_name(area), "penalty": {"in_file": in_file, "used": used, "why": text}, "notes": notes}


def confirm(prepared, summary):
    """Raises Unreadable unless the engine used exactly the penalty that is claimed."""
    seen = summary.get("config")
    used = None if seen is None else seen.get(PENALTY, ENGINE_DEFAULT) if isinstance(seen, dict) else ENGINE_DEFAULT     # an empty table comes as a list
    wanted = prepared["penalty"]["used"]
    if used is None or number(used) != wanted:
        said = "does not say which it used" if used is None else f"used {used}"
        raise Unreadable(f"The resistance penalty of this area is {wanted}, but Path of Building {said}. No numbers are shown, because they would be wrong. Export the build again.")


def _tidy(folder, pattern, keep):
    ages = {}
    for path in folder.glob(pattern):
        try:
            ages[path] = path.stat().st_mtime
        except OSError:                                              # another request was quicker
            pass
    for old in sorted(ages, key=ages.get)[:-keep]:
        try:
            old.unlink(missing_ok=True)
        except OSError:                                              # open elsewhere, so next time
            pass


def _write(path, data, pattern, keep):
    path.parent.mkdir(parents=True, exist_ok=True)
    spare = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        spare.write_bytes(data)
        for attempt in range(10):
            try:
                os.replace(spare, path)
                break
            except PermissionError:                                  # Windows, while another request writes or reads the same file
                if attempt == 9:
                    raise
                time.sleep(0.02)
    finally:
        spare.unlink(missing_ok=True)
    _tidy(path.parent, pattern, keep)


def save_copy(prepared):
    data = prepared["text"].encode("utf-8")
    path = live.STATE / "prepared" / (hashlib.sha256(data).hexdigest()[:32] + ".xml")
    if path.is_file():
        os.utime(path)                                               # still in use, so not the next to be thrown away
    else:
        _write(path, data, "*.xml", COPIES)
    return str(path)


# The engine: one shared limit, one run per question, bounded memory.

class Pending(RuntimeError):
    """Not measured yet, and this call may not wait for it."""


CACHE = OrderedDict()
_memory = threading.Lock()
_running = {}             # key: Event with the answer or the error of a run that is under way
_free = threading.Condition()
_busy = 0
def game_running():
    """True when the game is open."""
    return live.playing()


class Turn:
    """Waits until one more engine may run."""
    def __enter__(self):
        global _busy
        with _free:
            while _busy and (_busy >= PARALLEL or game_running()):
                _free.wait(2)
            _busy += 1

    def __exit__(self, *_):
        global _busy
        with _free:
            _busy -= 1
            _free.notify_all()


@lru_cache(1)
def engine_version():
    """Answers of another engine version are never reused."""
    return hashlib.sha256(b"".join(p.read_bytes() for p in (HERE / "host.lua", live.ENGINE / "manifest.xml") if p.is_file())).digest()


def _remember(key, found):
    with _memory:
        CACHE[key] = found
        CACHE.move_to_end(key)
        while len(CACHE) > IN_MEMORY:
            CACHE.popitem(last=False)


def remembered(key):
    with _memory:
        if key in CACHE:
            CACHE.move_to_end(key)
            return CACHE[key]
    try:
        found = json.loads((live.STATE / "measured" / (key + ".json")).read_text(encoding="utf-8"))
        if isinstance(found["stats"], dict):
            _remember(key, found)
            return found
    except (OSError, ValueError, LookupError, TypeError):
        pass
    return None


_reading = threading.Lock()


def item_levels(path, summary, tree):
    """{slot: the level the engine works out for the item worn there}, one more run for each set of items. None when the engine did not answer, or when
    it would have to be asked and path is None."""
    slots = [str(i["slot"]) for i in summary.get("gear") or [] if i.get("slot")]
    items = tree.find("Items")
    if not slots:
        return {}
    key = hashlib.sha256(ANSWER + engine_version() + json.dumps(slots).encode() + (ET.tostring(items) if items is not None else b"")).hexdigest()
    with _reading:                                 # the same items are asked for once, also when several questions start together
        found = remembered(key)
        if found is None and path is None:
            return None
        if found is None:
            try:
                rows = live.engine("parts", timeout=120, xml=str(path), items=[{"slot": s} for s in slots])["items"]
                needs = {r["slot"]: max(r["required_level"], base_level(r.get("base"))) for r in rows if isinstance(r.get("required_level"), (int, float))}
            except (*FAILED, LookupError, TypeError, AttributeError):
                return None
            found = {"stats": {}, "needs": needs}
            keep(key, found)
        return found["needs"]


@lru_cache(1)
def _base_levels():
    out = {}
    for path in (live.ENGINE / "Data/Bases").glob("*.lua"):
        for body in re.findall(r'^itemBases\["[^"]+"\] = \{\n(.*?)^\}', path.read_text(encoding="utf-8"), re.S | re.M):
            name, need = re.search(r'^\tname = "([^"]+)"', body, re.M), re.search(r"^\treq = \{[^}]*\blevel = (\d+)", body, re.M)
            if name:
                out.setdefault(name[1], []).append(int(need[1]) if need else 0)
    return {name: min(levels) for name, levels in out.items()}      # a few names stand for two bases: the lower one is certain


def base_level(name):
    """The level an item type needs. The engine lets a lower number in the item's text win."""
    return _base_levels().get(name, 0)


@lru_cache(1)
def base_defences():
    """{item type: {"type", "Armour", "Evasion", "EnergyShield"}} of everything that gives one of the three."""
    out = {}
    for path in (live.ENGINE / "Data/Bases").glob("*.lua"):
        for body in re.findall(r'^itemBases\["[^"]+"\] = \{\n(.*?)^\}', path.read_text(encoding="utf-8"), re.S | re.M):
            name, kind, gives = (re.search(p, body, re.M) for p in (r'^\tname = "([^"]+)"', r'^\ttype = "([^"]+)"', r"^\tarmour = \{([^}]*)\}"))
            amount = {k: float(n) for k, n in re.findall(r"\b(Armour|Evasion|EnergyShield) = ([\d.]+)", gives[1])} if name and kind and gives else {}
            if amount:
                out[name[1]] = {"type": kind[1], "Armour": 0, "Evasion": 0, "EnergyShield": 0} | amount
    return out


def defence(summary, area):
    """("armour", "evasion", "energy shield" or None, why there is none). What he builds on is what most of his defence comes from, when the armour he wears
    says the same. One energy shield counts as three armour or evasion: about what bases of the same level give."""
    stats, names = summary["stats"], {"Armour": "armour", "Evasion": "evasion", "EnergyShield": "energy shield"}
    weigh = lambda d: {k: (d.get(k) or 0) * (3 if k == "EnergyShield" else 1) for k in names}
    bases = [weigh(d) for i in summary.get("gear") or [] if (d := base_defences().get(i.get("base")))]
    has, worn = weigh(stats), {k: sum(b[k] / sum(b.values()) for b in bases) for k in names}      # each piece counts once
    top = max(has, key=has.get)
    import defcheck
    even = defcheck.MONSTER_ACCURACY[max(1, min(area, len(defcheck.MONSTER_ACCURACY))) - 1]
    real = len(bases) >= 2 and has[top] >= 50 or sum(has.values()) and (defcheck.evade_chance(sum(has.values()), even) or 0) >= 10      # the size that would avoid one hit in ten
    if not real:
        return None, "You have too little armour, evasion or energy shield to tell what you build on, so there is no goal."
    if has[top] >= .6 * sum(has.values()) and (not bases or worn[top] >= .5 * len(bases)):
        return names[top], None
    mix = [names[k] for k in names if has[k] >= .2 * sum(has.values()) or worn[k] >= .2 * len(bases)]
    return None, f"Your defence is split between {', '.join(mix[:-1])} and {mix[-1]}, so there is no single goal."


def keep(key, found):
    _remember(key, found)
    try:                                           # a full disk must not cost him the answer
        _write(live.STATE / "measured" / (key + ".json"), json.dumps(found).encode("utf-8"), "*.json", KEEP)
    except OSError:
        pass


def _run(key, data):
    with Turn(), tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "build.xml"
        path.write_bytes(data)
        found = live.engine("summary", timeout=120, xml=str(path))
        tree = parse(data.decode("utf-8"))
        levels = item_levels(path, found, tree)
    found = describe(found, tree, levels or {})
    if levels is not None:                         # otherwise the next question tries again
        keep(key, found)
    return found


def measure(text, inputs=None, config=None, wait=True):
    """The engine's summary of a prepared build, optionally with other settings. Requests for the same question share one run and its failure."""
    data = (with_settings(text, config, inputs or {}) if inputs or config is not None else text).encode("utf-8")
    key = hashlib.sha256(ANSWER + engine_version() + data).hexdigest()
    found = remembered(key)
    if found is not None:
        return found
    if not wait:
        raise Pending("Still being measured.")
    with _memory:
        theirs = _running.get(key)
        mine = None if theirs else _running.setdefault(key, {"done": threading.Event()})
    if theirs:
        theirs["done"].wait()
        if "error" in theirs:
            raise theirs["error"]
        return theirs["found"]
    try:
        mine["found"] = remembered(key) or _run(key, data)
        return mine["found"]
    except BaseException as exc:
        mine["error"] = exc if isinstance(exc, FAILED) else RuntimeError("PoB engine stopped")
        raise
    finally:
        with _memory:
            del _running[key]
        mine["done"].set()


# What the engine's answer says about the build.

def said_level(text):
    """The level that the text of an item asks for. Line by line and without runs of spaces, which would take the pattern hours."""
    for line in text.splitlines():
        if said := re.match(r"(?:Level ?Req|Requires ?:? ?Level|Level) ?:? ?(\d{1,4})(?!\d)", " ".join(line.split()), re.I):
            return int(said[1])
    return 0


def describe(summary, text, levels=None):
    """Adds what the engine leaves out and the file knows. groups: granted (by an item or the tree, so without a level to reach). Gems: corrupted
    (nothing can raise it any more), off. Gear: required_level, the highest of the engine, the item type and the text; missing when the engine gave none. unread: slots
    with an item that the engine could not read. text may be a tree already; without levels those of the same items are used when they are known."""
    tree = parse(text) if isinstance(text, str) else text
    levels = (item_levels(None, summary, tree) or {}) if levels is None else levels
    skills, items = tree.find("Skills"), tree.find("Items")

    def in_use(parent, kind, key):
        sets = parent.findall(kind) if parent is not None else []
        return next((x for x in sets if number(x.get("id")) == number(parent.get(key))), sets[0] if sets else parent)
    page = in_use(skills, "SkillSet", "activeSkillSet")
    left = page.findall("Skill") if page is not None else []
    for group in summary.get("skills") or []:
        names = [data_name(g["name"]) for g in group["gems"]]
        same = next((x for x in left if [data_name(g.get("nameSpec")) for g in x.findall("Gem")] == names), None)
        if same is None:
            continue
        left.remove(same)
        if same.get("source"):
            group["granted"] = True
        for gem, saved in zip(group["gems"], same.findall("Gem")):
            if saved.get("corrupted") == "true":
                gem["corrupted"] = True
            if saved.get("enabled") == "false":
                gem["off"] = True
    page = in_use(items, "ItemSet", "activeItemSet")
    needs = {}
    for item in items.findall("Item") if items is not None else ():
        needs[item.get("id")] = said_level(item.text or "")
    worn = {x.get("name"): needs[x.get("itemId")] for x in page.findall("Slot") if x.get("itemId") in needs} if page is not None else {}
    for item in summary.get("gear") or []:
        if levels.get(item.get("slot")) is not None:
            item["required_level"] = max(levels[item["slot"]], worn.get(item["slot"], 0))
        elif worn.get(item.get("slot"), 0) > summary["level"]:       # too high is certain even then
            item["required_level"] = worn[item["slot"]]
    summary["words"] = words(summary.get("main_kind"))
    summary["unread"] = sorted(worn.keys() - {i.get("slot") for i in summary.get("gear") or []})
    return summary


def words(kind):
    """How to speak of the main skill: a spell is cast, nothing is shot."""
    kind = kind if kind in ("attack", "spell") else "other"
    one, many = {"attack": ("attack", "Attacks"), "spell": ("cast", "Casts"), "other": ("use", "Uses")}[kind]
    return {"kind": kind, "hit": "Damage per hit", "rate": f"{many} per second", "mana": f"Mana per {one}", "a_second": f"{many.lower()} a second"}


def campaign_spirit(level):
    """The most Spirit that quests can have given a character of this level."""
    return sum(n for start, n in CAMPAIGN_SPIRIT if level >= start)


def campaign_missing(summary):
    """All Spirit comes from what he wears, so the file leaves out what the campaign gave. Path of Building files often do."""
    lines = lambda i: (i.get("mods") or {}).values() if isinstance(i.get("mods") or {}, dict) else i["mods"]
    worn = sum((i.get("base_spirit") or 0) + sum(int(n) for m in lines(i) for n in re.findall(r"^\+(\d+) to Spirit$", m))
               for i in summary.get("gear") or [] if not i.get("idle"))           # a sceptre of the other weapon set gives nothing now
    stats = summary["stats"]
    return bool(campaign_spirit(summary["level"])) and (stats.get("Spirit") or 0) <= worn * stats.get("SpiritScale", 1) + 0.5


def campaign_more(summary):
    """How much omitted quest Spirit could add to the file's total."""
    return round(campaign_spirit(summary["level"]) * summary["stats"].get("SpiritScale", 1)) if campaign_missing(summary) else 0


def open_spirit(summary):
    """{gem: (why nobody here knows what it takes, what the engine set aside for it all the same)} of every gem that is on."""
    out = {}
    for group in summary.get("skills") or []:
        for gem in group["gems"] if group.get("enabled", True) and not group.get("granted") else ():
            cost = None if gem.get("support") or gem.get("off") else gem_spirit(gem)
            guessed = cost and data_name(gem["name"]) == "Spectre: {0}" and not gem.get("monster")
            if cost and (cost["why_unknown"] or guessed):
                out[gem["name"]] = cost["why_unknown"] or "Path of Building counts it without its monster.", out.get(gem["name"], (None, 0))[1] + (gem.get("booked") or 0)
    return out


def spirit(summary):
    """The one verdict on Spirit: None when it is enough, else {"sure", "short", "text"}. Not sure: the file leaves out the campaign, and with it the Spirit
    can be enough, or nobody here knows what one of the gems takes. Then only the game knows, and nothing is graded. With such a gem there is also "open", those
    gems, and "need", what all others take: when that alone is too much, it is certain."""
    s, free, open_ = summary["stats"], summary["stats"].get("SpiritUnreserved"), open_spirit(summary)
    if open_:
        names = " and ".join(open_)
        told = "Spirit: check it in the game. " + " ".join(f"{name} takes Spirit. {why}" for name, (why, _) in open_.items())
        if None in (free, s.get("Spirit")):
            return {"sure": False, "short": None, "text": told, "open": list(open_), "need": None}
        have, need = round(s["Spirit"]), max(0, round(s["Spirit"] - free - sum(booked for _, booked in open_.values())))
        more = campaign_more(summary)
        shown = f"Your file shows {have} without the campaign, and with all its quests you have {have + more}" if more else f"You have {have}"
        if need > have + more:
            return {"sure": True, "short": need - have - more, "open": list(open_), "need": need,
                    "text": f"Spirit: your buffs need at least {need}, and what {names} takes comes on top. {shown}, so at least {need - have - more} are missing."}
        return {"sure": False, "short": None, "open": list(open_), "need": need, "text": f"{told} " + (f"Your other buffs need {need}. " if need else "") + f"{shown}."}
    if not (free is not None and free < 0 or any("unreserved Spirit is negative" in str(w) for w in summary.get("warnings") or [])):
        return None
    if None in (free, s.get("Spirit")):
        return {"sure": True, "short": None, "text": "Spirit: your buffs need more than you have."}
    have, need, more = round(s["Spirit"]), round(s["Spirit"] - free), campaign_more(summary)
    if not more:
        return {"sure": True, "short": need - have, "text": f"Spirit: your buffs need {need}, you have {have}."}
    quests = {30: "the quest in Act 1", 60: "the quests in Act 1 and Act 3", 100: "the three quests"}[campaign_spirit(summary["level"])]
    if have + more < need:
        return {"sure": True, "short": need - have - more, "text": f"Spirit: your buffs need {need}. Your file shows {have} without the campaign. Even with {quests} for it you have {have + more}, so {need - have - more} are missing."}
    return {"sure": False, "short": need - have, "text": f"Spirit: check it in the game. Your buffs need {need}. Your file shows {have}. With {quests} for Spirit it would be {have + more}. Check your character panel."}


def mana_first(stats, types=None):
    """Whether his mana takes damage before his life: "all" of it, "some", or None. types: of these kinds of damage only."""
    shares = [stats.get("ManaTakes" + t.title()) or 0 for t in types or ("physical", "fire", "cold", "lightning", "chaos")]
    return "all" if min(shares) >= 100 else "some" if max(shares) > 0 else None


def places(worn):
    """Every row of the engine's worn_check for the weapon set in use, with those outside the ten usual slots."""
    return [*(worn or ()), *(x for w in worn or () if w["slot"] == "Gems" and isinstance(w.get("also"), list) for x in w["also"])]


def without_unusable(summary, worn):
    """The build as it is once everything he can't use is off: its Spirit and attributes, and the gear that is left."""
    gems, off = next((w for w in worn or () if w["slot"] == "Gems"), {}), {w["slot"] for w in places(worn) if w.get("off") and not w.get("idle")}
    if not off or gems.get("spirit") is None or gems.get("spirit_free") is None:
        return summary
    left = {"Spirit": gems["spirit"], "SpiritUnreserved": gems["spirit_free"]} | {a: gems["has"][a.lower()] for a in ("Str", "Dex", "Int")}
    return summary | {"stats": summary["stats"] | left, "gear": [i for i in summary.get("gear") or [] if i.get("slot") not in off]}


def cannot_summon(summary, worn=None, extra=0):
    """Why his main skill can't be used for want of Spirit, or None. Only when it is certain: its own Spirit is more than he has with all the campaign's quests,
    whatever else he turns off. worn: the engine's worn_check, because a sceptre he can't use gives nothing. extra: Spirit that a change would add."""
    less = without_unusable(summary, worn)
    found, gem = spirit(less), main_gem(less)
    cost = gem and gem_spirit(gem)
    if not (found and found["sure"] and cost and cost["spirit"]) or cost["free"] or less["stats"].get("SpiritUnreserved") is None:
        return None
    have = round(less["stats"]["Spirit"]) + campaign_more(less)
    said = (" with all the campaign's quests" if campaign_more(less) else "") + (" and without what you can't use" if less["stats"]["Spirit"] < summary["stats"].get("Spirit", 0) - 0.5 else "")
    return f"Spirit: {gem['name']} needs {cost['spirit']}, and you have {have}{said}." if cost["spirit"] > have + extra + 0.5 else None


FROM_ITEM = "This skill comes with an item or your tree, so there is no gem of it to raise."


def from_item(summary):
    """Whether his main skill is granted, so that no gem level may be named for it. A gem of his inside a granted skill is still his."""
    group, gem = next((g for g in summary.get("skills") or [] if g.get("main") and g.get("granted")), None), main_gem(summary)
    own = next((g for g in group["gems"] if not g.get("support")), None) if group else None
    return bool(group) and (gem is None or own is None or data_name(gem["name"]) == data_name(own["name"]))


def too_high(summary):
    """([(gem, its level, the highest allowed)], [(item, slot, the level it needs)]) that the character level does not allow."""
    level, gems = summary["level"], {}
    for group in summary.get("skills") or []:
        if not group.get("enabled", True):
            continue
        given = next((g for g in group["gems"] if not g.get("support")), None) if group.get("granted") else None      # only this one comes with the item
        for gem in group["gems"]:
            if gem is given or gem.get("support") or gem.get("off") or gem["name"] in BASIC or not gem.get("level"):
                continue
            allowed, own = usable_gem_level(gem["name"], level), gem["level"]      # without the levels of a corruption: unfit()
            if allowed and allowed < 20 and own > allowed:
                gems[gem["name"]] = max(own, gems.get(gem["name"], (0,))[0]), allowed
    gear = [(str(i.get("name")).removeprefix("Guide item, "), str(i.get("slot")), i["required_level"]) for i in summary.get("gear") or [] if i.get("required_level", 0) > level]
    return [(name, *found) for name, found in gems.items()], gear


def unchecked(summary):
    """[(item, slot)] whose requirements nobody could tell. That is not the same as met."""
    return [(str(i.get("name")).removeprefix("Guide item, "), str(i.get("slot"))) for i in summary.get("gear") or [] if i.get("required_level") is None] \
        + [(f"the item in {slot}", slot) for slot in summary.get("unread") or []]


@lru_cache(1)
def effects():
    """{id: {"name", "asks": {gem level: the character level it needs}, "words": what it does, "spirit": {gem level: Spirit}, "each": that is for each minion, "free": so many
    minions cost nothing, "unsaid": it takes Spirit and the data does not say how much}} of every effect in the engine's own files."""
    out = {}
    for path in sorted((live.ENGINE / "Data/Skills").glob("*.lua")):
        for key, body in re.findall(r'^skills\["([^"]+)"\] = \{\n(.*?)^\}', path.read_text(encoding="utf-8"), re.S | re.M):
            text = lambda word: (re.search(rf'^\t{word} = "((?:[^"\\\n]|\\.)*)"', body, re.M) or ("", None))[1]
            by_level = lambda word: {int(n): int(value) for n, value in re.findall(rf"^\t\t\[(\d+)\] = \{{.*?\b{word} = (\d+)", body, re.M)}
            words, spirit, free = text("description"), by_level("spiritReservationFlat"), re.search(r'"first_X_minions_have_0_base_spirit_reservation", (\d+)', body)
            out[key] = {"name": text("name"), "asks": by_level("levelRequirement"), "words": words and words.replace("\\n", " ").replace('\\"', '"'), "spirit": spirit, "each": "[SkillType.MultipleReservation] = true" in body,
                        "free": int(free[1]) if free else 0, "unsaid": not spirit and "[SkillType.HasReservation] = true" in body and not re.search(r"^\tfrom(?:Item|Tree) = true", body, re.M)}
    return out


@lru_cache(1)
def gem_rows():
    """[(what Gems.lua says about a gem in words, all of its text)]. "grantedEffectId" names the gem's own effect."""
    gems = live.ENGINE / "Data/Gems.lua"
    return [(dict(re.findall(r'^\t\t(\w+) = "?([^"\n]*?)"?,$', body, re.M)), body)
            for body in re.findall(r'^\t\["[^"]+"\] = \{\n(.*?)^\t\}', gems.read_text(encoding="utf-8") if gems.is_file() else "", re.S | re.M)]


def data_name(name):
    """The name in Gems.lua. A file names the monster behind the gem, and the engine calls the gem Summon Spectre or Tamed Companion."""
    return {"Summon Spectre": "Spectre: {0}", "Tamed Companion": "Companion: {0}"}.get(name) or re.sub(r"^(Spectre|Companion): .*", r"\1: {0}", name or "")


@lru_cache(1)
def gem_texts():
    """{(gem, is it a support): what it does, or None} in the game's own words, from the gem's own effect: a shot has the name of its crossbow gem and another text.
    What an item or the tree grants without a gem is found by the name of its effect."""
    out, known = {}, effects()
    for word, _ in gem_rows():
        key = word["name"], word.get("gemType") == "Support"
        out[key] = out.get(key) or known.get(word.get("grantedEffectId"), {"words": None})["words"]
    gems = {name for name, _ in out}
    for effect in known.values():
        if effect["words"] and effect["name"] not in gems:
            out.setdefault((effect["name"], False), effect["words"])
    return out


@lru_cache(1)
def spectres():
    """({monster: {the Spirit that one of it takes}}, {the monster's id, as skillMinion in a file: its Spirit}). A few names stand for monsters that differ in it."""
    file, out, ids = live.ENGINE / "Data/Spectres.lua", {}, {}
    for key, body in re.findall(r'^minions\["([^"]+)"\] = \{\n(.*?)^\}', file.read_text(encoding="utf-8") if file.is_file() else "", re.S | re.M):
        name, cost = re.search(r'^\tname = "([^"]*)"', body, re.M), re.search(r"^\tspectreReservation = (\d+),", body, re.M)
        ids[key] = int(cost[1]) if cost else None
        if name:
            out.setdefault(name[1], set()).add(ids[key])
    return out, ids


@lru_cache(1)
def spirit_gems():
    """{gem: its effect} of every gem that takes Spirit. A gem is found by its own effect, because the effect can have another name: Skeletal Sniper Minion."""
    out = {}
    for word, _ in gem_rows():
        effect = effects().get(word.get("grantedEffectId"))
        if effect and word.get("gemType") != "Support" and (effect["spirit"] or effect["unsaid"]):
            out.setdefault(word["name"], effect)
    return out


def gem_spirit(gem):
    """spirit_cost() of a gem of the build. When the engine worked out what one costs him, with supports and everything that makes it cheaper, that number counts."""
    cost, own = spirit_cost(gem["name"], gem.get("level"), gem.get("spec"), gem.get("monster")), gem.get("booked_each")
    if not (cost and cost["spirit"] and own) or cost["free"] or ceil(own - 0.01) == cost["spirit"]:
        return cost
    own = ceil(own - 0.01)
    return cost | {"spirit": own, "text": cost["text"].replace(f"{cost['spirit']} Spirit", f"{own} Spirit", 1).removesuffix(".") + f". Without your supports and items it would be {cost['spirit']}."}


def spirit_cost(name, gem_level=None, spec=None, monster=None):
    """What a gem takes at this level, before supports and other bonuses: {"spirit": number or None, "each": for each minion, "free": so many minions cost nothing, "text", "why_unknown"}. None: it takes no Spirit.
    spec: the gem's name in the file, which can name the monster. monster: what the chosen monster of a Spectre asks for, when that is known."""
    gem = spirit_gems().get(data_name(name))
    if not gem:
        return None
    levels, why, more = set(gem["spirit"].values()), None, ""
    cost = gem["spirit"].get(gem_level) or (min(levels) if len(levels) == 1 else None)
    if data_name(name) == "Spectre: {0}":                    # its own number is only a stand-in for that of the monster
        known = next((spectres()[0][m] for m in (re.sub("^Spectre: ", "", x or "") for x in (spec, name)) if m in spectres()[0]), ())
        cost = monster or (min(known) if len(known) == 1 and None not in known else None)
        why = None if cost else "How much depends on the monster, and your file does not say which one it is."
    elif not cost:
        why = "How much depends on the gem level." if levels else "How much is not known here."
    elif len(levels) > 1:
        more = f" at gem level {gem_level}"
    text = f"{cost} Spirit" + (" for each minion" if gem["each"] else "") + more + (f". The first {gem['free']} are free" if gem["free"] else "") if cost else f"Spirit. {why}"
    return {"spirit": cost, "each": gem["each"], "free": gem["free"], "text": f"Takes {text.rstrip('.')}.", "why_unknown": why}


@lru_cache(1)
def skill_gems():
    """{skill gem: {"asks": {gem level: the character level it needs}, "Str", "Dex", "Int": the shares of its attribute formula, "melee"}} from the engine's own files.
    A gem is found by its name in Gems.lua, and its levels by the effect it names there, never by the name of an effect: crossbow ammunition has a second
    effect with the gem's name, the shot, which asks for nothing. Left out, so nothing is said about them: gems with one fixed level, and a name whose gems ask for different levels."""
    out, unsure = {}, set()
    for word, body in gem_rows():
        most = int(word.get("naturalMaxLevel") or 0)
        levels = {n: need for n, need in effects().get(word.get("grantedEffectId"), {"asks": {}})["asks"].items() if n <= most}
        if word.get("gemType") == "Support" or most < 2 or not levels:
            continue
        gem = out.setdefault(word["name"], {"asks": levels} | {a: int(word.get("req" + a) or 0) for a in ("Str", "Dex", "Int")} | {"melee": bool(re.search(r"^\t\t\tmelee = true", body, re.M))})
        if gem["asks"] != levels:
            unsure.add(word["name"])
    return {name: gem for name, gem in out.items() if name not in unsure}


def skill_gem(name):
    return skill_gems().get(re.sub(r"^(Spectre|Companion): .*", r"\1: {0}", name or ""))        # a file names the monster behind it


def usable_gem_level(name, level):
    """The highest natural level of this skill gem that a character level allows, or None when that is not known. This is for later aims:
    attributes are not counted in. What he can put in today is gem_level_now()."""
    gem = skill_gem(name)
    return max((n for n, need in gem["asks"].items() if need <= level), default=None) if gem else None


def gem_asks(name, gem_level):
    """The character level that a natural level of this skill gem needs, or None."""
    gem = skill_gem(name)
    return gem["asks"].get(gem_level) if gem else None


def gem_needs(name, gem_level):
    """{attribute: how much a skill gem of this gem level needs}. Path of Building's own formula, which counts with the character level the gem asks for."""
    gem, asks, out = skill_gem(name), gem_asks(name, gem_level), {}
    for a, word in (("Str", "Strength"), ("Dex", "Dexterity"), ("Int", "Intelligence")) if asks is not None else ():
        need = int((5 + (asks - 3) * 1.7) * (gem[a] / 100) ** 0.9 + 0.5) + 4 if gem[a] else 0
        if need >= 8:
            out[word] = need
    return out


WITH_OTHER = " with your other weapon set"


class Lacks(dict):
    """{attribute: (needed, what he has)}. other: it is his other weapon set that has too little."""
    other = False


def unmet(needs, stats, melee=False):
    """{attribute: (what is needed, what he has)} of those needs {attribute: number} that his attributes do not meet, with what his passives and gear say about
    gem requirements. None when an attribute that counts is not known."""
    out, times = Lacks(), stats.get("GemNeedsTimes", 1)
    for word, need in needs.items():
        need, have = floor(need * times), stats.get(word[:3])
        if not need:
            continue
        if have is None:
            return None
        most = max(stats.get(a) or 0 for a in ("Str", "Dex", "Int")) if stats.get("GemNeedsHighest") else max(have, stats.get("Str") or 0) if melee and stats.get("GemNeedsMelee") else have
        if need > most:
            out[word] = need, have
            out.other = out.other or word[:3] in stats.get("OtherSet", ())
    return out


def gem_lacks(name, gem_level, stats, known_only=False):
    """unmet() of one natural level of this skill gem. known_only: pass over an attribute that is not known."""
    return unmet({word: need for word, need in gem_needs(name, gem_level).items() if not known_only or stats.get(word[:3]) is not None}, stats, (skill_gem(name) or {}).get("melee"))


def gem_level_now(name, level, stats):
    """The highest natural level of this skill gem that he can put in today: his character level and the attributes he has allow it. 0: not even the first one.
    None when it is not known, also when an attribute is not. Every advice for today asks here."""
    gem = skill_gem(name)
    for n in sorted((n for n, need in gem["asks"].items() if need <= level), reverse=True) if gem else ():
        lacks = gem_lacks(name, n, stats or {})
        if lacks is None:
            return None
        if not lacks:
            return n
    return 0 if gem else None


def counts(row, a):
    """What he has for this attribute ("str", "dex", "int") of an item in the engine's worn_check: his own, or his Strength where that may stand for it."""
    return max(row["has"][a], row.get("instead") or 0)


def misses(row):
    """{"str", "dex" or "int": (needed, what he really has)} of one row of worn_check."""
    return {a: (n, row["has"][a]) for a, n in row["needs"].items() if n > counts(row, a)}


def usable_stats(facts, worn, every=True):
    """(his numbers with only the attributes he has without the items he cannot use, None), or ({}, what to fix first) when that is not known. For every
    advice about a gem of today. worn: the engine's worn_check, the one judge of what he can use; its row "Gems" is counted after those items came off,
    also those outside the ten usual slots (`more`). every: a gem stays in when he swaps weapons, so the set that gives him least decides; `OtherSet` names
    those attributes. Without it only the set in use counts."""
    if not facts.get("stats"):
        return {}, "It is not known which gem level you can use now. Your build could not be read. Try again in a moment."
    gems, off = next((w for w in worn or () if w["slot"] == "Gems"), None), {w["slot"] for w in worn or () if w.get("off")}
    gives = {str(i.get("slot")) for i in facts.get("gear") or [] if re.search("Strength|Dexterity|Intelligence|Attribute", " ".join(map(str, i.get("mods") or ())))}
    open_ = [name for name, slot, _ in too_high(facts)[1] if slot not in off and (slot in gives or not gems)]      # too high, and still in the engine's numbers
    if gems and not open_:
        stats = facts["stats"]
        if off or gems.get("more"):
            stats = {k: v for k, v in stats.items() if not k.startswith("GemNeeds")} | {a: gems["has"][a.lower()] for a in ("Str", "Dex", "Int")} | (gems.get("rules") or {})
        for one in (gems.get("other") or ()) if every else ():
            for row in one["worn"]:
                less = {a: row["has"][a.lower()] for a in ("Str", "Dex", "Int") if row["slot"] == "Gems" and row["has"][a.lower()] < (stats.get(a) or 0)}
                stats = stats | less | {"OtherSet": sorted({*stats.get("OtherSet", ()), *less})} if less else stats
        return stats, None
    return {}, "It is not known which gem level you can use now. " + (f"First fix what you cannot use: {', '.join(open_)}." if open_ else "Your items could not be checked. Try again in a moment.")


def wearing(text, summary, wait=True):
    """usable_stats() of a prepared build and its summary."""
    return usable_stats(summary, worn(text, summary, wait))


def worn(text, summary, wait=True):
    """The engine's worn_check of a prepared build, or None. One more run of the engine for each build, and the answer is kept."""
    key = hashlib.sha256(ANSWER + b"worn" + engine_version() + text.encode("utf-8")).hexdigest()
    found = remembered(key)
    if found is None and not wait:
        raise Pending("Still being measured.")
    if found is None:
        try:
            with Turn(), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "build.xml"
                path.write_bytes(text.encode("utf-8"))
                found = {"stats": {}, "worn": live.engine("worn_check", timeout=120, xml=str(path))["worn"]}
            usable_stats(summary, found["worn"])             # an answer that cannot be read is not kept
            keep(key, found)
        except (*FAILED, LookupError, TypeError, AttributeError):
            found = {"worn": None}
    return found["worn"]


def in_words(lacks):
    return " and ".join(f"{need} {word} (you have {have:.0f}{WITH_OTHER if getattr(lacks, 'other', False) else ''})" for word, (need, have) in lacks.items())


CORRUPTED = "This gem is corrupted, so its level can't be raised."


def stuck(gem):
    """Whether this gem is corrupted, so that no other level may be named for it."""
    return bool(gem and gem.get("corrupted"))


def unfit(name, gem_level, level, stats=None):
    """[why he cannot use this level of the gem]. gem_level: the natural one, as the file and the engine give it. A corruption adds its levels on top of that for the
    effect only: Path of Building asks for no more character level or attributes then. stats: his numbers, or None when it is not known what he can use."""
    asks = gem_asks(name, gem_level)
    lacks = gem_lacks(name, gem_level, stats, known_only=True) if stats else None
    return ([f"It needs character level {asks}, and you are level {level}."] if asks and asks > level else []) + ([f"It needs {in_words(lacks)}."] if lacks else [])


def skill_damage(stats):
    """Damage per second of the selected skill, never the build's Full DPS."""
    return stats.get("TotalDPS") or stats.get("CombinedDPS") or stats.get("TotalDotDPS") or stats.get("TotalDPS")


def main_gem(summary):
    name = data_name(summary.get("main_gem") or summary.get("main_skill"))
    return next((g for group in summary.get("skills", []) if group.get("main") and group.get("enabled", True) for g in group["gems"]
                 if data_name(g["name"]) == name and not g.get("support") and not g.get("off")), None)


@lru_cache(1)
def gem_data():
    """{gem name: {"needs": attributes it asks for, "support", "reserves": it takes Spirit}} from the engine's own files."""
    out, reserving = {}, set()
    for path in sorted((live.ENGINE / "Data/Skills").glob("act_*.lua")):
        for name, body in re.findall(r'^skills\["([^"]+)"\] = \{\n(.*?)^\}', path.read_text(encoding="utf-8"), re.S | re.M):
            if re.search(r"spiritReservationFlat = [1-9]", body):
                reserving.add(name)
    gems = live.ENGINE / "Data/Gems.lua"
    for body in re.findall(r'^\t\["[^"]+"\] = \{\n(.*?)^\t\}', gems.read_text(encoding="utf-8") if gems.is_file() else "", re.S | re.M):
        word = lambda key: (re.search(rf'^\t\t{key} = "([^"]*)"', body, re.M) or ["", ""])[1]
        out[word("name")] = {"needs": {a for a in ("Str", "Dex", "Int") if re.search(rf"^\t\treq{a} = [1-9]", body, re.M)},
                             "support": word("gemType") == "Support", "reserves": word("grantedEffectId") in reserving}
    return out


def fix_first(summary):
    """The open problems as [{"text", "sure", "gems", "skills", "reach"}]. sure: False when only the game can tell. skills use those gems. gems: switch these off to see what the problem costs (without() does it).
    reach "damage" or "all": a problem that cannot be measured that way, and what it may change. None: nothing beyond the gems."""
    skill, unusable, _ = judge(summary)
    groups = [g for g in summary.get("skills") or [] if g.get("enabled", True)]
    known, slots = gem_data(), {str(i.get("name")): str(i.get("slot")) for i in summary.get("gear") or []}
    said = [str(w) for w in summary.get("warnings") or []]
    out = []
    doubt = spirit(summary)
    doubt = [] if not doubt or doubt["sure"] else [doubt["text"]]
    for text in unusable + doubt:
        word, gems, reach = text.split(":")[0], [], None
        if word == "Spirit":
            open_ = open_spirit(summary)
            gems = [m["name"] for g in groups for m in g["gems"] if known.get(m["name"], {}).get("reserves") or m["name"] in open_]
            reach = None if gems else "damage"
        elif word in ("Strength", "Dexterity", "Intelligence"):
            for wanted in [w.split(" requirement of ", 1)[1].rstrip(".") for w in said if w.startswith(f"You do not meet the {word} requirement of ")] or [""]:
                if wanted.endswith("support gems"):
                    gems += [m["name"] for g in groups for m in g["gems"] if m.get("support") and word[:3] in known.get(m["name"], {}).get("needs", ())]
                elif wanted == skill:
                    reach = reach or "damage"
                elif any(m["name"] == wanted for g in groups for m in g["gems"]):
                    gems.append(wanted)
                else:                                                # a piece of gear: a weapon carries the damage, anything else can carry every number
                    reach = "damage" if reach != "all" and slots.get(wanted, "").startswith("Weapon") else "all"
        elif word == "Gem level":
            gems = [name for name, _, _ in too_high(summary)[0]]
            reach = "damage" if skill in gems else None
        elif word in ("Item level", UNCHECKED):
            where = [x[1] for x in (too_high(summary)[1] if word == "Item level" else unchecked(summary))]
            reach = "damage" if all(slot.startswith("Weapon") for slot in where) else "all"
        elif skill:
            reach = "damage" if text.startswith("You do not have enough") else "all"
        gems = sorted(set(gems) - {skill})
        skills = [m["name"] for g in groups if {x["name"] for x in g["gems"]} & set(gems) for m in g["gems"] if not m.get("support")]
        out.append({"text": text, "sure": text not in doubt, "gems": gems, "skills": list(dict.fromkeys(skills)), "reach": reach})
    return out


def without(text, gems):
    """The build with these gems switched off, and with them the whole group of a gem that is no support."""
    tree = parse(text)
    for group in tree.iter("Skill"):
        for gem in group.findall("Gem"):
            if gem.get("nameSpec") in gems:
                gem.set("enabled", "false")
                if not gem_data().get(gem.get("nameSpec"), {}).get("support"):
                    group.set("enabled", "false")
    return write(tree)


def who(summary):
    """Class and ascendancy as the passive tree has them. The words in the file's first line can be older than the tree."""
    word = lambda key: summary.get(key) if summary.get(key) not in ("", "None") else None
    return {"class": word("class"), "ascendancy": word("ascendancy")}


UNCHECKED = "Item requirements"      # how a line in unusable starts that says "could not be checked"


def judge(summary):
    """(main skill or None, [what stops the build], [other remarks]) from one engine answer."""
    s, unusable, warnings = summary["stats"], [], []
    lines = [str(w).strip().rstrip(".") for w in summary.get("warnings") or []]
    for word, key in (("Strength", "Str"), ("Dexterity", "Dex"), ("Intelligence", "Int")):
        have, need = s.get(key), s.get("Req" + key)
        said = [w.split(" requirement of ", 1)[1].removeprefix("your total ").replace(f"{word} support gems", "your support gems").replace("Guide item, ", "")
                for w in lines if w.startswith(f"You do not meet the {word} requirement of ")]
        if said or None not in (have, need) and need > have:
            count = f"{round(need)} needed, you have {round(have)}" if None not in (have, need) and need > have else "too low"
            unusable.append(f"{word}: {count}" + (f" ({', '.join(said)})" if said else "") + ".")
    if found := spirit(summary):
        (unusable if found["sure"] else warnings).append(found["text"])
    gems, gear = too_high(summary)
    fixed = {(g["name"], g.get("level")) for group in summary.get("skills") or [] if group.get("enabled", True) for g in group["gems"] if stuck(g) and not g.get("off")}
    if free := [g for g in gems if g[:2] not in fixed]:
        unusable.append(f"Gem level: character level {summary['level']} allows only {', '.join(f'{name} {allowed} (this file has {level})' for name, level, allowed in free)}.")
    if held := [g for g in gems if g[:2] in fixed]:
        unusable.append(f"Gem level: character level {summary['level']} is too low for your corrupted {', '.join(f'{name} {level} (needs {gem_asks(name, level)})' for name, level, _ in held)}.")
    if gear:
        unusable.append(f"Item level: character level {summary['level']} is too low for {', '.join(f'{name} (needs {need})' for name, _, need in gear)}.")
    if unchecked(summary):
        unusable.append(f"{UNCHECKED}: could not be checked for {', '.join(name for name, _ in unchecked(summary))}. Compare them with your character in the game.")
    for line in lines:
        if re.search(r"^You do not meet the (Strength|Dexterity|Intelligence) requirement|unreserved Spirit", line):
            continue
        (unusable if re.search(r"do not meet|do not have enough|cannot|too many|exceed", line, re.I) else warnings).append(line + ".")
    gem = main_gem(summary)
    if not gem or summary.get("main_skill") in BASIC or not (skill_damage(s) or s.get("AverageDamage")):
        if gem:
            import market
            weapon = next((i.get("base") for i in summary.get("gear") or [] if i.get("slot") == "Weapon 1"), None)
            if weapon and (market.base_of(weapon) or {}).get("kind") == "Wand" and market.weapons_for(gem["name"]) == ["Quarterstaff"]:
                return None, [f"{gem['name']} needs a quarterstaff.", *unusable], warnings
        unusable.insert(0, "No main attack with damage was found. Choose your main damage skill in Path of Building and export again.")
        return None, unusable, warnings
    return gem["name"], unusable, warnings


def problem(exc):
    if isinstance(exc, Unreadable):
        return str(exc)
    return "The Path of Building engine is not answering. Try again in a moment." if isinstance(exc, FAILED) else "Something went wrong here."


def facts(build, area_level=None):
    try:
        found = prepare(build, area_level)
        summary = measure(found["text"])
        confirm(found, summary)
        skill, unusable, warnings = judge(summary)
        copy = save_copy(found)
    except FAILED as exc:
        return {"ok": False, "why_unknown": problem(exc), "class": None, "ascendancy": None, "level": None, "area_level": None, "area_known": False,
                "area_why": "Area and stage unknown.", "stage": None, "penalty": {"in_file": None, "used": None, "why": "Unknown, because the build could not be read."},
                "main_skill": None, "unusable": [], "warnings": [], "xml": None}
    return {"ok": True, "why_unknown": None, **who(summary), "level": found["level"],
            **{k: found[k] for k in ("area_level", "area_known", "area_why", "stage", "penalty")}, "main_skill": skill, "unusable": unusable,
            "warnings": found["notes"] + warnings, "xml": copy}
