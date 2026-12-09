"""Issue #34 Q5: Stunned / Incapacitated movement across the two editions.

SRD 5.2.1 conditions: Paralyzed, Petrified and Unconscious each say "Speed 0.
Your Speed is 0 and can't increase." Stunned carries **no** Speed clause, so a
2024 stunned creature keeps its Speed and may still move on its turn; the
generic Incapacitated condition only removes Actions, Bonus Actions and
Reactions. The 2014 SRD's Stunned says "can't move", so there the condition
still zeroes Speed (``Ruleset.stunned_sets_speed_zero``).
"""

import json
import random
import tempfile
import unittest
from pathlib import Path

import yaml

from natural20.actions.move_action import MoveAction
from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.generic_controller import GenericController
from natural20.map import Map
from natural20.npc import Npc
from natural20.player_character import PlayerCharacter
from natural20.session import Session


def _session(ruleset=None):
    em = EventManager()
    em.standard_cli()
    tmp = Path(tempfile.mkdtemp())
    (tmp / 'maps').mkdir(exist_ok=True)
    rows = ['.' * 16 for _ in range(16)]
    (tmp / 'maps' / 'field.yml').write_text(yaml.safe_dump({
        'name': 'Field', 'description': 'open field',
        'map': {'illumination': 1.0, 'base': rows, 'meta': rows},
        'legend': {}}))
    (tmp / 'game.yml').write_text(yaml.safe_dump({
        'name': 'Stunned Fixture', 'ruleset': ruleset or '5e-2014',
        'starting_map': 'maps/field'}))
    (tmp / 'index.json').write_text(json.dumps({
        'tile_size': 70, 'title': 't', 'logins': [],
        'default_controllers': [], 'expansion_packs': {}}))
    return Session(root_path=str(tmp), event_manager=em)


def _fighter(session, uid='stun_fighter'):
    return PlayerCharacter(session, {
        'name': 'Stunme', 'entity_uid': uid, 'race': 'human',
        'classes': {'fighter': 5}, 'level': 5,
        'max_hp': 50, 'hp': 50, 'hit_die': 'inherit',
        'ability': {'str': 16, 'dex': 14, 'con': 14, 'int': 10, 'wis': 10, 'cha': 10},
        'equipped': ['longsword'], 'inventory': [{'type': 'longsword', 'qty': 1}],
        'token': ['S'], 'group': 'a',
    })


class ZeroSpeedStatusesTest(unittest.TestCase):
    """Paralyzed / Petrified / Unconscious / sleep / dead all set Speed 0 in
    both editions; the check lives on Entity.speed and the PlayerCharacter
    override alike."""

    def run_check(self, session):
        random.seed(4242)
        fighter = _fighter(session)
        session.register_entity(fighter)
        base_speed = fighter.speed()
        for status in ('paralyzed', 'petrified', 'unconscious', 'sleep', 'dead'):
            fighter.statuses = [status]
            self.assertEqual(fighter.speed(), 0, f'{status} must zero Speed')
        fighter.statuses = []
        self.assertEqual(fighter.speed(), base_speed)
        # Restrained keeps its own zero-speed rule.
        fighter.statuses = ['restrained']
        self.assertEqual(fighter.speed(), 0)

    def test_player_character_zero_speed_statuses(self):
        self.run_check(_session('5e-2024'))

    def test_entity_zero_speed_statuses(self):
        # NPCs go through Entity.speed (no PlayerCharacter override).
        session = _session('5e-2014')
        goblin = Npc(session, 'goblin', {'name': 'g'})
        base_speed = goblin.properties['speed']
        for status in ('paralyzed', 'petrified', 'unconscious', 'sleep', 'dead'):
            goblin.statuses = [status]
            self.assertEqual(goblin.speed(), 0, f'{status} must zero Speed')
        goblin.statuses = []
        self.assertEqual(goblin.speed(), base_speed)


class StunnedSpeedEditionTest(unittest.TestCase):
    """2014 Stunned: "can't move" -> Speed 0. 2024 Stunned: no Speed clause
    -> the creature keeps moving."""

    def test_2014_stunned_zeroes_speed(self):
        session = _session('5e-2014')
        fighter = _fighter(session, 's2014')
        session.register_entity(fighter)
        base = fighter.speed()
        fighter.statuses = ['stunned']
        self.assertEqual(fighter.speed(), 0)
        fighter.statuses = []
        self.assertEqual(fighter.speed(), base)

    def test_2024_stunned_keeps_speed(self):
        session = _session('5e-2024')
        fighter = _fighter(session, 's2024')
        session.register_entity(fighter)
        base = fighter.speed()
        fighter.statuses = ['stunned']
        self.assertEqual(fighter.speed(), base)
        # ... and the zero-speed conditions still apply on top.
        fighter.statuses = ['stunned', 'paralyzed']
        self.assertEqual(fighter.speed(), 0)


