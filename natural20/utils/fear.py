"""Frightened (source-linked condition).

A creature can be frightened of several sources at once. Each source is
tracked in ``entity.attributes['frightened_by']`` keyed by the source's UID::

    {'until': <game_time or None>, 'save_type': 'wisdom', 'dc': 15,
     'ends_on_damage': True, 'action_limit': True, 'label': 'abjure_foes'}

Rules implemented (SRD):

* Disadvantage on attack rolls and ability checks while a source of its fear
  is within line of sight.
* ``ends_on_damage``: the condition ends when the creature takes damage
  (e.g. Abjure Foes, Turn the Unholy style effects).
* ``action_limit``: on each of its turns the creature can move, take an
  action, or take a bonus action, but only one of the three
  (``enforce_action_limit`` is called from ``Battle.commit``).

The ``frightened`` status is kept in sync with the table so the VTT and
controllers see it. Immunity (``immune_to_condition('frightened')``, which
includes Aura of Courage) prevents the condition. An entry with
``'condition': False`` carries only Turn Undead riders (flee, no actions or
Reactions): the 2024 Turn Undead still turns an Undead immune to the
Frightened condition (SRD 5.2.1 p. 37), so such an entry gives no
``frightened`` status, no disadvantage and no ban on moving closer.
"""

from __future__ import annotations

FRIGHTENED_STATUS = 'frightened'
DEFAULT_FEAR_SECONDS = 60


def _table(entity):
    attrs = getattr(entity, 'attributes', None)
    if not isinstance(attrs, dict):
        return {}
    table = attrs.get('frightened_by')
    return table if isinstance(table, dict) else {}


def _has_condition(info) -> bool:
    """False for a riders-only entry (``'condition': False``)."""
    return (info or {}).get('condition', True) is not False


def _sync_status(entity):
    statuses = getattr(entity, 'statuses', None)
    if statuses is None:
        return
    if any(_has_condition(info) for info in _table(entity).values()):
        if FRIGHTENED_STATUS not in statuses:
            statuses.append(FRIGHTENED_STATUS)
    elif FRIGHTENED_STATUS in statuses:
        statuses.remove(FRIGHTENED_STATUS)


def _emit(entity, event):
    session = getattr(entity, 'session', None)
    manager = getattr(session, 'event_manager', None)
    if manager is not None:
        manager.received_event(event)


def _entity_by_uid(entity, uid):
    session = getattr(entity, 'session', None)
    if session is None or not hasattr(session, 'entity_by_uid'):
        return None
    return session.entity_by_uid(uid)


def held_item_names(entity):
    """Equipped item names the creature carries in its hands.

    Weapons (``subtype: weapon``) and shields (``type: shield``) count as
    held; worn armor, rings and the like do not. Item YAML can override
    with ``drop_on_fear: true|false``.
    """
    session = getattr(entity, 'session', None)
    out = []
    for name in list(getattr(entity, 'properties', {}).get('equipped', []) or []):
        meta = None
        if session is not None and hasattr(session, 'load_thing'):
            meta = session.load_thing(name)
        meta = meta or {}
        held = meta.get('drop_on_fear')
        if held is None:
            held = meta.get('subtype') == 'weapon' or meta.get('type') == 'shield'
        if held:
            out.append(name)
    return out


def drop_held_items(entity, source=None, reason=None):
    """The creature unequips everything it is holding (SRD Fear: "drop
    whatever it is holding"). The items stay in its pack and can be picked
    up again with an object interaction, like a Disarming Strike. Emits a
    ``dropped_item`` event per item. Returns the dropped names."""
    dropped = []
    for name in held_item_names(entity):
        entity.unequip(name)
        dropped.append(name)
        _emit(entity, {
            'source': source or entity, 'target': entity,
            'event': 'dropped_item', 'item': name, 'reason': reason,
        })
    return dropped


