import unittest
from natural20.actions.first_aid_action import FirstAidAction
from natural20.event_manager import EventManager
from natural20.session import Session
from natural20.map import Map
from natural20.battle import Battle
from natural20.player_character import PlayerCharacter
from natural20.map_renderer import MapRenderer
from natural20.utils.action_builder import autobuild
import random

class TestFirstAidAction(unittest.TestCase):
    def setUp(self):
        event_manager = EventManager()
        event_manager.standard_cli()
        random.seed(7000)
        self.session = Session(root_path='tests/fixtures', event_manager=event_manager)
        self.map = Map(self.session, 'battle_sim_objects')
        self.battle = Battle(self.session, self.map)
        self.fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        self.rogue = PlayerCharacter.load(self.session, 'halfling_rogue.yml')
        self.battle.add(self.fighter, 'a', position='spawn_point_1', token='G')
        self.battle.add(self.rogue, 'b', position='spawn_point_2', token='g')
        self.rogue.reset_turn(self.battle)
        self.fighter.reset_turn(self.battle)
        self.map.move_to(self.fighter, 1, 2, self.battle)
        self.map.move_to(self.rogue, 1, 1, self.battle)
        self.rogue.attributes['hp'] = 0  # downed: First Aid needs 0 Hit Points
        self.rogue.make_unconscious()

    def test_can(self):
        print(MapRenderer(self.map).render())
        self.assertTrue(FirstAidAction.can(self.fighter, self.battle))

    def test_choosing_another_target_keeps_the_first_choice(self):
        choose = FirstAidAction.build(self.session, self.fighter)['next']
        first = choose(self.rogue)
        other = self.session.npc('goblin')
        second = choose(other)
        self.assertIsNot(first, second)
        self.assertIs(first.target, self.rogue)
        self.assertIs(second.target, other)

    def test_autobuild_offers_each_downed_target_once(self):
        other = self.session.npc('goblin')
        self.battle.add(other, 'b', position=(2, 2), token='t')
        other.attributes['hp'] = 0
        other.make_unconscious()
        options = autobuild(self.session, FirstAidAction, self.fighter, self.battle, map=self.map)
        self.assertCountEqual([a.target for a in options], [self.rogue, other])

    def test_builder_keeps_the_selected_subclass(self):
        class SpecialAid(FirstAidAction):
            def __init__(self, session, source, action_type='special_aid', opts=None):
                super().__init__(session, source, action_type, opts)

        options = autobuild(self.session, SpecialAid, self.fighter, self.battle, map=self.map)
        self.assertEqual(len(options), 1)
        self.assertIsInstance(options[0], SpecialAid)
        self.assertEqual(options[0].action_type, 'special_aid')

    def test_perform_first_aid(self):
        print(MapRenderer(self.map).render())
        self.assertFalse(self.rogue.stable())
        action = FirstAidAction.build(self.session, self.fighter)['next'](self.rogue)
        random.seed(1000)
        self.battle.action(action)
        self.battle.commit(action)
        self.assertTrue(self.rogue.stable())

    def test_healers_kit_has_ten_uses(self):
        self.fighter.add_item('healers_kit', 2)
        for remaining in range(9, -1, -1):
            action = FirstAidAction.build(self.session, self.fighter)['next'](self.rogue)
            action.resolve(self.session, self.map, {'battle': self.battle})
            self.assertEqual(self.fighter.inventory['healers_kit']['qty'], 2)
            FirstAidAction.apply(self.battle, action.result[0], self.session)
            if remaining:
                self.assertEqual(self.fighter.inventory['healers_kit']['uses_remaining'], [remaining, 10])
            self.rogue.statuses.remove('stable')
        self.assertEqual(self.fighter.inventory['healers_kit']['qty'], 1)
        self.assertEqual(self.fighter.inventory['healers_kit']['uses_remaining'], [10])

    def test_healers_kit_remaining_uses_survive_character_save(self):
        import copy
        self.fighter.add_item('healers_kit')
        action = FirstAidAction.build(self.session, self.fighter)['next'](self.rogue)
        action.resolve(self.session, self.map, {'battle': self.battle})
        FirstAidAction.apply(self.battle, action.result[0], self.session)
        data = copy.deepcopy({key: value for key, value in self.fighter.to_dict().items() if key != 'session'})
        data['session'] = self.session
        restored = PlayerCharacter.from_dict(data)
        self.assertEqual(restored.inventory['healers_kit']['uses_remaining'], [9])

    def test_partially_used_kits_transfer_and_stack_without_refilling(self):
        self.fighter.add_item('healers_kit', 2)
        action = FirstAidAction.build(self.session, self.fighter)['next'](self.rogue)
        action.resolve(self.session, self.map, {'battle': self.battle})
        FirstAidAction.apply(self.battle, action.result[0], self.session)
        removed = self.fighter.deduct_item('healers_kit')
        self.rogue.add_item('healers_kit', source_item=removed)
        self.assertEqual(self.fighter.inventory['healers_kit']['uses_remaining'], [10])
        self.assertEqual(self.rogue.inventory['healers_kit']['uses_remaining'], [9])
        self.rogue.add_item('healers_kit', source_item={'type': 'healers_kit', 'qty': 1, 'uses_remaining': [4]})
        self.assertEqual(self.rogue.inventory['healers_kit']['uses_remaining'], [9, 4])

    def test_partially_used_kit_survives_container_round_trip(self):
        self.fighter.add_item('backpack')
        self.fighter.add_item('healers_kit')
        self.fighter.inventory['healers_kit']['uses_remaining'] = [7]
        self.assertTrue(self.fighter.stow_item('backpack', 'healers_kit')[0])
        self.assertTrue(self.fighter.retrieve_item('backpack', 'healers_kit')[0])
        self.assertEqual(self.fighter.inventory['healers_kit']['uses_remaining'], [7])

    def test_autobuild_targets_only_unconscious_allies(self):
        print(MapRenderer(self.map).render())
        actions = autobuild(self.session, FirstAidAction, self.fighter, self.battle, map=self.map)

        self.assertEqual(len(actions), 1)
        self.assertIs(actions[0].target, self.rogue)

if __name__ == '__main__':
    unittest.main()
