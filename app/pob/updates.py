"""The Path of Building engine: getting it the first time, noticing a new version, and keeping the PoE2DB pages fresh.

  updates.py auto [PAGE ...]   look for a new release (at most every 6 hours) and get modifier pages that are old or were missed
  updates.py probe FOLDER      exit code 0 when the engine in this folder can open a build

Nothing here downloads an engine by itself. fetch_engine() runs only after the player pressed a button. The first engine goes straight
into place. A newer one waits as `engine-new` until the next start, because an engine in use cannot be moved.
Until there is an engine, no request is sent at all. Every request goes through web.py. All text from the network is only data.
"""
from contextlib import contextmanager, suppress
import hashlib
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request
import xml.etree.ElementTree as ElementTree
import zipfile

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import craft
import economy
import live
import web

STORE = live.STATE / "updates.json"
LOCK = live.STATE / "updates.lock"
ZIP = live.STATE / "engine-download.zip"
ENGINE, PREVIOUS, NEW = live.ENGINE, live.DATA / "engine-previous", live.DATA / "engine-new"
REPO = "PathOfBuildingCommunity/PathOfBuilding-PoE2"
RELEASE = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = "PathOfBuildingCommunity-PoE2-Portable.zip"
HOUR = 3600
EVERY = 6 * HOUR                 # between two looks at the release page
LIMIT = 2_000_000                # an answer from the release page
ZIPPED, UNPACKED, FILES = 1_500_000_000, 5_000_000_000, 100_000

# Everything this file may say about a problem.
TEXT = {
    "offline": "GitHub could not be reached. Check your internet connection, then try again.",
    "answered": "GitHub answered with an error. Try again in a few minutes.",
    "strange": "GitHub sent something this app did not understand. Try again later.",
    "file": "A file could not be written. Check that the disk is not full, then try again.",
    "busy": "The app is working on something else. Try again in a minute.",
    "disk": "There is not enough free space. Path of Building needs about 3 GB while it is being set up.",
    "no asset": "The newest release has no download with a checksum yet. Try again in an hour.",
    "checksum": "The download did not match its published checksum, so it was thrown away. Try again.",
    "unsafe": "The download had unsafe or unexpected contents, so it was thrown away.",
    "version": "The download holds another version than its page says, so it was thrown away.",
    "download": "The download stopped before it was complete. Try again.",
    "test": "The downloaded Path of Building did not start on this PC, so it is not used.",
    "stopped": "Stopped. Nothing was changed.",
}


class Stop(RuntimeError):
    """A reason from TEXT."""
    def __init__(self, key):
        super().__init__(TEXT[key])
        self.key = key


# ---------------------------------------------------------------- what is remembered
def shaped(state):
    """The same dictionary with every part present and of the right type."""
    state = state if isinstance(state, dict) else {}
    for name in ("league", "check", "engine", "pages"):
        if not isinstance(state.get(name), dict):
            state[name] = {}
    return state


def load():
    return shaped(web.load(STORE))


@contextmanager
def change():
    with live.exclusive(STORE.with_suffix(".write")):
        state = load()
        yield state
        live.write(STORE, json.dumps(state, indent=1))


@contextmanager
def alone():
    """One process checks or installs at a time. Others step aside instead of waiting."""
    import msvcrt
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a+b") as file:
        try:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Stop("busy") from None
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


WRONG = (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError, RecursionError)      # whatever a source can cause


def get(url, timeout=20):
    """Only during a web.turn()."""
    return web.send(Request(url, headers={"User-Agent": economy.AGENT}), timeout)


def ask(url):
    with web.turn(url), get(url) as reply:
        data = economy.body(reply, LIMIT)
    if len(data) > LIMIT:
        raise ValueError("too long")
    return json.loads(data)


def read_release():
    raw = ask(RELEASE)
    tag = re.fullmatch(r"v?(\d{1,4}\.\d{1,4}\.\d{1,4})", raw["tag_name"])
    if not tag or raw.get("draft") or raw.get("prerelease"):
        raise ValueError("not a release")
    asset = next((a for a in raw["assets"] if a.get("name") == ASSET), {})
    digest = re.fullmatch(r"sha256:([0-9a-f]{64})", str(asset.get("digest")))
    url = f"https://github.com/{REPO}/releases/download/{raw['tag_name']}/{ASSET}"
    usable = digest and type(asset.get("size")) is int and 0 < asset["size"] <= ZIPPED and asset.get("browser_download_url") == url
    return {"version": tag[1], "asset": {"url": url, "size": asset["size"], "sha256": digest[1]} if usable else None}


def numbers(version):
    return tuple(int(n) for n in re.findall(r"\d+", version or ""))


