"""Wave-3 D&D Beyond PvP import coverage (Zavra Stonecrown, paladin 11).

The SRD spell stubs wired up for the Oath of Devotion paladin sheet: Aid,
Command, Find Steed, Prayer of Healing and Zone of Truth, plus the SRD 5.2
class features Faithful Steed (level 5 free cast), Smite of Protection
(half cover after Divine Smite) and Holy Nimbus (Holy Ward + radiant aura).
"""
import random

import pytest

from natural20.actions.spell_action import SpellAction
from natural20.battle import Battle
from natural20.die_roll import DieRoll
from natural20.map import Map
from natural20.npc import Npc
from natural20.player_character import PlayerCharacter
from natural20.utils.class_mechanics import extra_prepared_spells
from natural20.utils.holy_nimbus import (
    HOLY_NIMBUS_POOL,
    apply_smite_of_protection,
    holy_ward_save_advantage,
)
from natural20.utils.spell_loader import spell_is_implemented
from tests.ranger_spell_helpers import make_campaign

SPELLS = ['aid', 'command', 'find_steed', 'prayer_of_healing', 'zone_of_truth']
PACKS = ['players_handbook_2024']


def paladin_props(**extra):
    props = {
        'name': 'Paladin', 'entity_uid': 'paladin', 'race': 'human',
        'classes': {'paladin': 11}, 'level': 11,
        'sacred_oath': 'oath_of_devotion',
        'max_hp': 90, 'hp': 90, 'hit_die': 'inherit',
        'ability': {'str': 18, 'dex': 12, 'con': 15, 'int': 11, 'wis': 11, 'cha': 20},
        'saving_throw_proficiencies': ['wis', 'cha'],
        'prepared_spells': list(SPELLS),
        'equipped': ['plate', 'battleaxe'],
        'inventory': [{'type': 'plate', 'qty': 1}, {'type': 'battleaxe', 'qty': 1}],
        'token': ['P'], 'group': 'a',
    }
    props.update(extra)
    return props


class PaladinArena:
    """Caster (Oath of Devotion paladin 11) at (2, 2), ally at (3, 2),
    goblins at (6, 2) / (7, 2) on an open field (SRD 5.2 ruleset)."""

    def __init__(self, tmp_path, seed=5, with_battle=True):
        random.seed(seed)
        self.session = make_campaign(tmp_path, '5e-2024', PACKS)
        self.map = Map(self.session, 'maps/field')
        self.session.register_map('field', self.map)
        self.battle = Battle(self.session, self.map) if with_battle else None
        self.caster = PlayerCharacter(self.session, paladin_props())
        self.ally = PlayerCharacter(self.session,
                                    paladin_props(name='Ally', entity_uid='ally'))
        self.goblin = Npc(self.session, 'goblin', {'name': 'g1'})
        self.goblin2 = Npc(self.session, 'goblin', {'name': 'g2'})
        placements = [(self.caster, 2, 2, 'a'), (self.ally, 3, 2, 'a'),
                      (self.goblin, 6, 2, 'b'), (self.goblin2, 7, 2, 'b')]
        for entity, x, y, group in placements:
            self.session.register_entity(entity)
            self.map.add(entity, x, y, group)
            if self.battle is not None:
                self.battle.add(entity, group, add_to_initiative=True)
        if self.battle is not None:
            self.battle.start(combat_order=[self.caster, self.ally,
                                            self.goblin, self.goblin2])
            for entity, *_ in placements:
                entity.reset_turn(self.battle)
        for level in range(1, 7):
            self.caster.spell_slots.setdefault('paladin', {})[level] = 3

    def build(self, spell, level, *targets, caster=None):
        step = SpellAction.build(self.session, caster or self.caster)['next']([spell, level])
        queue = list(targets)
        while isinstance(step, dict):
            step = step['next'](queue.pop(0))
        return step

    def cast(self, spell, level, *targets, caster=None):
        caster = caster or self.caster
        if self.battle is not None:
            caster.reset_turn(self.battle)
        action = self.build(spell, level, *targets, caster=caster)
        if self.battle is not None:
            self.battle.action(action)
            self.battle.commit(action)
        else:
            action.resolve(self.session, self.map, {'battle': None})
            for item in action.result:
                SpellAction.apply(None, item, self.session)
        return action


def _fail_save(monkeypatch, entity):
    monkeypatch.setattr(entity, 'save_throw', lambda *a, **k: DieRoll.roll('1'))


def _save_save(monkeypatch, entity):
    monkeypatch.setattr(entity, 'save_throw', lambda *a, **k: DieRoll.roll('30'))


def test_spells_are_now_implemented():
    for slug in SPELLS:
        assert spell_is_implemented(slug)


# --- paladin class features -------------------------------------------------

def test_faithful_steed_feature_and_pool(tmp_path):
    paladin = PaladinArena(tmp_path).caster
    assert paladin.class_feature('faithful_steed')
    pool = paladin.get_resource('faithful_steed')
    assert pool is not None and pool.max_value == 1
    # Find Steed is always prepared via the free-cast feature.
    assert 'find_steed' in extra_prepared_spells(paladin)


