"""Falling (PHB): being shoved off a cliff, and flyers losing the ability to fly.

PHB Falling: "At the end of a fall, a creature takes 1d6 bludgeoning damage
for every 10 feet it fell, to a maximum of 20d6. The creature lands prone,
unless it avoids taking damage from the fall."

PHB flying movement: a flying creature knocked prone, reduced to speed 0 or
otherwise deprived of the ability to move falls, unless it can hover or is
being held aloft by magic.

One authority resolves all of it: ``natural20/utils/elevation_falls.py``
(see docs/ELEVATION.md).
"""

import random
import unittest

from natural20.actions.shove_action import ShoveAction
from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.item_library.object import Object
from natural20.map import Map
from natural20.npc import Npc
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.utils import elevation as er
from natural20.utils.elevation_falls import (apply_fall, apply_step_fall,
                                             can_hover, flight_lost_fall,
                                             forced_move_fall,
                                             incapacitated_fall)

# Columns 0-4 are the 0 ft plateau, columns 5-9 a 30 ft pit (3d6 to fall in).
LEDGE = ['0 0 0 0 0 -30 -30 -30 -30 -30'] * 6


def make_session():
    event_manager = EventManager()
    event_manager.standard_cli()
    return Session(root_path='tests/fixtures', event_manager=event_manager)


def ledge_map(session, name='ledge'):
    """A plateau with a sheer 30 ft drop past column 4."""
    return Map(session, None, name=name, properties={
        'name': name,
        'map': {'base': ['..........' for _ in range(6)], 'elevation': LEDGE},
    })


class FallDamageDice(unittest.TestCase):
    """PHB: 1d6 per 10 ft, capped at 20d6."""

    def test_dice_scale_and_cap(self):
        self.assertEqual(er.elevation_fall_die(5), '')
        self.assertEqual(er.elevation_fall_die(10), '1d6')
        self.assertEqual(er.elevation_fall_die(99), '9d6')
        self.assertEqual(er.elevation_fall_die(200), '20d6')
        self.assertEqual(er.elevation_fall_die(4000), '20d6')


