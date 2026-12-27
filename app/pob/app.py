"""The PoE2 gear screen. A small page served only to this PC. Each call checks key, origin and token, takes one snapshot and one set of prices,
and passes on to the module that owns the topic. What takes long is worked out in the background: "working" true means ask again."""
import base64
import contextlib
import ctypes
from datetime import datetime
import hashlib
import hmac
import html
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import msvcrt
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
import zlib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import craft
import live
import updates
import economy
import advisor
import gearplan
import gems
import lookout
import market as trading
import planner
import progress
import rates
import rules
import stage

live.SERVING = True             # the game comes first: live.py then lets only one engine run at a time
stage.game_running = live.playing
rates.playing = live.playing
SLOTS = {"Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt"}
LIMIT = 8_000_000
WORK = threading.Lock()         # one crafting job at a time, so two requests never work out the same thing. live.py keeps the line for the engine
ONCE = threading.Lock()         # what is looked up and then added, so that a second click never adds the same again
AWAKE, HIDDEN, CLOSED = 900, 12 * 3600, 20  # seconds without a request before the server closes itself. A page loaded again asks within the 20
ThreadingHTTPServer.request_queue_size = 64    # a page full of pictures asks for many at once; Python's default of 5 turns some away
FAILED = (OSError, ValueError, RuntimeError, LookupError, TypeError, subprocess.TimeoutExpired)


class Problem(Exception):
    """Something to tell the player in plain words."""


def broke(name, exc):
    """A line in app-log.txt, unless it is a refusal or a wait and not a failure."""
    if not isinstance(exc, (Problem, craft.Unknown, trading.Problem, stage.Unreadable, live.NotYet)):       # live.py has noted why the engine did not answer
        live.log("app " + name, exc)


class Later:
    """A page to open, once answer() has made its last check."""
    def __init__(self, act, body):
        self.act, self.body = act, body


def after(write):
    """Something to write once answer() has made its last check. Its answer is what write() gives."""
    body = {}
    return Later(lambda: body.update(write()), body)


def cached(kind, command, path, also=None, **args):
    """PoB's answer for this exact build, engine version and question. `also` is a second build it depends on."""
    key = hashlib.sha256(path.read_bytes() + (also.read_bytes() if also else b"") + (HERE / "host.lua").read_bytes() + (updates.engine_version() or "").encode() + json.dumps([command, args], sort_keys=True).encode()).hexdigest()[:24]
    store = live.STATE / "cache" / f"{kind}-{key}.json"
    found = live.read(store)
    if found:
        return found
    with WORK:
        found = live.read(store)
        if not found:
            found = live.engine(command, timeout=180, xml=str(path), **args)
            live.write(store, json.dumps(found))
    return found


def settings():
    """What the player set. `folder`: where the saved builds are, when he chose another place than the usual one."""
    kept = live.read(live.STATE / "app/settings.json")
    return {"folder": kept["folder"] if isinstance(kept, dict) and isinstance(kept.get("folder"), str) else None}


def build(snap, data):
    """The build as every module takes it. The question about it is only passed on when stage.py can read and measure it."""
    given = {"path": str(snap.path), "level": snap.level, "league": snap.league, "area_level": stage.area_number(data.get("area_level"))}
    found = stage.facts(given)
    if not found["ok"]:
        raise Problem(found["why_unknown"])
    return given


def copy_of(snap, data):
    """The prepared copy, for calls that go to the engine directly."""
    return Path(stage.facts(build(snap, data))["xml"])


def measured(snap, data):
    ready = stage.prepare(build(snap, data))
    return ready, stage.measure(ready["text"])


def state(snap, data, status):
    out = live.describe(status, snap) | {"token": snap.id if snap else "", "leagues": known_leagues(snap), "engine": updates.status(), "prices": bool(economy.FEED), "odds": economy.PAGES, "version": live.VERSION}
    if not snap:
        return out
    try:
        ready, me = measured(snap, data)
    except (Problem, *stage.FAILED) as exc:   # the snapshot itself needs no engine, so the page works during an update and he can choose another build
        broke("state", exc)
        return out | {"me": snap.char, "area": None, "problem": str(exc) if isinstance(exc, Problem) else live.clean(exc)}
    return out | {"me": me, "area": {k: ready[k] for k in ("area_level", "area_known", "area_why", "stage", "penalty")}}


def unread(snap):
    """Slots with an item that Path of Building cannot read. They are not empty, so nothing is said about replacing it."""
    return {row["slot"] for row in snap.char["unread"]} if snap else set()


def seen(body, snap):
    """An answer without entries about a slot whose item could not be read. The page shows snapshot.unread instead."""
    dark = unread(snap) - {None}
    if dark and body.get("slot") in dark:
        raise Problem("Path of Building could not read the item you wear there, so there is nothing to compare with. Look at the item in the game.")
    return {key: [row for row in value if not (isinstance(row, dict) and row.get("slot") in dark)] if isinstance(value, list) else value for key, value in body.items()} if dark else body


def answer_state(snap, data, status):
    """The state, or only "same" when the page already has it. What was sent last is kept, so the next window can show it at once."""
    out = state(snap, data, status)
    out["etag"] = hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()[:16]
    if data.get("have") == out["etag"]:
        return {"same": True, "etag": out["etag"]}
    try:
        live.write(live.STATE / "last-state.json", json.dumps(out))
    except OSError:
        pass                              # only makes the next start slower
    return out


