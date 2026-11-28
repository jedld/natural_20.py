"""Terrain elevation / depression rules (see docs/ELEVATION.md).

Covers: feet authoring, step/climb/cliff edge classification,
climbing movement cost, ramps and stairs, jumpable ledges, blocked cliffs,
line-of-sight and light occlusion by high ground, 3D grid distance, fall
damage on cliff faces, and pathfinding cost consistency.
"""

import os
import random
import unittest
import uuid

from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.actions.move_action import MoveAction
from natural20.session import Session
from natural20.utils import elevation as er
from natural20.utils.movement import compute_actual_moves

PROPS = {
    'name': 'cliff map',
    'map': {
        'base': ['..........'] * 8,
        # feet: cols 5..9 are a 6 ft plateau (rows 0..4), rows 5..7 back to 0.
        'elevation': [
            '0 0 0 0 0 6 6 6 6 6',
            '0 0 0 0 0 6 6 6 6 6',
            '0 0 0 0 0 6 6 6 6 6',
            '0 0 0 0 0 6 6 6 6 6',
            '0 0 0 0 0 6 6 6 6 6',
            '0 0 0 0 0 0 0 0 0 0',
            '0 0 0 0 0 0 0 0 0 0',
            '0 0 0 0 0 0 0 0 0 0',
        ],
    },
}


def make_session():
    event_manager = EventManager()
    event_manager.standard_cli()
    return Session(root_path='tests/fixtures', event_manager=event_manager)


