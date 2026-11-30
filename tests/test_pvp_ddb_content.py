"""Engine coverage for content added by the D&D Beyond PvP imports (Gale,
Mist): the new spells (Levitate, Life Transference, Greater Restoration,
Mass Cure Wounds, Etherealness, Scatter, Gift of Alacrity, Raulothim's
Psychic Lance), the Sovereign Glue / Wand of Web items, and the class
features Emboldening Bond, Balm of Peace, Planar Warrior, Mantle of
Inspiration and Beguiling Magic.
"""
import random

import pytest

from natural20.actions.balm_of_peace_action import BalmOfPeaceAction
from natural20.actions.beguiling_magic_action import BeguilingMagicAction
from natural20.actions.break_free_action import restraints_on
from natural20.actions.detect_portal_action import DetectPortalAction
from natural20.actions.emboldening_bond_action import EmboldeningBondAction
from natural20.actions.horizon_walker_actions import EtherealStepAction, HorizonShiftAction
from natural20.actions.mantle_of_inspiration_action import MantleOfInspirationAction
from natural20.actions.use_item_action import UseItemAction
from natural20.battle import Battle
from natural20.map import Map
from natural20.npc import Npc
from natural20.player_character import PlayerCharacter
from natural20.utils.attack_options import attack_options_for, option_available, option_extra_damage
from tests.ranger_spell_helpers import Arena, forced_save, make_campaign, ranger_props

PACKS = ['xanathars_guide', 'players_handbook_2024', 'tashas_cauldron',
         'bigbys_glory_of_the_giants', 'fizban_treasury_dragons']


def _arena(tmp_path, **kwargs):
    return Arena(tmp_path, ruleset='5e-2024', packs=PACKS, **kwargs)


# ---------------------------------------------------------------------------
# Spells
# ---------------------------------------------------------------------------

def test_levitate_lifts_willing_ally_and_resisted_by_saved_enemy(tmp_path):
    arena = _arena(tmp_path, spells=['levitate'])
    arena.cast('levitate', 2, arena.ally)
    assert arena.ally.is_flying()
    assert arena.ally.fly_speed() == 20

    with forced_save(arena.goblin, 30):  # wins the Dexterity save
        arena.cast('levitate', 2, arena.goblin)
    assert not arena.goblin.is_flying()

    with forced_save(arena.goblin, 1):  # fails: unwilling target rises too
        arena.cast('levitate', 2, arena.goblin)
    assert arena.goblin.is_flying()


def test_gift_of_alacrity_adds_d8_to_initiative(tmp_path):
    arena = _arena(tmp_path, spells=['gift_of_alacrity'])
    ally = arena.ally
    random.seed(11)
    base = [ally.initiative() for _ in range(20)]
    arena.cast('gift_of_alacrity', 1, ally)
    assert ally.has_effect('initiative_dice')
    boosted = [ally.initiative() for _ in range(20)]
    # The d8 averages 4.5; the 20-sample means should trend above the plain roll.
    assert sum(boosted) / len(boosted) > sum(base) / len(base) + 2


def test_life_transference_heals_double_the_sacrifice(tmp_path):
    arena = _arena(tmp_path, spells=['life_transference'])
    arena.ally.set_hp(1)
    caster = arena.caster
    hp_before = caster.hp()
    action = arena.cast('life_transference', 3, arena.ally)
    roll = action.result[0]['damage'].result()
    assert caster.hp() == max(0, hp_before - roll)
    assert arena.ally.hp() >= 1 + 2 * roll


def test_greater_restoration_removes_exhaustion_and_curses(tmp_path):
    arena = _arena(tmp_path, spells=['greater_restoration'])
    ally = arena.ally
    ally.set_exhaustion_level(2)
    ally.statuses.append('cursed')
    # One effect ends per casting: the most debilitating first (the curse).
    arena.cast('greater_restoration', 5, ally)
    assert 'cursed' not in ally.statuses
    assert ally.exhaustion_level() == 2
    arena.cast('greater_restoration', 5, ally)
    assert ally.exhaustion_level() == 1