class PushedOffALedge(unittest.TestCase):
    def setUp(self):
        random.seed(4321)
        self.session = make_session()
        self.map = ledge_map(self.session)
        self.battle = Battle(self.session, self.map)
        self.attacker = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        self.target = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        self.battle.add(self.attacker, 'a', position=[3, 2])
        self.battle.add(self.target, 'b', position=[4, 2])

    def test_push_can_go_over_a_cliff_edge(self):
        # The pit is 30 ft down: too steep to climb down on foot, but a shove
        # carries the target over the edge (the fall resolves at the bottom).
        self.assertEqual(er.edge_traverse(self.map, (4, 2), (5, 2)), 'blocked')
        self.assertFalse(er.forced_move_edge_blocks(self.map, (4, 2), (5, 2)))
        self.assertEqual(tuple(self.target.push_from(self.map, 3, 2)), (5, 2))

    def test_push_cannot_force_a_creature_up_a_wall(self):
        victim = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        self.battle.add(victim, 'c', position=[5, 4])
        self.assertTrue(er.forced_move_edge_blocks(self.map, (5, 4), (4, 4)))
        # The source is east of the victim, so the push aims west, up the
        # cliff face: the target does not move.
        self.assertEqual(tuple(victim.push_from(self.map, 6, 4)), (5, 4))

    def test_shove_off_the_ledge_deals_fall_damage_and_prone(self):
        dest = self.target.push_from(self.map, 3, 2)
        hp_before = self.target.hp()
        ShoveAction.apply(self.battle, {
            'type': 'shove', 'success': True, 'source': self.attacker,
            'target': self.target, 'shove_loc': dest, 'knock_prone': False,
            'map': self.map, 'source_roll': 15, 'target_roll': 8, 'save_dc': 15,
        }, self.session)
        self.assertEqual(tuple(self.map.position_of(self.target)), (5, 2))
        damage = hp_before - self.target.hp()
        self.assertGreaterEqual(damage, 3)      # 30 ft: 3d6, minimum roll
        self.assertLessEqual(damage, 18)        # 3d6, maximum roll
        self.assertTrue(self.target.prone())

    def test_forced_move_fall_measures_the_net_descent(self):
        self.assertEqual(forced_move_fall(self.map, self.target, (4, 2), (4, 2)), 0.0)
        self.assertEqual(forced_move_fall(self.map, self.target, (3, 2), (4, 2)), 0.0)
        self.assertEqual(forced_move_fall(self.map, self.target, (4, 2), (5, 2)), 30.0)

    def test_level_or_upward_forced_moves_do_not_fall(self):
        hp_before = self.target.hp()
        self.map.forced_move_to(self.target, 3, 2, self.battle,
                                source=self.attacker, cause='is shoved')
        self.assertEqual(self.target.hp(), hp_before)
        self.assertFalse(self.target.prone())

    def test_a_shoved_flyer_descends_under_control(self):
        bat = Npc(self.session, 'bat')
        self.session.register_entity(bat)
        self.map.add(bat, 4, 0, 'b')
        self.battle.add(bat, 'b', position=[4, 0])
        bat.altitude_ft = 10.0
        hp_before = bat.hp()
        self.map.forced_move_to(bat, 5, 0, self.battle, source=self.attacker,
                                cause='is blown off the ledge')
        self.assertEqual(tuple(self.map.position_of(bat)), (5, 0))
        self.assertEqual(bat.hp(), hp_before)   # it can fly: no fall
        self.assertFalse(bat.prone())

    def test_short_drop_no_damage_and_stays_standing(self):
        # PHB: the creature lands prone "unless it avoids taking damage".
        hp_before = self.target.hp()
        self.assertEqual(apply_fall(self.target, 5.0, battle=self.battle,
                                    session=self.session, cause='steps down'), 0)
        self.assertEqual(self.target.hp(), hp_before)
        self.assertFalse(self.target.prone())

    def test_feather_fall_avoids_the_whole_fall(self):
        self.target.statuses.append('feather_fall')
        hp_before = self.target.hp()
        self.assertEqual(apply_fall(self.target, 90.0, battle=self.battle,
                                    session=self.session, cause='falls'), 0)
        self.assertEqual(self.target.hp(), hp_before)
        self.assertFalse(self.target.prone())

    def test_glide_shortens_the_fall(self):
        # A 100 ft glide (YAML ``glide: true``) cancels a 60 ft drop.
        glider = Npc(self.session, 'bat', {'overrides': {'glide': True}})
        self.session.register_entity(glider)
        self.map.add(glider, 4, 1, 'g')
        self.battle.add(glider, 'b', position=[4, 1])
        hp_before = glider.hp()
        self.assertEqual(apply_fall(glider, 60.0, battle=self.battle,
                                    session=self.session, cause='drops'), 0)
        self.assertEqual(glider.hp(), hp_before)
        # Without the glide the same drop would roll dice.
        glider.properties.pop('glide')
        self.assertGreater(apply_fall(glider, 60.0, battle=self.battle,
                                      session=self.session, cause='drops'), 0)

    def test_a_shove_down_a_ramp_is_not_a_fall(self):
        # Graded descents (ramp / stairs objects) never trigger falling.
        props = {'name': 'Stairs', 'stairs': True, 'passable': True,
                 'placeable': True, 'elevation': -30}
        obj = Object(self.session, self.map, dict(props))
        self.map.place_object(obj, 5, 2, dict(props))
        hp_before = self.target.hp()
        self.map.forced_move_to(self.target, 5, 2, self.battle,
                                source=self.attacker, cause='is shoved')
        self.assertEqual(tuple(self.map.position_of(self.target)), (5, 2))
        self.assertEqual(self.target.hp(), hp_before)
        self.assertFalse(self.target.prone())

    def test_walked_cliff_step_falls_the_same_way(self):
        # An authored ``falls: true`` cliff face: walking over it is a fall.
        props = {'name': 'Cliff edge', 'falls': True, 'passable': True,
                 'placeable': True, 'targettable': False}
        obj = Object(self.session, self.map, dict(props))
        self.map.place_object(obj, 5, 2, dict(props))
        self.assertTrue(self.map.elevation_falls_edge((4, 2), (5, 2)))
        hp_before = self.target.hp()
        damage = apply_step_fall(self.target, self.map, (4, 2), (5, 2),
                                 battle=self.battle, session=self.session)
        self.assertGreaterEqual(damage, 3)
        self.assertLess(self.target.hp(), hp_before)
        self.assertTrue(self.target.prone())


