"""Wall of Force (SRD): invisible impassable force barrier — shapes, LOS
*not* blocked, movement/attack/spell lines blocked, occupant displacement,
dispel immunity, disintegrate destruction and save/load."""
from pathlib import Path

import pytest  # noqa: F401  (forced_save harness uses pytest helpers)

from natural20.actions.attack_action import AttackAction
from natural20.die_roll import DieRoll
from natural20.spell.objects.wall_of_force import (
    WallOfForceTile,
    force_wall_blocks_line,
    line_crosses_squares,
    wall_of_force_squares,
)
from natural20.spell.wall_of_force_spell import (
    WallOfForceSpell,
    displacement_square,
)
from natural20.spell.wizard_spells import DispelMagicSpell
from natural20.utils.dispel import zones_at
from natural20.web.map_state import classify_object_kind

from tests.ranger_spell_helpers import Arena

CENTER = [8, 8]


def _wall_arena(tmp_path, spells=('wall_of_force',)):
    return Arena(tmp_path, caster='wizard', spells=list(spells))


def _zone(arena):
    return next(z for z in arena.battle.active_zones if z.name == 'wall_of_force')


def _tiles(arena):
    return [o for o in arena.map.interactable_objects if o.properties.get('wall_of_force')]


def test_wall_shape_centered_and_clipped():
    class FakeMap:
        size = (16, 16)
        feet_per_grid = 5
    squares = wall_of_force_squares(FakeMap(), (8, 8), 'wall', wall_length_ft=50)
    assert len(squares) == 10
    assert {s for s in squares} == {(x, 8) for x in range(3, 13)}
    ns = wall_of_force_squares(FakeMap(), (8, 8), 'wall_ns', wall_length_ft=50)
    assert {s for s in ns} == {(8, y) for y in range(3, 13)}


def test_sphere_shape_is_ring():
    class FakeMap:
        size = (16, 16)
        feet_per_grid = 5
    squares = wall_of_force_squares(FakeMap(), (8, 8), 'sphere', sphere_radius_ft=10)
    assert len(squares) == 12
    assert (8, 8) not in squares          # the dome interior is open
    assert (6, 8) in squares and (9, 9) in squares


def test_line_crossing_helper():
    wall = {(5, y) for y in range(0, 10)}
    assert line_crosses_squares((3, 2), (7, 2), wall)
    assert not line_crosses_squares((3, 2), (4, 2), wall)
    assert not line_crosses_squares((3, 2), (3, 4), wall)


def test_build_chain_carries_shape_and_size(tmp_path):
    arena = _wall_arena(tmp_path)
    action = arena.build('wall_of_force', 5, 'sphere', 10, CENTER)
    assert action.spell_action.shape == 'sphere'
    assert action.spell_action.size_ft == 10.0


def test_cube_shape_is_hollow_ring():
    class FakeMap:
        size = (16, 16)
        feet_per_grid = 5
    squares = wall_of_force_squares(FakeMap(), (8, 8), 'cube', cube_side_ft=20)
    assert len(squares) == 12                      # 4x4 shell
    assert (8, 8) not in squares                   # interior is open
    assert (6, 8) in squares and (9, 9) in squares


def test_slider_size_shortens_the_wall(tmp_path):
    arena = _wall_arena(tmp_path)
    arena.cast('wall_of_force', 5, 'wall', 30, CENTER)
    zone = _zone(arena)
    assert len(zone._square_set) == 6              # 30 ft / 5 ft squares
    assert len(_tiles(arena)) == 6


def test_slider_size_is_clamped_to_yaml_caps(tmp_path):
    arena = _wall_arena(tmp_path)
    action = arena.build('wall_of_force', 5, 'wall', 999, CENTER)
    assert action.spell_action.size_ft == 100.0    # YAML wall_length cap
    action = arena.build('wall_of_force', 5, 'wall', 1, CENTER)
    assert action.spell_action.size_ft == 5.0      # one panel minimum
    action = arena.build('wall_of_force', 5, 'cube', 999, CENTER)
    assert action.spell_action.size_ft == 50.0     # YAML cube_side cap


def test_autobuild_accepts_numeric_size(tmp_path):
    """Agents (MCP/LLM) pass the size as a plain number in match."""
    from natural20.actions.spell_action import SpellAction
    from natural20.utils.action_builder import autobuild
    arena = _wall_arena(tmp_path)
    actions = autobuild(
        arena.session, SpellAction, arena.caster, arena.battle,
        map=arena.map, auto_target=True,
        match={'select_spell': ['wall_of_force'],
               'select_choice': ['wall'],
               'select_slider': [30]},
    )
    assert actions
    assert all(act.spell_action.size_ft == 30.0 for act in actions)
    # Omitting the slider entry falls back to the default (full length).
    actions = autobuild(
        arena.session, SpellAction, arena.caster, arena.battle,
        map=arena.map, auto_target=True,
        match={'select_spell': ['wall_of_force'],
               'select_choice': ['wall']},
    )
    assert actions
    assert all(act.spell_action.size_ft == 100.0 for act in actions)


