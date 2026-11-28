# Map elevation and depression (cliffs, pits, ramps)

Every map square carries a **surface elevation in feet** relative to the
map baseline (`0`) — feet are the standard D&D grid unit. Positive values
are raised ground (plateaus, mesas,
battlements); negative values are depressions (pits, trenches, moats). This
drives D&D 5e uneven-ground navigation, line of sight, lighting, range and
falling, and renders in both the 2D VTT (contour lines) and the 3D client
(extruded stepped terrain).

Engine rules: `natural20/utils/elevation.py` (pure) + `natural20/map.py`
hooks + `natural20/utils/elevation_falls.py` (stepping off cliff faces).
Tests: `tests/test_elevation.py`.

## Authoring (map YAML)

```yaml
name: Cliff Pass
map:
  base:                       # glyphs as usual
    - ....R....
    - ..........
    ...
  elevation:                  # rows like map.base rows (row index = y), feet
    - 0 0 0 0 0 6 6 6 6 6
    - 0 0 0 0 0 6 6 6 6 6
    - -10 -10 0 0 0 6 6 6 6 6  # a 10 ft pit in the lower-left
  elevation_step_ft: 2        # optional "one step" threshold (default 2 ft)
  elevation_max_climb_ft: 15  # optional steeper-than-this = sheer (default 15 ft)
  elevation_block_los: true   # optional: high ground blocks sight/light (default true)
  elevation_light_height_ft: 3  # assumed height of a light above its square
legend:
  R: {name: Ramp, type: ramp} # bundled ramp/stairs object types
```

- The engine authors, stores and transmits everything in **feet**. Legacy
  `elevation_step_m` / `elevation_max_climb_m` / `elevation_light_height_m`
  keys are still accepted and converted (see `elevation.legacy_feet`), but
  the `map.elevation` grid itself is always feet.
- **Paint groups** — instead of (or on top of) the grid, `map.elevation_regions`
  applies a list of shapes in order (later entries win), so raising a plateau
  or digging a pit is one entry, not one number per square:

  ```yaml
  map:
    elevation:                      # optional base grid (see above)
      - 0 0 0 0 0 6 6 6 6 6
    elevation_regions:
      - {shape: rect, x: 15, y: 10, width: 4, height: 4, elevation: -5}
      - {shape: circle, cx: 8, cy: 8, radius: 3, raise: 10}
      - {shape: polygon, points: [[0,0],[10,0],[10,6]], elevation: 6}
  ```

  - `shape: rect` (`rectangle`/`box`): `x`, `y`, `width`, `height` in cells.
  - `shape: circle` (`disc`): `cx`, `cy`, `radius` in cell units; a cell is
    inside when its **center** is within the radius.
  - `shape: polygon` (`poly`): `points: [[x, y], ...]` in cell-corner
    coordinates (points close automatically); a cell is inside when its center
    is inside the outline — even-odd rule, so non-convex outlines work.
  - Value: `elevation: <ft>` (absolute) or `raise:` / `lower: <ft>` (delta on
    top of what previous entries left; negatives fine, `lower` digs pits).
  - The shapes are baked into the per-square grid at map load, so rules,
    contours, 3D extrusion and save/load see the same per-square data.
    (`user_levels/dnd_pvp/maps/start.yml` carves its lava pit with one `rect`.)
- **Individual tiles** — `map.elevation_overrides` sets single squares
  **after** the grid rows and every paint group, so an individual tile-level
  setting always prevails over a group-level one:

  ```yaml
  map:
    elevation_regions:
      - {shape: rect, x: 15, y: 10, width: 4, height: 4, elevation: 10}
    elevation_overrides:          # these squares are NOT 10 ft
      - {x: 16, y: 11, elevation: 0}
      - {x: 16, y: 12, elevation: -4}
  ```

  Parsed by `elevation.elevation_override_entries`; out-of-bounds and
  malformed entries are ignored.
