"""What all tests share: the app's modules with made-up folders, and no way out to the internet.

Import this before anything from app/. The app reads its folders when it is loaded, so they are set here first.
Everything the tests use is made up here. No engine, no browser and no folder of a player is touched."""
import atexit
import base64
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parent.parent
POB = ROOT / "app/pob"
TEMP = Path(tempfile.mkdtemp(prefix="poe2-gear-tests-")).resolve()
atexit.register(shutil.rmtree, TEMP, ignore_errors=True)
for name, folder in {"LOCALAPPDATA": "local", "APPDATA": "roaming", "USERPROFILE": "home"}.items():
    (TEMP / folder).mkdir()
    os.environ[name] = str(TEMP / folder)
for name in [name for name in os.environ if name.upper().endswith("_PROXY")]:
    del os.environ[name]
os.environ["NO_PROXY"] = "127.0.0.1"
sys.dont_write_bytecode = True
sys.path.insert(0, str(POB))

_connect, _lookup = socket.socket.connect, socket.getaddrinfo


def connect(self, address):
    if address[0] != "127.0.0.1":
        raise AssertionError(f"a test tried to reach {address[0]}")
    return _connect(self, address)


def lookup(host, *rest, **more):
    if host not in ("127.0.0.1", b"127.0.0.1"):
        raise AssertionError(f"a test looked up {host}")
    return _lookup(host, *rest, **more)


socket.socket.connect, socket.getaddrinfo = connect, lookup

import live       # noqa: E402
import app        # noqa: E402
import rates      # noqa: E402
import web        # noqa: E402

live.documents = lambda: TEMP / "home/Documents"
live.playing = rates.playing = lambda: False            # the game may run on the PC of whoever starts the tests
web.OTHER = 0                                           # no site is asked here, so nobody has to wait between two requests


def build(level="12", extra="", items="", kind="Ranger", root="PathOfBuilding2"):
    """A small made-up build."""
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<{root}><Build level="{level}" className="{kind}" ascendClassName="None"/>'
            f'<Items activeItemSet="1">{items}<ItemSet id="1"/></Items><Skills activeSkillSet="1"><SkillSet id="1"/></Skills><Tree activeSpec="1"><Spec/></Tree>{extra}</{root}>')


def nothing_wrong(*_):
    """The engine's worn_check of a character who can use everything he wears."""
    none = {"str": 0, "dex": 0, "int": 0}
    return [{"slot": "Gems", "level": 0, "needs": none, "has": none}]


def packed(text):
    """The code that Path of Building would give for this text."""
    raw = text if isinstance(text, bytes) else text.encode()
    return base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode()


def nested(levels):
    return "<a>" * levels + "</a>" * levels


READ = {"level": 12, "class": "Ranger", "base_class": "Ranger", "ascendancy": None, "stats": {"Life": 100}, "skills": [],
        "gear": [{"slot": "Boots", "name": "Made-up Boots"}]}


class Case(unittest.TestCase):
    """Every test starts with an empty data folder."""
    maxDiff = 1000

    def setUp(self):
        self.clean()
        self.addCleanup(self.clean)

    def clean(self):
        shutil.rmtree(live.DATA, ignore_errors=True)
        live.STATE.mkdir(parents=True)
        web._held.clear()
        live._said.clear()

    def swap(self, thing, name, value):
        """Another value until the end of this test."""
        self.addCleanup(setattr, thing, name, getattr(thing, name))
        setattr(thing, name, value)

    def fake_engine(self, answer=None):
        """The app believes that there is an engine, and gets this answer from it. Returns the list of calls."""
        live.ENGINE.mkdir(parents=True, exist_ok=True)
        for name in ("manifest.xml", "Launch.lua", "lua51.dll"):
            (live.ENGINE / name).write_text("made up")
        for name in ("Classes", "Modules", "Data/Bases"):
            (live.ENGINE / name).mkdir(parents=True, exist_ok=True)
        (live.ENGINE / "Data/Gems.lua").write_text("return {}\n")
        calls = []
        self.swap(live, "engine", lambda command, timeout=90, **args: (calls.append(command), dict(answer or READ))[1])
        return calls