def last_state():
    """The last state sent, as text that is safe inside a script element. It is data: the page parses it and never runs it."""
    kept = live.read(live.STATE / "last-state.json")
    return json.dumps(kept if isinstance(kept, dict) and kept.get("etag") and "snapshot" in kept else None).replace("<", "\\u003c")


def away(_, data):
    """The window is hidden, for example behind the game, or it was closed. A hidden page sends nothing, so it gets longer."""
    Handler.patience = CLOSED if data.get("closed") else HIDDEN
    return {}


# ---------------------------------------------------------------- a pasted Path of Building code as the character
def label(text):
    return re.sub(r"[\x00-\x1f<>]", "", str(text or "")).strip()[:40]


def keep(data, name, league, me):
    with live.Lock():
        live.keep(data, name, league, time.time(), me=me, build={}, tried=[])


def paste(snap, data):
    """The code becomes the snapshot, kept by live.py like a saved build. It has no file, so nothing is followed."""
    text, league = decode(data.get("code") or ""), data.get("league")
    if league and league not in rates.names():
        raise Problem("Pick a league from the list.")
    temp = live.STATE / f"incoming-{secrets.token_hex(4)}.xml"
    live.write(temp, text)
    try:
        me = told(lambda: live.engine("summary", timeout=120, xml=str(temp)))
    finally:
        temp.unlink(missing_ok=True)
    if not me.get("gear"):
        raise Problem("That build has no gear in it, so there is nothing to work with.")
    name = label(data.get("name")) or "Pasted build"
    same = snap and snap.char.get("pasted") and snap.name == name            # a league is never carried to another build
    told(keep, text.encode("utf-8"), name, league or (snap.league if same else None), me | {"pasted": True})
    return {"chosen": True}


# ---------------------------------------------------------------- what takes long
JOBS, DESK, SETTLED = {}, threading.Lock(), [""]


def fetching():
    """True while the price lists are being fetched. What is asked meanwhile is worked out once, with the finished set."""
    child = rates._run["child"]
    if busy := child is not None and child.poll() is None:
        return busy
    SETTLED[0] = json.dumps(sorted((name, found["checked"]) for name, found in rates.book()["lists"].items()))
    return False


def loading():
    """A sentence while some price lists are not there yet, as on the first start, else None. Without them nothing can be "do now"."""
    now = rates.book()
    if not economy.FEED or not now["league"] or not now["offered"] or not set(rates.CATEGORIES) - set(now["lists"]):
        return None
    if fetching():
        return "Prices are still loading. This takes a minute or two on the first start."
    return "Some price lists are not there yet, so some advice has no price. They load by themselves " + ("when the game is closed." if live.playing() else "within the hour.")


def later(name, snap, data, steps, empty):
    """The fullest answer so far, and "working" while more is coming. `steps` give one answer each, fuller every time. Each question is worked out
    once, also when two windows ask, and again after the prices or the engine changed or 30 seconds after a failure."""
    asked = {k: v for k, v in data.items() if k not in ("token", "league", "part")}
    busy, wait = fetching(), loading()
    if busy and wait and name in ("gems", "upgrades"):
        return empty | {"working": True, "prices_loading": wait}
    key = json.dumps([name, snap.id, SETTLED[0], updates.stamp(), asked], sort_keys=True, default=str)
    with DESK:
        job = JOBS.get(key)
        if not job or job["error"] and time.monotonic() - job["ended"] > 30:
            for old in [k for k, j in JOBS.items() if j["ended"]][:-40]:
                del JOBS[old]
            job = JOBS[key] = {"answer": None, "error": None, "ended": None, "news": threading.Event()}

            def work():
                try:
                    for step in steps:
                        with rates.one_set():
                            job["answer"] = step()
                        job["news"].set()
                except FAILED as exc:
                    broke(name, exc)
                    job["error"] = live.clean(exc)
                except Exception as exc:  # a thread has nobody to tell, so the next request does
                    broke(name, exc)
                    job["error"] = "Something went wrong while this was worked out."
                job["ended"] = time.monotonic()
                job["news"].set()
            threading.Thread(target=work, daemon=True, name=name).start()
    job["news"].wait(0.6)
    ended, found = job["ended"], job["answer"]
    if found is None and job["error"]:
        raise Problem(job["error"] if "again" in job["error"] else job["error"].rstrip(".") + ". Try again in a moment.")
    return (empty if found is None else found) | {"working": not ended, "prices_loading": wait} | ({"why_unknown": job["error"]} if job["error"] else {})


def boss_of(data):
    boss = data.get("boss")
    return boss if isinstance(boss, (str, dict)) and boss else None


def pick(value, allowed, default):
    return value if value in allowed else default


STAGES = ("now", "next", "endgame")


