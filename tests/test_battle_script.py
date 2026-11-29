"""Battle scripts (``natural20.scripting``, docs/BATTLE_SCRIPTS.md): map YAML
``battle_script:`` auto-starts battles with initiative, timed force barriers
around each party, and top-of-the-round environmental hazards."""
import json
import yaml

from natural20.battle import Battle
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.npc import Npc
from natural20.scripting import (
    BattleScriptZone,
    battle_script_for_map,
    execute_steps,
    has_script_run,
    mark_script_run,
    script_id,
    start_scripted_battle,
)
from natural20.scripting.barriers import ScriptedBarrierZone
from natural20.scripting.runner import scripted_combatants
from natural20.session import Session
from natural20.spell.objects.wall_of_force import WallOfForceTile
from tests.ranger_spell_helpers import Arena, make_campaign, ranger_props

SIZE = 16


# ---------------------------------------------------------------------------
# Authored player factions on map YAML
# ---------------------------------------------------------------------------

def _pc_sheet(tmp_path, name, uid, token):
    props = ranger_props(name=name, entity_uid=uid, level=1,
                         classes={'ranger': 1}, max_hp=50, hp=50,
                         prepared_spells=[], equipped=['longsword'],
                         inventory=[{'type': 'longsword', 'qty': 1}],
                         token=[token])
    (tmp_path / 'characters').mkdir(exist_ok=True)
    (tmp_path / 'characters' / f'{uid}.yml').write_text(yaml.safe_dump(props))


def _arena_campaign(tmp_path, script_key='battle_script', script=None,
                    library=None):
    """16x16 campaign with 3 PCs (groups a, a, c) + one goblin (group c)."""
    (tmp_path / 'maps').mkdir(exist_ok=True)
    rows = ['.'] * SIZE
    base = ['.' * SIZE for _ in range(SIZE)]
    (tmp_path / 'maps' / 'arena.yml').write_text(yaml.safe_dump({
        'name': 'arena', 'description': 'pvp arena',
        'map': {'illumination': 1.0, 'base': base, 'meta': rows},
        'legend': {},
        'player': [
            {'position': [2, 2], 'sheet': 'characters/pa.yml', 'group': 'a',
             'overrides': {'entity_uid': 'pa'}},
            {'position': [3, 2], 'sheet': 'characters/pb.yml', 'group': 'a',
             'overrides': {'entity_uid': 'pb'}},
            {'position': [7, 2], 'sheet': 'characters/pc.yml', 'group': 'c',
             'overrides': {'entity_uid': 'pc'}},
        ],
        'npc': [
            {'sub_type': 'goblin', 'name': 'g1', 'position': [8, 2], 'group': 'c'},
        ],
        script_key: script,
    }))
    for name, uid, token in [('A', 'pa', 'A'), ('B', 'pb', 'B'), ('C', 'pc', 'C')]:
        _pc_sheet(tmp_path, name, uid, token)
    (tmp_path / 'game.yml').write_text(yaml.safe_dump({
        'name': 'PvP Fixture', 'ruleset': '5e-2014', 'starting_map': 'maps/arena',
        **({'battle_scripts': library} if library else {}),
    }))
    (tmp_path / 'index.json').write_text(json.dumps({
        'tile_size': 70, 'title': 't', 'logins': [], 'default_controllers': [],
    }))
    session = Session(root_path=str(tmp_path), event_manager=EventManager())
    battle_map = Map(session, 'maps/arena')
    session.register_map('arena', battle_map)
    return session, battle_map


def test_player_group_authored_on_map_yaml(tmp_path):
    session, battle_map = _arena_campaign(tmp_path)
    pc = session.entity_by_uid('pc')
    assert pc is not None
    assert pc.group == 'c'
    assert pc.properties.get('group') == 'c'
    pa = session.entity_by_uid('pa')
    assert pa.group == 'a'

    combatants = scripted_combatants(battle_map)
    groups = {uid: group for (entity, group) in combatants
              for uid in [getattr(entity, 'entity_uid', None)]}
    assert groups['pc'] == 'c'
    assert groups['pa'] == 'a'


