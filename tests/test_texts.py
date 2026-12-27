"""What the app says about itself is true: its settings as delivered, its Help, its version, and the zip that players get."""
import hashlib
import importlib.util
import io
import json
import re
import unittest
from unittest import mock
import zipfile

from common import Case, POB, ROOT, TEMP, app, live, rates
import craft
import economy
import updates

NOTICE = "This product isn't affiliated with or endorsed by Grinding Gear Games in any way."
PAGE = (POB / "app.html").read_text(encoding="utf-8")
DATA = PAGE[PAGE.index("const DATA="):PAGE.index("\nfunction help(")]          # the part "Your data" of Help


def either(name):
    """(what Help says when S.name is true, what it says when it is false)"""
    return re.search(rf'S\?\.{name}\?"([^"]+)":"([^"]+)"', DATA).groups()


class Settings(Case):
    def test_as_delivered(self):
        config = json.loads((ROOT / "app/config.json").read_text(encoding="utf-8"))
        self.assertEqual((config["feed"], config["poe2db"]), ("", False))
        self.assertIn("Standard", config["leagues"])
        self.assertEqual((economy.FEED, economy.PAGES), ("", False))

    def test_the_page_is_told(self):
        status, body = app.answer("state", {})
        self.assertEqual((status, body["prices"], body["odds"], body["snapshot"]), (200, False, False, None))

    def test_poe2db_is_not_asked(self):
        with self.assertRaises(Exception):
            craft.fetch_page("Boots")
        self.assertEqual(updates.due_pages(), [])
        self.assertEqual(app.answer("craft-item", {"token": "", "item": "x"})[0], 400)


class Help(unittest.TestCase):
    def test_death_conflicts_render_the_message_not_the_object(self):
        render = re.search(r'd\.conflicts\?\.length\?note\((.*?)\):null', PAGE)[1]
        self.assertEqual(render, 'd.conflicts.map(c=>c.text||c).join(" ")')

    def test_socket_covers_more_than_runes(self):
        definition = re.search(r'"Socket":"([^"]+)"', PAGE)[1]
        self.assertIn("augment", definition.lower())
        self.assertIn("Soul Core", definition)

    def test_dps_is_not_limited_to_attacks(self):
        definition = re.search(r'"Damage per second":"([^"]+)"', PAGE)[1]
        self.assertIn("one second", definition)
        self.assertIn("damage over time", definition)

    def test_the_sentences_for_these_settings(self):
        self.assertIn("PoE2DB", either("odds")[0])
        self.assertIn("not in this version", either("odds")[1])
        self.assertIn("no prices", either("prices")[1])
        rest = DATA.replace(either("odds")[0], "").replace(either("prices")[0], "")
        for name in ("PoE2DB", "poe.ninja"):
            self.assertNotIn(name, rest)                    # named only while it is used

    def test_folders_and_times(self):
        self.assertIn(f'the folder "{live.DATA.name}"', DATA)
        self.assertIn(f'folder \\"{live.DATA.name}\\" in %LOCALAPPDATA%', DATA)
        self.assertEqual(live.DATA, TEMP / "local/PoE2 Gear")
        self.assertIn("every six hours", DATA)
        self.assertEqual(updates.EVERY, 6 * 3600)
        self.assertIn("about once an hour", either("prices")[0])
        self.assertEqual(rates.HOUR, 3600)

    def test_every_site_the_app_asks_is_named(self):
        sites = {"api.github.com": "GitHub", "github.com": "GitHub", "poe2db.tw": "PoE2DB"}
        for file in ("web.py", "updates.py", "craft.py", "rates.py", "economy.py", "live.py"):
            text = (POB / file).read_text(encoding="utf-8")
            for site in re.findall(r"https://([a-z0-9.-]+\.[a-z]{2,})/", text):
                with self.subTest(file=file, site=site):
                    self.assertIn(sites[site], DATA)

    def test_the_notice(self):
        self.assertEqual(PAGE.count(NOTICE), 3)             # below every page, at the first start and in Help
        self.assertIn(NOTICE, DATA)
        self.assertIn("THIRD_PARTY_NOTICES.md", DATA)
        self.assertTrue((ROOT / "THIRD_PARTY_NOTICES.md").is_file())

    def test_nothing_stays_outside_the_folder(self):
        """Help says that deleting two folders removes everything."""
        self.assertNotRegex(PAGE, "localStorage|sessionStorage|indexedDB")
        self.assertNotIn("document.cookie", PAGE)
        source = (POB / "app.py").read_text(encoding="utf-8")
        self.assertIn('workplace(live.STATE / "tmp")', source)
        self.assertIn("tempfile.tempdir = str(work)", source)
        for file in POB.glob("*.py"):
            with self.subTest(file=file.name):
                self.assertNotRegex(file.read_text(encoding="utf-8"), r"""(?:Temporary\w+|mkdtemp|mkstemp)\([^)]*dir=|gettempdir|environ[^\n]*["']TE?MP["']""")

    def test_the_licences_of_the_bundled_python(self):
        text = (ROOT / "PYTHON_NOTICES.txt").read_text(encoding="utf-8")
        for name in ("Expat maintainers", "Stefan Krah", "Meta Platforms", "Jean-loup Gailly", "Apache License", "libffi", "HACL* Contributors", "INRIA", "mimalloc", "Secret Labs", "Yuta Mori", "Yann Collet", "Plausible Labs", "Free Software Foundation", "Sebastian Pipping", "Microsoft Research, Daan Leijen"):
            with self.subTest(name=name):
                self.assertIn(name, text)

    def test_the_page_loads_nothing_from_outside(self):
        self.assertNotRegex(PAGE, r'(?i)<(?:script|link|img|iframe|source)[^>]+(?:src|href)\s*=\s*["\']?(?:https?:)?//')
        self.assertNotRegex(PAGE, r"(?i)@import|url\(\s*[\"']?https?:")
        self.assertNotRegex(PAGE, r"\beval\(|new Function\(")