def upgrades(snap, data):
    me, sort, boss = build(snap, data), pick(data.get("sort"), advisor.SORTS, advisor.SORTS[0]), boss_of(data) if isinstance(data.get("boss"), dict) else None
    steps = [lambda: advisor.first(me, sort, boss), lambda: advisor.upgrades(me, sort, boss=boss, wait=False), lambda: advisor.upgrades(me, sort, boss=boss)]
    empty = {"items": [], "partial": True, "first": [], "notes": [], "resists": None, "waiting": "Your options are being measured."}
    return later("upgrades", snap, {"sort": sort, "boss": boss, "area_level": data.get("area_level")}, steps, empty)


def resists(snap, data):
    found = upgrades(snap, {"area_level": data.get("area_level")})
    return (found["resists"] or {}) | {"working": found["working"]}


def report(snap, data):
    me, boss = build(snap, data), boss_of(data)
    return later("report", snap, data, [lambda: progress.report(me, boss=boss, part="first"), lambda: progress.report(me, boss=boss)],
                 {"error": None, "rows": [], "complete": False, "pending": ["your numbers"], "character": {"level": snap.level, "class": None, "ascendancy": None, "main_skill": None}})


def why(snap, data):
    if data.get("topic") not in advisor.TOPICS:
        raise Problem("Pick one of the questions.")
    me, said = build(snap, data), data.get("answers") if isinstance(data.get("answers"), dict) else None
    try:
        return later("why", snap, data, [lambda: advisor.why(data["topic"], me, said, wait=False), lambda: advisor.why(data["topic"], me, said)], {"topic": data["topic"], "ask": None, "causes": [], "partial": True})
    except ValueError:
        raise Problem("One of these answers must be a number.") from None


def gem_order(snap, data):
    me, step = build(snap, data), pick(data.get("stage"), STAGES, "now")
    boss = data.get("boss") if isinstance(data.get("boss"), str) else None
    return later("gems", snap, data, [lambda: gems.order(me, step, boss)], {"stage": step, "items": [], "more": [], "done": [], "needs": [], "notes": [], "message": "Your gems are being tested in Path of Building."})


def plan(snap, data):
    return gearplan.plan(build(snap, data), pick(data.get("stage"), STAGES, "now"), wait=False)


def tree_next(snap, data):
    points = data.get("points")
    return gearplan.tree_next(build(snap, data), points if type(points) is int and 1 <= points <= 20 else 6, wait=False)


# ---------------------------------------------------------------- one question, one module
def farming(snap, data):
    done = data.get("confirmed")
    return progress.farming(build(snap, data), [x for x in done if isinstance(x, str)] if isinstance(done, list) else ())


def death(snap, data):
    said = data.get("answers") if isinstance(data.get("answers"), dict) else {}
    return progress.death(said | ({"build": str(snap.path)} if snap else {}))


def watch(snap, data):
    return lookout.watch(build(snap, data), pick(data.get("stage"), STAGES, "now"))


def judge(snap, data):
    return lookout.judge(data.get("slot"), build(snap, data), data.get("base"), data.get("item_level"))


def draft(snap, data):
    if not data.get("what"):
        raise Problem("Pick a gear slot first.")
    if not snap.league:
        raise Problem("Choose your league first, so the search opens in the right market.")
    if isinstance(data.get("what"), str) and data["what"] in unread(snap):
        raise Problem("Path of Building could not read the item you wear there, so there is nothing to compare with.")
    if "Rarity:" in str(data.get("what")) and isinstance(data["what"], str):
        item_text({"item": data["what"]})        # a pasted item, so the same check as everywhere
    return trading.draft(data.get("what"), pick(data.get("mode"), ("flexible", "exact"), "flexible"), build=build(snap, data))


def loose(value):
    """The same data without the order of its lists."""
    if isinstance(value, dict):
        return {key: loose(part) for key, part in value.items()}
    return sorted(map(loose, value), key=lambda part: json.dumps(part, sort_keys=True)) if isinstance(value, list) else value


def wish(url):
    """What a search asks for. The order of its lines may differ although nothing else does."""
    place, _, query = url.partition("?q=")
    return place, loose(json.loads(urllib.parse.unquote(query))) if query else None


def save_search(snap, data):
    found, title = draft(snap, data), label(data.get("title"))

    def write():
        links = {tier["name"]: wish(tier["url"]) for tier in found.get("tiers", []) if tier.get("url")}
        with ONCE:
            last = (trading.shelf()["searches"] or [{}])[-1]
            same = links and {name: wish(url) for name, url in last.get("links", {}).items()} == links and last.get("league") == found.get("league") and title in ("", last.get("title"))
            return last if same else trading.save(found, title=title)
    return after(write)


def note_price(_, data):
    try:
        price = float(data.get("price"))
    except (TypeError, ValueError, OverflowError):
        raise Problem("Type the price as a number above 0.") from None
    new = {"version": data.get("version"), "price": price, "currency": data.get("currency"), "date": data.get("date") or f"{datetime.now():%Y-%m-%d}"}
    with ONCE:
        kept = next((s for s in trading.shelf()["searches"] if s["id"] == data.get("id")), None)
        if kept and kept["notes"] and new.items() <= kept["notes"][-1].items():
            return kept                   # the last one, sent twice
        return trading.save(id=data.get("id"), **new)


def estimate(snap, data):
    return trading.estimate(str(data.get("item") or ""), build(snap, data) if snap else None)


