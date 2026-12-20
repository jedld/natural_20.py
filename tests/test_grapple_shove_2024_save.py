"""Tests for 5e-2024 Grapple/Shove STR/DEX saving throw, Incapacitated auto-fail
distinction, free-hand check, and OA Unarmed Strike slot consumption (SRD 5.2.1 pp. 182, 184, 190)."""
import random
from unittest import mock

import pytest
from natural20.session import Session
from natural20.event_manager import EventManager
from natural20.ruleset.factory import get_ruleset
from natural20.map import Map
from natural20.battle import Battle
from natural20.player_character import PlayerCharacter
from natural20.actions.grapple_action import GrappleAction
from natural20.actions.shove_action import ShoveAction, auto_fails_str_dex_save


def _make_pair(ruleset="5e-2024", seed=7):
    random.seed(seed)
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset(ruleset)
    bmap = Map(session, "maps/empty_map")
    fighter = PlayerCharacter.load(session, "high_elf_fighter.yml", {"equipped": ["rapier"]})
    target = PlayerCharacter.load(session, "human_bard.yml")
    battle = Battle(session, bmap)
    battle.add(fighter, "a", position=(1, 1), token="F")
    battle.add(target, "b", position=(2, 1), token="T")
    battle.start(combat_order=[fighter, target])
    return session, bmap, battle, fighter, target


def test_grapple_2024_uses_defender_save_dc_not_contest():
    session, bmap, battle, fighter, target = _make_pair("5e-2024", seed=11)
    act = GrappleAction(session, fighter, "grapple")
    act.target = target
    act.resolve(session, bmap, {"battle": battle, "target": target})
    item = act.result[0]
    expected_dc = 8 + int(fighter.str_mod()) + int(fighter.proficiency_bonus())
    assert item["save_dc"] == expected_dc
    assert item["source_roll"] is None
    assert item["target_roll"] is not None


def test_incapacitated_alone_does_not_auto_fail_under_2024_but_paralyzed_does():
    session, bmap, battle, fighter, target = _make_pair("5e-2024", seed=13)
    target.statuses.append("incapacitated")
    assert not auto_fails_str_dex_save(target, session)

    act = ShoveAction(session, fighter, "shove")
    act.target = target
    act.resolve(session, bmap, {"battle": battle, "target": target})
    assert act.result[0]["target_roll"] is not None

    target.statuses.append("paralyzed")
    assert auto_fails_str_dex_save(target, session)
    act2 = ShoveAction(session, fighter, "shove")
    act2.target = target
    act2.resolve(session, bmap, {"battle": battle, "target": target})
    assert act2.result[0]["success"] is True
    assert act2.result[0]["target_roll"] is None


def test_incapacitated_preserves_2014_auto_fail():
    session, _, _, _, target = _make_pair("5e-2014", seed=13)
    target.statuses.append("incapacitated")
    assert auto_fails_str_dex_save(target, session) is True


def test_grapple_oa_consumes_reaction_not_action():
    session, bmap, battle, fighter, target = _make_pair("5e-2024", seed=17)
    actions_before = fighter.total_actions(battle)
    assert fighter.has_reaction(battle)
    act = GrappleAction(session, fighter, "grapple")
    act.target = target
    act.as_reaction = True
    act.resolve(session, bmap, {"battle": battle, "target": target})
    GrappleAction.apply(battle, act.result[0], session)
    assert fighter.total_actions(battle) == actions_before
    assert not fighter.has_reaction(battle)


def test_battle_valid_targets_supports_grapple_and_shove_range_5():
    session, bmap, battle, fighter, target = _make_pair("5e-2024", seed=19)
    act = ShoveAction(session, fighter, "shove")
    targets = battle.valid_targets_for(fighter, act)
    assert target in targets


@pytest.mark.parametrize('ruleset', ['5e-2014', '5e-2024'])
def test_full_hands_cannot_resolve_a_grapple(ruleset):
    session, bmap, battle, fighter, target = _make_pair(ruleset)
    fighter.properties['equipped'] = ['longsword', 'shield']
    act = GrappleAction(session, fighter, 'grapple')
    act.target = target
    act.resolve(session, bmap, {'battle': battle})
    assert not act.result
    assert not GrappleAction.can(fighter, battle)
    act.validate(bmap, battle=battle)
    assert 'validation.grapple.no_free_hand' in act.errors


@pytest.mark.parametrize('ruleset', ['5e-2014', '5e-2024'])
def test_recheck_the_grapplers_reach_before_resolving(ruleset):
    session, bmap, battle, fighter, target = _make_pair(ruleset)
    act = GrappleAction(session, fighter, 'grapple')
    act.target = target
    act.resolve(session, bmap, {'battle': battle})
    assert act.result
    bmap.move_to(target, 3, 1, battle)
    act.resolve(session, bmap, {'battle': battle})
    assert not act.result
    act.validate(bmap, battle=battle)
    assert 'validation.targeting.out_of_range' in act.errors
    bmap.move_to(target, 2, 1, battle)
    act.validate(bmap, battle=battle)
    assert not act.errors


def test_grapple_menu_keeps_separate_targets():
    session, _, _, fighter, target = _make_pair()
    step = GrappleAction.build(session, fighter)
    first = step['next'](target)
    another = step['next'](fighter)
    assert first is not another
    assert first.target is target
    assert step['param'][0]['exclude_self']


def test_2014_grapple_contest_tie_preserves_the_status_quo():
    session, bmap, battle, fighter, target = _make_pair('5e-2014')
    act = GrappleAction(session, fighter, 'grapple')
    act.target = target
    tie = mock.Mock()
    tie.result.return_value = 15
    with mock.patch.object(fighter, 'athletics_check', return_value=tie), \
         mock.patch.object(target, 'athletics_check', return_value=tie), \
         mock.patch.object(target, 'acrobatics_check', return_value=tie):
        act.resolve(session, bmap, {'battle': battle})
    assert not act.result[0]['success']


def test_2024_ally_may_choose_a_defender_save():
    session, bmap, battle, fighter, target = _make_pair()
    act = GrappleAction(session, fighter, 'grapple')
    act.target = target
    controller = mock.Mock()
    controller.select_reaction.return_value = 'dexterity'
    with mock.patch.object(battle, 'opposing', return_value=False), \
         mock.patch.object(battle, 'controller_for', return_value=controller):
        act.resolve(session, bmap, {'battle': battle})
    assert act.result[0]['target_roll'] is not None
    assert controller.select_reaction.call_args.args[-1]['kind'] == 'grapple'


@pytest.mark.parametrize('action_type', [GrappleAction, ShoveAction])
def test_unarmed_maneuver_cannot_target_self(action_type):
    session, bmap, battle, fighter, _ = _make_pair()
    act = action_type(session, fighter, 'grapple' if action_type is GrappleAction else 'shove')
    act.target = fighter
    act.resolve(session, bmap, {'battle': battle})
    assert not act.result
    act.validate(bmap, battle=battle)
    assert 'validation.targeting.self' in act.errors