# ---------------------------------------------------------------------------
# Script resolution: inline, library name, extends
# ---------------------------------------------------------------------------

def test_script_resolution(tmp_path):
    library = {'pvp_arena': {'id': 'pvp_arena', 'combat': {'controller': 'ai'},
                             'on_battle_start': [{'message': 'from library'}]}}
    session, battle_map = _arena_campaign(tmp_path, script='pvp_arena',
                                          library=library)
    script = battle_script_for_map(session, battle_map)
    assert script and script['id'] == 'pvp_arena'
    assert script['on_battle_start'][0]['message'] == 'from library'

    session2, map2 = _arena_campaign(
        tmp_path, script={'extends': 'pvp_arena',
                          'on_battle_start': [{'message': 'override'}]},
        library=library)
    script2 = battle_script_for_map(session2, map2)
    assert script2['on_battle_start'][0]['message'] == 'override'
    assert script2['combat']['controller'] == 'ai'
    assert script_id(script2, map2) == 'pvp_arena'


# ---------------------------------------------------------------------------
# Top-of-round environmental hazard
# ---------------------------------------------------------------------------

class _FixedRoll:
    def __init__(self, total):
        self._total = total

    def result(self):
        return self._total


def test_hazard_damage_each_round(tmp_path, monkeypatch):
    arena = Arena(tmp_path, caster='ranger')
    import natural20.scripting.damage as dmg_mod
    monkeypatch.setattr(dmg_mod.DieRoll, 'roll', staticmethod(lambda s, **kw: _FixedRoll(3)))

    before = {e: e.hit_points() for e in arena.battle.combat_order}
    steps = [{'hazard': {'id': 'burn', 'name': 'Burn', 'when': 'top_of_round',
                         'damage': {'dice': '1d8', 'damage_type': 'fire'},
                         'targets': {'kind': 'all'}}}]
    execute_steps(steps, battle=arena.battle, session=arena.session,
                  battle_map=arena.map)
    zones = [z for z in arena.battle.active_zones if isinstance(z, BattleScriptZone)]
    assert len(zones) == 1 and zones[0].zone_id() == 'burn'

    # The first initiative wrap tops round 1 and burns every combatant.
    for _ in range(len(arena.battle.combat_order)):
        arena.battle.next_turn()
    assert arena.battle.current_round() == 1
    for entity in arena.battle.combat_order:
        if entity.dead():
            continue
        assert entity.hit_points() == max(0, before[entity] - 3), entity

    # A second wrap burns again.
    hp_now = {e: e.hit_points() for e in arena.battle.combat_order}
    for _ in range(len(arena.battle.combat_order)):
        arena.battle.next_turn()
    assert arena.battle.current_round() == 2
    for entity in arena.battle.combat_order:
        if entity.dead():
            continue
        assert entity.hit_points() == max(0, hp_now[entity] - 3), entity


def test_hazard_group_targets_and_first_round(tmp_path, monkeypatch):
    import natural20.scripting.damage as dmg_mod
    monkeypatch.setattr(dmg_mod.DieRoll, 'roll', staticmethod(lambda s, **kw: _FixedRoll(5)))

    arena = Arena(tmp_path, caster='ranger')
    before = {e: e.hit_points() for e in arena.battle.combat_order}
    execute_steps(
        [{'hazard': {'id': 'zap', 'when': 'top_of_round',
                     'damage': {'dice': '1d4', 'damage_type': 'lightning'},
                     'targets': {'kind': 'groups', 'groups': ['b']},
                     'first_round': 2}}],
        battle=arena.battle, session=arena.session, battle_map=arena.map)

    for _ in range(len(arena.battle.combat_order)):
        arena.battle.next_turn()
    # first_round: 2 → round 1 tick is skipped
    assert arena.goblin.hit_points() == before[arena.goblin]
    for _ in range(len(arena.battle.combat_order)):
        arena.battle.next_turn()
    assert arena.battle.current_round() == 2
    assert arena.goblin.hit_points() == before[arena.goblin] - 5
    assert arena.caster.hit_points() == before[arena.caster]  # group a untouched


