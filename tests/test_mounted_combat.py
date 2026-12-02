from natural20.map import Map
from natural20 import undo
from natural20.battle import Battle
from natural20.actions.mount_action import MountAction, DismountAction, MountCommandAction
from natural20.actions.dash import DashAction
from natural20.actions.attack_action import AttackAction
from natural20.actions.move_action import MoveAction
from natural20.actions.prone_action import ProneAction
from natural20.actions.shove_action import ShoveAction
from natural20.action import AsyncReactionHandler
from natural20.npc import Npc
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.ruleset.factory import get_ruleset
from natural20.web.json_renderer import JsonRenderer
from natural20.web.map_state import build_map_state
from natural20.web.web_controller import WebController
from natural20.utils.serialization import Serialization
from natural20.weapons import compute_advantages_and_disadvantages
from natural20.utils.mounted_combat import mount, dismount
import pytest
from types import SimpleNamespace


def test_mount_and_dismount_preserve_both_creatures_on_map():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test',
        'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')

    mount(battle_map, rider, horse)

    assert tuple(battle_map.position_of(rider)) == tuple(battle_map.position_of(horse))
    assert set(battle_map.entities_at(2, 1)) == {rider, horse}

    dismount(battle_map, rider, (1, 1))

    assert battle_map.entity_at(1, 1) is rider
    assert battle_map.entity_at(2, 1) is horse


def test_mount_moves_rider_without_overwriting_mount():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test',
        'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    mount(battle_map, rider, horse)

    assert battle_map.move_to(horse, 4, 1)
    assert tuple(battle_map.position_of(rider)) == (4, 1)
    assert set(battle_map.entities_at(4, 1)) == {horse, rider}
    assert battle_map.move_to(rider, 6, 1)
    assert battle_map.entity_at(4, 1) is horse
    assert battle_map.entity_at(6, 1) is rider
    assert not rider.properties.get('mount_uid')
    assert not horse.properties.get('rider_uid')


def test_rider_move_action_does_not_bypass_dismount_cost():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    mount(battle_map, rider, horse)
    action = MoveAction(session, rider, 'move', {'move_path': [[2, 1], [1, 1]]})

    action.resolve(session, battle_map)

    assert not action.result
    assert rider.properties['mount_uid'] == horse.entity_uid


def test_mount_requires_adjacent_larger_creature():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test',
        'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 0, 0, 'a')
    battle_map.add(horse, 5, 0, 'a')

    with pytest.raises(ValueError):
        mount(battle_map, rider, horse)
    with pytest.raises(ValueError):
        mount(battle_map, rider, rider)


def test_mounted_map_dict_round_trip():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test',
        'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    mount(battle_map, rider, horse)

    restored = Map.from_dict(battle_map.to_dict())

    assert tuple(restored.position_of(rider)) == tuple(restored.position_of(horse))
    assert set(restored.entities_at(2, 1)) == {horse, rider}


def test_mounting_and_dismounting_spend_half_speed():
    session = Session(root_path='tests/fixtures')
    session.ruleset = get_ruleset('2024')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test',
        'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle = Battle(session, battle_map)
    battle.add(rider, 'a')
    battle.entity_state_for(rider)['movement'] = rider.speed() - 1

    mount(battle_map, rider, horse, battle)
    assert rider.available_movement(battle) == rider.speed() - 1 - rider.speed() // 2
    with pytest.raises(ValueError):
        dismount(battle_map, rider, (1, 1), battle)
    assert rider.properties['mount_uid'] == horse.entity_uid
    battle.entity_state_for(rider)['movement'] = rider.speed() // 2
    dismount(battle_map, rider, (1, 1), battle)
    assert rider.available_movement(battle) == 0


