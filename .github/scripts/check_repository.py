"""Refuses files that must not be published: art, pictures, programs, databases, Path of Building, builds and personal data.

  check_repository.py [--all] [--words FILE]

--all    also new files that are not in Git yet
--words  a private list, one word or name on each line, kept outside this folder

It prints where something was found, but never the text itself, because the logs on GitHub are public.
"""
import argparse
import hashlib
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

# Exact paths that were checked by a person and may be published although a rule below refuses them.
ALLOWED = {"PYTHON_NOTICES.txt"}       # licence texts with the addresses of their authors

ENDINGS = {
    "a picture": "png jpg jpeg jfif gif webp avif bmp ico icns tif tiff dds svg psd kra xcf heic",
    "sound or video": "mp3 ogg wav flac m4a bank mp4 webm mkv mov avi",
    "a font": "ttf otf woff woff2 eot",
    "a program or library": "exe dll pyd so dylib msi scr com lnk pyc",
    "an archive": "zip 7z rar gz tgz bz2 xz zst tar whl",
    "a database": "db db3 sqlite sqlite3 db-wal db-shm sqlite3-wal sqlite3-shm mdb",
    "a game file": "ggpk dat dat64 datc64 bundle filter",
    "a log, a key or a local setting": "log env pem key pfx p12",
    "a build of a player or guide": "build",
    "a stored web page": "mht mhtml har",
}
ENDINGS = {ending: what for what, endings in ENDINGS.items() for ending in endings.split()}
FOLDERS = {"engine", "engine-previous", "engine-new", "state", "stash_data", "stash_vendor", "stash_pictures", "__pycache__", "account"}
NAMES = {"launch.lua", "headlesswrapper.lua", "manifest.xml", "settings.xml", "poe_api_response.json", "public-plan.md", ".env"}
TEXT = {
    "the folder of a Windows user": re.compile(r"\b[a-z]:[\\/]+users[\\/]+(?!public\b)[\w.-]|(?<![\w.])/(?:c/users|home)/[\w.-]", re.I),
    "an email address": re.compile(r"\b[\w.+-]+@(?!example\.(?:com|org|net)\b|users\.noreply\.github\.com\b)[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b", re.I),
    "a picture inside a text file": re.compile(r"data:(?:image|font|audio|video)/[\w.+-]+;base64,", re.I),
}
BUILD = re.compile(r"<PathOfBuilding2?[\s>]")
CODE = re.compile(r"(?<![\w+/=-])e[AFJN][\w+/-]{400,}")            # a Path of Building code: packed text starts like this
# The first 16 characters of the SHA-256 of words that say where a file comes from. As checksums, so that they are not published here.
WORDS = {"8cfde6efdfc4ed5a", "57de4cf40144bdf7", "60965168ce762e94"}
WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")


def personal(line):
    return any(hashlib.sha256(word.lower().encode()).hexdigest()[:16] in WORDS for word in WORD.findall(line))


def files(everything):
    """(path, mode) of what Git knows. The mode is empty for a new file."""
    git = lambda *args: subprocess.run(["git", "ls-files", "-z", *args], capture_output=True, check=True).stdout.decode("utf-8", "surrogateescape").split("\0")[:-1]
    for row in git("--stage"):
        about, path = row.split("\t", 1)
        yield path, about.split()[0]
    for path in git("--others", "--exclude-standard") if everything else ():
        yield path, ""


def problems(path, mode, private=()):
    """(line or None, what is wrong) for one file."""
    place = PurePosixPath(path)
    name, folders = place.name.lower(), {part.lower() for part in place.parts[:-1]}
    if mode in ("120000", "160000"):
        yield None, "a link to another file or repository"
        return
    if personal(path) or any(word in path.lower() for word in private):
        yield None, "a personal word in the name"
    if path in ALLOWED:
        return
    ending = name.rpartition(".")[2] if "." in name else ""
    if ending in ENDINGS:
        yield None, ENDINGS[ending]
    if folders & FOLDERS or name in NAMES:
        yield None, "a file of Path of Building, of the stash reader or of one player's app"
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:                 # deleted here, but not in Git yet
        return
    try:
        text = raw.decode("utf-8-sig")
        if "\0" in text:
            raise ValueError
    except ValueError:
        yield None, "not a UTF-8 text file"
        return
    if "tests" not in folders:
        if ending == "xml" and BUILD.search(text):
            yield None, "a saved build"
        if CODE.search(text):
            yield None, "a Path of Building code"
    if ending in ("html", "htm") and "cdn.poe2db.tw" in text:
        yield None, "a stored web page"
    for number, line in enumerate(text.splitlines(), 1):
        for what, pattern in TEXT.items():
            if pattern.search(line):
                yield number, what
        if personal(line) or any(word in line.lower() for word in private):
            yield number, "a personal word"


def main():
    ask = argparse.ArgumentParser(description="Refuses files that must not be published.")
    ask.add_argument("--all", action="store_true", help="also new files that are not in Git yet")
    ask.add_argument("--words", type=Path, help="a private list, one word on each line")
    asked = ask.parse_args()
    private = [word.strip().lower() for word in asked.words.read_text(encoding="utf-8-sig").splitlines() if word.strip()] if asked.words else []
    seen = found = 0
    for path, mode in files(asked.all):
        seen += 1
        for number, what in problems(path, mode, private):
            found += 1
            print(ascii(path)[1:-1] + (f":{number}" if number else "") + ": " + what)
    print(f"{seen} files checked, {found} problems.")
    if not seen:
        print("Git lists no files, so nothing was checked.")
    return 1 if found or not seen else 0


if __name__ == "__main__":
    sys.exit(main())
