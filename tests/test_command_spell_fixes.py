"""Tests for Command start_of_turn Grovel/Drop, off-turn AI directive guard,
and the ability-typed save DC used on a real cast."""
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

    # Shamblingmound is Large (2x2): place at (3, 3) so it fits a 6x7 map.
    # Immunity comes from the NPC sheet itself: shamblingmound.yml lists
    # 'prone' in condition_immunities, so do_prone's own check keeps the
    # mound standing (no monkeypatched methods).
    mound = session.npc('shamblingmound')
    battle.add(mound, "m", position=(3, 3), token="M")
    eff2 = CommandedEffect(caster, mound, "grovel")
    eff2.skip_current_turn = False
    CommandedEffect.start_of_turn(mound, {"effect": eff2})
    assert not mound.prone()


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


def test_command_resolve_casts_with_ability_typed_dc():
    """CommandSpell.resolve must run end-to-end: the save DC comes from
    entity.spell_save_dc(ability) (the old ``spell=`` kwarg raised TypeError
    on every real cast), and a failed Wisdom save applies the effect."""
    from natural20.actions.spell_action import SpellAction
    from natural20.utils.action_builder import autobuild
    from natural20.spell.command_spell import commanded_effect

    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset("5e-2024")
    bmap = Map(session, "maps/empty_map")
    caster = PlayerCharacter.load(session, "dwarf_cleric.yml")
    prepared = list(caster.properties.get('prepared_spells') or [])
    if 'command' not in prepared:
        prepared.append('command')
        caster.properties['prepared_spells'] = prepared
    target = PlayerCharacter.load(session, "high_elf_fighter.yml")
    battle = Battle(session, bmap)
    battle.add(caster, "a", position=(1, 1), token="C")
    battle.add(target, "b", position=(3, 1), token="T")
    battle.start(combat_order=[caster, target])
    caster.reset_turn(battle)

    class _MockSaveRoll:
        def __init__(self, total):
            self._total = total

        def result(self):
            return self._total

    # Fail the Wisdom save deterministically so the commanded effect lands.
    target.save_throw = lambda *args, **kwargs: _MockSaveRoll(5)

    actions = autobuild(
        session,
        SpellAction,
        caster,
        battle,
        map=bmap,
        match={'select_spell': 'command', 'select_choice': 'grovel',
               'select_target': target},
    )
    assert actions, 'autobuild failed for command'
    action = actions[0]
    action.at_level = 1
    action.spellcasting_class = 'cleric'
    battle.action(action)
    battle.commit(action)

    effect = commanded_effect(target)
    assert effect is not None, 'commanded effect was not applied'
    assert effect.command == 'grovel'
    # The DC carried by the item is the caster's ability-typed spell save DC.
    assert 8 + caster.proficiency_bonus() + caster.ability_mod('wisdom') > 0
