"""What is set in config.json, and how a public price list is read."""
import json
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import IncompleteRead
from pathlib import Path

from pob_engine import DATA

CONFIG = json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text(encoding="utf-8"))
FEED = CONFIG["feed"]            # the folder with index.json of the price feed. Empty: this version has no prices
PAGES = CONFIG["poe2db"] is True # false: nothing is asked from PoE2DB, and there are no crafting odds
LEAGUES = CONFIG["leagues"]      # offered while there is no list from the feed
DB = DATA / "market.sqlite3"
UNIQUES = ["UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueFlasks", "UniqueCharms",
           "UniqueJewels", "UniqueSanctumRelics", "UniqueTablets"]
AGENT = "PoE2-Gear/0.1.0"
PATIENCE = 30                    # seconds for a whole answer, however slowly it comes


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="seconds")


LONG = 200        # characters of a name that are kept


def short(text):
    """A name as it came, without an endless rest."""
    return text[:LONG] if isinstance(text, str) else None


def positive(value):
    """A price, rate or count that can be calculated with. Real ones lie between 0.00001 and some thousands; NaN and what overflows are refused."""
    return type(value) in (float, int) and 1e-9 < value < 1e12


def retry_after(value, now):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - now)
        except (ValueError, TypeError, OverflowError):
            return 0


def body(answer, limit):
    """An answer read in blocks, at most `limit` + 1 bytes, within PATIENCE. The time limit of a request only counts for each single read."""
    if not hasattr(answer, "read1"):
        return answer.read(limit + 1)
    data, until = b"", time.monotonic() + PATIENCE
    while len(data) <= limit and (block := answer.read1(min(65536, limit + 1 - len(data)))):
        data += block
        if time.monotonic() > until:
            raise TimeoutError("too slow")
    if len(data) <= limit and getattr(answer, "length", None):       # read1() does not mind an early end
        raise IncompleteRead(data)
    return data


def named(leagues):
    """Is this a whole list of leagues, each with id and name?"""
    return isinstance(leagues, list) and bool(leagues) and all(isinstance(x, dict) and all(isinstance(x.get(k), str) and x[k] for k in ("id", "name")) for x in leagues)


def priced(data):
    """Does this list, saved or new, hold a price that can be shown?"""
    try:
        data = json.loads(data) if isinstance(data, (bytes, str)) else data
        core = data["core"]
        return bool(quotes(data, "")) and positive({**(core.get("rates") or {}), core.get("primary"): 1}.get("divine"))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return False


def quotes(data, category):
    core = data.get("core", {})
    unit = core.get("primary")
    if not isinstance(unit, str):
        return []
    meta = {row["id"]: row.get("name") for row in [*core.get("items", []), *data.get("items", [])] if "id" in row}
    result = []
    for row in data["lines"]:
        name = row.get("name") or meta.get(row.get("id"))
        price = row.get("primaryValue")
        if not isinstance(name, str) or not name or not positive(price):
            continue
        if category in UNIQUES and not positive(row.get("listingCount")):
            continue
        result.append(dict(name=short(name), unit=unit, price=price, category=category,
                           base=short(row.get("baseType")), variant=short(row.get("variant")),
                           corrupted=row.get("corrupted"), listings=row.get("listingCount")))
    if category == "Currency":
        for key, rate in {**core.get("rates", {}), unit: 1}.items():
            name = short(meta.get(key))
            if name and positive(rate) and not any(q["name"] == name for q in result):
                result.append(dict(name=name, unit=unit, price=1 / rate, category=category,
                                   base=None, variant=None, corrupted=None, listings=None))
    return result
