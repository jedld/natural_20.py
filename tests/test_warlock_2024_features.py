"""SRD 5.2 warlock overlay, Archfey patron (PHB 2024 pack), item mechanics,
weapon alternate modes, attack penalties and generic autobuild choice
handling."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from natural20.actions.spell_action import SpellAction
from natural20.battle import Battle
from natural20.die_roll import DieRoll
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.npc import Npc
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.utils.attack_penalties import apply_targeted_penalties, subtract_dice
from natural20.utils.class_mechanics import (
    AT_WILL_POOL,
    cantrip_rider_specs,
    devils_sight_range,
    free_cast_pool_for,
)
from natural20.utils.action_builder import autobuild
from tests.ranger_spell_helpers import make_campaign

ROOT = Path(__file__).resolve().parent.parent


def warlock_props(**extra):
    props = {
        'name': 'Warlock', 'entity_uid': 'warlock', 'race': 'human',
        'classes': {'warlock': 11}, 'level': 11, 'otherworldly_patron': 'archfey_patron',
        'max_hp': 70, 'hp': 70, 'hit_die': 'inherit',
        'ability': {'str': 8, 'dex': 14, 'con': 14, 'int': 10, 'wis': 10, 'cha': 20},
        'saving_throw_proficiencies': ['wis', 'cha'],
        'eldritch_invocations': ['agonizing_blast', 'repelling_blast', 'devils_sight', 'eldritch_mind',
                                 'fiendish_vigor', 'pact_of_the_chain'],
        'mystic_arcanum': {6: 'summon_fiend'},
        'cantrips': ['eldritch_blast'],
        'prepared_spells': ['misty_step', 'hex', 'false_life', 'find_familiar', 'contact_other_plane',
                            'summon_fiend'],
        'spell_slots': {'warlock': {5: 3}},
        'equipped': ['dagger', 'wand_of_the_war_mage_plus_one', 'periapt_of_proof_against_poison'],
        'inventory': [{'type': 'dagger', 'qty': 1}, {'type': 'wand_of_the_war_mage_plus_one', 'qty': 1},
                      {'type': 'periapt_of_proof_against_poison', 'qty': 1}],
        'token': ['W'], 'group': 'a',
    }
    props.update(extra)
    return props


@pytest.fixture
def campaign(tmp_path):
    return make_campaign(tmp_path, ruleset='5e-2024', packs=['players_handbook_2024', 'xanathars_guide'])


@pytest.fixture
def warlock(campaign):
    pc = PlayerCharacter(campaign, warlock_props())
    campaign.register_entity(pc)
    return pc


def test_2024_overlay_resources_and_free_casts(warlock):
    for pool in ('magical_cunning', 'contact_patron', 'mystic_arcanum_6', 'steps_of_the_fey'):
        assert warlock.has_resource(pool), pool
    assert free_cast_pool_for(warlock, 'summon_fiend') == 'mystic_arcanum_6'
    assert free_cast_pool_for(warlock, 'contact_other_plane') == 'contact_patron'
    assert free_cast_pool_for(warlock, 'misty_step') == 'steps_of_the_fey'
    assert free_cast_pool_for(warlock, 'false_life') == AT_WILL_POOL
    assert free_cast_pool_for(warlock, 'find_familiar') == AT_WILL_POOL
    assert free_cast_pool_for(warlock, 'mage_armor') is None


def test_mystic_arcanum_castable_without_level_six_slot(warlock):
    assert SpellAction.can_cast(warlock, None, 'summon_fiend')


def test_invocations_devils_sight_and_cantrip_riders(warlock):
    assert devils_sight_range(warlock) == 120
    rider_ids = {spec.get('feature') or spec.get('id') for _klass, spec in cantrip_rider_specs(warlock, 'eldritch_blast')}
    assert {'agonizing_blast', 'repelling_blast'} <= rider_ids


def test_archfey_beguiling_defenses_charm_immunity_at_level_ten(warlock):
    assert warlock.immune_to_condition('charmed')


def test_item_mechanics_wand_and_periapt(warlock):
    assert warlock.item_spell_attack_bonus() == 1
    assert warlock.immune_to_condition('poisoned')
    hp = warlock.hp()
    warlock.take_damage(7, damage_type='poison')
    assert warlock.hp() == hp


def test_subtract_dice_lowers_roll(campaign):
    roll = DieRoll.roll('10')
    lowered = subtract_dice(roll, ['1d4'])
    assert 6 <= lowered.result() <= 9


def test_targeted_penalty_from_blade_ward_effect(campaign, warlock):
    goblin = Npc(campaign, 'goblin', {'name': 'g'})

    class Ward:
        @staticmethod
        def targeted_attack_penalty(entity, opts=None):
            return '1d4'

    warlock.register_effect('targeted_attack_penalty', Ward, effect=Ward())
    roll = apply_targeted_penalties(DieRoll.roll('15'), goblin, warlock)
    assert 11 <= roll.result() <= 14


def test_autobuild_select_choice_passes_values(campaign, warlock):
    battle_map = Map(campaign, 'maps/field')
    battle = Battle(campaign, battle_map)
    goblin = Npc(campaign, 'goblin', {'name': 'g'})
    for entity, x, group in ((warlock, 2, 'a'), (goblin, 5, 'b')):
        battle_map.add(entity, x, 2, group)
        battle.add(entity, group, add_to_initiative=True)
    battle.start(combat_order=[warlock, goblin])
    warlock.reset_turn(battle)
    built = autobuild(campaign, SpellAction, warlock, battle, map=battle_map,
                      match={'select_spell': 'hex', 'select_choice': 'wis', 'select_target': goblin})
    built = [b for b in built or [] if b]
    assert built and built[0].spell_action.hexed_ability == 'wis'


# ---------------------------------------------------------------------------
# Issue #34: Eldritch Blast beams resolve like Scorching Ray rays (Q3) and
# Repelling Blast's push becomes an optional 0 / 5 / 10 ft choice (Q4).
# ---------------------------------------------------------------------------


def _eb_battle(campaign, warlock, foes):
    """Warlock plus ``foes`` (list of (npc_type, name, x)) on the field map."""
    battle_map = Map(campaign, 'maps/field')
    battle = Battle(campaign, battle_map)
    battle_map.add(warlock, 2, 5)
    battle.add(warlock, 'a', add_to_initiative=True)
    foes_out = []
    for i, (npc_type, name, x) in enumerate(foes):
        npc = Npc(campaign, npc_type, {'name': name})
        battle_map.add(npc, x, 5)
        battle.add(npc, 'b', add_to_initiative=True)
        foes_out.append(npc)
    battle.start(combat_order=[warlock] + foes_out)
    warlock.reset_turn(battle)
    for npc in foes_out:
        npc.reset_turn(battle)
    return battle_map, battle, foes_out


def test_eldritch_blast_beam_retargets_after_the_first_kills(campaign, warlock):
    """Issue #34 Q3: beams resolve beam-after-beam like Scorching Ray's rays.
    When beam 1 kills its target, the beam aimed at that corpse re-aims at
    the nearest living enemy and rolls a fresh attack."""
    from unittest import mock
    from natural20.action import Action
    from natural20.spell.eldritch_blast_spell import EldritchBlastSpell

    events = []
    original = campaign.event_manager.received_event

    def record(event):
        events.append(event)
        return original(event)
    campaign.event_manager.received_event = record

    battle_map, battle, (first, second) = _eb_battle(
        campaign, warlock, [('goblin', 'first', 4), ('ogre', 'second', 6)])
    first.attributes['hp'] = 1
    before = second.hp()

    props = campaign.load_spell('eldritch_blast')
    spell = EldritchBlastSpell(campaign, warlock, 'EldritchBlastSpell', props)
    fake_action = SimpleNamespace(target=[first, first, second], push_choice_ft=None)
    with mock.patch.object(type(warlock), 'ranged_spell_attack',
                           lambda self, battle=None, props=None,
                           advantage=False, disadvantage=False:
                           DieRoll.roll('30')):
        results = spell.resolve(warlock, battle, fake_action, battle_map)
    wrapper = Action(campaign, warlock, 'spell')
    wrapper.result = list(results)
    battle.commit(wrapper)

    assert first.dead()
    # Beam 2 lost its target to beam 1 and re-aimed at the ogre; beam 3 was
    # already aimed at it, so the ogre took two beams' worth of damage.
    assert second.hp() < before
    retargets = [e for e in events if e.get('event') == 'spell_ray_retarget']
    assert len(retargets) == 1, retargets
    assert retargets[0].get('from_target_name') == 'first'
    assert retargets[0].get('target') is second


def test_eldritch_blast_no_retarget_when_everyone_stands(campaign, warlock):
    """The companion guard: with no corpse around, beams keep their chosen
    targets and emit no retarget event."""
    from unittest import mock
    from natural20.action import Action
    from natural20.spell.eldritch_blast_spell import EldritchBlastSpell

    events = []
    original = campaign.event_manager.received_event
    campaign.event_manager.received_event = lambda event: (events.append(event), original(event))[1]

    battle_map, battle, (first, second) = _eb_battle(
        campaign, warlock, [('goblin', 'first', 4), ('ogre', 'second', 6)])
    # Keep both alive so the "everyone stands" premise holds across three beams.
    first.attributes['hp'] = 100
    second.attributes['hp'] = 100
    props = campaign.load_spell('eldritch_blast')
    spell = EldritchBlastSpell(campaign, warlock, 'EldritchBlastSpell', props)
    fake_action = SimpleNamespace(target=[first, second, first], push_choice_ft=None)
    with mock.patch.object(type(warlock), 'ranged_spell_attack',
                           lambda self, battle=None, props=None,
                           advantage=False, disadvantage=False:
                           DieRoll.roll('30')):
        results = spell.resolve(warlock, battle, fake_action, battle_map)
    wrapper = Action(campaign, warlock, 'spell')
    wrapper.result = list(results)
    battle.commit(wrapper)

    assert not first.dead() and not second.dead()
    assert not [e for e in events if e.get('event') == 'spell_ray_retarget']
    beams = [r for r in results if r.get('beam')]
    assert [r.get('target') for r in beams] == [first, second, first]


def test_eldritch_blast_push_choice_menu(campaign, warlock):
    """Issue #34 Q4: with Repelling Blast the cast opens with a push menu
    (full / half / none) before the targets, and the choice rides along."""
    built = SpellAction.build(campaign, warlock)['next'](['eldritch_blast', 0])
    param = built['param'][0]
    assert param['type'] == 'select_choice'
    assert param['ai_first_only'] is True
    assert param['choices'] == [['Push 10 ft', 10], ['Push 5 ft', 5], ['No push', 0]]

    # The chosen value lands on the action (0 means "no push", not "unset").
    action = built['next'](0)['next']('goblin-target-placeholder')
    assert action.push_choice_ft == 0
    action = built['next'](5)['next']('goblin-target-placeholder')
    assert action.push_choice_ft == 5


def test_eldritch_blast_push_choice_resolves(campaign, warlock):
    """choice=0 emits no push item; choice=5 shoves 5 ft; the full choice
    shoves the invocation's whole 10 ft."""
    from unittest import mock
    from natural20.spell.eldritch_blast_spell import EldritchBlastSpell

    battle_map, battle, (goblin,) = _eb_battle(campaign, warlock, [('goblin', 'g', 4)])
    # The goblin must survive all three casts: a dead goblin is not pushed.
    # Nine beams of 1d10+5 deal at most 135 (with 100 HP it died in about a
    # quarter of the runs, before the last push).
    goblin.attributes['hp'] = 200
    props = campaign.load_spell('eldritch_blast')
    spell = EldritchBlastSpell(campaign, warlock, 'EldritchBlastSpell', props)

    def cast(choice):
        action = SpellAction.build(campaign, warlock)['next'](['eldritch_blast', 0])
        action = action['next'](choice)['next'](goblin)
        with mock.patch.object(type(warlock), 'ranged_spell_attack',
                               lambda self, battle=None, props=None,
                               advantage=False, disadvantage=False:
                               DieRoll.roll('30')):
            action.resolve(campaign, battle_map, {'battle': battle})
        battle.commit(action)
        return action

    # The level-11 warlock fires 3 beams; every hit beam carries its own push.
    # No push: the goblin keeps its square.
    pos_before = list(battle_map.position_of(goblin))
    action = cast(0)
    pushes = [r for r in action.result if r.get('type') == 'cantrip_push']
    assert not pushes
    assert list(battle_map.position_of(goblin)) == pos_before

    # Half push: each of the 3 beams shoves the goblin 5 ft (1 square) east,
    # away from the warlock standing to its west.
    pos_before = list(battle_map.position_of(goblin))
    action = cast(5)
    pushes = [r for r in action.result if r.get('type') == 'cantrip_push']
    assert len(pushes) == 3
    assert all(p['distance'] == 5 for p in pushes)
    assert list(battle_map.position_of(goblin)) == [pos_before[0] + 3, pos_before[1]]

    # Full push: each beam shoves the full 10 ft (2 squares).
    pos_before = list(battle_map.position_of(goblin))
    action = cast(10)
    pushes = [r for r in action.result if r.get('type') == 'cantrip_push']
    assert len(pushes) == 3
    assert all(p['distance'] == 10 for p in pushes)
    assert list(battle_map.position_of(goblin)) == [pos_before[0] + 6, pos_before[1]]


