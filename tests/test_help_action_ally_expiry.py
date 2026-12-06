"""Tests for Help action ally-only consumption, skill filtering, and helper-turn expiry (SRD 5.2.1 pp. 182-183)."""
from natural20.session import Session
from natural20.event_manager import EventManager
from natural20.ruleset.factory import get_ruleset
from natural20.map import Map
from natural20.battle import Battle
from natural20.player_character import PlayerCharacter


def _setup():
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset("5e-2024")
    bmap = Map(session, "maps/empty_map")
    helper = PlayerCharacter.load(session, "high_elf_fighter.yml")
    ally = PlayerCharacter.load(session, "human_bard.yml")
    enemy = PlayerCharacter.load(session, "dwarf_cleric.yml")
    battle = Battle(session, bmap)
    battle.add(helper, "a", position=(1, 1), token="H")
    battle.add(ally, "a", position=(1, 2), token="A")
    battle.add(enemy, "b", position=(2, 1), token="E")
    battle.start(combat_order=[helper, ally, enemy])
    return session, bmap, battle, helper, ally, enemy


def test_help_distract_preserved_on_helper_attack_and_consumed_by_ally():
    _, _, battle, helper, ally, enemy = _setup()
    battle.entities[enemy]["help_with"] = {helper: "distract"}
    battle.dismiss_help_for(enemy, attacker=helper)
    assert helper in battle.entities[enemy]["help_with"]
    battle.dismiss_help_for(enemy, attacker=ally)
    assert helper not in battle.entities[enemy]["help_with"]


def test_help_ability_check_persists_across_recipient_turn_and_expires_on_helper_turn():
    _, _, battle, helper, ally, _ = _setup()
    helper.do_help(battle, ally, skill="stealth")
    assert helper in ally.help_actions
    ally.reset_turn(battle)
    assert helper in ally.help_actions
    helper.reset_turn(battle)
    assert helper not in ally.help_actions
    assert ally not in helper.helping_with