def apply_fear(target, source, save_dc=None, duration=None, ends_on_damage=False,
               action_limit=False, label=None, must_flee=False, drop_held=False,
               spends_turn_fleeing=False, no_dash=False, blocks_reaction=False,
               end_if_source_incapacitated=False, riders_if_immune=False):
    """Frighten ``target`` of ``source``. Returns True when the condition took hold.

    ``must_flee``: the creature must Dash away from ``source`` on its turns
    (Fear spell); AI controllers honour it through ``flee_source``.
    ``drop_held``: the creature also drops everything it is holding
    (SRD Fear, both editions).
    ``spends_turn_fleeing`` / ``no_dash`` / ``blocks_reaction``: Turn Undead
    riders (SRD 5.1 "turned", SRD 5.2.1 Frightened+Incapacitated): the
    creature's turns are spent fleeing and it can't take Reactions
    (both editions); ``no_dash`` additionally forbids the Dash — 2024's
    Incapacitated condition leaves the flee as movement only.
    ``end_if_source_incapacitated``: the entry also ends while ``source`` has
    the Incapacitated condition (SRD 5.2.1 Turn Undead; dead sources are
    already pruned for every entry).
    ``riders_if_immune``: a target immune to the Frightened condition still
    gets the entry, marked ``'condition': False``: the riders above apply,
    the Frightened condition does not (SRD 5.2.1 Turn Undead, p. 37: the
    effect gives Frightened *and* Incapacitated, and the creature tries to
    move away)."""
    if target is None or source is None or target.dead():
        return False
    immune = bool(hasattr(target, 'immune_to_condition')
                  and target.immune_to_condition(FRIGHTENED_STATUS, source=source))
    if immune and not riders_if_immune:
        return False
    dropped = drop_held_items(target, source, reason=label) if drop_held and not immune else []
    save_type, dc = None, None
    if save_dc:
        save_type, _, dc = str(save_dc).partition(':')
    session = getattr(target, 'session', None)
    now = int(getattr(session, 'game_time', 0) or 0)
    seconds = int(duration if duration is not None else DEFAULT_FEAR_SECONDS)
    table = dict(_table(target))
    table[source.entity_uid] = {
        'until': now + seconds if seconds > 0 else None,
        'save_type': save_type or None,
        'dc': int(dc) if dc else None,
        'ends_on_damage': bool(ends_on_damage),
        'action_limit': bool(action_limit),
        'must_flee': bool(must_flee),
        'label': label,
    }
    if spends_turn_fleeing:
        table[source.entity_uid]['spends_turn_fleeing'] = True
    if no_dash:
        table[source.entity_uid]['no_dash'] = True
    if blocks_reaction:
        table[source.entity_uid]['blocks_reaction'] = True
    if end_if_source_incapacitated:
        table[source.entity_uid]['end_if_source_incapacitated'] = True
    if immune:
        table[source.entity_uid]['condition'] = False
    target.attributes['frightened_by'] = table
    _sync_status(target)
    if not immune:
        _emit(target, {'source': source, 'target': target, 'event': 'frightened', 'label': label,
                       'dropped': dropped})
    return True


def end_fear(target, source_uid):
    table = _table(target)
    if source_uid not in table:
        return False
    table.pop(source_uid, None)
    if not table:
        target.attributes.pop('frightened_by', None)
    _sync_status(target)
    source = _entity_by_uid(target, source_uid)
    _emit(target, {'source': source or source_uid, 'target': target, 'event': 'fear_ended'})
    return True


def active_fear_sources(entity):
    """UIDs of creatures ``entity`` is currently frightened of (expired/dead pruned)."""
    table = _table(entity)
    if not table:
        _sync_status(entity)
        return []
    session = getattr(entity, 'session', None)
    now = int(getattr(session, 'game_time', 0) or 0)
    for uid, info in list(table.items()):
        until = (info or {}).get('until')
        source = _entity_by_uid(entity, uid)
        if (until is not None and now >= int(until)) or (source is not None and source.dead()):
            table.pop(uid, None)
        elif (info or {}).get('end_if_source_incapacitated') and source is not None \
                and getattr(source, 'incapacitated', lambda: False)():
            # SRD 5.2.1 Turn Undead: the effect ends while the granting
            # cleric has the Incapacitated condition.
            table.pop(uid, None)
    if not table:
        entity.attributes.pop('frightened_by', None)
    _sync_status(entity)
    return list(table.keys())


def frightened_condition_sources(entity):
    """UIDs of the active sources whose entry gives the Frightened condition
    itself (riders-only entries excluded)."""
    uids = active_fear_sources(entity)
    table = _table(entity)
    return [uid for uid in uids if _has_condition(table.get(uid))]


def is_frightened_of(entity, source):
    uid = getattr(source, 'entity_uid', source)
    return uid is not None and uid in frightened_condition_sources(entity)


def fear_source_in_sight(entity, battle=None):
    """True when a source of ``entity``'s fear is within its line of sight.

    Fear with no resolvable source (or no map to check) counts as in sight so
    the disadvantage still applies.
    """
    uids = frightened_condition_sources(entity)
    if not uids:
        return False
    battle_map = None
    if battle is not None and hasattr(battle, 'map_for'):
        battle_map = battle.map_for(entity)
    if battle_map is None:
        session = getattr(entity, 'session', None)
        if session is not None and hasattr(session, 'map_for'):
            try:
                battle_map = session.map_for(entity)
            except Exception:
                battle_map = None
    for uid in uids:
        source = _entity_by_uid(entity, uid)
        if source is None or battle_map is None:
            return True
        try:
            if battle_map.can_see(entity, source):
                return True
        except Exception:
            return True
    return False


def fear_disadvantage(entity, battle=None):
    return ['frightened'] if fear_source_in_sight(entity, battle) else []


def on_damaged_while_frightened(entity):
    for uid in list(active_fear_sources(entity)):
        if (_table(entity).get(uid) or {}).get('ends_on_damage'):
            end_fear(entity, uid)


def has_action_limit(entity):
    return any((_table(entity).get(uid) or {}).get('action_limit')
               for uid in active_fear_sources(entity))


def fear_blocks(entity, flag):
    """True when any active fear entry carries ``flag`` (Turn Undead riders)."""
    return any((_table(entity).get(uid) or {}).get(flag)
               for uid in active_fear_sources(entity))


