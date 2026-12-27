"""The player's Path of Exile 2 character as a dated snapshot of a build saved in Path of Building.

The character is imported in the ordinary Path of Building and saved there. This reads that one file whenever it was saved again, or takes a pasted code.
A snapshot is one folder in state/imports with a copy of the build and what the engine made of it. It says what the character was at that time.
Nothing here signs in, asks GGG for a character, or opens Path of Building's settings.
"""
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
from contextvars import ContextVar
import ctypes
import json
import msvcrt
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import traceback
from types import SimpleNamespace
import winreg
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from pob_engine import DATA, ENGINE

VERSION = "0.1.1"
STATE = DATA / "state"
STATUS = STATE / "status.json"
LOCK = STATE / "refresh.lock"
PYTHON = Path(sys.base_prefix) / "python.exe"
PROCESSES = 2                        # how many Path of Building runs craft.py starts side by side
SETTLE = 1                           # seconds a saved file must stay the same before it is read
MOST = 5_000_000                     # bytes of a build file
NOT_BUILDS = {"settings.xml", "poe_api_response.json", "launch.lua", "manifest.xml", "builds"}       # a folder with one of these is Path of Building's own
QUIET = subprocess.CREATE_NO_WINDOW | subprocess.IDLE_PRIORITY_CLASS


# Path of Building 0.28 gave the kinds of shield and the quarterstaff item types of their own. Slots, searches, pasted copies and crafting rules go by the older names.
def old_kind(kind, sub=None):
    if kind == "Quarterstaff":
        return "Staff", "Warstaff"
    return "Shield" if kind in ("Tower Shield", "Crest Shield", "Targe", "Buckler") else kind, sub


# ---------------------------------------------------------------- files
def load(path):
    """JSON from a file. One that is briefly locked is waited for, and never looks like an empty one."""
    for attempt in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except RecursionError:
            raise ValueError("nested too deeply") from None
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05)


def read(path, default=None):
    try:
        return load(path)
    except (OSError, ValueError):
        return {} if default is None else default


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")       # its own for everyone who writes at the same moment
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        for attempt in range(10):
            try:
                return os.replace(temp, path)
            except PermissionError:            # someone is reading the old file for a moment
                if attempt == 9:
                    raise
                time.sleep(0.05)
    finally:
        with suppress(OSError):
            temp.unlink(missing_ok=True)


_status = threading.RLock()


@contextmanager
def exclusive(path):
    """Waits its turn, in this process and across the app and its helpers."""
    with _status:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+b") as file:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


TYPES = {"import": str, "check": str, "build": dict, "tried": list, "tries": dict, "problem": str}


def stored():
    """The status. Damaged parts count as missing; a locked file is an error, so nothing is decided or overwritten without it.

    import, check: the snapshot, and the checksum of its character.json. build: the file he chose, and its league. tried: the version of it that
    was dealt with. tries: {version, count, next} while the engine does not answer for one. problem: why there is nothing newer."""
    try:
        status = load(STATUS)
    except (FileNotFoundError, ValueError):
        status = {}
    return {key: status[key] for key, kind in TYPES.items() if isinstance(status.get(key), kind)} if isinstance(status, dict) else {}


def update(**changes):
    with exclusive(STATUS.with_suffix(".lock")):
        status = stored() | changes
        write(STATUS, json.dumps(status, indent=2))
    return status


class Told(RuntimeError):
    """A message in our own words, safe to show and to keep."""


class Busy(Told):
    pass


class NotYet(Told):
    """Nothing is known to be wrong with the build, so it is tried again."""


class TooBig(Told):
    pass


class Damaged(Told):
    def __init__(self):
        super().__init__("Your saved build is damaged or not complete. Save it again in Path of Building.")


class NotStarted(NotYet):
    """The engine is missing or cannot start, for example halfway through an update."""
    def __init__(self, text="The engine could not start. Try again in a minute."):
        super().__init__(text)


class NoEngine(NotStarted):
    def __init__(self):
        super().__init__("Path of Building is not here yet. Home shows how to get it.")


class Stopped(NotYet):
    """The engine took too long or ended without an answer. That may be the PC, so it says nothing about the build."""
    def __init__(self):
        super().__init__("Path of Building took too long or stopped before it was done. Try again in a moment.")