def check():
    """Looks at the release page when that is due."""
    with change() as state:                        # booked before asking, so a crash cannot cause a flood
        entry, now = state["check"], time.time()
        if now < entry.get("next", 0) or not live.engine_ready():
            return
        entry["next"] = now + EVERY * random.uniform(1, 1.25)
    try:
        latest = read_release()
    except web.Paused as exc:                      # nothing was sent, so nothing failed
        with change() as state:
            state["check"]["next"] = exc.until
        return
    except WRONG as exc:
        with change() as state:
            entry = state["check"]
            entry["failures"] = min(entry.get("failures", 0) + 1, 4)
            entry["next"] = max(now + EVERY * 2 ** (entry["failures"] - 1), getattr(exc, "until", 0))
        return
    with change() as state:
        state["check"]["failures"] = 0
        state["engine"]["latest"] = latest | {"at": time.time()}


def league_changed():
    """A character in a league that was never seen here: PoE2DB pages from before now count as old. The first league is no change."""
    raw = live.read(live.current("character.json"))
    char = raw.get("character") if isinstance(raw, dict) else None
    league = char.get("league") if isinstance(char, dict) else None
    if not isinstance(league, str) or league in load()["league"].get("seen", []):
        return
    with change() as state:
        seen = state["league"].get("seen", [])
        if seen:
            state["pages_since"], state["pages"] = time.time(), {}
        state["league"]["seen"] = [*seen, league][-50:]


def due_pages():
    """Saved PoE2DB pages that are out of date, oldest first."""
    if not economy.PAGES:
        return []
    ages = {}
    for store in (live.STATE / "craft").glob("*.json"):
        page = live.read(store)
        if isinstance(page, dict) and isinstance(page.get("mods"), list) and type(page.get("checked")) in (int, float) and craft.out_of_date(page["checked"]):
            ages[store.stem] = page["checked"]
    return sorted(ages, key=ages.get)


def refresh_pages(missed=()):
    """Gets missed PoE2DB pages and replaces old ones, one by one, at the pace web.py allows. A pause or a lost connection ends the round."""
    with alone():
        entry = load()["pages"]
        if time.time() < entry.get("next", 0):
            return
        until = failures = 0
        for page in [*(name for name in missed if not (live.STATE / f"craft/{name}.json").exists()), *due_pages()]:
            try:
                craft.fetch_page(page)
            except web.Paused as exc:
                until = exc.until
                break
            except WRONG as exc:
                failures = min(entry.get("failures", 0) + 1, 5)
                if isinstance(exc, (OSError, HTTPException)) and not isinstance(exc, HTTPError):
                    break
                continue
            with change() as state:
                state["pages_saved"] = time.time()
        if until or failures or entry:
            with change() as state:
                state["pages"] = {"failures": failures, "next": max(until, time.time() + HOUR * 2 ** failures if failures else 0)}


# ---------------------------------------------------------------- the engine
def manifest_version(folder):
    try:
        found = ElementTree.parse(folder / "manifest.xml").getroot().findall("Version")
    except (OSError, ValueError, LookupError, ElementTree.ParseError):
        return None
    number = found[0].get("number", "") if len(found) == 1 else ""
    return number if re.fullmatch(r"\d+(\.\d+){1,3}", number, re.ASCII) else None


def engine_version():
    """From the engine's own manifest, so a copy replaced by hand is noticed too."""
    return manifest_version(ENGINE)


def stamp():
    """Changes when crafting answers kept in memory are no longer good: another engine or league, or old or new pages."""
    state = load()
    return json.dumps([engine_version(), state["league"].get("seen", [])[-1:], state.get("pages_since"), state.get("pages_saved")])


def move(source, target):
    """A scanner may hold a new folder for a moment."""
    for attempt in range(6):
        try:
            return os.rename(source, target)
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.4)


def clear(folder):
    """Only for folders this file made from a download."""
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def download(asset, job):
    """Into ZIP. A file that is already there and right is used again."""
    if ZIP.is_file() and ZIP.stat().st_size == asset["size"] and sha256(ZIP) == asset["sha256"]:
        return
    if shutil.disk_usage(ZIP.parent).free < asset["size"] * 5 + 500_000_000:
        raise Stop("disk")
    part, seen, size = ZIP.with_suffix(".part"), hashlib.sha256(), 0
    try:
        with web.turn(asset["url"]):
            reply = get(asset["url"], timeout=30)
        with reply, part.open("wb") as out:
            while block := reply.read1(1 << 18):
                job.go_on()
                size += len(block)
                if size > asset["size"]:
                    raise Stop("checksum")
                seen.update(block)
                out.write(block)
                job.done = size
        if size != asset["size"]:
            raise Stop("download")
        if seen.hexdigest() != asset["sha256"]:
            raise Stop("checksum")
        os.replace(part, ZIP)
    finally:
        part.unlink(missing_ok=True)