# ---------------------------------------------------------------- crafting questions, the lines of an item, skills
def item_text(data):
    text = str(data.get("item") or "").strip()
    if not 20 < len(text) < 8000 or "Rarity:" not in text:
        raise Problem("That does not look like an item. In the game, hover over it and press Ctrl+Alt+C, then paste here.")
    return trading.parse(text)["text"]         # the one reader of pasted items: the tidied copy, or a refusal with a sentence for the player


def on_bench(snap, data, slots=None):
    """[(item as the engine reads it, what its headers say)] for the pasted item, or for these worn slots."""
    if slots is None:
        plain, tagged = craft.advanced(item_text(data))
        wants = [{"item": plain}]
    else:
        wants, tagged = [{"slot": s} for s in slots], ()
    try:
        found = cached("parts", "parts", copy_of(snap, data), items=wants)["items"]
    except live.Dropped:
        raise
    except RuntimeError:
        found = []
    if slots is None and not found:
        raise Problem("Path of Building could not read that item, or it isn't gear.")
    return [(item | {"character_level": snap.level}, tagged) for item in found]


def one_item(snap, data):
    if data.get("item"):
        return on_bench(snap, data)[0]
    if data.get("slot") not in SLOTS:
        raise Problem("Pick a gear slot first.")
    found = on_bench(snap, data, [data["slot"]])
    if not found:
        raise Problem("Path of Building could not read the item you wear there. Look at it in the game." if data["slot"] in unread(snap) else "There is nothing in that slot.")
    return found[0]


def craft_ask(snap, data):
    item, tagged = one_item(snap, data) if snap and (data.get("item") or data.get("slot") in SLOTS) else (None, ())
    question = data["choice"] if isinstance(data.get("choice"), dict) else str(data.get("text") or "")[:300]
    return planner.ask(question, item, tagged)


def craft_options(snap, data):
    item, tagged = one_item(snap, data)
    return planner.options(item, tagged)


def lines_of(item, tagged):
    """Lines with side and tier, open spots, sockets and quality of one item. What cannot be told for certain is null, with the reason."""
    out = {"slot": item["slot"], "lines": [{"text": x["text"], "side": None, "tier": None, "tiers": None, "does": [], "note": None, "fixed": True} for x in item["lines"]], "open": {"prefix": None, "suffix": None}, "why_unknown": None,
           "sockets": {"total": item.get("sockets"), "empty": None if rules.maybe_full(item) else (item.get("sockets") or 0) - len(rules.runes_in(item))},
           "quality": {"now": item.get("quality") or 0, "max": 20 if item["kind"] not in ("Ring", "Amulet", "Belt", "Quiver") else 0}, "look": rules.LOOK if rules.maybe_full(item) else None, "options": [], "say": None}
    try:
        mods = craft.corrected(craft.pool(craft.page_for(item["kind"], item.get("sub")))["mods"], item["kind"])
        readings, doubt = craft.read_item(item, mods, tagged)
    except craft.Unknown as exc:
        return out | {"why_unknown": str(exc)}
    room = [rules.spare(found, rules.capacity(item["rarity"], item["kind"])) for found in readings]
    known = {text: m for m in readings[0] for text in m["now"]} if not doubt else {}
    shapes = lambda m: [craft.shape(text)[0] for text in m["lines"]]
    for line in out["lines"]:
        m = known.get(line["text"])
        if m:
            ladder = sorted({o["level"] for o in mods if o["group"] == "normal" and o["side"] == m["side"] and o["families"] == m["families"] and shapes(o) == shapes(m)}, reverse=True)
            line |= {"side": m["side"], "tiers": len(ladder) or None, "tier": ladder.index(m["level"]) + 1 if m["level"] in ladder else None, "fixed": bool(m["fractured"])}
    return out | {"open": {side: min(r[side] for r in room) for side in rules.SIDES}, "note": doubt}


def item(snap, data):
    return lines_of(*one_item(snap, data | {"item": None}))


def marks(snap, data):
    worn = [g["slot"] for g in measured(snap, data)[1]["gear"] if g["slot"] in SLOTS]
    rows = [lines_of(*found) for found in on_bench(snap, data, sorted(worn))]
    dark = {slot: {"open": {"prefix": None, "suffix": None}, "sockets": None, "quality": None, "look": None, "why_unknown": "Path of Building could not read this item."} for slot in unread(snap) if slot}
    return {"slots": dark | {row["slot"]: {k: row[k] for k in ("open", "sockets", "quality", "look", "why_unknown")} for row in rows}}


WORDS = {}


def gem_words(names):
    """What each gem does, in the game's own words, from Path of Building's data files."""
    version = updates.engine_version() or ""
    if WORDS.get("version") != version:
        found, name = {}, None
        for file in ("act_dex", "act_int", "act_str", "sup_dex", "sup_int", "sup_str", "other"):
            try:
                text = (live.ENGINE / f"Data/Skills/{file}.lua").read_text(encoding="utf-8")
            except OSError:
                continue
            for key, value in re.findall(r'^\t(name|description) = "((?:[^"\\]|\\.)*)"', text, re.M):
                if key == "name":
                    name = value
                elif name:
                    found.setdefault(name, value.replace("\\n", " ").replace('\\"', '"'))
        WORDS.update(version=version, found=found)
    return {n: WORDS["found"].get(n) for n in names}


