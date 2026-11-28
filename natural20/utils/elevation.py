"""Per-square map elevation and depression (terrain height in feet).

Each map square has a surface elevation in **feet** relative to the map
baseline (0) — the standard D&D grid unit. Positive values are raised ground
(plateaus, mesas, battlements); negative values are depressions (pits,
trenches, moats). This module applies the D&D 5e rules for uneven ground:

* A difference of one step or less (``elevation_step_ft``, default 2 ft) is
  ordinary ground: no special cost (PHB: a single step does not count as
  difficult terrain).
* A bigger difference is climbing: it costs 1 extra foot of movement for every
  foot of vertical movement, and its horizontal part counts as difficult
  terrain (PHB "Moving Around": climbing costs double movement). A creature
  with a climbing speed uses that speed instead.
* A difference steeper than ``max_climb_ft`` (a sheer cliff) cannot be climbed
  without a special property, and cannot be dropped down either; go around,
  fly, or jump.
* A square marked ``ramp: true`` or ``stairs: true`` (PHB "Going Down": half
  movement cost, or double for a steep ramp) connects its edges at any height:
  the height difference alone never blocks those edges.
* Stepping *down* a cliff face (an edge with ``falls: true``) is a fall:
  1d6 bludgeoning damage per 10 ft and prone.
* Line of sight and light over elevated ground: intervening high ground that
  rises above the sight ray blocks vision (same geometry model used by map
  stacks in ``map_stack_los``).

Authoring (map YAML)::

    map:
      elevation:            # rows like map.base, feet per square
        - 0 0 2 2 2
        - 0 0 2 2 0
        - -10 -10 -10 0 0
      elevation_step_ft: 2    # optional "one step" threshold
      elevation_max_climb_ft: 15

Multi-square paint groups (applied after the grid, in order) avoid writing a
number per square::

    map:
      elevation_regions:
        - {shape: rect, x: 15, y: 10, width: 4, height: 4, elevation: -5}
        - {shape: circle, cx: 8, cy: 8, radius: 3, raise: 10}
        - {shape: polygon, points: [[0,0],[10,0],[10,6]], elevation: 6}

Individual squares can override both the grid and every group (applied last,
so the individual tile level prevails; the map edit UI writes these)::

    map:
      elevation_overrides:
        - {x: 16, y: 11, elevation: 0}

Individual objects (legend glyphs / layer placements) may also carry
``elevation: <feet>``, ``ramp: true``, ``stairs: true``, ``climbable:
false`` and ``falls: true``; a square's elevation is the maximum elevation
defined for it (grid value plus any object value), so placing a "mesa" object
raises its square like the grid would.

Everything is authored and stored in feet — the standard D&D grid unit.
"""

from __future__ import annotations

from typing import Any, Optional, Sequence, Tuple

# A difference up to this counts as a plain step (PHB: one step is not
# difficult terrain).
DEFAULT_STEP_FT = 2.0
# Anything steeper than this (about 15 ft, one big cliff face) cannot simply
# be climbed or dropped down on a 5-ft grid; use ramps/stairs, flight or jumps.
DEFAULT_MAX_CLIMB_FT = 15.0
# A creature may jump onto/over a raised ledge up to this high (PHB: a long
# jump can clear a 4-foot-high obstacle) when the edge itself is too steep.
MAX_JUMP_LEDGE_FT = 5.0

STEP_FT = DEFAULT_STEP_FT


def to_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


METERS_TO_FEET = 3.28084  # kept only for legacy ``*_m`` map config keys


def legacy_feet(map_block: dict, ft_key: str, legacy_m_key: str, default_ft: float) -> float:
    """Read a feet-valued map setting; convert the old meters key if present.

    Elevation settings are authored in feet (the D&D grid unit). Maps written
    before that switch may still carry ``elevation_step_m`` /
    ``elevation_max_climb_m`` / ``elevation_light_height_m``; those are
    converted so old files keep working.
    """
    if ft_key in map_block:
        return to_float(map_block.get(ft_key))
    if legacy_m_key in map_block:
        return to_float(map_block.get(legacy_m_key)) * METERS_TO_FEET
    return float(default_ft)


