"""Attack rolls against Unconscious, Petrified and Prone targets.

SRD 5.2.1 Rules Glossary, the same in SRD 5.1:
- Petrified (p. 186) and Unconscious (p. 191): "Attack rolls against you
  have Advantage."
- Prone (p. 186): "An attack roll against you has Advantage if the attacker
  is within 5 feet of you. Otherwise, that attack roll has Disadvantage."
  Distance decides, for melee and ranged attacks alike; the attack type is
  only a fallback when there is no map to measure on.
"""
import random

import pytest

from natural20.actions.attack_action import AttackAction
from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.ruleset import get_ruleset
from natural20.session import Session
from natural20.utils.action_builder import autobuild
from natural20.weapons import compute_advantages_and_disadvantages, target_advantage_condition

EDITIONS = ('5e-2014', '5e-2024')
WHIP = {'name': 'Whip', 'type': 'melee_attack', 'range': 10, 'damage': '1d4',
        'damage_type': 'slashing', 'properties': ['finesse', 'reach']}
FIRE_BOLT = {'name': 'Fire Bolt', 'type': 'ranged_spell_attack', 'range': 120}


def _duel(target_x, edition='5e-2014'):
    """A fighter at (0, 0) and a hostile fighter at (target_x, 0)."""
    random.seed(7000)
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    session.ruleset = get_ruleset(edition)
    bmap = Map(session, 'maps/empty_map')
    battle = Battle(session, bmap)
    attacker = PlayerCharacter.load(session, 'high_elf_fighter.yml', {'name': 'Attacker'})
    foe = PlayerCharacter.load(session, 'high_elf_fighter.yml', {'name': 'Foe'})
    bmap.add(attacker, 0, 0)
    bmap.add(foe, target_x, 0)
    battle.add(attacker, 'a', add_to_initiative=True)
    battle.add(foe, 'b', add_to_initiative=True)
    battle.start(combat_order=[attacker, foe])
    attacker.reset_turn(battle)
    return session, battle, attacker, foe


def _knock_out(foe):
    foe.attributes['hp'] = 0
    foe.make_unconscious()  # also Prone (SRD 5.2.1 p. 191, "Inert")


def _reasons(session, battle, attacker, foe, weapon, **kwargs):
    return compute_advantages_and_disadvantages(session, attacker, foe, weapon, battle=battle,
                                                consume_masteries=False, **kwargs)


@pytest.mark.parametrize('edition', EDITIONS)
def test_unconscious_target_gives_advantage(edition):
    session, battle, attacker, foe = _duel(1, edition)
    _knock_out(foe)
    advantage, _ = _reasons(session, battle, attacker, foe, 'rapier')
    assert 'target_unconscious' in advantage


@pytest.mark.parametrize('edition', EDITIONS)
def test_ranged_attack_on_distant_unconscious_target_is_a_straight_roll(edition):
    # Unconscious gives Advantage, Prone at 25 ft gives Disadvantage: they cancel.
    session, battle, attacker, foe = _duel(5, edition)
    _knock_out(foe)
    mod, (advantage, disadvantage) = target_advantage_condition(
        session, attacker, foe, 'longbow', battle=battle, consume_masteries=False)
    assert 'target_unconscious' in advantage
    assert 'target_is_prone_range' in disadvantage
    assert mod == 0


@pytest.mark.parametrize('edition', EDITIONS)
def test_petrified_target_gives_advantage(edition):
    session, battle, attacker, foe = _duel(1, edition)
    foe.statuses.append('petrified')
    mod, (advantage, _) = target_advantage_condition(
        session, attacker, foe, 'rapier', battle=battle, consume_masteries=False)
    assert 'target_petrified' in advantage
    assert mod == 1


def test_attack_on_petrified_target_is_rolled_with_advantage():
    session, battle, attacker, foe = _duel(1)
    foe.statuses.append('petrified')
    # The fixture fighter's equipped melee weapon.
    action = autobuild(session, AttackAction, attacker, battle, match=[foe, 'vicious_rapier'])[0]
    battle.action(action)
    rolled = [item for item in action.result if item.get('adv_info') is not None]
    assert rolled, action.result
    assert rolled[0]['advantage_mod'] == 1
    assert 'target_petrified' in rolled[0]['adv_info'][0]