AGAIN = (60, 300)                    # seconds until the second and the third try of one version of his file
LATER = "The engine could not start. Trying again later."
SLOWLY = "Path of Building took too long or stopped before it was done. It is tried again by itself in a few minutes."


SAY = [(re.compile(text), text) for text in ("PoB could not read this item", "PoB cannot search this slot", "skill not socketed", "unknown slot")]
NO_LIST = "Path of Building gave me no modifier to search for in this slot."
SAY.append((re.compile("found no mods to search for"), NO_LIST))          # 0.28.0 has no such weights for shields


def clean(problem):
    """One short line for people. Path of Building's own text could hold anything, so only what is in SAY is repeated."""
    if isinstance(problem, Told):
        return str(problem)
    for look, text in SAY:
        if look.search(str(problem)):
            return text
    return str(Stopped()) if isinstance(problem, subprocess.TimeoutExpired) else "That step did not work. Try again in a moment."


LOG_SIZE = 200_000                   # bytes of app-log.txt. One older file of that size stays beside it
SAME = 600                           # seconds until the same failure is written again: the page asks every few seconds
_writing, _said = threading.Lock(), {}


def log(part, problem):
    """One line in app-log.txt: time, part or call, kind of error, file and line. Never its text, which may hold names and paths of the player."""
    frames = traceback.extract_tb(problem.__traceback__)
    ours = [f for f in frames if Path(f.filename).is_relative_to(HERE)] or frames
    place = f"{Path(ours[-1].filename).name}:{ours[-1].lineno}" if ours else "-"
    what, path = f"{part} {type(problem).__name__} {place}", DATA / "app-log.txt"
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {what}\n".encode()
    with _writing, suppress(OSError):
        if time.monotonic() - _said.get(what, -SAME) < SAME:
            return
        _said[what] = time.monotonic()
        DATA.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size + len(line) > LOG_SIZE:
            os.replace(path, path.with_name("app-log.old.txt"))
        with path.open("ab") as file:
            file.write(line)


# ---- one place where PoB processes start: at most two at once, none for a request that is gone, none while the game runs
GAMES = {"pathofexile.exe", "pathofexile_x64.exe", "pathofexilesteam.exe", "pathofexile_x64steam.exe"}
SERVING = False                                 # the app sets this. Its helpers never wait for the game
WHILE_PLAYING = 1                               # runs at the same time while the game runs. 0 pauses them all until it ends
dropped = ContextVar("dropped", default=lambda: False)
_line, _busy, _closing = threading.Condition(), [0], threading.Event()


class Paused(NotYet):
    pass


class Dropped(NotYet):
    """The page went away or the app is closing, so nobody waits for this result."""


class _Process(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("usage", ctypes.c_uint32), ("pid", ctypes.c_uint32), ("heap", ctypes.c_size_t), ("module", ctypes.c_uint32), ("threads", ctypes.c_uint32),
                ("parent", ctypes.c_uint32), ("priority", ctypes.c_int32), ("flags", ctypes.c_uint32), ("name", ctypes.c_wchar * 260)]


