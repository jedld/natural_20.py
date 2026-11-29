"""Wall of Force — invisible magical-force barrier map objects (SRD).

SRD: an invisible wall of force, 1/4 inch thick, in any orientation: a flat
surface of up to ten 10-foot-by-10-foot panels, or a hemispherical dome /
sphere of up to 10 feet radius. On the 5 ft grid the panels become one row
of squares (``wall`` east-west / ``wall_ns`` north-south, up to 100 ft) and
the dome/sphere becomes the 4x4 ring of squares around the anchor point.

Rules implemented here:

* Nothing can physically pass through the wall: the squares are impassable
  (``passable_for`` blocks creatures below the wall's ~10 ft height; a
  hovering flyer above it can pass over). Forced moves (shoves, blasts)
  route through ``Map.passable`` and stop at the wall.
* The wall is invisible: it does not block line of sight (tiles are not
  opaque, but set ``see_own_square`` so the VTT can still show it).
* Immune to all damage: the tiles take no damage and can't be targeted.
* Can't be dispelled by dispel magic (``undispellable``), but a disintegrate
  spell destroys it instantly (``disintegrate_destroys``); both flags are
  honoured by ``natural20/utils/dispel.py`` consumers.
* The wall also extends into the Ethereal Plane — the engine does not model
  ethereal travel, so that part is documentation only.
"""
from __future__ import annotations

import math
import uuid
from typing import Iterable, List, Optional, Tuple

from natural20.spell.objects.zone_tile import ZoneTile
from natural20.spell.extensions.persistent_zone import PersistentAoEZone

WALL_LENGTH_FT = 100  # ten 10-ft panels end to end
SPHERE_RADIUS_FT = 10
CUBE_SIDE_FT = 50     # square ring of panels; slider max (YAML cube_side)
WALL_HEIGHT_FT = 10   # panels are 10 ft tall; flyers above can pass over


