"""SRD 5.2.1 Playing on a Grid: diagonal cost, corners, reach, creature terrain."""

from natural20.ai.path_compute import PathCompute
from natural20.ai.pathfinding_cost_map import (
    build_pathfinding_snapshot,
    compute_path_from_snapshot,
)
from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.ruleset.factory import get_ruleset
from natural20.session import Session
from natural20.utils.movement import compute_actual_moves, opportunity_attack_list


def _session(ruleset="5e-2014"):
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset(ruleset)
    return session


def _open_map(session, n=10):
    row = "." * n
    return Map(session, None, name="grid", properties={"map": {"base": [row] * n}})


def _fighter(session):
    return PlayerCharacter.load(session, "high_elf_fighter.yml")


def test_thirty_feet_reaches_six_diagonal_squares():
    """A diagonal square costs 5 feet. 30 feet is 6 squares, including a pure diagonal."""
    session = _session()
    battle_map = _open_map(session)
    fighter = _fighter(session)
    path_compute = PathCompute(None, battle_map, fighter)

    pure = path_compute.compute_path(0, 0, 6, 6, available_movement_cost=30)
    assert pure is not None
    assert pure[0] == (0, 0)
    assert pure[-1] == (6, 6)
    assert len(pure) - 1 == 6

    # One diagonal inside an otherwise straight 6-square move must still fit.
    mixed = path_compute.compute_path(0, 0, 6, 1, available_movement_cost=30)
    assert mixed is not None
    assert mixed[-1] == (6, 1)
    assert len(mixed) - 1 == 6

    snapshot = build_pathfinding_snapshot(battle_map, fighter, None)
    assert compute_path_from_snapshot(
        snapshot, 0, 0, 6, 6, available_movement_cost=30
    ) == pure


def test_diagonal_cannot_cut_one_wall_corner():
    """One blocked shoulder forbids the diagonal, in pathfinding and on commit."""
    session = _session()
    battle_map = Map(session, None, name="corner", properties={
        "map": {"base": [
            ".....",
            ".....",
            "..#..",
            ".....",
            ".....",
        ]},
    })
    fighter = _fighter(session)
    path = PathCompute(None, battle_map, fighter).compute_path(1, 2, 2, 1)
    assert path is not None
    assert path[0] == (1, 2)
    assert path[1] != (2, 1)
    assert path[-1] == (2, 1)

    snapshot = build_pathfinding_snapshot(battle_map, fighter, None)
    assert compute_path_from_snapshot(snapshot, 1, 2, 2, 1) == path

    blocked = compute_actual_moves(
        fighter, [[1, 2], [2, 1]], battle_map, None, 6, test_placement=False,
    )
    assert blocked.movement == [[1, 2]]
    assert blocked.impediment == "corner"

    around = compute_actual_moves(
        fighter, [[1, 2], [1, 1], [2, 1]], battle_map, None, 6, test_placement=False,
    )
    assert around.movement == [[1, 2], [1, 1], [2, 1]]
    assert around.impediment is None


def test_reach_counts_a_diagonal_as_five_feet_for_opportunity_attacks():
    """Two squares on a diagonal is 10 feet: in reach for a reach weapon, not for 5 feet."""
    session = _session()
    battle_map = _open_map(session, 8)
    mover = _fighter(session)
    enemy = PlayerCharacter.load(session, "human_fighter.yml")
    battle = Battle(session, battle_map)
    battle.add(mover, "a", position=(3, 3))
    battle.add(enemy, "b", position=(1, 1))
    battle.start(combat_order=[mover, enemy])

    # Diagonal neighbour is 5 feet.
    assert enemy.entered_melee(battle_map, mover, 2, 2) is True
    # (2, 2) away is 10 feet. A normal melee attack does not reach it.
    assert enemy.entered_melee(battle_map, mover, 3, 3) is False

    enemy.melee_distance = lambda: 10
    assert enemy.entered_melee(battle_map, mover, 3, 3) is True
    assert enemy.entered_melee(battle_map, mover, 4, 4) is False

    attacks = opportunity_attack_list(mover, [(3, 3), (4, 4)], battle, battle_map)
    assert [hit["source"] for hit in attacks] == [enemy]