def turn_spent_fleeing(entity) -> bool:
    """Turn Undead (both editions): the creature's turns are spent fleeing;
    it gets no action of its own (SRD 5.1 Dash-only is handled by the flee
    itself; SRD 5.2.1 Incapacitated forbids even that via no_dash)."""
    return fear_blocks(entity, 'spends_turn_fleeing')


def flee_forbids_dash(entity) -> bool:
    """True when the flee must be movement-only (2024 Incapacitated)."""
    return fear_blocks(entity, 'no_dash')


def blocked_from_reactions(entity) -> bool:
    """Turn Undead: "The turned creature can't take reactions" (SRD 5.1) /
    Incapacitated (SRD 5.2.1)."""
    return fear_blocks(entity, 'blocks_reaction')


def flee_source(entity):
    """The creature ``entity`` must flee from this turn (``must_flee`` fear), or None."""
    for uid in active_fear_sources(entity):
        if (_table(entity).get(uid) or {}).get('must_flee'):
            source = _entity_by_uid(entity, uid)
            if source is not None and not source.dead():
                return source
    return None


def frightened_sources(entity):
    """Living, resolvable creatures ``entity`` is frightened of."""
    found = []
    for uid in frightened_condition_sources(entity):
        source = _entity_by_uid(entity, uid)
        if source is not None and source is not entity and not source.dead():
            found.append(source)
    return found


def truncate_path_for_fear(entity, moves, battle_map, battle=None):
    """Frightened (SRD): the creature can't willingly move closer to the
    source of its fear.

    Truncates a voluntary move path at the first step that would come nearer
    to a fear source (on the same map) than the step before it. Moving
    sideways or away stays legal. Forced movement (pushes, drags, teleports
    and DM ``/move_entity``) never runs through a ``MoveAction`` and so is
    unaffected, matching "forced movement isn't affected"."""
    if not moves or len(moves) < 2 or battle_map is None:
        return moves
    if not (getattr(entity, 'attributes', None) or {}).get('frightened_by'):
        return moves
    sources = []
    on_map = getattr(battle_map, 'entities', {})
    for source in frightened_sources(entity):
        if source not in on_map:
            continue
        try:
            pos = battle_map.position_of(source)
        except Exception:
            continue
        if pos:
            sources.append((int(pos[0]), int(pos[1])))
    if not sources:
        return moves

    def moves_closer(step, prev):
        for (sx, sy) in sources:
            d_step = max(abs(int(step[0]) - sx), abs(int(step[1]) - sy))
            d_prev = max(abs(int(prev[0]) - sx), abs(int(prev[1]) - sy))
            if d_step < d_prev:
                return True
        return False

    kept = [moves[0]]
    for index in range(1, len(moves)):
        if moves_closer(moves[index], moves[index - 1]):
            break
        kept.append(moves[index])
    if len(kept) != len(moves):
        _emit(entity, {'source': entity, 'target': entity, 'event': 'fear_blocks_approach'})
    return kept


def flee_choice(entity, battle, actions, source=None):
    """Pick the controller step for a creature that must flee ``flee_source``.

    Dash first while the action is unspent, then the move that ends farthest
    from the source (only if it gains distance). ``None`` means nothing useful
    is left (nowhere to run). ``source`` overrides the fear source, so the
    same escape plan serves a creature whose nerve has broken
    (``natural20.utils.combat_psychology``)."""
    source = source if source is not None else flee_source(entity)
    if source is None or battle is None:
        return None
    battle_map = battle.map_for(entity)
    if battle_map is None or source not in getattr(battle_map, 'entities', {}):
        return None
    state = battle.entity_state_for(entity) or {}
    if not flee_forbids_dash(entity):
        for action in actions:
            if getattr(action, 'action_type', None) == 'dash' and state.get('action', 0) > 0:
                return action
    sx, sy = battle_map.position_of(source)
    here = battle_map.position_of(entity)

    def distance(pos):
        return max(abs(int(pos[0]) - sx), abs(int(pos[1]) - sy))

    best, best_distance = None, distance(here)
    for action in actions:
        path = getattr(action, 'move_path', None)
        if getattr(action, 'action_type', None) != 'move' or not path or len(path) < 2:
            continue
        d = distance(path[-1])
        if d > best_distance:
            best, best_distance = action, d
    return best


_TURN_RESOURCES = ('action', 'bonus_action', 'movement')


def snapshot_turn_resources(battle, entity):
    if battle is None or entity is None or not getattr(entity, 'attributes', {}).get('frightened_by'):
        return None
    state = battle.entity_state_for(entity)
    if not state:
        return None
    return {key: state.get(key, 0) for key in _TURN_RESOURCES}


def enforce_action_limit(battle, entity, before):
    """Spending one of move/action/bonus action forfeits the other two."""
    if before is None or not has_action_limit(entity):
        return
    state = battle.entity_state_for(entity)
    if not state:
        return
    spent = [key for key in _TURN_RESOURCES if (state.get(key, 0) or 0) < (before.get(key, 0) or 0)]
    if not spent:
        return
    for key in _TURN_RESOURCES:
        if key != spent[0]:
            state[key] = 0
