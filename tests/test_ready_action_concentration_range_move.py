"""Tests for Ready held-spell Concentration cleanup, within_range entry-only crossing,
and default_resolver held-move execution (SRD 5.2.1 pp. 186-187)."""
from natural20.session import Session
from natural20.event_manager import EventManager
from natural20.ruleset.factory import get_ruleset
from natural20.map import Map
from natural20.battle import Battle
from natural20.player_character import PlayerCharacter
from natural20.ready_action import ReadyActionState, evaluate_trigger, default_resolver, normalize_action_spec


def _setup():
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset("5e-2024")
    bmap = Map(session, "maps/empty_map")
    hero = PlayerCharacter.load(session, "high_elf_fighter.yml")
    foe = PlayerCharacter.load(session, "human_bard.yml")
    battle = Battle(session, bmap)
    battle.add(hero, "a", position=(1, 1), token="H")
    battle.add(foe, "b", position=(5, 1), token="F")
    battle.start(combat_order=[hero, foe])
    return session, bmap, battle, hero, foe


def test_clear_ready_action_drops_held_spell_concentration():
    _, _, battle, hero, _ = _setup()
    class _HeldSpell:
        is_held_spell = True
    hero.concentration = _HeldSpell()
    st = ReadyActionState(entity_uid=str(hero.entity_uid), description="ready", trigger={"event": "movement"}, action_spec={"kind": "spell"})
    battle.register_ready_action(hero, st)
    battle.clear_ready_action(hero)
    assert getattr(hero, "concentration", None) is None


def test_within_range_requires_entering_range_not_starting_inside():
    _, _, battle, hero, foe = _setup()
    st = ReadyActionState(
        entity_uid=str(hero.entity_uid),
        description="within 10 ft",
        trigger={"event": "movement", "condition": "within_range", "range_ft": 10},
        action_spec={"kind": "attack"},
    )
    # Starting at (5,1) (20 ft) and stepping into (3,1) (10 ft) enters range -> True
    assert evaluate_trigger(st, "movement", {"source": foe, "move_path": [(5, 1), (4, 1), (3, 1)]}, battle, hero) is True
    # Already starting at (2,1) (5 ft) and moving to (3,1) (10 ft) did NOT enter -> False
    assert evaluate_trigger(st, "movement", {"source": foe, "move_path": [(2, 1), (3, 1)]}, battle, hero) is False


def test_default_resolver_builds_reaction_move_action_from_destination():
    _, _, battle, hero, foe = _setup()
    spec = normalize_action_spec({"kind": "move", "destination": [3, 1]})
    assert spec["destination"] == [3, 1]
    st = ReadyActionState(entity_uid=str(hero.entity_uid), description="move", trigger={"event": "movement"}, action_spec=spec)
    act = default_resolver(st, "movement", {"source": foe}, battle, hero)
    assert act is not None
    assert getattr(act, "as_reaction", False) is True
    assert act.move_path[0] == (1, 1)
    assert act.move_path[-1] == (3, 1)