@pytest.mark.parametrize('weapon,thrown', [('longbow', False), ('dagger', True), (FIRE_BOLT, False)],
                         ids=['longbow', 'thrown_dagger', 'fire_bolt'])
def test_ranged_attack_from_5ft_on_prone_target_has_advantage(weapon, thrown):
    session, battle, attacker, foe = _duel(1)
    foe.do_prone()
    advantage, disadvantage = _reasons(session, battle, attacker, foe, weapon, thrown=thrown)
    assert 'target_is_prone' in advantage
    assert 'target_is_prone_range' not in disadvantage
    # The separate close-combat rule still applies: the prone foe is awake.
    assert 'ranged_with_enemy_in_melee' in disadvantage


def test_reach_attack_from_10ft_on_prone_target_has_disadvantage():
    session, battle, attacker, foe = _duel(2)
    foe.do_prone()
    advantage, disadvantage = _reasons(session, battle, attacker, foe, dict(WHIP))
    assert 'target_is_prone_range' in disadvantage
    assert 'target_is_prone' not in advantage


def test_planned_position_decides_for_previews():
    # The AI scores an attack from the square it would move to (source_pos).
    session, battle, attacker, foe = _duel(5)
    foe.do_prone()
    advantage, disadvantage = _reasons(session, battle, attacker, foe, 'longbow', source_pos=(4, 0))
    assert 'target_is_prone' in advantage
    assert 'target_is_prone_range' not in disadvantage


@pytest.mark.parametrize('target_x,weapon,thrown,expected', [
    (1, 'rapier', False, 'advantage'),
    (5, 'longbow', False, 'disadvantage'),
    (5, 'dagger', True, 'disadvantage'),
])
def test_unchanged_cases(target_x, weapon, thrown, expected):
    session, battle, attacker, foe = _duel(target_x)
    foe.do_prone()
    advantage, disadvantage = _reasons(session, battle, attacker, foe, weapon, thrown=thrown)
    if expected == 'advantage':
        assert 'target_is_prone' in advantage and 'target_is_prone_range' not in disadvantage
    else:
        assert 'target_is_prone_range' in disadvantage and 'target_is_prone' not in advantage


@pytest.mark.parametrize('weapon,thrown,expected', [
    ('rapier', False, 'advantage'),
    ('longbow', False, 'disadvantage'),
    ('dagger', True, 'disadvantage'),
])
def test_without_a_map_the_attack_type_decides(weapon, thrown, expected):
    session, _battle, attacker, foe = _duel(3)
    foe.do_prone()
    advantage, disadvantage = _reasons(session, None, attacker, foe, weapon, thrown=thrown)
    if expected == 'advantage':
        assert 'target_is_prone' in advantage and 'target_is_prone_range' not in disadvantage
    else:
        assert 'target_is_prone_range' in disadvantage and 'target_is_prone' not in advantage


@pytest.mark.parametrize('edition', EDITIONS)
@pytest.mark.parametrize('distance,weapon', [(1, 'rapier'), (5, 'longbow'), (5, FIRE_BOLT)])
def test_poison_penalizes_attacks_by_the_poisoned_creature(edition, distance, weapon):
    # SRD 5.1 p. 359 and SRD 5.2.1 p. 186, Poisoned.
    session, battle, attacker, foe = _duel(distance, edition)

    def modifier():
        return target_advantage_condition(session, attacker, foe, weapon, battle=battle,
                                          consume_masteries=False)[0]

    assert modifier() == 0
    foe.statuses.append('poisoned')
    assert modifier() == 0
    attacker.statuses.append('poisoned')
    assert modifier() == -1
    foe.statuses.remove('poisoned')
    assert modifier() == -1


@pytest.mark.parametrize('edition', EDITIONS)
def test_poisoned_attacker_rolls_with_disadvantage(edition):
    session, battle, attacker, foe = _duel(1, edition)
    attacker.statuses.append('poisoned')
    action = autobuild(session, AttackAction, attacker, battle, match=[foe, 'vicious_rapier'])[0]
    battle.action(action)
    rolled = next(item for item in action.result if item.get('adv_info') is not None)
    assert rolled['advantage_mod'] == -1
    assert 'poisoned' in rolled['adv_info'][1]