def skills(snap, data):
    """The skill groups with the main one first. Hit, rate and mana are known for the main skill only. What to change comes from gem-order."""
    _, me = measured(snap, data)
    words, places, rows = gem_words({g["name"] for x in me["skills"] for g in x["gems"] if g.get("name")}), gems.sockets(snap.path), []
    for group in sorted((g for g in me["skills"] if g.get("enabled", True)), key=lambda g: not g.get("main")):
        first = next((g for g in group["gems"] if not g.get("support") and g["name"] not in stage.BASIC), None)
        if first:
            main, stats = bool(group.get("main")), me["stats"]
            rows.append({"name": first["name"], "level": first.get("level"), "quality": first.get("quality"), "words": words[first["name"]], "main": main, "sockets": places.get(first["name"]), "next": None,
                         **{k: stats.get(key) if main else None for k, key in (("hit", "AverageDamage"), ("rate", "Speed"), ("mana_cost", "ManaCost"))},
                         "supports": [{"name": g["name"], "words": words[g["name"]], "why": None, "change": None, "instead": None} for g in group["gems"] if g.get("support")]})
    return {"skills": rows}


def decode(code):
    """A Path of Building code is a compressed build file. Anything else is turned away before PoB sees it."""
    code = "".join(str(code).split())
    if code.startswith("http"):
        raise Problem("That is a link. On the player's page, use the button that copies the Path of Building code, then paste that here.")
    try:
        raw = base64.b64decode(code.replace("-", "+").replace("_", "/") + "=" * (-len(code) % 4), validate=True)
        engine = zlib.decompressobj()
        text = engine.decompress(raw, LIMIT)
        if engine.unconsumed_tail:
            raise Problem("That build is too big.")
        if not engine.eof or engine.unused_data:
            raise ValueError
        text = text.decode("utf-8")
        if "<PathOfBuilding2" in text[:400]:
            live.whole(text.encode())
    except (ValueError, zlib.error, live.Damaged):
        raise Problem("That is not a complete Path of Building code. Copy it again and paste the whole thing.") from None
    if "<PathOfBuilding2" not in text[:400]:
        raise Problem("That code is for a different game. Make sure you copied it from the Path of Exile 2 section.")
    return text


BENCHES = {}


def benches(wants, snap, data, described=None):
    """Crafting outcomes for these items. Kept while the build, the items and the day stay the same."""
    path = copy_of(snap, data)
    key = hashlib.sha256(path.read_bytes() + json.dumps(wants, sort_keys=True).encode()).hexdigest() + time.strftime("%Y%m%d") + updates.stamp()
    if key not in BENCHES:
        with WORK:
            if len(BENCHES) > 12:
                BENCHES.clear()
            if key not in BENCHES:
                BENCHES[key] = craft.workbench(path, wants, snap.level, described)
    return BENCHES[key]


def market(snap):
    """(prices, when they were checked, what he owns) for this snapshot's league. Asked once for each answer."""
    league = snap.league if snap else None
    try:
        found, checked = craft.prices(league) if league else ({}, None)
    except (OSError, ValueError, KeyError, craft.sqlite3.Error):
        found, checked = {}, None
    return found, checked, craft.wallet(league)


def craft_book(snap, _):
    found, checked, own = market(snap)
    used = sorted({name for r in craft.RECIPES for s in r["steps"] for name in s["uses"] + s["extra"]} | {"Exalted Orb", "Greater Exalted Orb", "Perfect Exalted Orb", "Chaos Orb", "Divine Orb", "Regal Orb"})
    return craft.recipe_book(found, own) | {"wallet": own, "names": used, "market": {n: round(found[n], 1) for n in used if n in found}, "priced": live.when(checked) if checked else None, "actions": list(rules.ACTIONS.values()), "omens": list(rules.OMENS.values())}


def advise(bench, found, own):
    """`divine_price` is the rate these costs were worked out with, so the page never mixes two sets of prices."""
    out = craft.advise(bench, found, own) | {"divine_price": found.get("Divine Orb")}
    out["odds"]["out_of_date"] = craft.out_of_date(bench.checked)
    return out


def craft_all(snap, data):
    if not economy.PAGES:                  # said at once, before Path of Building is started for nothing
        raise Problem(craft.NO_ODDS)
    worn = {g["slot"] for g in measured(snap, data)[1]["gear"]}
    ready, blocked = benches([{"slot": s} for s in sorted(SLOTS & worn)], snap, data)
    found, _, own = market(snap)
    return {"items": [advise(b, found, own) for b in ready], "blocked": blocked}


def craft_item(snap, data):
    if "Unidentified" in item_text(data):
        raise Problem("Identify the item first, then copy it again.")
    if not economy.PAGES:
        raise Problem(craft.NO_ODDS)
    found, tagged = on_bench(snap, data)[0]
    if found.get("slot") not in SLOTS:
        raise Problem("Path of Building could not read that item, or it isn't gear.")
    ready, blocked = benches([{"slot": found["slot"], "item": craft.advanced(item_text(data))[0], "tagged": tagged}], snap, data, [found])
    if blocked:
        raise Problem(blocked[0]["why"])
    prices, _, own = market(snap)
    return advise(ready[0], prices, own) | {"text": str(data["item"])}       # the page drops it once the text differs