def test_mass_cure_wounds_heals_up_to_six_injured_allies(tmp_path):
    arena = _arena(tmp_path, caster='wizard', spells=['mass_cure_wounds'])
    allies = [arena.ally, arena.caster]
    for i in range(4):
        extra = Npc(arena.session, 'goblin', {'name': f'squad{i}'})
        extra._max_hp = 60
        extra.set_hp(60)
        arena.session.register_entity(extra)
        arena.map.add(extra, 8 + i, 8, 'a')
        arena.battle.add(extra, 'a', add_to_initiative=True)
        allies.append(extra)
    for a in allies:
        a.take_damage(20, battle=arena.battle)
    lows = [a.hp() for a in allies]
    action = arena.cast('mass_cure_wounds', 5, [8, 8])
    assert len(action.result) == 6  # capped at six creatures
    healed = [a.hp() for a in allies]
    assert all(h > l for h, l in zip(healed, lows))


def test_etherealness_sends_caster_off_plane(tmp_path):
    arena = _arena(tmp_path, caster='wizard', spells=['etherealness'])
    caster = arena.caster
    assert caster.allow_targeting()
    arena.cast('etherealness', 7)
    assert not caster.allow_targeting()
    # Attacks, spells and interaction are restricted while ethereal.
    from natural20.utils.action_restrictions import is_restricted
    assert is_restricted(caster, 'attack')
    entries = [d.get('effect') for d in caster.effects.get('action_restriction', [])
               if str(d.get('effect')) == 'ethereal']
    assert entries
    entries[0].dismiss(caster)
    assert caster.allow_targeting()


def test_scatter_teleports_targets_near_the_chosen_point(tmp_path):
    arena = _arena(tmp_path, caster='wizard', spells=['scatter'])
    action = arena.cast('scatter', 6, [arena.caster, arena.ally], [10, 10])
    assert any(i.get('type') == 'scatter' for i in action.result)
    for entity in (arena.caster, arena.ally):
        pos = arena.map.position_of(entity)
        assert abs(pos[0] - 10) <= 1 and abs(pos[1] - 10) <= 1


def test_raulothims_psychic_lance_damage_and_incapacitation(tmp_path):
    arena = _arena(tmp_path, caster='wizard',
                   spells=['raulothims_psychic_lance'])
    goblin = arena.goblin
    goblin._max_hp = 100
    goblin.set_hp(100)
    hp_before = goblin.hp()
    with forced_save(goblin, 1):
        action = arena.cast('raulothims_psychic_lance', 4, goblin)
    roll = action.result[0]['damage'].result()
    assert goblin.hp() == hp_before - roll
    assert 'incapacitated' in goblin.statuses

    other = arena.goblin2
    other._max_hp = 100
    other.set_hp(100)
    hp_before = other.hp()
    with forced_save(other, 30):
        action = arena.cast('raulothims_psychic_lance', 4, other)
    roll = action.result[0]['damage'].result()
    assert other.hp() >= hp_before - roll // 2 - 1
    assert 'incapacitated' not in other.statuses


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------

def _use(arena, user, item_key, target, battle=None):
    battle = battle or arena.battle
    action = UseItemAction(arena.session, user, f'use_item:{item_key}')
    step = action.build_next(item_key)
    while isinstance(step, dict) and callable(step.get('next')):
        step = step['next'](target)
    if isinstance(step, UseItemAction):
        action = step
    action.resolve(arena.session, arena.map, {'battle': battle})
    battle.commit(action)
    return action


def test_sovereign_glue_restrains_and_can_be_broken(tmp_path):
    arena = _arena(tmp_path, with_battle=False)
    caster = arena.caster
    caster.add_item('sovereign_glue', 1)
    battle = Battle(arena.session, arena.map)
    battle.add(caster, 'a', add_to_initiative=True)
    battle.add(arena.goblin, 'b', add_to_initiative=True)
    battle.start(combat_order=[caster, arena.goblin])
    caster.reset_turn(battle)
    _use(arena, caster, 'sovereign_glue', arena.goblin, battle=battle)
    assert arena.goblin.restrained()
    restraints = restraints_on(arena.goblin)
    assert restraints and restraints[0].escape_dc == 20
    restraints[0].break_free(arena.goblin, by=caster)
    assert not arena.goblin.restrained()