- Edit mode: the **Elevation panel** edits the group layer and the
  individual-tile layer separately (see "Editing elevation (edit mode)"
  below). The bundled `ramp` and `stairs` object types are also placeable from
  the object catalog, and layer-placement property overrides can carry
  `elevation` / `ramp` / `falls` / `climbable` per square.
- A square's elevation is the **maximum** of the grid value and any object
  `elevation: <feet>` property on it (legend entries or edit-mode layer
  placements can carry `elevation`, `ramp: true`, `stairs: true`,
  `climbable: false`, `falls: true`).

## 5e rules implemented

| Situation | Rule (PHB "Moving Around", "Going Down", falling) |
|---|---|
| Height difference ≤ one step (`elevation_step_ft`, default 2 ft) | ordinary ground, no cost |
| Bigger difference | **climbing**: the step costs double *and* 1 extra foot per foot climbed (`climb_cost_grids = up_ft / feet_per_grid`); a creature with `speed_climb` (`Entity.climb_speed()`) pays `up_ft / climb_speed` instead |
| Difference > `elevation_max_climb_ft` (default 15 ft) | sheer cliff/pit wall: **blocked** on foot (passability + A*). Detour, fly, climb speed does not help a *sheer* wall only via authored `climbable` faces — raise the cap or add a ramp |
| `ramp: true` / `stairs: true` square (bundled `ramp`/`stairs` object types) | edges at any height difference are walkable, no climb surcharge (graded) |
| `climbable: false` on either side | climbing edges become sheer (smooth wall) |
| `falls: true` on either side | stepping **down** that edge is allowed but is a fall: 1d6 per 10 ft (capped 20d6, `elevation_fall_die`) + prone (`elevation_falls.apply_step_fall`, wired from `MoveAction`) |
| Jumping | a blocked edge with a ledge ≤ 5 ft up is **jumpable** (`Map.jump_required` / `elevation_jumpable_edge`); jumps down a cliff are a controlled descent (no fall damage). Manual jumps from the VTT (`manual_jump`) cross any edge within the jump-distance budget |
| Flying | ignores all ground elevation edges (free) |
| Pushed / shoved / blown (shove, Thunderwave, Repelling Blast, Gust, charge) | a creature **can** be forced off a ledge; the descent is resolved as a fall at the end of the push (`Map.forced_move_to` → `elevation_falls.forced_move_fall`). Being forced **up** a sheer face is refused (`elevation.forced_move_edge_blocks`) |
| Range on a grid | vertical distance counts like horizontal (DMG): `Map.distance`/`distance_to_square` add `ceil(dz_ft / feet_per_grid)` (max, Chebyshev) |
| Line of sight | intervening squares whose surface stands above the sight ray block it (`terrain_blocks_ray`; endpoint heights from `Entity.sight_elevation_ft` via `sight_heights=(from_h, to_h)`, default 3 ft); disable per map with `elevation_block_los: false` |
| Lighting | same ray model in `Map.light_in_sight`, so high ground shadows pits/valleys (lights assumed `elevation_light_height_ft` above their square); works for baked `light_map` lights **and** dynamic emitters (torch-bearing creatures) |
| Entity elevation | `Entity.floor_elevation_ft()` = stack floor + per-square terrain elevation (non-stack maps), feeding `elevation_ft()` / `world_position()` / 3D LOS |

Jumps onto ledges ≤5 ft high, climb costs and the blocked-edge bits all flow
through the shared pathfinding stack: `compute_actual_moves` (server truth),
`PathCompute.base_move_cost` (A*), and `build_pathfinding_snapshot` +
`SnapshotPathCompute` + `webapp/static/path_compute.js` (client mirror).

### Flight and jumping vs elevation

- **Flight ignores ground elevation**: every edge rule (`edge_traverse`,
  passability, A* cost, pushes via `Entity._push_step_ok`) consults
  `entity.is_flying()`, so any source of flight bypasses cliffs/pits and
  pays zero climb cost. Movement speed switches to `Entity.fly_speed()`.
