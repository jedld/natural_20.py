"""Takeback / action-reversal system tests (``natural20.undo``).

Covers the journal primitives, per-action undo of every major state
category (hp, position/tokens, resources, spell slots, effects, death),
nested reaction merging, turn-boundary rewind (the player "undo my whole
turn" feature), the DM multi-step rollback, the journal limit, save/load
interaction, and the deterministic per-turn dice stream.
"""
import random

import pytest

from contextlib import contextmanager

from natural20 import undo
from natural20.actions.attack_action import AttackAction
from natural20.actions.move_action import MoveAction
from natural20.battle import Battle
from natural20.die_roll import DieRoll
from natural20.entity import Entity
from tests.ranger_spell_helpers import Arena, forced_save


def journal():
    return undo.get_journal()


@contextmanager
def forced_hit(target):
    """Guarantee the attack lands (AC effectively zero); the attack and
    damage rolls still run through the normal RNG. (A natural 1 is still an
    automatic miss, so determinism tests also vary the dice seed.)"""
    original = target.armor_class
    target.armor_class = lambda *a, **k: -50
    try:
        yield
    finally:
        target.armor_class = original


def snapshot_hp(*entities):
    return [e.hp() for e in entities]


# ---------------------------------------------------------------------------
# Journal primitives
# ---------------------------------------------------------------------------

class _Target:
    entity_uid = 'actor-1'
    name = 'Actor'


def test_jdict_records_and_restores_in_place():
    journal().clear()
    d = undo.journalize({'a': 1, 'nested': {'x': 1}})
    assert isinstance(d, undo.JDict)
    with undo.transaction(kind='test'):
        d['a'] = 2
        d['nested']['x'] = 5           # nested dict auto-journaled
        d['b'] = 'new'
    journal().undo_last()
    assert d['a'] == 1
    assert d['nested']['x'] == 1
    assert 'b' not in d


def test_jlist_and_jset_record_and_restore():
    journal().clear()
    items = undo.journalize([1, 2, 3])
    statuses = undo.journalize(set(['a']))
    with undo.transaction(kind='test'):
        items.append(4)
        items.remove(1)
        statuses.add('b')
        statuses.discard('a')
    journal().undo_last()
    assert list(items) == [1, 2, 3]
    assert set(statuses) == {'a'}


def test_empty_transaction_is_dropped_and_first_wins():
    journal().clear()
    d = undo.JDict({'k': 0})
    with undo.transaction(kind='test'):
        pass
    with undo.transaction(kind='test'):
        d['k'] = 1
        d['k'] = 2
    assert len(journal().transactions) == 1
    journal().undo_last()
    assert d['k'] == 0


def test_save_attrs_restores_scalars_and_missing_attrs():
    journal().clear()

    class Holder:
        pass

    h = Holder()
    h.value = 10
    with undo.transaction(kind='test'):
        undo.save_attrs(h, 'value', 'brand_new')
        h.value = 99
        h.brand_new = 'x'
    journal().undo_last()
    assert h.value == 10
    assert not hasattr(h, 'brand_new')


def test_nested_transaction_merges_into_parent():
    """A reaction fired mid-action (opportunity attack during a move) is
    part of the move's undo step."""
    journal().clear()
    d = undo.JDict({'x': 0})
    with undo.transaction(kind='action', token=('action', 'move-1')):
        d['x'] = 1
        with undo.transaction(kind='action', token=('action', 'oa-1')):
            d['x'] = 2
    assert len(journal().transactions) == 1
    journal().undo_last()
    assert d['x'] == 0


def test_same_token_stages_merge_on_undo():
    """Resolve and commit stages (separate calls, one action token) undo as
    one step."""
    journal().clear()
    d = undo.JDict({'x': 0})
    with undo.transaction(kind='action', token=('action', 'a-1')):
        d['x'] = 1
    with undo.transaction(kind='action', token=('action', 'a-1')):
        d['x'] = 2
    assert len(journal().transactions) == 2
    journal().undo_last()
    assert d['x'] == 0
    assert journal().transactions == []


def test_journal_limit_evicts_oldest():
    journal().clear()
    journal().configure(limit=3)
    try:
        for i in range(5):
            with undo.transaction(kind='test', force=True):
                pass
        seqs = [tx.seq for tx in journal().transactions]
        assert len(seqs) == 3
        assert seqs == sorted(seqs) and seqs[-1] >= 5
    finally:
        journal().configure(limit=undo.DEFAULT_LIMIT)


# ---------------------------------------------------------------------------
# Battle action undo
# ---------------------------------------------------------------------------

