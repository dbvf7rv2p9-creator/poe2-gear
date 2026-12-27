"""One door to the websites this tool reads. The app and its helpers take turns here.

state/web.json remembers, for each site, when the next request may start and any pause the site asked for. Nothing skips a pause.
Whatever is not known counts as closed: a request without a noted answer (after a crash or a failed write), a damaged file, or a
file that is gone although web.seen says there was one. Each of those closes a site for PAUSE seconds.
"""
from contextlib import contextmanager
import json
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener
import winreg

import live
from economy import FEED, body, retry_after          # body: for craft.py, which reads its pages through here

# Seconds between two requests to a site. The app waits for the prices, so the gap of the price feed is one second.
# Everything else is fetched in the background and gets three.
OTHER = 3
GAP = {urlsplit(FEED).hostname: 1}
ONCE = {"poe2db.tw"}                               # here the same address is not asked for again within AGAIN seconds, even after an error
AGAIN = 600
PAUSE, LONGEST = 3600, 14 * 86400                  # when a site refuses without saying for how long, and the longest pause believed
IN_USE = 120                                       # a request without an answer after this time counts as unknown
FILES = {"github.com": ".githubusercontent.com"}   # where GitHub keeps the files of a release
_held = {}                                         # {web.json: {site: its pause}}, for when the file cannot be written


class Paused(OSError):
    """Nothing was sent. `until` says when to try again."""
    def __init__(self, until):
        super().__init__("Waiting before asking that site again")
        self.until = until


def load(path):
    """A file that is briefly locked must never look like an empty one."""
    for attempt in range(5):
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
            return found if isinstance(found, dict) else {}
        except (FileNotFoundError, ValueError, RecursionError):
            return {}
        except OSError:
            if attempt == 4:
                raise
            time.sleep(0.05)


# ---------------------------------------------------------------- time that does not follow the PC's clock
def uptime():
    """Seconds since Windows started: the same in every process, and setting the clock does not change it."""
    return time.perf_counter()