- **Sources of flight that all work**: innate `speed_fly` (NPCs get
  `flying = True` at load; PCs via YAML), the **Fly spell**
  (`natural20/spell/fly_spell.py` — grants a `fly_speed` effect
  (YAML `fly_speed: 60`), the `flying` status and `Entity.fly()`;
  concentration/expiry/dismiss lands the target), Gaseous Form, Wind Walk,
  Elixir-of-Flight-style consumables (`effect_consumable` `fly_speed` buff),
  and **beast forms**: Wild Shape / Polymorph on PCs overlay the beast's
  `speed_fly`/`speed_climb`/`speed_swim` movement modes and set the flying
  flag (`natural20/entity_class/wild_shape.py`); Polymorph on NPCs does the
  same (`natural20/utils/polymorph.py`).
- **Landing / losing flight**: `Entity.is_flying()` auto-lands a granted
  flyer when its fly speed lapses (duration expiry), and `FlyEffect.dismiss`
  / `GaseousFormEffect.dismiss` (also Wind Walk) / wild-shape `revert` /
  `polymorph.revert` clear the flag explicitly. In every one of those cases a
  creature that was still **aloft** falls from its hover altitude rather than
  landing gently (SRD Fly: "When the spell ends, the target falls if it is
  still aloft, unless it can stop the fall") — see "Falling" below.
- **Jumping**: a blocked elevation edge with a ledge ≤ 5 ft up is auto-
  jumpable (`jump_required` → `elevation_jumpable_edge`); jump steps skip the
  climb surcharge and elevation passability. Manual VTT jumps
  (`manual_jump` on `MoveAction`) cross any edges — including deep pits —
  within the jump-distance budget (run-up grants the long jump). Jumped
  squares are controlled descents: `MoveAction.elevation_fall_steps`
  excludes them, so only *walked* `falls: true` steps take 1d6/10 ft + prone.

Tests: `tests/test_elevation.py::ElevationFlightAndJump` (Fly spell cast /
dismiss / expiry, innate flyer over a pit, flying beast form over a sheer
wall, jump onto a low ledge, manual jump over a chasm without falling).

### Hover altitude (flyers rising / descending)

Flying creatures change *how high they hover* as part of movement:

- **State**: `Entity.altitude_ft` (feet above the current square's floor;
  0 = touching the ground but still airborne). `Entity.elevation_ft()` =
  floor elevation + altitude, so LOS, light, map-stack LOS and
  `world_position()` all follow automatically. Persisted with the entity
  (`to_dict` keys `flying` / `altitude_ft`; a saved flyer that can no
  longer fly loads grounded at 0).
- **Cost**: 1 foot of flying movement per foot up or down
  (`natural20/utils/elevation.hover_altitude`, clamped to
  `[0, MAX_HOVER_CEILING_FT]` and to the movement left, so the UI stepper
  can be spammed; out of combat it is free).
- **Actions**:
  - `FlyAltitudeAction` (`natural20/actions/fly_altitude_action.py`,
    action type `fly_altitude`, absolute `altitude_ft`) — hover up/down
    in place; emits the `fly_altitude` event and spends movement.
  - `MoveAction.target_altitude_ft` (web `/action` `altitude_ft` opt; MCP
    `actions.move` `altitude_ft`) — hover at the end of a move; the
    vertical leg is reserved from the same movement budget, so a short
    budget clamps the climb (or the path) instead of failing.
  - Web: `POST /action {"action": "FlyAltitudeAction", "opts":
    {"altitude_ft": N}}` (400 for grounded creatures / missing altitude);
    MCP: `actions.execute` with `opts.altitude_ft`.
- **2D VTT**: hovering tokens render an `⇧ N ft` badge (`altitude-badge`);
  the POV flyer's token gets a stepper dock (`altitude-stepper`: ▼10 ▼ +5
  +10 Land) wired in `engine.js`. Rendered flyer tiles carry
  `data-flying`/`data-altitude-ft` so local pathfinding keeps
  `data-pov-flying` in sync (flyers ignore elevation edges in the A*
  mirror).
