"""A chaos-immune player should not get a chaos hit limit or a purchase target."""
from types import SimpleNamespace

from common import Case
import advisor
import gearplan
import progress


ORDINARY = {'Life': 560, 'EnergyShield': 80, 'Armour': 0, 'FireResist': 75, 'ColdResist': 75,
            'LightningResist': 75, 'ChaosResist': 0, 'ChaosMaximumHitTaken': 600}
IMMUNE = ORDINARY | {'ChaosInoculation': True}


class ChaosImmunity(Case):
    def test_the_engine_finite_hit_is_not_an_immune_players_limit(self):
        got = progress.numbers({'stats': IMMUNE}, None, None, None, None, None)
        self.assertIsNone(got['max_hit_chaos'])
        self.assertEqual(got['limits']['max_hit_chaos']['status'], 'immune')

    def test_tracker_requests_no_chaos_resistance(self):
        mine = progress.numbers({'stats': IMMUNE}, None, None, None, None, None)
        want = progress.goals(mine, 84, 75, None, IMMUNE)
        self.assertNotIn('chaos', want)
        self.assertIn('fire', want)

    def test_home_explains_why_chaos_has_no_goal(self):
        player = SimpleNamespace(stats=IMMUNE, level=84, about={'area_level': 75})
        got = advisor.stands(player, 'chaos')
        self.assertIsNone(got['goal'])
        self.assertIn('immune', got['say'].lower())

    def test_chaos_resistance_is_not_an_upgrade_for_an_immune_player(self):
        self.assertFalse(gearplan.balance(IMMUNE, IMMUNE | {'ChaosResist': 60})['ok'])
        self.assertTrue(gearplan.balance(ORDINARY, ORDINARY | {'ChaosResist': 60})['ok'])

    def test_nonimmune_players_keep_their_limit_and_target(self):
        got = progress.numbers({'stats': ORDINARY}, None, None, None, None, None)
        self.assertEqual(got['max_hit_chaos'], 600)
        self.assertIn('chaos', progress.goals(got, 84, 75, None, ORDINARY))

    def test_no_life_flask_for_a_life_of_one(self):
        level = {'level': 1, 'type': 'Flask'}
        self.swap(gearplan, 'bases', lambda: {'Made-up Life Flask': level, 'Made-up Mana Flask': level, 'Thawing Charm': level, 'Silver Charm': level, 'Amethyst Charm': level})
        for stats, slots in ((IMMUNE, ['Flask 2', 'Charm 1', 'Charm 2']), (ORDINARY, ['Flask 1', 'Flask 2', 'Charm 1', 'Charm 2', 'Charm 3'])):
            player = SimpleNamespace(stats=stats, level=84, gear={})
            self.assertEqual([row['slot'] for row in gearplan.flask_plan(player, 84, 'now', False)], slots)

    def test_the_shield_is_weighed_by_itself(self):
        """With a Life of 1 each point of shield once counted as much as 100% damage."""
        old = IMMUNE | {'EnergyShield': 5000, 'TotalDPS': 10000}
        told = lambda **more: gearplan.balance(old, old | more)
        self.assertFalse(told(EnergyShield=5050, TotalDPS=6000)['ok'])                    # 1% shield for 40% damage
        self.assertTrue(told(EnergyShield=6000, TotalDPS=9500)['ok'])
        self.assertTrue(told(EnergyShield=4950, TotalDPS=14000)['ok'])
        self.assertEqual(round(told(EnergyShield=5500)['plus']), 10)
        ordinary = ORDINARY | {'Life': 2000, 'EnergyShield': 500}
        self.assertEqual(round(gearplan.balance(ordinary, ordinary | {'EnergyShield': 700})['plus']), 10)        # by his Life, as before
