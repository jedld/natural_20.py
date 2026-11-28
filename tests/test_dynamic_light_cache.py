"""Dynamic lighting must not scan every Ground tile on every light_at() call."""

import time
import unittest

from natural20.item_library.fireplace import Fireplace
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.web.json_renderer import JsonRenderer


def _open_map(width, height, illumination=0.0):
    rows = ['.' * width] * height
    properties = {
        'name': 'light_perf',
        'map': {
            'illumination': illumination,
            'size': [width, height],
            'base': rows,
        },
    }
    session = Session(root_path='tests/fixtures')
    return session, Map(session, None, name='light_perf', properties=properties)


class TestDynamicLightCache(unittest.TestCase):
    def test_light_at_skips_ground_tiles(self):
        session, battle_map = _open_map(40, 30, illumination=0.0)
        ground_count = sum(
            1 for obj in battle_map.interactable_objects
            if obj.__class__.__name__ == 'Ground'
        )
        self.assertGreater(ground_count, 500)

        props = session.load_object('fireplace')
        props['type'] = 'fireplace'
        props['lit'] = True
        fireplace = Fireplace(session, battle_map, props)
        battle_map.place_object(fireplace, 10, 10)

        lit = battle_map.light_at(10, 10)
        self.assertGreater(lit, 0.0)
        nearby = battle_map.light_at(11, 10)
        self.assertGreater(nearby, 0.0)

        emitters = battle_map._light_builder._emitters
        self.assertIsNotNone(emitters)
        self.assertLess(len(emitters), 20)
        self.assertTrue(any(entry[1] is fireplace for entry in emitters))

    def test_full_map_light_queries_stay_fast(self):
        _session, battle_map = _open_map(40, 30, illumination=0.55)
        width, height = battle_map.size
        t0 = time.perf_counter()
        for x in range(width):
            for y in range(height):
                battle_map.light_at(x, y)
        elapsed = time.perf_counter() - t0
        self.assertLess(
            elapsed, 1.0,
            f'light_at over {width * height} tiles took {elapsed:.2f}s',
        )

    def test_json_renderer_with_pov_stays_fast(self):
        session, battle_map = _open_map(40, 30, illumination=0.55)
        fighter = PlayerCharacter.load(session, 'high_elf_fighter.yml')
        battle_map.place((20, 15), fighter, 'G')
        renderer = JsonRenderer(battle_map)
        t0 = time.perf_counter()
        tiles = renderer.render(entity_pov=[fighter])
        elapsed = time.perf_counter() - t0
        self.assertEqual(len(tiles), 40)
        self.assertLess(
            elapsed, 2.0,
            f'JsonRenderer.render took {elapsed:.2f}s',
        )

    def test_lighting_fireplace_updates_without_respawn(self):
        session, battle_map = _open_map(12, 12, illumination=0.0)
        props = session.load_object('fireplace')
        props['type'] = 'fireplace'
        fireplace = Fireplace(session, battle_map, props)
        battle_map.place_object(fireplace, 4, 4)
        self.assertFalse(fireplace.is_lit())
        dark = battle_map.light_at(4, 4)
        fireplace.take_damage(5, damage_type='fire')
        self.assertTrue(fireplace.is_lit())
        lit = battle_map.light_at(4, 4)
        self.assertGreater(lit, dark)

    def test_tiny_hut_los_scan_skips_ground_tiles(self):
        from natural20.spell.objects.tiny_hut import force_dome_blocks_outside_vision
        _session, battle_map = _open_map(40, 30, illumination=0.55)
        t0 = time.perf_counter()
        for _ in range(2000):
            self.assertFalse(force_dome_blocks_outside_vision(battle_map, (1, 1), (2, 2)))
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.5, f'tiny hut LOS checks took {elapsed:.2f}s')