def test_2014_limits_mounting_or_dismounting_once_per_turn():
    session = Session(root_path='tests/fixtures')
    session.ruleset = get_ruleset('2014')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test',
        'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle = Battle(session, battle_map)
    battle.add(rider, 'a')
    battle.entity_state_for(rider)['movement'] = rider.speed()

    mount(battle_map, rider, horse, battle)
    with pytest.raises(ValueError, match='Already mounted or dismounted'):
        dismount(battle_map, rider, (1, 1), battle)
    battle.turn_seq += 1
    dismount(battle_map, rider, (1, 1), battle)


def test_mount_requires_suitability_and_willingness():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test',
        'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    horse.properties['mount_willing'] = False
    with pytest.raises(ValueError, match='willing'):
        mount(battle_map, rider, horse)
    horse.properties['mount_willing'] = True
    horse.properties['mountable'] = False
    with pytest.raises(ValueError, match='suitable'):
        mount(battle_map, rider, horse)


def test_controlled_mount_requires_training_and_can_be_independent():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    horse.properties['mount_trained'] = False
    with pytest.raises(ValueError, match='trained'):
        mount(battle_map, rider, horse, controlled=True)
    mount(battle_map, rider, horse, controlled=False)
    assert rider.properties['mount_controlled'] is False
    dismount(battle_map, rider, (1, 1))
    assert 'mount_controlled' not in rider.properties


@pytest.mark.parametrize('removed', ['rider', 'horse'])
def test_removing_mounted_creature_clears_links_and_preserves_survivor(removed):
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test',
        'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    mount(battle_map, rider, horse)

    battle_map.remove(rider if removed == 'rider' else horse)

    survivor = horse if removed == 'rider' else rider
    assert battle_map.entity_at(2, 1) is survivor
    assert not rider.properties.get('mount_uid')
    assert not horse.properties.get('rider_uid')
    assert 'mount_controlled' not in rider.properties


@pytest.mark.parametrize('roll,falls', [(9, True), (10, False)])
def test_forced_mount_movement_calls_rider_save(monkeypatch, roll, falls):
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test',
        'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    mount(battle_map, rider, horse)
    saves = []

    def save(ability, battle, opts):
        saves.append((ability, opts['dc']))
        return SimpleNamespace(result=lambda: roll)

    monkeypatch.setattr(rider, 'save_throw', save)
    assert battle_map.forced_move_to(horse, 4, 1)
    assert saves == [('dexterity', 10)]
    assert rider.prone() is falls
    assert bool(rider.properties.get('mount_uid')) is not falls
    assert tuple(battle_map.position_of(rider)) != (4, 1) if falls else tuple(battle_map.position_of(rider)) == (4, 1)


def test_falling_rider_does_not_land_in_mount_destination(monkeypatch):
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test',
        'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    mount(battle_map, rider, horse)
    monkeypatch.setattr(rider, 'save_throw', lambda *args: SimpleNamespace(result=lambda: 1))

    assert battle_map.forced_move_to(horse, 1, 0)
    rider_position = battle_map.position_of(rider)
    assert battle_map.entity_at(*rider_position) is rider
    assert battle_map.entity_at(1, 0) is horse


def test_mount_actions_resolve_and_apply():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')

    action = MountAction(session, rider).build_map()['next']('controlled')['next'](horse)
    action.resolve(session, battle_map)
    MountAction.apply(None, action.result[0], session)
    assert rider.properties['mount_uid'] == horse.entity_uid

    action = DismountAction(session, rider).build_map()['next']([1, 1])
    action.resolve(session, battle_map)
    DismountAction.apply(None, action.result[0], session)
    assert not rider.properties.get('mount_uid')


def test_render_exports_mount_and_rider_separately():
    session = Session(root_path='tests/fixtures')
    session.render_for_text = False
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    mount(battle_map, rider, horse)

    tiles = JsonRenderer(battle_map).render()
    payload = build_map_state(battle_map, tiles)
    entities = {entity['uid']: entity for entity in payload['entities']}
    assert horse.entity_uid in entities
    assert rider.entity_uid in entities
    assert entities[rider.entity_uid]['mount_uid'] == horse.entity_uid
    assert entities[rider.entity_uid]['mount_size'] == 2


