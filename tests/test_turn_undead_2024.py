"""Turn Undead per SRD 5.2.1 (issue #14): Frightened + flee + turn riders,
ends on damage / cleric Incapacitated / cleric death; no 2014 Destroy
Undead cap under 5e-2024. 2014 keeps the same fear spine (Dash allowed) and
keeps the destroy cap."""

import random

from natural20.actions.turn_undead_action import TurnUndeadAction
from natural20.battle import Battle
from natural20.die_roll import DieRoll
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.npc import Npc
from natural20.player_character import PlayerCharacter
from natural20.ruleset.factory import get_ruleset
from natural20.session import Session
from natural20.utils import fear as fear_util


def _failing_save(npc):
    """Pin the Wisdom save to a guaranteed failure."""
    npc.save_throw = lambda *a, **k: DieRoll.roll('2')


def _setup(ruleset):
    random.seed(7000)
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset(ruleset)
    battle_map = Map(session, "battle_sim")
    battle = Battle(session, battle_map)
    cleric = PlayerCharacter.load(session, "dwarf_cleric.yml")
    skeleton = Npc.load(session, "npcs/skeleton.yml")
    battle.add(cleric, "a", position="spawn_point_1")
    battle.add(skeleton, "b", position="spawn_point_3")
    battle.start(combat_order=[cleric, skeleton])
    cleric.reset_turn(battle)
    _failing_save(skeleton)
    return session, battle, cleric, skeleton


def _turn(battle, cleric, skeleton):
    action = TurnUndeadAction.build(cleric.session, cleric)
    action.resolve(cleric.session, battle.map_for(cleric), {"battle": battle})
    battle.commit(action)
    return action


def test_2024_turned_gets_fear_riders_and_no_reaction():
    session, battle, cleric, skeleton = _setup("5e-2024")
    _turn(battle, cleric, skeleton)

    entry = fear_util._table(skeleton).get(cleric.entity_uid)
    assert entry is not None, "expected a source-linked fear entry"
    assert entry.get('must_flee') and entry.get('ends_on_damage')
    assert entry.get('spends_turn_fleeing')
    assert entry.get('no_dash'), "2024 Incapacitated: no Dash, movement-only flee"
    assert entry.get('blocks_reaction')
    assert entry.get('end_if_source_incapacitated')
    assert 'frightened' in skeleton.statuses
    assert not skeleton.has_reaction(battle)


def test_2014_turned_flees_but_may_dash_and_destroy_cap_applies():
    session, battle, cleric, skeleton = _setup("5e-2014")
    cleric.cleric_level = 8  # SRD 5.1: CR 1 undead destroyed at cleric 8+
    action = TurnUndeadAction.build(cleric.session, cleric)
    action.resolve(cleric.session, battle.map_for(cleric), {"battle": battle})
    destroyed = [r for r in action.result if r.get('type') == 'turn_undead']
    assert any(r.get('destroyed') for r in destroyed), \
        "SRD 5.1 Destroy Undead should destroy the CR 1/4 skeleton"


def test_2024_has_no_destroy_option():
    session, battle, cleric, skeleton = _setup("5e-2024")
    cleric.cleric_level = 8
    action = TurnUndeadAction.build(cleric.session, cleric)
    action.resolve(cleric.session, battle.map_for(cleric), {"battle": battle})
    turned = [r for r in action.result if r.get('type') == 'turn_undead']
    assert turned and not any(r.get('destroyed') for r in turned)
    battle.commit(action)
    assert not skeleton.dead()
    entry = fear_util._table(skeleton).get(cleric.entity_uid)
    assert entry is not None and entry.get('no_dash'), \
        "the 2024 turned model still sets its riders"


def test_damage_ends_the_turn_effect():
    session, battle, cleric, skeleton = _setup("5e-2024")
    _turn(battle, cleric, skeleton)
    assert 'frightened' in skeleton.statuses

    skeleton.take_damage(2, battle=battle)

    assert 'frightened' not in skeleton.statuses
    assert fear_util._table(skeleton).get(cleric.entity_uid) is None
    assert skeleton.has_reaction(battle)


def test_source_incapacitation_and_death_end_the_effect():
    session, battle, cleric, skeleton = _setup("5e-2024")
    _turn(battle, cleric, skeleton)
    assert fear_util.turn_spent_fleeing(skeleton)

    cleric.statuses.append('incapacitated')
    assert fear_util.active_fear_sources(skeleton) == []
    assert 'frightened' not in skeleton.statuses
    assert skeleton.has_reaction(battle)

    # The cleric recovers; re-turn, then kill the cleric: dead-source pruning
    # (pre-existing) covers "or if you die".
    _turn(battle, cleric, skeleton)
    cleric.statuses.remove('incapacitated')
    assert fear_util.turn_spent_fleeing(skeleton)
    cleric.attributes['hp'] = 0
    cleric.statuses.append('dead')
    assert fear_util.active_fear_sources(skeleton) == []


def test_frightened_immunity_keeps_the_turn_without_the_condition():
    # SRD 5.2.1 p. 37: the turn gives Frightened *and* Incapacitated, and the
    # creature tries to move away. Immunity removes only the Frightened part.
    session, battle, cleric, skeleton = _setup("5e-2024")
    skeleton.condition_immunities = list(skeleton.condition_immunities) + ['frightened']
    _turn(battle, cleric, skeleton)
    assert 'frightened' not in skeleton.statuses
    entry = fear_util._table(skeleton).get(cleric.entity_uid)
    assert entry is not None and entry.get('condition') is False
    assert fear_util.turn_spent_fleeing(skeleton)
    assert not skeleton.has_reaction(battle)


def test_controller_turn_riders():
    from natural20.generic_controller import GenericController
    session, battle, cleric, skeleton = _setup("5e-2024")
    _turn(battle, cleric, skeleton)

    controller = GenericController(session)
    # The turned creature's turn is spent fleeing: no action of its own.
    assert controller.select_action(battle, skeleton, []) is None
    assert fear_util.turn_spent_fleeing(skeleton)
    assert fear_util.flee_forbids_dash(skeleton)
