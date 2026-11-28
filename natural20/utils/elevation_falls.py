"""Falling: walking off a cliff, being shoved / pushed / blown off one, and a
flyer losing the ability to fly.

PHB (Falling): "At the end of a fall, a creature takes 1d6 bludgeoning damage
for every 10 feet it fell, to a maximum of 20d6. The creature lands prone,
unless it avoids taking damage from the fall."

PHB (Flying movement): "If a flying creature is knocked prone, has its speed
reduced to 0, or is otherwise deprived of the ability to move, the creature
falls, unless it has the ability to hover or it is being held aloft by magic,
such as by the fly spell." A creature that stops flying while airborne (the
Fly spell ends, an elixir runs out, it is knocked unconscious ...) therefore
drops from its hover altitude and falls by the same rule.

Mitigations already implemented in the engine and honored here:

- ``feather_fall`` status (reaction spell) — the creature drifts down: no
  damage, and therefore not prone.
- YAML ``glide: {fall_reduction_ft: N}`` (creature or race) — shortens the
  fall before dice are rolled.
- YAML ``hover: true`` (SRD "fly 60 ft. (hover)") — the creature does not drop
  when knocked prone / incapacitated in the air.
- magic-granted flight (``_granted_flight``: Fly, Gaseous Form, an elixir) —
  "held aloft by magic", so a prone/incapacitated flyer does not drop. The
  spell *ending* is a different matter, and does drop it.
- a creature that is still flying descends under control: no damage.

All of these go through :func:`apply_fall`, which is the single authority for
fall damage in the engine.
"""

from __future__ import annotations

from typing import Optional, Sequence, Tuple

from natural20.utils import elevation as elevation_rules


def _message(session, source, target, text) -> None:
    if session is None:
        return
    emitter = getattr(session, 'event_manager', None)
    if emitter is None:
        return
    emitter.received_event({
        'event': 'console',
        'source': source or target,
        'target': target,
        'message': text,
    })


def fall_feet(entity, drop_ft: float) -> float:
    """Feet actually fallen after glide mitigation (0 when glide cancels it)."""
    try:
        from natural20.map_stack_descent import glide_reduction_ft
        drop_ft = max(0.0, float(drop_ft) - glide_reduction_ft(entity))
    except Exception:
        pass
    return drop_ft


def can_hover(entity) -> bool:
    """YAML ``hover: true`` — the SRD "(hover)" flying-speed trait."""
    for props in (getattr(entity, 'properties', None) or {},
                  getattr(entity, 'race_properties', None) or {}):
        if props.get('hover'):
            return True
    return False


def held_aloft_by_magic(entity) -> bool:
    """Flying because a spell or item grants the speed (PHB: "held aloft by
    magic, such as by the fly spell") rather than by its own wings."""
    return bool(getattr(entity, '_granted_flight', False))


def is_airborne(entity) -> bool:
    """A creature currently off the surface it stands on (hovering)."""
    return float(getattr(entity, 'altitude_ft', 0.0) or 0.0) > 0.0


def apply_fall(entity, drop_ft: float, battle=None, session=None, source=None,
               cause: str = 'falls', land_prone: bool = True) -> int:
    """Resolve a ``drop_ft`` fall for ``entity``. Returns damage dealt.

    ``cause`` phrases the console line ("falls off the cliff edge", "is shoved
    off a ledge", "loses flight"). Feather Fall and glide are applied here; a
    creature that avoids the damage does not land prone (PHB).
    """
    try:
        drop_ft = float(drop_ft)
    except (TypeError, ValueError):
        return 0
    if drop_ft <= 0 or entity is None:
        return 0
    if session is None and battle is not None:
        session = getattr(battle, 'session', None)
    if session is None:
        session = getattr(entity, 'session', None)

    if entity.dead():
        # A corpse / already-dead creature just drops, harmlessly.
        if hasattr(entity, 'land'):
            entity.land()
        return 0

    fallen_ft = fall_feet(entity, drop_ft)
    die = elevation_rules.elevation_fall_die(fallen_ft)

    statuses = getattr(entity, 'statuses', None) or []
    mitigated = 'feather_fall' in statuses
    if mitigated:
        _message(session, source, entity,
                 f"{entity.name} drifts down slowly on Feather Fall and lands safely.")
        return 0
    if not die:
        # Under 10 ft: no damage, so no prone either (PHB wording).
        if fallen_ft >= elevation_rules.DEFAULT_STEP_FT:
            _message(session, source, entity,
                     f"{entity.name} {cause} {int(round(fallen_ft))} ft to the ground below.")
        return 0

    from natural20.map_stack_movement import _apply_fall_damage
    damage = _apply_fall_damage(entity, die, battle, session,
                                source=source or getattr(entity, 'source', None) or entity)

    if entity.dead():
        _message(session, source, entity,
                 f"{entity.name} {cause} {int(round(fallen_ft))} ft and is killed by the fall.")
        return damage or 0

    if land_prone and not entity.is_flying() \
            and not entity.immune_to_condition('prone'):
        if not entity.prone():
            entity.make_prone()
        _message(session, source, entity,
                 f"{entity.name} {cause} {int(round(fallen_ft))} ft, lands prone.")
    return damage or 0


