"""Scripted force barriers — reusable Wall of Force rings.

``raise_barriers`` encloses each faction group (or an explicit entity set, or
a point shape) in an impassable shell built from the SRD Wall of Force
objects (``natural20.spell.objects.wall_of_force``), with a round-based
duration. The default shape is a ``ring``: the hollow rectangle outside the
enclosed members' bounding box, kept ``padding_ft`` (default 5 ft, one square)
of empty floor clear around the group so creatures have room around them.
``margin`` overrides that with a raw square offset (1 = wall directly
adjacent). ``cube`` / ``sphere`` / ``dome`` / ``wall`` reuse the spell's own
shape math centered on the group's centroid.

``ScriptedBarrierZone`` differs from the spell's zone in two ways: it has no
owner (nobody concentrates on it), and it burns out when the battle ends
(``combat_only`` semantics), so a barrier never leaks into exploration.
"""

from __future__ import annotations

import math
from typing import Iterable, List, Optional, Tuple

from natural20.environment_zones import register_persistent_zone
from natural20.spell.objects.wall_of_force import (
    WALL_HEIGHT_FT,
    WallOfForceTile,
    WallOfForceZone,
    wall_of_force_squares,
)

_POINT_SHAPES = ('cube', 'sphere', 'dome', 'wall', 'wall_ns')


class ScriptedBarrierZone(WallOfForceZone):
    """A Wall of Force barrier created by a battle script (no caster)."""

    __slots__ = ('map_name',)

    def __init__(self, battle, battle_map, squares, *, shape: str = 'ring',
                 center: Tuple[int, int] = (0, 0),
                 height_ft: int = WALL_HEIGHT_FT,
                 duration_rounds: Optional[int] = 1):
        super().__init__(
            None, battle, battle_map, squares, None,
            shape=shape,
            center=center,
            height_ft=height_ft,
            duration_rounds=(int(duration_rounds)
                             if duration_rounds is not None else 100),
        )
        self.map_name = getattr(battle_map, 'name', None)
        # Player-round semantics: a barrier raised during player round 1
        # (battle.round == 0) with duration_rounds: 1 drops at the start of
        # player round 2, so undo the base spell-cast alignment by one.
        if battle is not None and duration_rounds is not None:
            self.expiration_round = (battle.current_round()
                                     + max(1, int(duration_rounds)) - 1)

    def expired(self) -> bool:
        if self.battle is None:
            # The scripted battle ended; demotion to environment ticking ends
            # the barrier too.
            return True
        return super().expired()

    def relink(self, session, map_list):
        if self.map is None and map_list:
            for m in map_list:
                if getattr(m, 'name', None) == self.map_name:
                    self.map = m
                    break
        self._square_set = {tuple(s) for s in (self.squares or [])}


def bounding_ring_squares(battle_map, positions, margin: int = 1) -> List[Tuple[int, int]]:
    """Hollow rectangle hugging the bounding box of ``positions`` + ``margin``."""
    if not positions:
        return []
    xs = [int(p[0]) for p in positions]
    ys = [int(p[1]) for p in positions]
    w, h = battle_map.size
    x0 = max(0, min(xs) - margin)
    x1 = min(w - 1, max(xs) + margin)
    y0 = max(0, min(ys) - margin)
    y1 = min(h - 1, max(ys) + margin)
    squares: List[Tuple[int, int]] = []
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            if x in (x0, x1) or y in (y0, y1):
                squares.append((x, y))
    return squares


def _centroid(positions: Iterable[Tuple[int, int]]) -> Tuple[int, int]:
    pts = [(int(p[0]), int(p[1])) for p in positions]
    if not pts:
        return (0, 0)
    return (round(sum(p[0] for p in pts) / len(pts)),
            round(sum(p[1] for p in pts) / len(pts)))


def _is_creature(entity) -> bool:
    try:
        return not (entity is None or getattr(entity, 'object', lambda: False)())
    except Exception:
        return False


def _alive(entity) -> bool:
    try:
        return not entity.dead()
    except Exception:
        return True


def group_clusters(battle, groups_filter=None) -> List[Tuple[str, List]]:
    """(group name, living members) for every battle group (optionally filtered)."""
    wanted = None
    if groups_filter:
        wanted = {str(g).lower() for g in groups_filter}
    clusters = []
    for name, members in (getattr(battle, 'groups', None) or {}).items():
        if wanted is not None and str(name).lower() not in wanted:
            continue
        living = [e for e in list(members or []) if _is_creature(e) and _alive(e)]
        if living:
            clusters.append((str(name), living))
    return clusters


def _free_interior_square(battle_map, entities, x0, y0, x1, y1, battle=None,
                          mover=None):
    """Nearest unoccupied, passable square strictly inside a ring."""
    candidates = []
    for x in range(x0 + 1, x1):
        for y in range(y0 + 1, y1):
            candidates.append((x, y))
    if not candidates:
        return None
    anchors = []
    for ent in entities:
        pos = battle_map.entities.get(ent)
        if pos is not None:
            anchors.append((int(pos[0]), int(pos[1])))
    if not anchors:
        anchors = [candidates[0]]
    candidates.sort(key=lambda c: min(max(abs(c[0] - a[0]), abs(c[1] - a[1]))
                                      for a in anchors))
    probe = mover if mover is not None else (entities[0] if entities else None)
    for (x, y) in candidates:
        if battle_map.entity_at(x, y) is not None:
            continue
        if probe is not None:
            try:
                if not battle_map.passable(probe, x, y, battle):
                    continue
            except Exception:
                pass
        return (x, y)
    return None


