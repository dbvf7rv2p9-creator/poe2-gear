"""Run Path of Building 2 without a window, by hosting its own LuaJIT runtime. One command per process.
This is also the one place that says where the app keeps its data."""
import ctypes
import json
import os
from pathlib import Path
import sys

HOST = Path(__file__).resolve().parent
DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "PoE2 Gear"
ENGINE = DATA / "engine"
ACCOUNT = DATA / "state/engine-settings"      # an empty folder of its own, so the player's Path of Building settings are never read
LC_CTYPE = 2


class Lua:
    def __init__(self, engine=ENGINE, account=ACCOUNT, script=HOST / "host.lua"):
        (Path(account) / "Path of Building (PoE2)/Builds").mkdir(parents=True, exist_ok=True)
        ctypes.CDLL("ucrtbase").setlocale(LC_CTYPE, b".UTF-8")      # Lua opens files through this, so folders may have any name
        os.chdir(engine)
        os.add_dll_directory(str(engine))
        dll = self.dll = ctypes.CDLL(str(engine / "lua51.dll"))
        P, S, I, Z = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_size_t
        for name, result, args in (("luaL_newstate", P, []), ("luaL_openlibs", None, [P]), ("luaL_loadfile", I, [P, S]),
                                   ("lua_pcall", I, [P, I, I, I]), ("lua_pushlstring", None, [P, S, Z]),
                                   ("lua_tolstring", P, [P, I, ctypes.POINTER(Z)]), ("lua_getfield", None, [P, I, S]),
                                   ("lua_settop", None, [P, I])):
            fn = getattr(dll, name)
            fn.restype, fn.argtypes = result, args
        self.L = dll.luaL_newstate()
        dll.luaL_openlibs(self.L)
        self._check(dll.luaL_loadfile(self.L, str(script).encode("utf-8")))
        for text in (HOST.as_posix(), Path(engine).as_posix(), Path(account).as_posix()):
            self.push(text)
        self._check(dll.lua_pcall(self.L, 3, 0, 0))

    def push(self, text):
        raw = text.encode("utf-8")
        self.dll.lua_pushlstring(self.L, raw, len(raw))

    def pop(self):
        size = ctypes.c_size_t()
        ptr = self.dll.lua_tolstring(self.L, -1, ctypes.byref(size))
        raw = ctypes.string_at(ptr, size.value) if ptr else b""
        self.dll.lua_settop(self.L, -2)
        return raw.decode("utf-8", "replace")

    def _check(self, code):
        if code:
            raise RuntimeError(self.pop())

    def call(self, command, /, **args):
        self.dll.lua_getfield(self.L, -10002, b"dispatch")
        self.push(command)
        self.push(json.dumps(args))
        self._check(self.dll.lua_pcall(self.L, 2, 1, 0))
        reply = json.loads(self.pop())
        if not reply["ok"]:
            raise RuntimeError(reply["error"] + "\n" + "\n".join(reply.get("log") or []))
        return reply["result"]


if __name__ == "__main__":
    # argv: command, JSON arguments (or - for stdin). Writes JSON to stdout.
    raw = sys.argv[2] if len(sys.argv) > 2 else "{}"
    if raw == "-":
        raw = sys.stdin.buffer.read().decode("utf-8")
    lua = None
    try:
        lua = Lua()
        out = {"ok": True, "result": lua.call(sys.argv[1], **json.loads(raw))}
    except (RuntimeError, OSError) as exc:
        out = {"ok": False, "error": str(exc), "started": lua is not None}      # not started: no command ran
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
    sys.stdout.flush()
    os._exit(0 if out["ok"] else 1)
