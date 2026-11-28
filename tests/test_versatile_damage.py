"""Thrown versatile weapons always use the one-handed damage die.

SRD 5.2.1 (Versatile, p.90): the bigger die applies "when used with two
hands to make a melee attack" — a thrown Spear is 1d6, never 1d8, even
with the off hand free (issue #6 follow-up, Nov-29 report).
"""

import unittest

from natural20.actions.attack_action import AttackAction
from natural20.event_manager import EventManager
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.weapons import damage_modifier


class ThrownVersatileWeaponTest(unittest.TestCase):
    def setUp(self):
        self.session = Session(root_path='tests/fixtures',
                               event_manager=EventManager())
        self.fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        self.fighter.properties['equipped'] = []  # empty hands: off hand free
        self.assertEqual(0.0, self.fighter.used_hand_slots())
        self.spear = self.session.load_weapon('spear')
        self.assertIn('versatile', self.spear.get('properties', []))
        self.assertIn('thrown', self.spear.get('properties', []))

    def test_two_handed_melee_uses_versatile_die(self):
        # Sanity: with the off hand free, the MELEE attack gets the 1d8.
        self.assertTrue(damage_modifier(self.fighter, self.spear).startswith('1d8'))

    def test_thrown_attack_uses_one_handed_die(self):
        roll = damage_modifier(self.fighter, self.spear, thrown=True)
        self.assertTrue(roll.startswith('1d6'), roll)

    def test_attack_action_resolve_path_uses_one_handed_die(self):
        # The real resolve/label path must carry `thrown` into the damage
        # helper too, not just direct helper calls.
        action = AttackAction(self.session, self.fighter, 'attack', {})
        action.using = 'spear'
        action.thrown = True
        _weapon, _name, _mod, damage_roll, _ammo = action.get_weapon_info({})
        self.assertTrue(str(damage_roll).startswith('1d6'), damage_roll)
        action.thrown = False
        _weapon, _name, _mod, damage_roll, _ammo = action.get_weapon_info({})
        self.assertTrue(str(damage_roll).startswith('1d8'), damage_roll)


if __name__ == '__main__':
    unittest.main()
