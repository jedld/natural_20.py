"""JsonRenderer pov_relation: ally/enemy relation for the minimap dots.

Covers the PvP case that motivated it: opposing player characters must read
as 'enemy' (red on the minimap), not fall back to ally-green.
"""

import unittest

from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.web.json_renderer import JsonRenderer


def make_pc(session, uid, group=None):
    pc = PlayerCharacter(session, {
        'name': uid, 'entity_uid': uid, 'race': 'human',
        'classes': {'fighter': 1}, 'level': 1,
        'max_hp': 10, 'hp': 10, 'hit_die': 'd10',
        'ability': {'str': 10, 'dex': 10, 'con': 10, 'int': 10, 'wis': 10, 'cha': 10},
        'token': ['F'],
    })
    if group is not None:
        pc.group = group
    return pc


class FakeNpc:
    def __init__(self, uid, group=None):
        self.entity_uid = uid
        if group is not None:
            self.group = group

    def is_npc(self):
        return True


class TestPovRelation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = Session(root_path='tests/fixtures', event_manager=EventManager())

    def _renderer(self, battle=None):
        battle_map = Map(self.session, 'battle_sim')
        battle_map.session = self.session
        return JsonRenderer(battle_map, battle=battle)

    def test_out_of_combat_pc_vs_pc_no_group_is_ally(self):
        renderer = self._renderer()
        pov = make_pc(self.session, 'alice')
        other = make_pc(self.session, 'bob')
        self.assertEqual(renderer._pov_relation_for(pov, [pov]), 'self')
        self.assertEqual(renderer._pov_relation_for(other, [pov]), 'ally')

    def test_out_of_combat_pc_viewing_npc_is_enemy(self):
        renderer = self._renderer()
        pov = make_pc(self.session, 'alice')
        npc = FakeNpc('goblin')
        self.assertEqual(renderer._pov_relation_for(npc, [pov]), 'enemy')

    def test_opposing_pcs_with_groups_are_enemies(self):
        """PvP: team a POV viewing a team b PC must be 'enemy'."""
        renderer = self._renderer()
        pov = make_pc(self.session, 'alice', group='a')
        rival = make_pc(self.session, 'rival', group='b')
        self.assertEqual(renderer._pov_relation_for(rival, [pov]), 'enemy')

    def test_same_group_pcs_are_allies(self):
        renderer = self._renderer()
        pov = make_pc(self.session, 'alice', group='a')
        mate = make_pc(self.session, 'mate', group='a')
        self.assertEqual(renderer._pov_relation_for(mate, [pov]), 'ally')

    def test_battle_opposing_groups_win(self):
        battle_map = Map(self.session, 'battle_sim')
        battle_map.session = self.session
        battle = Battle(self.session, battle_map)
        pov = make_pc(self.session, 'alice')
        rival = make_pc(self.session, 'rival')
        battle.add(pov, 'a', position=[0, 0], add_to_initiative=False)
        battle.add(rival, 'b', position=[1, 0], add_to_initiative=False)
        battle.opposing_groups.setdefault('a', []).append('b')
        battle.opposing_groups.setdefault('b', []).append('a')
        renderer = JsonRenderer(battle_map, battle=battle)
        self.assertEqual(renderer._pov_relation_for(rival, [pov]), 'enemy')
        self.assertEqual(renderer._pov_relation_for(pov, [pov]), 'self')

    def test_no_pov_returns_none(self):
        renderer = self._renderer()
        other = make_pc(self.session, 'bob')
        self.assertIsNone(renderer._pov_relation_for(other, None))
        self.assertIsNone(renderer._pov_relation_for(other, []))


if __name__ == '__main__':
    unittest.main()