def test_hazard_save_halves_damage(tmp_path, monkeypatch):
    arena = Arena(tmp_path, caster='ranger')
    import natural20.scripting.damage as dmg_mod
    monkeypatch.setattr(dmg_mod.DieRoll, 'roll', staticmethod(lambda s, **kw: _FixedRoll(10)))

    execute_steps(
        [{'hazard': {'id': 'burst', 'when': 'top_of_round',
                     'damage': {'dice': '1d8', 'damage_type': 'fire',
                                'save': {'dc': 10, 'ability': 'dexterity'}}}}],
        battle=arena.battle, session=arena.session, battle_map=arena.map)

    fails_before = arena.goblin.hit_points()
    wins_before = arena.caster.hit_points()
    # Deterministic saves: the caster succeeds (30), everyone else fails (1).
    monkeypatch.setattr(arena.caster, 'save_throw',
                        lambda *a, **k: _FixedRoll(30))
    for entity in (arena.goblin, arena.goblin2, arena.ally):
        monkeypatch.setattr(entity, 'save_throw',
                            lambda *a, **k: _FixedRoll(1))

    for _ in range(len(arena.battle.combat_order)):
        arena.battle.next_turn()

    assert arena.goblin.hit_points() == max(0, fails_before - 10)
    assert arena.caster.hit_points() == wins_before - 5  # save success → half


def test_hazard_combat_only_expires_with_battle(tmp_path):
    arena = Arena(tmp_path, caster='ranger')
    zone = execute_steps(
        [{'hazard': {'id': 't', 'when': 'top_of_round',
                     'damage': {'dice': '1d8', 'damage_type': 'fire'}}}],
        battle=arena.battle, session=arena.session, battle_map=arena.map)[0]
    assert not zone.expired()
    from natural20.environment_zones import demote_battle_zones_to_environment
    demote_battle_zones_to_environment(arena.battle)
    assert zone.expired()


# ---------------------------------------------------------------------------
# Force barriers around each party
# ---------------------------------------------------------------------------

def test_barrier_around_each_group(tmp_path):
    arena = Arena(tmp_path, caster='ranger')
    results = execute_steps(
        [{'barrier': {'around': 'groups', 'margin': 1, 'duration_rounds': 1}}],
        battle=arena.battle, session=arena.session, battle_map=arena.map)
    zones = [z for r in results if isinstance(r, list) for z in r]
    assert len(zones) == 2
    zone_a, = [z for z in zones if z.contains((1, 2))]   # west of caster/ally
    zone_b, = [z for z in zones if z.contains((5, 2))]   # west of the goblins
    assert zone_a.contains((4, 2))                       # east wall segment
    assert zone_a.contains((2, 2)) is False              # members' squares stay open
    assert len(zone_a._tile_objects) > 0

    tiles = [o for o in arena.map.interactable_objects
             if isinstance(o, WallOfForceTile)]
    assert tiles
    # Wall squares block walking: (1,2) sits on group a's ring.
    assert not arena.map.passable(arena.caster, 1, 2, arena.battle)
    assert arena.map.passable(arena.caster, 2, 2, arena.battle)  # own square fine

    # duration_rounds: 1 → the wall drops at the top of player round 2
    for _ in range(len(arena.battle.combat_order)):
        arena.battle.next_turn()
    assert arena.battle.current_round() == 1
    assert all(z.expired() for z in zones)
    assert not [o for o in arena.map.interactable_objects
                if isinstance(o, WallOfForceTile)]
    assert not [z for z in arena.battle.active_zones
                if isinstance(z, ScriptedBarrierZone)]