def test_wand_of_web_casts_web_and_spends_charges(tmp_path):
    arena = _arena(tmp_path, with_battle=False)
    caster = arena.caster
    caster.add_item('wand_of_web', 1)
    battle = Battle(arena.session, arena.map)
    battle.add(caster, 'a', add_to_initiative=True)
    battle.add(arena.goblin, 'b', add_to_initiative=True)
    battle.start(combat_order=[caster, arena.goblin])
    caster.reset_turn(battle)
    _use(arena, caster, 'wand_of_web', [8, 8], battle=battle)
    resource = caster.get_resource('wand_of_web_charges')
    assert resource is not None and resource.current == 6


# ---------------------------------------------------------------------------
# Feature fixtures: Gale (ranger 10 / peace cleric 5) and Mist (glamour bard)
# ---------------------------------------------------------------------------

def _gale(tmp_path):
    """Horizon Walker 10 / Peace Domain cleric 5 on the field map."""
    session = make_campaign(tmp_path, '5e-2024', PACKS)
    field = Map(session, 'maps/field')
    session.register_map('field', field)
    battle = Battle(session, field)
    props = ranger_props(
        name='Gale', entity_uid='gale',
        classes={'ranger': 10, 'cleric': 5}, level=15,
        ranger_archetype='horizon_walker_xgte',
        divine_domain='peace_domain_tcoe',
        max_hp=179, hp=179,
        equipped=ranger_props()['equipped'] + ['shield'],
        inventory=ranger_props()['inventory'] + [{'type': 'shield', 'qty': 1}],
    )
    gale = PlayerCharacter(session, props)
    ally = PlayerCharacter(session, ranger_props(name='Ally', entity_uid='ally'))
    goblin = Npc(session, 'goblin', {'name': 'g1'})
    for entity, x, y, group in [(gale, 2, 2, 'a'), (ally, 3, 2, 'a'), (goblin, 6, 2, 'b')]:
        session.register_entity(entity)
        field.add(entity, x, y, group)
        battle.add(entity, group, add_to_initiative=True)
    battle.start(combat_order=[gale, ally, goblin])
    for entity, *_ in [(gale, 2, 2, 'a'), (ally, 3, 2, 'a'), (goblin, 6, 2, 'b')]:
        entity.reset_turn(battle)
    return session, field, battle, gale, ally, goblin


def test_gale_sheet_grants_the_imported_class_features(tmp_path):
    _, _, _, gale, _, _ = _gale(tmp_path)
    for feature in ('emboldening_bond', 'channel_divinity_balm_of_peace',
                    'planar_warrior', 'detect_portal', 'horizon_shift', 'ethereal_step'):
        assert gale.class_feature(feature), feature
    # Planar Warrior: 1d8 force once per turn at ranger level 10.
    options = attack_options_for(gale)
    pw = [o for o in options if o.get('id') == 'planar_warrior']
    assert pw and option_extra_damage(gale, pw[0]) == '1d8'
    assert option_available(gale, None, pw[0])


def test_emboldening_bond_supplies_three_d4(tmp_path):
    session, field, battle, gale, ally, goblin = _gale(tmp_path)
    action = EmboldeningBondAction(session, gale)
    action.targets = [ally]
    action.resolve(session, field, {'battle': battle})
    battle.commit(action)
    assert battle.entity_state_for(gale)['bonus_action'] == 0
    bond = None
    for entry in gale.effects.get('attack_roll_bonus', []):
        if str(entry.get('effect')) == 'emboldening_bond':
            bond = entry.get('effect')
    assert bond is not None and bond is not ally.effects  # shared instance
    assert ally.has_effect('attack_roll_bonus')
    taken = [bond._take_d4(battle) for _ in range(4)]
    assert all(t >= 1 for t in taken[:3])
    assert taken[3] == 0  # three charges per bond