def _fit_size_ft(battle_map, positions, margin: int) -> int:
    xs = [int(p[0]) for p in positions]
    ys = [int(p[1]) for p in positions]
    span = max(max(xs) - min(xs), max(ys) - min(ys)) + 1 + 2 * margin
    return max(10, span * int(battle_map.feet_per_grid))


def _enclose_cluster(battle, battle_map, session, members, spec,
                     positions=None) -> Optional[object]:
    """Raise one barrier around ``members`` (or explicit ``positions``)."""
    if positions is None:
        positions = []
        for member in members:
            pos = battle_map.entities.get(member)
            if pos is not None:
                positions.append((int(pos[0]), int(pos[1])))
    if not positions:
        return None

    shape = str(spec.get('shape') or 'ring')
    feet_per_grid = int(getattr(battle_map, 'feet_per_grid', 5) or 5)
    if spec.get('margin') is not None:
        # Raw authored offset: squares between the members' bounding box and
        # the wall (1 = the wall sits directly adjacent).
        margin = int(spec.get('margin') or 1)
    else:
        # Default: keep ``padding_ft`` (default 5 ft) of empty floor between
        # the members and the wall, so PCs have room around them.
        padding_ft = float(spec.get('padding_ft', 5) or 0)
        margin = 1 + math.ceil(max(0.0, padding_ft) / feet_per_grid)
    height_ft = float(spec.get('height_ft', WALL_HEIGHT_FT) or WALL_HEIGHT_FT)
    duration_rounds = spec.get('duration_rounds', 1)
    center = _centroid(positions)

    point_shape = shape in _POINT_SHAPES
    if point_shape:
        size_ft = int(spec.get('size_ft') or 0) or _fit_size_ft(battle_map, positions, margin)
        if shape in ('dome', 'sphere'):
            squares = wall_of_force_squares(
                battle_map, center, 'sphere',
                sphere_radius_ft=max(5, size_ft // 2))
        elif shape == 'cube':
            squares = wall_of_force_squares(
                battle_map, center, 'cube', cube_side_ft=size_ft)
        elif shape == 'wall_ns':
            squares = wall_of_force_squares(
                battle_map, center, 'wall_ns', wall_length_ft=size_ft)
        else:
            squares = wall_of_force_squares(
                battle_map, center, 'wall', wall_length_ft=size_ft)
    else:
        squares = bounding_ring_squares(battle_map, positions, margin)
    if not squares:
        return None

    # SRD displacement: a creature caught in the wall is pushed to one side.
    # Ring barriers push *inside* the enclosure; a square whose occupant
    # cannot be displaced is left open rather than trapping it.
    if not point_shape:
        xs = [int(s[0]) for s in squares]
        ys = [int(s[1]) for s in squares]
        rx0, rx1, ry0, ry1 = min(xs), max(xs), min(ys), max(ys)
    else:
        rx0 = rx1 = ry0 = ry1 = None

    kept: List[Tuple[int, int]] = []
    for sq in squares:
        occupant = battle_map.entity_at(sq[0], sq[1])
        if occupant is not None and _is_creature(occupant) and _alive(occupant):
            dest = None
            if rx0 is not None:
                dest = _free_interior_square(
                    battle_map, list(members) + [occupant], rx0, ry0, rx1, ry1,
                    battle=battle, mover=occupant)
            if dest is None:
                continue  # leave this wall segment open rather than trap it
            battle_map.forced_move_to(occupant, dest[0], dest[1], battle,
                                      source=None, cause='a force barrier')
        kept.append(tuple(sq))
    if not kept:
        return None

    zone = ScriptedBarrierZone(
        battle, battle_map, kept,
        shape=shape if point_shape else 'ring',
        center=center,
        height_ft=height_ft,
        duration_rounds=duration_rounds,
    )
    for pos in kept:
        tile = WallOfForceTile(session, battle_map, None, zone,
                               height_ft=height_ft)
        battle_map.place_object(tile, pos[0], pos[1])
        zone._tile_objects.append(tile)
    register_persistent_zone(zone, battle)
    return zone


def raise_barriers(battle, battle_map, spec: dict, session=None) -> List:
    """Raise one force barrier per cluster selected by ``spec``.

    ``spec`` (plain dict)::

        around: groups          # groups | entities | center
        groups: [a, b]          # optional filter when around: groups
        entities: [uid, ...]    # when around: entities
        center: [x, y]          # when around: center (needs a point shape)
        shape: ring             # ring | cube | sphere/dome | wall | wall_ns
        padding_ft: 5           # ring: empty floor kept around the members
        margin: 2               # ring: raw square offset (overrides padding_ft)
        size_ft: 30             # explicit size for cube/sphere/wall shapes
        height_ft: 10
        duration_rounds: 1
    """
    if battle is None or battle_map is None:
        return []
    session = session or getattr(battle, 'session', None)
    spec = dict(spec or {})
    around = str(spec.get('around') or 'groups')

    if around == 'center':
        center = spec.get('center')
        if not center:
            return []
        zone = _enclose_cluster(battle, battle_map, session, [], spec,
                                positions=[(int(center[0]), int(center[1]))])
        return [zone] if zone is not None else []

    if around == 'entities':
        uids = {str(u) for u in (spec.get('entities') or [])}
        members = [e for e in list(battle.entities.keys())
                   if str(getattr(e, 'entity_uid', '') or '') in uids
                   and _is_creature(e) and _alive(e)]
        clusters = [('entities', members)] if members else []
    else:
        clusters = group_clusters(battle, spec.get('groups'))

    zones = []
    for _name, members in clusters:
        zone = _enclose_cluster(battle, battle_map, session, members, spec)
        if zone is not None:
            zones.append(zone)
    return zones