def _cell_center_in_polygon(cx: float, cy: float, points: Sequence[Tuple[float, float]]) -> bool:
    """Even-odd (crossing number) point-in-polygon test.

    Polygons are authored in cell coordinates: point ``(x, y)`` is the top-left
    corner of cell ``(x, y)``, so a cell spans ``x .. x+1`` / ``y .. y+1``.
    The polygon is treated as closed (the last point joins the first).
    """
    inside = False
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        if (y1 > cy) != (y2 > cy):
            x_at = x1 + (cy - y1) * (x2 - x1) / (y2 - y1)
            if cx < x_at:
                inside = not inside
    return inside


def _region_cells(spec: dict, w: int, h: int):
    """Yield the ``(x, y)`` cells covered by one elevation region spec."""
    shape = str(spec.get('shape') or '').strip().lower()
    if shape in ('rect', 'rectangle', 'box'):
        x0 = int(to_float(spec.get('x', 0)))
        y0 = int(to_float(spec.get('y', 0)))
        width = int(to_float(spec.get('width', spec.get('w', 0))))
        height = int(to_float(spec.get('height', spec.get('h', 0))))
        for y in range(max(0, y0), min(h, y0 + height)):
            for x in range(max(0, x0), min(w, x0 + width)):
                yield x, y
        return
    if shape in ('circle', 'disc'):
        cx = to_float(spec.get('cx', spec.get('x', 0)))
        cy = to_float(spec.get('cy', spec.get('y', 0)))
        radius = to_float(spec.get('radius', spec.get('r', 0)))
        if radius <= 0:
            return
        for y in range(max(0, int(cy - radius - 1)), min(h, int(cy + radius + 2))):
            for x in range(max(0, int(cx - radius - 1)), min(w, int(cx + radius + 2))):
                dx = (x + 0.5) - cx
                dy = (y + 0.5) - cy
                if dx * dx + dy * dy <= radius * radius:
                    yield x, y
        return
    if shape in ('polygon', 'poly'):
        raw_points = spec.get('points') or spec.get('polygon') or []
        points = []
        for point in raw_points:
            if isinstance(point, str):
                parts = point.replace(',', ' ').split()
            else:
                parts = list(point)
            if len(parts) < 2:
                continue
            points.append((to_float(parts[0]), to_float(parts[1])))
        if len(points) < 3:
            return
        min_x = min(p[0] for p in points)
        max_x = max(p[0] for p in points)
        min_y = min(p[1] for p in points)
        max_y = max(p[1] for p in points)
        for y in range(max(0, int(min_y)), min(h, int(max_y) + 1)):
            for x in range(max(0, int(min_x)), min(w, int(max_x) + 1)):
                if _cell_center_in_polygon(x + 0.5, y + 0.5, points):
                    yield x, y


def apply_elevation_regions(grid, regions, size: Sequence[int]):
    """Paint ``map.elevation_regions`` groups onto a [x][y] grid.

    Regions are applied in authored order (later entries win), which lets a
    coarse shape raise a whole plateau and a following one carve a pit or
    smooth a ramp. Each region takes a ``shape``:

    * ``rect`` (or ``rectangle``/``box``): ``x``, ``y``, ``width``, ``height``
      in cells.
    * ``circle`` (or ``disc``): ``cx``, ``cy``, ``radius`` in cells (a cell is
      inside when its center is within the radius).
    * ``polygon`` (or ``poly``): ``points`` as ``[[x, y], ...]`` in cell corner
      coordinates (a cell is inside when its center is inside the outline;
      non-convex outlines work; points close automatically).

    and a target value: ``elevation`` (absolute feet), or ``raise`` / ``lower``
    (delta feet relative to the value already on the cell). Negative results
    are fine — a ``lower`` group can dig a pit below the baseline.
    """
    w, h = int(size[0]), int(size[1])
    for spec in regions or []:
        if not isinstance(spec, dict):
            continue
        cells = list(_region_cells(spec, w, h))
        if not cells:
            continue
        if 'elevation' in spec:
            value = to_float(spec.get('elevation'))
            for x, y in cells:
                grid[x][y] = value
            continue
        delta = 0.0
        if 'raise' in spec:
            delta = abs(to_float(spec.get('raise')))
        elif 'lower' in spec:
            delta = -abs(to_float(spec.get('lower')))
        if delta:
            for x, y in cells:
                grid[x][y] = grid[x][y] + delta
    return grid


