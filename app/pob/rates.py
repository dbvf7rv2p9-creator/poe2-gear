"""Going rates for everything the public economy lists of poe.ninja cover, always in Divine and in Exalted.

  rates.py refresh    get what changed in the price feed (the app starts this in the background)
  rates.py head       the rate shown on every page

Looking something up only reads the saved answers. Only refresh() and leagues() ask, and only the feed that config.json names, never poe.ninja:
its index at most once an hour, then the lists of the player's league that changed. Never while the game runs. The format is feed/FORMAT.md.
Rare items have no going rate here.
"""
from contextlib import closing, contextmanager, suppress
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from http.client import HTTPException
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import economy
import live
import web

SOURCE = "poe.ninja economy data"
CATEGORIES = {"Currency": "Currency", "Runes": "Runes", "Essences": "Essences", "SoulCores": "Soul Cores", "Abyss": "Abyssal Bones", "Ritual": "Omens", "Expedition": "Expedition",
              "Delirium": "Liquid Emotions", "Breach": "Catalysts", "Verisium": "Verisium", "Forgemarks": "Forgemarks and Bloodmarks", "Fragments": "Fragments", "Idols": "Idols",
              "UncutGems": "Uncut Gems", "LineageSupportGems": "Lineage Gems", "UniqueWeapons": "Unique Weapons", "UniqueArmours": "Unique Armours",
              "UniqueAccessories": "Unique Accessories", "UniqueFlasks": "Unique Flasks", "UniqueCharms": "Unique Charms", "UniqueJewels": "Unique Jewels",
              "UniqueSanctumRelics": "Unique Relics", "UniqueTablets": "Unique Tablets"}
HOUR, DAY = 3600, 86400
STALE = 2 * HOUR                 # the source renews about hourly, so this is one missed round
PAGE = 50
KEEP, EVERY = 60 * DAY, 2 * DAY  # history: how long, and how long every hour is kept before one point a day is enough
LISTINGS = 10                    # a unique with fewer listings is a thin market
TRADES, VALUE = 200, 10          # so is a stackable with fewer pieces traded, unless they were worth this many Divine together
ODD = 5                          # an uncut gem this many times dearer than one of a higher level
LIMIT = 8_000_000
LEASE = 600                      # a refresh that died is forgotten after this many seconds
AHEAD = 60                       # a time further ahead than this cannot be right
TABLES = """CREATE TABLE IF NOT EXISTS cache(path TEXT PRIMARY KEY,payload BLOB,checked REAL,due REAL,etag TEXT,error TEXT);
            CREATE TABLE IF NOT EXISTS prices(league TEXT,category TEXT,checked REAL,quotes BLOB,PRIMARY KEY(league,category,checked));"""


def page(category, league):
    """The key of a list in the saved answers."""
    kind = "stash/current/item" if category in economy.UNIQUES else "exchange/current"
    return f"{kind}/overview?" + urlencode({"league": league, "type": category})


def plain(text):
    """For comparing names: no accents, capitals or curly quotes."""
    text = unicodedata.normalize("NFKD", str(text or "")).replace("\u2019", "'")
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).casefold().split())


def number(value):
    """A number that can be calculated with, or None for anything else that a damaged record may hold."""
    return value if type(value) in (int, float) and abs(value) < 1e15 else None


def saved(payload, path):
    """(the saved answer, whether a part of it is damaged). None when nothing of it can be used."""
    try:
        data = json.loads(payload)
    except (TypeError, ValueError):
        return None, True
    if path == "leagues":
        good = [x for x in data if isinstance(x, dict) and all(isinstance(x.get(k), str) and x[k] for k in ("id", "name"))] if isinstance(data, list) else []
        return good or None, not good or len(good) < len(data)
    if not isinstance(data, dict) or not isinstance(data.get("lines"), list):
        return None, True
    core = data.get("core") if isinstance(data.get("core"), dict) else {}
    dicts = lambda rows: [x for x in rows if isinstance(x, dict)] if isinstance(rows, list) else []
    lines = dicts(data["lines"])
    clean = data | {"lines": lines, "items": dicts(data.get("items")), "core": core | {"items": dicts(core.get("items")), "rates": core.get("rates") if isinstance(core.get("rates"), dict) else {}}}
    return clean, len(lines) < len(data["lines"])