def apply_step_fall(entity, battle_map, from_sq, to_sq, battle=None, session=None) -> int:
    """Apply fall damage/prone for one walked step over a ``falls: true``
    cliff edge. Returns damage dealt."""
    drop_ft = battle_map.elevation_step_fall_ft(from_sq, to_sq)
    if not drop_ft:
        return 0
    return apply_fall(entity, drop_ft, battle=battle, session=session,
                      source=getattr(entity, 'source', None) or entity,
                      cause='falls off the cliff edge')


def forced_move_fall(battle_map, entity, from_sq, to_sq, battle=None, session=None,
                     source=None, cause: str = 'is shoved') -> float:
    """Resolve the fall after a forced move (shove, Thunderwave, Repelling
    Blast, a charge, a minotaur's push) landed ``entity`` on lower ground.

    The distance is the net descent between where it stood and where it ended
    up. A creature that is still flying (it was shoved into a pit but can fly)
    descends under control, so no fall is resolved. Returns feet fallen.
    """
    if battle_map is None or entity is None or from_sq is None or to_sq is None:
        return 0.0
    if tuple(from_sq) == tuple(to_sq):
        return 0.0
    if getattr(entity, 'is_flying', lambda: False)():
        return 0.0
    if not getattr(battle_map, 'has_elevation', lambda: False)():
        return 0.0
    # A shove down a ramp or staircase is a stumble, not a fall.
    if (elevation_rules.square_is_ramped(battle_map, int(from_sq[0]), int(from_sq[1]))
            or elevation_rules.square_is_ramped(battle_map, int(to_sq[0]), int(to_sq[1]))):
        return 0.0
    try:
        high = elevation_rules.square_elevation_ft(battle_map, int(from_sq[0]), int(from_sq[1]))
        low = elevation_rules.square_elevation_ft(battle_map, int(to_sq[0]), int(to_sq[1]))
    except Exception:
        return 0.0
    drop_ft = high - low
    if drop_ft <= 0:
        return 0.0
    apply_fall(entity, drop_ft, battle=battle, session=session, source=source,
               cause=f"{cause} off a ledge and falls")
    return drop_ft


def flight_lost_fall(entity, battle=None, session=None, source=None,
                     cause: str = 'loses flight') -> float:
    """A flyer that can no longer fly drops from its hover altitude.

    Called when the speed that held it up disappears: the Fly / Gaseous Form /
    Wind Walk spell ends, an elixir runs out, the effect is dispelled, a
    beast form with wings reverts. SRD Fly: "When the spell ends, the target
    falls if it is still aloft, unless it can stop the fall" — a creature that
    still has a flying speed of its own (and can move) stays up.
    Returns feet fallen.
    """
    if entity is None:
        return 0.0
    try:
        keeps_flying = (entity.fly_speed() or 0) > 0
    except Exception:
        keeps_flying = False
    if keeps_flying:
        try:
            keeps_flying = not entity.incapacitated()
        except Exception:
            keeps_flying = False
    if keeps_flying:
        return 0.0
    drop_ft = float(getattr(entity, 'altitude_ft', 0.0) or 0.0)
    if hasattr(entity, 'land'):
        entity.land()
    if drop_ft <= 0:
        # Standing on the ground when the flight ended: nothing to drop.
        return 0.0
    apply_fall(entity, drop_ft, battle=battle, session=session, source=source,
               cause=cause)
    return drop_ft


def incapacitated_fall(entity, battle=None, session=None, source=None,
                       cause: str = 'is knocked prone in mid-air') -> float:
    """PHB flying movement: a flying creature knocked prone / incapacitated
    falls, unless it can hover or is held aloft by magic. Returns feet fallen."""
    if entity is None or not is_airborne(entity):
        return 0.0
    if not getattr(entity, 'is_flying', lambda: False)():
        return 0.0
    if can_hover(entity) or held_aloft_by_magic(entity):
        return 0.0
    drop_ft = float(getattr(entity, 'altitude_ft', 0.0) or 0.0)
    if hasattr(entity, 'land'):
        entity.land()
    apply_fall(entity, drop_ft, battle=battle, session=session, source=source,
               cause=cause)
    return drop_ft


def drop_from_above(entity, battle=None, session=None, source=None,
                    cause: str = 'is dropped') -> float:
    """Something that was holding a creature aloft let go (a grapple carrier,
    a familiar, a giant releasing its grip): the creature falls."""
    if entity is None or not is_airborne(entity):
        return 0.0
    drop_ft = float(getattr(entity, 'altitude_ft', 0.0) or 0.0)
    if hasattr(entity, 'land'):
        entity.land()
    apply_fall(entity, drop_ft, battle=battle, session=session, source=source,
               cause=cause)
    return drop_ft
