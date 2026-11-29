"""Target selectors for battle-script steps and hazards.

A selector is a small plain dict (authorable in YAML, save/load safe)::

    {kind: all}                          # every living combatant (default)
    {kind: groups, groups: [a, b]}       # members of these faction groups
    {kind: entities, entities: [uid1]}   # explicit entity_uids
    {kind: all, exclude: [uid1]}         # minus these uids
"""

from __future__ import annotations

from typing import Iterable, List


def entity_group(battle, entity):
    """The combatant's faction group (battle state, else entity metadata)."""
    try:
        state = battle.entity_state_for(entity)
        if state and state.get('group') is not None:
            return str(state['group'])
    except Exception:
        pass
    group = getattr(entity, 'group', None)
    if group is None and isinstance(getattr(entity, 'properties', None), dict):
        group = entity.properties.get('group')
    return str(group) if group is not None else None


def _is_creature(entity) -> bool:
    try:
        if getattr(entity, 'object', lambda: False)():
            return False
    except Exception:
        return False
    return True


def _selector_kind(selector: dict) -> str:
    kind = str(selector.get('kind') or '').lower()
    if kind:
        return kind
    if selector.get('groups'):
        return 'groups'
    if selector.get('entities'):
        return 'entities'
    return 'all'


def scripted_target_pool(battle, selector=None, *, include_dead: bool = False) -> List:
    """Living combatants on the battle matching ``selector``."""
    if battle is None:
        return []
    selector = selector if isinstance(selector, dict) else {}
    kind = _selector_kind(selector)

    pool: List = []
    if kind == 'groups':
        wanted = {str(g).lower() for g in (selector.get('groups') or [])}
        for group_name, members in (getattr(battle, 'groups', None) or {}).items():
            if str(group_name).lower() in wanted:
                for entity in list(members or []):
                    if entity not in pool:
                        pool.append(entity)
    elif kind == 'entities':
        wanted_uids = {str(u) for u in (selector.get('entities') or [])}
        for entity in list(battle.entities.keys()):
            if str(getattr(entity, 'entity_uid', '') or '') in wanted_uids:
                pool.append(entity)
    else:
        pool = list(getattr(battle, 'combat_order', None) or battle.entities.keys())

    exclude = {str(u) for u in (selector.get('exclude') or [])}
    out: List = []
    for entity in pool:
        if entity is None or not _is_creature(entity):
            continue
        if str(getattr(entity, 'entity_uid', '') or '') in exclude:
            continue
        try:
            if not include_dead and entity.dead():
                continue
        except Exception:
            continue
        out.append(entity)
    return out


def matches_selector(entity, selector=None, battle=None) -> bool:
    """True when a single ticking entity satisfies ``selector``."""
    if entity is None or not _is_creature(entity):
        return False
    selector = selector if isinstance(selector, dict) else {}
    kind = _selector_kind(selector)
    uid = str(getattr(entity, 'entity_uid', '') or '')
    if uid in {str(u) for u in (selector.get('exclude') or [])}:
        return False
    if kind == 'groups':
        wanted = {str(g).lower() for g in (selector.get('groups') or [])}
        return (entity_group(battle, entity) or '').lower() in wanted
    if kind == 'entities':
        return uid in {str(u) for u in (selector.get('entities') or [])}
    return True