class Version(Case):
    def test_one_version_everywhere(self):
        self.assertRegex(live.VERSION, r"^\d+\.\d+\.\d+$")
        self.assertEqual(economy.AGENT, f"PoE2-Gear/{live.VERSION}")
        self.assertEqual(app.answer("state", {})[1]["version"], live.VERSION)
        for file in (ROOT / "app").rglob("*.py"):
            for found in re.findall(r"PoE2-Gear/([\d.]+)", file.read_text(encoding="utf-8")):
                with self.subTest(file=file.name):
                    self.assertEqual(found, live.VERSION)


class Zip(unittest.TestCase):
    """The build tool, with a made-up file in place of Python."""
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("build_release", ROOT / "app/tools/build_release.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        python = TEMP / "python.zip"
        with zipfile.ZipFile(python, "w") as pack:
            pack.writestr("pythonw.exe", b"made up")
        cls.tool, cls.python, cls.dist = tool, python, TEMP / "dist"
        with mock.patch.object(tool, "DIST", cls.dist), mock.patch.object(tool, "PYTHON_SHA256", hashlib.sha256(python.read_bytes()).hexdigest()), \
                mock.patch("sys.argv", ["build_release.py", "--python", str(python)]), mock.patch("sys.stdout", io.StringIO()):
            tool.main()
        cls.file = next(cls.dist.glob("*.zip"))
        with zipfile.ZipFile(cls.file) as pack:
            cls.files = {name: pack.read(name) for name in pack.namelist()}

    def test_name_and_checksum(self):
        self.assertEqual(self.file.name, f"PoE2-Gear-{live.VERSION}-windows.zip")
        self.assertEqual(self.file.with_name(self.file.name + ".sha256").read_text(), f"{hashlib.sha256(self.file.read_bytes()).hexdigest()}  {self.file.name}\n")

    def test_what_is_in_it(self):
        self.assertEqual({name.split("/")[0] for name in self.files}, {"Start PoE2 Gear.cmd", "Read me.txt", "LICENSE", "THIRD_PARTY_NOTICES.md", "PYTHON_NOTICES.txt", "app", "runtime"})
        self.assertEqual(self.files["app/config.json"], (ROOT / "app/config.json").read_bytes())
        for name in self.files:
            with self.subTest(name=name):
                self.assertRegex(name, r"^(app/(config\.json|pob/\w+\.(py|json|lua|html))|runtime/pythonw\.exe|[^/]+)$")

    def test_the_papers(self):
        readme, start = self.files["Read me.txt"].decode("ascii"), self.files["Start PoE2 Gear.cmd"].decode("ascii")
        self.assertIn(NOTICE, readme)
        self.assertIn("%LOCALAPPDATA%", readme)
        self.assertIn('"%~dp0runtime\\pythonw.exe" "%~dp0app\\pob\\app.py"', start)
        self.assertNotIn("\n", start.replace("\r\n", ""))

    def test_another_python_is_refused(self):
        with self.assertRaises(SystemExit):
            self.tool.runtime(self.python)


if __name__ == "__main__":
    unittest.main()
