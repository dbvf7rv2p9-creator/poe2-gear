"""What a gem does, in the game's words: the text of the gem's own effect, not of another effect with its name. The engine files here are made up."""
from common import Case, app, live


def effect(key, name, words):
    return f'skills["{key}"] = {{\n\tname = "{name}",\n' + (f'\tdescription = "{words}",\n' if words else "") + "\tlevels = {\n\t},\n}\n"


def gem(name, own, kind="Attack", second=None):
    return f'\t["Metadata/{own}"] = {{\n\t\tname = "{name}",\n\t\tgrantedEffectId = "{own}",\n' + (f'\t\tadditionalGrantedEffectId1 = "{second}",\n' if second else "") + f'\t\tgemType = "{kind}",\n\t}},\n'


ACTIVE = (effect("ShotPlayer", "Made-up Rounds", "Fire a bolt.") + effect("AmmoPlayer", "Load Made-up Rounds", "Load your Crossbow.\\nIt is \\\"loud\\\".") + effect("HelperPlayer", "Made-up Helper Minion", "Summon a helper.")
          + effect("SpectrePlayer", "Spectre: {0} ", "Summon the bound monster.") + effect("EchoPlayer", "Made-up Echo", "Repeat a spell.") + effect("MutePlayer", "Made-up Mute", None) + effect("OtherPlayer", "Made-up Mute", "Another effect."))
GEMS = "return {\n" + "".join((gem("Made-up Rounds", "AmmoPlayer", second="ShotPlayer"), gem("Made-up Helper", "HelperPlayer", "Minion"), gem("Spectre: {0}", "SpectrePlayer", "Minion"),
                               gem("Made-up Echo", "SupportEchoPlayer", "Support"), gem("Made-up Echo", "EchoPlayer", "Spell"), gem("Made-up Mute", "MutePlayer"))) + "}\n"


class GemWords(Case):
    def setUp(self):
        super().setUp()
        self.fake_engine()
        (live.ENGINE / "Data/Skills").mkdir(parents=True)
        for file, text in (("Skills/act_str", ACTIVE), ("Skills/sup_int", effect("SupportEchoPlayer", "Made-up Echo", "Supports spells.")), ("Skills/other", effect("GrantPlayer", "Made-up Grant", "An item grants it.")), ("Gems", GEMS)):
            (live.ENGINE / f"Data/{file}.lua").write_text(text, encoding="utf-8")
        app.forget()
        self.addCleanup(app.forget)

    def said(self, name, *support):
        return app.gem_words({name}, *support)[name]

    def test_the_gem_and_not_its_shot(self):
        self.assertEqual(self.said("Made-up Rounds"), 'Load your Crossbow. It is "loud".')

    def test_an_effect_with_another_name(self):
        self.assertEqual(self.said("Made-up Helper"), "Summon a helper.")
        for name in ("Summon Spectre", "Spectre: Made-up Ghoul", "Spectre: {0}"):
            self.assertEqual(self.said(name), "Summon the bound monster.")

    def test_a_support_with_the_name_of_a_skill(self):
        self.assertEqual((self.said("Made-up Echo"), self.said("Made-up Echo", True)), ("Repeat a spell.", "Supports spells."))

    def test_what_an_item_grants_without_a_gem(self):
        self.assertEqual(self.said("Made-up Grant"), "An item grants it.")

    def test_no_text_is_not_the_text_of_another(self):
        for name in ("Made-up Mute", "Unheard-of Gem"):
            self.assertIsNone(self.said(name))

    def test_the_skills_page(self):
        gems = [{"name": "Made-up Rounds", "level": 3}, {"name": "Made-up Echo", "level": 1, "support": True}]
        self.swap(app, "measured", lambda *_: (None, {"skills": [{"gems": gems, "main": True}], "stats": {}}))
        self.swap(app.gems, "sockets", lambda _: {})
        row = app.skills(type("Snap", (), {"path": None}), {})["skills"][0]
        self.assertTrue(row["words"].startswith("Load your Crossbow."))
        self.assertEqual(row["supports"][0]["words"], "Supports spells.")