# ---------------------------------------------------------------- reading the saved answers
_book = {"db": None, "leagues": (None, []), "index": (None, None), "lists": {}}
_lock = threading.RLock()
_request = threading.local()


@contextmanager
def one_set():
    """Everything looked up inside uses one league and one set of prices, also when a refresh ends meanwhile."""
    outer = getattr(_request, "book", None)
    _request.book = outer or book()
    try:
        yield
    finally:
        _request.book = outer


def rows_of(data, category):
    """One list as rows in Divine, with everything needed to judge the price."""
    core = data.get("core") or {}
    rates = {**(core.get("rates") or {}), core.get("primary"): 1}
    divine = rates.get("divine")
    if not economy.positive(divine):
        return []
    names = {row["id"]: row.get("name") for row in [*(core.get("items") or []), *(data.get("items") or [])] if "id" in row}
    rows = []
    for line in data.get("lines") or []:
        name, value = line.get("name") or names.get(line.get("id")), line.get("primaryValue")
        if not isinstance(name, str) or not name or not economy.positive(value) or not math.isfinite(value * divine):
            continue
        name = name[:economy.LONG]
        trend = next((t for t in (line.get("sparkline"), line.get("sparkLine")) if isinstance(t, dict)), {})
        days, volume = trend.get("data") if isinstance(trend.get("data"), list) else [], line.get("volumePrimaryValue")
        row = {"name": name, "base": economy.short(line.get("baseType")), "variant": economy.short(line.get("variant")), "corrupted": line.get("corrupted"), "category": category, "divine": value * divine,
               "listings": number(line.get("listingCount")), "traded": round(volume / value) if economy.positive(volume) else None,
               "change_week": number(trend.get("totalChange")) if len(days) >= 7 and days[0] is not None else None}
        row["why_thin"] = None
        if category in economy.UNIQUES:
            if (row["listings"] or 0) < LISTINGS:
                row["why_thin"] = f"Only {row['listings'] or 0} listings, so one odd price can set it."
        elif number(volume) is not None and (row["traded"] or 0) < TRADES and volume * divine < VALUE:
            row["why_thin"] = f"Hardly traded (about {row['traded'] or 0} pieces), so one odd price can set it."
        row["find"], row["words"] = plain(name), plain(f"{name} {row['base'] or ''} {row['variant'] or ''} {CATEGORIES[category]}")
        rows.append(row)
    if category == "UncutGems":
        levels = [(re.match(r"(.+) \(Level (\d+)\)$", row["name"]), row) for row in rows]
        for found, row in levels:
            above = [r["divine"] for f, r in levels if found and f and f[1] == found[1] and int(f[2]) > int(found[2])]
            if above and row["divine"] > ODD * min(above):
                row["why_thin"] = "A higher level costs far less, so a few odd trades probably set this price."
    return rows


def book():
    """The saved lists. An answer is read again only after it changed; a damaged one is named, never guessed."""
    if getattr(_request, "book", None):
        return _request.book
    path = Path(economy.DB)
    with _lock:
        if _book["db"] != path:
            _book.update(db=path, leagues=(None, []), index=(None, None), lists={})
        wanted, league, lost = chosen(_book["leagues"][1])
        lists, closed, broken = {}, 0, set()
        try:
            with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)) as db:
                closed = max([number(x) or 0 for x, in db.execute("SELECT due FROM cache WHERE path IN ('@waiting','@backoff')")], default=0)
                heads = {p: (etag or checked, checked) for p, checked, etag in db.execute("SELECT path,checked,etag FROM cache WHERE payload IS NOT NULL")}
                mark = heads.get("leagues", (None,))[0]
                if _book["leagues"][0] != mark:
                    _book["leagues"] = (mark, saved(db.execute("SELECT payload FROM cache WHERE path='leagues'").fetchone()[0], "leagues")[0] or [] if mark else [])
                wanted, league, lost = chosen(_book["leagues"][1])
                if _book["index"][0] != (mark := heads.get("@index", (None,))[0]):
                    _book["index"] = (mark, {x for x, files in json.loads(db.execute("SELECT payload FROM cache WHERE path='@index'").fetchone()[0]).items() if files} if mark else None)
                for category in CATEGORIES if league else ():
                    key = page(category, league)
                    if key in heads:
                        mark, checked = heads[key]
                        old = _book["lists"].get(category)
                        if not old or old["mark"] != (key, mark):
                            data, bad = saved(db.execute("SELECT payload FROM cache WHERE path=?", (key,)).fetchone()[0], key)
                            try:
                                old = {"mark": (key, mark), "rows": rows_of(data, category) if data else [], "core": data["core"] if data else {}, "bad": bad}
                            except (ValueError, KeyError, TypeError, AttributeError):
                                old = {"mark": (key, mark), "rows": [], "core": {}, "bad": True}
                        lists[category] = old | {"checked": checked}
                        if old["bad"]:
                            broken.add(category)
                _book["lists"] = lists
        except sqlite3.OperationalError:                      # no file yet, or busy
            lists = {}
        except sqlite3.DatabaseError:
            lists, lost = {}, lost or "The saved price file is damaged, so no price can be shown."
        return {"wanted": wanted, "league": league, "lost": lost, "known": bool(_book["leagues"][1]), "offered": _book["index"][1] is None or league in _book["index"][1], "lists": lists, "units": units(lists), "closed": closed, "broken": broken}


