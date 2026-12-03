"""GenericController: creatures move toward enemies they hear but can't see (issue #10).

Map ``hearing_wall``: a wall at x=5 splits the room; the only way around is
the gap along the bottom row (y=7). The goblin starts at (2, 4).
"""
import random
import unittest

from natural20.actions.move_action import MoveAction
from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.generic_controller import GenericController
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.session import Session


GOBLIN_POS = (2, 4)
HEARD_POS = (8, 4)     # behind the wall, 30 ft away
FAR_POS = (18, 4)      # behind the wall, 80 ft away (hearing range is 60 ft)
SEEN_POS = (2, 1)      # same side of the wall, in plain sight


class GenericControllerHearingTest(unittest.TestCase):
    def setUp(self):
        random.seed(1010)
        event_manager = EventManager()
        event_manager.standard_cli()
        self.session = Session(root_path='tests/fixtures', event_manager=event_manager)
        self.map = Map(self.session, 'hearing_wall')
        self.battle = Battle(self.session, self.map)
        self.controller = GenericController(self.session)
        self.goblin = self.session.npc('goblin', {'name': 'Goblin'})

    def _start(self, *enemies):
        self.battle.add(self.goblin, 'b', position=list(GOBLIN_POS), controller=self.controller)
        for enemy, pos in enemies:
            self.battle.add(enemy, 'a', position=list(pos))
        self.battle.start(combat_order=[self.goblin] + [e for e, _ in enemies])
        self.goblin.reset_turn(self.battle)

    def _fighter(self):
        return PlayerCharacter.load(self.session, 'high_elf_fighter.yml')

    def _investigate(self):
        enemies = self.controller._get_enemy_positions(self.battle, self.goblin)
        data = self.controller._battle_data(self.battle, self.goblin)
        return enemies, data['investigate_location']

    def _path_length(self, start, dest):
        from natural20.ai.path_compute import PathCompute
        path = PathCompute(self.battle, self.map, self.goblin, ignore_opposing=True) \
            .compute_path(start[0], start[1], dest[0], dest[1])
        return len(path) if path else None

    def test_heard_enemy_behind_wall_becomes_investigate_target(self):
        fighter = self._fighter()
        self._start((fighter, HEARD_POS))
        self.assertFalse(self.battle.can_see(self.goblin, fighter))

        enemies, investigate = self._investigate()
        self.assertEqual(enemies, {})
        self.assertIn(HEARD_POS, investigate)

        choice = self.controller.move_for(self.goblin, self.battle)
        self.assertIsInstance(choice, MoveAction)
        destination = tuple(choice.move_path[-1])
        self.assertLess(self._path_length(destination, HEARD_POS),
                        self._path_length(GOBLIN_POS, HEARD_POS))

    def test_deafened_creature_does_not_hear(self):
        fighter = self._fighter()
        self._start((fighter, HEARD_POS))
        self.goblin.statuses.append('deafened')

        _enemies, investigate = self._investigate()
        self.assertNotIn(HEARD_POS, investigate)
        self.assertEqual(investigate, {})

    def test_hidden_enemy_is_not_heard(self):
        fighter = self._fighter()
        self._start((fighter, HEARD_POS))
        fighter.do_hide(20)

        _enemies, investigate = self._investigate()
        self.assertEqual(investigate, {})

    def test_enemy_beyond_hearing_range_is_not_heard(self):
        fighter = self._fighter()
        self._start((fighter, FAR_POS))
        self.assertGreater(self.map.distance(self.goblin, fighter) * self.map.feet_per_grid, 60)

        _enemies, investigate = self._investigate()
        self.assertEqual(investigate, {})

    def test_seen_enemy_takes_priority_over_heard_one(self):
        heard = self._fighter()
        seen = PlayerCharacter.load(self.session, 'high_elf_mage.yml')
        self._start((heard, HEARD_POS), (seen, SEEN_POS))
        self.assertTrue(self.battle.can_see(self.goblin, seen))
        self.assertFalse(self.battle.can_see(self.goblin, heard))

        enemies, investigate = self._investigate()
        self.assertIn(seen, enemies)
        self.assertIn(HEARD_POS, investigate)

        # Action and bonus action already spent (else it shoots the mage):
        # only movement is left, and it goes toward the creature it sees.
        state = self.battle.entity_state_for(self.goblin)
        state['action'] = 0
        state['bonus_action'] = 0
        choice = self.controller.move_for(self.goblin, self.battle)
        self.assertIsInstance(choice, MoveAction)
        destination = tuple(choice.move_path[-1])
        self.assertLess(self._path_length(destination, SEEN_POS),
                        self._path_length(GOBLIN_POS, SEEN_POS))

    def test_marker_follows_the_heard_enemy(self):
        fighter = self._fighter()
        self._start((fighter, HEARD_POS))
        _enemies, investigate = self._investigate()
        self.assertIn(HEARD_POS, investigate)

        self.map.move_to(fighter, 9, 3, self.battle)
        _enemies, investigate = self._investigate()
        self.assertNotIn(HEARD_POS, investigate)
        self.assertIn((9, 3), investigate)


if __name__ == '__main__':
    unittest.main()