class LosingFlight(unittest.TestCase):
    """A flyer that can no longer stay up drops (PHB flying movement)."""

    def setUp(self):
        random.seed(99)
        self.session = make_session()
        self.map = ledge_map(self.session, 'sky')
        self.battle = Battle(self.session, self.map)

    def _bat(self, x=2, y=2, altitude=30.0):
        bat = Npc(self.session, 'bat')
        self.session.register_entity(bat)
        self.map.add(bat, x, y, 'b')
        self.battle.add(bat, 'b', position=[x, y])
        bat.altitude_ft = altitude
        bat.reset_turn(self.battle)
        return bat

    def _flyer(self, x=1, y=1):
        """A fighter under the Fly spell (magic-granted 60 ft flight)."""
        from natural20.spell.fly_spell import FlySpell
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        self.battle.add(fighter, 'a', position=[x, y])
        spell_props = self.session.load_spell('fly')
        spell = FlySpell(self.session, fighter, 'FlySpell', spell_props)
        FlySpell.apply(self.battle, {
            'type': 'fly_spell', 'source': fighter, 'target': fighter,
            'effect': spell, 'spell': spell_props,
        }, self.session)
        return fighter

    def test_bat_is_an_innate_non_hovering_flyer(self):
        bat = self._bat()
        self.assertTrue(bat.is_flying())
        self.assertFalse(can_hover(bat))

    def test_knocked_unconscious_in_mid_air_falls(self):
        bat = self._bat(altitude=30.0)
        hp_before = bat.hp()
        bat.make_unconscious()
        self.assertEqual(bat.altitude_ft, 0.0)
        self.assertFalse(bat.is_flying())
        self.assertLess(bat.hp(), hp_before)   # 30 ft: 3d6 bludgeoning

    def test_knocked_prone_in_mid_air_falls(self):
        bat = self._bat(altitude=20.0)
        hp_before = bat.hp()
        bat.do_prone()
        self.assertEqual(bat.altitude_ft, 0.0)
        self.assertLess(bat.hp(), hp_before)

    def test_hover_trait_keeps_the_flyer_up(self):
        bat = self._bat(altitude=30.0)
        bat.properties['hover'] = True
        hp_before = bat.hp()
        bat.do_prone()
        self.assertEqual(bat.altitude_ft, 30.0)
        self.assertTrue(bat.is_flying())
        self.assertEqual(bat.hp(), hp_before)

    def test_srd_hover_monsters_declare_the_trait(self):
        """SRD 5.1 flying speeds marked "(hover)" set the YAML ``hover:`` key."""
        template_session = Session(root_path='templates',
                                   event_manager=EventManager())
        self.assertTrue(can_hover(Npc(template_session, 'specter')))
        self.assertTrue(can_hover(Npc(template_session, 'animated_broom')))
        self.assertFalse(can_hover(Npc(template_session, 'bat')))

    def test_taken_out_of_the_fight_by_the_top_of_its_turn(self):
        # Sleep / stun / paralysis applied on someone else's turn still drop
        # the flyer before it acts.
        bat = self._bat(altitude=30.0)
        bat.statuses.append('stunned')
        bat.reset_turn(self.battle)
        self.assertEqual(bat.altitude_ft, 0.0)

    def test_a_condition_applied_mid_battle_drops_the_flyer_immediately(self):
        # Battle.commit settles airborne combatants after every action, so a
        # Sleep spell takes the bat out of the sky on the caster's turn.
        bat = self._bat(altitude=40.0)
        bat.statuses.append('sleep')
        hp_before = bat.hp()
        self.battle.settle_airborne_combatants()
        self.assertEqual(bat.altitude_ft, 0.0)
        self.assertLess(bat.hp(), hp_before)   # 40 ft: 4d6

    def test_a_restrained_flyer_falls_out_of_the_sky(self):
        # Restrained sets the speed to 0: "has its speed reduced to 0 ... the
        # creature falls".
        bat = self._bat(altitude=25.0)
        bat.statuses.append('restrained')
        hp_before = bat.hp()
        self.battle.settle_airborne_combatants()
        self.assertEqual(bat.altitude_ft, 0.0)
        self.assertLess(bat.hp(), hp_before)

    def test_a_healthy_hovering_flyer_is_left_alone(self):
        bat = self._bat(altitude=40.0)
        bat.properties['hover'] = True
        self.battle.settle_airborne_combatants()
        self.assertEqual(bat.altitude_ft, 40.0)
        self.assertEqual(bat.hp(), bat.max_hp())

    def test_fly_spell_ending_drops_the_target(self):
        # SRD Fly: "When the spell ends, the target falls if it is still
        # aloft, unless it can stop the fall."
        fighter = self._flyer()
        fighter.altitude_ft = 30.0
        hp_before = fighter.hp()
        fighter.dismiss_effect(fighter.casted_effects[-1]['effect'])
        self.assertFalse(fighter.is_flying())
        self.assertEqual(fighter.altitude_ft, 0.0)
        self.assertLess(fighter.hp(), hp_before)
        self.assertTrue(fighter.prone())

    def test_held_aloft_by_magic_does_not_drop_when_prone(self):
        # PHB: "...unless it has the ability to hover or it is being held
        # aloft by magic, such as by the fly spell."
        fighter = self._flyer()
        fighter.altitude_ft = 25.0
        hp_before = fighter.hp()
        fighter.do_prone()
        self.assertEqual(fighter.altitude_ft, 25.0)
        self.assertEqual(fighter.hp(), hp_before)

    def test_a_creature_with_its_own_wings_stays_up(self):
        # The extra granted speed ends; the bat's own fly speed remains.
        bat = self._bat(altitude=30.0)
        self.assertEqual(flight_lost_fall(bat, battle=self.battle,
                                          session=self.session), 0.0)
        self.assertEqual(bat.altitude_ft, 30.0)

    def test_feather_fall_catches_a_dropped_flyer(self):
        bat = self._bat(altitude=90.0)
        bat.statuses.append('feather_fall')
        hp_before = bat.hp()
        incapacitated_fall(bat, battle=self.battle, session=self.session)
        self.assertEqual(bat.altitude_ft, 0.0)
        self.assertEqual(bat.hp(), hp_before)
        self.assertFalse(bat.prone())


if __name__ == '__main__':
    unittest.main()
