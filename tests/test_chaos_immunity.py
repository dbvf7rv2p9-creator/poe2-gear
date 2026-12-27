"""A chaos-immune player should not get a chaos hit limit or a purchase target."""
import json
import re
from types import SimpleNamespace

from common import Case, POB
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

    def test_planner_offers_only_recipes_that_suit_him(self):
        """It once told a Fireball Sorceress with Chaos Inoculation to craft attack damage and Life."""
        dexterous = {'level': 65, 'dex': 100}
        self.swap(gearplan, 'bases', lambda: {'Cinched Boots': dexterous, 'Slipstrike Vest': dexterous, 'Stalking Bracers': dexterous, 'Topaz Ring': {'level': 1}, 'Prismatic Ring': {'level': 1}, 'Heavy Belt': {'level': 1}})
        self.swap(gearplan, 'bill', lambda parts: {})
        slots = ('Body Armour', 'Gloves', 'Boots', 'Ring 1', 'Belt')
        for stats, kind, wanted in ((ORDINARY | {'Dex': 120}, 'attack', slots), (ORDINARY | {'Dex': 20}, 'attack', ('Ring 1', 'Belt')), (ORDINARY | {'Dex': 120}, 'spell', ('Body Armour', 'Boots', 'Belt')),
                                    (ORDINARY | {'Dex': 20}, 'spell', ('Belt',)), (IMMUNE | {'Dex': 120}, 'attack', ()), (IMMUNE | {'Dex': 120}, 'spell', ())):
            with self.subTest(kind=kind, dex=stats['Dex'], immune=stats is not ORDINARY and 'ChaosInoculation' in stats):
                player = SimpleNamespace(measured=True, stats=stats, facts={'main_kind': kind})
                crafts = {slot: gearplan.craft_for(player, slot, 80) for slot in slots}
                self.assertEqual(tuple(slot for slot in slots if crafts[slot]['recipe']), wanted)
                self.assertTrue(all(c['recipe'] or c['title'] == 'Buy it' for c in crafts.values()))
        unknown = SimpleNamespace(measured=False, stats={}, facts={})
        self.assertIsNone(gearplan.craft_for(unknown, 'Belt', 80)['recipe'])

    def test_farming_has_words_for_him(self):
        """Every need that names Life or chaos resistance has its words for Chaos Inoculation, and nothing else is lost."""
        book = json.loads((POB / 'farming.json').read_text(encoding='utf-8'))
        needs = [n for e in book['activities'] + book['goals'] for n in e['needs']]
        self.assertEqual([n['text'] for n in needs if re.search(r'\blife\b|chaos res', n['text'], re.I) and 'immune' not in n], [])
        self.assertEqual([n['immune'] for n in needs if n.get('immune') and re.search(r'\blife\b|chaos res', n['immune'], re.I)], [])
        self.assertIn('Cold resistance for Phya.', [n.get('immune') for n in needs])

    def test_bleeding_is_no_cause_for_him(self):
        for immune in (True, False):
            self.swap(progress.stage, 'prepare', lambda *a: {'text': '', 'area_level': 80, 'penalty': None})
            self.swap(progress.stage, 'measure', lambda *a: {'stats': IMMUNE if immune else ORDINARY})
            self.swap(progress.stage, 'confirm', lambda *a: None)
            self.swap(progress.stage, 'judge', lambda *a: (None, [], []))
            got = progress.death({'build': 'made up', 'damage_types': ['physical'], 'hits': 'none', 'split': 'only over time', 'place': 'map', 'area_level': 80, 'debuffs': ['bleeding', 'corrupted blood']})
            cause = {c['id']: c for c in got['causes']}
            self.assertEqual('bleeding' in cause['over_time']['title'], not immune)
            self.assertEqual('suggests bleeding' in cause['over_time']['check'][0], not immune)
            self.assertEqual('past full life' in cause['corrupted_blood']['first_step'], not immune)
            self.assertEqual(any('immune to bleeding' in c['text'] for c in got['conflicts']), immune)
