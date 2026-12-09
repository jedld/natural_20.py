"""MoveAction budgets for a Ready held move and a Dash-paid move.

* Ready (SRD 5.2.1 p. 186): "you choose to move up to your Speed in response
  to it". The held move is paid with the Reaction; it is limited by Speed,
  not by the movement the readier's own turn left over, and it does not
  spend that movement.
* ``as_dash``: a move paid with the Dash action runs on a budget of the
  creature's Speed. The branch read ``self.source.speed // 5`` (the method,
  not its value) and raised a TypeError.
"""
from natural20.actions.move_action import MoveAction
from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.ruleset.factory import get_ruleset
from natural20.session import Session

ROW = [(0, 1), (1, 1), (2, 1), (3, 1), (4, 1), (5, 1)]  # 25 ft


def _setup():
    """A fighter (Speed 30) at (0, 1); an enemy bard far off at (5, 6)."""
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset("5e-2024")
    bmap = Map(session, "maps/empty_map")
    hero = PlayerCharacter.load(session, "high_elf_fighter.yml")
    foe = PlayerCharacter.load(session, "human_bard.yml")
    battle = Battle(session, bmap)
    battle.add(hero, "a", position=(0, 1), token="H")
    battle.add(foe, "b", position=(5, 6), token="F")
    battle.start(combat_order=[hero, foe])
    hero.reset_turn(battle)
    assert hero.speed() == 30
    return session, bmap, battle, hero


def _move(session, bmap, battle, hero, path, **flags):
    move = MoveAction(session, hero, "move")
    move.move_path = list(path)
    for name, value in flags.items():
        setattr(move, name, value)
    move.resolve(session, bmap, {"battle": battle})
    battle.commit(move)
    return move


def test_held_move_is_not_limited_to_the_movement_left_over():
    session, bmap, battle, hero = _setup()
    state = battle.entity_state_for(hero)
    state["movement"] = 0  # the fighter walked its full Speed on its own turn

    _move(session, bmap, battle, hero, ROW, as_reaction=True)

    assert list(bmap.position_of(hero)) == [5, 1]
    assert not hero.has_reaction(battle)  # paid with the Reaction
    assert state["movement"] == 0


def test_held_move_leaves_the_turns_movement_alone():
    session, bmap, battle, hero = _setup()
    state = battle.entity_state_for(hero)
    state["movement"] = 10

    _move(session, bmap, battle, hero, ROW, as_reaction=True)

    assert list(bmap.position_of(hero)) == [5, 1]
    assert state["movement"] == 10


def test_held_move_stops_at_speed():
    session, bmap, battle, hero = _setup()
    battle.entity_state_for(hero)["movement"] = 0
    path = ROW + [(5, 2), (5, 3)]  # 35 ft

    _move(session, bmap, battle, hero, path, as_reaction=True)

    assert list(bmap.position_of(hero)) == [5, 2]  # 30 ft


def test_dash_paid_move_runs_on_speed():
    session, bmap, battle, hero = _setup()
    state = battle.entity_state_for(hero)
    state["movement"] = 0
    actions_before = state["action"]

    _move(session, bmap, battle, hero, ROW, as_dash=True)

    assert list(bmap.position_of(hero)) == [5, 1]
    assert state["action"] == actions_before - 1
    assert state["movement"] == 0