def test_mounted_creatures_survive_full_save_and_load():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    mount(battle_map, rider, horse)
    battle = Battle(session, battle_map)
    battle.add(rider, 'a')
    battle.add(horse, 'a')

    serializer = Serialization()
    restored_session, _, maps = serializer.deserialize(serializer.serialize(session, battle, [battle_map]))
    restored_rider = restored_session.entity_by_uid(rider.entity_uid)
    restored_horse = restored_session.entity_by_uid(horse.entity_uid)
    assert restored_rider.properties['mount_uid'] == horse.entity_uid
    assert restored_horse.properties['rider_uid'] == rider.entity_uid
    assert set(maps[0].entities_at(2, 1)) == {restored_rider, restored_horse}


def test_undo_mount_restores_tokens_and_movement():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle = Battle(session, battle_map)
    battle.add(rider, 'a')
    battle.add(horse, 'a')
    rider.reset_turn(battle)
    undo.get_journal().clear()
    action = MountAction(session, rider).build_map()['next']('controlled')['next'](horse)

    battle.action(action)
    battle.commit(action)
    assert rider.properties['mount_uid'] == horse.entity_uid
    assert undo.get_journal().undo_last()['status'] == 'ok'
    assert not rider.properties.get('mount_uid')
    assert not horse.properties.get('rider_uid')
    assert battle_map.entity_at(1, 1) is rider
    assert battle_map.entity_at(2, 1) is horse
    assert rider.available_movement(battle) == rider.speed()


def test_controlled_mount_acts_on_riders_turn_without_second_turn():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    enemy = Npc(session, 'goblin')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle_map.add(enemy, 7, 1, 'b')
    battle = Battle(session, battle_map)
    for creature, group in [(rider, 'a'), (horse, 'a'), (enemy, 'b')]:
        battle.add(creature, group)
    battle.start(combat_order=[rider, horse, enemy])
    battle.start_turn()
    rider.reset_turn(battle)

    mount(battle_map, rider, horse, battle, controlled=True)
    assert battle.entity_state_for(horse)['movement'] == horse.speed()
    assert battle.entity_state_for(horse)['action'] == 1
    battle.next_turn()
    assert battle.current_turn() is horse
    assert battle.skip_dead_turns() is enemy


def test_controlled_mount_only_gets_allowed_actions():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    enemy = Npc(session, 'goblin')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle_map.add(enemy, 7, 1, 'b')
    battle = Battle(session, battle_map)
    for creature, group in [(rider, 'a'), (horse, 'a'), (enemy, 'b')]:
        battle.add(creature, group)
    battle.start(combat_order=[rider, horse, enemy])
    battle.start_turn()
    rider.reset_turn(battle)
    mount(battle_map, rider, horse, battle, controlled=True)

    actions = horse.available_actions(session, battle, map=battle_map, auto_target=False)
    assert {action.action_type for action in actions} == {'move', 'dash', 'disengage', 'dodge'}
    with pytest.raises(ValueError, match='controlled mount'):
        battle.action(AttackAction(session, horse, 'attack'))
    dash = DashAction(session, horse, 'dash')
    battle.action(dash)
    battle.commit(dash)
    assert horse.available_movement(battle) == horse.speed() * 2
    with pytest.raises(ValueError, match='cannot use'):
        battle.action(DashAction(session, horse, 'dash'))


def test_mount_before_battle_synchronizes_initiative():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    enemy = Npc(session, 'goblin')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle_map.add(enemy, 7, 1, 'b')
    mount(battle_map, rider, horse)
    battle = Battle(session, battle_map)
    for creature, group in [(rider, 'a'), (horse, 'a'), (enemy, 'b')]:
        battle.add(creature, group)

    battle.start(combat_order=[rider, enemy, horse])
    assert battle.combat_order == [rider, horse, enemy]
    battle.start_turn()
    rider.reset_turn(battle)
    assert horse.available_movement(battle) == horse.speed()


