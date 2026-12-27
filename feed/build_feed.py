"""Makes the static price feed described in FORMAT.md from poe.ninja's documented Path of Exile 2 economy lists.

  python build_feed.py --contact https://PROJECT-ADDRESS --out FOLDER [--state FILE] [--leagues N] [--max-requests N]

One round: the league list, then every list of the first N leagues, one request at a time. Exit code 0: FOLDER holds a whole set that may be
published. 1: nothing new came, the folder is as before. 2: wrong use. Only what https://poe.ninja/docs/api documents is asked for.
Run one at a time per folder.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from email.utils import parsedate_to_datetime
from http.client import HTTPException, IncompleteRead
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

FORMAT = 1
API = "https://poe.ninja/poe2/api/economy/"
AGENT = "PoE2-Gear-Feed/1.0 (+{contact}; price feed)"
NOTICE = "This product isn't affiliated with or endorsed by Grinding Gear Games in any way."
EXCHANGE = ["Currency", "Runes", "Essences", "SoulCores", "Abyss", "Ritual", "Expedition", "Delirium", "Breach", "Verisium", "Forgemarks", "Fragments", "Idols",
            "UncutGems", "LineageSupportGems"]
UNIQUES = ["UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueFlasks", "UniqueCharms", "UniqueJewels", "UniqueSanctumRelics", "UniqueTablets"]
TYPES = EXCHANGE + UNIQUES
PATH = re.compile(r"[a-z0-9-]+/[A-Za-z]+-[0-9a-f]{16}\.json")
HOUR, DAY = 3600, 86400
GAP = 2                          # seconds between two requests
REST = 300                       # seconds between two rounds at least; longer when the site's cache header says so
LIMIT = 8_000_000                # bytes of one answer
PATIENCE = 60                    # seconds for one whole answer
GIVE_UP = 5                      # bad answers in a row


# ---------------------------------------------------------------- one request
class Stay(HTTPRedirectHandler):
    """A list that moved is a bad answer, so nothing but the documented address is ever asked."""
    def redirect_request(self, *_):
        return None


def body(answer):
    data, until = b"", time.monotonic() + PATIENCE
    while len(data) <= LIMIT and (block := answer.read1(65536)):
        data += block
        if time.monotonic() > until:
            raise TimeoutError("too slow")
    if len(data) > LIMIT:
        raise ValueError("too large")
    if answer.length:                                              # read1() does not mind an early end
        raise IncompleteRead(data)
    return data


def send(url, headers):
    """(status, headers, bytes or a body error). Keep the headers even when the body is bad."""
    try:
        with build_opener(Stay).open(Request(url, headers=headers), timeout=20) as answer:
            try:
                data = body(answer)
            except (OSError, HTTPException, ValueError) as exc:
                data = exc
            return answer.status, answer.headers, data
    except HTTPError as exc:
        exc.close()
        return exc.code, exc.headers, b""


class Stopped(Exception):
    """No more requests in this round."""


class Site:
    def __init__(self, contact, send, sleep, clock, limit):
        self.agent, self.send, self.sleep, self.clock, self.limit = AGENT.format(contact=contact), send, sleep, clock, limit
        self.asked = self.bad = self.not_before = 0
        self.stopped = None

    def pause(self, headers):
        """Seconds the site wants us to wait, or None."""
        value = headers.get("Retry-After")
        if value is None:
            return HOUR if "0" in (headers.get("RateLimit-Remaining"), headers.get("X-RateLimit-Remaining")) else None
        try:
            seconds = int(value)
        except ValueError:
            try:
                seconds = int(parsedate_to_datetime(value).timestamp() - self.clock())
            except (ValueError, TypeError, OverflowError):
                seconds = 0
        return max(HOUR, seconds)

    def ask(self, path, etag, check):
        """(checked data or None when it did not change, ETag). ValueError for one bad answer, Stopped when the round is over."""
        if not self.stopped and self.asked >= self.limit:
            self.stopped = f"the limit of {self.limit} requests is reached"
        if not self.stopped and self.bad >= GIVE_UP:
            self.stopped = f"{GIVE_UP} bad answers in a row"
        if self.stopped:
            raise Stopped(self.stopped)
        if self.asked:
            self.sleep(GAP)
        self.asked += 1
        headers = {"User-Agent": self.agent, "Accept": "application/json"} | ({"If-None-Match": etag} if etag else {})
        self.bad += 1                                              # until proven good
        try:
            status, got, data = self.send(API + path, headers)
            wait = self.pause(got)
            if wait or status in (403, 429, 503):
                self.stopped = f"the site asks for a pause (HTTP {status})"
                self.not_before = self.clock() + (wait or HOUR)
            age = re.search(r"\bmax-age=(\d{1,9})\b", got.get("Cache-Control") or "")
            self.not_before = max(self.not_before, self.clock() + max(REST, min(DAY, int(age[1])) if age else 0))
            if isinstance(data, Exception):
                raise data
        except OSError as exc:
            self.not_before = max(self.not_before, self.clock() + REST)
            self.stopped = self.stopped or f"no connection ({type(exc).__name__})"
            raise Stopped(self.stopped) from None
        except HTTPException:
            raise ValueError("cut answer") from None
        if status == 304 and etag:
            self.bad = 0
            return None, etag
        if status != 200:
            raise ValueError(f"HTTP {status}")
        try:
            found = check(json.loads(data))
        except RecursionError:
            raise ValueError("too deep") from None
        self.bad = 0
        return found, got.get("ETag")


# ---------------------------------------------------------------- checking and trimming an answer
def text(value):
    if not isinstance(value, str) or len(value) > 300:
        raise ValueError("a text is wrong")
    return value


def number(value):
    if type(value) not in (int, float) or not abs(value) < 1e15:   # also refuses NaN
        raise ValueError("a number is wrong")
    return value


def truth(value):
    if type(value) is not bool:
        raise ValueError("a yes or no is wrong")
    return value


def key(value):
    return value if type(value) is int and abs(value) < 1e15 else text(value)


def trend(value):
    return fields(value, {"totalChange": number, "data": lambda days: [None if x is None else number(x) for x in listed(days)]})


def listed(value):
    if not isinstance(value, list) or len(value) > 50_000:
        raise ValueError("a list is wrong")
    return value


def fields(value, wanted):
    """Only the wanted fields, each checked. What is missing or null is left out."""
    if not isinstance(value, dict):
        raise ValueError("an entry is wrong")
    return {name: check(value[name]) for name, check in wanted.items() if value.get(name) is not None}


NAMES = {"id": key, "name": text}
LINE = {"id": key, "name": text, "baseType": text, "variant": text, "corrupted": truth, "primaryValue": number, "volumePrimaryValue": number,
        "listingCount": number, "sparkline": trend, "sparkLine": trend}


def names(rows):
    return [fields(row, NAMES) for row in listed(rows)]


def rates(value):
    if not isinstance(value, dict):
        raise ValueError("the rates are wrong")
    return fields(value, dict.fromkeys(value, number))


def overview(data):
    core = fields(data, {"core": lambda x: fields(x, {"primary": text, "rates": rates, "items": names})}).get("core", {})
    if not core.get("primary") or "lines" not in data:
        raise ValueError("this is no price list")
    return {"core": {"primary": core["primary"], "rates": core.get("rates", {}), "items": core.get("items", [])},
            "items": names(data.get("items") or []), "lines": [fields(row, LINE) for row in listed(data["lines"])]}


def positive(value):
    """The app's price and rate bounds (app/pob/economy.py)."""
    return type(value) in (int, float) and 1e-9 < value < 1e12


