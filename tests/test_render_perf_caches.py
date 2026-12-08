"""Regression tests for the POV-switch / hover render performance work.

Covers the caches added for the dnd_pvp slow-POV investigation
(docs/UI_RESPONSIVENESS.md → "Render and pathfinding performance"):

- ``Entity.has_effect`` scans equipped item definitions directly (it used to
  rebuild the full display dict via ``equipped_items()``/``_to_item`` per
  call, dominating A* neighbor tests and per-tile LOS checks).
- ``StaticLightBuilder.light_at`` memoizes per square, cleared with the
  dynamic-emitter cache on map mutations; fireplace (a 'live' emitter)
  changes bust the memo through the live signature.
- ``JsonRenderer.render`` restores the Map methods it patches.
"""

import unittest

from natural20.item_library.fireplace import Fireplace
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.web.json_renderer import JsonRenderer


def _open_map(width, height, illumination=0.0):
    rows = ['.' * width] * height
    properties = {
        'name': 'cache_perf',
        'map': {
            'illumination': illumination,
            'size': [width, height],
            'base': rows,
        },
    }
    session = Session(root_path='tests/fixtures')
    return session, Map(session, None, name='cache_perf', properties=properties)


class TestHasEffectEquippedScan(unittest.TestCase):
    """has_effect must see equipped-item effects without the _to_item scan."""

    def test_cloak_of_protection_riders_toggle_with_equipment(self):
        session = Session(root_path='tests/fixtures')
        player = PlayerCharacter.load(session, 'high_elf_mage.yml')
        player.inventory['cloak_of_protection'] = {'qty': 1}

        self.assertFalse(player.has_effect('saving_throw_override'))
        player.equip('cloak_of_protection')
        self.assertTrue(player.has_effect('saving_throw_override'))
        player.unequip('cloak_of_protection')
        self.assertFalse(player.has_effect('saving_throw_override'))

    def test_unknown_equipped_item_still_raises(self):
        session = Session(root_path='tests/fixtures')
        player = PlayerCharacter.load(session, 'high_elf_mage.yml')
        player.properties.setdefault('equipped', []).append('definitely_not_an_item')
        with self.assertRaises(Exception):
            player.has_effect('saving_throw_override')


class TestLightAtMemo(unittest.TestCase):
    def test_memo_caches_and_clears_on_map_mutation(self):
        session, battle_map = _open_map(30, 20, illumination=0.0)
        props = session.load_object('fireplace')
        props['type'] = 'fireplace'
        props['lit'] = True
        fireplace = Fireplace(session, battle_map, props)
        battle_map.place_object(fireplace, 5, 5)

        builder = battle_map._light_builder
        first = builder.light_at(6, 5)
        self.assertGreater(first, 0.0)
        self.assertGreater(len(builder._light_memo), 0)

        # Memo hit returns the identical value.
        self.assertEqual(builder.light_at(6, 5), first)

        # Map mutation clears the memo alongside the emitter snapshot, and
        # the recompute agrees with the cached value.
        battle_map.invalidate_dynamic_lights()
        self.assertEqual(len(builder._light_memo), 0)
        self.assertEqual(builder.light_at(6, 5), first)

    def test_fireplace_lit_state_busts_memo_without_map_mutation(self):
        """Fireplaces are 'live' emitters: light them in place and the memo
        must not serve the stale dark value."""
        session, battle_map = _open_map(12, 12, illumination=0.0)
        props = session.load_object('fireplace')
        props['type'] = 'fireplace'
        fireplace = Fireplace(session, battle_map, props)
        battle_map.place_object(fireplace, 4, 4)

        dark = battle_map.light_at(5, 4)
        # Warm the memo while unlit.
        self.assertEqual(battle_map.light_at(5, 4), dark)

        fireplace.take_damage(5, damage_type='fire')
        self.assertTrue(fireplace.is_lit())
        lit = battle_map.light_at(5, 4)
        self.assertGreater(lit, dark)
        # And the new state is memoized again.
        self.assertEqual(battle_map.light_at(5, 4), lit)


class TestJsonRendererMethodRestore(unittest.TestCase):
    def test_render_restores_patched_map_methods(self):
        session, battle_map = _open_map(10, 8, illumination=0.6)
        fighter = PlayerCharacter.load(session, 'high_elf_fighter.yml')
        battle_map.place((5, 4), fighter, 'G')

        before_squares = battle_map.entity_squares
        before_height = battle_map._sight_height_above_surface

        tiles = JsonRenderer(battle_map).render(entity_pov=[fighter])
        self.assertEqual(len(tiles), 10)

        # The per-render memos are gone: the shadowing instance attributes
        # (the pre-existing patch style leaves these) were restored to the
        # original bound methods, not left on the render's cache wrappers.
        self.assertEqual(battle_map.__dict__.get('entity_squares'), before_squares)
        self.assertEqual(
            battle_map.__dict__.get('_sight_height_above_surface'), before_height)
        self.assertEqual(battle_map.entity_squares, before_squares)
        self.assertEqual(battle_map._sight_height_above_surface, before_height)


if __name__ == '__main__':
    unittest.main()
