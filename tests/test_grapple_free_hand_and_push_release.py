"""Grapple bookkeeping under 5e-2024 (SRD 5.2.1 p. 182, "Grappling").

* "One Grapple per Hand. A creature must have a hand free to grapple another
  creature": the free-hand check counts the creatures the grappler holds, not
  the creatures holding it.
* "The condition also ends if ... the distance between the Grappled target and
  the grappler exceeds the grapple's range": a forced move (shove,
  Thunderwave, Repelling Blast) that carries either creature out of range ends
  the grapple when the move lands, not at the next turn start.
"""
import random

from natural20.actions.grapple_action import GrappleAction
from natural20.actions.shove_action import ShoveAction, has_free_hand
from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.ruleset.factory import get_ruleset
from natural20.session import Session


def _setup(seed=7):
    """A 2024 fighter (rapier, longbow, shield: no free hand) at (1, 1) and a
    2024 bard (one rapier: one free hand) at (2, 1)."""
    random.seed(seed)
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset("5e-2024")
    bmap = Map(session, "maps/empty_map")
    fighter = PlayerCharacter.load(session, "high_elf_fighter.yml")
    bard = PlayerCharacter.load(session, "human_bard.yml")
    battle = Battle(session, bmap)
    battle.add(fighter, "a", position=(1, 1), token="F")
    battle.add(bard, "b", position=(2, 1), token="B")
    battle.start(combat_order=[bard, fighter])
    bard.reset_turn(battle)
    fighter.reset_turn(battle)
    return session, bmap, battle, fighter, bard


def _assert_free(grappler, target):
    assert target not in grappler.grappling_targets()
    assert grappler not in target.grapples
    assert "grappled" not in target.statuses


def test_a_held_creature_occupies_the_grapplers_hand():
    _, _, battle, fighter, bard = _setup()
    assert bard.used_hand_slots() == 1  # the rapier
    assert has_free_hand(bard)
    assert GrappleAction.can(bard, battle)

    # The bard grapples the fighter with its free hand: no hand is left for a
    # second grapple.
    fighter.do_grappled_by(bard)
    assert bard.grappling_targets() == [fighter]
    assert not has_free_hand(bard)
    assert not GrappleAction.can(bard, battle)


def test_being_grappled_does_not_occupy_a_hand():
    _, _, battle, fighter, bard = _setup()
    # The fighter grapples the bard. The bard's own free hand is untouched.
    bard.do_grappled_by(fighter)
    assert bard.grapples == [fighter]
    assert not bard.is_grappling()
    assert has_free_hand(bard)
    assert GrappleAction.can(bard, battle)


def test_pushing_the_target_out_of_reach_ends_the_grapple_at_once():
    _, bmap, battle, fighter, bard = _setup()
    bard.do_grappled_by(fighter)
    assert fighter.grappling_targets() == [bard]

    assert bmap.forced_move_to(bard, 4, 1, battle)  # 15 ft from the fighter
    _assert_free(fighter, bard)


def test_pushing_the_grappler_out_of_reach_ends_the_grapple_at_once():
    _, bmap, battle, fighter, bard = _setup()
    bard.do_grappled_by(fighter)

    assert bmap.forced_move_to(fighter, 0, 1, battle)  # 10 ft from the bard
    _assert_free(fighter, bard)


def test_a_push_that_stays_in_reach_keeps_the_grapple():
    _, bmap, battle, fighter, bard = _setup()
    bard.do_grappled_by(fighter)

    assert bmap.forced_move_to(bard, 2, 2, battle)  # still adjacent (diagonal)
    assert fighter.grappling_targets() == [bard]
    assert bard.grapples == [fighter]
    assert "grappled" in bard.statuses


def test_a_successful_shove_away_ends_the_shovers_own_grapple():
    session, bmap, battle, fighter, bard = _setup()
    bard.do_grappled_by(fighter)

    # The fighter shoves the creature it holds 5 ft away, out of its 5 ft reach.
    ShoveAction.apply(battle, {
        "type": "shove", "success": True, "knock_prone": False,
        "source": fighter, "target": bard, "battle": battle, "map": bmap,
        "shove_loc": [3, 1], "source_roll": None, "target_roll": None,
        "save_dc": None, "as_reaction": False,
    }, session)

    assert list(bmap.position_of(bard)) == [3, 1]
    _assert_free(fighter, bard)