class ElevationBasics(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.map = Map(self.session, None, name='cliff', properties=dict(PROPS))

    def test_flat_maps_have_no_elevation(self):
        flat = Map(self.session, None, name='flat', properties={'name': 'f', 'map': {'base': ['..', '..']}})
        self.assertFalse(flat.has_elevation())
        self.assertEqual(flat.elevation_ft_at(0, 0), 0.0)
        self.assertEqual(er.edge_traverse(flat, (0, 0), (1, 0)), 'none')

    def test_feet_authoring(self):
        self.assertAlmostEqual(self.map.elevation_ft_at(5, 0), 6.0, places=2)
        self.assertEqual(self.map.elevation_ft_at(0, 0), 0.0)
        self.assertTrue(self.map.has_elevation())

    def test_step_cliff_classification(self):
        # A 6 ft step is more than one step: climbing both ways.
        self.assertEqual(er.edge_traverse(self.map, (4, 0), (5, 0)), 'climb')
        self.assertEqual(er.edge_traverse(self.map, (5, 0), (4, 0)), 'climb')
        # Same plateau: free.
        self.assertEqual(er.edge_traverse(self.map, (5, 0), (6, 0)), 'free')

    def test_small_step_is_free(self):
        props = {'name': 'step', 'map': {'base': ['..'], 'elevation': ['0 0.4']}}
        m = Map(self.session, None, name='step', properties=props)
        self.assertEqual(er.edge_traverse(m, (0, 0), (1, 0)), 'free')
        self.assertEqual(m.elevation_cliff_edges(1, 0), 0)

    def test_cliff_and_contour_masks(self):
        # Plateau cell (5,0): W (bit 6) neighbor is lower (col 4 is ground).
        mask = self.map.elevation_cliff_edges(5, 0)
        self.assertTrue(mask & er.direction_bit(-1, 0))
        self.assertFalse(mask & er.direction_bit(1, 0))
        # The plateau's south face is at row 4 (row 5 is back to 0 ft).
        south = self.map.elevation_cliff_edges(5, 4)
        self.assertTrue(south & er.direction_bit(0, 1))
        self.assertEqual(self.map.elevation_cliff_edges(0, 0), 0)
        # From the low side the boundary is a contour, not a cliff face of that cell.
        self.assertEqual(self.map.elevation_cliff_edges(4, 0), 0)
        self.assertTrue(self.map.elevation_edge_lines(4, 0) & er.direction_bit(1, 0))

    def test_flying_ignores_elevation_edges(self):
        class Flyer:
            def is_flying(self):
                return True
        self.assertEqual(er.edge_traverse(self.map, (4, 0), (5, 0), Flyer()), 'free')

    def test_climb_cost_extra_grids(self):
        cost = self.map.elevation_climb_cost_grids((4, 0), (5, 0), None)
        self.assertAlmostEqual(cost, 6.0 / self.map.feet_per_grid, places=2)
        # Going down costs no extra (climbing down).
        self.assertEqual(self.map.elevation_climb_cost_grids((5, 0), (4, 0), None), 0.0)

    def test_climb_speed_reduces_cost(self):
        class Climber:
            def is_flying(self):
                return False

            def climb_speed(self):
                return 30
        cost = self.map.elevation_climb_cost_grids((4, 0), (5, 0), Climber())
        self.assertAlmostEqual(cost, 6.0 / 30, places=3)


class ElevationPassability(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.map = Map(self.session, None, name='cliff', properties=dict(PROPS))

    def test_climb_edge_is_passable_sheer_is_not(self):
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        self.assertTrue(self.map.passable(fighter, 5, 0, None, True, origin=(4, 0)))
        sheer = {'name': 'wall', 'map': {'base': ['..'], 'elevation': ['0 20']}}
        m = Map(self.session, None, name='wall', properties=sheer)
        self.assertFalse(m.passable(fighter, 1, 0, None, True, origin=(0, 0)))
        self.assertEqual(er.edge_traverse(m, (0, 0), (1, 0), fighter), 'blocked')

    def test_unclimbable_property_blocks(self):
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        m = Map(self.session, None, name='smooth', properties={
            'name': 'smooth',
            'map': {'base': ['..'], 'elevation': ['0 3']},
        })
        from natural20.item_library.object import Object
        blocker = Object(self.session, m, {'climbable': False, 'passable': True,
                                           'name': 'Smooth wall'})
        m.place_object(blocker, 1, 0, {'climbable': False, 'passable': True})
        self.assertEqual(er.edge_traverse(m, (0, 0), (1, 0), fighter), 'blocked')
        self.assertFalse(m.passable(fighter, 1, 0, None, True, origin=(0, 0)))

    def test_ramp_makes_sheer_edge_walkable(self):
        props = {
            'name': 'ramp',
            'map': {'base': ['..R..'] + ['.....'] * 4,
                    'elevation': ['0 0 6 6 6'] * 5},
            'legend': {'R': {'name': 'Ramp', 'type': 'ramp', 'passable': True}},
        }
        m = Map(self.session, None, name='ramp', properties=props)
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        self.assertEqual(er.edge_traverse(m, (1, 0), (2, 0), fighter), 'climb')
        self.assertTrue(m.passable(fighter, 2, 0, None, True, origin=(1, 0)))
        # Ramps are walkable: no extra climb cost.
        self.assertEqual(m.elevation_climb_cost_grids((1, 0), (2, 0), fighter), 0.0)
        self.assertTrue(m.elevation_is_ramp(2, 0))


class ElevationJumps(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        # 3 ft ledge with a low climb cap: blocked on foot, but jumpable.
        self.map = Map(self.session, None, name='ledge', properties={
            'name': 'ledge',
            'map': {'base': ['...'],
                    'elevation': '0 3 20',
                    'elevation_max_climb_ft': 2},
        })

    def test_blocked_unless_low_ledge(self):
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        # 3 ft ledge over the 2 ft climb cap: blocked but jumpable.
        self.assertEqual(er.edge_traverse(self.map, (0, 0), (1, 0), fighter), 'blocked')
        self.assertTrue(self.map.elevation_jumpable_edge(fighter, (0, 0), (1, 0)))
        # 20 ft wall: blocked and too high to jump.
        self.assertEqual(er.edge_traverse(self.map, (1, 0), (2, 0), fighter), 'blocked')
        self.assertFalse(self.map.elevation_jumpable_edge(fighter, (1, 0), (2, 0)))


class ElevationLineOfSight(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.map = Map(self.session, None, name='cliff', properties=dict(PROPS))

    def test_ridge_blocks_sight_across(self):
        # (4,0) at ground looking east along row 0: the 6 ft plateau blocks.
        self.assertIsNone(self.map.line_of_sight(4, 0, 8, 0))

    def test_same_elevation_sees_along_plateau(self):
        self.assertIsNotNone(self.map.line_of_sight(5, 0, 8, 0))

    def test_lore_above_the_ridge_sees_over(self):
        # A viewer 10 ft above the ground square sees over the 6 ft ridge.
        self.assertIsNotNone(self.map.line_of_sight(4, 0, 8, 0, sight_heights=(13.0, 3.0)))

    def test_elevation_block_los_can_be_disabled(self):
        props = dict(PROPS)
        props['map'] = dict(PROPS['map'])
        props['map']['elevation_block_los'] = False
        m = Map(self.session, None, name='no_los_block', properties=props)
        self.assertIsNotNone(m.line_of_sight(4, 0, 8, 0))

    def test_light_shadowed_by_high_ground(self):
        # A light on the plateau (y=0 row) does not reach the low square (4,0)...
        reached, _visible = self.map.light_in_sight(4, 0, 8, 0)
        self.assertFalse(_visible)
        # ...but lights along the same surface reach fine.
        reached, visible = self.map.light_in_sight(6, 0, 8, 0)
        self.assertTrue(visible)


class ElevationDistance(unittest.TestCase):
    def test_vertical_distance_counts_on_grid(self):
        map_ = Map(make_session(), None, name='cliff', properties=dict(PROPS))
        # Direct check of the helper: a 6 ft step is 2 extra grids (ceil 6/5).
        self.assertEqual(map_._elevation_distance_grids((4, 0), (8, 2)), 2)
        self.assertEqual(map_._elevation_distance_grids((5, 0), (6, 1)), 0)

    def test_distance_between_entities_includes_elevation(self):
        session = make_session()
        map_ = Map(session, None, name='cliff', properties=dict(PROPS))
        battle = Battle(session, map_)
        a = session.npc('goblin')
        b = session.npc('goblin')
        battle.add(a, 'a', position=[4, 0])   # ground
        battle.add(b, 'b', position=[5, 0])   # 6 ft plateau
        # Adjacent squares (2D Chebyshev 1), but 2 grids of vertical => 2.
        self.assertEqual(map_.distance(a, b), 2)


class ElevationMovement(unittest.TestCase):
    def setUp(self):
        random.seed(1234)
        self.session = make_session()
        self.map = Map(self.session, None, name='cliff', properties={
            'name': 'cliff move',
            'map': {
                'base': ['....'] * 4,
                'elevation': ['0 0 3 3'] * 4,
            },
            'player_spawn_points': [],
        })
        self.battle = Battle(self.session, self.map)
        self.fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        self.battle.add(self.fighter, 'a', position=[0, 0])
        self.fighter.reset_turn(self.battle)

    def test_climb_costs_extra_movement(self):
        # Walking two squares east along row 0: (0,0)->(1,0) free,
        # (1,0)->(2,0) climbs 3 ft (cols 2-3 are the plateau).
        movement = compute_actual_moves(self.fighter, [[0, 0], [1, 0], [2, 0]],
                                        self.map, self.battle, 5)
        self.assertEqual(len(movement.movement), 3)
        climb_extra = self.map.elevation_climb_cost_grids((1, 0), (2, 0))
        self.assertGreater(climb_extra, 0)
        spent = movement.original_budget - movement.budget
        self.assertAlmostEqual(spent, 1 + 1 + climb_extra, places=4)

    def test_walked_step_off_a_falls_edge_under_10ft_is_safe(self):
        from natural20.item_library.object import Object
        from natural20.utils.elevation_falls import apply_step_fall
        # Step down from the 3 ft plateau (col 2) to ground (col 1): a 3 ft
        # drop, no dice under the 10 ft threshold, and not a jump so no fall damage.
        cliff = Object(self.session, self.map, {'falls': True, 'passable': True,
                                                'name': 'Cliff edge'})
        self.map.place_object(cliff, 2, 0, {'falls': True, 'passable': True})
        hp_before = self.fighter.hit_points()
        damage = apply_step_fall(self.fighter, self.map, (2, 0), (1, 0),
                                 battle=self.battle, session=self.session)
        self.assertEqual(damage, 0)
        self.assertEqual(self.fighter.hit_points(), hp_before)
        self.assertEqual(self.map.elevation_step_fall_ft((2, 0), (1, 0)) > 0, True)

    def test_tall_falls_edge_deals_damage_and_prone(self):
        from natural20.item_library.object import Object
        from natural20.utils.elevation_falls import apply_step_fall
        tall = Map(self.session, None, name='tall', properties={
            'name': 'tall cliff',
            'map': {'base': ['..'], 'elevation': ['14 0']},  # 14 ft drop
        })
        cliff = Object(self.session, tall, {'falls': True, 'passable': True})
        tall.place_object(cliff, 0, 0, {'falls': True, 'passable': True})
        battle = Battle(self.session, tall)
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        battle.add(fighter, 'a', position=[0, 0])
        hp_before = fighter.hit_points()
        damage = apply_step_fall(fighter, tall, (0, 0), (1, 0),
                                 battle=battle, session=self.session)
        self.assertGreaterEqual(damage, 1)
        self.assertEqual(fighter.hit_points(), hp_before - damage)
        self.assertTrue(fighter.prone())

    def test_fall_dice_caps(self):
        self.assertEqual(er.elevation_fall_die(0), '')
        self.assertEqual(er.elevation_fall_die(9.99), '')
        self.assertEqual(er.elevation_fall_die(15), '1d6')
        self.assertEqual(er.elevation_fall_die(300), '20d6')


class ElevationObjectCache(unittest.TestCase):
    """The per-map elevation index (docs/ELEVATION.md, "Cost and caching")
    caches what placed objects contribute — object ``elevation`` in feet, the
    ``ramp`` / ``stairs`` / ``falls`` flags and ``climbable: false``. It must
    follow map edits, not go stale."""

    def setUp(self):
        self.session = make_session()
        self.map = Map(self.session, None, name='cache map', properties={
            'name': 'cache map',
            'map': {'base': ['....'] * 4, 'elevation': ['0 0 0 0'] * 4},
        })

    def _place(self, props, x, y):
        from natural20.item_library.object import Object
        obj = Object(self.session, self.map, dict(props))
        self.map.place_object(obj, x, y, dict(props))
        return obj

    def test_object_elevation_tracks_place_and_remove(self):
        self.assertEqual(self.map.elevation_ft_at(1, 1), 0.0)
        block = self._place({'elevation': 10, 'passable': True, 'name': 'Block'}, 1, 1)
        self.assertEqual(self.map.elevation_ft_at(1, 1), 10.0)
        self.assertEqual(self.map.elevation_ft_at(1, 2), 0.0)
        self.map.remove(block)
        self.assertEqual(self.map.elevation_ft_at(1, 1), 0.0)

    def test_ramp_and_climbable_flags_track_map_edits(self):
        self.assertFalse(self.map.elevation_is_ramp(2, 2))
        self.assertTrue(er.square_climbable(self.map, 2, 2))
        ramp = self._place({'ramp': True, 'elevation': 20, 'passable': True}, 2, 2)
        self.assertTrue(self.map.elevation_is_ramp(2, 2))
        self.assertEqual(self.map.elevation_ft_at(2, 2), 20.0)
        self.map.remove(ramp)
        self.assertFalse(self.map.elevation_is_ramp(2, 2))

        sheer = self._place({'climbable': False, 'passable': True}, 3, 3)
        self.assertFalse(er.square_climbable(self.map, 3, 3))
        self.map.remove(sheer)
        self.assertTrue(er.square_climbable(self.map, 3, 3))

    def test_rays_over_tall_ground_still_block(self):
        """The tallest-surface fast path must not wave away a real ridge."""
        squares = [(0, 0), (1, 0), (2, 0), (3, 0)]
        self.assertFalse(er.terrain_blocks_ray(self.map, 0, 0, 3, 0, squares=squares))
        self._place({'elevation': 20, 'passable': True}, 1, 0)
        self.assertTrue(er.terrain_blocks_ray(self.map, 0, 0, 3, 0, squares=squares))


class ElevationSerialization(unittest.TestCase):
    def test_to_dict_from_dict_preserves_elevation(self):
        session = make_session()
        map_ = Map(session, None, name='cliff', properties=dict(PROPS))
        data = map_.to_dict()
        self.assertEqual(data['raw_elevation'][5][0], 6.0)
        restored = Map.from_dict(data)
        self.assertAlmostEqual(restored.elevation_ft_at(5, 0), map_.elevation_ft_at(5, 0), places=3)
        self.assertTrue(restored.has_elevation())


class ElevationStatePayload(unittest.TestCase):
    def test_map_state_geometry_carries_elevation(self):
        from natural20.web.map_state import build_map_geometry
        session = make_session()
        map_ = Map(session, None, name='cliff', properties=dict(PROPS))
        geom = build_map_geometry(map_)
        w, h = map_.size
        self.assertEqual(len(geom['elevation']), w * h)
        # row-major: index for (5,0) is 0*w + 5.
        self.assertAlmostEqual(geom['elevation'][5], 6.0, places=2)
        self.assertEqual(geom['elevation'][0], 0.0)
        self.assertGreater(geom['elevation_step_ft'], 0)


class ElevationRegions(unittest.TestCase):
    """``map.elevation_regions`` paint groups (rect / circle / polygon)."""

    def setUp(self):
        self.session = make_session()

    def _map(self, map_block):
        props = {'name': 'regions', 'map': dict(map_block, base=['....'] * 4)}
        return Map(self.session, None, name='regions', properties=props)

    def test_regions_only_map_has_elevation(self):
        m = self._map({'elevation_regions': [
            {'shape': 'rect', 'x': 1, 'y': 1, 'width': 2, 'height': 2, 'elevation': 6},
        ]})
        self.assertTrue(m.has_elevation())
        self.assertEqual(m.elevation_ft_at(1, 1), 6.0)
        self.assertEqual(m.elevation_ft_at(2, 2), 6.0)
        self.assertEqual(m.elevation_ft_at(0, 1), 0.0)
        self.assertEqual(m.elevation_ft_at(3, 3), 0.0)

    def test_rect_clips_to_map_bounds(self):
        m = self._map({'elevation_regions': [
            {'shape': 'rect', 'x': 2, 'y': 2, 'width': 9, 'height': 9, 'elevation': 4},
        ]})
        self.assertEqual(m.elevation_ft_at(3, 3), 4.0)
        self.assertEqual(m.elevation_ft_at(0, 0), 0.0)

    def test_later_regions_win_and_deltas_compose(self):
        m = self._map({'elevation': ['0 0 6 6'] * 4, 'elevation_regions': [
            {'shape': 'rect', 'x': 2, 'y': 0, 'width': 2, 'height': 4, 'lower': 10},
            {'shape': 'rect', 'x': 2, 'y': 2, 'width': 1, 'height': 2, 'raise': 4},
        ]})
        # 6 ft plateau lowered 10 => -4 pit, then one column raised 4 again.
        self.assertEqual(m.elevation_ft_at(2, 0), -4.0)
        self.assertEqual(m.elevation_ft_at(2, 2), 0.0)
        self.assertEqual(m.elevation_ft_at(0, 0), 0.0)

    def test_circle_covers_cells_by_center(self):
        m = self._map({'elevation_regions': [
            {'shape': 'circle', 'cx': 2, 'cy': 2, 'radius': 1.6, 'elevation': 5},
        ]})
        # Cell centers within 1.6 of (2,2): (1,1),(2,1),(1,2),(2,2),(3,2),(2,3)...
        for x, y in [(1, 1), (2, 1), (1, 2), (2, 2), (3, 2), (2, 3)]:
            self.assertEqual(m.elevation_ft_at(x, y), 5.0, (x, y))
        self.assertEqual(m.elevation_ft_at(0, 0), 0.0)
        self.assertEqual(m.elevation_ft_at(3, 3), 0.0)

    def test_polygon_fills_cells_inside_outline(self):
        # Right triangle covering the lower-left of a 4x4 map.
        m = self._map({'elevation_regions': [
            {'shape': 'polygon', 'points': [[0, 0], [4, 0], [0, 4]], 'elevation': 3},
        ]})
        self.assertEqual(m.elevation_ft_at(0, 0), 3.0)
        self.assertEqual(m.elevation_ft_at(1, 1), 3.0)
        self.assertEqual(m.elevation_ft_at(3, 3), 0.0)

    def test_non_convex_polygon_even_odd_rule(self):
        # L-shaped outline: only the L's cells count.
        m = self._map({'elevation_regions': [
            {'shape': 'polygon',
             'points': [[0, 0], [2, 0], [2, 1], [1, 1], [1, 2], [0, 2]],
             'elevation': 2},
        ]})
        self.assertEqual(m.elevation_ft_at(1, 0), 2.0)
        self.assertEqual(m.elevation_ft_at(0, 1), 2.0)
        self.assertEqual(m.elevation_ft_at(1, 1), 0.0)
        self.assertEqual(m.elevation_ft_at(2, 2), 0.0)

    def test_region_edges_drive_rules_and_payload(self):
        from natural20.web.map_state import build_map_geometry
        m = self._map({'elevation_regions': [
            {'shape': 'rect', 'x': 1, 'y': 1, 'width': 2, 'height': 2, 'elevation': -5},
        ]})
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        # Rim edge is a climb (5 ft > 2 ft step); interior stays 'free'.
        self.assertEqual(er.edge_traverse(m, (0, 1), (1, 1), fighter), 'climb')
        self.assertEqual(er.edge_traverse(m, (1, 1), (2, 1), fighter), 'free')
        # Contours only on the region border.
        self.assertTrue(m.elevation_cliff_edges(1, 0) & er.direction_bit(0, 1))
        self.assertEqual(m.elevation_cliff_edges(1, 1), 0)  # nothing lower adjacent
        geom = build_map_geometry(m)
        self.assertEqual(geom['elevation'][1 * 4 + 1], -5.0)

    def test_to_dict_preserves_region_baked_grid(self):
        m = self._map({'elevation_regions': [
            {'shape': 'circle', 'cx': 2, 'cy': 2, 'radius': 1.5, 'elevation': 8},
        ]})
        data = m.to_dict()
        restored = Map.from_dict(data)
        self.assertEqual(restored.elevation_ft_at(2, 2), 8.0)
        self.assertEqual(restored.elevation_ft_at(0, 0), 0.0)


class ElevationFlightAndJump(unittest.TestCase):
    """Flight (Fly spell + innate flyers) and jumps against cliffs/pits."""

    def setUp(self):
        random.seed(1234)
        self.session = make_session()

    def test_fly_spell_grants_real_flight_past_sheer_cliff(self):
        from natural20.spell.fly_spell import FlySpell
        m = Map(self.session, None, name='sheer', properties={
            'name': 'sheer', 'map': {'base': ['..'], 'elevation': ['0 20']},
        })
        battle = Battle(self.session, m)
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        battle.add(fighter, 'a', position=[0, 0])
        # On foot the 20 ft wall is impassable.
        self.assertFalse(m.passable(fighter, 1, 0, battle, True, origin=(0, 0)))
        # Cast Fly on self.
        spell_props = self.session.load_spell('fly')
        spell = FlySpell(self.session, fighter, 'FlySpell', spell_props)
        FlySpell.apply(battle, {
            'type': 'fly_spell', 'source': fighter, 'target': fighter,
            'effect': spell, 'spell': spell_props,
        }, self.session)
        self.assertTrue(fighter.is_flying())
        self.assertGreaterEqual(fighter.fly_speed(), 60)
        self.assertIn('flying', fighter.statuses)
        # Elevation edges no longer apply.
        self.assertEqual(er.edge_traverse(m, (0, 0), (1, 0), fighter), 'free')
        self.assertEqual(m.elevation_climb_cost_grids((0, 0), (1, 0), fighter), 0.0)
        self.assertTrue(m.passable(fighter, 1, 0, battle, True, origin=(0, 0)))
        # Dismissing the spell lands the target and restores the wall
        # (same path concentration break / expiry take).
        effect = fighter.casted_effects[-1]['effect']
        fighter.dismiss_effect(effect)
        self.assertFalse(fighter.is_flying())
        self.assertNotIn('flying', fighter.statuses)
        self.assertEqual(er.edge_traverse(m, (0, 0), (1, 0), fighter), 'blocked')

    def test_fly_spell_expiry_lands_the_target(self):
        from natural20.spell.fly_spell import FlySpell
        m = Map(self.session, None, name='sheer2', properties={
            'name': 'sheer2', 'map': {'base': ['..'], 'elevation': ['0 20']},
        })
        battle = Battle(self.session, m)
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        battle.add(fighter, 'a', position=[0, 0])
        spell_props = self.session.load_spell('fly')
        spell = FlySpell(self.session, fighter, 'FlySpell', spell_props)
        FlySpell.apply(battle, {
            'type': 'fly_spell', 'source': fighter, 'target': fighter,
            'effect': spell, 'spell': spell_props,
        }, self.session)
        self.assertTrue(fighter.is_flying())
        # Time passes the 10-minute duration: the fly_speed effect lapses and
        # the next is_flying() check lands the creature.
        self.session.increment_game_time(601)
        self.assertFalse(fighter.is_flying())
        self.assertEqual(er.edge_traverse(m, (0, 0), (1, 0), fighter), 'blocked')

    def test_innate_flyer_hovers_over_pits(self):
        m = Map(self.session, None, name='pits', properties={
            'name': 'pits',
            'map': {'base': ['...'], 'elevation': ['0 -20 0'],
                    'elevation_max_climb_ft': 5},
        })
        battle = Battle(self.session, m)
        bat = self.session.npc('bat')
        battle.add(bat, 'a', position=[0, 0])
        self.assertTrue(bat.is_flying())  # npc.yml speed_fly -> flying
        self.assertEqual(er.edge_traverse(m, (0, 0), (1, 0), bat), 'free')
        self.assertTrue(m.passable(bat, 1, 0, battle, True, origin=(0, 0)))
        # On foot the same rim edge is climb/blocked, not free.
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        verdict = er.edge_traverse(m, (0, 0), (1, 0), fighter)
        self.assertIn(verdict, ('climb', 'blocked'))

    def test_jump_onto_low_blocked_ledge(self):
        # 3 ft ledge above a 2 ft climb cap: blocked on foot, jumpable.
        m = Map(self.session, None, name='ledge', properties={
            'name': 'ledge',
            'map': {'base': ['..'], 'elevation': ['0 3'],
                    'elevation_max_climb_ft': 2},
        })
        battle = Battle(self.session, m)
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        battle.add(fighter, 'a', position=[0, 0])
        movement = compute_actual_moves(fighter, [[0, 0], [1, 0]], m, battle, 1)
        self.assertEqual(movement.impediment, None)
        self.assertEqual([list(s) for s in movement.movement], [[0, 0], [1, 0]])
        # The path ends on the jumped square: it is a jump start + landing
        # (jump_locations lists squares jumped *over*, so it is excluded).
        self.assertIn([1, 0], [list(s) for s in movement.jump_start_locations])
        self.assertIn([1, 0], [list(s) for s in movement.land_locations])
        # The jump step does not pay the climb surcharge.
        spent = movement.original_budget - movement.budget
        self.assertEqual(spent, 1)

    def test_manual_jump_over_a_deep_chasm_lands_without_falling(self):
        # 20 ft chasm one square wide. With a run-up (long jump 12 ft = 2
        # grids) a manual jump (VTT) crosses it, and the MoveAction fall pass
        # treats jumped squares as controlled descents.
        from natural20.actions.move_action import MoveAction
        from natural20.item_library.object import Object
        m = Map(self.session, None, name='chasm', properties={
            'name': 'chasm',
            'map': {'base': ['.....'], 'elevation': ['0 0 -20 0 0'],
                    'elevation_max_climb_ft': 5},
        })
        cliff = Object(self.session, m, {'falls': True, 'passable': True,
                                         'name': 'Chasm edge'})
        m.place_object(cliff, 2, 0, {'falls': True, 'passable': True})
        battle = Battle(self.session, m)
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        battle.add(fighter, 'a', position=[0, 0])
        # Walked path: (2,0) is a falls edge, 20 ft drop reported for the step.
        walked = compute_actual_moves(fighter, [[0, 0], [1, 0], [2, 0]], m,
                                      battle, 3)
        falls = MoveAction.elevation_fall_steps(None, m, walked)
        self.assertEqual([f[2] for f in falls], [20.0])
        # Manual jump with run-up: (1,0) walks, (2,0)+(3,0) are the jump
        # segment, (4,0) lands on the far rim.
        movement = compute_actual_moves(fighter, [[0, 0], [1, 0], [2, 0],
                                                  [3, 0], [4, 0]], m, battle, 5,
                                        manual_jump=[2, 3])
        self.assertEqual(movement.impediment, None)
        self.assertEqual([list(s) for s in movement.movement],
                         [[0, 0], [1, 0], [2, 0], [3, 0], [4, 0]])
        self.assertIn([2, 0], [list(s) for s in movement.jump_locations])
        self.assertEqual(MoveAction.elevation_fall_steps(None, m, movement), [])


    def test_flying_beast_form_ignores_elevation(self):
        from natural20.entity_class import wild_shape as ws
        m = Map(self.session, None, name='sheer3', properties={
            'name': 'sheer3', 'map': {'base': ['..'], 'elevation': ['0 20']},
        })
        battle = Battle(self.session, m)
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        battle.add(fighter, 'a', position=[0, 0])
        self.assertEqual(er.edge_traverse(m, (0, 0), (1, 0), fighter), 'blocked')
        beast_props = ws._load_beast_yaml(self.session, 'giant_bat')
        ws.assume_form(fighter, 'giant_bat', beast_props)
        self.assertTrue(fighter.is_flying())
        self.assertGreaterEqual(fighter.fly_speed(), 60)
        self.assertEqual(er.edge_traverse(m, (0, 0), (1, 0), fighter), 'free')
        self.assertTrue(m.passable(fighter, 1, 0, battle, True, origin=(0, 0)))
        # Reverting restores the humanoid: no fly speed, wall blocks again.
        ws.revert(fighter)
        self.assertFalse(fighter.is_flying())
        self.assertNotIn('speed_fly', fighter.properties)
        self.assertEqual(er.edge_traverse(m, (0, 0), (1, 0), fighter), 'blocked')


class HoverAltitude(unittest.TestCase):
    """Flying creatures changing altitude as movement (docs/ELEVATION.md)."""

    def setUp(self):
        random.seed(2468)
        self.session = make_session()

    def _flat_map(self, name='flat-hover', size=8):
        m = Map(self.session, None, name=name, properties={
            'name': name, 'map': {'base': ['.' * size] * size},
        })
        return m

    def _flyer(self, battle):
        """Fighter under the Fly spell (60 ft fly speed) with fresh movement."""
        from natural20.spell.fly_spell import FlySpell
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        battle.add(fighter, 'a', position=[0, 0])
        spell_props = self.session.load_spell('fly')
        spell = FlySpell(self.session, fighter, 'FlySpell', spell_props)
        FlySpell.apply(battle, {
            'type': 'fly_spell', 'source': fighter, 'target': fighter,
            'effect': spell, 'spell': spell_props,
        }, self.session)
        fighter.reset_turn(battle)
        return fighter

    def test_hover_altitude_rules(self):
        bat = self.session.npc('bat')  # innate flyer
        self.assertTrue(bat.is_flying())
        # Full change pays 1 foot of movement per foot of altitude.
        self.assertEqual(er.hover_altitude(bat, 20, 30), (20.0, 20.0))
        # Clamped to the movement left (up and down).
        self.assertEqual(er.hover_altitude(bat, 20, 12), (12.0, 12.0))
        bat.altitude_ft = 20
        self.assertEqual(er.hover_altitude(bat, 0, 12), (8.0, 12.0))
        self.assertEqual(er.hover_altitude(bat, -5, 30), (0.0, 20.0))
        # Out of combat (no budget) is free.
        self.assertEqual(er.hover_altitude(bat, 60, None), (60.0, 40.0))
        bat.altitude_ft = 0.0
        # Ground creatures cannot hover.
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        self.assertEqual(er.hover_altitude(fighter, 10, 30), (0.0, 0.0))

    def test_fly_altitude_action_spends_and_clamps_movement(self):
        from natural20.actions.fly_altitude_action import FlyAltitudeAction
        m = self._flat_map()
        battle = Battle(self.session, m)
        fighter = self._flyer(battle)
        state = battle.entity_state_for(fighter)
        state['movement'] = 30
        events = []
        self.session.event_manager.register_event_listener(
            ['fly_altitude'], lambda event: events.append(event))

        action = FlyAltitudeAction(self.session, fighter, 'fly_altitude',
                                   {'altitude_ft': 15})
        self.assertTrue(FlyAltitudeAction.can(fighter, battle))
        battle.action(action)
        battle.commit(action)
        self.assertEqual(fighter.altitude_ft, 15.0)
        self.assertEqual(state['movement'], 15)
        self.assertEqual(len(events), 1)

        # Over-budget hover clamps to what the movement left affords.
        action2 = FlyAltitudeAction(self.session, fighter, 'fly_altitude',
                                    {'altitude_ft': 100})
        battle.action(action2)
        battle.commit(action2)
        self.assertEqual(fighter.altitude_ft, 30.0)
        self.assertEqual(state['movement'], 0)

        # Grounded creatures are refused.
        walker = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        battle.add(walker, 'a', position=[3, 3])
        self.assertFalse(FlyAltitudeAction.can(walker, battle))

    def test_move_with_hover_pays_horizontal_and_vertical(self):
        m = self._flat_map('flat-hover-2')
        battle = Battle(self.session, m)
        fighter = self._flyer(battle)
        state = battle.entity_state_for(fighter)
        state['movement'] = 30
        action = MoveAction(self.session, fighter, 'move')
        action.move_path = [[0, 0], [1, 0], [2, 0], [3, 0]]  # 3 grids = 15 ft
        action.target_altitude_ft = 10
        battle.action(action)
        battle.commit(action)
        self.assertEqual(m.position_of(fighter), [3, 0])
        self.assertEqual(fighter.altitude_ft, 10.0)
        self.assertEqual(state['movement'], 30 - 15 - 10)

    def test_move_hover_clamps_when_budget_runs_short(self):
        m = self._flat_map('flat-hover-3')
        battle = Battle(self.session, m)
        fighter = self._flyer(battle)
        state = battle.entity_state_for(fighter)
        state['movement'] = 30
        action = MoveAction(self.session, fighter, 'move')
        # 6 grids (30 ft) plus 10 ft of climb: more than the 30 ft budget.
        action.move_path = [[0, 0], [1, 0], [2, 0], [3, 0], [4, 0], [5, 0], [6, 0]]
        action.target_altitude_ft = 10
        battle.action(action)
        battle.commit(action)
        # The vertical leg is paid for; the path gives up the last squares.
        self.assertEqual(fighter.altitude_ft, 10.0)
        self.assertEqual(state['movement'], 0)
        self.assertLessEqual(m.position_of(fighter)[0], 5)

    def test_hover_persists_over_save_load(self):
        from natural20.utils.serialization import Serialization
        m = self._flat_map('flat-hover-4')
        battle = Battle(self.session, m)
        bat = self.session.npc('bat')
        battle.add(bat, 'a', position=[1, 1])
        bat.altitude_ft = 25.0
        serializer = Serialization()
        temp_dir = 'tests/fixtures/tmp'
        os.makedirs(temp_dir, exist_ok=True)
        filename = os.path.join(temp_dir, uuid.uuid4().hex)
        try:
            yaml_text = serializer.serialize(self.session, battle, [m], filename=filename)
            new_session, new_battle, new_maps = serializer.deserialize(yaml_text)
            loaded = None
            for entity in new_maps[0].entities:
                if getattr(entity, 'npc_type', None) == 'bat':
                    loaded = entity
                    break
            self.assertIsNot(loaded, None)
            self.assertTrue(loaded.is_flying())
            self.assertEqual(float(loaded.altitude_ft), 25.0)
        finally:
            if os.path.exists(filename):
                os.remove(filename)

    def test_renderers_expose_hover_state(self):
        from natural20.web.json_renderer import JsonRenderer
        from natural20.web.map_state import entities_from_tiles, flatten_tiles
        m = self._flat_map('flat-hover-5')
        battle = Battle(self.session, m)
        fighter = self._flyer(battle)
        fighter.altitude_ft = 20.0
        tiles = JsonRenderer(m, battle).render(entity_pov=[fighter])
        flat = flatten_tiles(tiles)
        token_tiles = [t for t in flat if t.get('id') == fighter.entity_uid]
        self.assertTrue(token_tiles)
        tile = token_tiles[0]
        self.assertEqual(float(tile.get('altitude_ft') or 0.0), 20.0)
        self.assertTrue(tile.get('flying'))
        entries = entities_from_tiles(flat, m)
        entry = next(e for e in entries if e['uid'] == fighter.entity_uid)
        self.assertTrue(entry['flying'])
        self.assertEqual(float(entry['altitude_ft']), 20.0)


class ElevationTileOverrides(unittest.TestCase):
    """``map.elevation_overrides``: individual tiles prevail over grid rows
    and every ``elevation_regions`` paint group (edit-mode elevation layer)."""

    def setUp(self):
        self.session = make_session()

    def _map(self, map_block):
        props = {'name': 'ovr', 'map': dict(map_block, base=['....'] * 4)}
        return Map(self.session, None, name='ovr', properties=props)

    def test_override_beats_grid_rows(self):
        m = self._map({
            'elevation': ['0 0 0 0', '5 5 5 5', '5 5 5 5', '0 0 0 0'],
            'elevation_overrides': [{'x': 1, 'y': 1, 'elevation': -3}],
        })
        self.assertEqual(m.elevation_ft_at(1, 1), -3.0)
        self.assertEqual(m.elevation_ft_at(0, 1), 5.0)

    def test_override_beats_regions(self):
        m = self._map({
            'elevation_regions': [
                {'shape': 'rect', 'x': 0, 'y': 0, 'width': 4, 'height': 4, 'elevation': 10},
            ],
            'elevation_overrides': [
                {'x': 1, 'y': 1, 'elevation': 0},
            ],
        })
        self.assertEqual(m.elevation_ft_at(1, 1), 0.0)
        self.assertEqual(m.elevation_ft_at(2, 2), 10.0)

    def test_overrides_alone_enable_elevation(self):
        m = self._map({'elevation_overrides': [{'x': 2, 'y': 3, 'elevation': 4}]})
        self.assertTrue(m.has_elevation())
        self.assertEqual(m.elevation_ft_at(2, 3), 4.0)
        self.assertEqual(m.elevation_ft_at(0, 0), 0.0)

    def test_out_of_bounds_and_malformed_entries_ignored(self):
        m = self._map({
            'elevation': ['7 7 7 7'] * 4,
            'elevation_overrides': [
                {'x': 99, 'y': 0, 'elevation': 2},
                {'x': 'a', 'y': 0, 'elevation': 2},
                {'y': 0, 'elevation': 2},
                42,
            ],
        })
        self.assertEqual(m.elevation_ft_at(0, 0), 7.0)

    def test_override_survives_serialization(self):
        m = self._map({
            'elevation_regions': [
                {'shape': 'rect', 'x': 0, 'y': 0, 'width': 3, 'height': 3, 'elevation': 10},
            ],
            'elevation_overrides': [{'x': 1, 'y': 1, 'elevation': 0}],
        })
        payload = m.to_dict()
        self.assertEqual(payload['raw_elevation'][1][1], 0.0)
        self.assertEqual(payload['raw_elevation'][2][2], 10.0)


if __name__ == '__main__':
    unittest.main()