def test_eldritch_blast_autobuild_takes_full_push(campaign, warlock):
    """``ai_first_only``: AI builds take the first (full-distance) push
    instead of multiplying targets by every push choice."""
    battle_map, battle, (goblin,) = _eb_battle(campaign, warlock, [('goblin', 'g', 4)])
    built = autobuild(campaign, SpellAction, warlock, battle, map=battle_map,
                      match={'select_spell': 'eldritch_blast', 'select_target': goblin})
    built = [b for b in built or [] if b]
    assert built
    for action in built:
        assert action.push_choice_ft == 10


def test_dragonlance_hoopak_alternate_mode_needs_ammo():
    root = ROOT / 'user_levels' / 'dragonlance'
    if not (root / 'items' / 'weapons.yml').is_file():
        pytest.skip('dragonlance campaign submodule not checked out')
    data = yaml.safe_load((root / 'items' / 'weapons.yml').read_text())
    assert data['hoopak']['alternate_modes'] == ['hoopak_sling']
    assert data['hoopak_sling']['type'] == 'ranged_attack'


def test_imported_dragonlance_warlock_loads():
    from tests.ranger_spell_helpers import missing_packs
    root = ROOT / 'user_levels' / 'dragonlance'
    sheet = root / 'characters' / 'chestnut_latchlifter.yml'
    if not sheet.is_file():
        pytest.skip('dragonlance campaign submodule not checked out')
    if missing_packs(['players_handbook_2024', 'xanathars_guide']):
        pytest.skip('expansion packs required by dragonlance not installed')
    session = Session(root_path=str(root), event_manager=EventManager())
    pc = PlayerCharacter.load(session, 'characters/chestnut_latchlifter.yml')
    assert pc.level() == 11
    assert pc.armor_class() == 15
    assert pc.spell_attack_modifier_for(session.load_spell('eldritch_blast')) == 10
    assert pc.immune_to_condition('poisoned') and pc.immune_to_condition('charmed')
    assert free_cast_pool_for(pc, 'summon_fiend') == 'mystic_arcanum_6'
    assert free_cast_pool_for(pc, 'detect_evil_and_good') == 'high_sorcery_spell_1'
    assert free_cast_pool_for(pc, 'comprehend_languages') == 'high_sorcery_spell_2'
    assert pc.has_resource('taunt')
    for spell in json.loads(json.dumps(pc.properties['prepared_spells'])):
        session.load_spell(spell)
