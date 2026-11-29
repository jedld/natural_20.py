"""The battle-script step vocabulary.

A step is one list item in a script phase (``on_battle_start``,
``on_battle_end``, a hazard's ``steps``). Both spellings work::

    - message: "The gates seal."
    - damage: {dice: 2d6, damage_type: fire, targets: {kind: groups, groups: [b]}}
    - hazard: {id: arena_burn, when: top_of_round, damage: {dice: 1d8, ...}}
    - barrier: {around: groups, duration_rounds: 1}
    - end_battle: {}

Custom campaigns (and the webapp) can register new verbs with the
:func:`script_step` decorator — keep campaign-specific verbs in campaign
code, generic verbs here (see AGENTS.md copyright rules).
"""

from __future__ import annotations

import logging
from typing import List, Optional

logger = logging.getLogger(__name__)

#: verb -> callable(ctx, payload). ``ctx`` carries battle/session/map/zone/
#: target_pool. Return values are collected by ``execute_steps``.
SCRIPT_STEPS = {}


def script_step(name: str):
    """Register a step verb implementation ``fn(ctx, payload)``."""
    def decorator(fn):
        SCRIPT_STEPS[str(name)] = fn
        return fn
    return decorator


def normalize_step(step):
    """Return ``(verb, payload)`` for one authored step."""
    if isinstance(step, str):
        return ('message', {'text': step})
    if isinstance(step, dict):
        if step.get('type'):
            verb = str(step['type'])
            payload = {k: v for k, v in step.items() if k != 'type'}
            return (verb, payload)
        for key, value in step.items():
            if key in SCRIPT_STEPS:
                if isinstance(value, dict):
                    return (key, value)
                if key == 'message':
                    return (key, {'text': str(value)})
                return (key, {})
    return (None, step)


def _console(ctx, text):
    session = ctx.get('session') or getattr(ctx.get('battle'), 'session', None)
    event_manager = getattr(session, 'event_manager', None)
    if event_manager is not None:
        event_manager.received_event({
            'event': 'console',
            'source': ctx.get('zone'),
            'message': str(text),
        })


def execute_steps(steps, *, battle, session=None, battle_map=None,
                  zone=None, target_pool: Optional[List] = None) -> List:
    """Run script steps in order. Unknown verbs are logged and skipped."""
    if not steps:
        return []
    session = session or getattr(battle, 'session', None)
    if battle_map is None and battle is not None:
        battle_map = getattr(battle, 'map', None) or (
            battle.maps[0] if getattr(battle, 'maps', None) else None)
    ctx = {'battle': battle, 'session': session, 'map': battle_map,
           'zone': zone, 'target_pool': target_pool}
    results = []
    for step in steps:
        verb, payload = normalize_step(step)
        fn = SCRIPT_STEPS.get(verb)
        if fn is None:
            logger.warning('battle script: unknown step %r', verb)
            _console(ctx, f"battle script: unknown step '{verb}'")
            continue
        try:
            results.append(fn(ctx, payload or {}))
        except Exception:
            logger.exception('battle script step %r failed', verb)
            _console(ctx, f"battle script step '{verb}' failed")
    return results


# --- built-in verbs ---------------------------------------------------------

@script_step('message')
def _message_step(ctx, payload):
    text = payload.get('text') or payload.get('message') or ''
    if text:
        _console(ctx, text)
    return None


@script_step('damage')
def _damage_step(ctx, payload):
    from natural20.scripting.damage import apply_script_damage
    from natural20.scripting.targets import scripted_target_pool
    pool = ctx.get('target_pool')
    if pool is None:
        pool = scripted_target_pool(ctx.get('battle'), payload.get('targets'))
    return apply_script_damage(
        pool,
        battle=ctx.get('battle'),
        session=ctx.get('session'),
        dice=payload.get('dice') or payload.get('damage') or '1d8',
        damage_type=payload.get('damage_type') or payload.get('type') or 'fire',
        save=payload.get('save'),
        label=payload.get('name') or payload.get('label'),
        source=ctx.get('zone'),
    )


@script_step('hazard')
def _hazard_step(ctx, payload):
    """Register a recurring :class:`BattleScriptZone` environmental effect."""
    from natural20.environment_zones import register_persistent_zone
    from natural20.scripting.zones import BattleScriptZone

    battle = ctx.get('battle')
    battle_map = ctx.get('map')
    if battle is None or battle_map is None:
        logger.warning('battle script hazard step needs a battle')
        return None
    config = dict(payload or {})
    hazard_id = config.get('id')
    if hazard_id is not None:
        for existing in list(getattr(battle, 'active_zones', []) or []):
            if (isinstance(existing, BattleScriptZone)
                    and existing.zone_id() == str(hazard_id)
                    and not existing.expired()):
                return None  # already ticking
    zone = BattleScriptZone(battle_map, config, battle=battle,
                            squares=config.get('squares'))
    register_persistent_zone(zone, battle)
    name = config.get('name') or hazard_id or 'a hazard'
    _console(ctx, f"{name} takes hold.")
    return zone


@script_step('barrier')
def _barrier_step(ctx, payload):
    from natural20.scripting.barriers import raise_barriers
    zones = raise_barriers(ctx.get('battle'), ctx.get('map'),
                           payload or {}, ctx.get('session'))
    if zones:
        _console(ctx, "A shimmering wall of force rises, sealing the parties in.")
    return zones


@script_step('end_battle')
def _end_battle_step(ctx, payload):
    battle = ctx.get('battle')
    if battle is not None:
        battle.script_end_battle = True
        _console(ctx, payload.get('message') or "The battle is over.")
    return None