def _lava_map(width=40, height=30, elevation=True):
    """A stadium-shaped arena ringed with a lava field (a legend ``lava``
    object per square) plus -5 ft pits, mirroring a real battle map."""
    rows = []
    for y in range(height):
        rows.append(''.join(
            'L' if (6 <= y < 26 and 8 <= x < 32 and x % 6 and y % 6) else '.'
            for x in range(width)))
    properties = {
        'name': 'lava_perf',
        'map': {
            'illumination': 0.0,
            'size': [width, height],
            'base': rows,
        },
        'legend': {'L': {'name': 'Lava', 'type': 'lava'}},
    }
    if elevation:
        properties['map']['elevation_regions'] = [
            {'shape': 'rect', 'x': 8, 'y': 6, 'width': 24, 'height': 20, 'elevation': -5},
        ]
    session = Session(root_path='tests/fixtures')
    return session, Map(session, None, name='lava_perf', properties=properties)


class TestManyGlowingTiles(unittest.TestCase):
    """A lava field is hundreds of 10 ft / 10 ft emitters.

    Lighting used to raycast every emitter for every tile (tiles x emitters),
    and the elevation line-of-sight check re-resolved each ray square's objects
    through the entity registry. Both made a map render take seconds
    (``GET /update`` on a lava stadium: ~3.9 s).
    """

    def _instrument(self, battle_map):
        counters = {'rays': 0, 'object_scans': 0}
        real_rays = battle_map.light_in_sight
        real_objects_at = battle_map.objects_at

        def rays(*args, **kwargs):
            counters['rays'] += 1
            return real_rays(*args, **kwargs)

        def objects_at(*args, **kwargs):
            counters['object_scans'] += 1
            return real_objects_at(*args, **kwargs)

        battle_map.light_in_sight = rays
        battle_map.objects_at = objects_at
        return counters

    def test_lava_field_render_does_not_raycast_every_pair(self):
        _session, battle_map = _lava_map()
        tiles = battle_map.size[0] * battle_map.size[1]
        emitters = sum(
            1 for obj in battle_map.interactable_objects
            if obj.__class__.__name__ == 'LavaTile'
        )
        self.assertGreater(emitters, 200)

        counters = self._instrument(battle_map)
        JsonRenderer(battle_map).render()

        # Naively tiles * emitters (288k+). Each tile only needs the emitters
        # whose bright+dim radius reaches it.
        self.assertLess(
            counters['rays'], tiles * 40,
            f"{counters['rays']} light rays for {tiles} tiles / {emitters} emitters",
        )

    def test_elevation_los_does_not_rescan_objects_per_ray_step(self):
        _session, battle_map = _lava_map()
        counters = self._instrument(battle_map)
        JsonRenderer(battle_map).render()
        tiles = battle_map.size[0] * battle_map.size[1]
        # The per-map elevation index reads each square's objects once per map
        # change; ray walking then reuses it. Naively this was 1.5M+ scans.
        self.assertLess(
            counters['object_scans'], tiles * 40,
            f"{counters['object_scans']} object scans for a {tiles} tile render",
        )

    def test_tall_ridge_still_shadows_the_far_side(self):
        """The ray-walk skip is a fast path, not a rules change: ground that
        stands above the light's sight line still throws the far side into
        shadow (docs/ELEVATION.md)."""
        session, battle_map = _open_map(12, 12, illumination=0.0)
        props = session.load_object('fireplace')
        props['type'] = 'fireplace'
        props['lit'] = True
        fireplace = Fireplace(session, battle_map, props)
        battle_map.place_object(fireplace, 4, 6)

        # A 20 ft wall of high ground running across column 6.
        battle_map.raw_elevation = [[0] * 12 for _ in range(12)]
        battle_map.elevation_ft = [[0.0] * 12 for _ in range(12)]
        for y in range(12):
            battle_map.elevation_ft[6][y] = 20.0
        battle_map.invalidate_dynamic_lights()

        self.assertGreater(battle_map.light_at(4, 6), 0.0)   # on the light's side
        self.assertGreater(battle_map.light_at(5, 6), 0.0)   # just before the ridge
        self.assertEqual(battle_map.light_at(8, 6), 0.0)     # behind the ridge