def test_oath_features_placed_by_pack(tmp_path):
    paladin = PaladinArena(tmp_path).caster
    assert paladin.class_feature('smite_of_protection')
    assert paladin.class_feature('holy_nimbus')
    pool = paladin.get_resource(HOLY_NIMBUS_POOL)
    assert pool is not None and pool.max_value == 1


# --- Aid ---------------------------------------------------------------------

def test_aid_raises_max_and_current_hp(tmp_path):
    arena = PaladinArena(tmp_path)
    ally = arena.ally
    ally.set_hp(40)
    base_max = ally.max_hp()
    arena.cast('aid', 2, ally)
    assert ally.max_hp() == base_max + 5
    assert ally.hp() == 45
    assert ally.has_effect('max_hp_bonus')


def test_aid_upcast_scales(tmp_path):
    arena = PaladinArena(tmp_path)
    ally = arena.ally
    ally.set_hp(40)
    base_max = ally.max_hp()
    arena.cast('aid', 3, ally)
    assert ally.max_hp() == base_max + 10
    spell = next(e['effect'] for e in arena.caster.casted_effects
                 if type(e['effect']).__name__ == 'AidSpell')
    arena.caster.dismiss_effect(spell)
    assert ally.max_hp() == base_max


# --- Command -----------------------------------------------------------------

def test_command_applies_the_directive(tmp_path, monkeypatch):
    arena = PaladinArena(tmp_path)
    _fail_save(monkeypatch, arena.goblin)
    arena.cast('command', 1, ['flee', 'flee'], arena.goblin)
    assert 'commanded' in arena.goblin.statuses


def test_command_flee_makes_generic_ai_run(tmp_path, monkeypatch):
    from natural20.actions.move_action import MoveAction
    from natural20.generic_controller import GenericController
    arena = PaladinArena(tmp_path)
    _fail_save(monkeypatch, arena.goblin)
    arena.cast('command', 1, ['flee', 'flee'], arena.goblin)
    arena.battle.set_current_turn(arena.goblin)
    arena.goblin.reset_turn(arena.battle)
    controller = GenericController(arena.session)
    move = controller.move_for(arena.goblin, arena.battle)
    # flee_choice spends the Dash first, then runs; check the run step.
    if getattr(move, 'action_type', None) == 'dash':
        moves = [m for m in controller._compute_available_moves(arena.goblin, arena.battle)
                 if isinstance(m, MoveAction)]
        move = controller._command_move(arena.goblin, arena.battle,
                                        controller._command_directive(arena.goblin),
                                        moves)
    assert isinstance(move, MoveAction)
    end = tuple(move.move_path[-1])
    start = arena.map.position_of(arena.goblin)
    caster_pos = arena.map.position_of(arena.caster)

    def cheb(a, b):
        return max(abs(int(a[0]) - int(b[0])), abs(int(a[1]) - int(b[1])))

    assert cheb(end, caster_pos) > cheb(start, caster_pos)


def test_command_halt_forbids_action_and_move(tmp_path, monkeypatch):
    from natural20.generic_controller import GenericController
    arena = PaladinArena(tmp_path)
    _fail_save(monkeypatch, arena.goblin)
    arena.cast('command', 1, ['halt', 'halt'], arena.goblin)
    controller = GenericController(arena.session)
    assert controller.select_action(
        arena.battle, arena.goblin,
        arena.goblin.available_actions(arena.session, arena.battle)) is None
    assert controller.move_for(arena.goblin, arena.battle) is None


def test_command_saved_target_is_not_commanded(tmp_path, monkeypatch):
    arena = PaladinArena(tmp_path)
    _save_save(monkeypatch, arena.goblin)
    arena.cast('command', 1, ['grovel', 'grovel'], arena.goblin)
    assert 'commanded' not in arena.goblin.statuses


# --- Find Steed ---------------------------------------------------------------

def test_find_steed_summons_scaled_steed(tmp_path):
    arena = PaladinArena(tmp_path)
    arena.cast('find_steed', 2, ['celestial', 'celestial'], [5, 5])
    steed = arena.map.thing_at(5, 5)
    if isinstance(steed, (list, tuple)):
        steed = steed[0]
    assert steed is not None
    assert steed.max_hp() == 25  # 5 + 10 x spell level
    assert steed.armor_class() == 12  # 10 + spell level
    assert steed in arena.battle.entities  # shares the fight like a familiar


def test_find_steed_recast_replaces_the_steed(tmp_path):
    arena = PaladinArena(tmp_path)
    arena.cast('find_steed', 2, ['celestial', 'celestial'], [5, 5])
    first = arena.map.thing_at(5, 5)
    if isinstance(first, (list, tuple)):
        first = first[0]
    arena.cast('find_steed', 2, ['fey', 'fey'], [5, 6])
    assert first not in arena.map.entities
    second = arena.map.thing_at(5, 6)
    if isinstance(second, (list, tuple)):
        second = second[0]
    assert second is not None and second is not first