def test_rider_commands_mount_without_spending_rider_action():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    enemy = Npc(session, 'goblin')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle_map.add(enemy, 7, 1, 'b')
    battle = Battle(session, battle_map)
    for creature, group in [(rider, 'a'), (horse, 'a'), (enemy, 'b')]:
        battle.add(creature, group)
    battle.start(combat_order=[rider, horse, enemy])
    battle.start_turn()
    rider.reset_turn(battle)
    mount(battle_map, rider, horse, battle)

    action = MountCommandAction(session, rider).build_map()['next']('dash')
    battle.action(action)
    battle.commit(action)
    assert horse.available_movement(battle) == horse.speed() * 2
    assert horse.total_actions(battle) == 0
    assert rider.total_actions(battle) == 1
    assert not MountCommandAction.can(rider, battle)


@pytest.mark.parametrize('edition,include_rider', [('2014', True), ('2024', False)])
def test_mount_opportunity_attack_target_choices(edition, include_rider):
    session = Session(root_path='tests/fixtures')
    session.ruleset = get_ruleset(edition)
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    enemy = Npc(session, 'goblin')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle_map.add(enemy, 4, 1, 'b')
    battle = Battle(session, battle_map)
    for creature, group in [(rider, 'a'), (horse, 'a'), (enemy, 'b')]:
        battle.add(creature, group)
    mount(battle_map, rider, horse)
    WebController(session, 'dm').register_handlers_on(enemy)

    reaction = battle.trigger_opportunity_attack(enemy, horse, 2, 1)
    _, _, choices = next(reaction)
    targets = {choice.target for choice in choices}
    assert horse in targets
    assert (rider in targets) is include_rider


def test_mount_movement_dispatches_zone_steps_for_both_creatures(monkeypatch):
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    enemy = Npc(session, 'goblin')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle_map.add(enemy, 7, 1, 'b')
    battle = Battle(session, battle_map)
    for creature, group in [(rider, 'a'), (horse, 'a'), (enemy, 'b')]:
        battle.add(creature, group)
    battle.start(combat_order=[rider, horse, enemy])
    battle.start_turn()
    rider.reset_turn(battle)
    mount(battle_map, rider, horse, battle)
    steps = []
    monkeypatch.setattr(battle, 'trigger_movement_step',
                        lambda entity, previous, step: steps.append((entity, tuple(step))))
    action = MoveAction(session, horse, 'move', {'move_path': [[2, 1], [3, 1], [4, 1]]})

    battle.action(action)
    battle.commit(action)

    assert [step for entity, step in steps if entity is horse] == [step for entity, step in steps if entity is rider]
    assert steps


@pytest.mark.parametrize('which,roll,falls', [('rider', 9, True), ('rider', 10, False),
                                                ('horse', 9, True), ('horse', 10, False)])
def test_2024_prone_save_for_mounted_pair(monkeypatch, which, roll, falls):
    session = Session(root_path='tests/fixtures')
    session.ruleset = get_ruleset('2024')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle = Battle(session, battle_map)
    battle.add(rider, 'a')
    battle.add(horse, 'a')
    mount(battle_map, rider, horse)
    monkeypatch.setattr(rider, 'save_throw', lambda *args: SimpleNamespace(result=lambda: roll))

    (rider if which == 'rider' else horse).do_prone(battle=battle)

    assert bool(rider.properties.get('mount_uid')) is not falls
    if falls:
        assert rider.prone()
        assert battle_map.entity_at(*battle_map.position_of(rider)) is rider


def test_voluntarily_going_prone_does_not_trigger_falling_save(monkeypatch):
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    mount(battle_map, rider, horse)
    monkeypatch.setattr(rider, 'save_throw', lambda *args: pytest.fail('unexpected save'))

    ProneAction.apply(None, {'type': 'prone', 'source': rider}, session)

    assert rider.prone()
    assert rider.properties['mount_uid'] == horse.entity_uid