def test_barrier_default_padding_keeps_space_around_party(tmp_path):
    """Default ring keeps 5 ft (one square) of empty floor around the party."""
    arena = Arena(tmp_path, caster='ranger')
    results = execute_steps(
        [{'barrier': {'around': 'groups', 'duration_rounds': 1}}],
        battle=arena.battle, session=arena.session, battle_map=arena.map)
    zones = [z for r in results if isinstance(r, list) for z in r]
    zone_a, = [z for z in zones if z.contains((0, 2))]
    # Group a at (2,2),(3,2): padding_ft 5 → wall offset 2 → x0..5, y0..4.
    assert zone_a.contains((0, 2))              # west wall one square further out
    assert zone_a.contains((5, 2))              # east wall
    assert zone_a.contains((1, 2)) is False     # the padding square stays open
    # The padding square is walkable floor; the wall square is not.
    assert arena.map.passable(arena.caster, 1, 2, arena.battle)
    assert not arena.map.passable(arena.caster, 0, 2, arena.battle)
    # Nobody was displaced to raise the padded ring.
    assert arena.map.entity_at(2, 2) is not None
    assert arena.map.entity_at(3, 2) is not None


def test_barrier_padding_ft_and_margin(tmp_path):
    """padding_ft sets the empty-floor gap; an explicit margin overrides it."""
    script = {'id': 'pad', 'on_battle_start': [
        {'barrier': {'around': 'groups', 'padding_ft': 10,
                     'duration_rounds': 1}}]}
    session, battle_map = _arena_campaign(tmp_path, script=script)
    battle = start_scripted_battle(session, battle_map, script)
    zones = [z for z in battle.active_zones
             if isinstance(z, ScriptedBarrierZone)]
    assert len(zones) == 2
    zone_a, = [z for z in zones if z.contains((0, 2))]
    # Group a at (2,2),(3,2), padding_ft 10 → offset 3 squares: east wall at
    # x=6 (west clamps to x=0); the two padding squares (1,2)/(5,2) stay open.
    assert zone_a.contains((6, 2))
    assert zone_a.contains((5, 2)) is False
    assert zone_a.contains((1, 2)) is False

    # margin: 1 alongside padding_ft wins (raw square offset, wall adjacent).
    script2 = {'id': 'tight', 'on_battle_start': [
        {'barrier': {'around': 'groups', 'margin': 1, 'padding_ft': 10,
                     'duration_rounds': 1}}]}
    session2, map2 = _arena_campaign(tmp_path, script=script2)
    battle2 = start_scripted_battle(session2, map2, script2)
    zones2 = [z for z in battle2.active_zones
              if isinstance(z, ScriptedBarrierZone)]
    tight, = [z for z in zones2 if z.contains((1, 2))]   # wall directly adjacent
    assert tight.contains((4, 2))


def test_barrier_rejects_opposing_side_movement(tmp_path):
    arena = Arena(tmp_path, caster='ranger')
    results = execute_steps(
        [{'barrier': {'around': 'groups', 'margin': 1, 'duration_rounds': 1}}],
        battle=arena.battle, session=arena.session, battle_map=arena.map)
    zones = [z for r in results if isinstance(r, list) for z in r]
    zone_a, = [z for z in zones if z.contains((1, 2))]
    # Ring around (2,2),(3,2) with margin 1: x1..4, y1..3 → (4,2) is wall.
    assert zone_a.contains((4, 2))
    from natural20.spell.objects.wall_of_force import force_wall_blocks_movement
    # Walking *into* the wall square is blocked by the impassable tile
    # (Map.passable, checked in the previous test); a segment that *crosses*
    # the ring is caught by the zone hook:
    assert force_wall_blocks_movement(arena.map, arena.caster, (2, 2), (6, 2))
    assert not force_wall_blocks_movement(arena.map, arena.caster, (2, 2), (3, 2))


# ---------------------------------------------------------------------------
# Full scripted battle start (map YAML driven)
# ---------------------------------------------------------------------------