def elevation_override_entries(map_block: dict):
    """Parse ``map.elevation_overrides`` into ``(x, y, feet)`` tuples.

    Individual per-tile elevation settings. They are applied **after** the
    ``map.elevation`` grid rows and every ``map.elevation_regions`` paint
    group, so an individual tile-level setting always prevails over a
    group-level one (this is what the map edit UI writes when it adjusts a
    single square inside a group). Entries are ``{x, y, elevation}``;
    malformed entries are skipped and out-of-bounds ones are ignored when
    the grid is built.
    """
    entries = []
    for entry in (map_block or {}).get('elevation_overrides') or []:
        if not isinstance(entry, dict):
            continue
        x_raw = entry.get('x')
        y_raw = entry.get('y')
        if x_raw is None or y_raw is None:
            continue
        try:
            x = int(float(x_raw))
            y = int(float(y_raw))
        except (TypeError, ValueError):
            continue
        entries.append((x, y, to_float(entry.get('elevation'))))
    return entries


def raw_elevation_grid(map_block: dict, size: Sequence[int]):
    """Parse ``map.elevation`` (rows of numbers, feet) into a [x][y] grid.

    Rows are authored like ``map.base`` rows (row index = y). Missing or
    short rows default to 0.0. ``map.elevation_regions`` (rect / circle /
    polygon paint groups, see ``apply_elevation_regions``) are then painted
    over the grid, so maps can raise plateaus or dig pits without writing a
    number per square, and finally ``map.elevation_overrides`` (individual
    squares) are applied last so tile-level settings win over the groups.
    Returns ``None`` when the map declares no elevation at all, so flat
    maps stay on the fast path.
    """
    w, h = int(size[0]), int(size[1])
    block = map_block or {}
    rows = block.get('elevation') or []
    regions = block.get('elevation_regions') or []
    overrides = elevation_override_entries(block)
    if not rows and not regions and not overrides:
        return None
    grid = [[0.0 for _ in range(h)] for _ in range(w)]
    if isinstance(rows, str):
        rows = [line for line in rows.splitlines() if line.strip()]
    for y, row in enumerate(rows):
        if y >= h:
            break
        if isinstance(row, str):
            cells = row.replace(',', ' ').split()
        else:
            cells = list(row)
        for x, cell in enumerate(cells):
            if x >= w:
                break
            try:
                grid[x][y] = float(cell)
            except (TypeError, ValueError):
                continue
    if regions:
        apply_elevation_regions(grid, regions, size)
    # Individual squares win over the grid rows and every paint group.
    for x, y, ft in overrides:
        if 0 <= x < w and 0 <= y < h:
            grid[x][y] = ft
    return grid


def elevation_grid_ft(raw_grid):
    if not raw_grid:
        return None
    return [[round(float(cell), 4) for cell in col] for col in raw_grid]


def map_has_elevation(battle_map) -> bool:
    """True when the map declares any elevation data or elevation rules."""
    return bool(getattr(battle_map, 'raw_elevation', None))


# Elevation-relevant object flags cached per map (see elevation_object_index).
_ELEVATION_FLAGS = ('ramp', 'stairs', 'falls')


def _objects_epoch(battle_map) -> int:
    """Mutation counter of the map's objects grid (0 when it has none)."""
    return int(getattr(getattr(battle_map, 'objects', None), '_epoch', 0) or 0)


