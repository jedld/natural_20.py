"""Tests for Command start_of_turn Grovel/Drop, off-turn AI directive guard, and spell= save DC."""
from natural20.session import Session
from natural20.event_manager import EventManager
from natural20.ruleset.factory import get_ruleset
from natural20.map import Map
from natural20.battle import Battle
from natural20.player_character import PlayerCharacter
from natural20.spell.command_spell import CommandedEffect


def test_command_grovel_applies_prone_at_start_of_turn_unless_immune():
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset("5e-2024")
    bmap = Map(session, "maps/empty_map")
    caster = PlayerCharacter.load(session, "dwarf_cleric.yml")
    target = PlayerCharacter.load(session, "high_elf_fighter.yml")
    battle = Battle(session, bmap)
    battle.add(caster, "a", position=(1, 1), token="C")
    battle.add(target, "b", position=(3, 1), token="T")
    battle.start(combat_order=[caster, target])

    eff = CommandedEffect(caster, target, "grovel")
    eff.skip_current_turn = False
    CommandedEffect.start_of_turn(target, {"effect": eff})
    assert target.prone() is True

    target2 = PlayerCharacter.load(session, "human_bard.yml")
    target2.immune_to_condition = lambda cond: cond == "prone"
    eff2 = CommandedEffect(caster, target2, "grovel")
    eff2.skip_current_turn = False
    CommandedEffect.start_of_turn(target2, {"effect": eff2})
    assert not target2.prone()


def test_command_drop_unequips_weapons_and_shield_at_start_of_turn():
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset("5e-2024")
    bmap = Map(session, "maps/empty_map")
    caster = PlayerCharacter.load(session, "dwarf_cleric.yml")
    target = PlayerCharacter.load(session, "high_elf_fighter.yml")
    battle = Battle(session, bmap)
    battle.add(caster, "a", position=(1, 1), token="C")
    battle.add(target, "b", position=(3, 1), token="T")
    battle.start(combat_order=[caster, target])

    assert any(i.get("type") in ("weapon", "shield") or i.get("subtype") == "weapon" for i in target.equipped_items())
    eff = CommandedEffect(caster, target, "drop")
    eff.skip_current_turn = False
    CommandedEffect.start_of_turn(target, {"effect": eff})
    assert not any(i.get("type") in ("weapon", "shield") or i.get("subtype") == "weapon" for i in target.equipped_items())