def programs():
    """Names of everything that runs, from Windows itself, without starting a process."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snapshot, row = ctypes.c_void_p(kernel.CreateToolhelp32Snapshot(2, 0)), _Process(size=ctypes.sizeof(_Process))
    try:
        more = kernel.Process32FirstW(snapshot, ctypes.byref(row))
        while more:
            yield row.name.lower()
            more = kernel.Process32NextW(snapshot, ctypes.byref(row))
    finally:
        kernel.CloseHandle(snapshot)


def playing():
    return any(name in GAMES for name in programs())


def pause(command=None):
    """Refuses new work while the game runs, when WHILE_PLAYING is 0."""
    if not WHILE_PLAYING and SERVING and playing():
        raise Paused("The game is running, so calculations are paused")


def stop():
    """The app is closing: every PoB process it started ends now."""
    _closing.set()


def wanted():
    if _closing.is_set() or dropped.get()():
        raise Dropped("Your build is read again in a moment.")


def enter(command):
    """One place in the line, or False after a short wait."""
    with _line:
        if _busy[0] < (WHILE_PLAYING if SERVING and playing() else PROCESSES):
            _busy[0] += 1
            return True
        _line.wait(0.25)
        return False


def leave():
    with _line:
        _busy[0] -= 1
        _line.notify()


@contextmanager
def place(command):
    """One place in the line, for an engine that is already open."""
    while not enter(command):
        wanted()
    try:
        wanted()
        yield
    finally:
        leave()


def attempt(command, raw, timeout, program=None):
    """One PoB process. None when the game started meanwhile: that work is thrown away and done again later."""
    while not enter(command):
        wanted()
    child = None
    try:
        wanted()
        child = subprocess.Popen([str(PYTHON), "-I", *(program or (str(HERE / "pob_engine.py"), command, "-"))], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=QUIET, cwd=HERE)
        end, looked = time.monotonic() + timeout, time.monotonic()
        while True:
            try:
                return SimpleNamespace(stdout=child.communicate(raw, timeout=0.25)[0], returncode=child.returncode)
            except subprocess.TimeoutExpired:
                raw = None
                wanted()
                if time.monotonic() > end:
                    raise subprocess.TimeoutExpired(command, timeout) from None
                if SERVING and time.monotonic() - looked > 1:
                    looked = time.monotonic()
                    if playing() and _busy[0] > WHILE_PLAYING:
                        return None
    finally:
        if child and child.poll() is None:
            child.kill()
            child.communicate()
        leave()


def patient(command, raw, timeout, program=None):
    """One finished run. One that made room for the game is done again."""
    while (done := attempt(command, raw, timeout, program)) is None:
        wanted()
    return done


@lru_cache(4)
def listed(manifest, changed):
    """The files that Path of Building's own list names. The ones only its window needs (part "runtime") lie elsewhere and don't count."""
    files = re.findall(r"<File\b([^>]*)/>", Path(manifest).read_text(encoding="utf-8", errors="replace"))
    return tuple(name[1] for file in files if re.search(r'\bpart="(?:program|tree)"', file) and (name := re.search(r'\bname="([^"]+)"', file)))


@lru_cache(4)
def zeroed(root, files):
    """Does one of these start with a zero byte? No text file does. When the power fails, files can keep their size but hold only zeros. The times are part of the question, so files are read again only after a change."""
    for name, _ in files:
        with Path(root, name).open("rb") as file:
            if file.read(1) in (b"", b"\0"):
                return True
    return False


def engine_ready():
    """Is there a whole engine? updates.py moves it into place in one step, but a cleaner or a virus scanner can take files out later."""
    manifest = ENGINE / "manifest.xml"
    try:
        with manifest.open("rb") as file:
            if file.read(1) in (b"", b"\0"):                    # before its list is read, so that an empty list is never remembered
                return False
        found = {name: (ENGINE / name).stat() for name in ("manifest.xml", "Launch.lua", *listed(str(manifest), manifest.stat().st_mtime_ns))}
        if not all(file.st_size for file in found.values()):
            return False
        if zeroed(str(ENGINE), tuple((name, file.st_mtime_ns) for name, file in found.items() if name.endswith((".lua", ".xml", ".json")))):
            return False
    except OSError:
        return False
    return all((ENGINE / name).exists() for name in ("manifest.xml", "Launch.lua", "lua51.dll", "Classes", "Modules", "Data/Bases", "Data/Gems.lua"))       # a half deleted one is offered again


def engine(command, timeout=90, **args):
    if not engine_ready():
        raise NoEngine
    pause(command)
    try:
        done = patient(command, json.dumps(args).encode("utf-8"), timeout)
        reply = json.loads(done.stdout)
        if not isinstance(reply, dict) or reply.get("ok") and reply.get("result") is None:
            raise ValueError("no answer")
    except OSError as problem:
        log("engine " + command, problem)
        raise NotStarted from None
    except (subprocess.TimeoutExpired, ValueError) as problem:
        log("engine " + command, problem)
        raise Stopped from None
    if reply.get("started") is False:
        raise NotStarted
    if not reply.get("ok"):
        raise Told(clean(reply.get("error")))
    if command == "parts":
        for item in reply["result"]["items"] or []:
            item["kind"], sub = old_kind(item.get("kind"), item.get("sub"))
            if sub:
                item["sub"] = sub
    return reply["result"]


# ---------------------------------------------------------------- his saved builds
def documents():
    """The Documents folder of this Windows user, wherever Windows has put it."""
    with suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
        return Path(os.path.expandvars(winreg.QueryValueEx(key, "Personal")[0]))
    return Path.home() / "Documents"


def places():
    """Where Path of Building keeps the builds of this Windows user: in Documents, or beside the program when it is the portable one."""
    return [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Path of Building (PoE2)/Builds", documents() / "Path of Building (PoE2)/Builds"]


def private(folder):
    """True for Path of Building's own folder. Its settings hold his sign-in, so only the names of what is in a folder are looked at."""
    return not NOT_BUILDS.isdisjoint(name.casefold() for name in os.listdir(folder))