def safe(info):
    """A plain relative file or folder name that means the same thing on Windows as in the zip."""
    parts = info.filename.removesuffix("/").split("/")
    kind = stat.S_IFMT(info.external_attr >> 16)
    return (info.filename == info.orig_filename.replace("\\", "/") and len(info.filename) < 200 and not info.flag_bits & 1 and kind in (0, stat.S_IFREG, stat.S_IFDIR)
            and all(part and part == part.rstrip(". ") and not re.search(r'[\x00-\x1f<>:"|?*]', part)
                    and not re.fullmatch(r"(?i)(con|prn|aux|nul|conin\$|conout\$|(com|lpt)[\d\u00b9\u00b2\u00b3])\s*(\..*)?", part) for part in parts))


def unpack(path, job):
    """Everything is checked before the first file is written. NEW appears only when it is complete."""
    temp = NEW.with_name(NEW.name + ".part")
    clear(NEW)
    clear(temp)
    try:
        with zipfile.ZipFile(path) as pack:
            items = pack.infolist()
            names = {info.filename.rstrip("/").lower() for info in items}
            if len(items) > FILES or len(names) != len(items) or sum(info.file_size for info in items) > UNPACKED or not all(map(safe, items)):
                raise Stop("unsafe")
            temp.mkdir()
            for done, info in enumerate(items):
                job.go_on()
                pack.extract(info, temp)
                job.done, job.size = done, len(items)
        inside = list(temp.iterdir())
        root = inside[0] if len(inside) == 1 and inside[0].is_dir() else temp
        if not (root / "Launch.lua").is_file() or not (root / "lua51.dll").is_file():
            raise Stop("unsafe")
        (root / "first.run").unlink(missing_ok=True)      # with it, Path of Building would update itself at its first start
        move(root, NEW)
    except (zipfile.BadZipFile, NotImplementedError, EOFError, ValueError, RuntimeError) as exc:
        raise exc if isinstance(exc, Stop) else Stop("unsafe") from None
    finally:
        clear(temp)