def chosen(leagues):
    """(name, id on the price feed, why it is unknown). His character's league, or the first one while no character was ever read."""
    if not Path(live.CHARACTER).exists():
        return (leagues[0].get("name"), leagues[0].get("id"), None) if leagues else (None, None, None)
    try:
        name = json.loads(Path(live.CHARACTER).read_text(encoding="utf-8"))["character"]["league"]
    except (OSError, ValueError, KeyError, TypeError):
        name = None
    if not isinstance(name, str) or not name.strip():
        return None, None, "League unknown. Choose your league first, so the prices fit it."
    return name, next((x["id"] for x in leagues if name in (x.get("id"), x.get("name"))), None), None


def units(lists):
    """How many Exalted and Chaos one Divine is worth. The currency list decides, so every page shows the same rate."""
    for found in [lists[c] for c in ("Currency", *lists) if c in lists]:
        rates = {**(found["core"].get("rates") or {}), found["core"].get("primary"): 1}
        if all(economy.positive(rates.get(k)) for k in ("divine", "exalted")):
            return {k: rates[k] / rates["divine"] for k in ("exalted", "chaos") if economy.positive(rates.get(k))} | {"checked": found["checked"]}
    return {}


def age(now, *times):
    """League, age and state of an answer: those of its oldest part. A missing or impossible time is 'not verified'.
    While the site is closed to us the old price stays, and the status says that we wait."""
    clock = time.time()
    sure = bool(times) and all(number(t) and t <= clock + AHEAD for t in times)
    seconds = max(0, clock - min(times)) if sure else None
    return {"league": now["league"] or now["wanted"], "checked": economy.iso(min(times)) if sure else None, "age_minutes": int(seconds // 60) if sure else None, "stale": not sure or seconds > STALE,
            "status": "not verified" if not sure else "waiting" if now["closed"] > clock else "old" if seconds > STALE else "current"}


def parts(row, now):
    """The times behind a converted price: its own list, and the currency list that gives the rate."""
    return [now["lists"][row["category"]]["checked"]] + ([now["units"]["checked"]] if now["units"] else [])


def four(value):
    """Four digits, as exact as the source is."""
    return None if value is None else float(f"{value:.4g}")


def short(value):
    if value >= 100:
        return f"{four(value):,.0f}"
    return format(Decimal(f"{value:.3g}" if value >= 1 else f"{value:.2g}"), "f")


def both(divine, exalted):
    """The larger unit first from one Divine on, otherwise Exalted first. Never rounded to zero."""
    if divine is None:
        return "no price"
    parts = [f"{short(divine)} div"] + ([f"{short(exalted)} ex"] if exalted else [])
    first, *rest = parts if divine >= 1 else parts[::-1]
    return first + (f" ({rest[0]})" if rest else "")


def worth(divine, now):
    exalted = divine * now["units"]["exalted"] if now["units"] else None
    return {"divine": four(divine), "exalted": four(exalted), "text": both(divine, exalted)}


def shown(row, now):
    return ({k: row[k] for k in ("name", "base", "variant", "corrupted", "category", "change_week", "listings", "traded", "why_thin")} | worth(row["divine"], now)
            | {"thin": bool(row["why_thin"]), "art": {"kind": "gem" if row["category"] in ("UncutGems", "LineageSupportGems") else "item" if row["category"] in economy.UNIQUES else "currency", "name": row["name"]}} | age(now, *parts(row, now)))


ABSENT = "The public price list does not have this."


def nothing(why, name=None, choices=(), now=None):
    now = now or book()
    return {"divine": None, "exalted": None, "text": "no price", "why_unknown": why, "choices": list(choices), "source": SOURCE, "league": now["league"] or now["wanted"],
            "links": [{"text": "Search the market", "page": "market", "id": name}] if name else []}


def why_empty(now):
    if not economy.FEED:
        return "Prices are not set up in this version."
    if now["lost"]:
        return now["lost"]
    if not now["known"]:
        return "Prices have not arrived yet. They come by themselves while the game is closed and the PC is online."
    if not now["league"] or not now["offered"]:
        return f"There is no public price list for the league {now['wanted']}."
    return None


def damaged(now, category=None):
    names = [CATEGORIES[c] for c in CATEGORIES if c in now["broken"] and category in (None, "", c)]
    return f"The saved list {', '.join(names)} is damaged. It is fetched again within the hour." if names else None


def yes_or_no(value):
    """True, False or None (not asked). A web address brings these as words."""
    if value is None or value is True or value is False:
        return value
    if value in ("true", "false"):
        return value == "true"
    raise ValueError("corrupted is true or false")


# ---------------------------------------------------------------- what the pages ask
def head():
    now = book()
    rate = now["units"]
    out = {"divine_in_exalted": four(rate.get("exalted")), "divine_in_chaos": four(rate.get("chaos")), "source": SOURCE} | age(now, *([rate["checked"]] if rate else []))
    if not rate:
        return out | {"text": "No exchange rate yet", "why_unknown": why_empty(now) or damaged(now, "Currency") or "The currency list has not been fetched yet."}
    return out | {"text": f"1 Divine = {out['divine_in_exalted']:,.1f} Exalted"}


def price(name, base=None, variant=None, corrupted=None):
    """The going rate of a currency, stackable or unique. Several versions come back as choices; none is picked for him."""
    now = book()
    try:
        corrupted = yes_or_no(corrupted)
        if any(x is not None and not isinstance(x, str) for x in (name, base, variant)):
            raise ValueError("name, base and variant are words")
    except ValueError as exc:
        return nothing(f"This question was not understood: {exc}.", now=now)
    wanted = plain(name)
    if why := why_empty(now):
        return nothing(why, name, now=now)
    same = [row for found in now["lists"].values() for row in found["rows"] if wanted and row["find"] == wanted]
    fits = [row for row in same if (base is None or plain(row["base"]) == plain(base)) and (variant is None or plain(row["variant"]) == plain(variant))
            and (corrupted is None or bool(row["corrupted"]) == corrupted)]
    if len(fits) == 1:
        return shown(fits[0], now) | {"source": SOURCE, "choices": []}
    if fits:
        return nothing(f"There are {len(fits)} versions with different prices. Choose yours.", name, [shown(row, now) for row in fits], now)
    if same:
        return nothing("This version has no price. The others are listed.", name, [shown(row, now) for row in same], now)
    if not wanted:
        return nothing("No name was given.", now=now)
    return nothing(damaged(now) or f"{ABSENT} Rare items are never in it, because every one is different.", name, now=now)


STAMP = ("league", "checked", "age_minutes", "stale", "status")


@one_set()
def cost(amount, currency="Exalted Orb"):
    """An amount of one currency in both units, for the cost of an option."""
    now, ask = book(), {"amount": amount, "currency": currency}
    if number(amount) is None or amount < 0:
        return ask | nothing("This question was not understood: the amount is a number, zero or more.", now=now)
    if plain(currency) in ("divine orb", "exalted orb") and now["units"]:      # the rate itself, not its rounded price
        return ask | worth(amount if plain(currency) == "divine orb" else amount / now["units"]["exalted"], now) | age(now, now["units"]["checked"])
    found = price(currency)
    if found["divine"] is None:
        return ask | found
    return ask | worth(found["divine"] * amount, now) | {k: found[k] for k in STAMP}


@one_set()
def bill(wanted):
    """Several things bought together, [(name, count)]. One unknown price makes the whole unknown; what is known stands in `known`, the rest in `unknown`."""
    now, total, times, unknown, thin, why = book(), 0, [], [], False, None
    for name, count in wanted:
        got = price(name)
        if got["divine"] is None:
            unknown.append(name)
            why = why or f"{name}: {got['why_unknown']}"
            continue
        row = next(r for found in now["lists"].values() for r in found["rows"] if r["find"] == plain(name))
        total, thin, times = total + row["divine"] * count, thin or got["thin"], times + parts(row, now)
    out = {"items": [{"name": n, "count": c} for n, c in wanted], "unknown": unknown, "thin": thin, "source": SOURCE}
    if not unknown:
        if not wanted:
            return out | {"divine": 0, "exalted": 0, "text": "nothing to buy", "known": None} | age(now) | {"stale": False, "status": "current"}
        return out | worth(total, now) | {"known": None} | age(now, *times)
    known = worth(total, now) if times else None
    return out | {"divine": None, "exalted": None, "known": known, "why_unknown": why, "text": f"{known['text']} plus unknown" if known else "no price"} | age(now, *times)


def table(category=None, search="", sort="value", page=1):
    now = book()
    out = {"rows": [], "total": 0, "page": 1, "pages": 1, "source": SOURCE, "league": now["league"] or now["wanted"],
           "categories": [{"id": c, "title": title, "count": len(now["lists"][c]["rows"]) if c in now["lists"] else 0} | age(now, *([now["lists"][c]["checked"]] if c in now["lists"] else []))
                          | ({"why_unknown": damaged(now, c)} if c in now["broken"] else {}) for c, title in CATEGORIES.items()]}
    try:
        page = int(page)
    except (TypeError, ValueError, OverflowError):
        page = 0
    if page < 1 or category and category not in CATEGORIES or sort not in ("value", "name", "change") or not isinstance(search or "", str):
        return out | {"why_unknown": "This question was not understood: check the category, the order and the page."}
    words = plain(search).split()
    rows = [row for kind, found in now["lists"].items() if category in (None, "", kind) for row in found["rows"] if all(w in row["words"] for w in words)]
    if sort == "name":
        rows.sort(key=lambda r: (r["find"], -r["divine"]))
    elif sort == "change":
        rows.sort(key=lambda r: (r["change_week"] is None, -(r["change_week"] or 0), r["find"]))
    else:
        rows.sort(key=lambda r: (-r["divine"], r["find"]))
    pages = max(1, -(-len(rows) // PAGE))
    page = min(page, pages)
    out |= {"rows": [shown(row, now) for row in rows[(page - 1) * PAGE:page * PAGE]], "total": len(rows), "page": page, "pages": pages}
    return out | ({"why_unknown": why} if (why := why_empty(now) or damaged(now, category)) else {})


def history(name, base=None, variant=None, corrupted=None):
    """One point a day for a small chart, at most 60. Damaged records are left out, and that is said."""
    now = book()
    with one_set():
        found = price(name, base, variant, corrupted)
    out = {"points": [], "source": SOURCE, "league": now["league"] or now["wanted"]}
    if found["divine"] is None:
        return out | {"why_unknown": found["why_unknown"]}
    wanted, bad, clock = (found["name"], found["base"], found["variant"], found["corrupted"]), [], time.time()

    def daily(db, category):
        days = db.execute("SELECT MAX(checked) FROM prices WHERE league IN (?,?) AND category=? AND checked>? AND checked<=? GROUP BY date(checked,'unixepoch') ORDER BY 1", (now["league"], now["wanted"], category, clock - KEEP, clock + AHEAD))
        for checked, in days.fetchall():
            text = db.execute("SELECT quotes FROM prices WHERE league IN (?,?) AND category=? AND checked=?", (now["league"], now["wanted"], category, checked)).fetchone()[0]
            try:
                quotes = json.loads(text)
            except (TypeError, ValueError):
                quotes = None
            if not isinstance(quotes, list):
                bad.append(checked)
                continue
            yield datetime.fromtimestamp(checked, timezone.utc).date().isoformat(), [q for q in quotes if isinstance(q, dict) and q.get("unit") == "divine" and economy.positive(q.get("price"))]
    try:
        with closing(sqlite3.connect(f"{Path(economy.DB).resolve().as_uri()}?mode=ro", uri=True, timeout=5)) as db:
            exalted = [(day, 1 / q["price"]) for day, quotes in daily(db, "Currency") for q in quotes if q.get("name") == "Exalted Orb"]
            out["points"] = [{"date": day, "divine": four(q["price"]), "exalted": four(q["price"] * rate) if (rate := next((r for d, r in reversed(exalted) if d <= day), None)) else None}
                             for day, quotes in daily(db, found["category"]) for q in quotes if tuple(q.get(k) for k in ("name", "base", "variant", "corrupted")) == wanted]
    except sqlite3.Error:
        return out | {"why_unknown": "The saved price history could not be read."}
    if bad and not out["points"]:
        return out | {"why_unknown": "The saved price history is damaged."}
    return out | ({"note": "Some days are missing, because their saved record is damaged."} if bad else {})


# ---------------------------------------------------------------- asking the feed
playing = live.playing
PATH = re.compile(r"[a-z0-9-]+/[A-Za-z]+-[0-9a-f]{16}\.json")
INDEX = 2_000_000                # bytes of index.json


def due(db, path):
    rows = db.execute("SELECT due FROM cache WHERE path IN (?,'@backoff','@waiting')", (path,)).fetchall()
    return max([number(x) or 0 for x, in rows], default=0) <= time.time()


def reserve(db, token):
    """Take or renew the one place for a refresh, in one step for every process. False while someone else has it."""
    db.execute("BEGIN IMMEDIATE")
    with db:
        until, owner = db.execute("SELECT due,etag FROM cache WHERE path='@refresh'").fetchone() or (0, None)
        now = time.time()
        if owner != token and now < (number(until) or 0) <= now + LEASE:
            return False
        db.execute("INSERT OR REPLACE INTO cache(path,due,etag) VALUES('@refresh',?,?)", (now + LEASE, token))
        return True


def get(db, path, name, limit, etag=None):
    """(bytes or None when nothing changed, ETag, why it failed, why the round must stop)."""
    if not re.match(r"https://|http://127\.0\.0\.1:", economy.FEED):
        return None, None, "The feed address must start with https://", "no feed"
    try:
        with web.urlopen(Request(economy.FEED.rstrip("/") + "/" + name, headers={"User-Agent": economy.AGENT, "Accept": "application/json"} | ({"If-None-Match": etag} if etag else {})), timeout=20) as answer:
            data = economy.body(answer, limit)
            return (data, answer.headers.get("ETag"), None, None) if len(data) <= limit else (None, None, "Too big", None)
    except web.Paused as exc:                                      # nothing was sent, so this is no failure of the list
        with db:
            db.execute("INSERT OR REPLACE INTO cache(path,due) VALUES('@waiting',?)", (exc.until,))
        return None, None, "Waiting", "waiting"
    except HTTPError as exc:
        if exc.code == 304:
            return None, etag, None, None
        return None, None, f"HTTP {exc.code}", "waiting" if exc.code in (403, 429, 503) else None
    except OSError:
        return None, None, "Fetch failed", "no connection to the price feed"
    except HTTPException:                                          # a cut answer: the other lists are still asked for
        return None, None, "Unreadable answer", None


def read_index(data):
    """{league id: {category: entry}} and the leagues of a new index. ValueError when any part is not as feed/FORMAT.md says."""
    found = json.loads(data)
    if not isinstance(found, dict) or found.get("format") != 1 or not economy.named(found.get("leagues")):
        raise ValueError("not a price index")
    files = {}
    for league in found["leagues"]:
        rows = league.get("files")
        if not isinstance(rows, dict):
            raise ValueError("no files")
        for kind in rows.keys() & CATEGORIES.keys():
            row = rows[kind]
            if (not isinstance(row, dict) or not isinstance(row.get("path"), str) or not PATH.fullmatch(row["path"]) or not re.fullmatch("[0-9a-f]{64}", str(row.get("sha256")))
                    or type(row.get("size")) is not int or not 0 < row["size"] <= LIMIT or number(row.get("checked")) is None or row["checked"] > time.time() + DAY):
                raise ValueError("a file that is not described as it should be")
        files[league["id"]] = {kind: rows[kind] for kind in CATEGORIES if kind in rows}
    return files, [{"id": x["id"], "name": x["name"]} for x in found["leagues"]]


def ask_index(db):
    """Asks for the index and keeps what it says. Returns why the round must stop, or None."""
    row = db.execute("SELECT payload,etag FROM cache WHERE path='@index'").fetchone() or (None, None)
    data, etag, error, stop = get(db, "@index", "index.json", INDEX, row[1] if row[0] else None)
    if stop == "waiting" and error == "Waiting":
        return stop
    new = None
    if data is not None:
        try:
            new = read_index(data)
        except (ValueError, RecursionError, TypeError, KeyError):
            error = "Unreadable answer"
    with db:
        db.execute("INSERT OR IGNORE INTO cache(path) VALUES('@index')")
        db.execute("UPDATE cache SET due=?,error=? WHERE path='@index'", (time.time() + HOUR, error))
        if new:
            db.execute("UPDATE cache SET payload=?,etag=?,checked=? WHERE path='@index'", (json.dumps(new[0]), etag, time.time()))
            leagues = json.dumps(new[1])
            db.execute("INSERT OR REPLACE INTO cache(path,payload,checked,etag) VALUES('leagues',?,?,?)", (leagues, time.time(), hashlib.sha256(leagues.encode()).hexdigest()))
        if stop:
            db.execute("INSERT OR REPLACE INTO cache(path,due) VALUES('@backoff',?)", (time.time() + HOUR,))
    return stop or (None if row[0] or new else "no index")


def wanted(db, league):
    """[(category, entry of the index)] for the lists of this league that are not saved as the index has them."""
    row = db.execute("SELECT payload FROM cache WHERE path='@index'").fetchone()
    files = json.loads(row[0]).get(league, {}) if row and row[0] else {}
    have = {path: (etag, checked) for path, etag, checked in db.execute("SELECT path,etag,checked FROM cache WHERE payload IS NOT NULL")}
    return [(kind, entry) for kind, entry in files.items() if have.get(page(kind, league)) != (entry["sha256"], entry["checked"])]


def ask(db, path, entry):
    """(the list changed, why the round must stop). A failure never replaces a good list."""
    old, etag = db.execute("SELECT payload,etag FROM cache WHERE path=?", (path,)).fetchone() or (None, None)
    if old and etag == entry["sha256"]:                            # the same prices, confirmed again
        with db:
            db.execute("UPDATE cache SET checked=? WHERE path=?", (entry["checked"], path))
        return False, None
    data, _, error, stop = get(db, path, entry["path"], entry["size"])
    if error == "Waiting":
        return False, stop
    if not error:
        found, bad = saved(data, path) if len(data) == entry["size"] and hashlib.sha256(data).hexdigest() == entry["sha256"] else (None, True)
        if not found or bad or not economy.priced(found) and economy.priced(saved(old, path)[0]):       # a list that was always empty may stay empty
            error = "Unreadable answer"
    with db:
        db.execute("INSERT OR IGNORE INTO cache(path) VALUES(?)", (path,))
        db.execute("UPDATE cache SET due=?,error=? WHERE path=?", (time.time() + HOUR if error else 0, error, path))
        if not error:
            db.execute("UPDATE cache SET payload=?,checked=?,etag=? WHERE path=?", (data, entry["checked"], entry["sha256"], path))
        if stop:
            db.execute("INSERT OR REPLACE INTO cache(path,due) VALUES('@backoff',?)", (time.time() + HOUR,))
    return not error, stop


def remember(db, league, category):
    """A point for the charts, only when a price moved."""
    payload, checked = db.execute("SELECT payload,checked FROM cache WHERE path=?", (page(category, league),)).fetchone()
    data, bad = saved(payload, category) if payload else (None, True)
    if bad or number(checked) is None:
        return
    quotes = json.dumps(economy.quotes(data, category), separators=(",", ":"))
    last = db.execute("SELECT quotes FROM prices WHERE league=? AND category=? ORDER BY checked DESC LIMIT 1", (league, category)).fetchone()
    if last != (quotes,):
        with db:
            db.execute("INSERT OR IGNORE INTO prices VALUES(?,?,?,?)", (league, category, checked, quotes))


def tidy(db):
    now = time.time()
    with db:
        db.execute("DELETE FROM prices WHERE checked<? OR (checked<? AND (league,category,checked) NOT IN (SELECT league,category,MAX(checked) FROM prices GROUP BY league,category,date(checked,'unixepoch')))",
                   (now - KEEP, now - EVERY))


def refresh():
    """Ask for every list that is due, one after the other. Only one refresh runs at a time, in any process. Never call this on a click."""
    out, token = {"asked": 0, "changed": 0, "stopped": None}, uuid.uuid4().hex
    try:
        with closing(sqlite3.connect(economy.DB, timeout=15)) as db:
            db.executescript(TABLES)
            if not reserve(db, token):
                return out | {"stopped": "another refresh is running"}
            try:
                return round_trip(db, token, out)
            finally:
                with db:
                    db.execute("DELETE FROM cache WHERE path='@refresh' AND etag=?", (token,))
    except sqlite3.OperationalError:
        return out | {"stopped": "the price file is busy"}
    except sqlite3.DatabaseError:
        return out | {"stopped": "the price file is damaged"}


def round_trip(db, token, out):
    if due(db, "@index"):
        if playing():
            return out | {"stopped": "the game is running"}
        out["asked"] += 1
        out["stopped"] = ask_index(db)
    row = db.execute("SELECT payload FROM cache WHERE path='leagues'").fetchone()
    league = chosen(saved(row[0], "leagues")[0] or [])[1] if row and row[0] else None
    for category, entry in wanted(db, league) if league and not out["stopped"] else ():
        path = page(category, league)
        if not due(db, path):
            continue
        if playing():
            out["stopped"] = "the game is running"
            break
        if not reserve(db, token):
            out["stopped"] = "another refresh is running"
            break
        changed, out["stopped"] = ask(db, path, entry)
        out["asked"] += 1
        out["changed"] += changed
        if changed:
            remember(db, league, category)
        if out["stopped"]:
            break
    if out["changed"]:
        tidy(db)
    return out


def names():
    """The leagues to choose from: those of the feed, else those of config.json. Asks nobody."""
    try:
        with closing(sqlite3.connect(f"{Path(economy.DB).resolve().as_uri()}?mode=ro", uri=True, timeout=5)) as db:
            row = db.execute("SELECT payload FROM cache WHERE path='leagues'").fetchone()
    except sqlite3.Error:
        row = None
    return [x["name"] for x in (saved(row[0], "leagues")[0] or [] if row else [])] or list(economy.LEAGUES)


def leagues():
    """The same, after a look at the index when it is due. Without any index it is asked for once a minute instead of once an hour."""
    if economy.FEED:
        with suppress(sqlite3.Error, OSError), closing(sqlite3.connect(economy.DB, timeout=15)) as db:
            db.executescript(TABLES)
            if not db.execute("SELECT 1 FROM cache WHERE path='@index' AND payload IS NOT NULL").fetchone():
                with db:
                    db.execute("UPDATE cache SET due=0 WHERE path IN ('@index','@backoff') AND due<=?", (time.time() + HOUR - 60,))
            if due(db, "@index"):
                ask_index(db)
    return names()


_run = {"child": None, "looked": 0}


def tick(running):
    """Called every few seconds by the app. Starts at most one background refresh, and looks for work once a minute."""
    child = _run["child"]
    if not economy.FEED or running or (child is not None and child.poll() is None) or 0 <= time.time() - _run["looked"] < 60:
        return False
    _run["looked"] = time.time()
    now = book()
    try:
        with closing(sqlite3.connect(f"{Path(economy.DB).resolve().as_uri()}?mode=ro", uri=True, timeout=5)) as db:
            if not due(db, "@index") and not (now["league"] and any(due(db, page(kind, now["league"])) for kind, _ in wanted(db, now["league"]))):
                return False
    except sqlite3.Error:                                         # no file yet
        pass
    _run["child"] = subprocess.Popen([str(live.PYTHON), "-I", "-B", str(Path(__file__).resolve()), "refresh"], creationflags=live.QUIET, cwd=HERE,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


if __name__ == "__main__":
    try:
        print(json.dumps(refresh() if sys.argv[1:] == ["refresh"] else head(), indent=1))
    except Exception as exc:
        live.log("the price lists", exc)               # nobody reads what a background run prints
        raise