def test_cast_creates_zone_and_tiles(tmp_path):
    arena = _wall_arena(tmp_path)
    arena.cast('wall_of_force', 5, 'wall', 100, CENTER)
    zone = _zone(arena)
    assert len(zone._square_set) == 16  # 100 ft clipped to the 16-wide map
    assert zone.undispellable and zone.disintegrate_destroys
    assert len(_tiles(arena)) == 16
    # Concentration on the caster.
    assert arena.caster.concentration is not None
    assert arena.caster.concentration.zone is zone


def test_wall_is_invisible_los_passes_through(tmp_path):
    arena = _wall_arena(tmp_path)
    arena.cast('wall_of_force', 5, 'wall_ns', 100, [5, 8])
    # Not opaque: straight down the row of sight the wall does not block.
    assert arena.map.line_of_sight(3, 8, 9, 8)
    assert not arena.map.opaque(5, 8, origin=(3, 8))
    # But the VTT can still see the squares themselves.
    tiles = _tiles(arena)
    at = next(o for o in tiles if tuple(arena.map.interactable_objects[o]) == (5, 8))
    assert arena.map.can_see_square(arena.goblin, (5, 8))
    assert arena.map.can_see(arena.goblin, at)


def test_movement_blocked(tmp_path):
    arena = _wall_arena(tmp_path)
    arena.cast('wall_of_force', 5, 'wall_ns', 100, [5, 2])
    # (4,2) -> (5,2) crosses the wall.
    assert not arena.map.passable(arena.goblin, 5, 2, arena.battle, origin=(4, 2))
    assert not arena.map.passable(arena.caster, 5, 2, arena.battle, origin=(6, 2))
    # Parallel movement is fine.
    assert arena.map.passable(arena.goblin, 4, 3, arena.battle, origin=(4, 2))


def test_sphere_encloses_its_interior(tmp_path):
    arena = _wall_arena(tmp_path)
    arena.map.move_to(arena.goblin, 8, 8, arena.battle)
    arena.cast('wall_of_force', 5, 'sphere', 10, CENTER)
    # Inside the 6..9 ring: stepping onto the shell is blocked.
    assert not arena.map.passable(arena.goblin, 6, 8, arena.battle, origin=(7, 8))
    assert arena.map.passable(arena.goblin, 8, 7, arena.battle, origin=(8, 8))


def test_cast_cube_encloses_and_pushes_outward(tmp_path):
    arena = _wall_arena(tmp_path)
    arena.map.move_to(arena.goblin, 6, 8, arena.battle)   # on the cube shell
    arena.cast('wall_of_force', 5, 'cube', 20, CENTER)
    zone = _zone(arena)
    assert len(zone._square_set) == 12                     # 4x4 ring at 20 ft
    # The goblin on the west wall is pushed outward (away from the center).
    assert arena.map.entities[arena.goblin] == [5, 8] or \
        tuple(arena.map.entities[arena.goblin]) not in zone._square_set
    assert not arena.map.passable(arena.caster, 6, 8, arena.battle, origin=(7, 8))


def test_flyers_can_pass_over_the_wall():
    tile = WallOfForceTile.__new__(WallOfForceTile)
    tile.properties = {'height_ft': 10.0}

    class Flyer:
        def __init__(self, altitude):
            self.altitude_ft = altitude

        def is_flying(self):
            return True

    class Walker:
        pass

    tile.map = None
    assert tile.passable_for(Flyer(15), (0, 0)) is True
    assert tile.passable_for(Flyer(5), (0, 0)) is False
    assert tile.passable_for(Walker(), (0, 0)) is False
    # Immune to all damage.
    assert tile.take_damage(10) == 0


def test_creatures_in_the_wall_are_pushed_aside(tmp_path):
    arena = _wall_arena(tmp_path)
    # Goblin sits on the wall line at (5,8); the caster (2,2) is north of it.
    arena.map.move_to(arena.goblin, 5, 8, arena.battle)
    events = []
    arena.session.event_manager.register_event_listener(
        'wall_of_force_pushed', lambda event: events.append(event))
    arena.cast('wall_of_force', 5, 'wall', 100, CENTER)
    pos = arena.map.entities[arena.goblin]
    assert tuple(pos) not in _zone(arena)._square_set
    assert list(pos) == [5, 9]  # pushed to the far side, away from the caster
    assert events and events[0]['target'] is arena.goblin


def test_ranged_attack_cannot_shoot_through(tmp_path):
    arena = _wall_arena(tmp_path)
    arena.cast('wall_of_force', 5, 'wall_ns', 100, [5, 2])
    attack = AttackAction(arena.session, arena.ally, 'attack')
    attack.using = 'longbow'
    attack.target = arena.goblin
    attack.validate(battle_map=arena.map, target=arena.goblin, battle=arena.battle)
    assert 'validation.attack.force_wall' in [str(e) for e in attack.errors]
    # The ally itself stands behind the wall from the goblin — same block.
    attack2 = AttackAction(arena.session, arena.goblin, 'attack')
    attack2.using = 'shortsword'
    attack2.target = arena.ally
    attack2.validate(battle_map=arena.map, target=arena.ally, battle=arena.battle)
    assert 'validation.attack.force_wall' in [str(e) for e in attack2.errors]


