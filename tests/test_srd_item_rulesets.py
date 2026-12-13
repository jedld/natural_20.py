"""SRD item separation between the 2014 (SRD 5.1) base table and the
5e-2024 (SRD 5.2.1) ruleset overlay.

Base table = SRD 5.1; only 2024 deltas live in
``templates/rulesets/5e-2024/items/`` and merge automatically when a
campaign's ``game.yml`` sets ``ruleset: 5e-2024``.
Cites: SRD 5.1 pp. 65-66 (weapon tables), SRD 5.2.1 pp. 90-91.
"""

from __future__ import annotations

import json
import shutil
import yaml
import pytest

from natural20.event_manager import EventManager
from natural20.session import Session


def _make_campaign(tmp_path, ruleset):
    (tmp_path / 'maps').mkdir()
    shutil.copy('tests/fixtures/maps/empty_map.yml', tmp_path / 'maps' / 'empty_map.yml')
    (tmp_path / 'game.yml').write_text(yaml.safe_dump({
        'name': 'Ruleset Items',
        'ruleset': ruleset,
        'starting_map': 'maps/empty_map',
    }))
    (tmp_path / 'index.json').write_text(json.dumps({
        'tile_size': 70, 'title': 't', 'logins': [], 'default_controllers': []}))
    return Session(root_path=str(tmp_path), event_manager=EventManager())


@pytest.fixture(scope='module')
def session_2014():
    return Session(root_path='templates', event_manager=EventManager())


@pytest.fixture(scope='module')
def session_2024(tmp_path_factory):
    return _make_campaign(tmp_path_factory.mktemp('ruleset2024'), '5e-2024')


# --- SRD 5.1 weapon weights shared by both editions -------------------------

SRD51_WEIGHTS = {
    'club': 2, 'dagger': 1, 'greatclub': 10, 'handaxe': 2, 'javelin': 2,
    'light_hammer': 2, 'mace': 4, 'quarterstaff': 4, 'sickle': 2, 'spear': 3,
    'dart': 0.25, 'light_crossbow': 5, 'shortbow': 2,
    'battleaxe': 4, 'flail': 2, 'glaive': 6, 'greataxe': 7, 'greatsword': 6,
    'halberd': 6, 'lance': 6, 'longsword': 3, 'maul': 10, 'morningstar': 4,
    'pike': 18, 'rapier': 2, 'scimitar': 3, 'shortsword': 2, 'trident': 4,
    'war_pick': 2, 'warhammer': 2, 'whip': 3, 'blowgun': 1, 'hand_crossbow': 3,
    'heavy_crossbow': 18, 'longbow': 2,
}


@pytest.mark.parametrize('ruleset', ['2014', '2024'])
def test_srd_51_weapon_weights(request, tmp_path_factory, ruleset):
    """Weights follow SRD 5.1 except where SRD 5.2.1 changes them."""
    session = (request.getfixturevalue('session_2014') if ruleset == '2014'
               else request.getfixturevalue('session_2024'))
    overridden = {'warhammer'} if ruleset == '2024' else set()
    for key, weight in SRD51_WEIGHTS.items():
        if key in overridden:
            continue
        definition = session.load_thing(key)
        assert definition.get('weight') == weight, (
            f"{key}: expected SRD 5.1 weight {weight} lb., got {definition.get('weight')!r}")


# --- 2014 base specifics -----------------------------------------------------

def test_morningstar_has_no_versatile_in_2014(session_2014):
    # SRD 5.1 p. 65: Morningstar 1d8 piercing, no properties.
    morningstar = session_2014.load_thing('morningstar')
    assert 'versatile' not in (morningstar.get('properties') or [])
    assert morningstar.get('damage_2') is None


def test_trident_2014(session_2014):
    # SRD 5.1 p. 66: Trident (Martial) 1d6 piercing, thrown (range 20/60),
    # versatile (1d8), 4 lb.
    trident = session_2014.load_thing('trident')
    assert trident.get('damage') == '1d6'
    assert trident.get('damage_2') == '1d8'
    assert set(trident.get('properties') or []) == {'thrown', 'versatile'}
    assert trident.get('proficiency_type') == ['martial']
    assert trident.get('weight') == 4


def test_2014_has_no_firearms_or_masteries(session_2014):
    for key in ('musket', 'pistol', 'bullets'):
        with pytest.raises(AssertionError):
            session_2014.load_thing(key)
    assert (session_2014.load_thing('dagger') or {}).get('weapon_mastery') is None


# --- 5e-2024 (SRD 5.2.1) overlay deltas --------------------------------------

def test_warhammer_weight_2024(session_2024, session_2014):
    # SRD 5.2.1 p. 91: Warhammer 5 lb. (SRD 5.1 p. 66: 2 lb.).
    warhammer = session_2024.load_thing('warhammer')
    assert warhammer.get('weight') == 5
    # ...and it stays 2 lb. under the 2014 ruleset.
    assert session_2014.load_thing('warhammer').get('weight') == 2


