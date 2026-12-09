"""2024 Turn Undead (SRD 5.2.1 p. 37): "Each Undead of your choice within 30
feet of you must make a Wisdom saving throw. If the creature fails its save,
it has the Frightened and Incapacitated conditions for 1 minute. For that
duration, it tries to move as far from you as it can on its turns."

* "Of your choice": the cleric leaves allied Undead out.
* An Undead immune to the Frightened condition is still Incapacitated and
  still moves away; only the Frightened part (status, disadvantage, the ban on
  moving closer) is missing. The effect still ends when it takes damage.
"""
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


def _setup(ruleset="5e-2024"):
    random.seed(7000)
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset(ruleset)
    battle_map = Map(session, "battle_sim")
    battle = Battle(session, battle_map)
    cleric = PlayerCharacter.load(session, "dwarf_cleric.yml")
    foe = Npc(session, "skeleton", {"name": "foe"})
    ally = Npc(session, "skeleton", {"name": "ally"})
    battle.add(cleric, "a", position="spawn_point_1")  # (2, 3)
    battle.add(foe, "b", position="spawn_point_3")     # (2, 2)
    battle.add(ally, "a", position=[3, 3])
    battle.start(combat_order=[cleric, foe, ally])
    cleric.reset_turn(battle)
    for undead in (foe, ally):
        undead.save_throw = lambda *a, **k: DieRoll.roll('2')  # always fails
    return session, battle, cleric, foe, ally


def _turn(battle, cleric):
    action = TurnUndeadAction.build(cleric.session, cleric)
    action.resolve(cleric.session, battle.map_for(cleric), {"battle": battle})
    battle.commit(action)
    return [r['target'] for r in action.result if r.get('type') == 'turn_undead']


def test_allied_undead_are_not_chosen():
    _, battle, cleric, foe, ally = _setup()
    targets = _turn(battle, cleric)
    assert targets == [foe]
    assert fear_util.turn_spent_fleeing(foe)
    assert fear_util._table(ally) == {}
    assert ally.has_reaction(battle)


def test_frightened_immune_undead_is_still_turned():
    _, battle, cleric, foe, _ = _setup()
    foe.condition_immunities = list(foe.condition_immunities) + ['frightened']
    assert _turn(battle, cleric) == [foe]

    # Incapacitated and moving away ...
    assert fear_util.turn_spent_fleeing(foe)
    assert fear_util.flee_forbids_dash(foe)
    assert fear_util.flee_source(foe) is cleric
    assert not foe.has_reaction(battle)
    # ... but not Frightened.
    assert 'frightened' not in foe.statuses
    assert not fear_util.is_frightened_of(foe, cleric)
    assert fear_util.fear_disadvantage(foe, battle) == []

    # Damage still ends the effect.
    foe.take_damage(2, battle=battle)
    assert fear_util._table(foe) == {}
    assert foe.has_reaction(battle)


def test_frightened_creature_unchanged():
    _, battle, cleric, foe, _ = _setup()
    _turn(battle, cleric)
    assert 'frightened' in foe.statuses
    assert fear_util.is_frightened_of(foe, cleric)
    assert fear_util.fear_disadvantage(foe, battle) == ['frightened']