def wall_of_force_squares(battle_map, center, shape, *,
                          wall_length_ft: int = WALL_LENGTH_FT,
                          sphere_radius_ft: int = SPHERE_RADIUS_FT,
                          cube_side_ft: int = CUBE_SIDE_FT):
    """Grid squares of the wall shape anchored at ``center``.

    ``wall`` / ``wall_ns``: a straight wall ``wall_length_ft`` long, centered
    on the point, running east-west / north-south. ``sphere``: the shell ring
    of a dome/sphere ``sphere_radius_ft`` in radius centered on the point.
    ``cube``: a hollow square ring with an outer side of ``cube_side_ft``,
    centered on the point (the wall encloses the anchor).
    """
    cx, cy = int(center[0]), int(center[1])
    w, h = battle_map.size
    squares: List[Tuple[int, int]] = []

    def add(x, y):
        if 0 <= x < w and 0 <= y < h and (x, y) not in squares:
            squares.append((x, y))

    def ring(side):
        side = max(2, int(side))
        lo = -(side // 2)
        hi = side // 2 - 1
        for dx in range(lo, hi + 1):
            for dy in range(lo, hi + 1):
                if dx in (lo, hi) or dy in (lo, hi):
                    add(cx + dx, cy + dy)

    if shape == 'sphere':
        # 10 ft radius -> a 20 ft diameter ring: a 4x4 shell (2x2 interior).
        ring((2 * int(sphere_radius_ft)) // battle_map.feet_per_grid)
    elif shape == 'cube':
        ring(int(cube_side_ft) // battle_map.feet_per_grid)
    else:
        length = max(1, int(wall_length_ft) // battle_map.feet_per_grid)
        lo = -(length // 2)
        hi = length - length // 2 - 1
        for i in range(lo, hi + 1):
            if shape == 'wall_ns':
                add(cx, cy + i)
            else:
                add(cx + i, cy)
    return squares


def line_crosses_squares(pos1, pos2, squares: Iterable[Tuple[int, int]]) -> bool:
    """True when the straight segment pos1→pos2 passes through a square in
    ``squares`` (endpoints excluded — creatures never stand inside the wall)."""
    x1, y1 = float(pos1[0]), float(pos1[1])
    x2, y2 = float(pos2[0]), float(pos2[1])
    if not squares:
        return False
    span = max(abs(x2 - x1), abs(y2 - y1))
    if span < 1e-9:
        return False
    steps = max(2, int(math.ceil(span * 4)))
    grid = set(squares)
    for i in range(1, steps):
        t = i / steps
        cell = (int(math.floor(x1 + (x2 - x1) * t + 1e-9)),
                int(math.floor(y1 + (y2 - y1) * t + 1e-9)))
        if cell in grid:
            return True
    return False


class WallOfForceTile(ZoneTile):
    """One square of the force wall: invisible, impassable, damage-immune."""

    def __init__(self, session, battle_map, source, zone, height_ft=WALL_HEIGHT_FT):
        self.source = source
        self.zone = zone
        self._uid = f"wall_of_force_tile:{uuid.uuid4()}"
        super().__init__(
            session,
            battle_map,
            {
                'name': 'Wall of Force',
                'description': 'An invisible wall of magical force. Nothing '
                               'can physically pass through it; it is immune '
                               'to all damage.',
                'entity_uid': self._uid,
                'type': 'wall_of_force_tile',
                'passable': False,
                'placeable': True,
                'opaque': False,      # invisible: line of sight passes through
                'see_own_square': True,  # ... but the VTT marks it for players
                'targettable': False,
                'immune_to_all_damage': True,
                'wall_of_force': True,
                'height_ft': float(height_ft or WALL_HEIGHT_FT),
            },
        )

    def passable_for(self, entity, origin=None) -> bool:
        """Nothing physically passes through the wall, except a creature
        hovering above its ~10 ft height (origin-first: standing *in* a wall
        square is only possible for creatures the cast just displaced)."""
        if origin is not None:
            try:
                me = self.map.entity_or_object_pos(self)
                if me is not None and tuple(origin) == tuple(me):
                    return True
            except Exception:
                pass
        flying = getattr(entity, 'is_flying', None)
        if callable(flying) and flying():
            altitude = float(getattr(entity, 'altitude_ft', 0.0) or 0.0)
            height = float(self.properties.get('height_ft') or WALL_HEIGHT_FT)
            return altitude >= height
        return False

    def take_damage(self, *args, **kwargs):
        """Immune to all damage (SRD); only disintegrate ends the wall, and
        that path dismisses the whole zone, never damages a tile."""
        return 0

    def allow_targeting(self):
        return False


class WallOfForceEffect:
    """Concentration hook: drops the wall when dismissed."""

    def __init__(self, source, zone):
        self.source = source
        self.zone = zone

    @property
    def id(self):
        return 'wall_of_force'

    def __str__(self):
        return 'wall_of_force'

    def dismiss(self, entity, effect, opts=None):
        if self.zone is not None:
            self.zone.dismiss()


class WallOfForceZone(PersistentAoEZone):
    __slots__ = ('source', 'shape', 'center', 'height_ft',
                 'undispellable', 'disintegrate_destroys',
                 '_square_set', '_tile_objects')

    def __init__(self, source, battle, battle_map, squares, spell, *,
                 shape='wall', center=(0, 0), height_ft: int = WALL_HEIGHT_FT,
                 duration_rounds: int = 100):
        super().__init__(
            owner=source,
            battle=battle,
            map=battle_map,
            squares=squares,
            name='wall_of_force',
            shape='custom',
            duration_rounds=duration_rounds,
            concentration=True,
            spell=spell,
        )
        self.source = source
        self.shape = shape
        self.center = tuple(center)
        self.height_ft = float(height_ft or WALL_HEIGHT_FT)
        # SRD: "immune to all damage and can't be dispelled by dispel magic.
        # A disintegrate spell destroys the wall instantly."
        self.undispellable = True
        self.disintegrate_destroys = True
        self._square_set = {tuple(s) for s in squares}
        self._tile_objects = []

    def contains(self, pos):
        return tuple(pos) in self._square_set

    def blocks_line(self, pos1, pos2) -> bool:
        return line_crosses_squares(pos1, pos2, self._square_set)

    def on_dismiss(self):
        for tile in list(self._tile_objects):
            try:
                if tile in self.map.interactable_objects or tile in self.map.entities:
                    self.map.remove(tile)
            except Exception:
                pass
        self._tile_objects.clear()


# --- map-wide hooks (mirrors tiny_hut's force-dome hooks) ------------------

def force_wall_zones(battle_map) -> list:
    """Live Wall of Force zones whose tiles are placed on ``battle_map``."""
    found = []
    seen = set()
    for obj in list(getattr(battle_map, 'interactable_objects', {}) or {}):
        if not isinstance(obj, WallOfForceTile):
            continue
        zone = getattr(obj, 'zone', None)
        if zone is None or getattr(zone, '_dismissed', False):
            continue
        if id(zone) in seen:
            continue
        seen.add(id(zone))
        found.append(zone)
    return found


def force_wall_blocks_movement(battle_map, entity, from_pos, to_pos) -> bool:
    """True when the step crosses a wall of force (belt-and-braces next to
    the impassable tile squares; keeps large tokens/teleport-style callers
    honest)."""
    if from_pos is None or to_pos is None:
        return False
    from_pos = tuple(from_pos)
    to_pos = tuple(to_pos)
    if from_pos == to_pos:
        return False
    flying = getattr(entity, 'is_flying', None)
    if callable(flying) and flying():
        altitude = float(getattr(entity, 'altitude_ft', 0.0) or 0.0)
        if altitude >= WALL_HEIGHT_FT:
            return False
    for zone in force_wall_zones(battle_map):
        if zone.blocks_line(from_pos, to_pos):
            return True
    return False


def force_wall_blocks_line(battle_map, pos1, pos2) -> bool:
    """True when the straight line pos1→pos2 crosses a wall of force
    (spells and projectiles cannot physically pass through it)."""
    for zone in force_wall_zones(battle_map):
        if zone.blocks_line(pos1, pos2):
            return True
    return False
