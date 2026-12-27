"""What to do next with this character, what to aim for later, and how the guide differs.

steps(build)                       the one list for now, at most five steps in order, and what to keep. Home and the planner both show it
plan(build, stage="now")           now, next or endgame: the list, every gear slot, gems, supports, jewels and Spirit
guide_diff(build)                  only what differs from the guide version that fits, most important first
tree_next(build, points=6)         the next passives from here, checked in Path of Building
where(name, kind=None)             where an item or gem comes from (sources.json), for gems.py and the pages
build is the path of a Path of Building XML, {"path", "level", "area_level"} or a Snapshot. When it cannot be measured the answer is {"ok": false, "why_unknown"}.

The build is read once and copied (Snapshot). An answer belongs to that copy and to one set of prices; another build or another price set gives a new answer.
wait=False answers at once with what needs no measuring and "measured": false, and measures in the background. Ask again every few seconds.
Every step of the list is applied to a complete copy of the build, and that copy is loaded and measured from the start. A step that he could not do at that moment is left out.
The guide counts only for a Lightning Arrow Deadeye. Its files are targets with known gaps (weak_points), which are named and never passed on as advice. Nothing here asks the network or changes a build.
"""
from collections import Counter, OrderedDict, deque
from contextlib import contextmanager
import copy
from functools import lru_cache, wraps
import hashlib
from itertools import combinations
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import defcheck
import gems
import live
import rates
import stage

DATA = live.ENGINE / "Data"
GUIDES = HERE.parent / "guides"      # empty in this version
CACHE = None                        # None: live.STATE / "cache"
BASIC = {"Punch", "Bow Shot", "Crossbow Shot", "Dagger Stab", "Grenade", "Mace Strike", "Quarterstaff Strike", "Spear Stab", "Spear Throw", "Sword Slash", None}
GUIDE = {"name": "Lightning Arrow Deadeye, after Fubgun's guide", "skill": "Lightning Arrow", "file_date": "2026-12-12", "written_date": "2026-12-20", "url": "https://mobalytics.gg/poe-2/builds/lightning-arrow-farmer-fubgun",
         "note": "The written guide changed on 20 December 2026, so check it before you spend a lot."}
STAGES = (("Early", "Early maps", 75), ("midgame", "Midgame", 85), ("Hybrid Endgame", "Hybrid endgame", 90))
NOTE = "notes: deadeye"
ELEMENTS = ("Fire", "Cold", "Lightning")
ATTRIBUTES = {"Str": "Strength", "Dex": "Dexterity", "Int": "Intelligence"}
SLOTS = ("Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt")
WORDS = {"Gems": "gems", "Weapon 1": "weapon", "Weapon 2": "off hand", "Ring 1": "first ring", "Ring 2": "second ring"}
CAP = 75
REFERENCE = "Don't buy it from this list. Your steps are on Home."
CAMPAIGN_SPIRIT = stage.campaign_spirit(100)
AROUND = 1500                        # how much of the tree is sent around the next points, in the tree's own units
STATS = (("life", "Life", "Life"), ("energy_shield", "EnergyShield", "Energy shield"), ("evasion", "Evasion", "Evasion"), ("fire", "FireResist", "Fire resistance"),
         ("cold", "ColdResist", "Cold resistance"), ("lightning", "LightningResist", "Lightning resistance"), ("chaos", "ChaosResist", "Chaos resistance"),
         ("max_hit_physical", "PhysicalMaximumHitTaken", "Biggest physical hit you survive"), ("max_hit_fire", "FireMaximumHitTaken", "Biggest fire hit you survive"),
         ("max_hit_cold", "ColdMaximumHitTaken", "Biggest cold hit you survive"), ("max_hit_lightning", "LightningMaximumHitTaken", "Biggest lightning hit you survive"),
         ("max_hit_chaos", "ChaosMaximumHitTaken", "Biggest chaos hit you survive"), ("dps", "TotalDPS", "Damage per second"), ("rate", "Speed", "Attacks per second"),
         ("crit", "CritChance", "Critical hit chance"), ("mana_cost", "ManaCost", "Mana cost"), ("spirit", "SpiritUnreserved", "Free Spirit"), ("move_speed", "EffectiveMovementSpeedMod", "Movement speed"))
# notes: deadeye, "Campaign". Order as written there.
CAMPAIGN_GEMS = (("Lightning Arrow", ("Innervate", "Elemental Armament I", "Chain I")), ("Lightning Rod", ("Elemental Armament I", "Concentrated Area", "Multishot I")),
                 ("Herald of Thunder", ("Lightning Attunement",)), ("Wind Dancer", ("Knockback",)))
CLOSE = re.compile(r"within [1-3](?:\.\d+)?m\b")        # Path of Building assumes he stands there. A bow character should not
GRANTED = {"Bow Shot", "Mirage Deadeye"}
RARE_COST = "Rare items have no saved going rate, because every one is different. Use the three ready searches and note what you see."
PRIZES = {"Belt": ("Headhunter",), "Body Armour": ("Pragmatism", "Morior Invictus"), "Weapon 2": ("Beyond Reach",), "Flask 2": ("Lavianga's Spirits",)}
PRIZE_JEWELS = ("Heart of the Well", "Prism of Belief", "Against the Darkness", "From Nothing", "Megalomaniac", "Split Personality")
WAIT = "Still being measured in Path of Building."
RETRY = 30                          # seconds before a background run that failed is tried again
KEEP = 300                          # engine answers kept on disk
ANSWERS = 20                        # finished answers kept in memory


# ---------------------------------------------------------------- one build, one set of prices, one engine
class Unmeasured(RuntimeError):
    """Its text is written here or in stage.py and may be shown."""


class Pending(Exception):
    """Not measured yet, and this call may not wait."""


class Snapshot:
    """The build as it was when the question came: read once, copied, with the resistance penalty of the area. Everything that answers this question works on this copy."""

    def __init__(self, build, area=None):
        given = build if isinstance(build, dict) else {"path": str(build)}
        try:
            found = stage.prepare(given, area)
            self.path = Path(stage.save_copy(found))
        except stage.FAILED as problem:
            raise Unmeasured(stage.problem(problem)) from None
        if area is not None:
            found |= {"area_known": False, "area_why": f"This stage is played in areas of about level {area}."}
        self.about, self.text, self.level = found, found["text"], found["level"]
        self.key = hashlib.sha256(json.dumps([self.text, *(found[k] for k in ("area_level", "area_known", "area_why"))]).encode()).hexdigest()

    @classmethod
    def of(cls, build):
        return build if isinstance(build, cls) else cls(build)

    def later(self, area):
        """The same build as it stands in the areas of a later stage."""
        return Snapshot(str(self.path), area)


_mood = threading.local()           # .hurry: this request must not wait for the engine. .desk: its engine and its folder


