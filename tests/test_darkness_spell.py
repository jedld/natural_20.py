import random
import unittest
import numpy as np

from natural20.session import Session
from natural20.event_manager import EventManager
from natural20.player_character import PlayerCharacter
from natural20.battle import Battle
from natural20.map import Map
from natural20.actions.spell_action import SpellAction
from natural20.spell.darkness_spell import DarknessSpell, DarknessEffect
from natural20.spell.objects.darkness import Darkness


class TestDarknessSpell(unittest.TestCase):
    def setUp(self):
        self.session = Session(root_path='tests/fixtures', event_manager=EventManager())
        self.battle_map = Map(self.session, 'battle_sim_objects')
        self.battle = Battle(self.session, self.battle_map)
        np.random.seed(7000)
        random.seed(7000)
        self.warlock = PlayerCharacter.load(self.session, 'tiefling_warlock.yml')
        self.battle.add(self.warlock, 'a', position=[0, 5])
        self.battle.start()
        self.warlock.reset_turn(self.battle)

    # ---- metadata --------------------------------------------------
    def test_spell_loads(self):
        spell = self.session.load_spell('darkness')
        self.assertEqual(spell['level'], 2)
        self.assertEqual(spell['casting_time'], '1:action')
        self.assertEqual(spell['range'], 60)
        self.assertEqual(spell['radius'], 15)
        self.assertTrue(spell.get('concentration'))

    def test_warlock_has_darkness_prepared(self):
        self.assertIn('darkness', self.warlock.prepared_spells())

    # ---- targeting params ---------------------------------------------
    def test_point_step_previews_the_sphere_footprint(self):
        # The select_square step carries preview_radius so the VTT shows the
        # sphere's own (round) footprint while aiming. Darkness never
        # upcasts, so it stays 15 ft even at a higher slot.
        step = (
            SpellAction.build(self.session, self.warlock)
            ['next'](['darkness', 2])
            ['next']('point')
        )
        param = step['param'][0]
        self.assertEqual(param['type'], 'select_square')
        self.assertEqual(param['preview_radius'], 15)

        step_up = (
            SpellAction.build(self.session, self.warlock)
            ['next'](['darkness', 3])
            ['next']('point')
        )
        self.assertEqual(step_up['param'][0]['preview_radius'], 15)

    def test_2024_offers_object_choice_not_held(self):
        # 2014: cast on a held object (moves with you). 2024: only an object
        # that isn't being worn or carried (emanation pinned to it).
        from natural20.ruleset.factory import get_ruleset
        original = self.session.ruleset
        try:
            self.session.ruleset = get_ruleset('5e-2024')
            step = (
                SpellAction.build(self.session, self.warlock)
                ['next'](['darkness', 2])
            )
            values = [value for _label, value in step['param'][0]['choices']]
            self.assertEqual(values, ['point', 'object'])

            self.session.ruleset = get_ruleset('5e-2014')
            step = (
                SpellAction.build(self.session, self.warlock)
                ['next'](['darkness', 2])
            )
            values = [value for _label, value in step['param'][0]['choices']]
            self.assertEqual(values, ['point', 'held'])
        finally:
            self.session.ruleset = original

    # ---- placement & lighting --------------------------------------
    def test_casting_places_darkness_object(self):
        target = (0, 6)
        action = (
            SpellAction.build(self.session, self.warlock)
            ['next'](['darkness', 1])  # cast at level 2 needs slot index
            ['next']('point')          # mode menu: point in the area
            ['next'](target)
        )
        # at_level should be 2 (the spell's natural level)
        action.at_level = 2
        self.battle.action(action)
        self.battle.commit(action)

        darks = [e for e in self.battle_map.entities if isinstance(e, Darkness)]
        self.assertEqual(len(darks), 1)
        self.assertEqual(darks[0].radius_feet, 15)
        self.assertEqual(self.warlock.current_concentration().id, 'darkness')

    def test_light_zeroed_inside_radius(self):
        target = (3, 3)
        dark = Darkness(self.session, self.warlock, radius_feet=15)
        self.battle_map.place(target, dark)
        # 15 feet at 5 ft per square = 3 squares of radius; a square is
        # covered when its center is within that radius (spherical shape,
        # rounded corners — not a chebyshev square).
        self.assertEqual(self.battle_map.light_at(3, 3), 0.0)
        self.assertEqual(self.battle_map.light_at(5, 5), 0.0)  # 2,2 away (~14 ft)
        self.assertEqual(self.battle_map.light_at(6, 3), 0.0)  # 3,0 away (edge)
        self.assertGreater(self.battle_map.light_at(6, 6), 0.0)  # 3,3 corner (~21 ft): out
        self.assertTrue(self.battle_map.magical_darkness_at(3, 3))
        self.assertFalse(self.battle_map.magical_darkness_at(6, 6))
        self.assertFalse(self.battle_map.magical_darkness_at(7, 7))

    def test_darkness_sphere_is_round_not_a_square_block(self):
        # A 15-ft sphere covers 29 squares (rounded disc), not the 49 of a
        # 7x7 chebyshev block: the (3,1)-style diagonal shoulders fall outside.
        dark = Darkness(self.session, self.warlock, radius_feet=15)
        self.battle_map.place((3, 3), dark)
        covered = [(x, y)
                   for x in range(self.battle_map.size[0])
                   for y in range(self.battle_map.size[1])
                   if self.battle_map.magical_darkness_at(x, y)]
        self.assertEqual(len(covered), 29)
        self.assertTrue(self.battle_map.magical_darkness_at(5, 5))   # (2,2) in
        self.assertFalse(self.battle_map.magical_darkness_at(6, 4))  # (3,1) out

    # ---- visibility blocks darkvision ------------------------------
    def test_darkvision_does_not_pierce_magical_darkness(self):
        # Place a darkvision-having tiefling viewer outside the darkness
        # and a target inside; viewer should not see target.
        viewer = self.warlock  # tieflings have darkvision 60
        # Move viewer far from the existing position, away from any darkness.
        self.battle_map.move_to(viewer, 6, 6)

        # Make the map's base illumination dark to test pure darkvision.
        # Use a dummy: monkeypatch base illumination off via a local map.
        dark_map = Map(self.session, 'battle_sim_objects')
        # Force base illumination to zero
        dark_map._light_map = np.zeros(dark_map.size)

        target_npc = self.session.npc('skeleton')
        dark_map.place([0, 5], viewer)
        dark_map.place([1, 5], target_npc)
        # Without any darkness placed, darkvision lets viewer see the target.
        self.assertTrue(dark_map.can_see(viewer, target_npc))

        # Now drop a Darkness object on top of the target.
        dark = Darkness(self.session, viewer, radius_feet=15)
        dark_map.place([1, 5], dark)
        self.assertFalse(dark_map.can_see(viewer, target_npc))

    # ---- concentration & dismissal ---------------------------------
    def test_dismissing_concentration_removes_darkness(self):
        target = (0, 6)
        dark = Darkness(self.session, self.warlock, radius_feet=15)
        self.battle_map.place(target, dark)
        effect = DarknessEffect(self.warlock, dark, self.battle_map)
        self.warlock.add_casted_effect({
            'target': target, 'effect': effect,
            'expiration': self.session.game_time + 600,
        })
        self.warlock.register_effect(
            'darkness', DarknessSpell, effect=effect, source=self.warlock,
            duration=600,
        )
        self.warlock.concentration_on(effect)

        self.assertIn(dark, self.battle_map.entities)
        self.warlock.drop_concentration()
        # drop_concentration only clears the marker; dismiss_effect runs the
        # cleanup. Trigger explicit dismissal via the established API.
        self.warlock.dismiss_effect(effect)
        self.assertNotIn(dark, self.battle_map.entities)

    # ---- RAW: no higher-level version (fixed radius) ------------------
    def test_cast_with_higher_slot_keeps_radius_15ft(self):
        # Neither SRD 5.1 nor 2024 Darkness upcasts: even cast with a 3rd-level
        # slot (slot-bump when 2nd-level slots are gone), the sphere stays 15 ft
        # and the dispel interactions still key off the spell's level (2).
        self.warlock.spell_slots.setdefault('warlock', {})[3] = 1
        action = (
            SpellAction.build(self.session, self.warlock)
            ['next'](['darkness', 3])
            ['next']('point')
            ['next']((3, 3))
        )
        action.at_level = 3
        self.battle.action(action)
        self.battle.commit(action)

        darks = [e for e in self.battle_map.entities if isinstance(e, Darkness)]
        self.assertEqual(len(darks), 1)
        self.assertEqual(darks[0].radius_feet, 15)
        self.assertEqual(darks[0].spell_level, 2)
        # (7,3) is 4 squares (20 ft) away: outside the fixed 15-ft sphere.
        self.assertFalse(self.battle_map.magical_darkness_at(3 + 4, 3))

    # ---- RAW: the point may sit on an object/creature square ---------
    def test_can_cast_on_occupied_square(self):
        npc = self.session.npc('skeleton')
        self.battle_map.place([4, 4], npc)
        action = (
            SpellAction.build(self.session, self.warlock)
            ['next'](['darkness', 1])
            ['next']('point')
            ['next']((4, 4))
        )
        action.at_level = 2
        self.battle.action(action)
        self.battle.commit(action)

        darks = [e for e in self.battle_map.entities if isinstance(e, Darkness)]
        self.assertEqual(len(darks), 1)
        self.assertEqual(self.battle_map.entity_or_object_pos(darks[0]), [4, 4])
        # The source sits on the square WITHOUT displacing the creature's token.
        self.assertIs(self.battle_map.entity_at(4, 4), npc)
        self.assertTrue(self.battle_map.magical_darkness_at(4, 4))

    # ---- dismissing concentration (action-bar Dismiss button) ---------
    def test_drop_concentration_action_dismisses_darkness(self):
        from natural20.actions.drop_concentration_action import DropConcentrationAction

        self.assertFalse(DropConcentrationAction.can(self.warlock, self.battle))

        action = (
            SpellAction.build(self.session, self.warlock)
            ['next'](['darkness', 1])
            ['next']('point')
            ['next']((4, 4))
        )
        action.at_level = 2
        self.battle.action(action)
        self.battle.commit(action)
        self.assertTrue(DropConcentrationAction.can(self.warlock, self.battle))

        drop = DropConcentrationAction.build(self.session, self.warlock)
        self.battle.action(drop)
        self.battle.commit(drop)

        self.assertIsNone(self.warlock.current_concentration())
        self.assertEqual(
            [e for e in self.battle_map.entities if isinstance(e, Darkness)], [])
        self.assertFalse(self.battle_map.magical_darkness_at(4, 4))
        self.assertFalse(DropConcentrationAction.can(self.warlock, self.battle))

    # ---- RAW: overlapping spell light of 2nd level or lower dispelled
    def test_casting_dispels_light_cantrip(self):
        from natural20.spell.light_spell import LightEffect, LightSpell

        victim = self.session.npc('skeleton')
        self.battle_map.place([2, 5], victim)
        light = LightEffect(self.warlock, victim, duration_seconds=3600)
        victim.register_effect('light_override', LightSpell, effect=light,
                               source=self.warlock, duration=3600)
        self.assertTrue(victim.has_effect('light_override'))

        action = (
            SpellAction.build(self.session, self.warlock)
            ['next'](['darkness', 1])
            ['next']('point')
            ['next']((4, 5))
        )
        action.at_level = 2
        self.battle.action(action)
        self.battle.commit(action)

        self.assertFalse(victim.has_effect('light_override'))

    def test_casting_does_not_dispel_daylight(self):
        from natural20.spell.objects.daylight import DaylightSource

        glow = DaylightSource(self.session, self.warlock, radius_feet=60,
                              spell_level=3)
        self.battle_map.place([4, 5], glow)

        action = (
            SpellAction.build(self.session, self.warlock)
            ['next'](['darkness', 1])
            ['next']('point')
            ['next']((5, 5))
        )
        action.at_level = 2
        self.battle.action(action)
        self.battle.commit(action)

        self.assertIn(glow, self.battle_map.entities)

    # ---- RAW: darkness on a held object moves with the caster --------
    def test_held_mode_darkness_travels_with_caster(self):
        action = (
            SpellAction.build(self.session, self.warlock)
            ['next'](['darkness', 1])
            ['next']('held')
        )
        action.at_level = 2
        self.battle.action(action)
        self.battle.commit(action)

        # No map object; the caster carries the sphere.
        self.assertEqual(
            [e for e in self.battle_map.entities if isinstance(e, Darkness)], [])
        self.assertIsNotNone(self.warlock.dark_properties())

        start = list(self.battle_map.entity_or_object_pos(self.warlock))
        self.assertTrue(self.battle_map.magical_darkness_at(*start))
        far = (start[0] + 5, start[1])  # 25 ft away: outside a 15-ft sphere
        self.assertFalse(self.battle_map.magical_darkness_at(*far))

        # Walks with the caster.
        self.battle_map.move_to(self.warlock, far[0], far[1])
        self.assertTrue(self.battle_map.magical_darkness_at(*far))
        self.assertFalse(self.battle_map.magical_darkness_at(*start))

        # Dismissal strips the dark_override registration.
        self.warlock.remove_effect('darkness')
        self.assertIsNone(self.warlock.dark_properties())
        self.assertFalse(self.battle_map.magical_darkness_at(*far))

    # ---- Daylight dispels held-mode darkness too ---------------------
    def test_daylight_dispels_held_darkness(self):
        from natural20.spell.daylight_spell import (
            darkness_dispelled_by, dispel_darkness_object)

        effect = DarknessEffect(self.warlock, carrier=self.warlock,
                                radius_feet=15, spell_level=2)
        self.warlock.register_effect(
            'dark_override', DarknessSpell, effect=effect, source=self.warlock,
            duration=600)
        self.warlock.add_casted_effect({
            'target': self.warlock, 'effect': effect,
            'expiration': self.session.game_time + 600,
        })

        pos = self.battle_map.entity_or_object_pos(self.warlock)
        found = darkness_dispelled_by(self.battle_map, pos, 60)
        self.assertTrue(any(isinstance(f, tuple) and f[1] is effect
                            for f in found))
        for f in found:
            dispel_darkness_object(self.battle_map, f)
        self.assertIsNone(self.warlock.dark_properties())

    # ---- save/load -----------------------------------------------------
    def test_save_load_round_trip_point_mode(self):
        from natural20.utils.serialization import Serialization

        cast_point = (
            SpellAction.build(self.session, self.warlock)
            ['next'](['darkness', 1])['next']('point')['next']((3, 3))
        )
        cast_point.at_level = 2
        self.battle.action(cast_point)
        self.battle.commit(cast_point)

        dump = Serialization().serialize(self.session, None, [self.battle_map])
        _session2, _battle2, maps2 = Serialization().deserialize(dump)
        map_list = list(maps2.values()) if isinstance(maps2, dict) else list(maps2)
        map2 = next(
            m for m in map_list if any(isinstance(e, Darkness) for e in m.entities)
        )
        darks = [e for e in map2.entities if isinstance(e, Darkness)]
        self.assertEqual(len(darks), 1)
        self.assertEqual(darks[0].radius_feet, 15)
        self.assertEqual(darks[0].spell_level, 2)
        self.assertTrue(map2.magical_darkness_at(3, 3))

    def test_save_load_held_darkness(self):
        from natural20.utils.serialization import Serialization

        cast_held = (
            SpellAction.build(self.session, self.warlock)
            ['next'](['darkness', 1])['next']('held')
        )
        cast_held.at_level = 2
        self.battle.action(cast_held)
        self.battle.commit(cast_held)

        dump = Serialization().serialize(self.session, None, [self.battle_map])
        session2, _battle2, maps2 = Serialization().deserialize(dump)
        warlock2 = session2.entity_by_uid(self.warlock.entity_uid)
        dark = warlock2.dark_properties()
        self.assertIsNotNone(dark, 'held darkness should survive save/load')
        self.assertAlmostEqual(float(dark.get('radius', 0)), 15.0)
        map_list = list(maps2.values()) if isinstance(maps2, dict) else list(maps2)
        map2 = next(m for m in map_list if m is not None and m.name == self.battle_map.name)
        self.assertIn(warlock2, map2.entities)
        pos = map2.entity_or_object_pos(warlock2)
        self.assertTrue(map2.magical_darkness_at(*pos))
        # Dismissal after load strips the override.
        warlock2.remove_effect('darkness')
        self.assertIsNone(warlock2.dark_properties())


if __name__ == '__main__':
    unittest.main()