BLANK = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2><Build level="1" targetVersion="0_1" className="Ranger" ascendClassName="None" mainSocketGroup="1" viewMode="IMPORT"/><Items activeItemSet="1"><ItemSet id="1"/></Items></PathOfBuilding2>
"""


def probe(folder):
    """Does this engine open an empty build and give its life? It gets a settings folder of its own."""
    import pob_engine
    build = live.STATE / "probe.xml"
    live.write(build, BLANK)
    result = pob_engine.Lua(engine=Path(folder), account=live.STATE / "probe-settings").call("summary", xml=str(build))
    life = result["stats"].get("Life")
    return result["level"] == 1 and type(life) in (int, float) and math.isfinite(life) and life > 0


def passes(folder):
    try:
        return subprocess.run([str(live.PYTHON), "-I", "-B", str(HERE / "updates.py"), "probe", str(folder)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=240, creationflags=live.QUIET, cwd=HERE).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class Job:
    """One download of the engine, in a thread of the app. It ends when the player stops it or the app closes."""
    def __init__(self):
        self.step, self.done, self.size, self.problem, self.halt, self.thread = None, 0, 0, None, threading.Event(), None

    @staticmethod
    def ready():
        """Called when the first engine is in place. The app sets this."""

    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    def go_on(self):
        if self.halt.is_set():
            raise Stop("stopped")

    def start(self):
        if not self.busy():
            self.__init__()
            self.step = "asking"
            self.thread = threading.Thread(target=self.run, daemon=True, name="engine")
            self.thread.start()

    def run(self):
        try:
            with alone():
                fetch_engine(self)
        except (web.Paused, HTTPError) as exc:
            until = getattr(exc, "until", 0)
            self.problem = f"GitHub asked for a pause. Try again after {time.strftime('%H:%M', time.localtime(until + 60))}." if until > time.time() else TEXT["answered"]
        except Stop as exc:
            self.problem = str(exc)
        except (HTTPException, OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            live.log("the engine download", exc)
            local = isinstance(exc, OSError) and getattr(exc, "winerror", None) and getattr(exc, "filename", None)      # a file of ours, not the connection
            self.problem = TEXT["file" if local or getattr(exc, "errno", None) == 28 else "download" if self.step == "loading" else "offline" if isinstance(exc, (OSError, HTTPException)) else "strange"]
        finally:
            self.step = None


JOB = Job()


def fetch_engine(job):
    known = load()["engine"].get("latest") or {}
    latest = known if known.get("asset") and time.time() - known.get("at", 0) < HOUR else read_release() | {"at": time.time()}
    with change() as state:
        state["engine"]["latest"] = latest
    if not latest["asset"]:
        raise Stop("no asset")
    job.go_on()
    job.step, job.size = "loading", latest["asset"]["size"]
    download(latest["asset"], job)
    job.step, job.done = "unpacking", 0
    try:
        unpack(ZIP, job)
        if numbers(manifest_version(NEW)) != numbers(latest["version"]):
            raise Stop("version")
        job.step = "testing"
        if not passes(NEW):
            raise Stop("test")
        job.go_on()
        if live.engine_ready():
            with change() as state:
                state["engine"]["ready"] = latest["version"]       # settle() puts it into place at the next start
        else:
            clear(ENGINE)
            move(NEW, ENGINE)
            job.ready()
    except BaseException as exc:
        clear(NEW)
        if isinstance(exc, Stop) and exc.key in ("unsafe", "version"):       # any other reason may pass, and then nothing is loaded twice
            ZIP.unlink(missing_ok=True)
        raise
    ZIP.unlink(missing_ok=True)


def settle():
    """At the start, before anything uses the engine: a new one that passed its test takes the place of the old one."""
    with alone():
        with suppress(OSError):
            ZIP.with_suffix(".part").unlink(missing_ok=True)       # the PC went off during a download
        if not ENGINE.exists() and PREVIOUS.exists():              # or between the two steps below
            move(PREVIOUS, ENGINE)
        version = load()["engine"].get("ready")
        if version and manifest_version(NEW) == version:
            clear(PREVIOUS)
            try:
                move(ENGINE, PREVIOUS)
                try:
                    move(NEW, ENGINE)
                except OSError:
                    move(PREVIOUS, ENGINE)
                    raise
            except OSError as exc:                                 # in use: the next start tries again
                live.log("the engine swap", exc)
                return
        with change() as state:
            state["engine"].pop("ready", None)
    threading.Thread(target=lambda: [clear(folder) for folder in (PREVIOUS, NEW, NEW.with_name(NEW.name + ".part"))], daemon=True).start()


def status():
    """For the page: is there an engine, what is being done, and is there a newer one. Small and never an exception."""
    try:
        engine, have = load()["engine"], engine_version()
        latest = engine.get("latest") if isinstance(engine.get("latest"), dict) else {}
        newer = latest.get("version") if have and latest.get("asset") and numbers(latest["version"]) > numbers(have) else None
        return {"ready": live.engine_ready(), "version": have, "newer": None if engine.get("ready") else newer, "newer_size": latest["asset"]["size"] if newer else None, "waits": engine.get("ready"),
                "step": JOB.step, "percent": min(100, 100 * JOB.done // JOB.size) if JOB.size else 0, "size": JOB.size if JOB.step == "loading" else None, "problem": JOB.problem}
    except (OSError, ValueError, KeyError, TypeError):
        return {"ready": live.engine_ready(), "version": None, "newer": None, "newer_size": None, "waits": None, "step": JOB.step, "percent": 0, "size": None, "problem": TEXT["file"]}


# ---------------------------------------------------------------- the background round
_seen = {"child": None, "looked": 0}


def tick(running, missed):
    """Called every few seconds by the app. Once a minute it starts at most one background child when there is something to do.
    `missed` is a set of page names that other modules needed."""
    child = _seen["child"]
    if child is not None and child.poll() is None or _seen["looked"] and time.monotonic() - _seen["looked"] < 60 or running or JOB.busy() or not live.engine_ready():
        return
    _seen["looked"] = time.monotonic()
    league_changed()
    state, now = load(), time.time()
    names = [name for name in sorted(missed) if re.fullmatch(r"[A-Za-z_]{3,40}", name) and not (live.STATE / f"craft/{name}.json").exists()] if economy.PAGES else []
    if now >= state["check"].get("next", 0) or now >= state["pages"].get("next", 0) and (names or due_pages()):
        _seen["child"] = subprocess.Popen([str(live.PYTHON), "-I", "-B", str(HERE / "updates.py"), "auto", *names], creationflags=live.QUIET, cwd=HERE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    if sys.argv[1:2] == ["probe"] and len(sys.argv) == 3:
        try:
            worked = probe(sys.argv[2])
        except Exception as exc:
            live.log("the engine test", exc)
            worked = False
        os._exit(0 if worked else 1)               # the engine's own clean-up is skipped, as in pob_engine.py
    if sys.argv[1:2] == ["auto"]:
        try:
            check()
            refresh_pages(sys.argv[2:])
        except Stop:
            pass                                   # another one runs
        except Exception as exc:
            live.log("the update check", exc)
            sys.exit(1)