def home(folder=None):
    """The real path of the folder the player chose, else of the usual one: the first with a build in it, else the first that is there."""
    found = []
    for path in [Path(folder.strip().strip('"'))] if folder else places():
        if path.drive[1:] != ":":
            if not folder:
                continue
            raise Told("Choose a folder on this PC, for example C:\\Builds.")
        with suppress(OSError, ValueError):
            real = path.resolve(strict=True)
            if private(real):
                if not folder:
                    continue
                raise Told("That is Path of Building's own folder. Choose the Builds folder inside it.")
            found.append(real)
    if folder and not found:
        raise Told("That folder is not there, or it cannot be opened.")
    if not found:
        raise Told("I can't find saved builds yet. Save your build once in Path of Building, then look again. Or paste a code.")
    return next((real for real in found if next(real.rglob("*.xml"), None)), found[0])


def inside(root, file):
    """(real path, [time saved, size]) of a build. The one way to a file of his: an .xml really in that folder, whatever links there are."""
    real = (root / file).resolve(strict=True)
    info = real.stat()
    if real.suffix.lower() != ".xml" or not real.is_relative_to(root) or not stat.S_ISREG(info.st_mode) or info.st_nlink > 1 or private(real.parent):
        raise Told("That is not a build in your Builds folder.")
    if info.st_size >= MOST:
        raise TooBig("That build file is too big. It must be smaller than 5 MB.")
    return real, [info.st_mtime_ns, info.st_size]


def builds(folder=None):
    """{folder, builds, too_big}: what he saved there, the newest first, and the names of files that are too big to read."""
    root, rows, big = home(folder), [], []
    for place, below, files in os.walk(root):
        below[:] = [name for name in below if not os.path.isjunction(os.path.join(place, name))]
        for name in files if not private(place) else ():
            file = Path(place, name).relative_to(root).as_posix()
            try:
                rows.append((inside(root, file)[1][0], file))
            except TooBig:
                big.append(file)
            except (OSError, Told):
                pass
        if len(rows) > 500:
            break
    return {"folder": str(root), "too_big": sorted(big), "builds": [{"file": file, "name": Path(file).stem, "saved": when(at / 1e9), "age_text": moment(at / 1e9)} for at, file in sorted(rows, reverse=True)]}


def made():
    """Which engine reads the builds. A new one reads his build again."""
    if not engine_ready():
        raise NoEngine
    return [path.stat().st_mtime_ns for path in (ENGINE / "manifest.xml", HERE / "host.lua")]


def look(build):
    """(real path, version) of his build as it is now, or why it cannot be read."""
    try:
        path, version = inside(home(build["folder"]), build["file"])
        return path, version + made()
    except FileNotFoundError:
        raise NotYet("Your build file is gone. Save it again in Path of Building, or choose another build.") from None
    except OSError:
        raise NotYet("Your build file cannot be read right now. Trying again.") from None


DEEP = 30         # real builds have about five levels; a million of them stop the engine


def whole(data):
    """The build as XML, or an error when it is cut off, nested too deep or something else."""
    with suppress(ElementTree.ParseError, ValueError, LookupError):
        text = data.decode("utf-8-sig")                          # Path of Building writes UTF-8. In another encoding a DOCTYPE could hide
        tree = ElementTree.fromstring(text) if "<!DOCTYPE" not in text and "\0" not in text else None
        if tree is not None and tree.tag == "PathOfBuilding2" and tree.find("Build") is not None:
            level = [tree]
            for _ in range(DEEP):
                level = [part for above in level for part in above]
                if not level:
                    return tree
    raise Damaged