- **3D VTT**: `map_state` entities carry `altitude_ft`;
  `tokenBaseY` lifts flyer tokens to their real altitude (minimum hover
  clearance kept), the ground shadow stays on the surface, and a Hover
  dock (−10 −5 / +5 +10 / Land) posts `FlyAltitudeAction`
  (`client-3d/src/main.js`, `index_3d.html`).

Tests: `tests/test_elevation.py::HoverAltitude` (rules, action cost /
clamping, move + hover budget, save/load round trip, renderer fields),
`n20-webapp/tests/webapp/test_hover_altitude_route.py` (routes),
`client-3d/src/scene/tokens.test.js` (hover lift).

### Falling (shoved off a cliff, and a flyer losing flight)

**One authority**: `natural20/utils/elevation_falls.py`. Every fall in the
engine — walked off a cliff, forced off one, or a flyer coming down — goes
through `apply_fall()`, which implements the PHB text:

> "At the end of a fall, a creature takes 1d6 bludgeoning damage for every 10
> feet it fell, to a maximum of 20d6. The creature lands prone, unless it
> avoids taking damage from the fall."

So the dice come from `elevation.elevation_fall_die(feet)` (1d6/10 ft,
capped at 20d6) and the **prone only happens when damage was actually taken**
(a 5 ft drop neither damages nor pronos).

| How it starts | Entry point | Notes |
|---|---|---|
| Walking over a `falls: true` cliff face | `apply_step_fall` (from `MoveAction`) | feet = `Map.elevation_step_fall_ft` |
| Shove / Thunderwave / Repelling Blast / Gust / charge push / weapon-mastery push | `Map.forced_move_to(...)` → `forced_move_fall` | every forced-move site calls `Map.forced_move_to` instead of `Map.move_to`: it records the origin square, moves, then resolves the **net descent** (origin elevation − landing elevation) |
| Forced movement vs edges | `Entity._push_step_ok` + `elevation.forced_move_edge_blocks` | a creature **can** be shoved off a ledge (the descent is allowed and resolved), but cannot be forced **up** a wall it could not climb |
| A granted flight ends (Fly / Gaseous Form / Wind Walk / elixir, dispelled or expired) | `Entity.fall_if_airborne` → `flight_lost_fall` | SRD Fly: "When the spell ends, the target falls if it is still aloft, unless it can stop the fall". Wired in `FlyEffect.dismiss`, `GaseousFormEffect.dismiss` (also Wind Walk), the `Entity.is_flying()` expiry safety net, and both beast-form reverts (`wild_shape.revert`, `polymorph.revert`). The drop is from `Entity.altitude_ft` |
| A flyer is knocked prone / incapacitated in mid-air | `Entity.do_prone` / `make_unconscious` / `check_airborne` → `incapacitated_fall` | PHB flying movement: "If a flying creature is knocked prone, has its speed reduced to 0, or is otherwise deprived of the ability to move, the creature falls, unless it has the ability to hover or it is being held aloft by magic, such as by the fly spell". `Entity.check_airborne()` also runs from `Entity.reset_turn`, so sleep / stun / paralysis applied on someone else's turn drops the flyer before it acts |
| Something carrying a creature aloft lets go | `drop_from_above` | helper for grapple-carriers / aerial mounts |

Mitigations honored inside `apply_fall`:

- **`feather_fall` status** (reaction spell, `natural20/spell/utility_spells.py`):
  the creature drifts down — no damage, therefore **not** prone.
- **YAML `glide: true` / `glide: {fall_reduction_ft: N}`** (creature or race
  properties, `map_stack_descent.glide_reduction_ft`): subtracted from the
  distance before dice are rolled, and it does not work while incapacitated.
