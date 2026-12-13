"""The Shortbow is a Simple Ranged weapon.

SRD 5.2.1 p. 91 and SRD 5.1 p. 66 list the Shortbow under Simple Ranged
Weapons (the Longbow is Martial). A creature with Simple weapon
proficiency, such as a cleric, is proficient with it.
"""

import json
import shutil

import pytest
import yaml

from natural20.event_manager import EventManager
from natural20.player_character import PlayerCharacter
from natural20.session import Session


def _campaign_2024(tmp_path):
    (tmp_path / 'maps').mkdir()
    shutil.copy('tests/fixtures/maps/empty_map.yml', tmp_path / 'maps' / 'empty_map.yml')
    (tmp_path / 'game.yml').write_text(yaml.safe_dump({
        'name': 'Shortbow', 'ruleset': '5e-2024', 'starting_map': 'maps/empty_map'}))
    (tmp_path / 'index.json').write_text(json.dumps({
        'tile_size': 70, 'title': 't', 'logins': [], 'default_controllers': []}))
    return Session(root_path=str(tmp_path), event_manager=EventManager())


@pytest.mark.parametrize('ruleset', ['2014', '2024', 'fixtures'])
def test_shortbow_is_simple_longbow_martial(tmp_path, ruleset):
    if ruleset == '2014':
        session = Session(root_path='templates', event_manager=EventManager())
    elif ruleset == '2024':
        session = _campaign_2024(tmp_path)
    else:
        session = Session(root_path='tests/fixtures', event_manager=EventManager())
    assert session.load_weapon('shortbow')['proficiency_type'] == ['simple']
    assert session.load_weapon('longbow')['proficiency_type'] == ['martial']


def test_simple_weapon_proficiency_covers_the_shortbow():
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    cleric = PlayerCharacter.load(session, 'dwarf_cleric.yml')
    assert 'simple' in cleric.weapon_proficiencies()
    assert 'martial' not in cleric.weapon_proficiencies()
    assert cleric.proficient_with_weapon('shortbow')
    assert not cleric.proficient_with_weapon('longbow')


def test_elf_weapon_training_still_names_the_shortbow():
    # High Elf Weapon Training lists the shortbow by name; that keeps working.
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    fighter = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    assert 'shortbow' in fighter.weapon_proficiencies()
    assert fighter.proficient_with_weapon('shortbow')
