"""Power-up scrolls (``PowerUpScrollItem``, dnd_pvp arena caches) and random
chest loot (``random_inventory:``): each of the four scrolls' mechanics is
exercised end-to-end, plus the +4 weapons and the chests that carry them."""
import json
import random
import shutil
import tempfile
from pathlib import Path

import pytest
import yaml

from natural20.actions.attack_action import AttackAction
from natural20.actions.use_item_action import UseItemAction
from natural20.battle import Battle
from natural20.die_roll import DieRoll
from natural20.event_manager import EventManager
from natural20.item_library.chest import Chest
from natural20.map import Map
from natural20.npc import Npc
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.effects.weapon_hit_rider_effect import weapon_hit_riders
from natural20.utils.action_builder import autobuild
from natural20.utils.fear import active_fear_sources, apply_fear
from natural20.utils.monster_traits import active_charmers, apply_charm
from natural20.utils.random_inventory import roll_random_inventory

DND_PVP_ITEMS = Path('user_levels/dnd_pvp/items')

SCROLLS = ['forge_of_phandelver', 'altar_of_avernus', 'echo_of_ythryn',
           'heart_of_the_dragon_queen']
WEAPONS_PLUS4 = ['longsword_plus_four', 'battleaxe_plus_four', 'greataxe_plus_four',
                 'longbow_plus_four', 'mace_plus_four', 'dagger_plus_four']


def _campaign(tmp_path):
    """Fixture campaign carrying the dnd_pvp scroll/+4 weapon YAML and a
    chest-legend map (mirrors user_levels/dnd_pvp/maps/start.yml)."""
    (tmp_path / 'maps').mkdir()
    (tmp_path / 'items').mkdir()
    shutil.copy('tests/fixtures/maps/empty_map.yml', tmp_path / 'maps' / 'empty_map.yml')
    for name in ('equipment.yml', 'magic_items.yml'):
        shutil.copy(DND_PVP_ITEMS / name, tmp_path / 'items' / name)
    (tmp_path / 'maps' / 'arena.yml').write_text(yaml.safe_dump({
        'name': 'arena',
        'map': {'illumination': 1.0,
                'base': ['..C.........', '....C.......',
                         '............', '............'],
                'meta': ['.' * 12 for _ in range(4)]},
        'legend': {
            'C': {
                'name': 'Arena Cache', 'type': 'chest',
                'state': 'closed', 'lockable': False,
                'random_inventory': [
                    {'pick': 1, 'from': SCROLLS},
                    {'pick': 1, 'from': WEAPONS_PLUS4},
                ],
            },
        },
    }))
    (tmp_path / 'game.yml').write_text(yaml.safe_dump({
        'name': 'Power-Up Scroll Fixture', 'ruleset': '5e-2014',
        'starting_map': 'maps/empty_map',
        'groups': {'a': {'enemies': ['b']}, 'b': {'enemies': ['a']}},
    }))
    (tmp_path / 'index.json').write_text(json.dumps({
        'tile_size': 70, 'title': 't', 'logins': [], 'default_controllers': [],
    }))
    return Session(root_path=str(tmp_path), event_manager=EventManager())


def _pc(name, uid, **extra):
    props = {
        'name': name, 'entity_uid': uid, 'race': 'human',
        'classes': {'ranger': 3}, 'level': 3,
        'max_hp': 30, 'hp': 30, 'hit_die': 'inherit',
        'ability': {'str': 16, 'dex': 14, 'con': 14, 'int': 10, 'wis': 12, 'cha': 10},
        'equipped': ['longsword'],
        'inventory': [{'type': 'longsword', 'qty': 1}],
        'token': [name[0]], 'group': 'a',
    }
    props.update(extra)
    return props


def _give(entity, item):
    entity.add_item(item, 1)


def _use(session, battle, battle_map, user, item, target, choice=None):
    """Use a consumable item on ``target`` through the UseItemAction pipeline."""
    action = UseItemAction.build_self_use(session, user, item, target=target)
    if choice is not None:
        action.power_up_choice = choice
    action.resolve(session, battle_map, {'battle': battle})
    battle.commit(action)
    return action