def _arena(tmp_path):
    arena = Arena(tmp_path)
    journal().clear()
    return arena


def _goblin_attack(arena, target=None):
    target = target or arena.caster
    action = AttackAction(arena.session, arena.goblin, 'attack')
    action.npc_action = next(a for a in arena.goblin.npc_actions
                             if a['name'] == 'Scimitar')
    action.target = target
    arena.battle.action(action)
    arena.battle.commit(action)
    return action


def test_undo_attack_restores_hp_and_resources(tmp_path):
    arena = _arena(tmp_path)
    goblin = arena.goblin
    caster = arena.caster
    hp_before = caster.hp()
    state = arena.battle.entity_state_for(goblin)
    actions_before = state['action']
    with forced_hit(caster):
        _goblin_attack(arena)
    assert caster.hp() < hp_before
    assert arena.battle.entity_state_for(goblin)['action'] == actions_before - 1

    result = journal().undo_last()
    assert result['status'] == 'ok'
    assert caster.hp() == hp_before
    assert arena.battle.entity_state_for(goblin)['action'] == actions_before


def test_undo_move_restores_positions_tokens_and_movement(tmp_path):
    arena = _arena(tmp_path)
    goblin = arena.goblin
    battle = arena.battle
    start_pos = tuple(arena.map.position_of(goblin))
    state = battle.entity_state_for(goblin)
    movement_before = state['movement']
    tokens_before = arena.map.tokens[start_pos[0]][start_pos[1]].as_dict()

    move = MoveAction(arena.session, goblin, 'move',
                      {'move_path': [list(start_pos), [4, 2], [5, 2]]})
    battle.action(move)
    battle.commit(move)
    assert tuple(arena.map.position_of(goblin)) != start_pos
    assert battle.entity_state_for(goblin)['movement'] < movement_before

    journal().undo_last()
    assert tuple(arena.map.position_of(goblin)) == start_pos
    assert battle.entity_state_for(goblin)['movement'] == movement_before
    restored = arena.map.tokens[start_pos[0]][start_pos[1]].as_dict()
    assert (restored or {}).get('token') == (tokens_before or {}).get('token')


def test_undo_spell_cast_restores_slots_effects_and_zones(tmp_path):
    arena = Arena(tmp_path, caster='wizard',
                  spells=('spike_growth',))
    journal().clear()
    wizard = arena.caster
    slots_before = dict(wizard.spell_slots.get('wizard', {}))
    effects_before = len(arena.caster.effects.get('cast', []))
    zones_before = len(arena.battle.active_zones)

    arena.cast('spike_growth', 2, (5, 2))

    assert dict(wizard.spell_slots.get('wizard', {})) != slots_before
    assert len(arena.battle.active_zones) > zones_before

    journal().undo_last()
    assert dict(wizard.spell_slots.get('wizard', {})) == slots_before
    assert len(arena.battle.active_zones) == zones_before
    assert len(arena.caster.effects.get('cast', [])) == effects_before


def test_undo_kill_restores_the_dead(tmp_path):
    arena = _arena(tmp_path)
    goblin = arena.goblin
    goblin.reset_turn(arena.battle)
    hp_before = goblin.hp()

    with undo.transaction(kind='dm', label='executed', force=True):
        goblin.take_damage(999, battle=arena.battle, session=arena.session,
                           damage_type='slashing')
    assert goblin.dead()

    journal().undo_last()
    assert not goblin.dead()
    assert goblin.hp() == hp_before
    assert 'dead' not in goblin.statuses


def test_undo_heal_temp_hp_and_status_effects(tmp_path):
    arena = _arena(tmp_path)
    caster = arena.caster
    caster.take_damage(20, battle=arena.battle, session=arena.session)
    journal().clear()
    hp_before = caster.hp()
    with undo.transaction(kind='dm', label='healed', force=True):
        caster.heal(10)
        caster.grant_temp_hp(5, effect=None)
    journal().undo_last()
    assert caster.hp() == hp_before
    assert caster.temp_hp() == 0


def test_undo_restores_concentration_and_inspiration(tmp_path):
    arena = _arena(tmp_path)
    caster = arena.caster

    class FakeEffect:
        pass

    journal().clear()
    with undo.transaction(kind='dm', force=True):
        effect = FakeEffect()
        caster.concentration_on(effect)
    assert caster.concentration is not None
    journal().undo_last()
    assert caster.concentration is None

    with undo.transaction(kind='dm', force=True):
        caster.set_inspiration(True)
    assert caster.has_inspiration()
    journal().undo_last()
    assert not caster.has_inspiration()