def test_scripted_battle_starts_with_initiative(tmp_path):
    script = {
        'id': 'pvp_arena',
        'combat': {'groups': ['a', 'c']},
        'on_battle_start': [
            'Welcome to the arena.',
            {'barrier': {'around': 'groups', 'duration_rounds': 1}},
            {'hazard': {'id': 'burn', 'when': 'top_of_round',
                        'damage': {'dice': '1d8', 'damage_type': 'fire'},
                        'targets': {'kind': 'all'}}},
        ],
    }
    session, battle_map = _arena_campaign(tmp_path, script=script)

    messages = []
    session.event_manager.register_event_listener(
        ['console'],
        lambda event: messages.append(event.get('message')))

    battle = start_scripted_battle(session, battle_map, script)
    assert battle.started
    # Everyone (3 PCs + goblin) is on the initiative.
    assert len(battle.combat_order) == 4
    for entity in battle.combat_order:
        assert battle.entities[entity]['initiative'] is not None
    groups = {battle.entities[e]['group'] for e in battle.combat_order}
    assert groups == {'a', 'c'}
    # Opening steps ran: one barrier per party + the hazard.
    assert len([z for z in battle.active_zones
                if isinstance(z, ScriptedBarrierZone)]) == 2
    assert len([z for z in battle.active_zones
                if isinstance(z, BattleScriptZone)]) == 1
    assert any('arena' in str(m) for m in messages)

    # once-bookkeeping helpers round-trip through session_state (plain dicts).
    sid = script_id(script, battle_map)
    assert not has_script_run(session, sid)
    mark_script_run(session, sid, battle_map)
    assert has_script_run(session, sid)
    assert isinstance(session.session_state['battle_scripts']['ran'][sid], dict)


def test_scripted_battle_save_load_round_trip(tmp_path):
    arena = Arena(tmp_path, caster='ranger')
    execute_steps(
        [{'hazard': {'id': 'burn', 'when': 'top_of_round',
                     'damage': {'dice': '1d8', 'damage_type': 'fire'}}}],
        battle=arena.battle, session=arena.session, battle_map=arena.map)
    session2, battle2, maps2 = arena.round_trip()
    restored = [z for z in battle2.active_zones if isinstance(z, BattleScriptZone)]
    assert len(restored) == 1
    zone = restored[0]
    assert zone.zone_id() == 'burn'
    restored_map = (maps2 or {}).get('field')
    assert zone.map is not None
    assert zone.map is restored_map or zone.map.name == 'field'
    assert zone.battle is battle2
    assert not zone.expired()


# ---------------------------------------------------------------------------
# Map-level top_of_round trigger + end_battle step
# ---------------------------------------------------------------------------

def test_top_of_round_map_trigger_and_end_battle(tmp_path):
    session = make_campaign(tmp_path)
    battle_map = Map(session, 'maps/field')
    battle_map.triggers = {
        'top_of_round': [{'type': 'message', 'content': 'The ground smolders.'}],
    }
    session.event_manager.register_event_listener(
        ['console'], lambda event: notes.append(event.get('message')))
    notes = []

    battle = Battle(session, battle_map)
    goblin = Npc(session, 'goblin', {'name': 'g1'})
    goblin2 = Npc(session, 'goblin', {'name': 'g2'})
    session.register_entity(goblin)
    session.register_entity(goblin2)
    battle_map.add(goblin, 6, 2, 'b')
    battle_map.add(goblin2, 6, 4, 'a')
    battle.add(goblin, 'b')
    battle.add(goblin2, 'a')
    battle.start(combat_order=[goblin, goblin2])

    assert not battle.battle_ends()
    # One turn advance wraps the combatants → top of round 1 fires the map
    # trigger (console fallback since there is no UI controller).
    battle.next_turn()
    battle.next_turn()
    assert battle.current_round() == 1
    assert any('smolders' in str(m) for m in notes)

    execute_steps([{'end_battle': {'message': 'Time!'}}],
                  battle=battle, session=session, battle_map=battle_map)
    assert battle.battle_ends()