@pytest.fixture
def setup(tmp_path):
    random.seed(11)
    session = _campaign(tmp_path)
    battle_map = Map(session, 'maps/empty_map')
    battle = Battle(session, battle_map)
    pc = PlayerCharacter(session, _pc('Ranger', 'ranger1'))
    ally = PlayerCharacter(session, _pc('Ally', 'ally1'))
    goblin = Npc(session, 'goblin', {'name': 'g1'})
    for entity in (pc, ally, goblin):
        session.register_entity(entity)
    battle_map.add(pc, 1, 1, 'a')
    battle_map.add(ally, 2, 1, 'a')
    battle_map.add(goblin, 3, 1, 'b')
    for entity, group in ((pc, 'a'), (ally, 'a'), (goblin, 'b')):
        battle.add(entity, group, add_to_initiative=True)
    battle.start(combat_order=[pc, ally, goblin])
    pc.reset_turn(battle)
    ally.reset_turn(battle)
    yield session, battle, battle_map, pc, ally, goblin
    DieRoll.unfudge(20)
    DieRoll.unfudge(6)


def test_scroll_and_weapon_items_load(tmp_path):
    session = _campaign(tmp_path)
    for key in SCROLLS:
        item = session.load_equipment(key)
        assert item and item.get('item_class') == 'PowerUpScrollItem'
        assert item.get('usable') and item.get('consumable')
    for key in WEAPONS_PLUS4:
        weapon = session.load_weapon(key) or session.load_equipment(key)
        assert weapon and weapon.get('magic_bonus') == 4
        assert weapon.get('magical')


# ---------------------------------------------------------------------------
# Forge of Phandelver — once-per-turn +1d6 force on weapon hits, 1 minute
# ---------------------------------------------------------------------------

def test_forge_scroll_weapon_rider(setup):
    session, battle, battle_map, pc, ally, goblin = setup
    _give(pc, 'forge_of_phandelver')
    _use(session, battle, battle_map, pc, 'forge_of_phandelver', ally)
    assert ally.has_effect('weapon_hit_rider')
    assert pc.item_count('forge_of_phandelver') == 0

    hp_before = goblin.hp()
    DieRoll.fudge(15)     # attack roll: hits, not a crit
    DieRoll.fudge(4, 6)   # rider: 1d6 force = 4
    actions = autobuild(session, AttackAction, ally, battle, battle_map)
    attack = next(a for a in actions if a.target is goblin)
    battle.action(attack)
    battle.commit(attack)
    riders = [item for item in attack.result
              if item.get('type') == 'additional_damage'
              and item.get('damage_type') == 'force']
    assert len(riders) == 1
    assert riders[0]['damage'].result() == 4
    assert goblin.hp() <= hp_before - 4

    # Once per turn: the rider is spent for this (round, turn) already.
    weapon = session.load_weapon('longsword')
    assert weapon_hit_riders(ally, weapon, battle) == []

    # Next turn it fires again...
    battle.current_turn_index += 1
    assert len(weapon_hit_riders(ally, weapon, battle)) == 1
    assert weapon_hit_riders(ally, weapon, battle) == []

    # ...and it ends after one minute.
    session.game_time += 61
    battle.current_turn_index += 1
    assert weapon_hit_riders(ally, weapon, battle) == []


# ---------------------------------------------------------------------------
# Altar of Avernus — 20 temp HP + end one frightened/charmed effect
# ---------------------------------------------------------------------------

def test_altar_scroll_temp_hp_and_ends_fear(setup):
    session, battle, battle_map, pc, ally, goblin = setup
    apply_fear(ally, goblin, duration=300)
    assert active_fear_sources(ally)
    _give(pc, 'altar_of_avernus')
    _use(session, battle, battle_map, pc, 'altar_of_avernus', ally)
    assert ally.temp_hp() == 20
    assert active_fear_sources(ally) == []


def test_altar_scroll_ends_charm(setup):
    session, battle, battle_map, pc, ally, goblin = setup
    apply_charm(ally, goblin, duration=300)
    assert active_charmers(ally)
    _give(pc, 'altar_of_avernus')
    _use(session, battle, battle_map, pc, 'altar_of_avernus', ally)
    assert active_charmers(ally) == []
    assert ally.temp_hp() == 20


# ---------------------------------------------------------------------------
# Echo of Ythryn — restore an expended slot <= 3rd, or heal 20
# ---------------------------------------------------------------------------