def test_spells_cannot_be_aimed_through(tmp_path):
    arena = _wall_arena(tmp_path, spells=('wall_of_force', 'cure_wounds', 'firebolt'))
    arena.cast('wall_of_force', 5, 'wall_ns', 100, [5, 2])
    action = arena.build('firebolt', 1, arena.goblin, caster=arena.caster)
    action.validate(battle_map=arena.map, target=arena.goblin, battle=arena.battle)
    assert 'spell.force_wall.blocks_spell_line' in [i.key for i in action.validation_issues]
    # A spell on the caster's own side is fine.
    ok = arena.build('cure_wounds', 1, arena.caster, caster=arena.caster)
    ok.validate(battle_map=arena.map, target=arena.caster, battle=arena.battle)
    assert 'spell.force_wall.blocks_spell_line' not in [i.key for i in ok.validation_issues]


def test_dispel_magic_has_no_effect(tmp_path):
    arena = _wall_arena(tmp_path, spells=('wall_of_force', 'dispel_magic'))
    zone = None
    arena.cast('wall_of_force', 5, 'wall', 100, CENTER)
    zone = _zone(arena)

    events = []
    arena.session.event_manager.register_event_listener(
        'dispel_magic', lambda event: events.append(event))

    # Even a guaranteed check success ends nothing (higher slot than the wall).
    original = DispelMagicSpell._dispel_check
    DispelMagicSpell._dispel_check = lambda self, e, b, sa: DieRoll.roll('20')
    try:
        arena.cast('dispel_magic', 5, CENTER)
    finally:
        DispelMagicSpell._dispel_check = original

    assert not zone._dismissed
    assert len(_tiles(arena)) == 16
    assert events and events[0]['outcomes'][0]['ended'] is False
    assert events[0]['outcomes'][0]['undispellable'] is True


def test_disintegrate_destroys_the_wall_instantly(tmp_path):
    arena = _wall_arena(tmp_path, spells=('wall_of_force', 'disintegrate'))
    arena.cast('wall_of_force', 5, 'wall', 100, CENTER)
    zone = _zone(arena)
    assert zones_at(arena.battle, arena.map, CENTER) == [zone]

    events = []
    arena.session.event_manager.register_event_listener(
        'disintegrate_wall', lambda event: events.append(event))

    action = arena.build('disintegrate', 6, CENTER)
    action.resolve(arena.session, arena.map, {'battle': arena.battle})
    arena.battle.commit(action)

    assert zone._dismissed
    assert _tiles(arena) == []
    assert arena.caster.concentration is None
    assert events and events[0]['destroyed'] is True


def test_save_load_round_trip(tmp_path):
    arena = _wall_arena(tmp_path)
    arena.cast('wall_of_force', 5, 'sphere', 10, CENTER)
    session2, battle2, maps2 = arena.round_trip()
    zone2 = next(z for z in battle2.active_zones if z.name == 'wall_of_force')
    assert len(zone2._square_set) == 12
    assert zone2.undispellable and zone2.disintegrate_destroys
    tiles2 = [o for o in maps2['field'].interactable_objects
              if o.properties.get('wall_of_force')]
    assert len(tiles2) == 12
    assert all(isinstance(o, WallOfForceTile) for o in tiles2)
    # Restored zone still ticks with the battle.
    assert zone2.battle is battle2


def test_force_wall_hook_finds_zones(tmp_path):
    arena = _wall_arena(tmp_path)
    arena.cast('wall_of_force', 5, 'wall_ns', 100, [5, 8])
    assert force_wall_blocks_line(arena.map, (3, 8), (7, 8))
    assert not force_wall_blocks_line(arena.map, (3, 8), (4, 8))


def test_wall_tile_classifies_for_3d():
    assert classify_object_kind({'type': 'wall_of_force_tile',
                                 'name': 'Wall of Force'}) == 'force_wall'


def test_spell_class_registration():
    from natural20.utils.spell_loader import load_spell_class, spell_is_implemented
    assert load_spell_class('WallOfForceSpell') is WallOfForceSpell
    assert spell_is_implemented('wall_of_force') is True


def test_displacement_prefers_side_away_from_caster():
    class FakeMap:
        size = (16, 16)
        feet_per_grid = 5

        def placeable(self, entity, x, y):
            return 0 <= x < 16 and 0 <= y < 16

    squares = {(x, 8) for x in range(0, 16)}
    dest = displacement_square(FakeMap(), None, (5, 8), 'wall', (8, 8),
                               squares, caster_pos=(2, 2))
    assert dest == (5, 9)  # caster is above the wall row -> push downward
    dest = displacement_square(FakeMap(), None, (5, 8), 'wall', (8, 8),
                               squares, caster_pos=(2, 14))
    assert dest == (5, 7)