# --- Prayer of Healing ---------------------------------------------------------

def test_prayer_of_healing_blocked_in_combat(tmp_path):
    arena = PaladinArena(tmp_path)
    assert not SpellAction.can_cast(arena.caster, arena.battle, 'prayer_of_healing')


def test_prayer_of_healing_heals_once_per_long_rest(tmp_path):
    arena = PaladinArena(tmp_path)
    ally = arena.ally
    paladin = arena.caster
    ally.set_hp(10)

    def pray(target):
        action = arena.build('prayer_of_healing', 2, target)
        action.resolve(arena.session, arena.map, {'battle': None})
        for item in action.result:
            SpellAction.apply(None, item, arena.session)

    pray(ally)
    # Short-rest benefits (hit dice) + flat 2d8: a solid recovery from 10 HP.
    assert ally.hp() > 12
    assert ally.properties.get('prayer_of_healing') is not None

    # The same creature cannot benefit again before a long rest.
    ally.set_hp(5)
    pray(ally)
    assert ally.hp() == 5

    paladin.long_rest(battle=arena.battle, force=True)
    ally.long_rest(battle=arena.battle, force=True)
    pray(ally)
    assert ally.hp() > 5


# --- Zone of Truth -------------------------------------------------------------

def test_zone_of_truth_forces_saves_and_blocks_speech(tmp_path, monkeypatch):
    from natural20.utils.action_restrictions import restricted_kinds
    arena = PaladinArena(tmp_path)
    _fail_save(monkeypatch, arena.goblin)
    arena.cast('zone_of_truth', 2, arena.map.position_of(arena.goblin))
    zones = [z for z in arena.battle.active_zones if z.name == 'zone_of_truth']
    assert zones
    assert 'zone_of_truth' in arena.goblin.statuses
    assert 'speak' in restricted_kinds(arena.goblin)


def test_zone_of_truth_saved_creature_unaffected(tmp_path, monkeypatch):
    from natural20.utils.action_restrictions import restricted_kinds
    arena = PaladinArena(tmp_path)
    _save_save(monkeypatch, arena.goblin)
    arena.cast('zone_of_truth', 2, arena.map.position_of(arena.goblin))
    assert 'zone_of_truth' not in arena.goblin.statuses
    assert 'speak' not in restricted_kinds(arena.goblin)


# --- Smite of Protection --------------------------------------------------------

def test_smite_of_protection_grants_cover_until_next_turn(tmp_path):
    arena = PaladinArena(tmp_path)
    paladin = arena.caster
    base_ac = paladin.armor_class()
    apply_smite_of_protection(arena.battle, paladin)
    assert paladin.armor_class() == base_ac + 2
    # Ends when the paladin's next turn starts.
    for hook in list(paladin.entity_event_hooks.get('start_of_turn', [])):
        effect = hook.get('effect')
        if getattr(effect, 'id', '').startswith('smite_of_protection'):
            getattr(hook['handler'], hook['method'])(paladin, {'effect': effect})
    assert paladin.armor_class() == base_ac


# --- Holy Nimbus -----------------------------------------------------------------

def _start_holy_nimbus(arena):
    from natural20.actions.holy_nimbus_action import HolyNimbusAction
    paladin = arena.caster
    battle = arena.battle
    paladin.reset_turn(battle)
    action = HolyNimbusAction.build(arena.session, paladin)
    battle.action(action)
    battle.commit(action)
    return paladin


def test_holy_nimbus_action_starts_ward_and_zone(tmp_path):
    arena = PaladinArena(tmp_path)
    paladin = _start_holy_nimbus(arena)
    assert paladin.has_effect('holy_nimbus')
    assert paladin.resource_value(HOLY_NIMBUS_POOL) == 0
    zones = [z for z in arena.battle.active_zones if z.name == 'holy_nimbus']
    assert zones


def test_holy_nimbus_burns_enemies_at_turn_start(tmp_path):
    arena = PaladinArena(tmp_path)
    _start_holy_nimbus(arena)
    arena.map.move_to(arena.goblin, 3, 3) if hasattr(arena.map, 'move_to') \
        else arena.map.move(arena.goblin, 3, 3)
    zone = next(z for z in arena.battle.active_zones if z.name == 'holy_nimbus')
    assert zone.contains(arena.map.position_of(arena.goblin))
    hp_before = arena.goblin.hp()
    zone.on_turn_start(arena.goblin)
    assert arena.goblin.hp() < hp_before


def test_holy_ward_advantage_only_vs_fiend_or_undead(tmp_path):
    arena = PaladinArena(tmp_path)
    paladin = _start_holy_nimbus(arena)
    skeleton = Npc(arena.session, 'skeleton', {'name': 'sk1'})
    assert holy_ward_save_advantage(paladin, skeleton)
    assert not holy_ward_save_advantage(paladin, arena.goblin)
    assert not holy_ward_save_advantage(arena.ally, skeleton)
