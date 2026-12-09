"""Incapacitated creatures and their Reaction (SRD 5.2.1 pp. 10, 184).

* Incapacitated (p. 184): "You can't take any action, Bonus Action, or
  Reaction." This holds from the moment the condition starts, also when it
  starts in the middle of a round, and for every condition that includes it.
* Reactions (p. 10): "When you take a Reaction, you can't take another one
  until the start of your next turn." Being Incapacitated does not spend the
  Reaction, so a creature that recovers before its next turn can react again.
"""
import random

import pytest

from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.ruleset.factory import get_ruleset
from natural20.session import Session
from natural20.utils.movement import opportunity_attack_list


def _setup(seed=5):
    """A fighter at (1, 1) and an enemy bard at (2, 1); the fighter acts first."""
    random.seed(seed)
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset("5e-2024")
    bmap = Map(session, "maps/empty_map")
    fighter = PlayerCharacter.load(session, "high_elf_fighter.yml")
    bard = PlayerCharacter.load(session, "human_bard.yml")
    battle = Battle(session, bmap)
    battle.add(fighter, "a", position=(1, 1), token="F")
    battle.add(bard, "b", position=(2, 1), token="B")
    battle.start(combat_order=[fighter, bard])
    return session, bmap, battle, fighter, bard


@pytest.mark.parametrize("status", ["incapacitated", "stunned", "paralyzed", "unconscious", "petrified"])
def test_no_reaction_while_incapacitated(status):
    _, _, battle, _, bard = _setup()
    assert bard.has_reaction(battle)
    bard.statuses.append(status)
    assert not bard.has_reaction(battle)
    bard.statuses.remove(status)
    assert bard.has_reaction(battle)


def test_a_creature_stunned_mid_round_makes_no_opportunity_attack():
    _, bmap, battle, fighter, bard = _setup()
    leave = [(1, 1), (0, 1)]  # the fighter steps out of the bard's reach
    assert [oa["source"] for oa in opportunity_attack_list(fighter, leave, battle, bmap)] == [bard]

    bard.statuses.append("stunned")  # e.g. a Stunning Strike earlier this round
    assert opportunity_attack_list(fighter, leave, battle, bmap) == []

    bard.statuses.remove("stunned")
    assert [oa["source"] for oa in opportunity_attack_list(fighter, leave, battle, bmap)] == [bard]


def test_an_incapacitated_turn_does_not_spend_the_reaction():
    _, _, battle, fighter, _ = _setup()
    fighter.statuses.append("stunned")
    battle.while_active(max_rounds=1, callback=lambda entity: False)

    state = battle.entity_state_for(fighter)
    assert state["action"] == 0 and state["bonus_action"] == 0
    assert not fighter.has_reaction(battle)

    # The condition ends before the fighter's next turn (a save at the end of
    # its turn, say): its Reaction was never taken, so it can react again.
    fighter.statuses.remove("stunned")
    assert state["reaction"] == 1
    assert fighter.has_reaction(battle)
