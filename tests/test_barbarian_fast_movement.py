"""Barbarian Fast Movement: +10 ft Speed from level 5 while not wearing Heavy armor
(SRD 5.1 p. 9; SRD 5.2.1 p. 29)."""
import json
import shutil

import pytest
import yaml

from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.session import Session


@pytest.fixture(params=['5e-2014', '5e-2024'])
def session(request, tmp_path):
    (tmp_path / 'maps').mkdir()
    shutil.copy('tests/fixtures/maps/empty_map.yml', tmp_path / 'maps' / 'empty_map.yml')
    (tmp_path / 'game.yml').write_text(yaml.safe_dump({'name': 'Fast Movement', 'ruleset': request.param,
                                                       'starting_map': 'maps/empty_map'}))
    (tmp_path / 'index.json').write_text(json.dumps({
        'tile_size': 70, 'title': 't', 'logins': [], 'default_controllers': []}))
    return Session(root_path=str(tmp_path), event_manager=EventManager())


def _barbarian(session, level, equipped):
    return PlayerCharacter(session, {
        'name': 'Brakka', 'entity_uid': 'brakka', 'race': 'human',
        'classes': {'barbarian': level}, 'level': level,
        'max_hp': 50, 'hp': 50, 'hit_die': 'inherit',
        'ability': {'str': 16, 'dex': 14, 'con': 14, 'int': 8, 'wis': 12, 'cha': 10},
        'saving_throw_proficiencies': ['str', 'con'],
        'equipped': list(equipped),
        'inventory': [{'type': item, 'qty': 1} for item in equipped],
        'token': ['B'], 'group': 'a',
    })


@pytest.mark.parametrize('equipped, expected', [
    ([], 40),                          # unarmored
    (['shield'], 40),                  # a Shield is not Heavy armor
    (['leather_armor'], 40),           # Light armor
    (['chain_shirt'], 40),             # Medium armor
    (['chain_mail'], 30),              # Heavy armor: no bonus
])
def test_fast_movement_at_level_5(session, equipped, expected):
    pc = _barbarian(session, 5, equipped)
    assert pc.class_feature('fast_movement')
    assert pc.speed() == expected


def test_no_fast_movement_before_level_5(session):
    pc = _barbarian(session, 4, [])
    assert not pc.class_feature('fast_movement')
    assert pc.speed() == 30


@pytest.mark.parametrize('equipped, expected', [([], 40), (['chain_mail'], 30)])
def test_turn_movement_budget(session, equipped, expected):
    """The bonus reaches the per-turn movement budget, not only speed()."""
    battle_map = Map(session, 'maps/empty_map')
    battle = Battle(session, battle_map)
    pc = _barbarian(session, 5, equipped)
    session.register_entity(pc)
    battle_map.add(pc, 0, 0)
    battle.add(pc, 'a', add_to_initiative=True)
    battle.start()
    pc.reset_turn(battle)
    assert pc.available_movement(battle) == expected