- **YAML `hover: true`** (SRD "fly 50 ft. (**hover**)"): the creature is not
  dropped out of the air by being knocked prone / incapacitated — only by
  *losing its flying speed*. Set on the SRD `specter` and `animated_broom`;
  read by `elevation_falls.can_hover` from `properties` / `race_properties`.
- **Held aloft by magic** (`entity._granted_flight`, i.e. Fly / Gaseous Form /
  Wind Walk / elixir): prone and incapacitation do **not** drop it (PHB
  wording), but the spell *ending* does.
- **Still flying**: a flyer shoved into a pit descends under control
  (no dice), and a flyer whose *extra* granted speed ends while it has its own
  `speed_fly` stays up.

Console lines (`event: console`) name the cause ("X is shoved off a ledge and
falls 30 ft, lands prone."), and the damage itself is logged by
`map_stack_movement._apply_fall_damage` as bludgeoning with the die rolled, so
the combat log and the DM summaries stay consistent.

Tests: `tests/test_falling.py` (dice scale/cap, shove over a 30 ft ledge with
damage + prone, upward pushes still blocked, level/short drops harmless, a
shoved flyer descending under control, Feather Fall and glide mitigation,
`falls: true` walked steps, unconscious/prone/stunned flyers falling, the
`hover:` and held-aloft-by-magic exemptions, Fly-spell expiry dropping the
target).

## Editing elevation (edit mode)

Campaign edit mode (DM: VTT menu → Edit mode) gets an **Elevation panel**
(`webapp/static/map_elevation_edit.js`, docked in the left chrome column) with
the two layers managed **separately**:

- **Groups tab** — the `map.elevation_regions` paint groups. `+ Rect` /
  `+ Circle` are two-corner clicks, `+ Polygon` clicks vertices then Finish.
  The value control picks *Set to (ft)* (absolute), *Raise by* or *Lower by*
  (delta). Clicking a group in the list selects it (its covered squares get
  highlighted), loads its value into the controls, and offers **Apply value**
  (update in place) / **Resize bounds** (rect + circle: re-drag the bounds,
  keep the value) / delete. The authored `map.elevation` grid rows stay a
  hand-authored YAML layer.
- **Individual tiles tab** — per-square `map.elevation_overrides`. Enter an
  elevation in feet (negative = pit), then **Paint tiles** (click, or
  click-drag a rectangle) writes overrides; **Erase override** removes them
  so the square falls back to its group value; *Clear all overrides* wipes the
  layer. Override squares carry a blue `+N′` badge while edit mode is on.

An override always wins over any group covering the same square (the engine
applies overrides last, see "Authoring" above), so the DM can raise a whole
plateau as one group and fix single tiles without touching the group.

Routes (edit blueprint, DM + edit mode only; each writes the map YAML, then
`reload_map_by_name` + `refresh_map`):

| Route | Purpose |
|---|---|
| `GET /edit/elevation` | the separately-editable layers: `grid_rows`, `regions`, `overrides`, `size` |
| `POST /edit/elevation/region` | group layer: `op=create\|update\|delete` (`region` spec, `index` for update/delete) |
| `POST /edit/elevation/tiles` | tile layer: `op=set` (`squares`, `elevation` ft), `op=clear` (`squares`), `op=clear_all` |

Server side: validation + YAML writing lives in `natural20/map_editor.py`
(`elevation_edit_state`, `normalize_elevation_region`,
`create/update/delete_elevation_region`, `set/clear_elevation_tile_overrides`);
`build_edit_overlay` also returns the current `elevation` layers so the
client re-renders its markers after every tile refresh.

Tests: `tests/test_elevation.py::ElevationTileOverrides` (precedence),
`tests/test_map_editor.py` (YAML helpers),
`n20-webapp/tests/webapp/test_elevation_edit_route.py` (routes).

## 2D VTT rendering (contour lines + movement indicators)

Rendered tiles (`natural20/web/json_renderer.py` shared_attributes) carry,
on maps with elevation:

- `elevation_ft` — surface height (feet).
- `elevation_edges` — 8-bit ring mask (bit0=N,1=NE,2=E,3=SE,4=S,5=SW,6=W,7=NW)
  of neighbors differing by more than one step (contour boundaries).
- `cliff_edges` — subset: neighbor more than one step **lower** (cliff faces).
- `ramp: true` — ramp/stairs square.

`webapp/templates/map.html` draws them with an `.elevation-overlay` element
(thin light contour lines; darker/thicker lines + inner drop-shadow on cliff
faces; radial corner arcs for diagonals), an `elevation-badge` chip
(`+6 ft` / `-5 ft`) and a dashed outline on ramp tiles. The badge only shows
on **border** squares — ones whose `elevation_edges` mask is non-empty (a
neighbor differs by more than one step) — and it is anchored to the side of
the square where that change is (`elev-n/e/s/w/ne/se/sw/nw` classes picked
from the mask), so interior tiles of a plateau or pit stay clean. CSS in
`webapp/static/styles.css`.

Movement indicators: `GET /path` adds per-step `terrain_info` keys
(`elevation: 'step'|'climb'|'blocked'`, `elevation_ft`, `climb_cost_grids`),
`destination_elevation_ft`, and `elevation_blocked: true` when a hovered
adjacent square is behind a sheer edge. `engine.js` shows
"Climb (×2 movement) · +6 ft up" / "Cliff — cannot climb" in the hover box, and
the local A* preview applies the same costs via `path_compute.js` (snapshot
fields `elevation`, `ramp`, `elevation_step_ft`, `entity.climb_speed`;
`fromTiles` reads `data-elevation` / `data-ramp`).

Terrain tooltips (`natural20/web/terrain_tooltip.py`) show the elevation and
"Ramp / Stairs".

Maps whose **background art already paints the terrain** (lava pools, spikes,
…) can hide the engine-drawn 2D overlay art while keeping the elevation
contours, via a top-level map YAML switch consumed by `JsonRenderer`
(`Map.terrain_overlay_enabled`):

```yaml
terrain_overlays:
  lava: false        # also: spike_growth, sleet_storm, wall_of_thorns
```

(`user_levels/dnd_pvp/maps/start.yml` uses this for its lava pit.)

## 3D client (`n20-webapp/client-3d/`)

`GET /map_state` `geometry` gains `elevation` (float feet, row-major
`y*width+x`, **empty array on flat maps — 3D output is then unchanged**),
`elevation_step_ft`, and `ramp_cells`.

- `geometry.js floorQuads(..., opts)` places each floor quad at its square's
  elevation **while keeping the background-texture UVs** — the map texture
  always follows the raised/lowered surface, as required.
- `geometry.js cliffFaceQuads(...)` extrudes a vertical stone face on every
  shared edge whose sides differ by more than `elevation_step_ft` (pits get
  walled in the same way; solid-wall cells are skipped so walls don't double).
- Ramp/stairs cells render a **sloped** quad (corner heights interpolated
  toward the lowest neighbor) instead of a cliff face — the map structure
  follows the ramp, and the stair fixture behavior is untouched.
- `MapScene._setupElevation` builds a height lookup; tokens, object fixtures
  and wall boxes sit on their square's surface (`_elevationY`, `elevationAt`).

## Save/load

`Map.to_dict()` snapshots `raw_elevation` (feet); `Map.from_dict` restores
it. Object-carried elevation properties ride normal object serialization.

## Cost and caching (do not regress)

Every object lookup on a map resolves UIDs through the entity registry, so the
elevation helpers must not scan squares per ray step:

- `elevation_object_index()` (`natural20/utils/elevation.py`) reads the whole
  map once per **map change** and caches the object elevation per square
  (feet), the `ramp` / `stairs` / `falls` / `climbable: false` square sets and
  the map's tallest object elevation. `square_elevation_ft`, `square_has_flag`
  and `square_climbable` read it. Invalidation uses the `ObjectsGrid` mutation
  epoch (`natural20/uid_containers.py`), bumped by the cell proxy's
  `append` / `remove` / `clear`, so placing, moving or deleting a tile rebuilds
  it (a few ms on a 40x30 map).
- `terrain_blocks_ray()` first asks `elevation_surface_max_ft()`: when the
  tallest surface anywhere is below both endpoints' eye/light height, no
  square can shadow the ray and the walk is skipped. That is the common case
  (flat maps with a few pits), and it is a pure fast path — a surface that
  does stand above the sight line still blocks (see
  `tests/test_dynamic_light_cache.py::TestManyGlowingTiles`).
- The light pass itself has a separate reach filter in
  `natural20/utils/static_light_builder.py`: an emitter whose `bright + dim`
  radius cannot reach a tile gets no ray at all. Maps authored with one
  glowing object per square (a lava field) are hundreds of emitters, and
  without this a `/update` render took seconds.

See **docs/PERFORMANCE_OPTIMIZATIONS.md** §6 for the measured numbers.

## Tests

- Engine: `python -m pytest tests/test_elevation.py -q` (rules, LOS/light
  occlusion, distance, falls, jumps, save/load, map_state payload).
- Light/elevation cost guard: `python -m pytest tests/test_dynamic_light_cache.py -q`
  (counts rays and object scans for a many-emitter lava map).
- JS cost mirror: `npx jest path_compute` (repo root).
- Webapp parity: `python -m pytest n20-webapp/tests/webapp/test_path_cost_consistency.py -q`.
- 3D: `cd n20-webapp/client-3d && npx vitest run` (elevated quads/UVs, cliff
  faces, ramps, wall offsets).
- Edit-mode elevation authoring: `tests/test_elevation.py::ElevationTileOverrides`
  (override precedence), the elevation helper tests in `tests/test_map_editor.py`,
  and `python -m pytest n20-webapp/tests/webapp/test_elevation_edit_route.py -q`.

After changing `engine.js` / `path_compute.js` / `styles.css`, regenerate
minified bundles with `npm run build:assets` (in `n20-webapp/`).

## Not covered (documented limits)

- Stacking per-square elevation with **map-stack floors** is additive in
  `floor_elevation_ft`, but stack LOS (`map_stack_los`) only uses floor
  heights, not per-square bumps.
- `falls: true` edges above 10 ft drop creatures prone + damaged when
  *walked*; jumps down are always controlled.
- **Teleports do not fall**: Misty Step, Teleport, Clouds Jaunt, teleporter
  objects and DM token drags relocate a creature without resolving a fall, so
  placing one in mid-air (over a chasm) leaves it hovering at its old
  altitude; a forced move (shove / blast) *is* resolved. The same guard keeps
  a forced move that ends on a **different map stack floor** (shaft,
  trapdoor) out of the per-square fall maths — that path resolves its own
  falls in `map_stack_movement`.
- **Feather Fall is honored, not auto-offered**: `apply_fall` skips the damage
  for anything already under the `feather_fall` status, but the fall resolves
  inside the action that caused it (the shove, the blast, the spell ending),
  so there is no reaction prompt in that instant. A DM or AI has to have the
  status up already; wiring a fall-triggered reaction window would go in
  `elevation_falls.apply_fall`.
- A creature with **no walking speed at all** but a flying speed is not
  dropped by a zero walking speed — only by losing the flying speed, being
  knocked prone, or being incapacitated (PHB flying movement). A
  **restrained** flyer (speed 0) does fall; a merely **grappled** one is
  treated as the grappler holding it, and `hover: true` covers both.
- The 2D VTT keeps the flat grid look: elevation is conveyed by contour
  lines, badges and shadows (true perspective is the 3D client's job).