def elevation_object_index(battle_map) -> dict:
    """Cached per-map view of what the placed objects contribute to elevation.

    ``{'ft': {(x, y): feet}, 'max_ft': float, 'flags': {flag: set((x, y))}}``.

    Every object lookup resolves UIDs through the entity registry, so reading
    them once per map change is far cheaper than the per-square / per-ray calls
    that line-of-sight and movement checks make (a 40x30 map with a lava field
    used to spend most of a render re-resolving the same squares). Rebuilt
    whenever the objects grid mutates.
    """
    epoch = _objects_epoch(battle_map)
    cached = getattr(battle_map, '_elevation_object_index', None)
    if cached is not None and cached.get('epoch') == epoch:
        return cached

    ft: dict = {}
    flags = {flag: set() for flag in _ELEVATION_FLAGS}
    flags['not_climbable'] = set()
    width, height = battle_map.size
    for x in range(width):
        for y in range(height):
            for obj in _objects_at(battle_map, x, y):
                props = getattr(obj, 'properties', None) or {}
                if 'elevation' in props:
                    obj_ft = to_float(props.get('elevation'))
                    if obj_ft > ft.get((x, y), 0.0):
                        ft[(x, y)] = obj_ft
                for flag in _ELEVATION_FLAGS:
                    if props.get(flag):
                        flags[flag].add((x, y))
                if props.get('climbable') is False:
                    flags['not_climbable'].add((x, y))

    index = {
        'epoch': epoch,
        'ft': ft,
        'max_ft': max(ft.values(), default=0.0),
        'flags': flags,
    }
    battle_map._elevation_object_index = index
    return index


def elevation_surface_max_ft(battle_map) -> float:
    """Highest surface elevation (grid or object feet) anywhere on the map.

    Used to skip whole ray walks: a ray only gets shadowed when some square's
    surface stands above it, so when the tallest surface on the map is still
    below both endpoints' eye/light height nothing can block.
    """
    epoch = _objects_epoch(battle_map)
    grid = getattr(battle_map, 'elevation_ft', None)
    cache = getattr(battle_map, '_elevation_surface_max', None)
    if cache is not None and cache[0] == epoch and cache[1] is grid:
        return cache[2]
    grid_max = 0.0
    if grid:
        try:
            grid_max = max(max(float(cell) for cell in col) for col in grid)
        except (TypeError, ValueError):
            grid_max = 0.0
    obj_max = elevation_object_index(battle_map)['max_ft']
    value = max(grid_max, obj_max)
    battle_map._elevation_surface_max = (epoch, grid, value)
    return value


def _objects_at(battle_map, x: int, y: int, reveal_concealed: bool = False) -> list:
    try:
        if reveal_concealed:
            return list(battle_map.objects_at(x, y, reveal_concealed=True) or [])
        return list(battle_map.objects_at(x, y) or [])
    except Exception:
        return []


def square_elevation_ft(battle_map, x: int, y: int) -> float:
    """Surface elevation of a square in feet: grid value max object values."""
    if not map_has_elevation(battle_map):
        return 0.0
    grid = getattr(battle_map, 'elevation_ft', None)
    elev = 0.0
    try:
        elev = float(grid[x][y])
    except (TypeError, IndexError, KeyError, ValueError):
        elev = 0.0
    obj_ft = elevation_object_index(battle_map)['ft'].get((x, y))
    if obj_ft is not None and obj_ft > elev:
        elev = obj_ft
    return elev


def square_has_flag(battle_map, x: int, y: int, flag: str) -> bool:
    if flag in _ELEVATION_FLAGS:
        return (x, y) in elevation_object_index(battle_map)['flags'][flag]
    for obj in _objects_at(battle_map, x, y):
        props = getattr(obj, 'properties', None) or {}
        if props.get(flag):
            return True
    return False


def square_is_ramped(battle_map, x: int, y: int) -> bool:
    """A ramp/stairs square makes its edges traversable at any height diff."""
    return square_has_flag(battle_map, x, y, 'ramp') or square_has_flag(battle_map, x, y, 'stairs')


