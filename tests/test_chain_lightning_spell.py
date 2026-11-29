"""Chain Lightning (SRD, 6th level) — primary target plus leaping bolts.

Oracle (both editions): one bolt arcs to a primary target; then up to
three bolts leap from that target to other targets, each within 30 feet
of the FIRST target, one bolt per target; DEX save, 10d8 lightning (half
on success); +1 additional bolt per slot level above 6th.
"""
import random
import unittest
from unittest import mock
from unittest.mock import patch

from natural20.actions.spell_action import SpellAction
from natural20.battle import Battle
from natural20.die_roll import DieRoll
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.spell.extensions.save_check import SaveCheck
from natural20.spell.wizard_spells import ChainLightningSpell
from natural20.utils.spell_loader import load_spell_class


class _MockSaveRoll:
    def __init__(self, total):
        self._total = total

    def result(self):
        return self._total

    def __lt__(self, other):
        return self._total < other


class ChainLightningSpellTestCase(unittest.TestCase):
    def setUp(self):
        random.seed(7110)
        self.session = Session(root_path='tests/fixtures',
                               event_manager=EventManager())
        # Open 10x8 field so a 30-ft (6-square) jump ring fits with room
        # for an out-of-jump-range decoy.
        self.battle_map = Map(self.session, None, name='chain_test',
                              properties={'map': {'base': ['..........'
                                                           for _row in range(8)]}})
        self.battle = Battle(self.session, self.battle_map)
        self.caster = PlayerCharacter.load(self.session, 'high_elf_mage.yml')
        self.caster.properties['classes'] = {'wizard': 11}
        self.caster.properties['level'] = 11
        self.battle_map.add(self.caster, 0, 0)
        self.battle.add(self.caster, 'a', add_to_initiative=True)
        self.battle.start(combat_order=[self.caster])
        self.caster.reset_turn(self.battle)

    def _skelly(self, x, y, group='b'):
        npc = self.session.npc('skeleton', {'name': f'Skeleton {x},{y}'})
        self.battle_map.add(npc, x, y)
        self.battle.add(npc, group, add_to_initiative=True)
        return npc

    def _cast(self, primary, at_level=6):
        action = (SpellAction.build(self.session, self.caster)
                  ['next'](['chain_lightning', at_level]))
        action = action['next'](primary)
        action.at_level = at_level
        action.spellcasting_class = 'wizard'
        return action

    # ---- targeting ------------------------------------------------------
    def test_build_map_asks_only_for_primary_target(self):
        # The caster picks ONE primary target; the leaping bolts are
        # auto-selected by the engine (RAW: within 30 ft of the primary,
        # one bolt per target). The old num: 4 free multi-pick let users
        # select four unrelated targets and broke the confirm flow.
        spell = ChainLightningSpell(self.session, self.caster,
                                    'chain_lightning',
                                    self.session.load_spell('chain_lightning'))
        base = SpellAction.build(self.session, self.caster)
        step = spell.build_map(base['next'](['chain_lightning', 6]))
        param = step['param'][0]
        self.assertEqual(param['type'], 'select_target')
        self.assertEqual(param['num'], 1)
        self.assertEqual(param['range'], 150)

    def test_yaml_matches_srd_text(self):
        props = self.session.load_spell('chain_lightning')
        self.assertEqual(props['level'], 6)
        self.assertEqual(props['range'], 150)
        self.assertEqual(props['damage_type'], 'lightning')
        self.assertEqual(props['bolts'], 3)
        self.assertEqual(props['jump_range'], 30)
        self.assertIsNotNone(load_spell_class('ChainLightningSpell'))
        self.assertIn('30 feet', props['description'])
        self.assertIn('10d8', props['description'])

    # ---- bolt leaping (RAW constraints) ---------------------------------
    def test_bolts_leap_only_within_30ft_of_primary(self):
        # primary (8,6); three creatures inside its 30-ft (6-square) ring;
        # one creature 35+ ft from the primary (but close to the caster)
        # must NOT be bolted.
        skels, action = self._cast_and_events_for([
            (8, 6),   # primary
            (7, 6),   # 5 ft away
            (8, 4),   # 10 ft away
            (6, 5),   # 10 ft away
            (1, 4),   # 7 squares (35 ft) from the primary: out of range
        ])
        hit = {e['target'].entity_uid for e in self._damage_events(action)}
        self.assertEqual(hit, {s.entity_uid for s in skels[:4]})
        self.assertNotIn(skels[4].entity_uid, hit)

    def test_at_most_three_bolts_at_base_level(self):
        # Five creatures all in range: only 3 leap + the primary = 4 hits.
        skels, action = self._cast_and_events_for([
            (8, 6), (7, 6), (8, 4), (6, 5), (7, 4), (9, 4),
        ])
        hit = {e['target'].entity_uid for e in self._damage_events(action)}
        self.assertEqual(len(hit), 4)
        self.assertIn(skels[0].entity_uid, hit)  # primary always hit

    def test_higher_slot_adds_one_bolt_per_level(self):
        # Six creatures in range, cast at 7th level -> 4 leaps + primary.
        skels, action = self._cast_and_events_for([
            (8, 6), (7, 6), (8, 4), (6, 5), (7, 4), (9, 4), (9, 7),
        ], at_level=7)
        hit = {e['target'].entity_uid for e in self._damage_events(action)}
        self.assertEqual(len(hit), 5)

    def test_friendly_creatures_are_not_bolted(self):
        ally = self._skelly(7, 6, group='a')
        skels, action = self._cast_and_events_for([(8, 6), (8, 4), (6, 5)])
        hit = {e['target'].entity_uid for e in self._damage_events(action)}
        self.assertNotIn(ally.entity_uid, hit)

    # ---- saves / damage --------------------------------------------------
    @patch.object(DieRoll, 'roll')
    @patch.object(SaveCheck, 'make')
    def test_dexterity_save_half_damage(self, mock_save, mock_roll):
        mock_roll.return_value = DieRoll([5] * 10, 0, 6)
        primary = self._skelly(8, 6)
        near = self._skelly(7, 6)
        results = iter([
            mock.Mock(passed=False, roll=_MockSaveRoll(8)),   # primary fails
            mock.Mock(passed=True, roll=_MockSaveRoll(18)),   # near saves
        ])
        mock_save.side_effect = lambda *a, **k: next(results)
        action = self._cast(primary)
        action.resolve(self.session, self.battle_map, {'battle': self.battle})
        events = self._damage_events(action)
        self.assertEqual(len(events), 2)
        by_uid = {e['target'].entity_uid: e for e in events}
        self.assertTrue(by_uid[primary.entity_uid]['save_failed'])
        self.assertEqual(by_uid[primary.entity_uid]['damage'].result(), 50)
        self.assertFalse(by_uid[near.entity_uid]['save_failed'])
        self.assertEqual(by_uid[near.entity_uid]['damage'].result(), 25)
        for e in events:
            self.assertEqual(e['damage_type'], 'lightning')
        # Every save rolled was Dexterity.
        for call in mock_save.call_args_list:
            self.assertEqual(call.args[1], 'dexterity')

    def test_animation_payload_ships_chain_bolts_for_vfx(self):
        # 2D/3D renderers draw source -> primary -> each bolt square.
        from natural20.battle import action_animator
        skels, action = self._cast_and_events_for([(8, 6), (7, 6), (8, 4)])
        message = action_animator(action, self.battle)['message']
        self.assertEqual(message['special_effect'], 'chain_lightning')
        self.assertEqual(message['spell'], 'chain_lightning')
        self.assertEqual(message['target_pos'], [8, 6])
        self.assertEqual({tuple(sq) for sq in message['bolts']},
                         {(7, 6), (8, 4)})

    # ---- helpers ---------------------------------------------------------
    def _cast_and_events_for(self, positions, at_level=6):
        with patch.object(DieRoll, 'roll') as mock_roll, \
                patch.object(SaveCheck, 'make') as mock_save:
            mock_roll.return_value = DieRoll([5] * 10, 0, 6)
            mock_save.return_value = mock.Mock(passed=False,
                                               roll=_MockSaveRoll(8))
            skels = [self._skelly(x, y) for (x, y) in positions]
            action = self._cast(skels[0], at_level=at_level)
            action.resolve(self.session, self.battle_map,
                           {'battle': self.battle})
        return skels, action

    @staticmethod
    def _damage_events(action):
        return [r for r in action.result if r.get('type') == 'spell_damage']

    def test_spell_class_registered(self):
        self.assertIs(load_spell_class('ChainLightningSpell'),
                      ChainLightningSpell)


if __name__ == '__main__':
    unittest.main()