def test_undo_battle_membership_and_initiative(tmp_path):
    arena = _arena(tmp_path)
    battle = arena.battle
    npc = arena.session.npc('goblin', {'name': 'late'})
    arena.session.register_entity(npc)

    with undo.transaction(kind='dm', label='add combatant', force=True):
        battle.add(npc, 'b', position=(9, 9), add_to_initiative=True)
    assert npc in battle.entities and npc in battle.combat_order
    assert tuple(arena.map.position_of(npc)) == (9, 9)

    journal().undo_last()
    assert npc not in battle.entities
    assert npc not in battle.combat_order
    assert npc not in arena.map.entities


def test_undo_battle_start(tmp_path):
    arena = Arena(tmp_path, with_battle=False)
    battle = Battle(arena.session, arena.map)
    for entity, group in ((arena.caster, 'a'), (arena.goblin, 'b')):
        battle.add(entity, group)
    assert battle.combat_order == []

    with undo.transaction(kind='battle_start', force=True):
        battle.start()
    assert battle.started and len(battle.combat_order) == 2

    journal().undo_last()
    assert not battle.started
    assert battle.combat_order == []


# ---------------------------------------------------------------------------
# Turn-boundary rewind (captstone feature)
# ---------------------------------------------------------------------------

def _begin_goblin_turn(arena):
    battle = arena.battle
    battle.set_current_turn(arena.goblin)
    battle.start_turn()
    arena.goblin.reset_turn(battle)


def test_rewind_to_turn_start_undoes_all_of_the_turn(tmp_path):
    arena = _arena(tmp_path)
    battle = arena.battle
    caster = arena.caster
    goblin = arena.goblin
    _begin_goblin_turn(arena)

    hp_start = caster.hp()
    pos_start = tuple(arena.map.position_of(goblin))
    with forced_hit(caster):
        _goblin_attack(arena)
    assert caster.hp() < hp_start

    move = MoveAction(arena.session, goblin, 'move',
                      {'move_path': [list(pos_start), [5, 1]]})
    battle.action(move)
    battle.commit(move)
    assert tuple(arena.map.position_of(goblin)) == (5, 1)

    # A second goblin acts on ITS turn — the rewind must stop before that
    # turn's boundary so it stays applied? No: it happened after, so it is
    # rewound only if after the anchor. Here we keep it on a different turn
    # *before* rewinding goblin's turn to verify only post-anchor work.
    result = journal().rewind_to_turn_start(battle)
    assert result['status'] == 'ok'
    assert len(result['undone']) >= 2   # attack + move (+resolve stages)
    assert caster.hp() == hp_start
    assert tuple(arena.map.position_of(goblin)) == pos_start
    # The combatant is left ready-to-act: resources are back at reset_turn
    # values (the boundary transactions were NOT undone).
    state = battle.entity_state_for(goblin)
    assert state['action'] == 1 and state['bonus_action'] == 1
    # And the boundary itself still stands: another rewind is a no-op.
    again = journal().rewind_to_turn_start(battle)
    assert again['status'] == 'ok' and again['undone'] == []


def test_rewind_refuses_without_anchor(tmp_path):
    arena = _arena(tmp_path)
    battle = arena.battle
    with undo.transaction(kind='action', token=('action', 'x')):
        arena.caster.take_damage(5, battle=battle, session=arena.session)
    result = journal().rewind_to_turn_start(battle)
    assert result['status'] == 'no_anchor'
    # Nothing was half-applied: the damage still stands.
    assert arena.caster.hp() < 81


def test_rewind_respects_journal_limit_anchor_evicted(tmp_path):
    arena = _arena(tmp_path)
    battle = arena.battle
    _begin_goblin_turn(arena)
    journal().clear()          # anchor removed → refuse, don't over-rewind
    with undo.transaction(kind='action', token=('action', 'x')):
        arena.caster.take_damage(7, battle=battle, session=arena.session)
    assert journal().rewind_to_turn_start(battle)['status'] == 'no_anchor'


def test_undo_last_steps_over_turn_boundaries_for_dm(tmp_path):
    arena = _arena(tmp_path)
    battle = arena.battle
    _begin_goblin_turn(arena)
    with forced_hit(arena.caster):
        _goblin_attack(arena)
    hp_after = arena.caster.hp()
    result = journal().undo_last()
    assert result['status'] == 'ok'
    assert arena.caster.hp() > hp_after   # exactly the attack rolled back


# ---------------------------------------------------------------------------
# Save/load interaction and serialization
# ---------------------------------------------------------------------------