SETS = {"Items": ("activeItemSet", "ItemSet"), "Skills": ("activeSkillSet", "SkillSet"), "Tree": ("activeSpec", "Spec")}


def sets(tree, name):
    """({id: set}, the id of the active one, how many there are) in this part of the build. The trees have no ids, they are counted."""
    group, (chosen, part) = tree.find(name), SETS[name]
    rows = [] if group is None else group.findall(part)
    return {row.get("id") or str(n): row for n, row in enumerate(rows, 1)}, None if group is None else group.get(chosen), len(rows)


def sound(data):
    """The build, when what names other parts of it can be right. Path of Building puts a default in place of anything else, without a word."""
    tree = whole(data)
    if any(len(row.get("name") or "") > 80 for row in tree.iter("Slot")):
        raise Damaged
    known = {"0"} | {item.get("id") for item in tree.iterfind("Items/Item")}
    if not re.fullmatch("[1-9][0-9]?|100", tree.find("Build").get("level") or "") or any(row.get("itemId", "0") not in known for row in tree.iter()):
        raise Damaged
    for name in SETS:
        found, chosen, count = sets(tree, name)
        if chosen not in found and (chosen is not None or count != 1) or len(found) != count:
            raise Damaged
    return tree


def unread(tree, me):
    """[{slot, name}] of what is in the file but not in the engine's answer. It leaves these out without a word, so their slot must not look empty."""
    def active(name):
        found, chosen, _ = sets(tree, name)
        first = next(iter(found.values()), tree.find(name))
        return found.get(chosen, () if first is None else first)

    def title(lines, other):
        return ("".join(c for c in ", ".join(line.strip() for line in lines if line.strip()) if c.isprintable()) or other)[:80]
    worn, texts = {item["slot"] for item in me["gear"]}, {}
    for item in tree.iterfind("Items/Item"):
        name, base = ((item.text or "").strip().splitlines()[1:3] + ["", ""])[:2]
        texts[item.get("id")] = title([name, base if ":" not in base else ""], "an item")       # without a base, a line like "Item Level: 70" follows
    slots = [(row.get("name"), row.get("itemId")) for row in active("Items") if row.tag == "Slot"]
    slots += [("Jewel " + str(row.get("nodeId")), row.get("itemId")) for part in active("Tree") if part.tag == "Sockets" for row in part.iterfind("Socket")]
    out = [{"slot": slot, "name": texts[item]} for slot, item in slots if item in texts and slot not in worn]
    # A gem is read when the engine knows it: by its id, else by its name. Without an id it goes by the skill.
    read = [gem for group in me["skills"] for gem in group["gems"] if gem.get("id") or gem.get("skill")]
    known = {gem.get(key) for gem in read for key in ("id", "spec", "name")} - {None, ""}
    skills = {gem.get("skill") for gem in read} - {None}
    for group in active("Skills"):
        if group.get("removed") != "true":         # kept by Path of Building for when an item grants it again
            for gem in group.findall("Gem")[1 if group.get("source") else 0:]:        # the first one is what the tree, an item or the weapon grants
                name, by = gem.get("nameSpec"), gem.get("gemId")
                if (by or name or gem.get("skillId")) and by not in known and name not in known and (by or gem.get("skillId") not in skills):
                    out.append({"slot": None, "name": title([name or ""], "a gem")})
    return out


# ---------------------------------------------------------------- the snapshot
def digest(data):
    return hashlib.sha256(data).hexdigest()


def current(name, status=None):
    """Where the snapshot named by the status keeps this file. There is no other place, so without a valid status it does not exist."""
    folder = (stored() if status is None else status).get("import", "")
    return STATE / "imports" / (folder if re.fullmatch(r"[0-9a-f-]{8,40}", folder) else "none") / name


