"""Sneak Attack support, SRD 5.1 p. 39 and SRD 5.2.1 pp. 61-62."""
import unittest
from unittest.mock import patch

from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.ruleset.factory import get_ruleset
from natural20.session import Session


class SneakAttackSupportTest(unittest.TestCase):
    def setUp(self):
        self.session = Session(root_path='tests/fixtures', event_manager=EventManager())
        self.session.ruleset = get_ruleset('5e-2024')
        self.map = Map(self.session, 'maps/empty_map')
        self.battle = Battle(self.session, self.map)
        self.rogue = PlayerCharacter.load(self.session, 'halfling_rogue.yml')
        self.ally = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        self.target = self.session.npc('goblin')
        for creature, group, x in [(self.rogue, 'a', 1), (self.ally, 'a', 5), (self.target, 'b', 4)]:
            self.map.add(creature, x, 2)
            self.battle.add(creature, group, add_to_initiative=True)
        self.battle.start(combat_order=[self.rogue, self.ally, self.target])
        self.rogue.reset_turn(self.battle)
        self.bow = self.session.load_weapon('shortbow')

    def check(self, **kwargs):
        return self.rogue.can_sneak_attack(self.battle, self.target, self.bow, **kwargs)

    def test_support_works_once_per_turn_and_never_through_disadvantage(self):
        self.assertTrue(self.check())
        self.assertFalse(self.check(disadvantage=True))
        self.rogue.mark_sneak_attack_used(self.battle)
        self.assertFalse(self.check(advantage=True))
        self.battle.current_turn_index = 1
        self.assertTrue(self.check())

    def test_ten_foot_reach_is_not_five_feet(self):
        self.map.move_to(self.ally, 4, 4, self.battle)
        with patch.object(self.ally, 'melee_distance', return_value=10):
            self.assertFalse(self.check())
            self.assertTrue(self.check(advantage=True))

    def test_incapacitated_but_conscious_ally_does_not_count(self):
        self.ally.statuses.append('incapacitated')
        self.assertTrue(self.ally.conscious())
        self.assertFalse(self.check())

    def test_target_need_not_see_the_ally(self):
        with patch.object(self.map, 'can_see', return_value=False):
            self.assertTrue(self.check())

    def test_ally_need_not_have_a_melee_weapon(self):
        with patch.object(self.ally, 'melee_distance', return_value=0):
            self.assertTrue(self.check())

    def test_2014_accepts_another_enemy_2024_requires_an_ally(self):
        self.battle.entity_state_for(self.ally)['group'] = 'third'
        self.battle.opposing_groups = {'a': ['b'], 'b': ['a', 'third'], 'third': ['b']}
        self.assertTrue(self.battle.opposing(self.target, self.ally))
        self.assertFalse(self.battle.allies(self.rogue, self.ally))
        self.assertFalse(self.check())
        self.session.ruleset = get_ruleset('5e-2014')
        self.assertTrue(self.check())
        self.ally.statuses.append('stunned')
        self.assertFalse(self.check())

    def test_rogue_cannot_provide_own_support(self):
        self.map.move_to(self.rogue, 3, 2, self.battle)
        self.map.move_to(self.ally, 4, 5, self.battle)
        self.assertFalse(self.check())