def test_serialize_instrumented_state_round_trips(tmp_path):
    arena = _arena(tmp_path)
    with forced_hit(arena.caster):
        _goblin_attack(arena)
    hp_mid = arena.caster.hp()
    session2, battle2, maps2 = arena.round_trip()
    assert battle2 is not None
    goblin2 = session2.entity_registry.get(str(arena.goblin.entity_uid))
    caster2 = session2.entity_registry.get(str(arena.caster.entity_uid))
    assert caster2.hp() == hp_mid


def test_undo_after_load_is_not_valid_and_journal_is_process_global(tmp_path):
    # A new Session (campaign boot / reset) reconfigures and clears the
    # journal — stale transactions from the previous world never leak.
    import pathlib
    from tests.ranger_spell_helpers import make_campaign

    arena = _arena(tmp_path)
    with undo.transaction(kind='test', force=True):
        arena.caster.take_damage(3, battle=arena.battle, session=arena.session)
    assert journal().transactions
    camp2 = pathlib.Path(tmp_path) / 'camp2'
    camp2.mkdir(parents=True, exist_ok=True)
    make_campaign(camp2)   # fresh session
    assert journal().transactions == []


def test_campaign_undo_and_dice_config(tmp_path):
    arena = Arena(tmp_path)
    # default configuration
    assert journal().enabled
    assert journal().limit == undo.DEFAULT_LIMIT
    # game.yml undo: block is honoured (a second campaign writes it first)
    (tmp_path / 'game.yml').write_text(
        "name: cfg\nruleset: 5e-2014\nstarting_map: maps/field\n"
        "undo:\n  limit: 7\ndice_seed: 987654\n")
    from natural20.session import Session
    from natural20.event_manager import EventManager
    session = Session(root_path=str(tmp_path), event_manager=EventManager())
    assert journal().limit == 7
    assert session.dice_seed == 987654
    undo.configure_journal(limit=undo.DEFAULT_LIMIT)


# ---------------------------------------------------------------------------
# Deterministic dice: reseeded at every turn start
# ---------------------------------------------------------------------------

def test_turn_dice_stream_is_reproducible(tmp_path):
    arena = _arena(tmp_path)
    battle = arena.battle
    battle.dice_seed = 4242
    battle.turn_seq = 0
    battle.round = 0
    first = []
    battle.seed_turn_dice()
    for _ in range(5):
        first.append(DieRoll.roll('1d20').result())
    battle.seed_turn_dice()   # same (round, turn_seq) → same stream
    second = [DieRoll.roll('1d20').result() for _ in range(5)]
    assert first == second
    battle.turn_seq = 1
    battle.seed_turn_dice()
    third = [DieRoll.roll('1d20').result() for _ in range(5)]
    assert first != third   # different turn → different stream


def test_rewind_then_redo_replays_same_dice(tmp_path):
    arena = _arena(tmp_path)
    battle = arena.battle

    def attack_once():
        _begin_goblin_turn(arena)
        hp_start = arena.caster.hp()
        with forced_hit(arena.caster):
            action = _goblin_attack(arena)
        rolls = [item['attack_roll'].result()
                 for item in action.result
                 if item.get('attack_roll')]
        return hp_start, action, rolls

    # Find a dice seed whose first attack actually lands (natural 1s are
    # automatic misses regardless of AC).
    landed = False
    for seed in (1, 2, 3, 4, 5, 6, 7, 8):
        battle.dice_seed = seed
        hp_start, action1, rolls1 = attack_once()
        damage_first = hp_start - arena.caster.hp()
        if damage_first > 0:
            landed = True
            break
        journal().rewind_to_turn_start(battle)   # missed: reset and reseed
    assert landed, 'no seed produced a landed first attack'

    # Undo the whole turn, then resync the deterministic stream and redo.
    result = journal().rewind_to_turn_start(battle)
    assert result['status'] == 'ok'
    battle.resync_turn_dice()
    assert arena.caster.hp() == hp_start

    # Replay the same turn with the same seed: same rolls, same damage.
    # turn_seq is not journaled (the anchor stays), so resync reproduces
    # the exact RNG stream start_turn used for this turn.
    hp_start2 = arena.caster.hp()
    action2, rolls2 = None, None
    with forced_hit(arena.caster):
        action2 = _goblin_attack(arena)
        rolls2 = [item['attack_roll'].result()
                  for item in action2.result
                  if item.get('attack_roll')]
    damage_second = hp_start2 - arena.caster.hp()
    assert damage_second == damage_first
    assert rolls1 == rolls2