def snapshot(status=None):
    """The one thing everything reads: his build (`path`) and what the engine said about it (`char`). None unless both are exactly as they were made."""
    status = stored() if status is None else status
    path = current("character.json", status)
    try:
        text, build = path.read_bytes(), path.with_name("Current build.xml")
        if digest(text) != status.get("check") or not path.parent.name.startswith(digest(build.read_bytes())[:24]):
            return None
        raw = json.loads(text)
    except OSError:
        return None
    char = raw["character"]
    return SimpleNamespace(id=path.parent.name, taken=raw["taken"], char=char, path=build, **{key: char[key] for key in ("name", "level", "class", "league")})


def __getattr__(name):
    """live.CHARACTER, for rates.py and gems.py: the file with the snapshot's own data. It names a file that is not there while there never
    was a snapshot, and one without a character when the snapshot cannot be read, so that nobody guesses a league then."""
    if name != "CHARACTER":
        raise AttributeError(name)
    try:
        snap = snapshot()
        return snap.path.with_name("character.json") if snap else STATUS if stored().get("import") else STATE / "imports/none"
    except OSError:
        return STATUS


def moment(seconds):
    """'today 21:40', 'yesterday 21:40' or 'December 18, 21:40'."""
    then, days = datetime.fromtimestamp(seconds), (datetime.now().date() - datetime.fromtimestamp(seconds).date()).days
    return {0: "today", 1: "yesterday"}.get(days, f"{then:%B} {then.day},") + f" {then:%H:%M}"


def card(snap):
    """How a snapshot is named wherever it is used."""
    return snap and {"id": snap.id, "name": snap.name, "level": snap.level, "class": vars(snap)["class"], "league": snap.league, "league_suggested": snap.char["league_suggested"],
                     "taken": when(snap.taken), "age_text": ("pasted " if snap.char.get("pasted") else "saved in Path of Building ") + moment(snap.taken), "source": "code" if snap.char.get("pasted") else "file", "league_assumed": snap.league is None, "unread": snap.char["unread"]}


def history(build, mark):
    """Whose earlier levels belong together: one chosen file, imported from one character. None when neither is known."""
    file = [str(build.get(key) or "").casefold() for key in ("folder", "file")]
    return digest(json.dumps([*file, mark]).encode())[:16] if any(file) or mark else None


UNREADABLE = "Path of Building could not open your saved build."


def keep(data, name, league, taken, me=None, **notes):
    """Makes the snapshot of one build. It is complete, and the engine has read it, before anything points to it."""
    tree, status = sound(data), stored()
    key = digest(data)[:24] + "-" + digest(json.dumps([name, league, taken, made(), notes.get("build")]).encode())[:8]
    if new := key != status.get("import") or not snapshot(status):
        place = STATE / "imports" / key
        shutil.rmtree(place, ignore_errors=True)
        place.mkdir(parents=True)
        try:
            (place / "Current build.xml").write_bytes(data)
            me = me or engine("summary", timeout=120, xml=str(place / "Current build.xml"))
            base, come = me.get("base_class") or me["class"], tree.find("Import")
            come = {} if come is None else come
            if base != tree.find("Build").get("className"):
                raise Damaged
            char = me | {"name": name, "own_name": name if come.get("lastCharacterHash") == marked(name) else None, "class": me.get("ascendancy") or base, "base_class": base, "league": league, "league_suggested": come.get("lastLeague") or (last.league if (last := snapshot(status)) else None), "import_mark": come.get("lastCharacterHash"),
                         "history": history(notes.get("build") or {}, come.get("lastCharacterHash")), "level": int(me["level"]), "unread": unread(tree, me)}
            text = json.dumps({"taken": taken, "character": char}, ensure_ascii=False)
            write(place / "character.json", text)
        except (NotYet, Damaged):
            raise
        except subprocess.TimeoutExpired:
            raise Stopped from None
        except (RuntimeError, ValueError, KeyError, TypeError, AttributeError):
            raise Told(UNREADABLE) from None
        finally:
            if not (place / "character.json").exists():        # nothing of a refused build stays here
                shutil.rmtree(place, ignore_errors=True)
        notes |= {"import": key, "check": digest(text.encode())}
    update(**({"problem": None, "tries": None} | notes))      # the switch
    if new:
        with suppress(OSError):                # what follows is not part of the snapshot
            if char["history"]:
                write(STATE / "levels" / f"{char['history']}-{char['level']}.xml", data.decode("utf-8", "replace"))
            for past in (STATE / "imports").iterdir():
                if past.name not in (key, status.get("import")):
                    shutil.rmtree(past, ignore_errors=True)


