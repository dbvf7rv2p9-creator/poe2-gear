"""Only the selected skill can establish that a build deals damage."""
from common import Case
import progress
import stage


def summary(skill='Made-up volley', selected=None, **stats):
    return {'level': 40, 'main_skill': skill, 'main_gem': selected, 'gear': [], 'skills': [
        {'main': True, 'enabled': True, 'gems': [{'name': selected or skill, 'level': 1}]}], 'stats': stats}


class SelectedDamage(Case):
    def test_a_minion_effect_can_have_a_different_name_from_its_gem(self):
        found = summary('Made-up minion attack', 'Made-up minion gem', AverageDamage=0, TotalDPS=17)
        self.assertEqual(stage.judge(found)[:2], ('Made-up minion gem', []))

    def test_damage_over_time_does_not_need_a_hit(self):
        found = summary(AverageDamage=0, TotalDPS=0, CombinedDPS=9)
        skill = stage.judge(found)[0]
        self.assertEqual(skill, 'Made-up volley')
        self.assertEqual(progress.numbers(found, None, None, None, None, skill)['dps'], 9)

    def test_damage_over_time_uses_the_dot_stat_when_pob_shows_averages(self):
        found = summary(AverageDamage=0, TotalDPS=0, CombinedDPS=0, TotalDotDPS=6)
        skill = stage.judge(found)[0]
        self.assertEqual(skill, 'Made-up volley')
        self.assertEqual(progress.numbers(found, None, None, None, None, skill)['dps'], 6)

    def test_another_skills_full_dps_does_not_make_a_buff_main(self):
        found = summary(AverageDamage=0, TotalDPS=0, CombinedDPS=0, FullDPS=99)
        self.assertIsNone(stage.judge(found)[0])

    def test_regular_hit_keeps_its_existing_dps(self):
        found = summary(AverageDamage=8, TotalDPS=17, CombinedDPS=22)
        self.assertEqual(progress.numbers(found, None, None, None, None, stage.judge(found)[0])['dps'], 17)

    def test_an_incompatible_weapon_names_the_requirement(self):
        import market
        self.swap(market, "weapons_for", lambda _: ["Quarterstaff"])
        self.swap(market, "base_of", lambda _: {"kind": "Wand"})
        found = summary(AverageDamage=0, TotalDPS=0)
        found["gear"] = [{"name": "Made-up Wand", "slot": "Weapon 1", "base": "Made-up Wand", "required_level": 1}]
        skill, warnings, _ = stage.judge(found)
        self.assertIsNone(skill)
        self.assertEqual(warnings, ["Made-up volley needs a quarterstaff."])

    def test_disabled_gem_cannot_be_the_main_damage_skill(self):
        found = summary(AverageDamage=8, TotalDPS=17)
        found['skills'][0]['gems'][0]['off'] = True
        self.assertIsNone(stage.judge(found)[0])
