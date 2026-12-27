"""Short texts from strangers that once kept the app busy for minutes or hours. Each runs in a process of its own, so that it can be ended."""
from pathlib import Path
import subprocess
import sys
import unittest

HERE = str(Path(__file__).resolve().parent)
START = f"""
import sys
sys.path.insert(0, {HERE!r})
from common import build, live
"""


class Freezes(unittest.TestCase):
    def quick(self, code):
        """What the code prints. It takes far below a second; the limit only leaves room for a slow test machine."""
        done = subprocess.run([sys.executable, "-B", "-c", START + code], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        return done.stdout.split()

    def test_spaces_in_an_item_of_a_build(self):
        self.assertEqual(self.quick("""
import stage
for space in (" ", chr(160), chr(10)):
    text = build(items='<Item id="1">Level' + space * 200000 + 'x</Item>')
    stage.describe({}, text, {})
    print("done")
"""), ["done"] * 3)

    def test_the_level_of_an_item_is_still_read(self):
        self.assertEqual(self.quick("""
import stage
for line in ("Level: 45", "LevelReq: 30", "Level Req:  12", "Requires Level 60, 80 Dex", "  Requires: Level 9", "Item Level: 70", "Level: " + "9" * 5000):
    print(stage.said_level("Rarity: RARE" + chr(10) + line))
"""), ["45", "30", "12", "60", "9", "0", "0"])

    def test_a_comment_in_a_build(self):
        self.assertEqual(self.quick("""
import market
text = "<!--" + "<Build " * 100000 + "-->" + build(level="33")
print(market.told(text, {"level": None, "league": "Standard"}, None)["level"])
"""), ["33"])

    def test_spaces_in_a_pasted_item(self):
        self.assertEqual(self.quick("""
import craft
craft.advanced("{ " + " " * 7900 + "x")
print(craft.advanced('{ Prefix  Modifier "Hale" (Tier: 1) }' + chr(10) + "+20 to maximum Life")[1][0]["name"])
"""), ["Hale"])

    def test_long_names_in_a_pasted_stack(self):
        self.assertEqual(self.quick("""
import market
data = live.ENGINE / "Data"
data.mkdir(parents=True)
market.sort_of, market.bases = lambda line: "head", dict
(data / "CurrencyNames.lua").write_text('return {' + chr(10) + '["Metadata/Items/Currency/1"] = "' + "Orb " * 1800 + 'Orb",' + chr(10) + '}')
(data / "Gems.lua").write_text(chr(10) + chr(9) + '["1"] = {' + chr(10) + chr(9) * 2 + 'name = "Spark",' + chr(10) + chr(9) + '},')
for name in ("Orb " * 1800 + "Orc", "A" + " " * 7000 + "(", "A" + ":" * 7800, "Orb" + " (Level" * 900, "Uncut Skill Gem" + " x" * 3500):
    try:
        market.stack("Item Class: Runes" + chr(10) + "Rarity: Currency" + chr(10) + name, {"path": None, "level": 30, "league": "Standard"})
        print("read")
    except market.Problem:
        print("refused")
"""), ["read", "refused", "read", "refused", "read"])

    def test_a_line_that_the_player_names(self):
        self.assertEqual(self.quick("""
import market
data = live.ENGINE / "Data"
(data / "Bases").mkdir(parents=True)
for name in ("TradeSiteStats", "ModItem", "ModItemExclusive", "ModRunes", "ModCorrupted", "ModVeiled", "ModJewel", "ModFlask", "ModCharm"):
    (data / (name + ".lua")).write_text("return {}")
(data / "Bases/a.lua").write_text(chr(10) + 'itemBases["x"] = { name = "Oak Club", type = "Bow", tags = { bow = true, }, }')
for text in (" " * 200000 + "x", "(1" * 100000, "1" * 200000 + "x", "a " * 100000, "le " * 100000):
    for need in ({"must": [], "add": {"text": text}}, {"must": [{"text": text}]}):
        try:
            market.draft({"slot": "Weapon 1", "base": "Oak Club"} | need, build={"path": None, "level": 30, "league": "Standard"})
            print("read")
        except market.Problem:
            print("refused")
"""), ["refused"] * 10)

    def test_a_slot_name_without_end(self):
        self.assertEqual(self.quick("""
for size in (20, 100000):
    text = build().replace('<ItemSet id="1"/>', '<ItemSet id="1"><Slot name="' + "x" * size + '" itemId="0"/></ItemSet>')
    assert "Slot" in text
    try:
        live.sound(text.encode())
        print("read")
    except live.Damaged:
        print("refused")
"""), ["read", "refused"])


if __name__ == "__main__":
    unittest.main()
