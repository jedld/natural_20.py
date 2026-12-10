"""Longbow and Shortbow are Two-Handed.

SRD 5.2.1 p. 91 (Weapons table): Shortbow "Ammunition (Range 80/320;
Arrow), Two-Handed"; Longbow "Ammunition (Range 150/600; Arrow), Heavy,
Two-Handed". SRD 5.1 p. 66 lists both as two-handed too. SRD 5.2.1 p. 90:
"A Two-Handed weapon requires two hands when you attack with it."

Great Weapon Fighting stays a melee benefit (SRD 5.1 p. 31, SRD 5.2.1
p. 88: "an attack you make with a melee weapon"), so a fighter with the
style gets no reroll on a bow. The reroll itself used to crash (the new
die's ``result`` method went into ``damage.rolls``, and the Versatile
branch compared the ``used_hand_slots`` method with a number).
"""

import json
import random
import shutil
from unittest import mock

import pytest
import yaml

import natural20.die_roll as die_roll_module
from natural20.actions.attack_action import AttackAction
from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.session import Session

BOWS = ('longbow', 'shortbow')


def _campaign_2024(tmp_path):
    (tmp_path / 'maps').mkdir()
    shutil.copy('tests/fixtures/maps/empty_map.yml', tmp_path / 'maps' / 'empty_map.yml')
    (tmp_path / 'game.yml').write_text(yaml.safe_dump({
        'name': 'Bows', 'ruleset': '5e-2024', 'starting_map': 'maps/empty_map'}))
    (tmp_path / 'index.json').write_text(json.dumps({
        'tile_size': 70, 'title': 't', 'logins': [], 'default_controllers': []}))
    return Session(root_path=str(tmp_path), event_manager=EventManager())


@pytest.mark.parametrize('ruleset', ['2014', '2024', 'fixtures'])
def test_bows_are_two_handed(tmp_path, ruleset):
    if ruleset == '2014':
        session = Session(root_path='templates', event_manager=EventManager())
    elif ruleset == '2024':
        session = _campaign_2024(tmp_path)
    else:
        session = Session(root_path='tests/fixtures', event_manager=EventManager())
    for bow in BOWS:
        properties = session.load_weapon(bow).get('properties') or []
        assert 'two_handed' in properties, f"{bow} ({ruleset}): {properties}"
        assert 'ammunition' in properties


def _fighter(session, **override):
    return PlayerCharacter.load(session, 'high_elf_fighter.yml', override)


@pytest.mark.parametrize('bow', BOWS)
def test_bow_needs_both_hands(bow):
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    fighter = _fighter(session)
    fighter.unequip_all()
    assert fighter.check_equip(bow) == 'ok'
    fighter.equip('scimitar', ignore_inventory=True)
    assert fighter.check_equip(bow) == 'hands_full'

    fighter.unequip_all()
    fighter.equip(bow, ignore_inventory=True)
    assert fighter.used_hand_slots() == 2.0
    assert fighter.check_equip('scimitar') == 'hands_full'


def test_longbow_scimitar_shortsword_count_three_hands():
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    fighter = _fighter(session)
    fighter.unequip_all()
    for item in ('longbow', 'scimitar', 'shortsword'):
        fighter.equip(item, ignore_inventory=True)
    # Two hands for the bow, half a hand for each Light blade.
    assert fighter.used_hand_slots() == 3.0


class _StickyFudge(dict):
    def pop(self, key, *default):
        if key in self:
            return self[key]
        return default[0] if default else None


def _gwf_rerolls(weapon, die_sides, ammo=None):
    random.seed(11)
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    battle_map = Map(session, 'battle_sim')
    battle = Battle(session, battle_map)
    inventory = [{'type': ammo, 'qty': 20}] if ammo else []
    fighter = _fighter(session, equipped=[weapon], inventory=inventory)
    ogre = session.npc('ogre')
    battle.add(fighter, 'a', position='spawn_point_1', token='G')
    battle.add(ogre, 'b', position='spawn_point_2', token='g')
    battle.start()
    battle_map.move_to(fighter, 0, 0, battle)
    battle_map.move_to(ogre, 1, 0, battle)
    fighter.reset_turn(battle)

    action = AttackAction(session, fighter, 'attack')
    action.using = weapon
    action.target = ogre
    original = fighter.class_feature
    saved = die_roll_module.FUDGE_HASH
    die_roll_module.FUDGE_HASH = _StickyFudge({20: 19, die_sides: 1})
    try:
        with mock.patch.object(fighter, 'class_feature',
                               side_effect=lambda f: f == 'great_weapon_fighting' or original(f)):
            battle.action(action)
            battle.commit(action)
    finally:
        die_roll_module.FUDGE_HASH = saved
    assert any(item.get('type') == 'damage' for item in action.result)
    return [e for e in session.event_log if e.get('event') == 'great_weapon_fighting_roll']


def test_great_weapon_fighting_skips_bows():
    assert _gwf_rerolls('longbow', 8, ammo='arrows') == []


def test_great_weapon_fighting_still_rerolls_a_greatsword():
    assert len(_gwf_rerolls('greatsword', 6)) == 2


def test_great_weapon_fighting_two_handed_versatile_longsword():
    # Versatile weapon held in both hands: the 1d10 die is rerolled.
    assert len(_gwf_rerolls('longsword', 10)) == 1