def test_lance_2024(session_2024):
    # SRD 5.2.1 p. 91: Lance 1d10, Heavy, Reach, Two-Handed (unless mounted).
    lance = session_2024.load_thing('lance')
    assert lance.get('damage') == '1d10'
    assert set(lance.get('properties') or []) >= {'heavy', 'reach', 'two_handed'}
    assert lance.get('weapon_mastery') == ['topple']


def test_trident_2024(session_2024):
    # SRD 5.2.1 p. 91: Trident 1d8, Versatile (1d10).
    trident = session_2024.load_thing('trident')
    assert trident.get('damage') == '1d8'
    assert trident.get('damage_2') == '1d10'
    assert 'versatile' in (trident.get('properties') or [])
    assert 'thrown' in (trident.get('properties') or [])  # full list kept
    assert trident.get('weight') == 4  # weight unchanged by 2024


def test_war_pick_2024(session_2024):
    # SRD 5.2.1 p. 91: War Pick gains Versatile (1d10).
    war_pick = session_2024.load_thing('war_pick')
    assert war_pick.get('damage_2') == '1d10'
    assert 'versatile' in (war_pick.get('properties') or [])


def test_firearms_2024_only(session_2024):
    # SRD 5.2.1 p. 91: Musket and Pistol; bullets from Adventuring Gear.
    musket = session_2024.load_thing('musket')
    assert musket.get('damage') == '1d12'
    assert musket.get('range') == 40 and musket.get('range_max') == 120
    assert musket.get('ammo') == 'bullets'
    assert musket.get('weapon_mastery') == ['slow']

    pistol = session_2024.load_thing('pistol')
    assert pistol.get('damage') == '1d10'
    assert pistol.get('range') == 30 and pistol.get('range_max') == 90

    bullets = session_2024.load_thing('bullets')
    assert bullets.get('type') == 'ammunition'


# --- Values both editions share (SRD 5.1 pp. 65-66, SRD 5.2.1 p. 91) --------

SRD_COSTS_GP = {
    'spear': 1, 'dart': 0.05, 'shortsword': 10, 'warhammer': 15,
    'blowgun': 10, 'heavy_crossbow': 50,
}


@pytest.mark.parametrize('ruleset', ['2014', '2024'])
def test_shared_weapon_table_values(request, ruleset):
    from natural20.utils.merchant import parse_item_cost
    session = request.getfixturevalue(f'session_{ruleset}')
    for key, gp in SRD_COSTS_GP.items():
        assert parse_item_cost(session.load_thing(key).get('cost')) == pytest.approx(gp), key
    # Trident and Blowgun are Martial weapons.
    for key in ('trident', 'blowgun'):
        assert session.load_thing(key).get('proficiency_type') == ['martial'], key
    # Halberd: Heavy, Reach, Two-Handed.
    assert set(session.load_thing('halberd').get('properties') or []) == {'heavy', 'reach', 'two_handed'}
    assert session.load_thing('shortsword').get('name') == 'Shortsword'


def test_fixture_weapon_table_values():
    """tests/fixtures/items/weapons.yml carries the same SRD values."""
    from natural20.utils.merchant import parse_item_cost
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    for key, gp in SRD_COSTS_GP.items():
        assert parse_item_cost(session.load_thing(key).get('cost')) == pytest.approx(gp), key
    weights = {'dagger': 1, 'handaxe': 2, 'spear': 3, 'light_crossbow': 5, 'shortsword': 2}
    for key, weight in weights.items():
        assert session.load_thing(key).get('weight') == weight, key
    trident = session.load_thing('trident')
    assert trident.get('proficiency_type') == ['martial']
    assert trident.get('damage_2') == '1d8'
    assert session.load_thing('shortsword').get('name') == 'Shortsword'


def test_simple_weapon_proficiency_excludes_trident_and_blowgun():
    from natural20.player_character import PlayerCharacter
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    cleric = PlayerCharacter.load(session, 'dwarf_cleric.yml')  # Simple weapons only
    assert cleric.proficient_with_weapon('spear')
    assert not cleric.proficient_with_weapon('trident')
    assert not cleric.proficient_with_weapon('blowgun')


def test_shortsword_proficiency_by_name():
    # Rogues and bards list the shortsword by name; the entry was named
    # "Scimitar", so the name lookup missed it.
    from natural20.player_character import PlayerCharacter
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    rogue = PlayerCharacter.load(session, 'elf_rogue.yml')
    profs = rogue.weapon_proficiencies()
    assert 'shortsword' in profs and 'martial' not in profs
    assert rogue.proficient_with_weapon('shortsword')