def set_wallet(snap, data):
    try:
        return {"wallet": craft.set_wallet(data.get("name"), data.get("count"), snap.league if snap else None)}
    except (TypeError, ValueError):
        raise Problem("Type a whole number from 0 to 99999.") from None


def known_leagues(snap):
    """What he can choose from, with the league his build was imported from."""
    names, own = rates.names(), snap.char.get("league_suggested") if snap else None
    return names if own is None or own in names or not isinstance(own, str) or not re.fullmatch(r"[\w' -]{1,60}", own) else [*names, own]


def engine(_, data):
    """Path of Building: "get" starts the download that the player asked for, "stop" ends it."""
    if data.get("do") == "get":
        updates.JOB.start()
    elif data.get("do") == "stop":
        updates.JOB.halt.set()
    return updates.status()


def told(act, *args):
    """An action of live.py, with its reason in plain words when it does not work."""
    try:
        return act(*args)
    except (RuntimeError, OSError) as exc:
        if not isinstance(exc, live.Told):
            broke(getattr(act, "__name__", "action"), exc)
        raise Problem(live.clean(exc)) from None


def head_of(root, file):
    """Level and class from the first lines of a saved build. Path of Building writes them first, so nothing is measured and no engine runs."""
    try:
        with live.inside(root, file)[0].open("rb") as build:
            text = build.read(4096).decode("utf-8", "replace")
    except (OSError, live.Told):
        return {"level": None, "class": None}
    if "<PathOfBuilding2" not in text:
        return {"level": None, "class": None, "why_unknown": "This is not a build of Path of Building for Path of Exile 2."}
    said = dict(re.findall(r'(\w+)="([^"]*)"', (re.search(r'<Build\s((?:[^>"]|"[^"]*")*)>', text) or ("", ""))[1]))
    level, kind = said.get("level", ""), next((said[k] for k in ("ascendClassName", "className") if said.get(k) not in (None, "", "None")), None)
    return {"level": int(level) if re.fullmatch(r"[1-9]\d?|100", level) else None, "class": html.unescape(kind) if kind else None}


def saved_builds(_, data, status):
    given = data.get("folder") if isinstance(data.get("folder"), str) and data["folder"].strip() else None
    folder, names = given or settings()["folder"] or status.get("build", {}).get("folder"), rates.leagues()
    try:
        found = told(live.builds, None if data.get("usual") is True else folder)
    except Exception as exc:
        exc.more = {"leagues": names}     # without a saved build he can still paste a code, and that needs a league
        raise
    if given or data.get("usual") is True:
        live.write(live.STATE / "app/settings.json", json.dumps({"folder": found["folder"] if given else None}))
    root = Path(found["folder"])
    return found | {"builds": [row | {"id": row["file"]} | head_of(root, row["file"]) for row in found["builds"]], "leagues": names}


def my_build(_, data):
    told(live.choose, data.get("id"), settings()["folder"] or live.stored().get("build", {}).get("folder"))
    return {"chosen": True}


def set_league(snap, data):
    if data.get("league") not in known_leagues(snap):
        raise Problem("Pick a league from the list.")
    told(live.set_league, data["league"])
    return {"chosen": True}


# What an action needs. None: it is not about a snapshot, so no token is asked for. "any": the page's token. "read": also a snapshot.
# Those with a token only read before the last check, and what they write or open comes after it (Later). So a 409 has changed nothing.
ACTIONS = {"state": (answer_state, "status"), "away": (away, None), "engine": (engine, None), "saved-builds": (saved_builds, "status"), "choose": (my_build, None), "paste": (paste, None), "league": (set_league, None),
           "wallet": (set_wallet, None), "craft-book": (craft_book, "any"), "craft-all": (craft_all, "read"), "craft-item": (craft_item, "read"),
           "upgrades": (upgrades, "read"), "resists": (resists, "read"), "report": (report, "read"), "farming": (farming, "read"), "death": (death, "any"), "why": (why, "read"),
           "gem-order": (gem_order, "read"), "plan": (plan, "read"), "tree-next": (tree_next, "read"),
           "skills": (skills, "read"), "marks": (marks, "read"), "item": (item, "read"), "craft-ask": (craft_ask, "any"), "craft-options": (craft_options, "read"),
           "draft": (draft, "read"), "estimate": (estimate, "any"), "saved": (lambda *_: trading.saved(), "any"), "save-search": (save_search, "read"),
           "note-price": (note_price, None), "drop-search": (lambda _, data: trading.drop(data.get("id")), None),
           "rates": (lambda *_: rates.head() | {"prices_loading": loading()}, "any"), "prices": (lambda _, d: rates.table(d.get("category"), d.get("search") or "", d.get("sort") or "value", d.get("page") or 1), "any"),
           "price-history": (lambda _, d: rates.history(d.get("name"), d.get("base"), d.get("variant"), d.get("corrupted")), "any"),
           "watch": (watch, "read"), "judge": (judge, "read")}
ALONE = {"craft-all", "craft-item"}      # nobody else waits for these, so their engine runs end when the page goes away
GONE = set("add addon addon-write check compare everyone guide-diff link my-build remove settings stash stash-confirm stash-finish trade verdict".split())     # what other editions of this app had


