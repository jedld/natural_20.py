import random
import unittest
from types import SimpleNamespace

from natural20.actions.attack_action import AttackAction
from natural20.actions.first_aid_action import FirstAidAction
from natural20.actions.move_action import MoveAction
from natural20.actions.second_wind_action import SecondWindAction
from natural20.actions.spell_action import SpellAction
from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.generic_controller import GenericController
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.tactical_controller import TacticalController, choose_tactical_action


class TestTacticalController(unittest.TestCase):
    def setUp(self):
        random.seed(7000)
        event_manager = EventManager()
        event_manager.standard_cli()
        self.session = Session(root_path='tests/fixtures', event_manager=event_manager)

    def test_prefers_second_wind_when_badly_hurt(self):
        battle_map = Map(self.session, 'battle_sim')
        battle = Battle(self.session, battle_map)
        controller = TacticalController(self.session)
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')

        battle.add(fighter, 'a', position='spawn_point_1', token='F', controller=controller)
        battle.start(combat_order=[fighter])
        fighter.reset_turn(battle)
        fighter.take_damage(60, session=self.session)

        choice = controller.move_for(fighter, battle)
        self.assertIsInstance(choice, SecondWindAction)

    def test_prefers_healing_spell_when_badly_hurt(self):
        battle_map = Map(self.session, 'battle_sim_objects')
        battle = Battle(self.session, battle_map)
        controller = TacticalController(self.session)
        cleric = PlayerCharacter.load(self.session, 'dwarf_cleric.yml')

        battle.add(cleric, 'a', position=[0, 5], token='C', controller=controller)
        battle.start(combat_order=[cleric])
        cleric.reset_turn(battle)
        cleric.take_damage(6, session=self.session)

        choice = controller.move_for(cleric, battle)
        self.assertIsInstance(choice, SpellAction)
        self.assertEqual(choice.spell_action.short_name(), 'cure_wounds')
        self.assertEqual(choice.target, cleric)

    def test_prefers_first_aid_for_adjacent_downed_ally(self):
        battle_map = Map(self.session, 'battle_sim_objects')
        battle = Battle(self.session, battle_map)
        controller = TacticalController(self.session)
        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        ally = PlayerCharacter.load(self.session, 'halfling_rogue.yml')

        battle.add(fighter, 'a', position='spawn_point_1', token='F', controller=controller)
        battle.add(ally, 'a', position='spawn_point_2', token='A')
        battle_map.move_to(fighter, 1, 2, battle)
        battle_map.move_to(ally, 1, 1, battle)
        fighter.deduct_item('healing_potion', 1)
        ally.attributes['hp'] = 0  # downed: First Aid needs 0 Hit Points
        ally.make_unconscious()

        battle.start(combat_order=[fighter, ally])
        fighter.reset_turn(battle)

        actions = controller._compute_available_moves(fighter, battle)
        self.assertTrue(any(isinstance(action, FirstAidAction) for action in actions))
        choice = controller.select_action(battle, fighter, actions)
        self.assertIsInstance(choice, FirstAidAction)
        self.assertEqual(choice.target, ally)

    def test_completes_real_battle_turns_for_all_profiles(self):
        for profile in ('story', 'standard', 'tactical_preview'):
            random.seed(1234)
            battle_map = Map(self.session, 'battle_sim')
            battle = Battle(self.session, battle_map)
            tactical = TacticalController(self.session, profile=profile)
            tactical.explain = True
            generic = GenericController(self.session)

            fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
            goblin = self.session.npc('goblin')
            battle.add(fighter, 'a', position=[1, 2], token='F', controller=tactical)
            battle.add(goblin, 'b', position=[3, 2], token='G', controller=generic)
            battle.start(combat_order=[fighter, goblin])

            fighter.reset_turn(battle)
            action = tactical.move_for(fighter, battle)
            self.assertIsNotNone(action, f"Expected an action for profile={profile}")
            self.assertIsNotNone(tactical.last_explanation)
            self.assertGreaterEqual(len(tactical.last_explanation), 1)

    def test_multi_turn_skirmish_runs_cleanly(self):
        """Run multiple full turns of TacticalController vs GenericController."""
        random.seed(42)
        battle_map = Map(self.session, 'battle_sim')
        battle = Battle(self.session, battle_map)
        tactical = TacticalController(self.session, profile='tactical_preview')
        generic = GenericController(self.session)

        fighter = PlayerCharacter.load(self.session, 'high_elf_fighter.yml')
        cleric = PlayerCharacter.load(self.session, 'dwarf_cleric.yml')
        goblin1 = self.session.npc('goblin')
        goblin2 = self.session.npc('goblin')

        battle.add(fighter, 'a', position=[1, 2], token='F', controller=tactical)
        battle.add(cleric, 'a', position=[1, 3], token='C', controller=tactical)
        battle.add(goblin1, 'b', position=[4, 2], token='G', controller=generic)
        battle.add(goblin2, 'b', position=[4, 3], token='H', controller=generic)
        battle.start(combat_order=[fighter, goblin1, cleric, goblin2])

        turns_taken = 0
        for _ in range(12):
            if battle.battle_ends():
                break
            entity = battle.current_turn()
            if entity is None:
                break
            entity.reset_turn(battle)
            ctrl = tactical if battle.entity_group_for(entity) == 'a' else generic
            for _step in range(8):
                if battle.battle_ends() or not entity.conscious():
                    break
                act = ctrl.move_for(entity, battle)
                if act is None:
                    break
                battle.action(act)
                battle.commit(act)
            turns_taken += 1
            battle.next_turn()
        self.assertGreater(turns_taken, 0)

    def test_serialization_round_trip(self):
        ctrl = TacticalController(self.session, profile='story', policy_seed=42)
        ctrl.state['note'] = 'ok'
        rebuilt = TacticalController.from_dict(ctrl.to_dict())
        self.assertIsInstance(rebuilt, TacticalController)
        self.assertEqual(rebuilt.profile, 'story')
        self.assertEqual(rebuilt.policy_seed, 42)
        self.assertEqual(rebuilt.state, {'note': 'ok'})

    def test_invalid_profile_raises(self):
        with self.assertRaises(ValueError):
            TacticalController(self.session, profile='nonexistent')

    def test_strict_fog_of_war_invariance(self):
        """Moving or removing an unseen hidden enemy must not alter scores or choice."""
        class _Grid:
            size = (12, 12)
            feet_per_grid = 5

            def wall(self, x, y):
                return False

            def can_see(self, obs, tgt):
                return not getattr(tgt, '_hidden', False)

        def _make_unit(uid, team, pos, hp=20, ac=14, hidden=False, invisible=False):
            u = SimpleNamespace(
                id=uid,
                team=team,
                pos=pos,
                _hp=hp,
                _max_hp=hp,
                _ac=ac,
                _hidden=hidden,
                statuses=set(),
                attacks=[{
                    'name': 'sword',
                    'type': 'melee_attack',
                    'range': 5,
                    'range_max': 5,
                    'attack': 5,
                    'damage_die': '1d8+3',
                    'damage_type': 'slashing',
                }],
            )
            if hidden:
                u.statuses.add('hidden')
            if invisible:
                u.statuses.add('invisible')
            u.hp = lambda: u._hp
            u.max_hp = lambda: u._max_hp
            u.armor_class = lambda: u._ac
            u.dead = lambda: False
            u.conscious = lambda: u._hp > 0
            return u

        bmap = _Grid()
        hero = _make_unit('hero', 'a', (2, 2), hp=28, ac=16)
        visible_foe = _make_unit('vis', 'b', (5, 2), hp=15, ac=13)
        hidden_a = _make_unit('hid', 'b', (3, 2), hp=4, ac=10, hidden=True)
        hidden_b = _make_unit('hid', 'b', (10, 10), hp=4, ac=10, hidden=True)

        moves = [
            SimpleNamespace(action_type='move', move_path=[(2, 2), (3, 2)]),
            SimpleNamespace(action_type='move', move_path=[(2, 2), (2, 3)]),
            SimpleNamespace(action_type='move', move_path=[(2, 2), (1, 2)]),
        ]
        idx1, sc1 = choose_tactical_action(hero, [hero, visible_foe, hidden_a], moves, bmap=bmap)
        idx2, sc2 = choose_tactical_action(hero, [hero, visible_foe, hidden_b], moves, bmap=bmap)
        idx3, sc3 = choose_tactical_action(hero, [hero, visible_foe], moves, bmap=bmap)

        self.assertEqual(idx1, idx2)
        self.assertEqual(idx1, idx3)
        self.assertEqual(sc1, sc2)
        self.assertEqual(sc1, sc3)

        # Control: an audible (non-hidden) invisible foe right next to us IS tracked.
        invis_near = _make_unit('inv', 'b', (3, 2), hp=15, ac=13, hidden=False, invisible=True)
        _, sc_inv = choose_tactical_action(hero, [hero, visible_foe, invis_near], moves, bmap=bmap)
        self.assertNotEqual(sc_inv, sc3)

    def test_preserves_soft_cc_when_active_foes_remain(self):
        hero = SimpleNamespace(
            id='hero', team='a', pos=(2, 2), statuses=set(),
            attacks=[{'name': 'sword', 'type': 'melee_attack', 'range': 5, 'range_max': 5, 'attack': 6, 'damage_die': '1d8+4', 'damage_type': 'slashing'}],
            hp=lambda: 30, max_hp=lambda: 30, armor_class=lambda: 16, dead=lambda: False, conscious=lambda: True,
        )
        active = SimpleNamespace(
            id='e1', team='b', pos=(3, 2), statuses=set(),
            attacks=[{'name': 'club', 'type': 'melee_attack', 'range': 5, 'range_max': 5, 'attack': 4, 'damage_die': '1d6+2', 'damage_type': 'bludgeoning'}],
            hp=lambda: 22, max_hp=lambda: 22, armor_class=lambda: 13, dead=lambda: False, conscious=lambda: True,
        )
        hypnotized = SimpleNamespace(
            id='e2', team='b', pos=(2, 3), statuses={'hypnotic_pattern'},
            attacks=[{'name': 'club', 'type': 'melee_attack', 'range': 5, 'range_max': 5, 'attack': 4, 'damage_die': '1d6+2', 'damage_type': 'bludgeoning'}],
            hp=lambda: 22, max_hp=lambda: 22, armor_class=lambda: 13, dead=lambda: False, conscious=lambda: True,
        )
        cands = [
            SimpleNamespace(action_type='attack', using='sword', target=hypnotized),
            SimpleNamespace(action_type='attack', using='sword', target=active),
        ]
        best_idx, scores = choose_tactical_action(hero, [hero, active, hypnotized], cands)
        self.assertEqual(best_idx, 1)
        self.assertGreater(scores[1], scores[0])


if __name__ == '__main__':
    unittest.main()