def _steps_through(session, occupant, group, ruleset):
    session.ruleset = get_ruleset(ruleset)
    battle_map = _open_map(session)
    fighter = _fighter(session)
    battle = Battle(session, battle_map)
    battle.add(fighter, "a", position=(5, 5))
    battle.add(occupant, group, position=(6, 5))
    battle.start(combat_order=[fighter, occupant])
    return compute_actual_moves(
        fighter, [[5, 5], [6, 5], [7, 5]], battle_map, battle, 2, test_placement=False,
    )


def test_2024_ally_and_tiny_spaces_are_not_difficult_terrain():
    session = _session("5e-2024")
    ally = PlayerCharacter.load(session, "human_fighter.yml")
    through_ally = _steps_through(session, ally, "a", "5e-2024")
    assert through_ally.movement == [[5, 5], [6, 5], [7, 5]]
    assert through_ally.impediment is None

    bat = session.npc("bat", {"name": "bat"})
    through_bat = _steps_through(session, bat, "b", "5e-2024")
    assert through_bat.movement == [[5, 5], [6, 5], [7, 5]]

    # A hostile creature that is not Tiny still costs 2, so a budget of 2
    # stops on its square.
    goblin = session.npc("goblin", {"name": "sleeper"})
    goblin.statuses.append("unconscious")
    through_goblin = _steps_through(session, goblin, "b", "5e-2024")
    assert through_goblin.movement == [[5, 5], [6, 5]]
    assert through_goblin.impediment == "movement_budget"


def test_2014_ally_and_tiny_spaces_stay_difficult_terrain():
    session = _session("5e-2014")
    ally = PlayerCharacter.load(session, "human_fighter.yml")
    through_ally = _steps_through(session, ally, "a", "5e-2014")
    assert through_ally.movement == [[5, 5], [6, 5]]
    assert through_ally.impediment == "movement_budget"

    bat = session.npc("bat", {"name": "bat"})
    through_bat = _steps_through(session, bat, "b", "5e-2014")
    assert through_bat.movement == [[5, 5], [6, 5]]
    assert through_bat.impediment == "movement_budget"


def _enemy_on_corner():
    session = _session("5e-2024")
    board = _open_map(session, 5)
    fighter = _fighter(session)
    enemy = PlayerCharacter.load(session, "human_fighter.yml")
    battle = Battle(session, board)
    battle.add(fighter, "a", position=(1, 2))
    battle.add(enemy, "b", position=(2, 2))
    battle.start(combat_order=[fighter, enemy])
    return fighter, board, battle


def test_a_creature_beside_a_diagonal_is_not_a_wall():
    # The fighter never enters the enemy's space (SRD 5.2.1 pp. 13–14).
    fighter, board, battle = _enemy_on_corner()
    pc = PathCompute(battle, board, fighter)
    assert pc.compute_path(1, 2, 2, 1, available_movement_cost=5) == [(1, 2), (2, 1)]
    assert not board.passable(fighter, 2, 2, battle, origin=(1, 2))


def test_a_creature_beside_a_diagonal_does_not_stop_a_committed_step():
    fighter, board, battle = _enemy_on_corner()
    path = [[1, 2], [2, 1]]
    move = compute_actual_moves(fighter, path, board, battle, 1, test_placement=False)
    assert move.movement == path
    assert move.impediment is None


def test_snapshot_keeps_diagonal_beside_enemy_but_blocks_its_square():
    fighter, board, battle = _enemy_on_corner()
    snap = build_pathfinding_snapshot(board, fighter, battle)
    assert compute_path_from_snapshot(snap, 1, 2, 2, 1) == [(1, 2), (2, 1)]
    assert not compute_path_from_snapshot(snap, 1, 2, 2, 2)