def priced(data):
    """Does this list hold a price that the app can show?"""
    core = data["core"]
    known = {row["id"]: row.get("name") for row in [*core["items"], *data["items"]] if "id" in row}
    return positive((core["rates"] | {core["primary"]: 1}).get("divine")) and any(
        positive(row.get("primaryValue")) and (row.get("name") or known.get(row.get("id"))) for row in data["lines"])


def league_list(data):
    found = [fields(row, {"id": text, "name": text}) for row in listed(data)]
    if not found or any(not x.get("id") or not x.get("name") for x in found) or len({x["id"] for x in found}) < len(found):
        raise ValueError("this is no list of leagues")
    return found


# ---------------------------------------------------------------- the folder
def dump(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def put(path, data):
    """Whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    os.replace(part, path)


def load(path):
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def whole(out, entry):
    """Is the file of this index entry there and undamaged?"""
    try:
        if not PATH.fullmatch(entry["path"]) or type(entry["checked"]) is not int:
            return False
        data = (out / entry["path"]).read_bytes()
        return (len(data), digest(data)) == (entry["size"], entry["sha256"])
    except (OSError, KeyError, TypeError):
        return False


def former(out):
    """(leagues, when they were checked, {league id: {type: entry}}) of the last index, without anything damaged."""
    index = load(out / "index.json")
    try:
        if index["format"] != FORMAT or type(index["leagues_checked"]) is not int:
            raise ValueError
        leagues = league_list(index["leagues"])
        return leagues, index["leagues_checked"], {x["id"]: {k: e for k, e in x["files"].items() if k in TYPES and whole(out, e)} for x in index["leagues"]}
    except (KeyError, ValueError, TypeError, AttributeError):
        return None, 0, {}


def tidy(out, keep):
    """Removes our own files that neither this index nor the last one names."""
    for path in out.glob("*/*.json*"):
        name = path.relative_to(out).as_posix().removesuffix(".part")
        if PATH.fullmatch(name) and (name not in keep or path.suffix == ".part"):
            path.unlink()
            if not any(path.parent.iterdir()):
                path.parent.rmdir()


# ---------------------------------------------------------------- one round
def build(out, state, contact, *, leagues=1, limit=100, send=send, sleep=time.sleep, clock=time.time):
    """True when `out` holds a whole set that may be published. `leagues` counts from the top of poe.ninja's list, 0 is all of them."""
    if not re.fullmatch(r"(https://|mailto:)[!-'*-~]{4,200}", contact):
        raise ValueError("the contact is an https:// or mailto: address")
    old_leagues, leagues_checked, old = former(out)
    notes = load(state)
    until = notes.get("not_before")
    if type(until) is int and clock() < until:
        print(f"Nothing asked: the next round may start in {until - int(clock())} seconds.")
        return any(len(files) == len(TYPES) for files in old.values())
    known = notes.get("etags") if notes.get("format") == FORMAT else None      # {path: [SHA-256 of our data, ETag]}
    etags = {path: x for path, x in known.items() if isinstance(x, list) and len(x) == 2} if isinstance(known, dict) else {}
    site, fresh, blobs, renewed = Site(contact, send, sleep, clock, limit), {}, {}, 0

    def etag(path, sha):
        """Only the ETag that belongs to exactly the data we still have."""
        of, tag = etags.get(path, (None, None))
        return tag if of == sha and isinstance(tag, str) else None

    try:
        found, tag = site.ask("leagues", etag("leagues", digest(dump(old_leagues))), league_list)
        found, leagues_checked = found or old_leagues, int(clock())
        fresh["leagues"] = [digest(dump(found)), tag]
    except (ValueError, Stopped) as exc:
        print(f"leagues: {exc}")
        found = old_leagues or []

    rows = []
    for place, league in enumerate(found):
        files, before = {}, old.get(league["id"], {})
        for kind in TYPES if not leagues or place < leagues else ():
            entry = before.get(kind)
            path = f"{'stash/current/item' if kind in UNIQUES else 'exchange/current'}/overview?" + urlencode({"league": league["id"], "type": kind})

            def check(data):
                data = overview(data)
                if not priced(data) and (kind == "Currency" or entry and priced(load(out / entry["path"]))):
                    raise ValueError("no price in a list that needs some")       # a list that was always empty may stay empty
                blob = dump(data)
                if len(blob) > LIMIT:
                    raise ValueError("the published list would be too large")
                return blob
            try:
                blob, tag = site.ask(path, etag(path, entry["sha256"]) if entry else None, check)
                if blob is not None:
                    folder = re.sub(r"[^a-z0-9]+", "-", league["name"].lower()).strip("-")[:60] or "league"
                    entry = {"path": f"{folder}/{kind}-{digest(blob)[:16]}.json", "size": len(blob), "sha256": digest(blob)}
                    blobs[entry["path"]] = blob
                entry = entry | {"checked": int(clock())}
                fresh[path] = [entry["sha256"], tag]
                renewed += 1
            except ValueError as exc:
                print(f"{league['name']}, {kind}: {exc}")
            except Stopped:
                pass
            if not entry:                                          # this league cannot become whole any more
                print(f"{league['name']}: no whole set, so it is left out")
                files = {}
                break
            files[kind] = entry
        rows.append(league | {"files": files})

    if site.stopped:
        print(f"Stopped early: {site.stopped}")
    good = bool(renewed) and any(row["files"] for row in rows)
    if good:
        for path, blob in blobs.items():
            put(out / path, blob)
        put(out / "index.json", dump({"format": FORMAT, "made": int(clock()), "source": "poe.ninja economy data", "source_url": "https://poe.ninja/docs/api",
                                      "notice": NOTICE, "leagues_checked": leagues_checked, "leagues": rows}))
        tidy(out, {e["path"] for files in (*old.values(), *(row["files"] for row in rows)) for e in files.values()})
        used = {e["sha256"] for row in rows for e in row["files"].values()}
        etags = {path: x for path, x in (etags | fresh).items() if path == "leagues" or x[0] in used}
    put(state, dump({"format": FORMAT, "not_before": int(site.not_before), "etags": etags}))
    size = sum(e["size"] for row in rows for e in row["files"].values())
    print(f"{site.asked} requests, {renewed} lists renewed. " + (f"The set has {sum(len(row['files']) for row in rows)} files, {size:,} bytes." if good else "Nothing is published."))
    return good


def main(argv=None):
    ask = argparse.ArgumentParser(description="Makes the static price feed. See FORMAT.md and HOSTING.md.")
    ask.add_argument("--contact", default=os.environ.get("FEED_CONTACT", ""), help="address of the project, sent to poe.ninja (or FEED_CONTACT)")
    ask.add_argument("--out", type=Path, required=True, help="folder to publish")
    ask.add_argument("--state", type=Path, help="ETags and waiting time, not for publishing (default: OUT.state.json beside the folder)")
    ask.add_argument("--leagues", type=int, default=1, help="how many leagues from the top of the list, 0 for all (default 1)")
    ask.add_argument("--max-requests", type=int, default=100)
    args = ask.parse_args(argv)
    out = args.out.resolve()
    try:
        return 0 if build(out, args.state or out.with_name(out.name + ".state.json"), args.contact, leagues=args.leagues, limit=args.max_requests) else 1
    except ValueError as exc:
        ask.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
