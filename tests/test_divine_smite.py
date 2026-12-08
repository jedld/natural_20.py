# pyright: reportGeneralTypeIssues=false

import json
import random
import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

from natural20.actions.attack_action import AttackAction
from natural20.action import AsyncReactionHandler
from natural20.controller import Controller
from natural20.die_roll import DieRoll
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.battle import Battle
from natural20.player_character import PlayerCharacter
from natural20.session import Session

FIXTURES = Path(__file__).resolve().parent / 'fixtures'


class AlwaysSmiteController(Controller):
    def __init__(self, session):
        super().__init__(session)

    def select_reaction(self, entity, battle, map_obj, valid_actions, event):
        return valid_actions[0] if valid_actions else None


class AsyncSmiteController(Controller):
    def __init__(self, session):
        super().__init__(session)

    def select_reaction(self, entity, battle, map_obj, valid_actions, event):
        yield entity, event, valid_actions


class TestDivineSmite(unittest.TestCase):
    def make_session(self):
        event_manager = EventManager()
        event_manager.standard_cli()
        return Session(root_path='tests/fixtures', event_manager=event_manager)

    def setUp(self):
        random.seed(8128)
        self.session = self.make_session()
        self.map = Map(self.session, 'battle_sim_objects')
        self.battle = Battle(self.session, self.map)

    def _prepare_paladin(self, controller):
        paladin = PlayerCharacter.load(self.session, 'goliath_paladin.yml')
        self.battle.add(paladin, 'heroes', controller=controller, position=[0, 5])
        return paladin

    def _prepare_enemy(self, name, position):
        enemy = self.session.npc(name)
        self.battle.add(enemy, 'foes', position=position)
        return enemy

    def _execute_attack(self, attacker, target):
        attack = AttackAction(self.session, attacker, 'attack')
        attack.target = target
        attack.using = 'warhammer'
        DieRoll.fudge(18)
        self.battle.execute_action(attack)
        return attack

    def test_divine_smite_consumes_resources(self):
        controller = AlwaysSmiteController(self.session)
        paladin = self._prepare_paladin(controller)
        enemy = self._prepare_enemy('goblin', [1, 5])
        self.battle.start()
        paladin.reset_turn(self.battle)
        enemy.reset_turn(self.battle)

        initial_slots = paladin.spell_slots['paladin'][1]
        initial_bonus = self.battle.entity_state_for(paladin)['bonus_action']

        attack = self._execute_attack(paladin, enemy)

        smite = next((item for item in attack.result if isinstance(item, dict) and item.get('trigger') == 'divine_smite'), None)
        self.assertIsNotNone(smite, 'Divine Smite result not found in attack resolution')
        self.assertEqual(smite['damage_type'], 'radiant')
        self.assertEqual(len(smite['damage_roll'].rolls), 2)

        # Divine Smite costs no action — only the spell slot is consumed.
        self.assertEqual(paladin.spell_slots['paladin'][1], initial_slots - 1)
        self.assertEqual(self.battle.entity_state_for(paladin)['bonus_action'], initial_bonus)

        self.battle.commit(attack)
        self.assertLess(enemy.hp(), enemy.max_hp())

    def test_divine_smite_bonus_vs_undead(self):
        controller = AlwaysSmiteController(self.session)
        paladin = self._prepare_paladin(controller)
        undead = self._prepare_enemy('skeleton', [1, 5])
        self.battle.start()
        paladin.reset_turn(self.battle)
        undead.reset_turn(self.battle)

        attack = self._execute_attack(paladin, undead)

        smite = next((item for item in attack.result if isinstance(item, dict) and item.get('trigger') == 'divine_smite'), None)
        self.assertIsNotNone(smite, 'Divine Smite result not found in attack resolution')
        # Undead targets add an extra d8
        self.assertEqual(len(smite['damage_roll'].rolls), 3)
        self.battle.commit(attack)

    def test_divine_smite_async_flow(self):
        controller = AsyncSmiteController(self.session)
        paladin = self._prepare_paladin(controller)
        foe = self._prepare_enemy('goblin', [1, 5])
        self.battle.start()
        paladin.reset_turn(self.battle)
        foe.reset_turn(self.battle)

        attack = AttackAction(self.session, paladin, 'attack')
        attack.target = foe
        attack.using = 'warhammer'
        DieRoll.fudge(18)

        try:
            self.battle.action(attack)
        except AsyncReactionHandler as handler:
            self.assertEqual(handler.reaction_type, 'on_attack_hit')
            for _, _, actions in handler.resolve():
                handler.send(actions[0])
            attack = self.battle.action(attack)

        smite = next((item for item in attack.result if isinstance(item, dict) and item.get('trigger') == 'divine_smite'), None)
        self.assertIsNotNone(smite)
        self.battle.commit(attack)

    def test_divine_smite_dice_cap(self):
        """Per RAW Divine Smite caps at 5d8 (6d8 vs undead/fiend)."""
        from natural20.actions.divine_smite_action import DivineSmiteAction

        controller = AlwaysSmiteController(self.session)
        paladin = self._prepare_paladin(controller)
        goblin = self._prepare_enemy('goblin', [1, 5])
        skeleton = self._prepare_enemy('skeleton', [2, 5])
        spell_details = self.session.load_spell('divine_smite')

        # 1st-level slot: 2d8 base
        action = DivineSmiteAction(self.session, paladin, goblin, 1, spell_details, {})
        self.assertEqual(action._damage_dice_count(), 2)

        # 4th-level slot: capped at 5d8
        action = DivineSmiteAction(self.session, paladin, goblin, 4, spell_details, {})
        self.assertEqual(action._damage_dice_count(), 5)

        # 5th-level slot: still capped at 5d8 (no further increase)
        action = DivineSmiteAction(self.session, paladin, goblin, 5, spell_details, {})
        self.assertEqual(action._damage_dice_count(), 5)

        # 4th-level slot vs undead: 5d8 + 1d8 = 6d8
        action = DivineSmiteAction(self.session, paladin, skeleton, 4, spell_details, {})
        self.assertEqual(action._damage_dice_count(), 6)

        # 5th-level slot vs undead: still 6d8 (cap)
        action = DivineSmiteAction(self.session, paladin, skeleton, 5, spell_details, {})
        self.assertEqual(action._damage_dice_count(), 6)

    def test_divine_smite_doubles_dice_on_crit(self):
        """A critical hit doubles the Divine Smite damage dice."""
        controller = AlwaysSmiteController(self.session)
        paladin = self._prepare_paladin(controller)
        enemy = self._prepare_enemy('goblin', [1, 5])
        self.battle.start()
        paladin.reset_turn(self.battle)
        enemy.reset_turn(self.battle)

        attack = AttackAction(self.session, paladin, 'attack')
        attack.target = enemy
        attack.using = 'warhammer'
        # Force a natural 20 on the attack roll.
        DieRoll.fudge(20)
        self.battle.execute_action(attack)

        smite = next((item for item in attack.result if isinstance(item, dict) and item.get('trigger') == 'divine_smite'), None)
        self.assertIsNotNone(smite, 'Divine Smite result not found in attack resolution')
        # Base 2d8 doubled = 4d8 of radiant on a crit.
        self.assertEqual(len(smite['damage_roll'].rolls), 4)
        self.battle.commit(attack)


