"""Engine coverage for the SRD spell stubs wired up during the second D&D
Beyond PvP import wave: Longstrider, Enhance Ability, Goodberry and
Thaumaturgy (previously "implementation pending" catalog entries).
"""
from natural20.actions.spell_action import SpellAction
from natural20.actions.use_item_action import UseItemAction
from natural20.utils.spell_loader import spell_is_implemented
from tests.ranger_spell_helpers import Arena

SPELLS = ['longstrider', 'enhance_ability', 'goodberry', 'thaumaturgy']


def _arena(tmp_path):
    return Arena(tmp_path, spells=SPELLS)


def test_spells_are_now_implemented():
    for slug in SPELLS:
        assert spell_is_implemented(slug)


def test_longstrider_adds_ten_feet(tmp_path):
    arena = _arena(tmp_path)
    ally = arena.ally
    base = ally.speed()
    arena.cast('longstrider', 1, ally)
    assert ally.has_effect('speed_override')
    assert ally.speed() == base + 10


def test_longstrider_recast_replaces_the_old_one(tmp_path):
    arena = _arena(tmp_path)
    ally = arena.ally
    ally_base = ally.speed()
    caster_base = arena.caster.speed()
    arena.cast('longstrider', 1, ally)
    arena.cast('longstrider', 1, arena.caster)
    assert ally.speed() == ally_base
    assert arena.caster.speed() == caster_base + 10


def test_longstrider_survives_save_load(tmp_path):
    arena = _arena(tmp_path)
    base = arena.ally.speed()
    arena.cast('longstrider', 1, arena.ally)
    _session2, battle2, maps2 = arena.round_trip()
    ally2 = next(e for e in battle2.entities if getattr(e, 'name', '') == 'Ally')
    assert ally2.speed() == base + 10


def test_enhance_ability_bull_gives_strength_check_advantage(tmp_path):
    arena = _arena(tmp_path)
    ally = arena.ally
    arena.cast('enhance_ability', 2, ally, 'bull')
    assert ally.ability_check('strength').advantage
    assert not ally.ability_check('intelligence').advantage
    # Bull's Strength is checks only — no saving-throw benefit.
    assert not ally.ability_check('dexterity').advantage


def test_enhance_ability_bear_gives_constitution_save_advantage(tmp_path):
    arena = _arena(tmp_path)
    ally = arena.ally
    arena.cast('enhance_ability', 2, ally, 'bear')
    assert ally.has_effect('save_advantage_modifier')
    adv, dis = ally.eval_effect('save_advantage_modifier',
                               {'value': [[], []], 'ability': 'constitution'})
    assert adv and not dis
    adv, dis = ally.eval_effect('save_advantage_modifier',
                               {'value': [[], []], 'ability': 'strength'})
    assert not adv
    # Bear's Endurance is saves only — ability checks stay normal.
    assert not ally.ability_check('constitution').advantage


def test_enhance_ability_recast_replaces_previous_aspect(tmp_path):
    arena = _arena(tmp_path)
    ally = arena.ally
    arena.cast('enhance_ability', 2, ally, 'bull')
    arena.cast('enhance_ability', 2, ally, 'owl')
    assert not ally.ability_check('strength').advantage
    assert ally.ability_check('wisdom').advantage


def test_goodberry_adds_ten_berries_to_the_casters_inventory(tmp_path):
    arena = _arena(tmp_path)
    caster = arena.caster
    action = arena.cast('goodberry', 1, None)
    assert any(item.get('type') == 'goodberry' for item in action.result)
    entry = caster.inventory.get('goodberry')
    assert entry and entry['qty'] == 10


def test_goodberry_berry_heals_one_hit_point(tmp_path):
    arena = _arena(tmp_path)
    caster = arena.caster
    arena.cast('goodberry', 1, None)
    caster.set_hp(1)
    battle = arena.battle
    caster.reset_turn(battle)
    action = UseItemAction(arena.session, caster, 'use_item:goodberry')
    step = action.build_next('goodberry')
    while isinstance(step, dict) and callable(step.get('next')):
        step = step['next'](caster)
    if isinstance(step, UseItemAction):
        action = step
    action.resolve(arena.session, arena.map, {'battle': battle})
    battle.commit(action)
    assert caster.hp() == 2
    assert caster.inventory['goodberry']['qty'] == 9


def test_thaumaturgy_emits_the_chosen_trick(tmp_path):
    arena = _arena(tmp_path)
    seen = []
    arena.session.event_manager.event_listeners.setdefault('thaumaturgy', []).append(
        lambda event: seen.append(event)
    )
    action = arena.cast('thaumaturgy', 0, 'my voice booms like a giant')
    assert any(item.get('type') == 'thaumaturgy' for item in action.result)
    assert seen and 'booms like a giant' in seen[-1]['message']


def test_goodberry_event_announces_the_berries(tmp_path):
    arena = _arena(tmp_path)
    seen = []
    arena.session.event_manager.event_listeners.setdefault('goodberry', []).append(
        lambda event: seen.append(event)
    )
    arena.cast('goodberry', 1, None)
    assert seen and seen[-1]['count'] == 10


def test_goodberry_cast_needs_no_target(tmp_path):
    arena = _arena(tmp_path)
    action = SpellAction.build(arena.session, arena.caster)
    step = action['next'](['goodberry', 1])
    built = step['next'](None)
    assert built is not None