def edge_traverse(battle_map, from_sq: Tuple[int, int], to_sq: Tuple[int, int], entity=None) -> str:
    """Classify a step between two adjacent squares.

    Returns ``'none'`` (no elevation relevance), ``'free'`` (a step small
    enough to ignore), ``'climb'`` (costs extra movement) or ``'blocked'``
    (sheer cliff wall this creature cannot pass on foot).
    """
    if not map_has_elevation(battle_map):
        return 'none'
    fx, fy = int(from_sq[0]), int(from_sq[1])
    tx, ty = int(to_sq[0]), int(to_sq[1])
    if (fx, fy) == (tx, ty):
        return 'none'
    if abs(fx - tx) > 1 or abs(fy - ty) > 1:
        return 'none'
    f_el = square_elevation_ft(battle_map, fx, fy)
    t_el = square_elevation_ft(battle_map, tx, ty)
    delta = t_el - f_el
    step_ft = getattr(battle_map, 'elevation_step_ft', STEP_FT)
    if abs(delta) <= step_ft:
        return 'free'
    # Flight ignores ground elevation entirely.
    if entity is not None and getattr(entity, 'is_flying', lambda: False)():
        return 'free'
    # Ramps and stairs: the grade makes the edge walkable at any height.
    if square_is_ramped(battle_map, tx, ty) or square_is_ramped(battle_map, fx, fy):
        return 'climb'
    # ``falls: true`` marks a cliff face you can (dangerously) step down.
    if delta < 0 and (square_has_flag(battle_map, tx, ty, 'falls')
                      or square_has_flag(battle_map, fx, fy, 'falls')):
        return 'climb'
    max_climb = getattr(battle_map, 'elevation_max_climb_ft', DEFAULT_MAX_CLIMB_FT)
    if abs(delta) > max_climb:
        return 'blocked'
    # Sheer, unclimbable wall faces.
    if not square_climbable(battle_map, tx, ty) or not square_climbable(battle_map, fx, fy):
        return 'blocked'
    return 'climb'


def square_climbable(battle_map, x: int, y: int) -> bool:
    """Climbable unless a square object explicitly says ``climbable: false``."""
    return (x, y) not in elevation_object_index(battle_map)['flags']['not_climbable']


def elevation_blocks_step(battle_map, from_sq, to_sq, entity=None) -> bool:
    return edge_traverse(battle_map, from_sq, to_sq, entity) == 'blocked'


def forced_move_edge_blocks(battle_map, from_sq, to_sq, entity=None) -> bool:
    """Does a **forced** move (shove, Thunderwave, Repelling Blast, charge
    push) fail to cross this elevation edge?

    Being forced *off* a ledge is allowed: the descent is an uncontrolled fall
    and ``elevation_falls.forced_move_fall`` resolves it where the push ends
    (docs/ELEVATION.md). Being forced *up* a wall the creature could not climb
    is not, so only upward blocked edges stop a push.
    """
    if not map_has_elevation(battle_map):
        return False
    if edge_traverse(battle_map, from_sq, to_sq, entity) != 'blocked':
        return False
    from_el = square_elevation_ft(battle_map, int(from_sq[0]), int(from_sq[1]))
    to_el = square_elevation_ft(battle_map, int(to_sq[0]), int(to_sq[1]))
    return to_el > from_el


def jumpable_elevation_edge(battle_map, entity, from_sq, to_sq) -> bool:
    """May this creature JUMP across a blocked/climb elevation edge?

    A raised ledge up to ``MAX_JUMP_LEDGE_FT`` can be jumped onto (PHB long
    jump over a 4-ft obstacle); depression walls of any climbable height can
    be jumped out of. The jump-distance budget itself is enforced by the
    normal jump machinery in ``compute_actual_moves``.
    """
    if entity is None or not map_has_elevation(battle_map):
        return False
    if getattr(entity, 'is_flying', lambda: False)():
        return False
    if edge_traverse(battle_map, from_sq, to_sq, entity) != 'blocked':
        return False
    f_el = square_elevation_ft(battle_map, *from_sq)
    t_el = square_elevation_ft(battle_map, *to_sq)
    delta = t_el - f_el
    if delta > MAX_JUMP_LEDGE_FT:
        return False
    try:
        return bool(battle_map.placeable(entity, int(to_sq[0]), int(to_sq[1])))
    except Exception:
        return False