def boot():
    """Windows counts its starts here."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters") as key:
            return winreg.QueryValueEx(key, "BootId")[0]
    except OSError:
        return 0


BOOT = boot()


def settle(site):
    """The same entry with its times moved to what the clock says now, so that only time that really passed counts. Whatever is over is left out."""
    now, up = time.time(), uptime()
    passed = up - site.get("up", up)
    if passed < -1 or site.get("boot", BOOT) != BOOT:     # Windows was started since, and then only the clock can tell
        passed = max(now - site.get("at", now), up)
    moved = now - site.get("at", now) - passed
    out = {"at": now, "up": up, "boot": BOOT, "asked": {url: at + moved for url, at in site.get("asked", {}).items() if now - at - moved < AGAIN}}
    for key, latest in (("pause", LONGEST), ("next", 60)):
        if (until := min(site.get(key, 0) + moved, now + latest)) > now and key in site:
            out[key] = until
    if "sent" in site and now - (sent := min(site["sent"] + moved, now)) < PAUSE:
        out["sent"] = sent
    return out


# ---------------------------------------------------------------- what is remembered
def sound(sites):
    number = lambda value: type(value) in (int, float) and abs(value) < 1e12
    return all(isinstance(site, dict) and isinstance(site.get("asked", {}), dict) and ("up" in site) == ("at" in site)
               and all(map(number, [site.get(key, 0) for key in ("at", "up", "boot", "pause", "next", "sent")] + list(site.get("asked", {}).values())))
               for site in sites.values())


def known(path, seen):
    sites = load(path)
    if not sites or not sound(sites):
        # On a first start there is neither file. Otherwise there may have been a pause, for any site.
        sites = {"*": settle({"pause": time.time() + PAUSE})} if path.exists() or seen.exists() else {}
    return sites


def closed():
    """{site: until} for every site that is closed now, for showing. "*" is every site. Nothing is changed and nobody waits."""
    path, now, out = live.STATE / "web.json", time.time(), {}
    for sites in (known(path, live.STATE / "web.seen"), _held.get(path, {})):
        for host, site in sites.items():
            site = settle(site)
            sent = site.get("sent", now)           # an answer that takes this long may never come
            until = max(site.get("pause", 0), sent + PAUSE if now >= sent + IN_USE else sent + IN_USE if now >= sent + 30 else 0)
            if until > max(now, out.get(host, 0)):
                out[host] = until
    return {host: until for host, until in out.items() if host == "*" or until > out.get("*", 0) + 1}


@contextmanager
def change(host):
    """The entry of one site, saved afterwards. An OSError means that it was not saved."""
    path, seen = live.STATE / "web.json", live.STATE / "web.seen"
    with live.exclusive(path.with_suffix(".lock")):
        sites = known(path, seen)
        site = sites[host] = settle(sites.get(host, {}))
        for other in (sites.get("*"), _held.get(path, {}).get(host)):
            if other and (until := settle(other).get("pause", 0)) > site.get("pause", 0):
                site["pause"] = until
        yield site
        live.write(path, json.dumps(sites, indent=1))
        try:
            if not seen.exists():
                live.write(seen, "web.json exists. When it is missing or damaged, every site is left alone for an hour.\n")
        except OSError:
            pass                                   # web.json itself is saved, and the next change() tries again


def hold(host, seconds):
    """A pause is kept in memory first, and from there every change() of this process saves it."""
    held, new = _held.setdefault(live.STATE / "web.json", {}), settle({"pause": time.time() + seconds})
    if new["pause"] > settle(held.get(host, {})).get("pause", 0):
        held[host] = new


def book(host, url):
    """0 when the turn is ours, else the time the current one should be over. The mark `sent` stays until the answer is noted."""
    try:
        with change(host) as site:
            now, sent = time.time(), site.get("sent")
            closed = max(site.get("pause", 0), site["asked"].get(url, 0) + AGAIN if host in ONCE else 0, sent + PAUSE if sent and now >= sent + IN_USE else 0)
            until = sent + IN_USE if sent else site.get("next", 0)
            if closed <= now and until <= now:
                site["sent"] = now
                if host in ONCE:
                    site["asked"][url] = now
    except OSError:                                # without a mark nothing is sent
        raise Paused(time.time() + AGAIN) from None
    if closed > now:
        raise Paused(closed)
    return until if until > now else 0


def done(host, refused):
    """Notes the answer. If that fails, the mark of book() stays and keeps the site closed for other processes and after a restart."""
    for name, seconds in refused.items():
        hold(name, seconds)
    try:
        for name in refused.keys() - {host}:
            with change(name):
                pass
        with change(host) as site:
            site.pop("sent", None)
            site["next"] = time.time() + GAP.get(host, OTHER)
    except OSError:
        pass


def told(headers):
    """Seconds the site asked to wait. A date is compared with the site's own clock."""
    now = retry_after(headers.get("Date"), 0) if headers else 0
    return min(retry_after(headers.get("Retry-After"), now if now > 1e9 else time.time()), LONGEST) if headers else 0


@contextmanager
def turn(url, wait=30):
    """Hold this while a request is sent. Waits its turn for up to `wait` seconds, but never for a pause the site asked for."""
    host, stop, refused = urlsplit(url).hostname, time.monotonic() + wait, {}
    while until := book(host, url):
        if time.monotonic() >= stop:
            raise Paused(until)
        time.sleep(max(0.05, min(0.5, until - time.time())))
    try:
        yield
    except HTTPError as exc:
        seconds = told(exc.headers) or (PAUSE if exc.code in (403, 429, 503) else 0)
        exc.until = time.time() + seconds if seconds else 0
        if seconds:
            refused = dict.fromkeys({host, urlsplit(exc.url or url).hostname or host}, seconds)
        raise
    finally:
        done(host, refused)


# ---------------------------------------------------------------- sending
class Careful(HTTPRedirectHandler):
    """A redirect stays on the site that was asked. Only a GitHub download may move to GitHub's own file hosts."""
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url, home = urlsplit(newurl), req.origin_req_host
        host = url.hostname or ""
        if url.scheme != "https" or url.netloc.lower() != host or not (host == home or (home in FILES and host.endswith(FILES[home]))):
            raise URLError("unexpected redirect")
        if told(headers):
            raise HTTPError(req.full_url, code, "asked to wait first", headers, fp)
        if host == home:                           # still in the turn of this request
            time.sleep(GAP.get(host, OTHER))
        else:
            with turn(newurl):
                pass                               # waits for that site as well; the request follows at once
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def send(request, timeout):
    """The only place that touches the network. Call it during a turn."""
    return build_opener(Careful).open(request, timeout=timeout)


def urlopen(request, timeout=20):
    with turn(request.full_url):
        return send(request, timeout)