class IncapacitatedTurnTest(unittest.TestCase):
    """``Battle.while_active`` refreshes the movement budget for an
    incapacitated creature (reset_turn grants Speed), zeroes the action
    budgets the condition removes, emits ``turn_skipped`` and still plays the
    turn through the callback (the webapp equivalent is ai_loop)."""

    def _battle(self, ruleset):
        session = _session(ruleset)
        battle_map = Map(session, 'maps/field')
        battle = Battle(session, battle_map)
        fighter = _fighter(session)
        session.register_entity(fighter)
        foe = Npc(session, 'goblin', {'name': 'g'})
        battle_map.add(fighter, 2, 5)
        battle_map.add(foe, 8, 5)
        battle.add(fighter, 'a', add_to_initiative=True)
        battle.add(foe, 'b', add_to_initiative=True)
        battle.start(combat_order=[fighter, foe])
        return session, battle_map, battle, fighter, foe

    def test_2024_stunned_turn_refreshes_movement_and_zeroes_actions(self):
        session, battle_map, battle, fighter, foe = self._battle('5e-2024')
        fighter.statuses.append('stunned')
        events = []
        session.event_manager.register_event_listener(
            'turn_skipped', lambda e: events.append(e))

        played = []

        def cb(entity):
            played.append(entity)
            return False

        battle.while_active(max_rounds=1, callback=cb)

        # The stunned fighter's turn was played and flagged.
        self.assertIn(fighter, played)
        skipped = [e for e in events if e.get('target') is fighter]
        self.assertTrue(skipped, 'no turn_skipped event for the stunned fighter')
        self.assertEqual(skipped[0].get('reason'), 'incapacitated')
        # Action budgets zeroed; the movement budget came from Speed.
        state = battle.entity_state_for(fighter)
        self.assertEqual(state['action'], 0)
        self.assertEqual(state['bonus_action'], 0)
        # No Reaction while Stunned (p. 184), but the Reaction is not spent
        # (p. 10): it comes back if the condition ends before the next turn.
        self.assertFalse(fighter.has_reaction(battle))
        self.assertEqual(state['reaction'], 1)
        # reset_turn ran: movement budget equals the creature's Speed.
        self.assertEqual(state['movement'], fighter.speed())

    def test_2014_stunned_turn_also_refreshes(self):
        session, battle_map, battle, fighter, foe = self._battle('5e-2014')
        fighter.statuses.append('stunned')
        battle.while_active(max_rounds=1, callback=lambda e: False)
        state = battle.entity_state_for(fighter)
        # 2014 Stunned zeroes Speed, so the refreshed budget is 0.
        self.assertEqual(state['movement'], 0)
        self.assertEqual(state['action'], 0)

    def test_generic_controller_move_for_has_no_incapacitated_early_return(self):
        session, battle_map, battle, fighter, foe = self._battle('5e-2024')
        fighter.statuses.append('stunned')
        fighter.reset_turn(battle)
        controller = GenericController(session)
        # A 2024 stunned creature still gets a move plan.
        move = controller.move_for(fighter, battle)
        self.assertIsNotNone(move)
        self.assertEqual(move.action_type, 'move')


class MoveActionIncapacitatedTest(unittest.TestCase):
    """``MoveAction.resolve``: zero-speed incapacitated movers fail closed
    with a 0 movement budget; a 2024 stunned walker falls through to normal
    move processing."""

    def _battle(self):
        session = _session('5e-2024')
        battle_map = Map(session, 'maps/field')
        battle = Battle(session, battle_map)
        fighter = _fighter(session)
        session.register_entity(fighter)
        battle_map.add(fighter, 2, 5)
        battle.add(fighter, 'a', add_to_initiative=True)
        battle.start(combat_order=[fighter])
        fighter.reset_turn(battle)
        return session, battle_map, battle, fighter

    def test_paralyzed_mover_gets_zero_budget(self):
        session, battle_map, battle, fighter = self._battle()
        fighter.statuses.append('paralyzed')

        move = MoveAction(session, fighter, 'move')
        move.move_path = [[2, 5], [3, 5], [4, 5]]
        move.resolve(session, battle_map, {'battle': battle})
        battle.commit(move)
        # Paralyzed -> Speed 0 -> the move collapses to the current square.
        self.assertEqual(list(battle_map.position_of(fighter)), [2, 5])
        self.assertEqual(battle.entity_state_for(fighter)['movement'], 0)

    def test_stunned_2024_mover_walks(self):
        session, battle_map, battle, fighter = self._battle()
        fighter.statuses.append('stunned')

        move = MoveAction(session, fighter, 'move')
        move.move_path = [[2, 5], [3, 5], [4, 5]]
        move.resolve(session, battle_map, {'battle': battle})
        battle.commit(move)
        # 2024 Stunned keeps Speed: the mover walks its path.
        self.assertEqual(list(battle_map.position_of(fighter)), [4, 5])

    def test_unconscious_mover_fails_closed(self):
        session, battle_map, battle, fighter = self._battle()
        fighter.statuses.append('unconscious')

        move = MoveAction(session, fighter, 'move')
        move.move_path = [[2, 5], [3, 5], [4, 5]]
        move.resolve(session, battle_map, {'battle': battle})
        battle.commit(move)
        self.assertEqual(list(battle_map.position_of(fighter)), [2, 5])


if __name__ == '__main__':
    unittest.main()