def climb_cost_grids(battle_map, from_sq, to_sq, entity=None, climb_speed: float = 0.0,
                     flying: bool = False) -> float:
    """Extra grid-squares of movement to climb from ``from_sq`` to ``to_sq``.

    PHB: climbing costs 1 extra foot per foot of vertical movement; a climb
    speed uses that speed instead. Ramps and stairs have no vertical penalty
    (their grade is already walkable), though the edge still counts as
    difficult ground when the difference is more than one step.
    """
    if flying or not map_has_elevation(battle_map):
        return 0.0
    verdict = edge_traverse(battle_map, from_sq, to_sq, entity)
    if verdict != 'climb':
        return 0.0
    f_el = square_elevation_ft(battle_map, *from_sq)
    t_el = square_elevation_ft(battle_map, *to_sq)
    up_ft = t_el - f_el
    if up_ft <= 0:
        return 0.0
    if square_is_ramped(battle_map, *to_sq) or square_is_ramped(battle_map, *from_sq):
        return 0.0
    fpg = float(getattr(battle_map, 'feet_per_grid', 5) or 5)
    if climb_speed and climb_speed > 0:
        return up_ft / float(climb_speed)
    # 1 extra foot per foot of climbing, paid at the square's feet_per_grid.
    return up_ft / fpg


def edge_has_falls(battle_map, from_sq, to_sq) -> bool:
    """True when stepping down this edge is a fall (cliff face)."""
    verdict = edge_traverse(battle_map, from_sq, to_sq)
    if verdict != 'climb':
        return False
    f_el = square_elevation_ft(battle_map, *from_sq)
    t_el = square_elevation_ft(battle_map, *to_sq)
    if t_el >= f_el:
        return False
    return square_has_flag(battle_map, *to_sq, 'falls') or square_has_flag(battle_map, *from_sq, 'falls')


def cliff_edge_bit(battle_map, x: int, y: int, dx: int, dy: int) -> bool:
    """True when the edge from (x, y) towards (x+dx, y+dy) is a visible cliff
    face: the neighbor's surface is lower by more than one step.

    Bit order matches the 8-neighbor ring used for soft shadows:
    N, NE, E, SE, S, SW, W, NW (with N = y-1 row above).
    """
    return cliff_edges_mask(battle_map, x, y) & direction_bit(dx, dy) != 0


# Ring order: N, NE, E, SE, S, SW, W, NW
_DIRECTION_BITS = {(0, -1): 0, (1, -1): 1, (1, 0): 2, (1, 1): 3,
                   (0, 1): 4, (-1, 1): 5, (-1, 0): 6, (-1, -1): 7}


def direction_bit(dx: int, dy: int) -> int:
    return 1 << _DIRECTION_BITS.get((int(dx), int(dy)), 0)


def cliff_edges_mask(battle_map, x: int, y: int) -> int:
    """8-bit mask of directions whose neighbor is a step+ lower (cliff face)."""
    if not map_has_elevation(battle_map):
        return 0
    el = square_elevation_ft(battle_map, x, y)
    step_ft = getattr(battle_map, 'elevation_step_ft', STEP_FT)
    w, h = battle_map.size
    mask = 0
    for (dx, dy), bit in _DIRECTION_BITS.items():
        nx, ny = int(x) + dx, int(y) + dy
        if not (0 <= nx < w and 0 <= ny < h):
            continue
        n_el = square_elevation_ft(battle_map, nx, ny)
        if el - n_el > step_ft:
            mask |= 1 << bit
    return mask


def elevation_edges_mask(battle_map, x: int, y: int) -> int:
    """8-bit mask of directions whose neighbor surface differs by more than
    one step (any elevation boundary: contour line, not only cliff faces)."""
    if not map_has_elevation(battle_map):
        return 0
    el = square_elevation_ft(battle_map, x, y)
    step_ft = getattr(battle_map, 'elevation_step_ft', STEP_FT)
    w, h = battle_map.size
    mask = 0
    for (dx, dy), bit in _DIRECTION_BITS.items():
        nx, ny = int(x) + dx, int(y) + dy
        if not (0 <= nx < w and 0 <= ny < h):
            continue
        if abs(square_elevation_ft(battle_map, nx, ny) - el) > step_ft:
            mask |= 1 << bit
    return mask