@pytest.mark.parametrize('use_reaction', [True, False])
def test_2014_rider_can_react_to_prone_mount(use_reaction):
    session = Session(root_path='tests/fixtures')
    session.ruleset = get_ruleset('2014')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    enemy = Npc(session, 'goblin')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle_map.add(enemy, 4, 1, 'b')
    battle = Battle(session, battle_map)
    battle.add(rider, 'a', controller=WebController(session, 'alice'))
    battle.add(horse, 'a')
    battle.add(enemy, 'b')
    battle.start(combat_order=[rider, horse, enemy])
    mount(battle_map, rider, horse)
    shove = ShoveAction(session, enemy, 'shove')
    shove.result = [{'type': 'shove', 'source': enemy, 'target': horse,
                     'success': True, 'knock_prone': True, 'source_roll': None,
                     'target_roll': None, 'save_dc': None, 'map': battle_map}]

    with pytest.raises(AsyncReactionHandler) as pending:
        battle.commit(shove)
    handler = pending.value
    _, reacting, choices = next(handler.resolve())
    assert reacting is rider
    handler.send(choices[0] if use_reaction else None)
    battle.action(handler.action)
    battle.commit(handler.action)

    assert not rider.properties.get('mount_uid')
    assert rider.prone() is not use_reaction
    assert rider.has_reaction(battle) is not use_reaction


@pytest.mark.parametrize('edition,close_penalty', [('2014', True), ('2024', False)])
def test_lance_hands_and_close_range_rule(edition, close_penalty):
    session = Session(root_path='tests/fixtures')
    session.ruleset = get_ruleset(edition)
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    enemy = Npc(session, 'goblin')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle_map.add(enemy, 4, 1, 'b')
    battle = Battle(session, battle_map)
    for creature, group in [(rider, 'a'), (horse, 'a'), (enemy, 'b')]:
        battle.add(creature, group)
    lance = session.load_weapon('lance')
    item = rider._to_item('lance', lance)
    assert rider.hand_slots_required(item) == 2
    mount(battle_map, rider, horse)
    assert rider.hand_slots_required(item) == 1
    _, disadvantages = compute_advantages_and_disadvantages(session, rider, enemy, lance, battle=battle)
    assert ('weapon_too_close' in disadvantages) is close_penalty


def test_falling_from_flying_mount_uses_its_altitude(monkeypatch):
    from natural20.utils.mounted_combat import fall_off
    from natural20.utils import elevation_falls

    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    mount(battle_map, rider, horse)
    horse.altitude_ft = 30
    falls = []
    monkeypatch.setattr(elevation_falls, 'apply_fall', lambda creature, feet, **kwargs: falls.append((creature, feet)))

    assert fall_off(battle_map, rider, horse)
    assert falls == [(rider, 30)]


def test_mounting_is_not_allowed_on_another_creatures_turn():
    session = Session(root_path='tests/fixtures')
    battle_map = Map(session, None, name='mount_test', properties={
        'name': 'mount_test', 'map': {'base': ['..........'] * 6},
    })
    rider = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    horse = Npc(session, 'riding_horse')
    enemy = Npc(session, 'goblin')
    battle_map.add(rider, 1, 1, 'a')
    battle_map.add(horse, 2, 1, 'a')
    battle_map.add(enemy, 7, 1, 'b')
    battle = Battle(session, battle_map)
    for creature, group in [(rider, 'a'), (horse, 'a'), (enemy, 'b')]:
        battle.add(creature, group)
    battle.start(combat_order=[enemy, rider, horse])
    battle.entity_state_for(rider)['movement'] = rider.speed()

    with pytest.raises(ValueError, match='only allowed on your turn'):
        mount(battle_map, rider, horse, battle)