def choose(file, folder=None):
    """'My character' is this saved build from now on."""
    with Lock():
        found = builds(folder)
        if file not in [row["file"] for row in found["builds"]]:
            with suppress(OSError, ValueError, TypeError):
                inside(Path(found["folder"]), file)            # says why
            raise Told("That build is not in this folder.")
        build, old = {"folder": found["folder"], "file": file}, stored().get("build", {})
        same = {key: old.get(key) for key in build} == build
        try:
            take(build | {"league": old.get("league") if same else None})
        except NoEngine:
            raise
        except (NotStarted, Stopped) as exc:                       # nobody tries this by itself, so he has to
            why = "The engine could not start." if isinstance(exc, NotStarted) else "Path of Building took too long or stopped before it was done."
            raise Told(why + " Nothing was changed. Choose your build again in a minute.") from None


def set_league(name):
    """The league belongs to the snapshot, so another one makes another snapshot of the same build."""
    with Lock():
        status = stored()
        snap = snapshot(status)
        if not snap:
            raise Told("Choose your build first.")
        keep(snap.path.read_bytes(), snap.name, name, snap.taken, me=snap.char, build=status.get("build", {}) | {"league": name}, problem=status.get("problem"))


def take(build):
    """One complete version of his file as the snapshot."""
    path, version = look(build)
    time.sleep(SETTLE)
    try:
        data = path.read_bytes()
    except OSError:
        raise NotYet("Another program has your build file open. Trying again.") from None
    if look(build)[1] != version:
        raise NotYet("Your build is being saved. Trying again.")
    keep(data, Path(build["file"]).stem, build["league"], version[0] / 1e9, build=build, tried=version)


def follow():
    """Called every few seconds by the app: takes a build that was saved again. The last snapshot stays whatever happens here."""
    if not stored().get("build", {}).get("file"):          # a pasted code has no file, only a league
        return
    try:
        with Lock():
            build = stored().get("build", {})
            if not build.get("file"):                  # a code was pasted meanwhile
                return
            version = look(build)[1]
            tries = stored().get("tries", {})
            tries = tries if tries.get("version") == version else {"count": 0, "next": 0}
            if version != stored().get("tried") and not 0 < tries["next"] - time.time() <= AGAIN[-1]:       # a clock that was set back does not make it wait longer
                try:
                    take(build)
                except Stopped:
                    if tries["count"] < len(AGAIN):
                        update(tries={"version": version, "count": tries["count"] + 1, "next": time.time() + AGAIN[tries["count"]]}, problem=SLOWLY)
                    else:
                        update(tried=version, tries=None, problem=UNREADABLE)
                except NotYet:
                    raise
                except Told as exc:            # this version will not get better
                    update(tried=version, problem=str(exc))
    except Busy:
        pass
    except (Told, OSError) as exc:
        say = LATER if isinstance(exc, NotStarted) and not isinstance(exc, NoEngine) else str(exc) if isinstance(exc, Told) else "Your build could not be kept here. Trying again."
        if say != stored().get("problem"):
            update(tried=[], problem=say)


class Lock:
    def __enter__(self):
        STATE.mkdir(parents=True, exist_ok=True)
        self.file = LOCK.open("a+b")
        try:
            self.file.seek(0)
            msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.file.close()
            raise Busy("Your build is being read. Give it a few seconds.") from None
        return self

    def __exit__(self, *_):
        self.file.seek(0)
        msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        self.file.close()


# ---------------------------------------------------------------- what it says
def when(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).astimezone().isoformat(timespec="seconds") if seconds else None


def parse(stamp):
    try:
        return datetime.fromisoformat(stamp).timestamp()
    except (TypeError, ValueError):
        return 0


def marked(name):
    """How Path of Building notes in a build from which character it was imported."""
    return hashlib.sha1(name.encode()).hexdigest()


def describe(status, snap):
    """What the page shows about the character. `hint`: why there is nothing newer."""
    return {"snapshot": card(snap), "hint": status.get("problem") or (None if snap else "Choose the build you saved in Path of Building."), "build": status.get("build")}