class TestThrownWeaponSmites(unittest.TestCase):
    """Issue #34 Q6: which weapon hits can trigger Divine Smite.

    SRD 5.2.1 (2024) Divine Smite triggers "immediately after hitting a
    target with a Melee weapon or an Unarmed Strike". The Javelin lives in
    the Simple **Melee** weapon table with the Thrown property, so a thrown
    Javelin hit qualifies in 2024. The 2014 feature keys off "a melee
    weapon attack" and the engine keeps rejecting thrown hits there."""

    def setUp(self):
        random.seed(4211)

    def _session(self, ruleset):
        event_manager = EventManager()
        event_manager.standard_cli()
        tmp = Path(tempfile.mkdtemp())
        (tmp / 'maps').mkdir(exist_ok=True)
        rows = ['.' * 16 for _ in range(16)]
        (tmp / 'maps' / 'field.yml').write_text(yaml.safe_dump({
            'name': 'Field', 'description': 'open field',
            'map': {'illumination': 1.0, 'base': rows, 'meta': rows},
            'legend': {}}))
        (tmp / 'game.yml').write_text(yaml.safe_dump({
            'name': 'Smite Fixture', 'ruleset': ruleset,
            'starting_map': 'maps/field'}))
        (tmp / 'index.json').write_text(json.dumps({
            'tile_size': 70, 'title': 't', 'logins': [],
            'default_controllers': [], 'expansion_packs': {}}))
        shutil.copy(FIXTURES / 'goliath_paladin.yml', tmp / 'goliath_paladin.yml')
        return Session(root_path=str(tmp), event_manager=event_manager)

    def _battle_with(self, ruleset, controller=None):
        session = self._session(ruleset)
        battle_map = Map(session, 'maps/field')
        battle = Battle(session, battle_map)
        paladin = PlayerCharacter.load(session, 'goliath_paladin.yml', override={
            'equipped': ['shield', 'chain_mail', 'warhammer', 'javelin'],
            'inventory': [{'type': 'shield', 'qty': 1},
                          {'type': 'chain_mail', 'qty': 1},
                          {'type': 'warhammer', 'qty': 1},
                          {'type': 'javelin', 'qty': 3}],
        })
        ctl = controller(session) if callable(controller) else controller
        battle.add(paladin, 'heroes', controller=ctl, position=[0, 5])
        enemy = session.npc('goblin', {'name': 'Fodder'})
        battle.add(enemy, 'foes', position=[3, 5])
        battle.start()
        paladin.reset_turn(battle)
        enemy.reset_turn(battle)
        return session, battle, paladin, enemy

    def _smite_item(self, attack):
        return next((item for item in attack.result
                     if isinstance(item, dict) and item.get('trigger') == 'divine_smite'), None)

    def test_thrown_javelin_smites_in_2024(self):
        """2024: the Javelin is a Simple Melee weapon with Thrown — a thrown
        javelin hit offers Divine Smite (bonus-action spell)."""
        session, battle, paladin, enemy = self._battle_with(
            '5e-2024', controller=lambda s: AlwaysSmiteController(s))
        attack = AttackAction(session, paladin, 'attack')
        attack.target = enemy
        attack.using = 'javelin'
        attack.thrown = True
        DieRoll.fudge(18)
        battle.execute_action(attack)

        smite = self._smite_item(attack)
        self.assertIsNotNone(smite, 'thrown Javelin hit must offer Divine Smite in 2024')
        self.assertEqual(smite['damage_type'], 'radiant')
        # 2024 smite is a bonus-action spell: it spends the bonus action.
        self.assertEqual(battle.entity_state_for(paladin)['bonus_action'], 0)
        battle.commit(attack)
        self.assertLess(enemy.hp(), enemy.max_hp())

    def test_thrown_javelin_has_no_smite_in_2014(self):
        """2014 keeps the old gate: a thrown hit is not offered Divine Smite."""
        session, battle, paladin, enemy = self._battle_with(
            '5e-2014', controller=lambda s: AlwaysSmiteController(s))
        attack = AttackAction(session, paladin, 'attack')
        attack.target = enemy
        attack.using = 'javelin'
        attack.thrown = True
        DieRoll.fudge(18)
        battle.execute_action(attack)

        self.assertIsNone(self._smite_item(attack),
                          '2014 thrown javelin hit must not offer Divine Smite')
        # The bonus action stays unspent (2014 smite costs no action anyway,
        # but nothing was offered).
        self.assertEqual(battle.entity_state_for(paladin)['bonus_action'], 1)
        battle.commit(attack)

    def test_melee_javelin_smites_in_both_editions(self):
        """A javelin used as a melee weapon smites in either edition."""
        for ruleset in ('5e-2014', '5e-2024'):
            with self.subTest(ruleset=ruleset):
                session, battle, paladin, enemy = self._battle_with(
                    ruleset, controller=lambda s: AlwaysSmiteController(s))
                attack = AttackAction(session, paladin, 'attack')
                attack.target = enemy
                attack.using = 'javelin'
                attack.thrown = False
                DieRoll.fudge(18)
                battle.execute_action(attack)
                self.assertIsNotNone(self._smite_item(attack))
                battle.commit(attack)

    def test_unarmed_strike_smites_in_2024(self):
        """SRD 5.2.1: an Unarmed Strike hit also qualifies in 2024."""
        session, battle, paladin, enemy = self._battle_with(
            '5e-2024', controller=lambda s: AlwaysSmiteController(s))
        attack = AttackAction(session, paladin, 'attack')
        attack.target = enemy
        attack.using = 'unarmed_attack'
        DieRoll.fudge(18)
        battle.execute_action(attack)

        self.assertIsNotNone(self._smite_item(attack),
                             'unarmed strike must offer Divine Smite in 2024')
        battle.commit(attack)

    def test_thrown_handaxe_smites_in_2024(self):
        """Handaxes share the Javelin's Simple-Melee-with-Thrown shape."""
        session, battle, paladin, enemy = self._battle_with(
            '5e-2024', controller=lambda s: AlwaysSmiteController(s))
        paladin.properties.setdefault('inventory', []).append(
            {'type': 'handaxe', 'qty': 2})
        attack = AttackAction(session, paladin, 'attack')
        attack.target = enemy
        attack.using = 'handaxe'
        attack.thrown = True
        DieRoll.fudge(18)
        battle.execute_action(attack)

        self.assertIsNotNone(self._smite_item(attack))
        battle.commit(attack)


if __name__ == '__main__':
    unittest.main()