class Desk:
    """One Path of Building that stays open for a whole answer. Every question loads its build anew, so the numbers are those of a fresh start."""

    def __init__(self, folder):
        self.folder, self.count, self.process, self.known = Path(folder), 0, None, {}

    def ask(self, command, args, timeout=150):
        with stage.Turn(), live.place(command):
            if not self.process:
                self.process = subprocess.Popen([str(live.PYTHON), "-I", "-B", str(Path(__file__).resolve()), "engine"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=live.QUIET, cwd=HERE)
            clock = threading.Timer(timeout, self.process.kill)
            clock.start()
            try:
                self.process.stdin.write(json.dumps([command, args]).encode() + b"\n")
                self.process.stdin.flush()
                line = self.process.stdout.readline()
            finally:
                clock.cancel()
        if not line:
            self.close()
            raise RuntimeError("PoB engine stopped")
        reply = json.loads(line)
        if not reply["ok"]:
            raise RuntimeError(live.clean(reply["error"]))
        return reply["result"]

    def close(self):
        if self.process:
            self.process.kill()
            self.process.communicate()
            self.process = None


@contextmanager
def desk():
    """The engine and the folder of this answer. Calls inside another answer share them."""
    if getattr(_mood, "desk", None):
        yield _mood.desk
        return
    with tempfile.TemporaryDirectory(prefix="gearplan-", ignore_cleanup_errors=True) as folder:
        _mood.desk = Desk(folder)
        try:
            yield _mood.desk
        finally:
            _mood.desk.close()
            _mood.desk = None


def worker():
    """This file as the engine process: one question a line, one answer a line."""
    import pob_engine
    lua = pob_engine.Lua()
    gems.teach(lua)
    for line in sys.stdin.buffer:
        command, args = json.loads(line)
        try:
            out = {"ok": True, "result": lua.call(command, **args)}
        except RuntimeError as problem:
            out = {"ok": False, "error": str(problem)}
        sys.stdout.buffer.write(json.dumps(out).encode() + b"\n")
        sys.stdout.flush()
    os._exit(0)                     # LuaJIT does not shut down cleanly inside Python


def hurry():
    return getattr(_mood, "hurry", False)


@lru_cache(None)
def engine_version():
    return hashlib.sha256(b"".join(p.read_bytes() for p in (HERE / "host.lua", live.ENGINE / "manifest.xml") if p.is_file()) + gems.LUA.encode()).hexdigest()


def ask(path, command, also=None, keep=True, **args):
    """One engine answer, kept for exactly this build, engine and question. keep=False: only as long as this answer is made."""
    path = Path(path).resolve()
    seed = path.read_bytes() + (Path(also).read_bytes() if also else b"") + engine_version().encode() + json.dumps([command, args], sort_keys=True).encode()
    store = (CACHE or live.STATE / "cache") / f"plan-{hashlib.sha256(seed).hexdigest()[:24]}.json"
    known = _mood.desk.known if getattr(_mood, "desk", None) else {}
    found = live.read(store) if keep else copy.deepcopy(known.get(store.name))
    if not found:
        if hurry():
            raise Pending
        with desk() as here:
            found = here.ask(command, {"xml": str(path), **({"theirs": str(Path(also).resolve())} if also else {}), **args})
        known[store.name] = None if keep else copy.deepcopy(found)
        if keep:
            try:                                    # a full disk or a busy file must not cost him the answer
                live.write(store, json.dumps(found))
                for old in sorted(store.parent.glob("plan-*.json"), key=lambda p: p.stat().st_mtime)[:-KEEP]:
                    old.unlink(missing_ok=True)
            except OSError:
                pass
    return found


def rows(value):
    return list(value) if isinstance(value, list) else list((value or {}).values())


def save(tree):
    """A changed copy, in the folder of this answer."""
    here = _mood.desk
    here.count += 1
    path = here.folder / f"{here.count}.xml"
    tree.write(path, encoding="utf-8", xml_declaration=True)
    return path


def write(text):
    """A changed file, in the folder of this answer."""
    here = _mood.desk
    here.count += 1
    path = here.folder / f"{here.count}.xml"
    path.write_text(text, encoding="utf-8")
    return path


def price_mark():
    """Another league or another set of prices gives another mark, so no answer with old prices is used again."""
    now = rates.book()
    return repr((str(rates.economy.DB), now["league"], now["lost"], sorted(now["broken"]), sorted((c, x["checked"], x["mark"]) for c, x in now["lists"].items()), rates.head().get("stale")))


_jobs, _lock = OrderedDict(), threading.Lock()


def answered(work):
    """Each question is worked out once, for this copy of the build and these prices, and never published for others. wait=False answers at once and measures in the background."""

    def run(snap, args, more):
        try:
            with desk():
                for _ in range(2):                  # prices that changed meanwhile: once more, with the new ones
                    mark = price_mark()
                    with rates.one_set():
                        got = work(snap, *args, **more)
                    if mark == price_mark():
                        break
                return got
        except Unmeasured as problem:
            return {"ok": False, "why_unknown": str(problem)}
        except (RuntimeError, OSError, subprocess.SubprocessError):
            return {"ok": False, "why_unknown": "The Path of Building engine is not answering. Try again in a moment."}

    @wraps(work)
    def safe(build, *args, wait=True, **more):
        try:
            snap = Snapshot.of(build)
        except Unmeasured as problem:
            return {"ok": False, "why_unknown": str(problem)}
        key = repr((snap.key, work.__name__, args, sorted(more.items()), engine_version(), str(CACHE or live.STATE), price_mark()))

        def measure():
            try:
                job["found"] = run(snap, args, more)
            except Exception:                       # a thread has nobody to tell, so the next request does
                job["found"] = {"ok": False, "why_unknown": "Something went wrong while measuring."}
            job["ended"] = time.monotonic()
        with _lock:
            job = _jobs.get(key)
            if not job or job["ended"] and not job["found"]["ok"] and (wait or time.monotonic() - job["ended"] > RETRY):
                for old in [k for k, j in _jobs.items() if j["ended"]][:-ANSWERS]:
                    del _jobs[old]
                job = _jobs[key] = {"found": None, "ended": None, "thread": threading.Thread(target=measure, daemon=True, name="gearplan")}
                job["thread"].start()
        if wait:
            job["thread"].join()
        if job["ended"] and (wait or job["found"]["ok"]):
            return copy.deepcopy(job["found"])
        _mood.hurry = True
        try:
            with desk():
                got = work(snap, *args, **more)
        except Pending:
            got = {"ok": True, "measured": False}
        except (RuntimeError, OSError) as problem:
            got = {"ok": not isinstance(problem, Unmeasured), "measured": False}
        finally:
            _mood.hurry = False
        ended = job["ended"]                        # it may have ended while the quick answer was made
        if ended and job["found"]["ok"]:
            return copy.deepcopy(job["found"])
        return got | {"measured": False, "working": not ended, "why_unknown": job["found"]["why_unknown"] if ended else WAIT}
    return safe


def read_facts(path):
    """The engine's summary of the whole build, in the words stage.judge() reads."""
    found = ask(path, "plan_facts")
    for item in rows(found["gear"]):
        item["required_level"] = max(item.get("required_level") or 0, stage.base_level(item.get("base")))
    return stage.describe(found | {"gear": rows(found["gear"]), "skills": [g | {"gems": rows(g["gems"])} for g in rows(found["skills"])], "warnings": rows(found["warnings"]), "worn": rows(found["worn"])},
                          Path(path).read_text(encoding="utf-8"), {i["slot"]: i["required_level"] for i in rows(found["gear"])})


def why_not_worn(facts, slot, gear):
    """Why he cannot use the item he wears here, or None. gear: {slot: item}."""
    found = [f"level {need}, and you are level {have}" if what == "level" else f"{need:.0f} {what}, and you have {have:.0f} without this item" for (s, what), (need, have) in lacking(facts).items() if s == slot]
    instead = asked(facts, slot).get("instead")
    return f"Your {called(slot, gear[slot]['base'])} ({gear[slot]['base']}): needs {' and '.join(found)}. You cannot use it until you fix that. An item's own bonus does not count." + (f" Your Strength may stand for it: you have {instead:.0f}." if instead else "") if found else None


def also_unusable(facts, known):
    """What stage.judge() can't see, because it reads the totals: an item that only its own bonus or another unusable item would let him wear.
    known: the lines of stage.judge(). facts: with the engine's worn_check as "worn"."""
    gear, open_ = {g["slot"]: g for g in facts.get("gear") or []}, lacking(facts)
    out = [why_not_worn(facts, s, gear) for s in dict.fromkeys(s for s, _ in open_) if s in gear and not any(str(gear[s].get("base")) in x for x in known)]
    held = {w.get("name") for w in stage.places(facts["worn"]) if w.get("off")}                      # these have a line of their own
    names = [n.removeprefix("Guide item, ") for w in facts["worn"] for n in w.get("weapon_off") or () if n not in held]
    out += [f"You can't use your {n} yet, and your main skill needs it." for n in names if not any(n in x for x in known)]
    return out + [f"Your gems: need {need:.0f} {what}, and you have {have:.0f} without what you cannot use." for (s, what), (need, have) in open_.items() if s == "Gems" and what not in short(facts["stats"])]


class Build:
    """The character: what Path of Building says about the copy, and its passives."""
    measured = True

    def __init__(self, snap):
        self.snap = snap = Snapshot.of(snap)
        self.path, self.about = snap.path, snap.about
        self.facts = found = read_facts(self.path)
        try:
            stage.confirm(self.about, found)
        except stage.Unreadable as problem:
            raise Unmeasured(str(problem)) from None
        self.main, self.unusable, warnings = stage.judge(found)
        self.warnings, self.unread = self.about["notes"] + warnings, found["unread"]
        self.level, self.stats, self.skills, self.words = found["level"], found["stats"], found["skills"], found["words"]
        self.gear = {g["slot"]: g | {"mods": rows(g.get("mods"))} for g in found["gear"]}
        self.usable, self.unsure = stage.usable_stats(found | {"gear": list(self.gear.values())}, found["worn"])      # for a gem of today
        self.unusable += also_unusable(found, self.unusable)
        self.nodes, self.general = allocated(self.path)
        boss = (self.facts.get("config") or {}).get("enemyIsBoss")
        self.enemy = {"Pinnacle": "Path of Building's pinnacle boss", "Uber": "Path of Building's strongest boss", "Boss": "Path of Building's ordinary boss"}.get(boss, "an ordinary monster")

    def head(self):
        """What every answer says about how it was measured."""
        return {"ok": True, "measured": self.measured, "level": self.level, "main_skill": self.main, "area": {k: self.about[k] for k in ("area_level", "area_known", "area_why", "penalty")}, "unusable": self.unusable,
                "warnings": self.warnings, "unread": self.unread, "enemy": self.enemy}

    def fits(self, file=True):
        """(does the guide speak about this character, why not). `file`: is one of its builds needed?"""
        if file and not guide_file(0).is_file():
            return False, "This version comes without guide builds, so nothing is compared with one."
        kind, asc = self.facts.get("class"), self.facts.get("ascendancy")
        if kind != "Ranger" or asc not in (None, "", "None", "Deadeye"):
            return False, f"The guide is for a Deadeye. This is a {asc if asc not in (None, '', 'None') else kind}, so nothing is compared."
        if self.main != GUIDE["skill"]:
            return False, f"The guide is built around {GUIDE['skill']}. " + (f"Your main skill is {self.main}, so nothing is compared." if self.main else "Your file has no working main skill, so nothing is compared.")
        return True, None

    def cannot_use(self, slot):
        """Why he cannot use the item he wears here, or None."""
        return why_not_worn(self.facts, slot, self.gear) if slot in self.gear and self.measured else None

    @classmethod
    def sketch(cls, snap):
        """What the file itself says, for an answer that cannot wait. No numbers: stats stay empty and nothing may be graded."""
        self, root, data = cls.__new__(cls), ET.fromstring(snap.text), gem_data()
        self.snap, self.about, self.path, self.measured, self.warnings, self.unread = snap, snap.about, snap.path, False, snap.about["notes"], []
        head = root.find("Build")
        self.level, self.stats, self.enemy, self.unusable, self.words = snap.level, {}, None, None, stage.words(None)
        self.usable, self.unsure = {}, None
        holder = root.find("Skills")
        sets = holder.findall("SkillSet") if holder is not None else []
        holder = next((x for x in sets if x.get("id") == root.find("Skills").get("activeSkillSet")), sets[0] if sets else holder)
        main = int(head.get("mainSocketGroup") or 1)
        self.skills = []
        for n, one in enumerate(holder.findall("Skill") if holder is not None else (), 1):
            gems_ = [{"name": x.get("nameSpec"), "level": int(x.get("level") or 1), "monster": stage.spectres()[1].get(x.get("skillMinion")), "support": data.get(x.get("nameSpec"), {}).get("support", False)} | ({"corrupted": True} if x.get("corrupted") == "true" else {}) for x in one.findall("Gem") if x.get("nameSpec")]
            self.skills.append({"index": n, "main": n == main, "enabled": one.get("enabled") != "false", "gems": gems_})
        self.main = next((x["name"] for g in self.skills if g["main"] and g["enabled"] for x in g["gems"] if not x["support"] and x["name"] not in BASIC), None)
        self.facts, self.gear = {"class": head.get("className"), "ascendancy": head.get("ascendClassName")}, {}
        for slot, text in worn_texts(root).items():
            lines = text.split("\n")
            if len(lines) > 2:
                base = lines[2] if lines[2] in bases() else max((n for n in bases() if n in lines[1]), key=len, default=None)
                self.gear[slot] = {"slot": slot, "name": lines[1], "base": base or lines[1], "mods": []}
        self.nodes, self.general = allocated(self.path)
        return self

    @classmethod
    def ready(cls, snap):
        """The measured character, or its sketch when this request may not wait."""
        try:
            return cls(snap)
        except Pending:
            return cls.sketch(snap)

    def gem(self, name):
        """The gem with this name, and of several one that can still be raised."""
        found = [g for group in self.skills for g in group["gems"] if g["name"] == name]
        return next((g for g in found if not g.get("corrupted")), found[0] if found else None)

    def group(self, skill):
        """The gem group whose first skill this is. Mirage groups hold a second copy of Lightning Arrow, so the first gem decides."""
        found = [g for g in self.skills if g["gems"] and g["gems"][0]["name"] == skill]
        return max(found, key=lambda g: len(g["gems"]), default=None)


def worn_set(items):
    """The set of items he wears."""
    sets = items.findall("ItemSet") if items is not None else []
    return next((x for x in sets if x.get("id") == items.get("activeItemSet")), sets[0] if sets else items)


def worn_texts(root):
    """{slot: the item's text in the file}"""
    items = root.find("Items")
    texts = {x.get("id"): "\n".join(line.strip() for line in (x.text or "").strip().splitlines()) for x in root.iter("Item")}
    return {x.get("name"): texts[x.get("itemId")] for x in worn_set(items).iter("Slot") if x.get("itemId") in texts} if items is not None else {}


def spec_of(root):
    tree = root.find("Tree")
    specs = tree.findall("Spec")
    return specs[min(len(specs), int(tree.get("activeSpec") or 1)) - 1]


def numbers(text):
    return {int(x) for x in re.findall(r"\d+", text or "")}


def saved_spec(path):
    return spec_of(ET.parse(path).getroot())


def allocated(path):
    """(all passives, those active with both weapon sets)."""
    spec = saved_spec(path)
    nodes = numbers(spec.get("nodes"))
    return nodes, nodes - {n for one in spec if one.tag.startswith("WeaponSet") for n in numbers(one.get("nodes"))}


def variant(path, nodes=(), attribute="dex"):
    """A copy of the build with more passives."""
    tree = ET.parse(path)
    root = tree.getroot()
    if nodes:
        spec = spec_of(root)
        spec.set("nodes", ",".join(map(str, sorted(numbers(spec.get("nodes")) | set(nodes)))))
        for url in spec.findall("URL"):
            spec.remove(url)                       # it would still describe the old tree
        choices = [n for n in nodes if tree_data(tree_version(spec))[n].get("isAttribute")]
        override = spec.find("Overrides/AttributeOverride")
        if choices and override is None:
            holder = spec.find("Overrides")
            holder = ET.SubElement(spec, "Overrides") if holder is None else holder
            override = ET.SubElement(holder, "AttributeOverride", strNodes="", dexNodes="", intNodes="")
        if choices:
            override.set(attribute + "Nodes", ",".join(map(str, sorted(numbers(override.get(attribute + "Nodes")) | set(choices)))))
    return save(tree)


# ---------------------------------------------------------------- game data and the sources table
@lru_cache(None)
def raw_tree(version):
    if not re.fullmatch(r"[0-9]+_[0-9]+", version):
        raise ValueError("Unknown tree version")
    return json.loads((live.ENGINE / "TreeData" / version / "tree.json").read_text(encoding="utf-8"))


def tree_version(spec):
    return spec.get("treeVersion") or "0_1"             # PoB's default for older saved specs


@lru_cache(None)
def tree_data(version="1_0"):
    raw = raw_tree(version)["nodes"]
    nodes = {int(k): v | {"near": set()} for k, v in raw.items() if k.isdigit()}
    for number, node in nodes.items():
        for link_ in node.get("connections") or []:
            other = int(link_["id"])
            if other in nodes:
                node["near"].add(other)
                nodes[other]["near"].add(number)
    return nodes


@lru_cache(None)
def tree_of(*names, version="1_0"):
    """tree_data() as this class and ascendancy see it: some passives have another name and other lines for them."""
    out = dict(tree_data(version))
    for i, node in out.items():
        other = node.get("options")
        if node.get("isSwitchable") and isinstance(other, dict):
            mine = next((other[n] for n in names if n in other), None)
            if mine:
                out[i] = node | {k: v for k, v in mine.items() if k in ("name", "stats", "isNotable", "isKeystone")}
    return out


def his_tree(b, version="1_0"):
    return tree_of(b.facts.get("class"), b.facts.get("ascendancy"), version=version)


@lru_cache(None)
def tree_places(version="1_0"):
    """{passive: (x, y)}, worked out like Path of Building does in PassiveTree.lua."""
    raw = raw_tree(version)
    radii, angles, out = raw["constants"]["orbitRadii"], raw["constants"]["orbitAnglesByOrbit"], {}
    for number, node in raw["nodes"].items():
        group = raw["groups"][node["group"] - 1] if number.isdigit() and node.get("group") else None
        if group:
            angle, radius = angles[node["orbit"]][node["orbitIndex"]], radii[node["orbit"]]
            out[int(number)] = round(group["x"] + math.sin(angle) * radius), round(group["y"] - math.cos(angle) * radius)
    return out


def tree_map(b, picks):
    """{"nodes", "links"} for the page to draw: the next points, his own around them and what lies beside them. Without next points his whole tree."""
    spec = saved_spec(b.path)
    version = tree_version(spec)
    nodes, places = his_tree(b, version), tree_places(version)
    shown = {i for i, n in nodes.items() if i in places and not n.get("ascendancyName") and not n.get("isOnlyImage")}
    path = {p["id"]: p for pick in picks for p in pick["path"]}
    step = {p["id"]: pick["order"] for pick in picks for p in pick["path"]}
    override = spec.find("Overrides/AttributeOverride")
    chosen = {i: name for key, name in ATTRIBUTES.items()
              for i in numbers(override.get(key.lower() + "Nodes"))} if override is not None else {}
    if override is not None:
        chosen.update({int(n.get("id")): n.get("dn") for n in override.findall("other") if (n.get("id") or "").isdigit()})
    weapon_sets = {i: int(n.tag.removeprefix("WeaponSet")) for n in spec if re.fullmatch(r"WeaponSet[1-9][0-9]*", n.tag)
                   for i in numbers(n.get("nodes"))}
    have, other = (b.nodes & shown) - step.keys(), set()
    if step:
        ends = [(min(places[i][n] for i in step), max(places[i][n] for i in step)) for n in (0, 1)]
        near = lambda i, room: all(low - room <= at <= high + room for at, (low, high) in zip(places[i], ends))
        have, other = {i for i in have if near(i, AROUND)} | {x for i in step for x in nodes[i]["near"] if x in have}, {i for i in shown - have - step.keys() if near(i, AROUND / 3)}
    seen = have | other | step.keys()
    kind = lambda n: "keystone" if n.get("isKeystone") else "notable" if n.get("isNotable") else "socket" if n.get("isJewelSocket") else "small"
    def words(i):
        node = nodes[i]
        if i in path:
            return path[i]["name"], path[i]["gives"]
        if i in have and i in chosen and node.get("isAttribute"):
            option = next((o for o in node.get("options") or [] if o.get("name") == chosen[i]), None)
            if option:
                return option["name"], option.get("stats") or []
        return "Start" if node.get("classesStart") else node.get("name") or "", list(node.get("stats") or [])

    return {"nodes": [{"id": i, "name": name, "x": places[i][0], "y": places[i][1], "kind": kind(nodes[i]), "state": "next" if i in step else "have" if i in have else "other", "step": step.get(i),
                       "stats": stats, "weapon_set": weapon_sets.get(i) if i in have else None} for i in sorted(seen) for name, stats in (words(i),)],
            "links": [[i, x] for i in sorted(seen) for x in sorted(nodes[i]["near"]) if i < x and x in seen]}


@lru_cache(None)
def table():
    return json.loads((HERE / "sources.json").read_text(encoding="utf-8"))


@lru_cache(None)
def bases():
    """name -> {type, level, str, dex, int}"""
    out = {}
    for path in (DATA / "Bases").glob("*.lua"):
        for block in re.findall(r'\nitemBases\["[^"]+"\] = \{(.*?)\n\}', path.read_text(encoding="utf-8"), re.S):
            name, kind, need = re.search(r'\tname = "([^"]*)"', block), re.search(r'\ttype = "([^"]*)"', block), re.search(r"\treq = \{([^}]*)\}", block)
            own = re.search(r'\timplicit = "([^"]*)"', block)
            if name and kind:
                req = {k: int(v) for k, v in re.findall(r"(\w+) = (\d+)", need[1] if need else "")}
                tags = re.search(r"\ttags = \{([^}]*)\}", block)
                stat = lambda key: float((re.search(rf"\b{key} = ([\d.]+)", block) or (0, 0))[1])
                worth = (stat("PhysicalMin") + stat("PhysicalMax")) * stat("AttackRateBase") or stat("Evasion") + 2 * stat("EnergyShield") + stat("Armour") / 2
                if name[1] in out and out[name[1]]["level"] <= req.get("level", 1):
                    continue                            # a few names stand for two items: the lower one counts here, and the engine says what it takes
                out[name[1]] = {"worth": worth, "hidden": "hidden = true" in block, "implicit": own[1].split("\\n") if own else [], "tags": set(re.findall(r"(\w+) = true", tags[1])) if tags else set(), "type": kind[1], "level": req.get("level", 1), **{a: req[a] for a in ("str", "dex", "int") if a in req}}
    return out


@lru_cache(None)
def gem_data():
    """name -> {tier, family, support}"""
    out = {}
    for block in re.findall(r'\n\t\["[^"]+"\] = \{(.*?)\n\t\},', (DATA / "Gems.lua").read_text(encoding="utf-8"), re.S):
        get = lambda key: (re.search(rf'\b{key} = "?([^",\n]*)', block) or (None, ""))[1]
        out.setdefault(get("name"), {"tier": int(get("Tier") or 0), "family": get("gemFamily"), "support": "support = true" in block})
    return out


@lru_cache(None)
def modifiers():
    """Every ordinary modifier: {text, lines, side, level, group, on}."""
    out = []
    for line in (DATA / "ModItem.lua").read_text(encoding="utf-8").splitlines():
        found = re.search(r'type = "(Prefix|Suffix)", affix = "[^"]*", (.*?), statOrder .*?level = (\d+), group = "([^"]*)", weightKey = \{([^}]*)\}, weightVal = \{([^}]*)\}', line)
        if found:
            lines = re.findall(r'"([^"]*)"', found[2])
            keys, values = re.findall(r'"([^"]*)"', found[5]), re.findall(r"\d+", found[6])
            out.append({"text": ", ".join(lines), "lines": lines, "side": found[1], "level": int(found[3]), "group": found[4], "spawn": [(k, v != "0") for k, v in zip(keys, values)]})
    return out


def where(name, kind=None):
    """The row of sources.json, or None."""
    found = [r for r in table()["rows"] if r["name"] == name and (kind is None or r["kind"] == kind)]
    return found[0] if found else None


def told(name, kind=None):
    row = where(name, kind)
    if not row:
        return {"how": None, "why_unknown": f"{name} is not in the sources table.", "where": "unknown", "boss": None, "area": None, "level": None, "confidence": "unknown", "source": None, "second_source": None}
    out = {k: row.get(k) for k in ("how", "where", "boss", "area", "level", "confidence", "source", "second_source", "checked")}
    return out if row["confidence"] != "unknown" else out | {"how": None, "why_unknown": row["how"]}


# ---------------------------------------------------------------- prices: only from rates.py, for the league and the lists of this answer
def price(name, base=None):
    found = rates.price(name, base)
    return found if found.get("divine") is not None else no_price(found.get("why_unknown") or "The price list does not have it.") | {"choices": found.get("choices") or []}


def no_price(why):
    return {"divine": None, "exalted": None, "text": None, "why_unknown": why}


# ---------------------------------------------------------------- comparing
def after(stats, changes):
    return stats | {k: v["to"] for k, v in (changes or {}).items()} if isinstance(changes, dict) else dict(stats)


def uncapped(stats, element):
    return stats.get(element + "Resist", 0) + stats.get(element + "ResistOverCap", 0)


def effects(old, new, b):
    out = []
    for stat, key, name in STATS:
        if stat in ("chaos", "max_hit_chaos") and old.get("ChaosInoculation") and new.get("ChaosInoculation"):
            continue
        name = b.words["rate"] if stat == "rate" else name
        a, z = old.get(key), new.get(key)
        if stat == "move_speed" and a is not None and z is not None:
            a, z = round(100 * a), round(100 * z)                       # the page shows percent, the engine a factor
        if a is not None and z is not None and round(a, 2) != round(z, 2):
            out.append({"stat": stat, "name": f"{name} against {b.enemy}" if stat == "dps" else name, "before": round(a, 2), "after": round(z, 2), "good": (z > a) != (stat == "mana_cost"), "source": "engine"})
    return out


def gain(old, new):
    """Damage percent plus survival percent. For the order only, never shown as a number about toughness."""
    percent = lambda key: (new.get(key, 0) / old[key] - 1) * 100 if old.get(key) else 0
    hits = [percent(key) for _, key, _ in STATS if key.endswith("MaximumHitTaken") and key != "ChaosMaximumHitTaken"]
    taken_old, taken_new = 100 - old.get("EvadeChance", 0), 100 - new.get("EvadeChance", 0)
    dodge = (taken_old / taken_new - 1) * 100 if taken_new > 0 else 0
    return round(percent("TotalDPS") + (sum(hits) / len(hits) if hits else 0) + dodge, 1)


def short(stats):
    """Attributes and Spirit he does not have enough of."""
    out = {name: (stats.get("Req" + a) or 0) - (stats.get(a) or 0) for a, name in ATTRIBUTES.items()}
    out["Spirit"] = -stats.get("SpiritUnreserved", 0)
    return {k: round(v) for k, v in out.items() if v > 0}


def asked(facts, slot):
    """What this slot asks for, and what he has without the item in it."""
    return next(w for w in stage.places(facts["worn"]) if w["slot"] == slot)


def both_sets(facts):
    """[facts] and the same with each other weapon set in his hands, gems and Spirit included; `set` is its number. What he buys has to work with all of them."""
    gems_ = next((w for w in facts["worn"] if w["slot"] == "Gems"), {})
    return [facts | {"worn": stage.places(facts["worn"]), "set": gems_.get("set")}] + [facts | {"worn": rows(o["worn"]), "set": o["set"]} for o in rows(gems_.get("other"))]


def spirit_left(facts):
    return next((w.get("spirit_free") for w in facts["worn"] if w["slot"] == "Gems"), None) or 0


def room_for(facts, slot):
    """{"str", "dex", "int": what he has without the item in this slot}, with the weapon set that gives him less."""
    some = [w for f in both_sets(facts) for w in f["worn"] if w["slot"] == slot]
    return {a: min(stage.counts(w, a) for w in some) for a in ("str", "dex", "int")}


def lacking(facts):
    """{(slot, attribute or "level"): (needed, what he has)}: everything he wears and cannot use, and his gems as "Gems". The one check for the whole character.
    An item's own bonus does not count, and an item he cannot use helps no other. facts: read_facts(), or the engine's worn_check."""
    out = {}
    for w in stage.places(facts["worn"]):
        out |= {(w["slot"], ATTRIBUTES[a.title()]): found for a, found in stage.misses(w).items()}
        if w["level"] > facts["level"]:
            out[w["slot"], "level"] = w["level"], facts["level"]
    return out


def gaps(facts):
    """{attribute: how much is missing for everything he wears and uses}"""
    out = {}
    for (_, what), (need, have) in lacking(facts).items():
        if what != "level":
            out[what] = max(out.get(what, 0), round(need - have))
    return out


def breaks(old, new, level=None, need=None):
    out = []
    for e in ELEMENTS:
        a, b = uncapped(old, e), uncapped(new, e)
        if b < min(a, CAP):
            out.append(f"{e} resistance falls from {min(a, old[e + 'Resist']):.0f}% to {b:.0f}%.")
    if not (old.get("ChaosInoculation") and new.get("ChaosInoculation")) and new.get("ChaosResist", 0) < old.get("ChaosResist", 0) - 5:
        out.append(f"Chaos resistance falls from {old['ChaosResist']:.0f}% to {new['ChaosResist']:.0f}%.")
    before = short(old)
    for what, n in short(new).items():
        if n > before.get(what, 0):
            out.append(f"You would be {n} {what} short." if not before.get(what) else f"You are already {before[what]} {what} short. This makes it {n}.")
    speed = [100 * s.get("EffectiveMovementSpeedMod", 1) for s in (old, new)]
    if speed[1] < speed[0] - 0.5:
        out.append(f"You move slower: {speed[1]:.0f}% of normal speed instead of {speed[0]:.0f}%.")
    if level and need and need > level:
        out.append(f"It needs level {need}, and you are level {level}.")
    return out


def link(text, page, id=None):
    return {"text": text, "page": page, "id": id}


def called(slot, base=None):
    kind = bases().get(base, {}).get("type")
    return kind.lower() if kind and slot.startswith("Weapon") else WORDS.get(slot, slot.lower())


def listed(words):
    *most, last = words
    return f"{', '.join(most)} and {last}" if most else last


def given_up(old, new):
    """The modifier lines of one item that the other does not have in any strength."""
    has = {shape([x])[0] for x in new}
    return [x for x in old if shape([x])[0] not in has]


def shape(mods):
    """Two items with the same modifiers up to small roll differences count as the same."""
    return sorted(re.sub(r"\d+(\.\d+)?", "#", m) for m in mods)


def title(item):
    return item["name"].removesuffix(", " + item["base"]).replace("Guide item", f"Rare {item['base']}") if item else "nothing"


# ---------------------------------------------------------------- the guide
def guide_file(index):
    return GUIDES / (STAGES[index][0] + ".xml")


def choose_stage(b):
    """(index, why). By level first; the Hybrid version needs gear, so it also has a checklist."""
    if not b.measured:
        return (0 if b.level < 80 else 1), WAIT
    level, more = b.level, -60 - b.about["penalty"]["used"]              # the guide is for maps, so judge resistances as they are there
    res = {e: uncapped(b.stats, e) + more for e in ELEMENTS}
    open_ = [f"{e.lower()} resistance in maps is {v:.0f}%, not {CAP}%" for e, v in res.items() if v < CAP]
    if level < 65:
        return 0, f"You are level {level}, still in the campaign. The guide starts with its Early version, saved at level 75, so read this as a list for later."
    if level < 80:
        return 0, f"You are level {level}. The Early version is saved at level 75, and the guide reaches Midgame at about level 85."
    if level < 88:
        return 1, f"You are level {level}. The Midgame version is saved at level 85."
    if b.stats.get("Spirit", 0) < 150:
        open_.append(f"you have {b.stats.get('Spirit', 0):.0f} Spirit and all its auras together need 150")
    if open_:
        return 1, f"Your level {level} would fit the Hybrid version, but that change depends on gear, not level. Still open: {'; '.join(open_)}. So Midgame is the better comparison."
    return 2, f"You are level {level}, your resistances are full and you have the Spirit for the Hybrid version, saved at level 90."


def weak_points(g, index):
    """What the guide file itself gets wrong or leaves out. He must not copy these."""
    s, out = g.stats, []
    low = [f"{e.lower()} {s[e + 'Resist']:.0f}%" for e in ELEMENTS if s[e + "Resist"] < CAP]
    if low:
        out.append({"what": "resistances", "text": f"The guide's items leave resistances far too low: {', '.join(low)}. You need {CAP}% of each. The file leaves out quest bonuses, runes and jewels, "
                    "so do not copy its items one to one: look for resistances on yours."})
    used = s["Spirit"] - s["SpiritUnreserved"]
    if s["SpiritUnreserved"] < 0:
        have = s["Spirit"] + CAMPAIGN_SPIRIT
        out.append({"what": "spirit", "text": f"The guide's skills use {used:.0f} Spirit, but its file has only {s['Spirit']:.0f}. The campaign gives {CAMPAIGN_SPIRIT} more, which makes {have:.0f}: "
                    + ("just enough, and only with Spirit on the amulet." if have >= used else f"still {used - have:.0f} short. Leave one aura out until you have more Spirit.")})
    if not any(numbers(x.get("itemId")) - {0} for x in spec_of(ET.parse(guide_file(index)).getroot()).iter("Socket")):
        out.append({"what": "jewels", "text": "The guide file has no jewels at all. That is a gap in the file, not advice to leave your sockets empty."})
    lacking = [f"{n} {a}" for a, n in short(s).items() if a != "Spirit"]
    if lacking:
        out.append({"what": "attributes", "text": f"The guide's character could not use its own items: it is {' and '.join(lacking)} short. The file sets every attribute passive to Strength. Choose Dexterity or what you lack."})
    if any(gem["level"] >= 20 for group in g.skills for gem in group["gems"]) and g.level < 90:
        out.append({"what": "gem levels", "text": f"The file shows level 20 gems on a level {g.level} character. Level 20 gems need character level 90."})
    return out


def lower(name):
    """The lower version of a support, such as Rapid Attacks I for Rapid Attacks II."""
    data = gem_data()
    mine = data.get(name)
    if not mine or not mine["family"]:
        return None
    same = [(g["tier"], n) for n, g in data.items() if g["support"] and g["family"] == mine["family"] and 0 < g["tier"] < mine["tier"] and re.sub(r" [IVX]+$", "", n) == re.sub(r" [IVX]+$", "", name)]
    return max(same)[1] if same else None


# ---------------------------------------------------------------- guide_diff
@answered
def guide_diff(snap):
    """What the guide uses and he does not. For reference only: it never says that something is good for him or that he should get it now."""
    b = Build(snap)
    fits, reason_ = b.fits()
    if not fits:
        return b.head() | {"fits": False, "why_not": reason_, "stage": None, "guide": GUIDE, "weak_points": [], "items": [], "nothing_differs": None, "note": reason_}
    index, why = choose_stage(b)
    _, name, level = STAGES[index]
    g = Build(Snapshot(guide_file(index), 80))
    items = [x | {"rank": n} for n, x in enumerate(gear_diff(b, g) + gem_diff(b, g) + spirit_diff(b, g) + passive_diff(b, g), 1)]
    return b.head() | {"fits": True, "why_not": None, "stage": {"id": STAGES[index][0], "name": name, "level": level, "why": why}, "guide": GUIDE, "weak_points": weak_points(g, index), "items": items,
                       "note": REFERENCE, "nothing_differs": None if items else "Nothing in this build differs from that guide version."}


def entry(area, name, yours, theirs, differs, missing=(), page=None, **more):
    """missing: what he lacks today to use it, in words. Empty means that no level or attribute is missing, not that it is good for him."""
    return {"area": area, "name": name, "yours": yours, "guide": theirs, "differs": differs, "missing": list(missing), "note": REFERENCE, "links": [link("See yours", *page)] if page else []} | more


def gear_diff(b, g):
    out = []
    for slot in SLOTS:
        mine, theirs = b.gear.get(slot), g.gear.get(slot)
        if not theirs or slot in b.unread:
            continue
        asks, has, level = asked(g.facts, slot), asked(b.facts, slot)["has"], theirs["required_level"]
        needs = {ATTRIBUTES[a.title()]: n for a, n in asks["needs"].items() if n}
        missing = [f"It needs level {level}, and you are level {b.level}."] if level > b.level else []
        missing += [f"It needs {n} {ATTRIBUTES[a.title()]}, and you have {has[a]:.0f} without your own item here." for a, n in asks["needs"].items() if n > has[a]]
        lines, own = given_up(theirs["mods"], mine["mods"] if mine else ()), given_up(mine["mods"] if mine else (), theirs["mods"])
        if mine and mine["base"] == theirs["base"] and not lines and not own:
            continue                                # the same item with other rolls
        text = f"The guide wears {title(theirs)}. " + (f"You wear {title(mine)}." if mine else "You wear nothing here.") + (f" The guide's has these lines and yours does not: {'; '.join(lines)}." if mine and lines else "") + (f" Yours has these lines and the guide's does not: {'; '.join(own)}." if own else "")
        out.append(entry("gear", slot, {"name": title(mine), "base": mine and mine["base"], "mods": mine["mods"] if mine else []}, {"name": title(theirs), "base": theirs["base"], "mods": theirs["mods"]}, text, missing, ("gear", slot), level=level, attributes=needs))
    return out


def reserved(b):
    """{skill: stage.spirit_cost()} of every aura, herald and lasting minion it has. Skills that come with the ascendancy cost nothing here."""
    first = [g["gems"][0] for g in b.skills if g.get("enabled", True) and g["gems"]]
    return {gem["name"]: cost for gem in first if gem["name"] not in GRANTED and not gem.get("off") and (cost := stage.gem_spirit(gem))}


def in_spirit(cost):
    return "Spirit" if cost["spirit"] is None else f"{cost['spirit']} Spirit" + (" for each minion" if cost["each"] else "")


def too_early(b, name, kind):
    level = told(name, kind).get("level") or 0
    return [f"The uncut gem for {name} drops in areas from about level {level}, and you are level {b.level}."] if level > b.level else []


def spirit_diff(b, g):
    mine, theirs, out = reserved(b), reserved(g), []
    free, open_ = max(0, b.stats.get("SpiritUnreserved", 0)), stage.open_spirit(b.facts)
    for skill, cost in theirs.items():
        if skill not in mine:
            missing = [f"It needs {in_spirit(cost)}. How much you have free is not known, because of {listed(open_)}."] if open_ and cost["spirit"] else \
                [f"It needs {in_spirit(cost)}, and you have {free:.0f} free."] if cost["spirit"] and free < cost["spirit"] else [cost["text"]] if cost["why_unknown"] else []
            missing += ["It does nothing without energy shield, and you have none."] if skill == "Ghost Dance" and not b.stats.get("EnergyShield") else []
            out.append(entry("spirit", skill, "not used", in_spirit(cost), f"The guide runs {skill} and you do not.", missing + too_early(b, skill, "skill gem"), ("skills", skill)))
    return out + [entry("spirit", skill, in_spirit(cost), "not used", f"You run {skill} and the guide does not.", (), ("skills", skill)) for skill, cost in mine.items() if skill not in theirs]


def gem_diff(b, g):
    out = []
    for group in g.skills:
        gems_ = group["gems"]
        skill = gems_[0]["name"] if gems_ else None
        if not skill or skill in GRANTED:
            continue
        mine, wanted = b.group(skill), [x["name"] for x in gems_[1:] if x["support"]]
        if not mine:
            if skill not in reserved(g):            # those stand under Spirit
                out.append(entry("gem", skill, "not used", {"skill": skill, "supports": wanted}, f"The guide uses {skill} and you do not.", too_early(b, skill, "skill gem"), ("skills", skill)))
            continue
        have = [x["name"] for x in mine["gems"][1:] if x["support"]]
        lacks, extra = [n for n in wanted if n not in have], [n for n in have if n not in wanted]
        if lacks:
            out.append(entry("support", skill, have, wanted, f"For {skill} the guide also links {listed(lacks)}." + (f" You use {listed(extra)} instead." if extra else ""), [x for n in lacks for x in too_early(b, n, "support gem")], ("skills", skill)))
    return out


def passive_diff(b, g):
    nodes = his_tree(b)
    named = lambda ids: {i for i in ids if (nodes.get(i) or {}).get("isNotable") or (nodes.get(i) or {}).get("isKeystone")}
    lacking_, extra, paths = named(g.nodes - b.nodes), named(b.nodes - g.nodes), walk(b.general, 40)
    row = lambda i, missing: entry("passive", nodes[i]["name"], "not taken", {"gives": nodes[i]["stats"]}, f"The guide takes {nodes[i]['name']} and you do not.", missing, ("tree", i))
    near = sorted((len(paths[i]), nodes[i]["name"], i) for i in lacking_ if i in paths and not nodes[i].get("ascendancyName"))
    out = [row(i, [f"It is {cost} passive point{'s' * (cost > 1)} away from your tree."]) for cost, _, i in near]
    out += [row(i, ["Ascendancy points from a trial."]) for i in sorted(lacking_) if nodes[i].get("ascendancyName")]
    if extra:
        names = sorted(nodes[i]["name"] for i in extra)
        out.append(entry("passive", "Points the guide does not use", {"count": len(b.nodes - g.nodes), "notables": names}, "not taken", f"You take {listed(names[:6])}{' and others' if len(names) > 6 else ''}, and the guide does not. That does not make them bad.", (), ("tree", None)))
    return out


# ---------------------------------------------------------------- the tree
def walk(start, reach, nodes):
    """node -> the shortest path to it from the allocated passives, itself last."""
    paths, line = {}, deque((i, ()) for i in sorted(start) if i in nodes and not nodes[i].get("ascendancyName"))
    seen = set(start)
    while line:
        here, path = line.popleft()
        if len(path) >= reach:
            continue
        for i in sorted(nodes[here]["near"]):
            node = nodes[i]
            if i in seen or node.get("ascendancyName") or node.get("classesStart") or node.get("unlockConstraint") or node.get("isOnlyImage") or node.get("isOnlyWeaponSet") or not node.get("name"):
                continue
            seen.add(i)
            paths[i] = path + (i,)
            line.append((i, paths[i]))
    return paths


def lacks_most(b):
    """Which attribute a new attribute passive should give."""
    missing = gaps(b.facts)
    return max(missing, key=missing.get)[:3].lower() if missing else "dex"


def trial(b, ids):
    """The character's numbers with these passives added, or None when Path of Building refused the path."""
    got = ask(variant(b.path, nodes=ids, attribute=lacks_most(b)), "plan_facts")
    return got["stats"] if got["passives_used"] == b.facts["passives_used"] + len(set(ids) - b.nodes) else None


def tree_picks(b, points, most=15, candidates=None):
    """(the next passives in order, [skipped ones], the numbers after them)"""
    version = tree_version(saved_spec(b.path))
    try:
        nodes = his_tree(b, version)
    except (OSError, ValueError, KeyError, TypeError):
        return [], {}, b.stats
    fits = version == "1_0" and b.fits()[0]
    index = choose_stage(b)[0] if fits else len(STAGES)
    theirs = allocated(guide_file(index))[0] if fits else set()
    later = [(STAGES[n][1], allocated(guide_file(n))[0]) for n in range(index + 1, len(STAGES))]
    candidates = ask(b.path, "nodes", depth=points, limit=14) if candidates is None else candidates
    around = rows(candidates["nodes"])
    taken, stats, left, picks, skipped = set(), b.stats, points, [], {}
    while left and len(picks) < most:
        paths = walk(b.general | taken, left, nodes)
        byname = {}
        for i, path in paths.items():
            if nodes[i].get("isNotable") or nodes[i].get("isKeystone"):
                byname.setdefault(nodes[i]["name"], []).append((len(path), i))
        wanted = [min(byname[n["name"]])[1] for n in around if n["name"] in byname]
        wanted += [i for _, i in sorted((len(paths[i]), i) for i in paths if i in theirs and nodes[i].get("isNotable"))[:4]]
        for i in wanted:
            near = [line for p in paths[i] for line in nodes[p].get("stats") or [] if CLOSE.search(line)]
            if near:
                skipped[nodes[i]["name"]] = f"It only works close to the enemy: {near[-1]}. Path of Building assumes you stand there. From a distance you do not get it."
        wanted = [i for i in dict.fromkeys(wanted) if i not in taken and nodes[i]["name"] not in skipped][:8 if not picks else 3]
        scored = []
        for i in wanted:
            new = trial(b, taken | set(paths[i]))
            if new and gain(stats, new) > 0 and not any("resistance" in x for x in breaks(stats, new)):
                scored.append((round(gain(stats, new) / len(paths[i]), 2), i in theirs, -i, new))
        if not scored:
            break
        _, guide, i, new = max(scored, key=lambda x: x[:3])
        i, path, attribute = -i, paths[-i], {"str": "Strength", "dex": "Dexterity", "int": "Intelligence"}[lacks_most(b)]
        picks.append({"order": len(picks) + 1, "id": i, "name": nodes[i]["name"], "kind": "keystone" if nodes[i].get("isKeystone") else "notable", "gives": nodes[i]["stats"], "cost": len(path),
                      "path": [{"id": p, "name": f"Attribute: choose {attribute}" if nodes[p].get("isAttribute") else nodes[p]["name"], "gives": [f"+5 to {attribute}"] if nodes[p].get("isAttribute") else nodes[p].get("stats") or [], "guide": p in theirs} for p in path],
                      "effects": effects(stats, new, b), "guide": guide if fits else None, "breaks": breaks(stats, new),
                      "why": (("The guide takes it too. " if guide else next((f"The guide takes it later, in its {n} version. " for n, ids in later if i in ids), "The guide does not take it, but it helps your character. ")) if fits else "") + f"It costs {len(path)} point{'s' * (len(path) > 1)} from here.",
                      "guide_text": f"{'In' if guide else 'Not in'} the guide's {STAGES[index][1]} version." if fits else None,
                      "effect_text": f"You need all {len(path)} points before you get this effect. The points on the way give little." if len(path) > 1 else "It works with this one point.",
                      "damage_text": f"The damage number is for one boss, {b.enemy}. It says nothing about groups of monsters." if b.enemy != "an ordinary monster" else "The damage number is for one ordinary monster.",
                      "links": [link("See it on the tree", "tree", i)]})
        taken, stats, left = taken | set(path), new, left - len(path)
    return picks, skipped, stats


@answered
def tree_next(snap, points=6):
    points, b = max(1, min(int(points), 15)), Build(snap)
    fits, reason_ = b.fits()
    version = tree_version(saved_spec(b.path))
    if fits and version != "1_0":
        fits, reason_ = False, "The guide uses another tree version."
    out = b.head() | {"points": points, "fits": fits, "why_not": reason_, "note": "Each step is worked out with the earlier steps already taken. Passives for groups of monsters or for kills are not counted against a single boss.", "source": "engine"}
    empty = {"used": 0, "left": points, "picks": [], "after": [], "skipped": [], "stage": None, "unused_by_guide": None}
    held = held_back(b.facts) if b.main else []
    why = f"Fix this first: {' '.join(held)}" if held else None
    try:
        tree_data(version)
        tree_places(version)
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        missing = "I can't read the version of the passive tree that this build uses."
        return out | empty | {"none": " ".join(filter(None, (why, missing))), "nodes": [], "links": []}
    if why or not b.main:
        why = why or next(iter(b.unusable), "Choose a main damage skill in Path of Building and export again.")
        return out | empty | {"none": why} | tree_map(b, ())
    candidates = ask(b.path, "nodes", depth=points, limit=14)
    jewels = list(dict.fromkeys(rows(candidates.get("path_jewels"))))          # points that hang on nothing: walk() knows only the ordinary paths, and trial() checks each of them
    extra_ = f"I can't count the extra points that you can take with {listed(jewels)}. Look at those yourself in Path of Building." if jewels else None
    picks, skipped, stats = tree_picks(b, points, candidates=candidates)
    used = sum(p["cost"] for p in picks)
    out |= {"used": used, "left": points - used, "picks": picks, "not_counted": extra_, "after": effects(b.stats, stats, b), "skipped": [{"name": n, "why": w} for n, w in skipped.items()], "stage": None, "unused_by_guide": None,
            "none": None if picks else f"I found no notable within {points} point{'s' * (points > 1)} on the ordinary paths that makes a difference Path of Building can measure."} | tree_map(b, picks)
    if fits:
        index, why = choose_stage(b)
        extra, nodes = b.nodes - allocated(guide_file(index))[0], his_tree(b)
        named = sorted(nodes[i]["name"] for i in extra if (nodes.get(i) or {}).get("isNotable") and not nodes[i].get("ascendancyName"))
        out |= {"stage": {"id": STAGES[index][0], "name": STAGES[index][1], "why": why},
                "unused_by_guide": {"count": len(extra), "notables": named, "text": "These points are not in the guide's tree. That does not make them bad. Refund them only when you know what replaces them." if named else "Every notable you have is in the guide's tree."}}
    return out


# ---------------------------------------------------------------- better or worse
POINTS = {"life": 1, "damage": 1, "element": 1, "chaos": 0.5, "evasion": 1, "speed": 1, "attribute": 10}      # own estimate: points for 1% life, 1% damage and so on
CLEARLY, ENOUGH = 2, 10             # gains must be this many times the losses, and at least this many points: a rare item costs real money
RULE = ("Better means: what you gain counts at least twice as much as what you lose, no attribute runs short, a full resistance stays full, and the gain is worth a purchase. 1% life, 1% damage and 1% of fire, cold or lightning resistance below 75% count the same. "
        "Chaos resistance counts half. Evasion counts by the hits it avoids at your level. This weighing is our own estimate. The numbers come from Path of Building. A new item is tried with the lowest rolls of the search, against what you wear with its runes and quality done.")
# Losses that carry no points are still named. The second group is worse when it rises.
FALLS = (("Mana", "mana"), ("ManaRegenRecovery", "mana regained a second"), ("Armour", "armour"), ("Str", "Strength"), ("Dex", "Dexterity"), ("Int", "Intelligence"), ("Spirit", "Spirit"), ("Speed", "uses a second"), ("ProjectileSpeedMod", "projectile speed"), ("CritChance", "critical hit chance"),
         ("HitChance", "chance to hit"), ("DeflectChance", "chance to deflect"), *((e + "ResistOverCap", f"spare {e.lower()} resistance above the cap") for e in ELEMENTS))
RISES = (("ManaCost", "mana for each use"), ("ManaPerSecondCost", "mana spent a second"))


def held_back(facts):
    """[why his weapon or main skill can't be used in the game], as on Skills. [] when it can, or when that is not known."""
    main, worn = stage.judge(facts)[0], rows(facts.get("worn"))
    if not main or not worn:
        return []
    return gems.first_fixes(facts, worn)[0] or gems.not_usable(facts, stage.usable_stats(facts, worn, False)[0], worn, main)


def hushed(stats, was):
    """The numbers after a change with the damage it had before: his main skill can't be used with either, so damage may not speak for the change."""
    return stats | {"TotalDPS": was.get("TotalDPS") or 0}


def still_stuck(at, slot, stats):
    """Whether his weapon or main skill still can't be used after a change in this slot. Estimated from the totals, like would_break(); add() has the last word."""
    facts, held, worn = at.facts, held_back(at.facts), at.facts["worn"]
    if not held:
        return False
    after, before = facts | {"stats": facts["stats"] | stats}, at.stats
    if {w["slot"] for w in stage.places(worn) if w.get("off") and not w.get("idle")} == {slot}:
        before = stage.without_unusable(facts, worn)["stats"]              # what comes off here gave him nothing anyway
    extra = (stats.get("Spirit") or 0) - (before.get("Spirit") or 0)
    if stage.cannot_summon(facts, worn, extra):
        return True
    change = {a: (stats.get(a.title()) or 0) - (before.get(a.title()) or 0) for a in ("str", "dex", "int")}
    has = lambda w, a: max(w["has"][a] + change[a], w["instead"] + change["str"] if w.get("instead") else 0)
    if any(w["level"] > facts["level"] or any(n > has(w, a) for a, n in w["needs"].items()) for w in gems.weapons_off(worn) if w["slot"] != slot):
        return True
    main, level = stage.judge(facts)[0], (stage.main_gem(facts) or {}).get("level")
    if any(name == main and level in (None, n) for name, n, _ in stage.too_high(facts)[0]):
        return True
    if not level or not stage.gem_needs(main, level):                     # what the gem needs is not known here: then the engine's own sums decide
        return any(line.split(":")[0] in short(after["stats"]) for line in held if main in line)
    now = stage.usable_stats(facts, worn, False)[0]
    return bool(stage.gem_lacks(main, level, now | {a.title(): now[a.title()] + n for a, n in change.items() if now.get(a.title()) is not None}, known_only=True))


def tries(at, items, today):
    """trying() on top of a State. For today, the damage stays out while his weapon or main skill can't be used and the item does not change that."""
    got = trying(at.path, items)
    if not today or not held_back(at.facts):
        return got
    return [new if "failed" in new or not still_stuck(at, item["slot"], new["stats"]) else new | {"stats": hushed(new["stats"], at.stats)} for item, new in zip(items, got)]


def balance(old, new, b=None):
    """What a change gives and costs, in words and in points (POINTS). ok: clearly better, and nothing runs short. b: the build, when the words are shown: it names the enemy and the kind of skill."""
    foe, own = f" against {b.enemy}" if b else "", b.words["a_second"] if b else "uses a second"
    good, bad, opened = [], [], False
    count = lambda x: f"{x:,.0f}" if abs(x) >= 100 or float(x).is_integer() else f"{x:,.1f}" if abs(x) >= 1 else f"{x:.2f}"

    def weigh(points, text):
        if points:
            (good if points > 0 else bad).append((abs(points), text))
    get = lambda s, key: round(s.get(key) or 0, 2)
    percent = lambda key: (get(new, key) / get(old, key) - 1) * 100 if get(old, key) else 100.0 * (get(new, key) > 0)
    fromto = lambda key: f"{count(get(old, key))} → {count(get(new, key))}"
    for e in (*ELEMENTS, "Chaos"):
        if e == "Chaos" and old.get("ChaosInoculation") and new.get("ChaosInoculation"):
            continue
        a, z = (min(CAP, uncapped(s, e)) for s in (old, new))
        opened = opened or e in ELEMENTS and a >= CAP - 0.5 > z      # a resistance that is covered stays covered
        weigh(round(z - a, 2) * POINTS["element" if e in ELEMENTS else "chaos"], f"{z - a:+.0f}% {e.lower()} resistance ({a:.0f}% → {z:.0f}%)")
    weigh(percent("Life") * POINTS["life"], f"{get(new, 'Life') - get(old, 'Life'):+,.0f} life ({fromto('Life')})")
    more = get(new, "EnergyShield") - get(old, "EnergyShield")             # measured by his Life. With Chaos Inoculation that is 1, so there by the shield itself
    weigh((percent("EnergyShield") if old.get("ChaosInoculation") else more / max(get(old, "Life"), 1) * 100) * POINTS["life"], f"energy shield {fromto('EnergyShield')}")
    weigh(percent("TotalDPS") * POINTS["damage"], (f"{percent('TotalDPS'):+.0f}% damage" if 1 <= abs(percent("TotalDPS")) <= 100 else f"damage a second {fromto('TotalDPS')}") + foe)
    hit = [100 - (defcheck.evade_chance(s.get("Evasion") or 0, defcheck.MONSTER_ACCURACY[int(s.get("Level") or 1) - 1]) or 0) for s in (old, new)]
    if get(old, "Evasion") != get(new, "Evasion"):
        weigh((hit[0] / max(hit[1], 1) - 1) * 100 * POINTS["evasion"] or (0.01 if get(new, "Evasion") > get(old, "Evasion") else -0.01), f"evasion {fromto('Evasion')}")
    speed = round(100 * ((new.get("EffectiveMovementSpeedMod") or 1) - (old.get("EffectiveMovementSpeedMod") or 1)), 1)
    weigh(speed * POINTS["speed"], f"{speed:+.0f}% movement speed")
    before, now, blocked = short(old), short(new), []
    for what in dict.fromkeys([*before, *now]):
        a, z = before.get(what, 0), now.get(what, 0)
        if z > a:
            blocked.append(f"{z} {what} you would be short of")
        elif z < a:
            weigh(0.01 if z or what == "Spirit" else POINTS["attribute"], f"{'enough' if not z else 'more'} {what}")
    good.sort(reverse=True)
    bad.sort(reverse=True)
    plus, minus = sum(n for n, _ in good), sum(n for n, _ in bad)
    small = [f"{own if key == 'Speed' else name} {fromto(key)}" for some, sign in ((FALLS, -1), (RISES, 1)) for key, name in some if key in old and key in new and (get(new, key) - get(old, key)) * sign > 0]
    return {"gains": [text for _, text in good], "losses": [text.lstrip("-") for _, text in bad] + blocked, "small": small, "plus": plus, "minus": minus, "blocked": bool(blocked), "damage": percent("TotalDPS"),
            "ok": not blocked and not opened and plus >= ENOUGH and plus >= CLEARLY * minus, "order": round(plus - minus, 2)}


def trade_off(told_):
    """The balance in words. A big loss of damage comes first, and every loss is named."""
    gives = f"Gives {listed(told_['gains'])}." if told_["gains"] else "Gives nothing we count."
    costs = " ".join(([f"Costs {listed(told_['losses'])}."] if told_["losses"] else []) + ([f"Also worse: {listed(told_['small'])}."] if told_["small"] else [])) or "Takes nothing away." * (not told_.get("gives_up") and not told_.get("said"))
    costs += f" You give up: {'; '.join(told_['gives_up'])}." if told_.get("gives_up") else ""
    return (f"{costs.strip()} {gives}" if told_["damage"] < -5 else f"{gives} {costs.strip()}").strip()


def broken(old, new):
    """The last proof: what stage.judge() says about the whole build after a step and did not say before. [] when he can do it."""
    before, now, out = short(old["stats"]), short(new["stats"]), []
    out += [f"You would be {n} {what} short." for what, n in now.items() if n > before.get(what, 0)]
    ids = [{g["slot"]: g.get("id") for g in rows(s["gear"])} for s in (old, new)]
    held = {f["set"]: f for f in both_sets(old)}
    for n, facts in enumerate(both_sets(new)):
        before_, which = held.get(facts["set"], old), " with your other weapon set" if n else ""
        was, near = lacking(before_), [{(w["slot"], ATTRIBUTES[a.title()]): stage.counts(w, a) for w in f["worn"] for a in w["needs"]} for f in (before_, facts)]      # near: with the Strength that may stand for it
        for (slot, what), (need, have) in lacking(facts).items():
            a, b = was.get((slot, what), (0, 0)) if ids[0].get(slot) == ids[1].get(slot) else (0, 0)      # an old item's trouble does not excuse a new one
            if need - near[1].get((slot, what), have) > max(0, a - near[0].get((slot, what), b) if a else 0):
                out.append(f"You could not use your {called(re.sub(r' (Swap|Set 3)$', '', slot))}{which}: {need:.0f} {what} needed, {have:.0f} without its own bonus.")
        if n and spirit_left(facts) < min(0, spirit_left(before_)) - 0.5:
            out.append(f"You would be {-spirit_left(facts):.0f} Spirit short{which}.")
    high = [{name: n for name, n, _ in stage.too_high(s)[0]} for s in (old, new)]
    out += [f"{name} needs a higher character level." for name, n in high[1].items() if n > high[0].get(name, 0)]
    (skill, known, notes), (still, lines, more) = stage.judge(old), stage.judge(new)
    costly = lambda some: {n.strip() for t in some if t.startswith("You do not have enough") for n in t.rstrip(".").split(": ", 1)[-1].split(",")}
    pay = costly(lines) - costly(known)
    if short_of_mana(new["stats"]) > short_of_mana(old["stats"]):
        pay.add(still or skill)
    out += [f"You could no longer pay for {listed(sorted(map(str, pay)))}."] if pay else []
    if skill and not still:
        out.append("Your main skill would stop working.")
    kind = lambda x: re.sub(r"\d+", "#", re.sub(r"s\b", "", x).rstrip("."))      # the same warning with another number is not a new one
    kinds = lambda some: set(map(kind, some))
    seen = ("Strength:", "Dexterity:", "Intelligence:", "Spirit:", "Gem level:", "Item level:", "No main attack", "You do not have enough", stage.UNCHECKED)
    return out + sorted(x for x in {*lines, *more} if not x.startswith(seen) and kind(x) not in kinds([*known, *notes]))


def short_of_mana(stats):
    """How much mana one use of the main skill is short."""
    return max(0, (stats.get("ManaCost") or 0) - (stats.get("ManaUnreserved") or 0))


def would_break(at, slot, stats, extra=None):
    """The worn items that would lose attributes they need when only this slot changes. A first estimate from the totals; broken() has the last word. extra: attributes another step gives first."""
    change = {a: (stats.get(a.title()) or 0) - (at.stats.get(a.title()) or 0) + (extra or {}).get(a, 0) for a in ("str", "dex", "int")}
    room = lambda w, a: stage.counts(w, a) - w["needs"][a]
    after = lambda w, a: max(w["has"][a] + change[a], w["instead"] + change["str"] if w.get("instead") else 0) - w["needs"][a]
    return [w["slot"] for k, facts in enumerate(both_sets(at.facts)) for w in facts["worn"] if w["slot"] != slot and (k or w["slot"] != "Gems") and any(n and after(w, a) < min(room(w, a), 0) for a, n in w["needs"].items())]


def wearable(tried, base, level, has):
    """Whether he can put this item on: what the engine asks for, which also knows what his gear waives, against what he has without the item he wears there now."""
    return max(tried["required_level"], bases().get(base, {}).get("level", 0)) <= level and all(tried["needs"][a] <= has[a] for a in ("str", "dex", "int"))


# ---------------------------------------------------------------- changing a copy
def wearing(path, put):
    """A copy with these items put on: {slot: text}."""
    tree = ET.parse(path)
    items = tree.getroot().find("Items")
    worn, number = worn_set(items), max((int(x.get("id")) for x in items.findall("Item")), default=0)
    for slot, text in put.items():
        number += 1
        one = ET.Element("Item", id=str(number))
        one.text = "\n" + text + "\n"
        items.insert(0, one)
        place = next((x for x in worn.iter("Slot") if x.get("name") == slot), None)
        if place is None:
            place = ET.SubElement(worn, "Slot", name=slot)
        place.set("itemId", str(number))
    return save(tree)


def switched(path, ids, old, new):
    """A copy with these attribute passives set to another attribute."""
    tree = ET.parse(path)
    override = spec_of(tree.getroot()).find("Overrides/AttributeOverride")
    override.set(old + "Nodes", ",".join(map(str, sorted(numbers(override.get(old + "Nodes")) - set(ids)))))
    override.set(new + "Nodes", ",".join(map(str, sorted(numbers(override.get(new + "Nodes")) | set(ids)))))
    return save(tree)


# ---------------------------------------------------------------- modifiers, bases, runes
@lru_cache(None)
def ladders(base):
    """group -> its tiers on this base, best first. The first matching tag of a modifier decides, as in the game."""
    tags, out = bases()[base]["tags"], {}
    for m in modifiers():
        if len(m["lines"]) == 1 and next((able for tag, able in m["spawn"] if tag in tags or tag == "default"), False):
            out.setdefault(m["group"], []).append(m)
    for tiers in out.values():
        tiers.sort(key=lambda m: -m["level"])
    return out


def tier(base, group, level, step=1):
    """This many steps below the best roll the level allows. None when the base cannot have it."""
    fit = [m for m in ladders(base).get(group, ()) if m["level"] <= level]
    return fit[min(step, len(fit) - 1)] if fit else None


def rare(base, level, mods):
    """An item as text: the base with its own line and these modifiers, everything at its lowest roll. That is the least a search for them can find."""
    own = ["{range:0}" + x for x in bases().get(base, {}).get("implicit", ())]
    return "\n".join(["Rarity: RARE", "Target", base, f"Item Level: {level}", "Quality: 0", f"Implicits: {len(own)}"] + own + ["{range:0}" + line for m in mods for line in m["lines"]])


def lowest(text):
    """+(26-30)% becomes +26%."""
    return re.sub(r"\((-?[\d.]+)-(-?[\d.]+)\)", lambda m: m[1], text)


def ask_for(mod):
    """A line in the form market.draft() takes. The site counts added damage by its average, and other lines by their first number."""
    found = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", lowest(mod["text"]))]
    found = found[:2] if re.search(r"\d to \d", lowest(mod["text"])) else found[:1]
    low = sum(found) / len(found) if found else None
    return {"text": mod["text"], "min": int(low) if low is not None and low == int(low) else low}


def bases_for(b, has, slot, level, today):
    """The best bases for this slot, best first. today: only with the attributes he has without the item he wears here. Otherwise the kind he wears now."""
    mine = b.gear.get(slot)
    own = bases().get(mine["base"], {}) if mine else {}
    kind = own.get("type") or {"Weapon 1": None, "Weapon 2": "Quiver" if bases().get(b.gear.get("Weapon 1", {}).get("base"), {}).get("type") == "Bow" else None}.get(slot, slot.split(" ")[0] if slot.startswith("Ring") else slot)
    if kind in ("Ring", "Amulet", "Belt") and mine and mine["rarity"] != "UNIQUE":
        return [mine["base"]]
    asks = lambda d: {a for a in ("str", "dex", "int") if d.get(a)}
    every = [a for a in (asks(d) for d in bases().values() if d["type"] == kind) if a]          # what every base of this kind asks, such as Dexterity of a buckler
    main = asks(own) or (set.intersection(*every) if every else set()) or {max(("str", "dex", "int"), key=has.get)}
    fit = [(d["worth"], d["level"], n) for n, d in bases().items() if d["type"] == kind and not d["hidden"] and "not_for_sale" not in d["tags"] and d["level"] <= level and "Runeforged" not in n
           and (all(d[a] <= has[a] for a in asks(d)) if today else asks(d) <= main)]
    return [n for *_, n in sorted(fit, reverse=True)[:4]]


RUNES = {"Fire": "Desert", "Cold": "Glacial", "Lightning": "Storm", "Strength": "Robust", "Dexterity": "Adept", "Intelligence": "Resolve"}
SOCKETS = {"Body Armour": 2, "Helmet": 1, "Gloves": 1, "Boots": 1, "Bow": 2, "Crossbow": 2}      # what Artificer's Orbs can reach, notes: crafting
ORB = "Artificer's Orb"


@lru_cache(None)
def rune_data():
    """name -> {"weapon" or "armour": (line, level it needs)}"""
    out = {}
    for name, block in re.findall(r'\n\t\["([^"]+)"\] = \{(.*?)\n\t\},', (DATA / "ModRunes.lua").read_text(encoding="utf-8"), re.S):
        for place, part in re.findall(r'\n\t\t\["(weapon|armour)"\] = \{(.*?)\n\t\t\}', block, re.S):
            line, level = re.search(r'\n\t\t\t\t"([^"]+)"', part), re.search(r"levelReq = (\d+)", part)
            if line:
                out.setdefault(name, {})[place] = (line[1], int(level[1]) if level else 1)
    return out


def rune_for(kind, place, level, need=999):
    """(name, line, amount): the cheapest rune that covers the need, else the strongest one. None when this level can use none."""
    fit = [(name, line, float(re.search(r"\d+", line)[0])) for grade in ("Greater ", "", "Lesser ") for name in [f"{grade}{kind} Rune"] for line, least in [rune_data().get(name, {}).get(place, (None, 999))] if line and least <= level]
    enough = [x for x in fit if x[2] >= need]
    return min(enough, key=lambda x: (price(x[0])["exalted"] or 1e9, x[2])) if enough else max(fit, key=lambda x: x[2], default=None)


def sockets(text, kind, rarity=None):
    """The places for a rune this file proves: False for a socket that is empty, True for one an orb can add. The only place that decides about sockets.
    A socket counts as empty only when the file names what is in every socket of the item. Mirrored and corrupted items take nothing."""
    lines = [x.strip() for x in text.splitlines()]
    if kind not in SOCKETS or {"Corrupted", "Mirrored", "Sanctified"} & set(lines):
        return []
    total = sum(x.split(":", 1)[1].split().count("S") for x in lines if x.startswith("Sockets:"))
    named = [x.split(":", 1)[1].strip() for x in lines if x.startswith("Rune:")]
    full = [x for x in named if x != "None"]
    if total != len(named) or not full and any("{rune}" in x or "(rune)" in x for x in lines):
        return []
    return [False] * (total - len(full)) + [True] * (max(0, SOCKETS[kind] - total) if rarity != "UNIQUE" else 0)


def free_fix(b):
    """Missing attributes that his attribute passives can give: {"path", "ids", "moves": [(count, from, to)], "missing"} or None. Each one is closed completely or left alone."""
    missing = gaps(b.facts)
    override = spec_of(ET.parse(b.path).getroot()).find("Overrides/AttributeOverride")
    if not missing or override is None:
        return None
    spare = {a: min(stage.counts(w, a.lower()) - w["needs"][a.lower()] for facts in both_sets(b.facts) for w in facts["worn"] if w["needs"][a.lower()] or w["slot"] == "Gems") for a, name in ATTRIBUTES.items() if name not in missing}
    free = {a: sorted(numbers(override.get(a.lower() + "Nodes")) & b.general) for a in spare}       # not those of only one weapon set
    path, moves, used, closed = b.path, [], [], {}
    for want, n in sorted(missing.items(), key=lambda x: -x[1]):
        count = -(-n // 5)
        a = next((a for a in sorted(spare, key=lambda a: -spare[a]) if spare[a] >= 6 * count and len(free[a]) >= count), None)
        if a and len(used) + count <= SWITCHES:
            ids, free[a] = free[a][:count], free[a][count:]
            path, spare[a], closed[want] = switched(path, ids, a.lower(), want[:3].lower()), spare[a] - 6 * count, n
            moves.append((count, ATTRIBUTES[a], want))
            used += ids
    return {"path": path, "ids": used, "moves": moves, "missing": listed(f"{n} {w}" for w, n in closed.items())} if moves else None


# ---------------------------------------------------------------- choosing items
# (how many lines an item may ask for, how far below the best tier of that level). The second one only where an ordinary item does not help.
GRADES = {"now": ((3, 2), (4, 1)), "next": ((4, 1),), "endgame": ((5, 1),)}
RARITY = {"now": "How many of these are for sale is not known. No hurry.", "next": "A good item. Take your time.", "endgame": "Very rare and expensive. Buy step by step, never all at once."}


def trying(path, items):
    """What the character's numbers would be with each of these alone: [{"stats", "unusable", "required_level"} or {"failed"}]. Only to choose what gets a full check."""
    return rows(ask(path, "plan_try", keep=False, items=items)["tried"]) if items else []


def choices(b, at, slots, stage_, level, extra=None):
    """{slot: the best item found that clearly beats what he wears}. at: a State with his gear as good as cheap means make it. For today only items he can wear and that leave the rest of his gear usable.
    extra: the attributes of the next passive. An item that needs them first says so in `after`."""
    today, out, has = stage_ == "now", {}, {s: room_for(at.facts, s) for s in SLOTS}
    for count, step in GRADES[stage_]:
        pool = {}
        named = [(slot, base) for slot in slots if slot not in out and slot not in b.unread for base in bases_for(b, has[slot], slot, level, today)]
        for (slot, base), new in zip(named, tries(at, [{"slot": s, "item": rare(n, level, [])} for s, n in named], today)):
            if slot not in pool and "failed" not in new and (not today or wearable(new, base, b.level, has[slot])):
                pool[slot] = [base, [tiers for group in ladders(base) for tiers in [tier(base, group, level, step)] if tiers]]
        first = [(slot, m) for slot, (_, lines) in pool.items() for m in [None, *lines]]
        got = dict(zip([(slot, m and m["text"]) for slot, m in first], tries(at, [{"slot": s, "item": rare(pool[s][0], level, [m] if m else [])} for s, m in first], today)))
        second = []
        for slot, (_, lines) in pool.items():
            blank = got[slot, None]
            if "failed" in blank:
                continue
            value = [(balance(blank["stats"], new["stats"])["order"], m["text"], m) for m in lines for new in [got[slot, m["text"]]] if "failed" not in new]
            best = [(v, m) for v, _, m in sorted(value, key=lambda x: x[:2], reverse=True) if v > 0][:8]
            most = min(count, max(3, len(b.gear[slot]["mods"]))) if today and slot in b.gear else count      # no more good lines than on what he already wears
            sets = sorted(((sum(v for v, _ in some), [m for _, m in some]) for n in range(2, most + 1) for some in combinations(best, n) if all([m["side"] for _, m in some].count(s) <= 3 for s in ("Prefix", "Suffix"))), key=lambda x: -x[0])
            blue = [mods for _, mods in sets if len(mods) == 2 and mods[0]["side"] != mods[1]["side"]][:1]
            second += [(slot, mods) for _, mods in sets[:10]] + [(slot, mods) for mods in blue]
        for (slot, mods), new in zip(second, tries(at, [{"slot": s, "item": rare(pool[s][0], level, mods)} for s, mods in second], today)):
            if "failed" in new or today and (not wearable(new, pool[slot][0], b.level, has[slot]) or short_of_mana(new["stats"]) > short_of_mana(at.stats)):
                continue
            hurt = would_break(at, slot, new["stats"]) if today else []
            if hurt and (not extra or would_break(at, slot, new["stats"], extra)):
                continue
            told_, sides = balance(at.stats, new["stats"], b), {m["side"] for m in mods}
            if not told_["ok"] and (today or told_["blocked"] is False or told_["plus"] < max(ENOUGH, CLEARLY * told_["minus"])):
                continue
            if slot in b.gear:
                told_["gives_up"] = given_up(b.gear[slot]["mods"], [*bases()[pool[slot][0]]["implicit"], *(lowest(x) for m in mods for x in m["lines"])])
            found = {"slot": slot, "base": pool[slot][0], "mods": mods, "told": told_, "stats": new["stats"], "needs": new["needs"], "blue": None, "after": hurt}
            old = out.get(slot)
            if len(mods) == 2 and len(sides) == 2 and not hurt:
                found["blue"] = found
            if old and (blue := found["blue"] or old["blue"]):
                old["blue"] = found["blue"] = blue
            if not old or told_["order"] > old["told"]["order"]:
                out[slot] = found
    return out


def nice_text(some, room):
    """An item has room for three prefixes and three suffixes, so not all of these lines may fit together."""
    return some if len(some) <= room else [f"{'one' if room == 1 else 'two'} of these: {'; '.join(some)}"]


def nice_lines(at, found, level, today):
    """Up to three more lines that help on top of the must-haves, and how to say which can stand together."""
    sides, groups = [m["side"] for m in found["mods"]], {m["group"] for m in found["mods"]}
    lines = [m for group in ladders(found["base"]) if group not in groups for m in [tier(found["base"], group, level, 1)] if m and sides.count(m["side"]) < 3]
    got = tries(at, [{"slot": found["slot"], "item": rare(found["base"], level, found["mods"] + [m])} for m in lines], today)
    value = sorted(((balance(found["stats"], new["stats"])["order"], m["text"], m) for m, new in zip(lines, got) if "failed" not in new), key=lambda x: x[:2], reverse=True)
    best, words = [m for v, _, m in value if v >= 1][:3], []
    for side in ("Prefix", "Suffix"):
        words += nice_text([m["text"] for m in best if m["side"] == side], 3 - sides.count(side))
    return best, words


def search_for(slot, base, level, must, nice):
    """What the link to the market carries. "aim" is what was measured: only a search that asks for all of it may say that it is enough. "after": the steps before it were counted, too."""
    return {"slot": slot, "base": base, "item_level": min(level, 82), "level": level, "must": must, "nice": nice, "aim": {"base": base, "must": must, "after": False}}


def aim_of(at, found, stage_, level):
    best, words = nice_lines(at, found, level, stage_ == "now")
    must, nice = [ask_for(m) for m in found["mods"]], [ask_for(m) for m in best]
    search = search_for(found["slot"], found["base"], level, must, nice)
    return {"name": f"Rare {found['base']}", "base": found["base"], "rarity": "Rare", "must": must, "nice": nice, "nice_text": words, "wants": [m["text"] for m in found["mods"]], "item_level": search["item_level"], "search": search, "how_rare": RARITY[stage_]}


# ---------------------------------------------------------------- the one list
MOST, GEAR, GEMS = 5, 2, 2          # steps in the list, and how many of them may be items and gems
SWITCHES = 10                       # attribute passives one step may change
NO_MAIN = "Choose your main skill in Path of Building first. Without it nobody can tell what helps you."
FEW = "Nothing cheap or realistic clearly helps now. Save your currency."


class State:
    """The whole build after some steps, loaded and measured from its own file."""

    def __init__(self, path):
        self.path, self.facts = path, read_facts(path)
        self.stats = self.facts["stats"]


class List:
    """The steps from here, in the order he should do them. Each one is applied to a complete copy of the build, and what the engine says about that copy decides whether it stays."""

    def __init__(self, b):
        self.b, self.start, self.told, self.useless = b, State(b.path), None, set()
        self.clear()

    def clear(self):
        self.at, self.steps, self.bought, self.left_out, self.later, self.waits, self.states, self.chosen = self.start, [], {}, [], set(), {}, [self.start], []

    def add(self, id, kind, title, path, why="", slot=None, how=(), buy=None, unknown=None, art=None, links=(), action=None, needs=(), least=None, free="nothing to buy", gives_up=(), extra=(), pays=(), **more):
        """Applies one step. Returns whether it stays in the list. least: points it must gain. extra: [(points, gain)] and pays: losses that the totals of the main skill do not show. buy: {name: count}, None when the amount is unknown, {} when it is free."""
        new = State(path)
        told_ = balance(self.at.stats, new.stats, self.b) | {"gives_up": list(gives_up)}
        now = lacking(new.facts)
        cured = [f"{called(s)} you can use again" for s in dict.fromkeys(s for s, _ in lacking(self.at.facts)) if s in SLOTS and s != slot and s not in {x for x, _ in now}]
        more_ = sum(n for n, _ in extra)
        told_ |= {"gains": cured + [t for _, t in extra] + told_["gains"], "small": told_["small"] + list(pays), "said": kind == "gem", "plus": told_["plus"] + more_, "order": round(told_["order"] + more_ + POINTS["attribute"] * len(cured), 2)}
        why_not = broken(self.at.facts, new.facts)
        if why_not:
            self.left_out.append({"title": title, "because": why_not})
            return False
        if least is not None and (told_["plus"] < least or told_["plus"] < CLEARLY * told_["minus"]):
            return False
        shown = new.stats
        if (buy != {} or kind == "passive") and told_["damage"] > 0 and (held := held_back(new.facts)):
            rest = told_["plus"] - more_ - told_["damage"] * POINTS["damage"]         # what it gives while his main skill still can't be used
            if rest < ENOUGH or rest < CLEARLY * told_["minus"]:
                self.left_out.append({"title": title, "because": [f"Fix this first, because more damage does nothing until then: {held[0]}"]})
                if slot:
                    self.waits[slot] = held[0]
                return False
            still = balance(self.at.stats, hushed(new.stats, self.at.stats), self.b)               # it stays for the rest, and only the rest is told
            told_ |= {"gains": cured + still["gains"], "losses": still["losses"], "damage": 0, "plus": still["plus"], "order": round(still["order"] + POINTS["attribute"] * len(cured), 2)}
            shown = hushed(new.stats, self.at.stats)
        cost = {"exalted": 0, "divine": 0, "text": free, "why_unknown": None} if buy == {} else bill(buy) if buy else no_price(unknown)
        self.steps.append({"step": len(self.steps) + 1, "id": id, "kind": kind, "slot": slot, "title": title, "why": f"{why} {trade_off(told_)}".strip(), "steps": list(how), "gains": told_["gains"], "losses": told_["losses"], "small": told_["small"], "gives_up": told_["gives_up"], "worth": told_["order"],
                           "effects": effects(self.at.stats, shown, self.b), "cost": cost, "free": buy == {}, "buy": buy, "art": art, "links": list(links), "action": action, "needs": [n for n in needs if n in {s["id"] for s in self.steps}]} | more)
        self.at = new
        self.states.append(new)
        return True

    def prerequisites(self):
        """Adds to `needs` every earlier step that a later one relies on, whatever order the others are done in. Each step moves the room every worn item, his Spirit and his mana have left.
        Where all the steps that take room could use it up together, a step that takes some comes after every earlier step that moved it. So each order that respects `needs` keeps as much room as the measured one."""
        def room(state):
            s = state.stats
            return {(w["slot"], a, k): stage.counts(w, a) - n for k, facts in enumerate(both_sets(state.facts)) for w in facts["worn"] for a, n in w["needs"].items()} | {("Spirit", ""): s.get("SpiritUnreserved") or 0, ("Mana", ""): (s.get("ManaUnreserved") or 0) - (s.get("ManaCost") or 0)}
        measured = [room(s) for s in self.states]
        for key, start in measured[0].items():
            moves = [z[key] - a[key] for a, z in zip(measured, measured[1:])]
            if start + sum(m for m in moves if m < 0) >= 0:
                continue
            moved = []
            for s, m in zip(self.steps, moves):
                if m < 0 or s["kind"] == "buy" and s["slot"] == key[0]:
                    s["needs"] += [i for i in moved if i not in s["needs"]]
                if m:
                    moved.append(s["id"])

    # -------- cheap improvements of what he wears
    def spots(self, slots):
        """[(slot, needs an orb)], empty sockets first."""
        texts = worn_texts(ET.parse(self.b.path).getroot())
        found = [(s, orb) for s in slots if s in self.b.gear and s in texts for orb in sockets(texts[s], self.b.gear[s]["kind"], self.b.gear[s]["rarity"])]
        return sorted(found, key=lambda x: x[1])

    def armour_runes(self, state, slots):
        """[(slot, needs an orb, rune, its line)] for what is missing, always for the biggest gap first."""
        spots, out = [x for x in self.spots(slots) if not x[0].startswith("Weapon")], []
        missing = {what: n for what, n in gaps(state.facts).items() if n <= 12} | {e: CAP - uncapped(state.stats, e) for e in ELEMENTS}
        while spots:
            what = max(missing, key=lambda k: (k not in ELEMENTS and missing[k] > 0, missing[k]))
            rune = rune_for(RUNES[what], "armour", self.b.level, missing[what])
            if missing[what] < (3 if what in ELEMENTS else 1) or not rune:
                break
            out.append((*spots.pop(0), rune[0], rune[1]))
            missing[what] -= rune[2]
        return out

    def bow_runes(self, slots):
        """The rune that adds most damage to the weapon, in all its open sockets."""
        spots = [x for x in self.spots(slots) if x[0] == "Weapon 1"]
        kinds = [r for r in (rune_for(k, "weapon", self.b.level) for k in ("Iron", "Storm", "Glacial", "Desert")) if r] if spots else []
        got = trying(self.at.path, [self.improved_item("Weapon 1", [r[0]] * len(spots)) for r in kinds])
        best = max(zip([g.get("stats", {}).get("TotalDPS", 0) for g in got], range(len(kinds)), kinds), default=None)
        return [(*spot, best[2][0], best[2][1]) for spot in spots] if best and best[0] > self.at.stats["TotalDPS"] * 1.03 else []

    def improved_item(self, slot, runes=(), quality=None):
        named = [x.split(":", 1)[1].strip() for x in worn_texts(ET.parse(self.b.path).getroot())[slot].splitlines() if x.startswith("Rune:")]
        return {"slot": slot, "runes": [n for n in named if n != "None"] + list(runes)} | ({"quality": quality} if quality else {})

    def dull(self, slots):
        """Slots whose item can still get quality."""
        texts = worn_texts(ET.parse(self.b.path).getroot())
        return [s for s in slots if s in self.b.gear and self.b.gear[s]["kind"] in SOCKETS and (self.b.gear[s].get("quality") or 0) < 20 and not {"Corrupted", "Mirrored", "Sanctified"} & {x.strip() for x in texts.get(s, "").splitlines()}]

    def improve(self, runes, quality):
        """{slot: text} of his items with these runes and 20% quality."""
        slots = list(dict.fromkeys([r[0] for r in runes] + quality))
        got = trying(self.at.path, [self.improved_item(s, [r[2] for r in runes if r[0] == s], 20 if s in quality else None) for s in slots])
        return {s: g["text"] for s, g in zip(slots, got) if "failed" not in g}

    # -------- the list
    def make(self):
        """The list. When a gem in it turns out to help no longer after the steps behind it, the list is made again without that gem."""
        self.fill()
        while out := self.recheck_gems():
            self.useless |= out
            self.clear()
            self.fill()

    def fill(self):
        b = self.b
        slots = [s for s in SLOTS if s not in b.unread]
        fix = free_fix(b)
        if fix:
            say = [f"{n} attribute passive{'s' * (n > 1)} from {a} to {z}" for n, a, z in fix["moves"]]
            self.add("attribute", "passive", f"Change {listed(say)}", fix["path"], f"You are {fix['missing']} short for what you wear and use, and you have more {listed(dict.fromkeys(a for _, a, _ in fix['moves']))} than you need.", buy={}, free="some gold",
                     how=[f"Open the passive tree and choose {z} instead of {a} on {n} of the small attribute passives." for n, a, z in fix["moves"]] + ["Leave the passives of the weapon sets alone."],
                     art={"kind": "stat", "name": fix["moves"][0][2].lower()}, links=[link("See your tree", "tree", fix["ids"][0])])
        # Nothing is spent on an item he cannot wear.
        fine = [s for s in slots if s not in {x for x, _ in lacking(self.at.facts)}]
        # A new item has to beat what he wears after its cheap improvements, so those are put on first, on a copy that is not a step.
        runes, bow, dull = self.armour_runes(self.at, fine), self.bow_runes(fine), self.dull(fine)
        better = self.improve(runes + bow, dull)
        finished = State(wearing(self.at.path, better)) if better else self.at
        picks, _, then = tree_picks(b, 6, 1)
        pick, extra = picks[0] if picks else None, {a: (then.get(a.title()) or 0) - (b.stats.get(a.title()) or 0) for a in ("str", "dex", "int")}
        buys, top, early = [], finished, False
        while len(buys) < GEAR:
            one, then = self.next_buy(top, [s for s in SLOTS if s not in [x["slot"] for x in buys]], None if early else pick, extra)
            if not one:
                break
            buys.append(one | {"aim": aim_of(top, one, "now", b.level)})
            top, early = then, early or bool(one["after"])      # the passive then stands before the purchases
        stay = [s for s in fine if s not in [x["slot"] for x in buys]]      # only these get runes and quality
        if buys:
            runes, bow, dull = self.armour_runes(State(wearing(self.with_pick(self.at, pick) if early else self.at.path, {x["slot"]: rare(x["base"], b.level, x["mods"]) for x in buys})), stay), [r for r in bow if r[0] in stay], [s for s in dull if s in stay]
        fixed = ("attribute", "runes", *(f"gear-{s}" for s in SLOTS))
        room = MOST - len(self.steps) - len(buys) - early
        room -= self.runes("runes", "Put runes into your armour", runes, None) if runes and room > 0 else 0
        room -= self.runes("weapon-runes", f"Put runes into your {called('Weapon 1', b.gear['Weapon 1']['base'])}", bow, 3) if bow and room > 0 else 0
        for item in self.gems() if room > 0 else ():
            chosen = {s["gem"]["id"] for s in self.steps if s["kind"] == "gem"}
            if room <= 0 or len(chosen) >= GEMS:
                break
            room -= not chosen & set((item["either_or"] or {}).get("ids", ())) and self.gem(item)
        if dull and room > 0:
            texts = {s: g["text"] for s, g in zip(dull, trying(self.at.path, [{"slot": s, "quality": 20} for s in dull])) if "failed" not in g}
            orbs = list(dict.fromkeys(SCRAP if b.gear[s]["kind"] in ("Body Armour", "Helmet", "Gloves", "Boots") else STONE for s in dull))
            each = listed(f"one {o} costs {price(o)['text'] or 'an unknown price'}" for o in orbs)
            room -= self.add("quality", "quality", f"Raise your {listed(called(s, b.gear[s]['base']) for s in dull)} to 20% quality", wearing(self.at.path, texts), "It never touches a modifier.", how=[f"Use {listed(o + 's' for o in orbs)} until each item shows 20%."],
                             unknown=f"How many you need is not known: {each}.", art={"kind": "currency", "name": orbs[0]}, links=[link("See your gear", "gear", dull[0])], least=3, slots=dull)
        if early:
            self.passive(pick)
        for one in buys:
            self.purchase(one, better, fixed)
        if len(self.steps) < MOST and pick and not early:
            self.passive(pick)
        self.prerequisites()

    def with_pick(self, state, pick):
        return variant(state.path, [p["id"] for p in pick["path"]], lacks_most(self.b))

    def next_buy(self, top, slots, pick, extra):
        """(the purchase that helps most on top of this state, the state after it), or (None, None). Everything he keeps must stay usable, at the latest once he has the next passive."""
        b, found = self.b, choices(self.b, top, slots, "now", self.b.level, extra if pick else None)
        self.later = set(found)                         # what else would clearly help: named, but not among the steps
        for one in sorted(found.values(), key=lambda x: (-x["told"]["order"], SLOTS.index(x["slot"]))):
            first = State(self.with_pick(top, pick)) if one["after"] else top
            then = State(wearing(first.path, {one["slot"]: rare(one["base"], b.level, one["mods"])}))
            if balance(first.stats, then.stats)["ok"] and not broken(first.facts, then.facts):
                return one, then
        return self.next_buy(top, slots, None, None) if any(x["after"] for x in found.values()) else (None, None)

    def passive(self, pick):
        self.add("passive", "passive", f"Next passive: {pick['name']}", self.with_pick(self.at, pick), f"{pick['why']} If you have no free points, it is for your next levels.", buy={}, free=f"{pick['cost']} passive point{'s' * (pick['cost'] > 1)}", how=["; ".join(pick["gives"]) + "."],
                 art={"kind": "stat", "name": "passives"}, links=pick["links"], action={"do": "tree", "node": pick["id"]}, least=1, points=pick["cost"])

    def runes(self, id, title, some, least):
        put = {}
        for slot, orb, name, line in some:
            put.setdefault(slot, []).append(name)
        texts = {s: g["text"] for s, g in zip(put, trying(self.at.path, [self.improved_item(s, names) for s, names in put.items()])) if "failed" not in g}
        orbs, names = sum(orb for _, orb, *_ in some), [r[2] for r in some]
        buy = {n: names.count(n) for n in dict.fromkeys(names)} | ({ORB: orbs} if orbs else {})
        how = ([f"Use {orbs} {ORB}{'s' * (orbs > 1)}: each adds one socket. If the game refuses, the item already has all its sockets, so stop there."] if orbs else []) + (["Your file says the other sockets are empty. Look before you put a rune in: a full socket loses its old rune."] if orbs < len(some) else [])
        return len(texts) == len(put) and self.add(id, "rune", title, wearing(self.at.path, texts), how=how + ["Put in: " + "; ".join(f"{called(s, self.b.gear[s]['base'])}: {' and '.join(n)}" for s, n in put.items()) + "."], buy=buy, art={"kind": "currency", "name": names[0]},
                                                   links=[link("Compare rune prices", "market", "runes")], needs=("attribute",), least=least if least else 1, slots=list(put), runes=[{"slot": s, "rune": n, "gives": line, "new_socket": orb} for s, orb, n, line in some])

    def gems(self):
        """What gems.py says to do now, in its own order."""
        self.asked.join()
        return [i for i in self.told.get("items", ()) if i["group"] == "do now" and i["id"] not in self.useless]

    def ask_gems(self):
        """gems.py has its own engine, so it works beside this list. A request that may not wait never holds the steps, so it starts no gem run."""
        if hurry():
            raise Pending

        def work():
            try:
                self.told = gems.order({"path": str(self.b.path), "level": self.b.level}, "now")
            except Exception as problem:            # another module's trouble costs its own entries only
                self.told = {"why_unknown": f"The gems could not be tested ({type(problem).__name__})."}
        self.asked = threading.Thread(target=work, daemon=True, name="gearplan-gems")
        self.asked.start()

    def gem(self, item):
        """A gem step, measured on the build as it is after the steps before it. What gems.py measured on its own does not count here."""
        step = gems.step(item, gems.read_build(self.start.path), gems.read_build(self.at.path))
        if not step:
            return False
        path = self.gem_copy(self.at.path, step["change"])
        old, new, skill = self.meter(self.at.path, item), self.meter(path, item), item["damage_of"] or item["for"]
        if not gems.adds(item["benefit"], old, new, both=True):
            return False
        plain, resistant = (gems.gain(old, new, other) for other in (False, True))
        text = gems.both(skill, plain, resistant, gems.RESIST) + (f", {item['condition']}" if item["condition"] else "")
        main, extra = item["for"] == self.b.main or item["at"] is None, []
        if item["benefit"] == "mana":
            extra = [(POINTS["attribute"], f"mana for each use {old['ManaCost']:.0f} → {new['ManaCost']:.0f}")]
        elif item["benefit"] == "spirit":
            extra = [(POINTS["attribute"], f"{new['SpiritUnreserved'] - old['SpiritUnreserved']:.0f} Spirit back")]
        if not main and abs(resistant) >= 1:
            extra.append((resistant * gems.WEIGHT.get(item["for"], .3), f"{resistant:+.0f}% {skill} damage with {gems.RESIST[1]}% enemy resistance"))
        careful, pays = gems.CAREFUL.get(item["id"].split("/")[1]), ["the life this gem takes with each use"] if re.search(r"sacrific", item["what"], re.I) else []
        if not main and (new.get("ManaCost") or 0) >= (old.get("ManaCost") or 0) + .5:
            pays.append(f"mana for each use of {skill} {old.get('ManaCost') or 0:.0f} → {new['ManaCost']:.0f}")
        done = self.add("gem-" + item["id"], "gem", step["title"], path, f"{gems.in_place(item['does'], item['replaces'], plain)} {text}.", how=[step["how"]] if step["how"] else [], buy=step["buy"], unknown=(item["price"] or {}).get("why_unknown") or "No saved price.", art=step["art"], links=item["links"],
                        needs=("attribute", *(s["id"] for s in self.steps if s["kind"] == "gem")), least=gems.HELPS, extra=extra, pays=pays,
                        gem={"id": item["id"], "for": item["for"], "gain_text": text, "other_case": gems.other_side(old, new, skill, gems.RESIST), "by": "engine", "breaks": [careful] if careful else [], "either_or": item["either_or"]})
        if done:
            self.chosen.append(item)
        return done

    def gem_copy(self, path, change):
        return write(gems.applied(Path(path).read_text(encoding="utf-8"), change))

    def meter(self, path, item):
        """The skill of this entry on this copy, against an enemy without elemental resistance and one with 50%."""
        asks = gems.question(path, self.b.main, item["at"])
        return ask(path, "gems_test", **asks)["base"][str(asks["groups"][0])]

    def with_gems(self, path, items):
        """This copy with his own gems and only these gem steps, or None when they do not go together."""
        tree = ET.parse(path)
        root, mine = tree.getroot(), ET.parse(self.start.path).getroot().find("Skills")
        at = list(root).index(root.find("Skills"))
        root[at] = mine
        path, start = save(tree), gems.read_build(self.start.path)
        for item in items:
            change = gems.adapted(item["change"], start, gems.read_build(path))
            if change is None:
                return None
            path = self.gem_copy(path, change)
        return path

    def helps(self, path, others, item):
        old, new = self.with_gems(path, others), self.with_gems(path, [*others, item])
        return bool(old and new) and gems.adds(item["benefit"], self.meter(old, item), self.meter(new, item), both=True)

    def recheck_gems(self):
        """A gem step must help wherever a sort button can put it. If it only helps after the steps before it, it needs them. If it no longer helps at the end of the list, its id is returned: it has to go."""
        rows_ = [s for s in self.steps if s["kind"] == "gem"]
        first = self.states[1] if self.steps and self.steps[0]["id"] == "attribute" else self.start
        for n, (s, item) in enumerate(zip(rows_, self.chosen)):
            before = [x["id"] for x in self.steps[:s["step"] - 1] if x["kind"] != "gem" and x["id"] != "attribute"]
            if before and not self.helps(first.path, self.chosen[:n], item):
                s["needs"] += [i for i in before if i not in s["needs"]]
        last = self.steps[-1:] and self.steps[-1]["kind"] != "gem"
        return {i["id"] for i in self.chosen if last and not self.helps(self.at.path, [x for x in self.chosen if x is not i], i)}

    def purchase(self, one, better, fixed):
        slot, base, b = one["slot"], one["base"], self.b
        text = rare(base, b.level, one["mods"])
        path = wearing(self.at.path, {slot: text})
        old = State(wearing(self.at.path, {slot: better[slot]})) if slot in better else self.at
        tried = trying(self.at.path, [{"slot": slot, "item": text}])[0]
        if "failed" in tried or not wearable(tried, base, b.level, room_for(self.at.facts, slot)) or not balance(old.stats, State(path).stats)["ok"]:
            return
        noun, aim = called(slot, base), one["aim"]
        aim = aim | {"search": aim["search"] | {"aim": aim["search"]["aim"] | {"after": bool(self.steps)}}}
        thing = f"{'' if slot in ('Gloves', 'Boots') else 'a '}rare {base}"
        title_ = (f"Replace your {noun} with {thing}" if slot in b.gear else f"Get {thing} for your empty {noun} slot") + f": at least {listed(lowest(m['text']) for m in one['mods'])}"
        if self.add(f"gear-{slot}", "buy", title_, path, slot=slot, unknown=RARE_COST, art={"kind": "base", "name": base}, links=slot_links(slot, aim["search"]), action={"do": "draft", "search": aim["search"]}, needs=fixed, aim=aim, gives_up=one["told"].get("gives_up", ()),
                    how=([f"Take the next passive first. Without it you could no longer use your {listed(called(s) for s in one['after'])}."] if one["after"] else []) + ["Must have, or higher: " + "; ".join(map(lowest, aim["wants"])) + "."] + ([f"Nice to have: {'; '.join(aim['nice_text'])}."] if aim["nice_text"] else []) + ["Copy the item in the game and compare it here before you pay."], stand_in=self.blue(one)):
            self.bought[slot] = one

    def blue(self, one):
        """A blue item with two of these lines, when it was tried and clearly beats what he wears too."""
        x = one["blue"]
        return x and {"name": f"Blue {x['base']}", "base": x["base"], "rarity": "Magic", "wants": [m["text"] for m in x["mods"]], "search": search_for(x["slot"], x["base"], self.b.level, [ask_for(m) for m in x["mods"]], []),
                      "why": trade_off(x["told"]), "gains": x["told"]["gains"], "losses": x["told"]["losses"], "cost": no_price("Price unknown. Look at the budget search first.")}

    def end(self):
        """Where he stands after the list."""
        a, z = self.start.stats, self.at.stats
        open_, missing = lacking(self.at.facts), gaps(self.at.facts)
        spirit, unread = stage.spirit(self.at.facts), self.b.unread
        short_ = [f"level {need} for your {called(s)}" if what == "level" else f"{need - have:.0f} {what} for your {called(s)}" for (s, what), (need, have) in open_.items()]
        numbers_ = [f"{e.lower()} {z[e + 'Resist']:.0f}%" for e in (*ELEMENTS, "Chaos")]
        text = f"After that your resistances are {listed(numbers_)}. " + (f"Still short: {listed(short_)}." if short_ else "Your attributes are enough for what you wear and use.")
        if spirit:
            text += f" {spirit['text']}"
        if unread:
            text += f" Not in these numbers: your {listed(called(s) for s in unread)}, which Path of Building could not read."
        goal = stage.resist_goal("fire", self.b.level, self.b.about["area_level"])      # the same for all three, none in the campaign
        low = [f"{goal - uncapped(z, e):.0f}% {e.lower()} resistance" for e in ELEMENTS if goal and uncapped(z, e) < goal - 0.5]
        return {"effects": effects(a, z, self.b), "still_missing": low + [f"{n} {w}" for w, n in missing.items()] + ([f"{spirit['short']} Spirit"] if spirit and spirit["sure"] else []), "text": text}


SCRAP, STONE = "Armourer's Scrap", "Blacksmith's Whetstone"


def bill(buy):
    """What these cost together: {name: count}. One unknown price makes the sum unknown, and what is known stands in `known`."""
    got = rates.bill(list(buy.items()))
    return got | {"why_unknown": got.get("why_unknown")}


def kept_because(todo, slot):
    """The rest of 'Keep your bow': the true reason why the list has no new one."""
    if slot in todo.waits:
        return f" for now. A better one is possible, but more damage does nothing until this is fixed: {todo.waits[slot]}"
    if held := held_back(todo.at.facts):
        return f" for now. Damage was left out of the comparison, because it does nothing until this is fixed: {held[0]}"
    return " for now. A better one is possible, but the steps of the list help more." if slot in todo.later else ". Nothing we tried at its lowest rolls clearly beats it."


@answered
def steps(snap):
    """The one list of what to do now. Home and the planner both show exactly this."""
    b = Build(snap)
    if not b.main:
        return b.head() | {"steps": [], "keep": {}, "after": None, "cost": None, "rule": RULE, "left_out": [], "none": NO_MAIN, "notes": []}
    todo = List(b)
    todo.ask_gems()
    todo.make()
    todo.asked.join()
    parts = Counter()
    for s in todo.steps:
        parts.update(s["buy"] or {})
    open_ = [n for n in parts if price(n)["exalted"] is None]
    cost = bill({n: k for n, k in parts.items() if n not in open_})
    open_ += [f"the new {called(s['slot'], s['aim']['base'])}" if s["kind"] == "buy" else "the quality currency" if s["kind"] == "quality" else s["title"] for s in todo.steps if s["buy"] is None]
    if open_:
        sure = {k: cost[k] for k in ("exalted", "divine", "text")} if set(parts) - set(open_) and cost["exalted"] is not None else None
        cost |= {"known": sure, "exalted": None, "divine": None, "why_unknown": f"No price for {listed(open_)}.", "text": f"{sure['text']} plus {listed(open_)}" if sure else f"no price for {listed(open_)}"}
    keep = {s: f"Keep your {called(s, b.gear[s]['base'])}{kept_because(todo, s)}" for s in SLOTS if s in b.gear and s not in todo.bought and s not in b.unread and s not in {x for x, _ in lacking(todo.at.facts)}}
    return b.head() | {"steps": todo.steps, "keep": keep, "after": todo.end(), "cost": cost, "rule": RULE, "left_out": todo.left_out, "none": None if todo.steps else FEW,
                       "notes": [f"No advice for your {called(s)}: Path of Building could not read that item." for s in b.unread] + ([todo.told["why_unknown"]] if todo.told.get("why_unknown") else [])}


# ---------------------------------------------------------------- the plan
def slot_card(b, slot, level):
    """What needs no engine: his item, where such items come from and how to make one."""
    mine, craft = b.gear.get(slot), craft_for(level)
    return {"slot": slot, "called": called(slot, mine and mine["base"]), "art": None, "yours": title(mine), "keep": None, "aim": None, "stand_in": None, "stand_in_text": None, "where": rare_places(b, slot, None, level), "level": None, "attributes": {}, "missing": None,
            "cost": no_price(RARE_COST), "craft": craft, "effects": [], "gains": [], "losses": [], "gives_up": [], "breaks": [], "links": slot_links(slot), "why": None, "step": None, "measured": False, "why_unknown": WAIT}


def gear_plan(b, stage_, level, todo):
    """The slots. For now they repeat the one list. Later stages show an aim for each slot, tried alone on the character of today."""
    out = [slot_card(b, slot, level) for slot in SLOTS]
    if not b.measured or stage_ == "now" and not todo.get("measured"):
        return out
    if not b.main:
        for card in out:
            card.pop("why_unknown")
            card |= {"measured": True, "why": NO_MAIN}
        return out
    buys, found, at = {s["slot"]: s for s in todo["steps"] if s["kind"] == "buy"} if todo else {}, {}, None
    if stage_ != "now":
        try:
            at = State(b.path)
            found = choices(b, at, SLOTS, stage_, level)
        except Pending:
            return out
    for card in out:
        slot, problem = card["slot"], b.cannot_use(card["slot"])
        card |= {"measured": True, "measured_on": f"you today at level {b.level}" + (", with the steps before it done" if stage_ == "now" else "")} | ({"worn_problem": problem} if problem else {})
        card.pop("why_unknown")
        one, buy = found.get(slot), buys.get(slot)
        if asked(b.facts, slot).get("idle") and slot in b.gear:
            card |= {"keep": True, "why": " ".join(filter(None, (problem, "Your file has the other weapon set in use, so nothing was measured for this one."))), "where": [], "links": [], "cost": no_price("Nothing to buy here now."), "missing": []}
        elif slot in b.unread:
            card |= {"yours": "an item Path of Building could not read", "why": "No advice here, because Path of Building could not read this item."}
        elif one or buy:
            aim = buy["aim"] if buy else aim_of(at, one, stage_, level)
            told_ = buy or one["told"] | {"effects": effects(b.stats, one["stats"], b)}
            info = bases()[aim["base"]]
            needs = {ATTRIBUTES[a.title()]: n for a in ("str", "dex", "int") if (n := one["needs"][a] if one else info.get(a))}          # after what his gear waives or lowers
            card |= {"keep": False, "aim": aim, "called": called(slot, aim["base"]), "art": {"kind": "base", "name": aim["base"]}, "level": info["level"], "attributes": needs, "step": buy and buy["step"], "why": buy["why"] if buy else trade_off(told_), "effects": told_["effects"], "gains": told_["gains"],
                     "losses": told_["losses"], "gives_up": told_.get("gives_up", []), "counted": "The numbers count only the must-haves, each at its lowest roll.", "stand_in": buy and buy["stand_in"], "where": rare_places(b, slot, aim["base"], level), "links": slot_links(slot, aim["search"]),
                     "missing": [] if buy else [f"You have {b.stats.get(a, 0):.0f} {n}. This needs {needs[n]}." for a, n in ATTRIBUTES.items() if needs.get(n, 0) > max(b.stats.get(a, 0), asked(b.facts, slot).get("instead") or 0)] + ([f"You can wear it from level {info['level']}."] if info["level"] > b.level else [])}
            card["stand_in_text"] = card["stand_in"]["why"] if card["stand_in"] else "We tried one blue item with two of these lines. It does not clearly beat what you wear." if buy else None
        else:
            wears = slot in b.gear
            keep = (todo["keep"].get(slot) if stage_ == "now" else None if problem else "Keep yours. Nothing we tried at its lowest rolls clearly beats it.") if wears else None
            card |= {"keep": bool(keep), "why": " ".join(filter(None, (problem, keep))) or ("No step of the list changes this." if wears else "You wear nothing here. It is not among the next steps."), "where": [], "links": [], "cost": no_price("Nothing to buy here now."),
                     "craft": {"recipe": None, "title": "Nothing to make", "steps": [], "material_cost": None}, "missing": []}
    return out


def slot_links(slot, search=None):
    return [link("Search for it", "market", slot) | ({"search": search} if search else {})]


def rare_places(b, slot, base, level):
    base = base or called(slot)
    out = [{"where": "trade", "how": "Buy it from other players. Use the ready searches on the market page.", "confidence": "confirmed", "source": "official trade site"},
           {"where": "anywhere", "how": f"Any monster or chest can drop a {base} once areas are high enough. Look for item level {min(level, 82)} or higher.", "confidence": "one source", "source": "game data"}]
    if b.level < 65:
        seller = "caster gear and jewellery" if slot in ("Amulet", "Ring 1", "Ring 2", "Belt") else "weapon and armour"
        out.insert(0, {"where": "vendor", "how": f"Look at the {seller} vendor in your town after each level. They sell bases and blue items for gold.", "confidence": "one source", "source": "https://conquestcapped.com/guides/path-of-exile-2/act-2/"})
    return out


FARMS = (("Essences while you open the Atlas", "Safe from the first maps on."), ("Grand Expedition chests", "Once Tier 6 maps are safe. Open the currency chests and skip most fights."),
         ("Abyss", "Only when maps with six modifiers are safe. Hard for a fragile character."))        # notes: farming
BOSSES = ("Count Geonor", "Jamanra, the Abomination", "Doryani", "The Arbiter of Ash", "Xesht, We That Are One", "The King in the Mists", "Vessel of Kulemak")
GUIDE_UNIQUES = ("Headhunter", "Pragmatism", "The Flame of Hope", "Heart of the Well", "Lavianga's Spirits")      # notes: deadeye: the guide's last version, and its file


def chase(slots):
    """What to play for in the endgame: bosses, uniques and farming, only as far as sources.json and the notes go."""
    tried, uniques, bosses = {z["name"]: z for s in slots for z in s.get("prizes", ())}, [], []
    for name in dict.fromkeys([*GUIDE_UNIQUES, *tried]):
        z = tried.get(name) or {"where": told(name, "unique"), "cost": price(name), "why_unknown": "It has random lines or goes into a socket, so it was not measured."}
        uniques.append({"name": name, "in_guide": name in GUIDE_UNIQUES, "better": z.get("better"), "why": z.get("why"), "where": z["where"], "cost": z["cost"], "why_unknown": z.get("why_unknown"), "links": [link("Prices", "market", name)]})
    wanted = {u["name"] for u in uniques} | set(PRIZE_JEWELS)
    for name in BOSSES:
        row = where(name, "boss")
        if row:
            bosses.append({"name": name, "area": row["area"], "how": row["how"], "for_you": [d for d in row.get("drops") or () if d in wanted or "Fragment" in d], "confidence": row["confidence"], "source": row["source"]})
    fit = [u["name"] for u in uniques if u["better"]]
    return {"bosses": bosses, "uniques": uniques,
            "uniques_text": WAIT if any(u["why_unknown"] == WAIT for u in uniques) else f"Clearly better than what you wear today: {listed(fit)}." if fit else "None of the uniques we could measure clearly beats what you wear today. Do not save for one yet.",
            "farming": [{"name": n, "text": text, "source": "notes: farming", "links": [link("Compare farming", "farming", None)]} for n, text in FARMS],
            "farming_text": "Pick one you can do without dying and repeat it. What others earned is a report, not a promise.",
            "guide_goal": "The guide adds item rarity, towards 100%, only once damage and defence feel fine."}


def file_level(build):
    try:
        return int(ET.parse(build["path"] if isinstance(build, dict) else build).find("Build").get("level"))
    except (OSError, ET.ParseError, AttributeError, KeyError, TypeError, ValueError):
        raise Unmeasured("The build file could not be read.") from None


def target_level(b, stage):
    if stage == "now":
        return b.level
    if stage == "next":
        return min(b.level + 10, 65) if b.level < 65 else next((s[2] for s in STAGES if s[2] > b.level), b.level)
    if stage == "endgame":
        return max(b.level, 90)
    raise ValueError('stage must be "now", "next" or "endgame"')


def craft_for(level):
    """How to improve what he finds in the campaign, or the advice to buy. It names no recipe: the five on the Craft page make other items than the one Planner measured, so they are no way to get it."""
    if level < 65:
        return {"recipe": None, "title": "Improve a white or blue one", "source": "notes: crafting", "material_cost": None,
                "steps": ["Pick up a white item of the right base.", "Use an Orb of Transmutation, then an Orb of Augmentation.", "If both modifiers help, use a Regal Orb. Keep Exalted Orbs for gear you will wear for long."]}
    return {"recipe": None, "title": "Buy it", "source": None, "material_cost": None, "steps": ["Open the search for this slot.", "Compare a few before you buy, and note the price you saw."]}


@lru_cache(None)
def unique_text(name):
    for path in (DATA / "Uniques").glob("*.lua"):
        for raw in re.findall(r"\[\[(.*?)\]\]", path.read_text(encoding="utf-8"), re.S):
            if raw.strip().split("\n")[0] == name:
                return raw.strip()
    return None


def prize(b, slot, name):
    """A unique worth dreaming of: what it does for him today, where it comes from and what it costs."""
    raw, out = unique_text(name), {"name": name, "art": {"kind": "unique", "name": name}, "where": told(name, "unique"), "cost": price(name), "links": [link("Prices", "market", name)]}
    if not raw:
        return out | {"effects": [], "tested": False, "why_unknown": "Path of Building does not have this item."}
    base = raw.split("\n")[1]
    out["level"] = bases().get(base, {}).get("level")
    if slot not in SLOTS:
        return out | {"effects": [], "tested": False, "why_unknown": "Flasks are not tested one by one."}
    if not b.measured:
        return out | {"effects": [], "tested": False, "why_unknown": WAIT}
    try:
        got = ask(b.path, "whatif", item="Rarity: UNIQUE\n" + raw, slot=slot)
    except Pending:
        return out | {"effects": [], "tested": False, "why_unknown": WAIT}
    except RuntimeError:
        return out | {"effects": [], "tested": False, "why_unknown": "Path of Building could not read this item."}
    changed = rows(got["slots"])
    new = after(b.stats, changed[0]["changes"]) if changed else b.stats
    skipped, told_ = rows(got.get("not_counted_by_pob")), balance(b.stats, new, b)
    return out | {"effects": effects(b.stats, new, b), "breaks": breaks(b.stats, new, b.level, got.get("required_level")), "tested": True, "not_counted": skipped,
                  "better": told_["ok"], "gains": told_["gains"], "losses": told_["losses"], "measured_on": f"you today at level {b.level}",
                  "why": ("" if told_["ok"] else "It does not clearly beat what you wear today. ") + trade_off(told_)}


def flask_plan(b, level, stage, fits):
    out = []
    data = bases()
    for slot, words in (("Flask 1", "Life Flask"), ("Flask 2", "Mana Flask")):
        if words == "Life Flask" and b.stats.get("ChaosInoculation"):
            continue                                                             # his Life is 1 for good: there is nothing to heal
        best = max((n for n, d in data.items() if n.endswith(words) and d["type"] == "Flask" and d["level"] <= level), key=lambda n: data[n]["level"])
        mine = b.gear.get(slot)
        have = data.get(mine["base"], {}).get("level", 1) if mine and mine["base"].endswith(words) else 0
        keep = have >= data[best]["level"]
        row = {"slot": slot, "called": words.lower(), "art": {"kind": "base", "name": best}, "yours": title(mine), "keep": keep,
               "aim": {"name": best, "base": best, "rarity": "Magic", "wants": ["Instant recovery"] if words == "Life Flask" else ["increased Recovery rate"], "item_level": min(level, 82)},
               "stand_in": None if keep else {"name": f"White {best}", "why": "The base decides most of what a flask heals. Not measured."}, "level": data[best]["level"], "attributes": {}, "missing": [],
               "where": [{"where": "vendor", "how": "Vendors in town sell flasks, and they drop everywhere.", "confidence": "one source", "source": "https://conquestcapped.com/guides/path-of-exile-2/act-2/"}],
               "cost": no_price("Blue flasks have no saved going rate. Look at the market page."), "craft": {"recipe": None, "title": "Improve a white one", "steps": ["Use an Orb of Transmutation, then an Orb of Augmentation."], "others": []},
               "why": "You already use the best size for your level." if keep else "The bigger size restores more for the same press.", "effects": [], "tested": False, "why_unknown": "Path of Building does not test flasks here.", "breaks": [],
               "links": [link("See your flasks", "gear", slot)], "priority": None}
        if stage == "endgame" and fits and slot in PRIZES:
            row["prizes"] = [prize(b, slot, n) for n in PRIZES[slot]]
        out.append(row)
    for n, (charm, why) in enumerate((("Thawing Charm", "It ends a freeze. Being frozen is a common way to die."), ("Silver Charm", "It gives speed when you are slowed."), ("Amethyst Charm", "It protects against chaos damage.")), 1):
        if charm == "Amethyst Charm" and b.stats.get("ChaosInoculation"):
            continue
        slot = f"Charm {n}"
        need = data[charm]["level"]
        has = any(g["base"] == charm for s, g in b.gear.items() if s.startswith("Charm"))
        out.append({"slot": slot, "called": "charm", "art": {"kind": "base", "name": charm}, "yours": title(b.gear.get(slot)), "keep": has,
                    "aim": {"name": charm, "base": charm, "rarity": "Magic", "wants": [], "item_level": min(level, 82)}, "stand_in": None if has else {"name": f"White {charm}", "why": "A white one already does its main job. Not measured."},
                    "level": need, "attributes": {}, "missing": [f"It needs level {need}."] if need > b.level else [],
                    "where": [{"where": "vendor", "how": "Vendors in town sell charms, and they drop everywhere. The number of charm slots depends on your belt.", "confidence": "one source", "source": "https://conquestcapped.com/guides/path-of-exile-2/act-2/"}],
                    "cost": no_price("Blue charms have no saved going rate. Look at the market page."), "craft": {"recipe": None, "title": "Improve a white one", "steps": ["Use an Orb of Transmutation."], "others": []},
                    "why": "You already wear one." if has else why, "effects": [], "tested": False, "why_unknown": "Path of Building does not test charms here.", "breaks": [], "links": [link("See your gear", "gear", slot)], "priority": None})
    return out


def support_lacks(b, name):
    """What he lacks for one more support gem. All supports of one colour together ask for 5 of its attribute each."""
    data, out = stage.gem_data(), []
    for a in ("Str", "Dex", "Int") if b.measured else ():
        if a in data.get(name, {"needs": ()})["needs"]:
            need = 5 * (1 + sum(x.get("support", False) and not x.get("off") and a in data.get(x["name"], {"needs": ()})["needs"] for g in b.skills if g.get("enabled", True) for x in g["gems"]))
            if b.usable.get(a) is not None and need > b.usable[a]:
                out.append(f"You have {b.usable[a]:.0f} {ATTRIBUTES[a]}. With one more of these supports you need {need}.")
    return out


def gem_plan(b, stage_, level, g, fits):
    """The skills and supports of this stage, in the order of the guide or note. gems.py ranks them."""
    own = [(x["gems"][0]["name"], []) for x in b.skills if x["gems"] and not x.get("granted") and not x["gems"][0]["support"] and x["gems"][0]["name"] not in GRANTED | BASIC]
    wanted = list(dict(own).items()) if not fits else CAMPAIGN_GEMS if level < 65 else [(x["gems"][0]["name"], [s["name"] for s in x["gems"][1:] if s["support"]]) for x in g.skills if x["gems"] and x["gems"][0]["name"] not in GRANTED]
    skills, supports, stats = [], [], b.usable if stage_ == "now" else b.stats
    for skill, links in wanted:
        place, mine, group = told(skill, "skill gem"), b.gem(skill), b.group(skill)
        top = allowed = stage.usable_gem_level(skill, level)
        stuck = stage.stuck(mine)
        unsure = b.unsure if allowed and stage_ == "now" and not stuck else None
        if stuck:
            top = allowed = mine["level"]
        elif unsure:
            top = allowed = None                             # no level is named that he may not be able to use
        can = stage.gem_level_now(skill, level, stats) if stage_ == "now" and not unsure and not stuck else None
        if can and can < allowed and (mine["level"] <= can if mine else can >= gem_data().get(skill, {"tier": 0})["tier"]):       # his attributes allow less than his level. A gem above that keeps its warning
            top = can
        held = bool(mine) and top != allowed and mine["level"] == top       # nothing higher today, and only his attributes are why
        ready = (place.get("level") or 1) <= level
        kind = gems.uncut_kind(skill)
        need = f"{kind} (Level {top})" if top and not stuck else None      # without a known level nothing is said about one
        spirit = stage.gem_spirit(mine) if mine else stage.spirit_cost(skill, top)
        aim = {"name": skill, "art": {"kind": "gem", "name": skill}, "have": bool(mine), "level_now": mine["level"] if mine else None, "level_aim": top, "level": stage.gem_asks(skill, top), "attributes": stage.gem_needs(skill, top),
               "ready": ready, "spirit": spirit and spirit["spirit"], "spirit_text": spirit and spirit["text"], "where": place, "level_from": told(need, "uncut gem") | {"name": need} if need and not held else None, "cost": no_price("Your gem has this level already.") if held else price(need) if need else no_price(stage.CORRUPTED) if stuck else no_price("It is not known which gem level you can use."), "held": held, "unsure": unsure, "corrupted": stage.CORRUPTED if stuck else None,
               "next_aim": None if top == allowed else {"level": allowed, "text": f"{'Your attributes hold you back. ' if held else ''}Next aim: level {allowed}. It needs {stage.in_words(stage.gem_lacks(skill, allowed, stats))}."},
               "stand_in": f"Level {max(gems.about(skill)['tier'], top - 2)} is enough to start. Its uncut gem is easier to find, and the skill is weaker until you raise it." if top and top > max(2, gems.about(skill)["tier"]) and not stuck else None, "links": [link("See your skills", "skills", skill)],
               "why": stage.CORRUPTED if stuck and not spirit else "Its gem level raises its damage, and it costs nothing to use the gems you find." if not spirit else f"It works on its own once you set aside {in_spirit(spirit)}." + (f" {spirit['why_unknown']}" if spirit["why_unknown"] else "")}
        aim["missing"] = [f"You have {stats.get(a, 0):.0f} {n}. Level {top} needs {aim['attributes'][n]}." for a, n in ATTRIBUTES.items() if aim["attributes"].get(n, 0) > stats.get(a, 0)] if b.measured else None
        if mine and top and mine["level"] > top:
            aim["note"] = f"Your file shows level {mine['level']}, which your character level cannot use yet."
        skills.append(aim)
        if b.measured and top and stage_ == "now" and (lacks := stage.gem_lacks(skill, top, stats)) is not None:      # his passives can change what gems ask for
            aim["missing"] = [f"You have {have:.0f} {n}{stage.WITH_OTHER if lacks.other else ''}. Level {top} needs {need}." for n, (need, have) in lacks.items()]
        if stuck:
            aim["missing"] = stage.unfit(skill, top, level) + (aim["missing"] or []) or aim["missing"]
        have = {x["name"] for x in (group or {"gems": []})["gems"]}
        for name in links:
            place = told(name, "support gem")
            fits, less = (place.get("level") or 1) <= level, lower(name)
            supports.append({"name": name, "missing": support_lacks(b, name) if stage_ == "now" and name not in have else [], "art": {"kind": "gem", "name": name}, "for": skill, "have": name in have, "ready": fits, "level": place.get("level"), "where": place, "cost": price(name),
                             "stand_in": {"name": less, "where": told(less, "support gem")} if less else None, "links": [link("See your supports", "skills", skill)],
                             "why": f"{'The guide' if level >= 65 else 'The campaign note'} links it to {skill}." + ("" if fits else f" Its uncut gem drops from about area level {place.get('level')}." + (f" Use {less} until then." if less else ""))})
    return skills, supports


def jewel_plan(b, stage, level):
    sockets = [i for i in b.nodes if (tree_data().get(i) or {}).get("isJewelSocket")]
    state = f"You have {len(sockets)} jewel socket{'s' if len(sockets) != 1 else ''} on your tree." if sockets else "You have no jewel socket on your tree yet. Take one before you buy a jewel."
    wants = ["increased Damage with Bows", "increased Projectile Damage", "increased Attack Speed"]
    out = [{"name": "Rare Emerald", "art": {"kind": "base", "name": "Emerald"}, "wants": wants, "stand_in": {"name": "Blue Emerald", "wants": wants[:1] + wants[2:]}, "where": told("Emerald", "jewel"), "level": None, "attributes": {},
            "cost": no_price(RARE_COST), "craft": {"recipe": None, "steps": ["Use an Orb of Transmutation, an Orb of Augmentation, a Regal Orb and one Exalted Orb. A rare jewel holds two prefixes and two suffixes."]},
            "why": "Emeralds are the jewels with bow, projectile and attack speed modifiers. " + state, "ready": bool(sockets), "effects": [], "tested": False, "why_unknown": "Jewels are not tested in the engine here.",
            "note": "The guide file has no jewels, so this comes from the build note.", "source": NOTE, "links": [link("See your tree", "tree", None)]}]
    if b.gear.get("Weapon 1", {}).get("base") not in {n for n, d in bases().items() if d["type"] == "Bow"}:
        return []
    if stage != "now" or level >= 75:
        out.append(out[0] | {"name": "Emerald with mana on kill", "wants": ["Recover 2% of maximum Mana on Kill", wants[0]], "stand_in": {"name": "Blue Emerald with mana on kill", "wants": ["Recover 2% of maximum Mana on Kill"]},
                             "why": "The cheapest cure when you run out of mana in groups. It does nothing against a lone boss."})
    if stage == "endgame":
        for name in PRIZE_JEWELS:
            out.append({"name": name, "art": {"kind": "unique", "name": name}, "wants": [], "stand_in": {"name": "Rare Emerald", "wants": wants}, "where": told(name, "unique"), "level": None, "attributes": {}, "cost": price(name),
                        "craft": {"recipe": None, "steps": []}, "why": "Two lines that add extra damage make it a finished build's jewel." if name == "Heart of the Well" else "A rare prize from its boss. Each one is different, so look at the lines before you keep it.",
                        "ready": bool(sockets), "effects": [], "tested": False, "why_unknown": "Its modifiers are random, so there is no single result.", "links": [link("Prices", "market", name)]})
    return out


def spirit_plan(b, stage_, level, g, fits):
    have, free = (b.stats.get("Spirit", 0), b.stats.get("SpiritUnreserved", 0)) if b.measured else (None, None)
    costs = reserved(b) if not fits else {s: cost for s, _ in CAMPAIGN_GEMS if (cost := stage.spirit_cost(s))} if level < 65 else reserved(g)
    need = round(have - free) if b.measured and not fits else sum(c["spirit"] or 0 for c in costs.values() if not c["free"])      # his own setup: what the engine reserves, as on every other page
    least = "at least " if any(c["each"] or c["spirit"] is None for c in costs.values()) and (fits or not b.measured) else ""       # more minions, or a gem whose cost is not known, take more
    said = stage.spirit(b.facts) if b.measured and not fits else None
    open_ = {n: c["why_unknown"] or "The number counts one minion." for n, c in costs.items() if c["why_unknown"] or c["each"]} if fits else (said or {}).get("open", ())
    need = said["need"] or 0 if open_ and said else need
    turn_ = {"quest": 0, "item": 1}
    hidden, whose = b.measured and stage.campaign_missing(b.facts), "This stage" if fits else "Your setup"
    full = (have or 0) + (stage.campaign_more(b.facts) if hidden else 0)
    if said:
        text = said["text"].removeprefix("Spirit: ")
        text = text[0].upper() + text[1:]
    elif open_ and b.measured and full >= need:
        text = f"{whose}'s auras need at least {need} Spirit and you have {full:.0f}" + (" with all the campaign's quests" if hidden else "") + f". Whether that is enough is not known. {' '.join(f'{n}: {why}' for n, why in open_.items())}"
    elif not b.measured:
        text = f"{whose}'s auras need {least}{need} Spirit. Yours is still being measured."
    elif have >= need or not hidden:
        text = f"{whose}'s auras need {least}{need} Spirit and you have {have:.0f}." + (" That is enough." if have >= need else f" You need {need - have:.0f} more, or leave one out.")
    else:
        text = f"{whose}'s auras need {least}{need} Spirit. Your file shows {have:.0f}, without what the campaign gives. If you did its quests for Spirit, you have {full:.0f} in the game" + (". Check your character panel and which Spirit quests you finished." if full >= need else f", so {need - full:.0f} are missing. Get more, or leave one out.")
    ways = sorted((r for r in table()["rows"] if r["kind"] == "spirit"), key=lambda r: (turn_.get(r["where"], 2), (r.get("amount") or 0) < 30, r["level"] or 99, r["name"]))
    return {"have": have, "free": free, "need": need, "skills": [{"name": n, **cost} for n, cost in costs.items()], "short": max(0, need - have) if b.measured else None,
            "text": text, "open": list(open_), "sure": None if not b.measured else said["sure"] if said else full < need if open_ else have >= need or full < need or not hidden,
            "campaign_counted": None if not b.measured or b.level < 65 else not hidden,
            "ways": [{"name": r["name"], **told(r["name"], "spirit"), "amount": r.get("amount")} for r in ways],
            "note": "If you skipped one of the three campaign quests, go back for it. The areas are easy at your level." if b.level >= 65 else "The three quest rewards are the first ones to get."}


def goals(b, stage_, level):
    low = [e.lower() for e in ELEMENTS if uncapped(b.stats, e) < CAP]
    fix = "Your resistances are still being measured." if not b.measured else f"Raise your lowest resistance when you can. The campaign has no goal yet; maps ask for {CAP}%." if stage.resist_goal("fire", b.level, b.about["area_level"]) is None else f"Bring {listed(low)} resistance to {CAP}%." if low else f"Your three elemental resistances are at {CAP}% or more. Keep them there with every change."
    if level < 65:
        quests = [r for r in table()["rows"] if r["kind"] == "campaign reward" and "permanent bonus" in r["how"]]
        return [fix] + [f"{r['name']} in {r['area']}: {r['gives']}." for r in quests] + ["Buy a new weapon or its base from a vendor whenever your damage feels low."]
    if stage_ != "endgame":
        return [fix, "Finish the trials for all 8 ascendancy points.", "Run the highest map tier where you do not die. Tier 1 is area level 65, and each tier adds one."]
    row = lambda n: where(n, "boss")
    return [fix, "Tier 15 and 16 maps: area level 79 and 80.",
            *(f"{n} in the {row(n)['area']}: {row(n)['drops'][0]}, a key to the Arbiter of Ash." for n in ("Count Geonor", "Jamanra, the Abomination", "Doryani")),
            f"The Arbiter of Ash in {row('The Arbiter of Ash')['area']}: always one unique.", "For currency, pick one mechanic you can do safely and repeat it. The farming page compares them."]


def plan(build, stage_="now", wait=True):
    if stage_ not in ("now", "next", "endgame"):
        raise ValueError('stage must be "now", "next" or "endgame"')
    return whole_plan(build, stage_, wait=wait)


@answered
def whole_plan(snap, stage_):
    level = target_level(snap, stage_)
    if stage_ != "now":                             # later stages count with the resistance penalty he meets there, not the one of today
        snap = snap.later(80 if stage_ == "endgame" else level if level < 65 else min(80, level))
    b = Build.ready(snap)
    fits, reason_ = b.fits(file=level >= 65)
    index = 2 if stage_ == "endgame" else 0 if not fits else choose_stage(b)[0] if stage_ == "now" else next((i for i, s in enumerate(STAGES) if s[2] >= level), 2)
    g = Build.ready(Snapshot(guide_file(index), 80)) if fits and level >= 65 else None
    todo = steps(snap, wait=not hurry()) if stage_ == "now" else None
    slots = gear_plan(b, stage_, level, todo)
    for card in slots:
        theirs = g and g.measured and g.gear.get(card["slot"])
        if theirs:
            card["guide"] = {"name": title(theirs), "mods": theirs["mods"], "note": "The guide's example. It is not advice on resistances."}
        if stage_ == "endgame" and fits:
            card["prizes"] = [prize(b, card["slot"], n) for n in PRIZES.get(card["slot"], ())]
    slots += flask_plan(b, level, stage_, fits)
    skills, supports = gem_plan(b, stage_, level, g, fits)
    jewels, ready = jewel_plan(b, stage_, level), all(s.get("measured", True) for s in slots) and (not g or g.measured) and (not todo or todo["ok"] and todo["measured"])
    return b.head() | {"measured": bool(b.measured and ready and not any(z.get("why_unknown") == WAIT for s in slots for z in s.get("prizes", ()))), "stage": stage_, "for_level": level, "fits": fits, "why_not": reason_,
                       "guide_stage": STAGES[index][1] if g else None, "guide": GUIDE if g else None, "weak_points": [] if not g else weak_points(g, index) if g.measured else None,
                       "order": todo["steps"] if todo and todo.get("steps") else [], "after_order": todo and todo.get("after"), "cost": todo and todo.get("cost"), "rule": RULE, "measured_on": f"you today at level {b.level}", "chase": chase(slots) if stage_ == "endgame" and fits else None,
                       "order_text": "These are aims for later, not steps for today. The steps are under 'now'." if not todo else WAIT if not todo.get("measured") else todo["none"] or "Do these in this order. Each step is measured with the ones before it already done.",
                       "slots": slots, "gems": skills, "supports": supports, "gem_order": "The order of the guide or note. The gem page ranks them." if fits else "Your own skills. Supports are on the gem page.",
                       "jewels": jewels, "why_no_jewels": None if jewels else "The jewel advice here is only for bows.", "spirit": spirit_plan(b, stage_, level, g, fits), "goals": goals(b, stage_, level),
                       "note": "Resistances are shown as they will be in areas of that stage" + f" (level {snap.about['area_level']}). All numbers are for you today at level {b.level}, one item at a time. You wear these later, so treat them as a direction." if stage_ != "now" else "Home shows the same steps."}


if __name__ == "__main__":
    if sys.argv[1] == "engine":
        worker()
    command, path = sys.argv[1:3]
    result = {"steps": steps, "diff": guide_diff, "plan": plan, "tree": tree_next}[command](path, *sys.argv[3:4])
    sys.stdout.buffer.write(json.dumps(result, indent=1, ensure_ascii=False).encode("utf-8"))
