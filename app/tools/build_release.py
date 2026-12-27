"""Makes the zip that players download: python app/tools/build_release.py [--python FILE]

It writes dist/PoE2-Gear-VERSION-windows.zip and the same name with .sha256. The zip holds the start file, app/ and runtime/, which is the unchanged
"embeddable" Python from python.org, signed by the Python Software Foundation. It is checked against the checksum below.
To use a newer Python, change PYTHON and PYTHON_SHA256. Python publishes the checksum in windows-VERSION.json beside the download.
The same input gives the same zip. Path of Building, art, prices and stored pages are never in it.
"""
import argparse
import hashlib
import io
from pathlib import Path
import re
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[2]
APP, DIST = ROOT / "app", ROOT / "dist"
PYTHON = "3.14.11"
PYTHON_SHA256 = "516a66eb4ac3e0ae7d3ec16ae637f7857b4e7e50bfd7655a66a3c483cfbc8c47"
SOURCE = f"https://www.python.org/ftp/python/{PYTHON}/python-{PYTHON}-embeddable-amd64.zip"
SHIPPED = {".py", ".json", ".lua", ".html"}
PAPERS = ("LICENSE", "LICENSE.md", "LICENSE.txt", "THIRD_PARTY_NOTICES.md", "PYTHON_NOTICES.txt")      # from the top folder, those that are there
WHEN = (2026, 1, 1, 0, 0, 0)

START = r"""@echo off
rem Starts PoE2 Gear with the Python in the folder "runtime". Nothing is installed.
if not exist "%~dp0runtime\\pythonw.exe" goto missing
if not exist "%~dp0app\\pob\\app.py" goto missing
start "" "%~dp0runtime\\pythonw.exe" "%~dp0app\\pob\\app.py"
exit /b 0
:missing
echo.
echo   Some files are missing. Please unpack the whole zip first:
echo   right-click it, choose "Extract All", then open this file in the new folder.
echo.
pause
exit /b 1
""".replace("\\\\", "\\")

README = """PoE2 Gear

Start: double-click "Start PoE2 Gear.cmd". Windows 10 or 11, 64 bit.
Unpack the whole zip first. The file does not work from inside the zip.
Unpack it into a folder of your own, such as Documents, not C:\\Games: others who use this PC could change it there.

Windows may warn you, because this free program has no paid signature. First make sure that you have the right file:
- Did you download the zip from the releases page of this project on GitHub? If not, delete it.
- To be sure, open PowerShell in the folder of the zip and type: Get-FileHash PoE2-Gear-*-windows.zip
  The number under Hash must be the long number in the .sha256 file on the releases page. If it is not, delete the zip.
Only then: under "Windows protected your PC" click "More info", then "Run anyway".
If Smart App Control or your virus scanner blocks the app, do not switch them off. Leave it, and tell us on GitHub.

Your data is in the folder "PoE2 Gear" in %LOCALAPPDATA%. To remove the app and its data, close it, wait half a minute, then delete that folder and this one.

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.
"""


def runtime(file):
    raw = file.read_bytes() if file else urllib.request.urlopen(SOURCE, timeout=120).read()
    if hashlib.sha256(raw).hexdigest() != PYTHON_SHA256:
        raise SystemExit("The Python download does not have the expected checksum. Nothing was built.")
    return zipfile.ZipFile(io.BytesIO(raw))


def contents(python):
    """{name in the zip: bytes}"""
    crlf = lambda text: text.replace("\n", "\r\n").encode("ascii")
    files = {"Start PoE2 Gear.cmd": crlf(START), "Read me.txt": crlf(README)}
    files |= {name: (ROOT / name).read_bytes() for name in PAPERS if (ROOT / name).is_file()}
    for path in APP.rglob("*"):
        name = path.relative_to(APP)
        if path.is_file() and path.suffix in SHIPPED and name.parts[0] in ("pob", "config.json") and "__pycache__" not in name.parts:
            files["app/" + name.as_posix()] = path.read_bytes()
    return files | {"runtime/" + info.filename: python.read(info) for info in python.infolist() if not info.is_dir()}


def main():
    ask = argparse.ArgumentParser(description="Makes the zip that players download.")
    ask.add_argument("--python", type=Path, help="the embeddable Python zip, when it was downloaded before")
    version = re.search(r'^VERSION = "([\d.]+)"', (APP / "pob/live.py").read_text(encoding="utf-8"), re.M)[1]
    files = contents(runtime(ask.parse_args().python))
    DIST.mkdir(exist_ok=True)
    target = DIST / f"PoE2-Gear-{version}-windows.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as pack:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, WHEN)
            info.compress_type, info.external_attr, info.create_system = zipfile.ZIP_DEFLATED, 0, 0
            pack.writestr(info, files[name])
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_name(target.name + ".sha256").write_text(f"{digest}  {target.name}\n", encoding="ascii", newline="\n")
    print(f"{target}\n{len(files)} files, {target.stat().st_size:,} bytes\nSHA-256 {digest}")


if __name__ == "__main__":
    main()
