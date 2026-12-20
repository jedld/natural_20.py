"""The damage preview must use the same hands as the attack roll.

SRD 5.2.1 pp. 90, 177 (Versatile, Attack action).
SRD 5.1 pp. 24, 91 (Dueling, object interaction).
"""
import pytest

from natural20.actions.attack_action import AttackAction
from natural20.event_manager import EventManager
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.utils.weapon_swap import draw_weapon


def fighter_attack(weapon, equipped, dueling=False):
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    pc = PlayerCharacter.load(session, 'high_elf_fighter.yml', {
        'equipped': list(equipped),
        'inventory': [{'type': weapon, 'qty': 1}] if weapon not in equipped else [],
    })
    has_feature = pc.class_feature
    pc.class_feature = lambda f: dueling if f == 'dueling' else has_feature(f)
    action = AttackAction(session, pc, 'attack', {})
    action.using = weapon
    return action


def damage(action):
    return action.get_weapon_info({})[3]


@pytest.mark.parametrize('equipped,die', [(['shield'], '1d8'), (['rapier'], '1d8'), ([], '1d10')])
def test_preview_of_versatile_weapon_matches_the_equipped_attack(equipped, die):
    action = fighter_attack('longsword', equipped)
    preview, label = damage(action), action.label()
    assert action.source.properties['equipped'] == equipped
    assert draw_weapon(action) == 'longsword'
    assert damage(action).startswith(die)
    assert preview == damage(action)
    assert preview in label


@pytest.mark.parametrize('weapon,equipped', [('rapier', ['longsword']), ('greatclub', [])])
def test_preview_of_draw_does_not_add_dueling(weapon, equipped):
    action = fighter_attack(weapon, equipped, dueling=True)
    preview = damage(action)
    assert draw_weapon(action) == weapon
    assert preview == damage(action)


@pytest.mark.parametrize('weapon,equipped,bonus', [
    ('longsword', ['longsword'], 0),  # the engine chooses the two-handed die
    ('longsword', ['longsword', 'shield'], 2),
    ('unarmed_attack', ['rapier'], 0),
    ('rapier', ['rapier'], 2),
])
def test_dueling_applies_only_to_the_melee_weapon_used_in_one_hand(weapon, equipped, bonus):
    action = fighter_attack(weapon, equipped, dueling=True)
    with_style = damage(action)
    action.source.class_feature = lambda f: False
    plain = damage(action)
    assert with_style.split('+')[0] == plain.split('+')[0]
    assert int(with_style.split('+')[1]) == int(plain.split('+')[1]) + bonus
