"""Ammunition (SRD 5.1 p. 64 and SRD 5.2.1 p. 89)."""
from unittest.mock import patch

import pytest

from natural20.utils.unseen_targets import blind_attack_issue
from tests.test_attack_weapon_swap import Arena


def offered(arena, weapon):
    attacks = arena.pc._player_character_attack_actions(arena.session, arena.battle, auto_target=False)
    return any(a.using == weapon for a in attacks)


@pytest.mark.parametrize('ruleset', ['2014', '2024'])
@pytest.mark.parametrize('other', ['shield', 'rapier', 'dagger'])
def test_loading_a_hand_crossbow_needs_a_free_hand(ruleset, other):
    arena = Arena(ruleset, ['hand_crossbow', other], {'bolts': 2})
    assert not offered(arena, 'hand_crossbow')
    assert arena.issues(arena.attack('hand_crossbow')) == ['validation.attack.ammunition_hand']
    arena.pc.unequip(other)
    assert offered(arena, 'hand_crossbow')
    assert not arena.issues(arena.attack('hand_crossbow'))


def test_free_hand_check_includes_a_carried_crossbow():
    arena = Arena('2024', ['shield'], {'hand_crossbow': 1, 'bolts': 1})
    assert not offered(arena, 'hand_crossbow')
    assert arena.issues(arena.attack('hand_crossbow')) == ['validation.attack.ammunition_hand']
    arena.pc.unequip('shield')
    assert offered(arena, 'hand_crossbow')


def test_grappling_with_the_other_hand_prevents_loading():
    arena = Arena('2024', ['hand_crossbow'], {'bolts': 1})
    arena.pc.do_grapple(arena.ogre)
    assert not offered(arena, 'hand_crossbow')


def test_blind_attack_obeys_the_same_hand_rule():
    arena = Arena('2024', ['hand_crossbow', 'shield'], {'bolts': 2})
    with patch('natural20.utils.unseen_targets.enabled', return_value=True):
        issue = blind_attack_issue(arena.battle, arena.pc, arena.attack('hand_crossbow'), (1, 0))
    assert issue == 'validation.attack.ammunition_hand'


def test_last_shot_spent_after_selection_blocks_validation_and_resolution():
    arena = Arena('2024', ['longbow'], {'arrows': 1})
    shot = arena.attack('longbow')
    assert not arena.issues(shot)
    arena.run(arena.attack('longbow', natural=1))
    assert arena.carried('arrows') == 0
    assert not offered(arena, 'longbow')
    assert arena.issues(shot) == ['validation.attack.no_ammunition']
    shot.result = [{'type': 'attack'}]
    shot.resolve(arena.session, arena.map, {'battle': arena.battle})
    assert shot.result == []


def test_cannot_draw_a_weapon_and_fire_with_no_bolts():
    arena = Arena('2024', [], {'hand_crossbow': 1})
    shot = arena.attack('hand_crossbow')
    shot.resolve(arena.session, arena.map, {'battle': arena.battle})
    assert not shot.result
    assert arena.held() == []


@pytest.mark.parametrize('weapon,ammo', [('light_crossbow', 'bolts'), ('longbow', 'arrows')])
def test_two_handed_weapons_can_load_with_both_hands(weapon, ammo):
    arena = Arena('2024', [weapon], {ammo: 2})
    assert offered(arena, weapon)
    arena.run(arena.attack(weapon))
    assert arena.carried(ammo) == 1