NEWER = 409, {"error": "There is a newer snapshot. Reloading."}
ODD = 400, {"error": "That question was not understood. Reload the page and try again."}
KINDS = dict.fromkeys("slot category version".split(), str) | {"what": (str, dict), "item_level": (int, float)}      # what every call takes there, if anything


def odd(data):
    """Is a value of a kind that no module takes there?"""
    return any(value is not None and (isinstance(value, bool) or not isinstance(value, KINDS[key])) for key, value in data.items() if key in KINDS) or isinstance(data.get("what"), dict) and odd(data["what"])


def answer(name, data):
    """The only way out to the page. Every answer about the character is made from one snapshot, and says which."""
    action, needs = ACTIONS[name]
    if odd(data):
        return ODD
    status = live.stored()
    snap, more = live.snapshot(status), ()
    if needs == "status":              # no token; it gets the status that the snapshot was read with
        needs, more = None, (status,)
    token = snap.id if snap else ""
    changed = lambda: needs and getattr(live.snapshot(), "id", "") != token
    try:
        if needs and data.get("token") != token:
            return NEWER
        if needs == "read" and not snap:
            raise Problem("Choose your build first.")
        with rates.one_set() if needs else contextlib.nullcontext():
            body = action(snap, data, *more)
        if changed():
            return NEWER
        if needs == "read":
            body = body if isinstance(body, Later) else seen(body, snap)
        if isinstance(body, Later):
            body.act()
            body = body.body
        return 200, body | ({"snapshot": live.card(snap)} if needs else {})
    except live.Dropped:
        raise
    except Exception as exc:                  # keep the window working and say so
        if changed():                         # the files of an old snapshot go away, so an action may also fail because of a newer one
            return NEWER
        broke(name, exc)
        more = getattr(exc, "more", {})
        if isinstance(exc, (Problem, craft.Unknown, trading.Problem, stage.Unreadable)):
            return 400, {"error": str(exc)} | more      # sentences for the player; the text of any other error is not for him
        if isinstance(exc, ValueError):
            return ODD[0], ODD[1] | more
        return 500, {"error": "Something went wrong. " + live.clean(exc)} | more


def gone(connection):
    """True once the page closed this request. Nothing more is ever sent on it before the answer, so data to read means the end."""
    try:
        return bool(select.select([connection], [], [], 0)[0]) and connection.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True


class Handler(BaseHTTPRequestHandler):
    token, seen, patience = "", time.time(), AWAKE

    def log_message(self, *_):
        pass

    def version_string(self):
        return "poe2-gear"

    def send_error(self, code, *_):
        self.close_connection = True          # as Python's own page does, which this replaces
        self.reply(code, b'{"error":"Unknown request."}')

    def reply(self, code, body, kind="application/json", nonce=None):
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if nonce:
            self.send_header("Content-Security-Policy", f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
                             "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.send(body)

    def send(self, body):
        try:
            self.end_headers()
            self.wfile.write(body)
        except OSError:                       # the page closed before its answer came
            self.close_connection = True

    def local(self):
        """Only this window: the exact address, and never a request that another site started. A header that comes twice is refused."""
        here = f"127.0.0.1:{self.server.server_port}"
        return self.headers.get_all("Host") == [here] and self.headers.get_all("Origin", ["http://" + here]) == ["http://" + here]

    def body(self):
        """The request as a dict, or None unless it is complete and exactly as long as it says."""
        sizes = self.headers.get_all("Content-Length") or []
        if "Transfer-Encoding" in self.headers or len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,7}", sizes[0]) or int(sizes[0]) > 4_000_000:
            return None
        raw = self.rfile.read(int(sizes[0]))
        try:
            data = json.loads(raw) if len(raw) == int(sizes[0]) else None
        except (ValueError, RecursionError):
            return None
        return data if isinstance(data, dict) else None

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/ping" and self.local():
            return self.reply(200, b'"poe2-gear"')
        if url.path == "/favicon.ico" and self.local():
            self.send_response(204)
            self.send_header("Cache-Control", "max-age=86400")       # every browser asks for it; a refusal would be an error in the page's console
            return self.end_headers()
        key = urllib.parse.parse_qs(url.query).get("k", [""])[0]
        if url.path != "/" or not self.local() or not hmac.compare_digest(key.encode(), self.token.encode()):
            return self.reply(403, b'{"error":"Open the app with its start file."}')
        nonce = secrets.token_urlsafe(12)
        page = (HERE / "app.html").read_text(encoding="utf-8").replace("%NONCE%", nonce).replace("%TOKEN%", self.token).replace("%LAST%", last_state())
        self.reply(200, page.encode(), "text/html", nonce)

    def do_POST(self):
        keys = self.headers.get_all("X-App", [])
        if not self.local() or len(keys) != 1 or not hmac.compare_digest(keys[0].encode(), self.token.encode()):
            return self.reply(403, b'{"error":"Open the app with its start file."}')
        Handler.seen, Handler.patience = time.time(), AWAKE
        name, data = self.path.strip("/"), self.body()
        live.dropped.set((lambda: gone(self.connection)) if name in ALONE else (lambda: False))
        try:
            code, body = answer(name, data) if name in ACTIONS and data is not None else (400, {"error": "This version of PoE2 Gear cannot do that." if name in GONE else "Unknown request."})
        except live.Dropped:
            self.close_connection = True
            return
        except OSError as exc:                # the status is locked
            broke(name, exc)
            code, body = 500, {"error": "Something went wrong. " + live.clean(exc)}
        self.reply(code, json.dumps(body, ensure_ascii=False).encode("utf-8", "replace"))