def test_echo_scroll_restores_spell_slot_by_default(setup):
    session, battle, battle_map, pc, ally, _goblin = setup
    # Expend the ally's 1st-level slots first.
    slots = ally.spell_slots.setdefault('ranger', {})
    slots[1] = 0
    _give(pc, 'echo_of_ythryn')
    _use(session, battle, battle_map, pc, 'echo_of_ythryn', ally)
    assert ally.spell_slots['ranger'][1] == 1


def test_echo_scroll_choice_heals(setup):
    session, battle, battle_map, pc, ally, _goblin = setup
    ally.take_damage(25, battle=battle)
    assert ally.hp() == 5
    _give(pc, 'echo_of_ythryn')
    _use(session, battle, battle_map, pc, 'echo_of_ythryn', ally, choice='heal')
    assert ally.hp() == 25


def test_echo_scroll_slot_choice_without_expended_slots_falls_back_to_heal(setup):
    session, battle, battle_map, pc, ally, _goblin = setup
    ally.take_damage(25, battle=battle)
    _give(pc, 'echo_of_ythryn')
    # Default (slot) with every slot available: still heals 20 instead.
    _use(session, battle, battle_map, pc, 'echo_of_ythryn', ally)
    assert ally.hp() == 25


# ---------------------------------------------------------------------------
# Heart of the Dragon Queen — fire resistance + 10 ft speed, 1 minute
# ---------------------------------------------------------------------------

def test_heart_scroll_resistance_and_speed(setup):
    session, battle, battle_map, pc, ally, _goblin = setup
    base_speed = ally.speed()
    _give(pc, 'heart_of_the_dragon_queen')
    _use(session, battle, battle_map, pc, 'heart_of_the_dragon_queen', ally)
    assert ally.speed() == base_speed + 10

    hp_before = ally.hp()
    ally.take_damage(10, battle=battle, damage_type='fire')
    assert ally.hp() == hp_before - 5  # resistance halves it
    ally.take_damage(10, battle=battle, damage_type='cold')
    assert ally.hp() == hp_before - 15  # other types unaffected

    session.game_time += 61
    assert ally.speed() == base_speed
    hp_before = ally.hp()
    ally.take_damage(10, battle=battle, damage_type='fire')
    assert ally.hp() == hp_before - 10


# ---------------------------------------------------------------------------
# Chests: random_inventory rolled once at spawn, then persists
# ---------------------------------------------------------------------------

def test_roll_random_inventory_rows():
    random.seed(5)
    draws = roll_random_inventory([
        {'pick': 1, 'from': ['a', 'b', 'c']},
        {'pick': 'all', 'qty': 2, 'from': ['d', 'e']},
        {'pick': 2, 'qty': 2, 'from': ['f', 'g', 'h']},
    ])
    counts = {row['type']: row['qty'] for row in draws}
    assert len(draws) == 5                      # 1 + 2 + 2 drawn rows
    assert counts['d'] == counts['e'] == 2      # pick: all, qty 2
    assert sum(1 for row in draws if row['type'] in ('f', 'g', 'h')) == 2


def _inventory_rows(chest):
    return sorted((str(key), int((entry or {}).get('qty', 1) or 1))
                  for key, entry in (chest.inventory or {}).items())


def test_map_chests_carry_one_random_scroll_and_one_random_weapon(tmp_path):
    session = _campaign(tmp_path)
    arena = Map(session, 'maps/arena')
    session.register_map('arena', arena)
    chests = [obj for obj in arena.interactable_objects.keys()
              if isinstance(obj, Chest)]
    assert len(chests) == 2  # 'C' placed twice in the test map grid
    drawn = set()
    for chest in chests:
        rows = _inventory_rows(chest)
        kinds = [key for key, _qty in rows]
        assert len(kinds) == 2
        assert any(k in SCROLLS for k in kinds)
        assert any(k in WEAPONS_PLUS4 for k in kinds)
        drawn.update(kinds)
        # The rolled contents survive a save/load round trip unchanged.
        data = chest.to_dict()
        data['session'] = session
        restored = Chest.from_dict(data)
        assert _inventory_rows(restored) == rows
    # Chests stay closed until someone opens them.
    assert all(chest.closed() for chest in chests)