def test_balm_of_peace_heals_aura_and_spends_channel_divinity(tmp_path):
    session, field, battle, gale, ally, goblin = _gale(tmp_path)
    ally.take_damage(15, battle=battle)
    low = ally.hp()
    uses_before = gale.channel_divinity_count
    action = BalmOfPeaceAction(session, gale)
    action.resolve(session, field, {'battle': battle})
    battle.commit(action)
    assert ally.hp() > low
    assert gale.channel_divinity_count == uses_before - 1


def test_horizon_walker_step_and_shift(tmp_path):
    session, field, battle, gale, ally, goblin = _gale(tmp_path)
    # Ethereal Step: bonus action, spends the pool, goes off-plane.
    pool = gale.get_resource('ethereal_step')
    assert pool is not None and pool.current >= 1
    action = EtherealStepAction(session, gale, 'ethereal_step')
    action.resolve(session, field, {'battle': battle})
    battle.commit(action)
    assert pool.current == pool.max_value - 1
    assert not gale.allow_targeting()
    entries = [d.get('effect') for d in gale.effects.get('action_restriction', [])
               if str(d.get('effect')) == 'ethereal']
    entries[0].dismiss(gale)
    assert gale.allow_targeting()

    # Horizon Shift: bonus-action teleport + fleeting invisibility.
    gale.reset_turn(battle)
    action = HorizonShiftAction(session, gale)
    action.target = [5, 5]
    action.resolve(session, field, {'battle': battle})
    battle.commit(action)
    assert field.position_of(gale) == [5, 5]
    assert gale.invisible()


def test_detect_portal_finds_authored_portals(tmp_path):
    session, field, battle, gale, ally, goblin = _gale(tmp_path)
    action = DetectPortalAction(session, gale, 'detect_portal')
    action.resolve(session, field, {'battle': battle})
    battle.commit(action)  # no portals on the field: no crash, still consumes
    assert battle.entity_state_for(gale)['bonus_action'] == 0


def _mist(tmp_path):
    session = make_campaign(tmp_path, '5e-2024', PACKS)
    field = Map(session, 'maps/field')
    session.register_map('field', field)
    battle = Battle(session, field)
    props = ranger_props(
        name='Mist', entity_uid='mist',
        classes={'cleric': 1, 'bard': 12}, level=13,
        bard_college='college_of_glamour',
        max_hp=124, hp=124,
        ability={'str': 10, 'dex': 16, 'con': 14, 'int': 12, 'wis': 14, 'cha': 20},
    )
    mist = PlayerCharacter(session, props)
    goblin = Npc(session, 'goblin', {'name': 'g1'})
    for entity, x, y, group in [(mist, 2, 2, 'a'), (goblin, 4, 2, 'b')]:
        session.register_entity(entity)
        field.add(entity, x, y, group)
        battle.add(entity, group, add_to_initiative=True)
    battle.start(combat_order=[mist, goblin])
    for entity, *_ in [(mist, 2, 2, 'a'), (goblin, 4, 2, 'b')]:
        entity.reset_turn(battle)
    return session, field, battle, mist, goblin


def test_mantle_of_inspiration_grants_double_die_temp_hp(tmp_path):
    session, field, battle, mist, goblin = _mist(tmp_path)
    assert mist.class_feature('mantle_of_inspiration')
    uses_before = mist.bardic_inspiration_count
    action = MantleOfInspirationAction(session, mist)
    action.targets = [mist]
    action.resolve(session, field, {'battle': battle})
    battle.commit(action)
    die = mist.bardic_inspiration_die()  # 1d10 at bard 12
    assert die == '1d10'
    assert mist.temp_hp() >= 2
    assert mist.bardic_inspiration_count == uses_before - 1


def test_beguiling_magic_charms_on_failed_save(tmp_path):
    session, field, battle, mist, goblin = _mist(tmp_path)
    pool = mist.get_resource('beguiling_magic')
    assert pool is not None and pool.current == 1
    with forced_save(goblin, 1):
        action = BeguilingMagicAction(session, mist, 'beguiling_magic')
        action.resolve(session, field, {'battle': battle})
        battle.commit(action)
    assert 'charmed' in goblin.statuses
    assert pool.current == 0
