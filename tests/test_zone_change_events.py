"""Persistent-zone UI events (``zone_changed``).

Zone tiles appear and disappear on engine ticks (battle-script barriers
raised at battle start, zones expiring at the top of a round, combat-only
zones burning out when the battle ends), not player actions — so without a
generic engine→UI seam clients keep a stale map until a browser reload.
These tests pin the seam: registration emits ``created``, dismissal emits
``dismissed`` (and removes the tiles), promotion/re-registration stay quiet.
"""
import json
import yaml

from natural20.environment_zones import (
    demote_battle_zones_to_environment,
    promote_environment_zones_to_battle,
    register_environment_zone,
)
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.scripting import start_scripted_battle
from natural20.scripting.barriers import ScriptedBarrierZone
from natural20.session import Session
from natural20.spell.objects.wall_of_force import WallOfForceTile

SIZE = 12

BARRIER_SCRIPT = {
    'id': 'arena_trial',
    'trigger': 'manual',
    'combat': {'controller': 'ai'},
    'on_battle_start': [
        {'barrier': {'around': 'groups', 'duration_rounds': 1}},
    ],
}


def _campaign(tmp_path):
    (tmp_path / 'maps').mkdir(exist_ok=True)
    base = ['.' * SIZE for _ in range(SIZE)]
    (tmp_path / 'maps' / 'arena.yml').write_text(yaml.safe_dump({
        'name': 'arena',
        'map': {'illumination': 1.0, 'base': base, 'meta': ['.'] * SIZE},
        'legend': {},
        'npc': [
            {'sub_type': 'goblin', 'name': 'Warren', 'position': [2, 2], 'group': 'a'},
            {'sub_type': 'goblin', 'name': 'Ruror', 'position': [8, 2], 'group': 'b'},
        ],
    }))
    (tmp_path / 'game.yml').write_text(yaml.safe_dump({
        'name': 'Zone Events Fixture', 'ruleset': '5e-2014',
        'starting_map': 'maps/arena',
        'groups': {'a': {'enemies': ['b']}, 'b': {'enemies': ['a']}},
    }))
    (tmp_path / 'index.json').write_text(json.dumps({
        'tile_size': 70, 'title': 't', 'logins': [], 'default_controllers': [],
    }))
    session = Session(root_path=str(tmp_path), event_manager=EventManager())
    battle_map = Map(session, 'maps/arena')
    session.register_map('arena', battle_map)
    return session, battle_map


def _recorder(session):
    events = []
    session.event_manager.register_event_listener('zone_changed', events.append)
    return events


def _wall_tiles(battle_map):
    # Map.interactable_objects maps object -> position.
    return [o for o in battle_map.interactable_objects
            if isinstance(o, WallOfForceTile)]


class TestBarrierZoneEvents:
    def test_barriers_raise_emits_created(self, tmp_path):
        session, battle_map = _campaign(tmp_path)
        events = _recorder(session)
        battle = start_scripted_battle(session, battle_map, BARRIER_SCRIPT)
        assert any(isinstance(z, ScriptedBarrierZone) for z in battle.active_zones)
        created = [e for e in events if e.get('phase') == 'created']
        assert created, 'register_zone must emit zone_changed/created'
        assert all(e.get('event') == 'zone_changed' for e in events)

    def test_top_of_round_expiry_emits_dismissed(self, tmp_path):
        session, battle_map = _campaign(tmp_path)
        battle = start_scripted_battle(session, battle_map, BARRIER_SCRIPT)
        zones = list(battle.active_zones)
        tiles_before = _wall_tiles(battle_map)
        assert tiles_before, 'fixture should have placed wall tiles'

        events = _recorder(session)
        battle.round = 99  # past expiration_round: the barriers are expired
        battle._fire_top_of_round()

        dismissed = [e for e in events if e.get('phase') == 'dismissed']
        assert dismissed, 'dismiss() must emit zone_changed/dismissed'
        for zone in zones:
            assert zone._dismissed
        assert not _wall_tiles(battle_map), 'wall tiles must leave the map'

    def test_battle_end_burns_out_combat_only_zones(self, tmp_path):
        session, battle_map = _campaign(tmp_path)
        battle = start_scripted_battle(session, battle_map, BARRIER_SCRIPT)
        zones = [z for z in battle.active_zones if isinstance(z, ScriptedBarrierZone)]
        assert zones

        events = _recorder(session)
        demote_battle_zones_to_environment(battle)

        for zone in zones:
            assert zone._dismissed, 'combat-only zones retire at battle end'
        assert not _wall_tiles(battle_map)
        assert [e for e in events if e.get('phase') == 'dismissed']
        # demotion itself must not emit spurious "created" refreshes
        assert not [e for e in events if e.get('phase') == 'created']


class TestEnvironmentZoneEvents:
    def test_environment_registration_emits_created(self, tmp_path):
        session, battle_map = _campaign(tmp_path)
        events = _recorder(session)

        from natural20.scripting import BattleScriptZone
        zone = BattleScriptZone(battle_map, {'id': 'env-hazard'},
                                squares=[(1, 1)])
        register_environment_zone(zone)
        created = [e for e in events if e.get('phase') == 'created']
        assert created, 'environment-zone registration must notify the UI'

        register_environment_zone(zone, notify=False)  # re-registration: quiet
        assert len(created) == 1

    def test_promotion_to_battle_does_not_renotify(self, tmp_path):
        session, battle_map = _campaign(tmp_path)

        from natural20.battle import Battle
        from natural20.scripting import BattleScriptZone
        zone = BattleScriptZone(battle_map, {'id': 'steady-hazard'},
                                squares=[(1, 1)])
        register_environment_zone(zone)

        battle = Battle(session, battle_map)
        events = _recorder(session)
        promote_environment_zones_to_battle(battle)
        assert zone in battle.active_zones
        assert not [e for e in events if e.get('phase') == 'created'], \
            'promotion re-registers already-rendered tiles: stay quiet'