def elevation_fall_die(delta_ft: float) -> str:
    """Falling damage dice for a ``delta_ft`` drop (PHB: 1d6 per 10 ft, max
    20d6), matching ``MapStack.fall_damage_die``."""
    if delta_ft <= 0:
        return ''
    dice = int(delta_ft // 10)
    if dice <= 0:
        return ''
    return f"{min(20, dice)}d6"


# ---------------------------------------------------------------------------
# Hover altitude (flying creatures rising/descending above their square)
# ---------------------------------------------------------------------------

DEFAULT_HOVER_STEP_FT = 5.0
"""Default altitude step for the VTT hover controls (one grid square)."""

MAX_HOVER_CEILING_FT = 2000.0
"""Hard ceiling for the hover-altitude action (safety clamp)."""


def hover_altitude(entity, target_ft: Any, available_ft: float | None = None) -> tuple[float, float]:
    """Resolve a flyer's new hover altitude.

    ``target_ft`` is the absolute altitude (feet above the current square's
    floor) the creature wants to hover at. Returns ``(altitude_ft, cost_ft)``:

    * Creatures that are not flying can only be on the ground: ``(0, 0)``.
    * The target is clamped to ``[0, MAX_HOVER_CEILING_FT]``.
    * Climbing up/down costs 1 foot of flying movement per foot of altitude
      (movement is not difficult terrain in the air; the flight speed simply
      pays for the vertical leg). When ``available_ft`` is given (in-combat
      movement left, feet), the change is clamped to what the creature can
      still afford, so the VTT stepper can be spammed without invalid moves.

    Never mutates the entity; the caller applies the returned altitude.
    """
    current = float(getattr(entity, 'altitude_ft', 0.0) or 0.0)
    if not (hasattr(entity, 'is_flying') and entity.is_flying()):
        return 0.0, 0.0
    try:
        target = float(target_ft)
    except (TypeError, ValueError):
        return current, 0.0
    target = max(0.0, min(MAX_HOVER_CEILING_FT, target))
    delta = target - current
    cost = abs(delta)
    if available_ft is not None and cost > available_ft:
        # Climb/descend only as far as the remaining movement allows.
        limited = current + (available_ft if delta > 0 else -available_ft)
        limited = max(0.0, limited)
        return limited, abs(limited - current)
    return target, cost


def terrain_blocks_ray(battle_map, x1: int, y1: int, x2: int, y2: int,
                       squares: Optional[Sequence[Tuple[int, int]]] = None,
                       from_height_ft: Optional[float] = None,
                       to_height_ft: Optional[float] = None) -> bool:
    """True when intervening elevated ground rises above the ray between two
    squares.

    Heights are measured from each square's surface (an entity's eye height or
    a light's flame height). A square whose surface stands taller than the ray
    at that point occludes the far side — the classic "you cannot see over the
    ridge / into the pit" case. Endpoints never block themselves.
    """
    if not map_has_elevation(battle_map):
        return False
    if squares is None:
        squares = [(x1, y1), (x2, y2)]
    # Ray height reference plane: each endpoint sits at (surface + height).
    if from_height_ft is None:
        from_height_ft = 3.0
    if to_height_ft is None:
        to_height_ft = 3.0
    start_el = square_elevation_ft(battle_map, x1, y1) + float(from_height_ft)
    end_el = square_elevation_ft(battle_map, x2, y2) + float(to_height_ft)
    n = len(squares)
    if n < 2:
        return False
    # Nothing on this map is tall enough to rise above either endpoint's eye /
    # light height, so no intermediate square can shadow the ray. This is the
    # common case (flat maps with a few pits), and it skips the whole walk.
    if elevation_surface_max_ft(battle_map) <= min(start_el, end_el):
        return False
    for i, sq in enumerate(squares):
        if i == 0 or i == n - 1:
            continue
        sx, sy = int(sq[0]), int(sq[1])
        # Only *raised* ground occludes; ray height interpolated linearly.
        t = (i / (n - 1)) if n > 1 else 0.0
        ray = start_el + (end_el - start_el) * t
        surface = square_elevation_ft(battle_map, sx, sy)
        if surface > ray:
            return True
    return False