def show(url):
    for root in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        chrome = Path(os.environ.get(root, "")) / "Google/Chrome/Application/chrome.exe"
        if chrome.is_file():
            subprocess.Popen([str(chrome), "--app=" + url, "--window-size=1280,900"])
            return
    webbrowser.open(url)


def forget():
    """Answers kept in memory that were made without an engine, or with another one."""
    for module in list(sys.modules.values()):
        if str(getattr(module, "__file__", None) or "").startswith(str(HERE)):
            for thing in list(vars(module).values()):
                if callable(getattr(thing, "cache_clear", None)):
                    thing.cache_clear()
    JOBS.clear()
    BENCHES.clear()


def running(note):
    """The address of the app that runs already. It asks this PC only and follows no redirect."""
    old = live.read(note)
    if isinstance(old, dict) and type(old.get("port")) is int and 0 < old["port"] < 65536 and re.fullmatch("[A-Za-z0-9_-]{20,64}", str(old.get("key"))):
        ask = http.client.HTTPConnection("127.0.0.1", old["port"], timeout=2)
        try:
            ask.request("GET", "/ping")
            reply = ask.getresponse()
            if reply.status == 200 and reply.read(100) == b'"poe2-gear"':
                return f"http://127.0.0.1:{old['port']}/?k={old['key']}"
        except (OSError, ValueError, http.client.HTTPException):
            pass
        finally:
            ask.close()
    return None


def alone(note, patience=40):
    """(the open lock, None) for the only running app, or (None, the address of the one that runs). A busy app may answer late."""
    file, end = (note.parent / "app.lock").open("a+b"), time.monotonic() + patience
    while True:
        try:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            return file, None
        except OSError:
            if address := running(note):
                file.close()
                return None, address
            if time.monotonic() > end:
                file.close()
                raise Trouble("PoE2 Gear is already running, but it does not answer. Wait a minute and try again. If that does not help, restart your PC.") from None
            time.sleep(0.5)


def workplace(work):
    """An empty folder for copies of his build while it is measured. It is inside the app's folder, so that they go with it."""
    try:
        if work.is_symlink() or work.is_junction():
            os.rmdir(work)                             # only the link, never what it points to
        elif work.is_file():
            work.unlink()
        shutil.rmtree(work, ignore_errors=True)        # what a run left behind that was cut off
        work.mkdir(exist_ok=True)
        probe = work / secrets.token_hex(8)            # without the right to write, tempfile would try for hours
        probe.mkdir()
        probe.rmdir()
    except OSError:
        raise Trouble(f"PoE2 Gear cannot write into its folder:\n{work}\n\nCheck that the disk is not full and that you may write there.") from None
    tempfile.tempdir = str(work)


class Trouble(Exception):
    """Why the app can't start, in words for the player."""


def main():
    note = live.STATE / "app/app.json"
    live.STATE.mkdir(parents=True, exist_ok=True)
    note.parent.mkdir(mode=0o700, exist_ok=True)       # on Windows too, only he and the system may open what is in here
    lock, address = alone(note)
    if address:
        return show(address)
    try:
        serve(note)
    finally:
        lock.close()                                   # Windows opens the lock with it


def serve(note):
    with contextlib.suppress(updates.Stop):
        updates.settle()
    updates.JOB.ready = forget
    workplace(live.STATE / "tmp")
    Handler.token = secrets.token_urlsafe(24)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    live.write(note, json.dumps({"port": server.server_port, "key": Handler.token}))

    def idle():
        while time.time() - Handler.seen < Handler.patience:
            try:
                live.follow()                 # takes his build when he saved it again
                updates.tick(live.playing(), lookout.MISSING)
                rates.tick(live.playing())
            except Exception as exc:          # the next round tries again
                broke("background", exc)
            time.sleep(5)
        server.shutdown()
    threading.Thread(target=idle, daemon=True).start()
    if "--no-window" not in sys.argv:
        show(f"http://127.0.0.1:{server.server_port}/?k={Handler.token}")
    try:
        server.serve_forever()
    finally:
        live.stop()                       # every engine run of this app ends with it
        updates.JOB.halt.set()
        if updates.JOB.busy():
            updates.JOB.thread.join(10)       # it takes its unfinished file away
        end = time.monotonic() + 10
        while live._busy[0] and time.monotonic() < end:
            time.sleep(0.1)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:                  # it was started by a double click, so there is no window that could show this
        live.log("the start", exc)
        if "--no-window" not in sys.argv:
            ctypes.windll.user32.MessageBoxW(None, str(exc) if isinstance(exc, Trouble) else f"PoE2 Gear could not start ({type(exc).__name__}).\n\nUnpack the whole zip again and try once more. Details are in\n{live.DATA / 'app-log.txt'}", "PoE2 Gear", 0x10)
        sys.exit(1)
