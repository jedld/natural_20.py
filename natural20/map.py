import yaml
from natural20.yaml_loader import load_yaml
from natural20.item_library.object import Object
from natural20.utils.static_light_builder import StaticLightBuilder
from natural20.entity import Entity
from natural20.utils.movement import requires_squeeze
from natural20.item_library.common import StoneWall, Ground, StoneWallDirectional
from natural20.item_library.door_object import DoorObject, DoorObjectWall
from natural20.item_library.window_object import WindowObjectWall
from natural20.item_library.pit_trap import PitTrap
from natural20.item_library.chest import Chest
from natural20.item_library.crypt_coffin import CryptCoffin
from natural20.item_library.fireplace import Fireplace
from natural20.item_library.teleporter import Teleporter
from natural20.item_library.chasm import Chasm
from natural20.item_library.switch import Switch
from natural20.item_library.trap_door import TrapDoor
from natural20.item_library.proximity_trigger import ProximityTrigger
from natural20.item_library.room_service_buzzer import RoomServiceBuzzer
from natural20.item_library.multi_switch import MultiSwitch
from natural20.item_library.squeeze_terrain import SqueezeTerrain
from natural20.item_library.rotating_mechanism import RotatingMechanism
from natural20.item_library.lava_tile import LavaTile, build_lava_zones
from natural20.player_character import PlayerCharacter
from natural20.serializable_object import SerializableObject
from natural20.npc import Npc
from natural20.uid_containers import EntitiesUIDMap, ObjectsGrid, TokensGrid
from natural20.weapons import compute_max_weapon_range
from natural20.utils.list_utils import remove_duplicates, bresenham_line_of_sight
from natural20.utils.movement import Movement, compute_actual_moves
from natural20.utils import elevation as elevation_rules
from copy import deepcopy
from typing import List, Tuple, Set
import math
import pdb
import os
# numpy not required; use built-in max instead of np.max

class Terrain():
    def __init__(self, name, passable, movement_cost, symbol=None):
        self.name = name
        self.passable = passable
        self.movement_cost = movement_cost
        self.symbol = symbol if symbol else name[0].upper()

    def symbol(self):
        return self.symbol

def dirt():
    return Terrain("dirt", True, 1.0)

class Map(SerializableObject):
    def __init__(self, session, map_file_path, name=None, properties=None, skip_setup=False):
        self.name = name
        self.session = session
        self.terrain = {}
        self.spawn_points = {}
        # Player-agnostic spawn slots loaded from `player_spawn_points` in the
        # map YAML. Each entry: {position: [x, y], group: 'a', taken_by: None}.
        self.player_spawn_points = []
        self.area_triggers = {}
        self.map = []
        if properties:
            self.properties = properties
            self.map_file_path = None
        else:
            self.map_file_path = map_file_path
            self.properties = self.load(map_file_path)
        base = self.properties.get('map', {}).get('base', [])
        manual_map_size = self.properties.get('map', {}).get('size', None)

        if manual_map_size:
            self.size = self._coerce_map_size(manual_map_size)
        else:
            if not isinstance(base, list) or not base:
                raise ValueError(
                    f"Map {self._map_label()!r} is missing map.base ASCII rows, "
                    "and map.size is not set so dimensions cannot be inferred."
                )
            if not isinstance(base[0], str) or not base[0]:
                raise ValueError(
                    f"Map {self._map_label()!r} map.base row 0 must be a non-empty string "
                    "to infer map size."
                )
            self.size = [len(base[0]), len(base)]
        self._validate_ascii_layers()
        self.feet_per_grid = self.properties.get('grid_size', 5)
        self.base_map = []
        self.base_map_1 = []
        self.base_map_2 = []
        # UID-backed grids (initialized after size is known)
        self.objects = []
        self.tokens = []
        self.unaware_npcs = []
        # UID-backed maps for entities and interactables (keys as object, stored by uid)
        self.entities = EntitiesUIDMap(self.session)
        self.interactable_objects = EntitiesUIDMap(self.session)
        self.map_stack = None
        self.stack_floor = None
        self.legend = self.properties.get('legend', {})
        # Per-square terrain elevation in feet (0 = baseline, negative =
        # pits/depressions). See natural20/utils/elevation.py and
        # docs/ELEVATION.md. Legacy ``*_m`` map keys are still accepted and
        # converted to feet (see ``legacy_feet``).
        map_block = self.properties.get('map', {}) or {}
        self.raw_elevation = elevation_rules.raw_elevation_grid(map_block, self.size)
        self.elevation_ft = elevation_rules.elevation_grid_ft(self.raw_elevation)
        self.elevation_step_ft = elevation_rules.legacy_feet(
            map_block, 'elevation_step_ft', 'elevation_step_m',
            elevation_rules.DEFAULT_STEP_FT)
        self.elevation_max_climb_ft = elevation_rules.legacy_feet(
            map_block, 'elevation_max_climb_ft', 'elevation_max_climb_m',
            elevation_rules.DEFAULT_MAX_CLIMB_FT)
        self.elevation_block_los = map_block.get('elevation_block_los', True)
        # Assumed height of a light source above its square's surface.
        self.elevation_light_height_ft = elevation_rules.legacy_feet(
            map_block, 'elevation_light_height_ft', 'elevation_light_height_m', 3.0)
        self.linked_maps = {}
        self.image_offset_px = self.properties.get('image_offset_px', [0, 0])

        for _ in range(self.size[0]):
            row = []
            for _ in range(self.size[1]):
                row.append(None)
            self.base_map.append(row)

        for _ in range(self.size[0]):
            row = []
            for _ in range(self.size[1]):
                row.append(None)
            self.base_map_1.append(row)

        for _ in range(self.size[0]):
            row = []
            for _ in range(self.size[1]):
                row.append(None)
            self.base_map_2.append(row)

        # Objects and tokens as UID-backed grids
        self.objects = ObjectsGrid(self.session, self.size[0], self.size[1])
        self.tokens = TokensGrid(self.session, self.size[0], self.size[1])

        # Shared inventories for copy-on-write terrain (ground/water)
        self._shared_ground_inventory = {}
        self._shared_water_inventory = {}

        for cur_y, lines in enumerate(self.properties.get('map', {}).get('base', [])):
            for cur_x, c in enumerate(lines):
                if not c == '_':
                    self.base_map[cur_x][cur_y] = c

        for cur_y, lines in enumerate(self.properties.get('map', {}).get('base_1', [])):
            for cur_x, c in enumerate(lines):
                if not c == '.':
                    self.base_map_1[cur_x][cur_y] = c

        for cur_y, lines in enumerate(self.properties.get('map', {}).get('base_2', [])):
            for cur_x, c in enumerate(lines):
                if not c == '.':
                    self.base_map_2[cur_x][cur_y] = c

        if self.properties.get('map', {}).get('meta'):
            self.meta_map = [[None for _ in range(self.size[1])] for _ in range(self.size[0])]

            for cur_y, lines in enumerate(self.properties.get('map', {}).get('meta')):
                for cur_x, c in enumerate(lines):
                    self.meta_map[cur_x][cur_y] = c
        else:
            self.meta_map = None

        self._light_builder = StaticLightBuilder(self)
        self.triggers = self.properties.get('triggers', {})
        self._triggered_area_narrations = set()
        self._materialize_layer_placements_from_yaml()

        if not skip_setup:
            self._setup_objects()
            self._setup_npcs()
            self._setup_entities()
            self._trigger_after_setup()
            self._setup_hazard_zones()
        self._compute_lights()
        # Journal the per-map mutable lists for the takeback system.
        from natural20 import undo as _undo
        _undo.instrument_map(self)

    def _setup_hazard_zones(self):
        """Group placed hazard tiles (lava) into shared ticking zones.

        Each contiguous patch of identical-config lava tiles becomes one
        ``LavaZone`` registered on ``environment_zones``; battle start
        promotes it onto ``battle.active_zones`` (enter / start-of-turn
        fire damage), and exploration ticks deal the per-6-second burn.
        """
        lava_tiles = {}
        for obj, pos in list(self.interactable_objects.items()):
            if isinstance(obj, LavaTile):
                lava_tiles[(int(pos[0]), int(pos[1]))] = obj
        if lava_tiles:
            build_lava_zones(self, lava_tiles, battle=None)

    def _materialize_layer_placements_from_yaml(self) -> None:
        """Apply map.layer_placements onto grid strings and in-memory layer grids."""
        from natural20.map_editor import materialize_all_layer_placements

        map_block = self.properties.get('map') or {}
        if not isinstance(map_block, dict):
            return
        materialize_all_layer_placements(map_block)

        for layer_name, attr in (
            ('base', 'base_map'),
            ('base_1', 'base_map_1'),
            ('base_2', 'base_map_2'),
        ):
            rows = map_block.get(layer_name) or []
            grid = getattr(self, attr, None)
            if grid is None:
                continue
            for y, row in enumerate(rows):
                for x, ch in enumerate(row):
                    if x >= len(grid) or y >= len(grid[x]):
                        continue
                    if layer_name == 'base':
                        grid[x][y] = ch if ch != '_' else None
                    elif ch in ('.', ' ', '', None):
                        grid[x][y] = None
                    else:
                        grid[x][y] = ch

        meta_rows = map_block.get('meta') or []
        if self.meta_map is not None and meta_rows:
            for y, row in enumerate(meta_rows):
                for x, ch in enumerate(row):
                    if x >= len(self.meta_map) or y >= len(self.meta_map[x]):
                        continue
                    if ch in ('.', ' ', '', None):
                        self.meta_map[x][y] = None
                    else:
                        self.meta_map[x][y] = ch

    def background_image(self):
        return self.properties.get('background_image', None)

    def background_stretch(self):
        """When true the background image/video is stretched to exactly cover
        the battlefield grid (ignoring its native aspect ratio).
        YAML: ``background_stretch: true`` at the top of the map file."""
        value = self.properties.get('background_stretch', False)
        if isinstance(value, str):
            return value.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(value)

    def terrain_overlay_enabled(self, marker: str) -> bool:
        """Per-map toggle for the 2D painted terrain overlays (lava glow
        tiles, spike growth, sleet storm...). Maps whose background art
        already depicts the terrain can hide the engine-drawn overlay.

        YAML at the top of the map file::

            terrain_overlays:
              lava: false
              spike_growth: false
        """
        cfg = self.properties.get('terrain_overlays')
        if not isinstance(cfg, dict):
            return True
        value = cfg.get(marker, True)
        if isinstance(value, str):
            return value.strip().lower() not in ('0', 'false', 'no', 'off')
        return bool(value)

    def background_image_for_time_of_day(self, state) -> str | None:
        from natural20.time_of_day import resolve_map_background_image

        return resolve_map_background_image(self.properties, state)

    def apply_outdoor_ambient_illumination(self, illumination: float) -> None:
        self._light_builder.outdoor_ambient_illumination = float(illumination)
        self._compute_lights()

    def narration(self):
        """Return the narration config dict from the map YAML, or None."""
        return self.properties.get('narration', None)

    def area_narrations(self):
        """Return the list of area narration configs from the map YAML, or empty list."""
        return self.properties.get('area_narrations', [])

    def map_annotations(self):
        from natural20.map_annotations import list_map_annotations

        return list_map_annotations(self.properties)

    def map_annotation_by_id(self, annotation_id: str):
        from natural20.map_annotations import annotation_by_id

        return annotation_by_id(self.properties, annotation_id)

    def map_annotations_at(self, x: int, y: int):
        from natural20.map_annotations import annotations_at_position

        return annotations_at_position(self.properties, x, y)

    def entity_in_map_annotation(self, entity, annotation_id: str) -> bool:
        annotation = self.map_annotation_by_id(annotation_id)
        if annotation is None:
            return False
        try:
            pos = self.position_of(entity)
        except Exception:
            return False
        from natural20.map_annotations import annotation_contains_point

        return annotation_contains_point(annotation, int(pos[0]), int(pos[1]))

    def music_zones(self):
        """Return soundtrack zone configs from the map YAML."""
        return self.properties.get('music_zones', [])

    def default_soundtrack_name(self):
        """Optional map-wide ambient track when no music zone matches."""
        return self.properties.get('default_soundtrack')

    def soundtrack_for_position(self, pos_x, pos_y):
        """Resolve the ambient soundtrack name for a tile position."""
        x, y = int(pos_x), int(pos_y)
        matched = None
        best_priority = None
        for zone in self.music_zones():
            bounds = zone.get('bounds') or {}
            x1, y1 = bounds.get('x1', 0), bounds.get('y1', 0)
            x2, y2 = bounds.get('x2', 0), bounds.get('y2', 0)
            if x1 <= x <= x2 and y1 <= y <= y2:
                soundtrack = zone.get('soundtrack')
                if not soundtrack:
                    continue
                priority = zone.get('priority', 0)
                if best_priority is None or priority >= best_priority:
                    best_priority = priority
                    matched = soundtrack
        if matched:
            return matched
        return self.default_soundtrack_name()

    def check_area_narration(self, entity, pos):
        """Check if entity at pos triggers an area narration.
        Returns the narration dict if triggered, None otherwise.
        Each area narration fires at most once per entity (tracked by entity UID + area index)."""
        x, y = pos[0], pos[1]
        for idx, area in enumerate(self.area_narrations()):
            bounds = area.get('bounds', {})
            x1, y1 = bounds.get('x1', 0), bounds.get('y1', 0)
            x2, y2 = bounds.get('x2', 0), bounds.get('y2', 0)
            if x1 <= x <= x2 and y1 <= y <= y2:
                key = (entity.entity_uid, idx)
                if key not in self._triggered_area_narrations:
                    self._triggered_area_narrations.add(key)
                    return {
                        'on_enter': {
                            'title': area.get('title', ''),
                            'text': area.get('text', ''),
                            'once': area.get('once', True),
                        }
                    }
        return None

    def _map_label(self) -> str:
        if self.name:
            return str(self.name)
        if getattr(self, 'map_file_path', None):
            return str(self.map_file_path)
        return 'unknown'

    def _map_source_suffix(self) -> str:
        if getattr(self, 'map_file_path', None):
            return f" ({self.map_file_path})"
        return ''

    def _coerce_map_size(self, raw) -> list:
        if (
            not isinstance(raw, (list, tuple))
            or len(raw) != 2
        ):
            raise ValueError(
                f"Map {self._map_label()!r}{self._map_source_suffix()} "
                f"map.size must be [positive_width, positive_height], got {raw!r}."
            )
        try:
            width, height = int(raw[0]), int(raw[1])
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Map {self._map_label()!r}{self._map_source_suffix()} "
                f"map.size must be [positive_width, positive_height], got {raw!r}."
            ) from exc
        if width <= 0 or height <= 0:
            raise ValueError(
                f"Map {self._map_label()!r}{self._map_source_suffix()} "
                f"map.size must be [positive_width, positive_height], got {raw!r}."
            )
        return [width, height]

    def _validate_ascii_layers(self) -> None:
        """Fail fast with a diagnostic when ASCII rows do not match map.size."""
        map_block = self.properties.get('map') or {}
        if not isinstance(map_block, dict):
            raise ValueError(
                f"Map {self._map_label()!r}{self._map_source_suffix()} "
                "requires a 'map' mapping with ASCII layers."
            )
        width, height = self.size[0], self.size[1]
        issues = []
        base_rows = map_block.get('base') or []
        # Explicit map.size with no ASCII is allowed (empty ground). When rows
        # are present they must match [width, height] exactly.
        if base_rows:
            issues.extend(
                self._ascii_layer_issues('base', base_rows, width, height, require_exact=True)
            )
        for layer in ('base_1', 'base_2', 'meta'):
            rows = map_block.get(layer)
            if not rows:
                continue
            issues.extend(
                self._ascii_layer_issues(layer, rows, width, height, require_exact=False)
            )
        if not issues:
            return
        hint = (
            "map.size is [width, height]: width = characters per ASCII row, "
            "height = number of rows. Trim/pad the ASCII, or update map.size to match."
        )
        raise ValueError(
            f"Map {self._map_label()!r}{self._map_source_suffix()} ASCII grid does not match "
            f"declared size [{width}, {height}]:\n  "
            + "\n  ".join(issues)
            + f"\n{hint}"
        )

    def _ascii_layer_issues(
        self,
        layer_name: str,
        rows,
        width: int,
        height: int,
        *,
        require_exact: bool,
    ) -> list:
        issues = []
        if not isinstance(rows, list):
            issues.append(
                f"map.{layer_name} must be a list of strings, got {type(rows).__name__}"
            )
            return issues

        n_rows = len(rows)
        if require_exact:
            if n_rows == 0:
                issues.append(
                    f"map.{layer_name} has no rows; expected {height} "
                    f"(map.size height / y)"
                )
            elif n_rows != height:
                issues.append(
                    f"map.{layer_name} has {n_rows} rows, expected {height} "
                    f"(map.size height / y)"
                )
        elif n_rows > height:
            issues.append(
                f"map.{layer_name} has {n_rows} rows, which exceeds map.size height {height}"
            )

        string_rows = [(y, row) for y, row in enumerate(rows) if isinstance(row, str)]
        non_strings = [y for y, row in enumerate(rows) if not isinstance(row, str)]
        for y in non_strings:
            issues.append(
                f"map.{layer_name} row {y} is {type(rows[y]).__name__}, expected a string"
            )

        widths = [len(row) for _, row in string_rows]
        unique_widths = set(widths)
        if (
            string_rows
            and len(unique_widths) == 1
            and next(iter(unique_widths)) != width
            and (require_exact or next(iter(unique_widths)) > width)
        ):
            actual_w = next(iter(unique_widths))
            first_row = string_rows[0][1]
            preview = first_row if len(first_row) <= 64 else first_row[:61] + '...'
            issues.append(
                f"map.{layer_name} is {actual_w} characters wide × {len(string_rows)} rows, "
                f"but map.size is [{width}, {height}] (width × height). "
                f"Each ASCII row must be {width} characters."
            )
            issues.append(f"first row ({len(first_row)} chars): {preview!r}")
            delta = actual_w - width
            if delta == 1:
                issues.append("hint: each row has 1 extra character (often a trailing '.')")
            elif delta == -1:
                issues.append("hint: each row is 1 character short")
            return issues

        width_issues = []
        for y, row in string_rows:
            row_w = len(row)
            too_wide = row_w > width
            mismatch = require_exact and row_w != width
            if not (too_wide or mismatch):
                continue
            preview = row if len(row) <= 64 else row[:61] + '...'
            if require_exact:
                width_issues.append(
                    f"map.{layer_name} row {y} is {row_w} characters wide, "
                    f"expected {width} (map.size width / x). Preview: {preview!r}"
                )
            else:
                width_issues.append(
                    f"map.{layer_name} row {y} is {row_w} characters wide, "
                    f"which exceeds map.size width {width}. Preview: {preview!r}"
                )
        max_show = 8
        if len(width_issues) > max_show:
            issues.extend(width_issues[:max_show])
            issues.append(
                f"... and {len(width_issues) - max_show} more map.{layer_name} row-width issues"
            )
        else:
            issues.extend(width_issues)
        return issues

    def _placement_bounds_error(
        self,
        pos_x: int,
        pos_y: int,
        *,
        context: str,
        extent_x: int = 0,
        extent_y: int = 0,
    ) -> str:
        w, h = self.size[0], self.size[1]
        end_x = pos_x + extent_x
        end_y = pos_y + extent_y
        return (
            f"Map {self._map_label()!r} placement out of bounds: "
            f"tile ({pos_x}, {pos_y})"
            + (f" spanning to ({end_x}, {end_y})" if extent_x or extent_y else "")
            + f" exceeds map size {self.size} "
            f"(valid x: 0–{w - 1}, y: 0–{h - 1}). {context}"
        )

    def _ensure_in_bounds(
        self,
        pos_x: int,
        pos_y: int,
        *,
        context: str,
        extent_x: int = 0,
        extent_y: int = 0,
    ) -> None:
        w, h = self.size[0], self.size[1]
        if pos_x < 0 or pos_y < 0 or pos_x + extent_x >= w or pos_y + extent_y >= h:
            raise ValueError(
                self._placement_bounds_error(
                    pos_x,
                    pos_y,
                    context=context,
                    extent_x=extent_x,
                    extent_y=extent_y,
                )
            )

    def _describe_placement(self, token=None, object_meta=None, *, source: str = 'map') -> str:
        parts = [f"source={source}"]
        if token is not None:
            parts.append(f"token={token!r}")
        meta = object_meta if isinstance(object_meta, dict) else {}
        for key in ('name', 'type', 'entity_uid', 'label', 'sub_type'):
            value = meta.get(key)
            if value:
                parts.append(f"{key}={value!r}")
        return '; '.join(parts)

    def __iter__(self):
        """
        Make the Map class iterable.
        By default, it iterates over the entities property.
        """
        return iter(self.entities.keys())

    def _setup_entities(self):
        entity_list = self.properties.get('map', {}).get('entities', [])
        for entity_property in entity_list:
            token = entity_property.get('token', None)
            pos = entity_property.get('pos', None)
            if token is None or pos is None:
                continue
            layer_type = entity_property.get('layer', None)
            # Merge per-instance entity fields into a legend-like meta so
            # map.entities overrides (dialog, backstory, teleporter targets)
            # actually apply instead of only the shared legend entry.
            legend_meta = deepcopy(self.legend.get(token) or {})
            for key, value in entity_property.items():
                if key in {'token', 'pos', 'layer'}:
                    continue
                if key == 'overrides' and isinstance(value, dict):
                    merged_overrides = deepcopy(legend_meta.get('overrides') or {})
                    merged_overrides.update(value)
                    legend_meta['overrides'] = merged_overrides
                else:
                    legend_meta[key] = value
            if layer_type == 'object':
                object_meta = deepcopy(legend_meta)
                # Flatten overrides so Object/Teleporter get label, backstory, dialog, etc.
                overrides = object_meta.pop('overrides', None)
                if isinstance(overrides, dict):
                    object_meta.update(overrides)
                try:
                    self._setup_object_with_token(token, pos, object_meta=object_meta)
                except Exception as exc:
                    context = self._describe_placement(token, object_meta, source='map.entities')
                    raise ValueError(
                        f"Failed to place map entity on map {self._map_label()!r} at {pos}: {context}. {exc}"
                    ) from exc
            else:
                try:
                    self._add_token_to_map(token, pos, npc_meta=legend_meta)
                except Exception as exc:
                    context = self._describe_placement(token, legend_meta, source='map.entities')
                    raise ValueError(
                        f"Failed to place map entity on map {self._map_label()!r} at {pos}: {context}. {exc}"
                    ) from exc

    def invalidate_dynamic_lights(self):
        """Drop cached entity/object lighting after spawn, move, or equip."""
        builder = getattr(self, '_light_builder', None)
        if builder is not None:
            builder.invalidate_dynamic_cache()

    def _compute_lights(self):
        self._light_map = self._light_builder.build_map()
        self.invalidate_dynamic_lights()

    def _setup_objects(self):
        for pos_x in range(self.size[0]):
            for pos_y in range(self.size[1]):
                tokens = [self.base_map_2[pos_x][pos_y], self.base_map_1[pos_x][pos_y], self.base_map[pos_x][pos_y]]
                tokens = [token for token in tokens if token is not None]

                if not tokens:
                    continue

                for token in tokens:
                    if self._setup_object_with_token(token, (pos_x, pos_y)):
                        continue

    def _setup_object_with_token(self, token, pos, object_meta=None):
        pos_x, pos_y = pos
        placement = self._describe_placement(token, object_meta, source='map.tile')
        self._ensure_in_bounds(pos_x, pos_y, context=placement)
        if token == '#':
            object_info = self.session.load_object('stone_wall')
            obj = StoneWall(self.session, self, object_info)
            self.interactable_objects[obj] = [pos_x, pos_y]
            self.place_object(obj, pos_x, pos_y)
        elif token == '?':
            pass
        elif token == '.':
            # Use shared prototype to minimize per-instance duplication
            object_info = self.session.get_object_prototype('ground')
            obj = Ground(self.session, self, object_info)
            # All ground tiles start with a shared inventory reference; lazily detached on first write
            if hasattr(obj, 'set_inventory_reference'):
                obj.set_inventory_reference(self._shared_ground_inventory, shared=True)
            self.place_object(obj, pos_x, pos_y)
            self.interactable_objects[obj] = [pos_x, pos_y]
        elif token == '-' or token == '|':
            # Prefer explicit door archetype; fall back to wooden_door (SRD default).
            object_info = None
            for door_name in ('door', 'wooden_door'):
                try:
                    object_info = self.session.load_object(door_name)
                except AssertionError:
                    # load_object may cache a failed lookup as None — clear it
                    self.session.objects.pop(door_name, None)
                    continue
                if object_info:
                    break
            if not object_info:
                raise AssertionError("Object door/wooden_door not found")
            # Glyph encodes orientation; DoorObject reads door_pos / auto-detects walls.
            if token == '-':
                object_info.setdefault('door_pos', 0)  # horizontal opening (N/S face)
            else:
                object_info.setdefault('door_pos', 1)  # vertical opening (E/W face)
            obj = DoorObject(self.session, self, object_info)
            self.interactable_objects[obj] = [pos_x, pos_y]
            self.place_object(obj, pos_x, pos_y)
        else:
            loaded_from_grid = object_meta is None
            if object_meta is None:
                object_meta = deepcopy(self.legend.get(token))
            if object_meta is None:
                raise ValueError(
                    f"unknown object token {token!r} on map {self._map_label()!r} at ({pos_x}, {pos_y})"
                )
            if object_meta.get('type') == 'mask':
                return True
            if loaded_from_grid:
                from natural20.map_editor import layer_placement_property_overrides
                extras = layer_placement_property_overrides(self.properties, token, pos_x, pos_y)
                if extras:
                    object_meta.update(extras)
            if object_meta.get('type') in ('npc', 'spawn_point'):
                self._add_token_to_map(token, (pos_x, pos_y), npc_meta=object_meta)
                return False
            from natural20.utils.portable_object import resolve_map_object
            object_info, object_meta = resolve_map_object(self.session, object_meta)
            self.place_object(object_info, pos_x, pos_y, deepcopy(object_meta))
        return False

    def _trigger_after_setup(self):
        for trigger_name, trigger in self.triggers.items():
            entries = trigger if isinstance(trigger, list) else [trigger]
            for entry in entries:
                if isinstance(entry, dict) and entry.get('type') == 'area':
                    self.area_triggers[trigger_name] = entry
        for x in range(self.size[0]):
            for y in range(self.size[1]):
                for obj in self.objects[x][y]:
                    if obj:
                        obj.after_setup()

    def _registered_entity_from_meta(self, meta):
        """Reuse a registry entity when YAML specifies a stable entity_uid."""
        if not isinstance(meta, dict):
            return None
        overrides = meta.get('overrides') if isinstance(meta.get('overrides'), dict) else {}
        uid = overrides.get('entity_uid') or meta.get('entity_uid')
        if not uid:
            return None
        return self.session.entity_registry.get(uid)

    @staticmethod
    def _npc_spawn_overrides(npc_meta):
        """Merge legend-level ``events`` into NPC overrides for EventLoader.

        YAML may put ``events`` on the legend token (same as objects) or
        inside ``overrides``. Both are passed through to the NPC sheet.
        """
        if not isinstance(npc_meta, dict):
            return {}
        overrides = dict(npc_meta.get('overrides') or {})
        legend_events = npc_meta.get('events')
        if legend_events:
            existing = overrides.get('events')
            if existing:
                overrides['events'] = list(legend_events) + list(existing)
            else:
                overrides['events'] = legend_events
        return overrides

    def _setup_npcs(self):
        players = self.properties.get('player') or []
        npcs = self.properties.get('npc') or []

        # Player-agnostic spawn points (used by character selection to place
        # any chosen PC into a free slot). Accepts entries as either a
        # bare [x, y] list or {position: [x, y], group: 'a'}.
        self._load_player_spawn_points(self.properties.get('player_spawn_points') or [])

        for player in players:
            column_index, row_index = player['position']
            overrides = player.get('overrides', {})
            # Authored faction (PvP maps place several parties with distinct
            # groups); players default to 'a'.
            group = str(player.get('group') or overrides.get('group') or 'a')
            existing = self._registered_entity_from_meta(player) or self._registered_entity_from_meta(overrides)
            if existing is not None:
                self.add(existing, column_index, row_index, group=group)
                continue
            loaded = PlayerCharacter.load(self.session, player['sheet'], override=overrides)
            existing = self.session.entity_registry.get(getattr(loaded, 'entity_uid', None))
            if existing is not None and existing is not loaded:
                self.add(existing, column_index, row_index, group=group)
            else:
                self.add(loaded, column_index, row_index, group=group)

        for npc in npcs:
            npc_meta = npc
            column_index, row_index = npc['position']
            if not npc_meta['sub_type']:
                raise Exception('npc type requires sub_type as well')

            existing = self._registered_entity_from_meta(npc_meta)
            if existing is not None:
                self.add(existing, column_index, row_index, group=npc_meta.get('group', None))
                continue
            entity = self.session.npc(npc_meta['sub_type'], { "name" : npc_meta.get('name', None), "overrides" : self._npc_spawn_overrides(npc_meta), "rand_life" : True})
            existing = self.session.entity_registry.get(getattr(entity, 'entity_uid', None))
            if existing is not None and existing is not entity:
                self.add(existing, column_index, row_index, group=npc_meta.get('group', None))
            else:
                self.add(entity, column_index, row_index, group=npc_meta.get('group', None))

        if self.meta_map:
            for column_index, meta_row in enumerate(self.meta_map):
                for row_index, token in enumerate(meta_row):
                    self._add_token_to_map(token, (column_index, row_index))

    def _add_token_to_map(self, token, position, npc_meta=None):
        if npc_meta is None:
            npc_meta = self.legend.get(token, {})
        token_type = npc_meta.get('type')
        if token_type == 'npc':
            if not npc_meta.get('sub_type'):
                raise Exception('npc type requires sub_type as well')

            existing = self._registered_entity_from_meta(npc_meta)
            if existing is not None:
                self.add(existing, *position, group=npc_meta.get('group', None))
                return
            entity = self.session.npc(
                npc_meta['sub_type'],
                {
                    "name": npc_meta.get('name'),
                    "overrides": self._npc_spawn_overrides(npc_meta),
                    "rand_life": True,
                },
            )
            existing = self.session.entity_registry.get(getattr(entity, 'entity_uid', None))
            if existing is not None and existing is not entity:
                self.add(existing, *position, group=npc_meta.get('group', None))
            else:
                self.add(entity, *position, group=npc_meta.get('group', None))
        elif token_type == 'spawn_point':
            self.spawn_points[npc_meta.get('name')] = {
                'location': position
            }

    def add_linked_map(self, name, map):
        self.linked_maps[name] = map

    def entity_by_uid(self, uid) -> Entity:
        # Prefer session registry for consistency and speed
        ent = self.session.entity_registry.get(uid)
        if ent is not None and (ent in self.entities or ent in self.interactable_objects):
            return ent
        # Fallback for legacy states where registry may not have been populated
        for entity in self.entities.keys():
            if str(getattr(entity, 'entity_uid', '')) == str(uid):
                # backfill registry lazily
                self.session.register_entity(entity)
                return entity
        for entity in self.interactable_objects.keys():
            if str(getattr(entity, 'entity_uid', '')) == str(uid):
                self.session.register_entity(entity)
                return entity
        return None

    def entity_by_name(self, name: str):
        name_lower = name.lower()
        for entity in list(self.entities) + list(self.interactable_objects):
            entity_name = entity.name() if callable(entity.name) else entity.name
            if entity_name and entity_name.lower() == name_lower:
                return entity
        return None

    def object_by_uid(self, uid):
        # Prefer central registry
        obj = self.session.entity_registry.get(uid)
        if obj is not None and obj in self.interactable_objects:
            return obj
        for obj in self.interactable_objects.keys():
            if str(obj.entity_uid) == str(uid):
                self.session.register_entity(obj)
                return obj
        return None

    def thing_at(self, pos_x, pos_y, reveal_concealed=False, require_alive=True) -> List[Entity]:
        if pos_x < 0 or pos_y < 0 or pos_x >= self.size[0] or pos_y >= self.size[1]:
            return []
        things = []
        occupant = self.entity_at(pos_x, pos_y)
        things.append(occupant)
        if occupant is not None:
            rider_uid = occupant.properties.get('rider_uid')
            rider = self.entity_by_uid(rider_uid) if rider_uid else None
            if rider is not None and (pos_x, pos_y) in map(tuple, self.entity_squares(rider)):
                things.append(rider)
        for obj in self.objects_at(pos_x, pos_y, reveal_concealed=reveal_concealed):
            if obj not in things:
                things.append(obj)
        return [thing for thing in things if thing is not None and (require_alive is False or not thing.dead() and thing.allow_targeting())]

    def entities_at(self, pos_x, pos_y, require_alive=True) -> List[Entity]:
        return self.thing_at(pos_x, pos_y, reveal_concealed=False, require_alive=require_alive)

    def add(self, entity, pos_x, pos_y, group='b'):
        label = entity.label() if callable(getattr(entity, 'label', None)) else getattr(entity, 'name', entity)
        uid = getattr(entity, 'entity_uid', None)
        context = f"entity={label!r}"
        if uid:
            context += f"; entity_uid={uid!r}"
        token_size = entity.token_size() if hasattr(entity, 'token_size') else 1
        extent = max(0, token_size - 1)
        self._ensure_in_bounds(pos_x, pos_y, context=context, extent_x=extent, extent_y=extent)
        resolved_group = group if group else 'b'
        self.unaware_npcs.append({'group': resolved_group, 'entity': entity})
        entity.group = resolved_group
        if isinstance(getattr(entity, 'properties', None), dict):
            entity.properties['group'] = resolved_group
        self.entities[entity] = [pos_x, pos_y]
        # Ensure entity is registered for UID-based lookups
        self.session.register_entity(entity)
        self.place((pos_x, pos_y), entity, None)

    def remove(self, entity, battle=None, move_to_object_layer=False):
        pos_x, pos_y = self.position_of(entity)
        if entity in self.entities:
            mount_uid = entity.properties.pop('mount_uid', None)
            if mount_uid:
                entity.properties.pop('mount_controlled', None)
            mount_entity = self.entity_by_uid(mount_uid) if mount_uid else None
            if mount_entity is not None:
                mount_entity.properties.pop('rider_uid', None)
            rider_uid = entity.properties.pop('rider_uid', None)
            rider = self.entity_by_uid(rider_uid) if rider_uid else None
            if rider is not None:
                rider.properties.pop('mount_uid', None)
                rider.properties.pop('mount_controlled', None)
            self.entities.pop(entity)
            if move_to_object_layer:
                self.interactable_objects[entity] = [pos_x, pos_y]
                self.objects[pos_x][pos_y].append(entity)

            source_token_size = entity.token_size() - 1 if requires_squeeze(entity, pos_x, pos_y, self, battle) else entity.token_size()

            for ofs_x in range(source_token_size):
                for ofs_y in range(source_token_size):
                    cell = self.tokens[pos_x + ofs_x][pos_y + ofs_y]
                    try:
                        occupant = cell['entity'] if cell else None
                    except (KeyError, TypeError):
                        occupant = None
                    if (occupant is not None and occupant is not entity
                            and getattr(occupant, 'entity_uid', None) != getattr(entity, 'entity_uid', None)):
                        continue
                    self.tokens[pos_x + ofs_x][pos_y + ofs_y] = None
            if rider is not None:
                self.place((pos_x, pos_y), rider, battle=battle)
        elif entity in self.interactable_objects:
            self.interactable_objects.pop(entity)
            self.objects[pos_x][pos_y].remove(entity)
        self.invalidate_dynamic_lights()
        # Keep registry entry; entities may still be referenced by UID in logs/saves
        

    def load(self, map_file_path):
        # Add .yml extension if not present
        if not map_file_path.endswith('.yml'):
            map_file_path += '.yml'
        if not os.path.exists(map_file_path):
            map_file_path = os.path.join(self.session.root_path, map_file_path)
        # print("loading map file: ", map_file_path)
        return load_yaml(map_file_path, campaign_root=self.session.root_path)

    def movement_cost(self, entity, path, battle=None, manual_jump=None):
        if not path:
            return Movement.empty()

        budget = entity.available_movement(battle) / self.feet_per_grid
        return compute_actual_moves(entity, path, self, battle, budget, test_placement=False, manual_jump=manual_jump)

    def move_to(self, entity: Entity, pos_x, pos_y, battle=None):
        if entity in self.entities:
            cur_x, cur_y = self.entities[entity]
            mount_uid = entity.properties.get('mount_uid')
            if mount_uid:
                if not self.placeable(entity, pos_x, pos_y, battle, squeeze=False):
                    return False
                mount_entity = self.entity_by_uid(mount_uid)
                if mount_entity is not None:
                    mount_entity.properties.pop('rider_uid', None)
                entity.properties.pop('mount_uid', None)
                entity.properties.pop('mount_controlled', None)
                entity_data = {'entity': entity, 'token': entity.name}
            else:
                entity_data = self.tokens[cur_x][cur_y]

            source_token_size = entity.token_size() - 1 if requires_squeeze(entity, cur_x, cur_y, self, battle) else entity.token_size()

            if requires_squeeze(entity, pos_x, pos_y, self, battle):
                entity.do_squeeze()
                destination_token_size = entity.token_size() - 1
            else:
                entity.unsqueeze()
                destination_token_size = entity.token_size()

            if not mount_uid:
                for ofs_x in range(source_token_size):
                    for ofs_y in range(source_token_size):
                        self.tokens[cur_x + ofs_x][cur_y + ofs_y] = None

            for ofs_x in range(destination_token_size):
                for ofs_y in range(destination_token_size):
                    self.tokens[pos_x + ofs_x][pos_y + ofs_y] = entity_data

            self.entities[entity] = [pos_x, pos_y]
            rider_uid = entity.properties.get('rider_uid')
            rider = self.entity_by_uid(rider_uid) if rider_uid else None
            if rider is not None:
                self.entities[rider] = [pos_x, pos_y]

            for obj in self.objects_at(pos_x, pos_y):
                if obj != entity:
                    if hasattr(obj, 'on_enter'):
                        # Stop firing on_enter handlers if a previous one
                        # already moved/removed the entity from this map
                        # (e.g. a teleporter). Otherwise subsequent handlers
                        # will attempt to operate on a stale position and
                        # crash the turn loop.
                        if entity not in self.entities:
                            break
                        try:
                            obj.on_enter(entity, self, battle, from_pos=(cur_x, cur_y), to_pos=(pos_x, pos_y))
                        except TypeError:
                            obj.on_enter(entity, self, battle)
            try:
                from natural20.item_library.teleporter import party_travel_after_step
                party_travel_after_step(entity, self, pos_x, pos_y)
            except Exception:
                pass
            # Stack transitions (edge descent, shafts, windows)
            try:
                from natural20.map_stack_movement import resolve_stack_move_after_step
                is_flying = hasattr(entity, 'is_flying') and entity.is_flying()
                resolve_stack_move_after_step(
                    entity, self, pos_x, pos_y,
                    battle=battle,
                    session=self.session,
                    is_flying_or_jumping=is_flying,
                )
            except Exception:
                pass
            self.invalidate_dynamic_lights()
            return True
        return False

    def forced_move_to(self, entity, pos_x, pos_y, battle=None, source=None,
                       cause: str = 'is shoved'):
        """Move ``entity`` as **forced** movement (shove, Thunderwave, Repelling
        Blast, a charge) and resolve any fall it causes.

        Forced movement ignores nothing else here, but a creature driven off a
        ledge falls: 1d6 bludgeoning per 10 ft, landing prone
        (``natural20/utils/elevation_falls.py``, docs/ELEVATION.md).
        """
        if (entity in self.entities and entity.properties.get('rider_uid')
                and tuple(self.entity_or_object_pos(entity)) != (pos_x, pos_y)):
            from natural20.utils.mounted_combat import forced_mount_movement
            forced_mount_movement(self, entity, (pos_x, pos_y), battle)
        from_sq = None
        try:
            from_sq = self.entity_or_object_pos(entity)
            from_sq = (int(from_sq[0]), int(from_sq[1])) if from_sq else None
        except Exception:
            from_sq = None
        moved = self.move_to(entity, pos_x, pos_y, battle)
        if not moved:
            return moved
        # A stack transition (shaft / trapdoor / descent edge) moved the
        # creature to another map: its floor heights are not comparable, and
        # that path resolves its own falls.
        from natural20.utils.grappling import end_grapples_after_forced_move
        try:
            if entity not in self.entities:
                end_grapples_after_forced_move(entity, battle)
                return moved
        except Exception:
            return moved
        from natural20.utils.elevation_falls import forced_move_fall
        forced_move_fall(self, entity, from_sq, (int(pos_x), int(pos_y)),
                         battle=battle, session=self.session, source=source,
                         cause=cause)
        end_grapples_after_forced_move(entity, battle)
        return moved

    def place_at_spawn_point(self, position, entity, token=None, battle=None):
        if str(position) not in self.spawn_points:
            raise Exception(f"unknown spawn position {position}. should be any of {','.join(self.spawn_points.keys())}")

        pos_x, pos_y = self.spawn_points[str(position)]['location']
        self.place((pos_x, pos_y), entity, token, battle)
        print(f"place {entity.name} at {pos_x}, {pos_y}")

    # ------------------------------------------------------------------
    # Player-agnostic spawn slots
    # ------------------------------------------------------------------
    def _load_player_spawn_points(self, raw_entries):
        """Populate self.player_spawn_points from a raw YAML list."""
        normalized = []
        for entry in raw_entries:
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                position = [int(entry[0]), int(entry[1])]
                meta = {'position': position, 'group': 'a', 'taken_by': None}
            elif isinstance(entry, dict) and entry.get('position'):
                pos = entry['position']
                position = [int(pos[0]), int(pos[1])]
                meta = {
                    'position': position,
                    'group': entry.get('group', 'a'),
                    'taken_by': entry.get('taken_by'),
                }
                if 'name' in entry:
                    meta['name'] = entry['name']
            else:
                continue
            normalized.append(meta)
        self.player_spawn_points = normalized

    def available_player_spawn_points(self, group=None):
        """Return a list of unallocated player spawn point dicts."""
        return [
            slot for slot in self.player_spawn_points
            if not slot.get('taken_by') and (group is None or slot.get('group') == group)
        ]

    def allocate_player_spawn_point(self, entity_uid, group=None):
        """Reserve and return the next free spawn slot, or None if full.

        If the entity_uid already holds a slot, that slot is returned (idempotent).
        """
        entity_uid = str(entity_uid)
        for slot in self.player_spawn_points:
            if str(slot.get('taken_by') or '') == entity_uid:
                return slot
        for slot in self.player_spawn_points:
            if slot.get('taken_by'):
                continue
            if group is not None and slot.get('group') != group:
                continue
            slot['taken_by'] = entity_uid
            return slot
        return None

    def release_player_spawn_point(self, entity_uid):
        entity_uid = str(entity_uid)
        for slot in self.player_spawn_points:
            if str(slot.get('taken_by') or '') == entity_uid:
                slot['taken_by'] = None
                return True
        return False

    def place(self, position, entity, token=None, battle=None):
        pos_x, pos_y = position

        if entity is None:
            raise ValueError('entity param is required')

        label = entity.label() if callable(getattr(entity, 'label', None)) else getattr(entity, 'name', entity)
        uid = getattr(entity, 'entity_uid', None)
        context = f"entity={label!r}"
        if uid:
            context += f"; entity_uid={uid!r}"
        token_size = entity.token_size() if hasattr(entity, 'token_size') else 1
        extent = max(0, token_size - 1)
        self._ensure_in_bounds(pos_x, pos_y, context=context, extent_x=extent, extent_y=extent)

        entity_data = {'entity': entity, 'token': token or entity.name}

        self.entities[entity] = [pos_x, pos_y]
        # Ensure entity is in the registry
        self.session.register_entity(entity)

        from natural20.utils.corpses import is_animated_remains
        if is_animated_remains(entity) or getattr(entity, 'renders_without_token', False):
            # Its body is walking around as an undead; stay registered on the
            # map (so the PC is never re-materialized) but without a token.
            # Spell area sources (Darkness, ...) use the same path: the sphere
            # may sit on an occupied square (RAW "on an object you are
            # holding") without displacing the creature's token.
            self.invalidate_dynamic_lights()
            return

        source_token_size = entity.token_size()
        self.tokens[pos_x][pos_y] = entity_data

        for ofs_x in range(source_token_size):
            for ofs_y in range(source_token_size):
                self.tokens[pos_x + ofs_x][pos_y + ofs_y] = entity_data
        self.invalidate_dynamic_lights()

    def object_at(self, pos_x, pos_y, reveal_concealed=False):
        objects_at_position = self.objects[pos_x][pos_y]
        for obj in objects_at_position:
            if reveal_concealed or not obj.concealed():
                return obj
        return None
    


    def objects_near(self, entity, battle=None):
        target_squares = entity.melee_squares(self)
        target_squares += self.entity_squares(entity)
        objects = []

        available_objects = []
        for square in target_squares:
            available_objects.extend(self.objects_at(square[0], square[1]))
            nearby_entity = self.entity_at(square[0], square[1])
            if nearby_entity and nearby_entity!=entity:
                available_objects.append(nearby_entity)

        admin_flag = getattr(entity, 'is_admin', False)
        for obj in available_objects:
            if hasattr(obj,'available_interactions') and obj.available_interactions(entity, battle, admin=admin_flag):
                # Doors and anything in touch range (same/adjacent tile) remain
                # interactable in darkness; concealed/secret fixtures still need
                # can_see / perception before they can be touched blindly.
                if (
                    isinstance(obj, DoorObject)
                    or self.can_see(entity, obj)
                    or self.can_interact_by_proximity(entity, obj)
                ):
                    objects.append(obj)

        return objects

    def _requires_sight_to_interact(self, target) -> bool:
        """Concealed/secret targets must be detected before touch interaction."""
        if target is None:
            return True
        concealed_fn = getattr(target, 'concealed', None)
        if callable(concealed_fn) and concealed_fn():
            return True
        secret_fn = getattr(target, 'secret', None)
        if callable(secret_fn) and secret_fn():
            return True
        return False

    def _in_interact_proximity(self, entity, target) -> bool:
        """True when *entity* occupies the same or an adjacent melee square as *target*."""
        if entity is None or target is None:
            return False
        try:
            target_squares = {tuple(s) for s in self.entity_squares(target)}
        except Exception:
            try:
                pos = self.position_of(target)
                target_squares = {(int(pos[0]), int(pos[1]))}
            except Exception:
                return False
        if not target_squares:
            return False
        try:
            reach = {tuple(s) for s in self.entity_squares(entity)}
            for square in entity.melee_squares(self):
                reach.add(tuple(square))
        except Exception:
            return False
        return bool(reach & target_squares)

    def can_interact_by_proximity(self, entity, target) -> bool:
        """Allow touch interactions (loot/open/etc.) without needing line of sight.

        Characters can feel containers and corpses they are standing on or next
        to even in total darkness. Living creatures and concealed/secret objects
        still require vision.
        """
        if not self._in_interact_proximity(entity, target):
            return False
        if self._requires_sight_to_interact(target):
            return False

        if isinstance(target, Object):
            return True

        # Dead/unconscious lootable creatures can be looted by touch.
        try:
            from natural20.concern.lootable import Lootable
        except Exception:
            Lootable = ()
        if isinstance(target, Lootable):
            dead_fn = getattr(target, 'dead', None)
            unconscious_fn = getattr(target, 'unconscious', None)
            if (callable(dead_fn) and dead_fn()) or (callable(unconscious_fn) and unconscious_fn()):
                return True
        return False

    def place_object(self, object_info, pos_x, pos_y, object_meta=None):
        # print(f"placing object {object_info} at {pos_x}, {pos_y}")
        if object_meta is None:
            object_meta = {}
        if object_info is None:
            return

        placement = self._describe_placement(object_meta.get('token'), object_meta, source='place_object')
        if isinstance(object_info, dict):
            obj_type = object_info.get('type') or object_info.get('name')
            if obj_type:
                placement += f"; object_type={obj_type!r}"

        if isinstance(object_info, Object):
            obj = object_info
        elif isinstance(object_info, Npc) or isinstance(object_info, PlayerCharacter):
            obj = object_info
        elif object_info.get('item_class'):
            item_klass = globals()[object_info['item_class']]
            object_info = object_info.copy()
            object_info.update(object_meta)

            item_obj = item_klass(self.session, self, object_info)

            obj = item_obj
        else:
            object_meta.update(object_info)
            obj = Object(self.session, self, object_meta)

        if isinstance(obj.token, list):
            extent_x = max((len(line) for line in obj.token), default=1) - 1
            extent_y = len(obj.token) - 1
            self._ensure_in_bounds(
                pos_x,
                pos_y,
                context=placement,
                extent_x=extent_x,
                extent_y=extent_y,
            )
        else:
            self._ensure_in_bounds(pos_x, pos_y, context=placement)

        if hasattr(obj, 'area_trigger_handler'):
            self.area_triggers[obj] = {}

        self.interactable_objects[obj] = [pos_x, pos_y]
        # Register and pin interactable object for UID-based lookups (kept strongly by map)
        self.session.entity_registry.pin(obj)

        if isinstance(obj.token, list):
            for y, line in enumerate(obj.token):
                for x, t in enumerate(line):
                    if t == '.':
                        continue
                    self.session.entity_registry.pin(obj)
                    self.objects[pos_x + x][pos_y + y].append(obj)
        else:
            self.session.entity_registry.pin(obj)
            self.objects[pos_x][pos_y].append(obj)

        self.invalidate_dynamic_lights()
        return obj

    def is_heavily_obscured(self, entity, pos_override=None):
        return self.light_at_entity(entity, pos_override) < 0.5

    def hiding_spots_for(self, entity, battle=None):
        hiding_spots = []
        for pos_x in range(self.size[0]):
            for pos_y in range(self.size[1]):
                if self.line_of_sight(pos_x, pos_y, *self.entities[entity]) is None:
                    continue
                if not self.placeable(entity, pos_x, pos_y):
                    continue
                if self.can_hide(entity, [pos_x, pos_y], battle)[0]:
                    hiding_spots.append([pos_x, pos_y])
        return hiding_spots

    def can_hide(self, entity, pos_override=None, battle=None):
        if pos_override is not None:
            entity_squares = self.entity_squares_at_pos(entity, pos_override[0], pos_override[1])
        else:
            entity_squares = self.entity_squares(entity)

        behind_cover = False
        heavily_obscured = False

        opponents = []
        if battle:
            opponents = [opp for opp in battle.opponents_of(entity) if opp.conscious()]

        opponent_line_of_sight = False

        for opp in opponents:
            if self.can_see(opp, entity, distance=None, entity_1_pos=None, entity_2_pos=pos_override, heavy_cover=True):
                opponent_line_of_sight = True
                break

        # check if behind cover
        for pos in entity_squares:
            pos_x, pos_y = pos
            for i in range(-1, 2):
                for j in range(-1, 2):
                    if i == 0 and j == 0:
                        continue

                    things = self.thing_at(pos_x + i, pos_y + j)
                    for thing in things:
                        if thing == entity:
                            continue

                        if isinstance(thing, Object):
                            if thing.three_quarter_cover() or thing.total_cover():
                                behind_cover = True
                                break
                        if isinstance(thing, Entity) and entity.class_feature('naturally_stealthy'):
                            if entity.size_identifier() < thing.size_identifier():
                                behind_cover = True
                                break

        hide_failed_reasons = []

        if self.is_heavily_obscured(entity, pos_override=pos_override):
            heavily_obscured = True

        if not behind_cover and not heavily_obscured:
            hide_failed_reasons.append("not behind cover or heavily obscured")

        if opponent_line_of_sight:
            hide_failed_reasons.append("opponent can see entity")

        return len(hide_failed_reasons) == 0, hide_failed_reasons


    def valid_targets_for(self, entity, action, target_types=None, range=None, active_perception=None, include_objects=False, filter=None):
        if target_types is None:
            target_types = ['enemies']

        attack_range = compute_max_weapon_range(self.session, action, range)
        if attack_range is None and isinstance(action, dict):
            from natural20.weapons import resolve_targeting_range_ft
            attack_range = resolve_targeting_range_ft(self.session, action, default=5)
        if attack_range is None:
            attack_range = 5

        targets = [k for k, pos in self.entities.items() if not k.dead() and k.hp() is not None and self.distance(k, entity) * self.feet_per_grid <= attack_range and (filter is None or k.eval_if(filter)) and not self.has_total_cover_between(entity, k)]

        if include_objects:
            targets += [obj for obj, _position in self.interactable_objects.items() if not obj.dead() and ('ignore_los' in target_types or self.can_see(entity, obj, active_perception=active_perception)) and self.distance(obj, entity) * self.feet_per_grid <= attack_range and (filter is None or obj.eval_if(filter))]

        return targets

    # ---------------------------------------------------------------
    # Terrain elevation (see natural20/utils/elevation.py)
    # ---------------------------------------------------------------

    def has_elevation(self) -> bool:
        return elevation_rules.map_has_elevation(self)

    def elevation_ft_at(self, pos_x, pos_y) -> float:
        """Surface elevation of a square in feet (grid + object values)."""
        return elevation_rules.square_elevation_ft(self, int(pos_x), int(pos_y))

    def elevation_traverse(self, from_sq, to_sq, entity=None) -> str:
        return elevation_rules.edge_traverse(self, from_sq, to_sq, entity)

    def elevation_climb_cost_grids(self, from_sq, to_sq, entity=None) -> float:
        climb_speed = getattr(entity, 'climb_speed', lambda: 0)() if entity is not None else 0
        flying = bool(getattr(entity, 'is_flying', lambda: False)()) if entity is not None else False
        return elevation_rules.climb_cost_grids(
            self, from_sq, to_sq, entity, climb_speed=climb_speed, flying=flying)

    def elevation_blocks_edge(self, from_sq, to_sq, entity=None) -> bool:
        return elevation_rules.elevation_blocks_step(self, from_sq, to_sq, entity)

    def elevation_jumpable_edge(self, entity, from_sq, to_sq) -> bool:
        return elevation_rules.jumpable_elevation_edge(self, entity, from_sq, to_sq)

    def elevation_falls_edge(self, from_sq, to_sq) -> bool:
        return elevation_rules.edge_has_falls(self, from_sq, to_sq)

    def elevation_step_fall_ft(self, from_sq, to_sq) -> float:
        """Feet of uncontrolled fall when voluntarily stepping from
        ``from_sq`` to ``to_sq`` (a cliff face marked ``falls: true``)."""
        if not self.elevation_falls_edge(from_sq, to_sq):
            return 0.0
        return max(0.0, self.elevation_ft_at(*from_sq) - self.elevation_ft_at(*to_sq))

    def elevation_cliff_edges(self, pos_x, pos_y) -> int:
        """8-bit ring mask (N,NE,E,SE,S,SW,W,NW) of cliff faces around a square."""
        return elevation_rules.cliff_edges_mask(self, int(pos_x), int(pos_y))

    def elevation_edge_lines(self, pos_x, pos_y) -> int:
        """8-bit ring mask of any step+ elevation boundary around a square."""
        return elevation_rules.elevation_edges_mask(self, int(pos_x), int(pos_y))

    def elevation_is_ramp(self, pos_x, pos_y) -> bool:
        return elevation_rules.square_is_ramped(self, int(pos_x), int(pos_y))

    def extra_terrain_cost(self, pos_x, pos_y):
        """Squares beyond the difficult-terrain doubling (object ``movement_cost`` > 2,
        e.g. Plant Growth's 4 ft per 1 ft)."""
        costs = []
        for obj in self.objects_at(pos_x, pos_y):
            try:
                costs.append(int(obj.movement_cost()))
            except (TypeError, ValueError, AttributeError):
                continue
        return max(0, max(costs, default=1) - 2)

    def difficult_terrain(self, entity, pos_x, pos_y, battle=None, from_pos=None):
        """
        Check if the position contains difficult terrain for the entity.

        Returns True if:
        - There's another entity in the way
        - There are objects with movement cost > 1 (unless entity can swim through them)
        - The step crosses an open window configured as difficult terrain
        """
        # Helper function to check if objects at a position cause difficult terrain
        def is_difficult_due_to_objects(x, y, entity=None, origin=None):
            objects_at_pos = self.objects_at(x, y)
            if not objects_at_pos:
                return False

            costs = []
            for obj in objects_at_pos:
                cost_from = getattr(obj, 'movement_cost_from', None)
                if callable(cost_from) and origin is not None:
                    costs.append(cost_from(origin, (x, y)))
                else:
                    costs.append(obj.movement_cost())
            max_movement_cost = max(costs) if costs else 1

            # If movement cost is normal, it's not difficult terrain
            if max_movement_cost <= 1:
                return False

            # Check if entity can swim through water
            if entity and entity.swim_speed() > 0:
                swimmable_objects = [obj for obj in objects_at_pos if obj.swimmable() and obj.swim_movement_cost() <= 1]
                if swimmable_objects:
                    return False

            return True

        # If no entity provided, just check the single position
        if entity is None:
            return is_difficult_due_to_objects(pos_x, pos_y, origin=from_pos)

        # Freedom of Movement: terrain and magical speed reducers cannot slow
        # this creature (entity crowding still counts).
        freedom = bool(getattr(entity, 'has_effect', lambda _t: False)('freedom_of_movement'))

        # Zones that halve a creature's speed inside them (Spirit Guardians).
        for zone in (getattr(battle, 'active_zones', None) or []):
            if freedom:
                continue
            slows = getattr(zone, 'slows', None)
            if callable(slows) and not zone.expired() and slows(entity, (pos_x, pos_y)):
                return True

        # Check all squares the entity would occupy
        for pos in self.entity_squares_at_pos(entity, pos_x, pos_y):
            r_x, r_y = pos

            # Skip squares already occupied by this entity
            if self.tokens[r_x][r_y] and self.tokens[r_x][r_y]['entity'] == entity:
                continue

            # Another creature's space. 2014: any living creature.
            # 2024: not a Tiny creature and not an ally
            # (Ruleset.ally_or_tiny_ignores_difficult_terrain).
            token = self.tokens[r_x][r_y]
            if token and not token['entity'].dead():
                if self._other_creature_space_is_difficult(entity, token['entity'], battle):
                    return True

            # Check terrain objects
            if freedom:
                continue
            if is_difficult_due_to_objects(r_x, r_y, entity, origin=from_pos):
                return True
            if from_pos is not None and is_difficult_due_to_objects(from_pos[0], from_pos[1], entity, origin=pos):
                return True

        return False

    def _other_creature_space_is_difficult(self, mover, occupant, battle) -> bool:
        """Whether ``occupant``'s square costs extra movement for ``mover``.

        Dead creatures are filtered by the caller. Under the 2024 rules a
        Tiny creature and an ally do not (SRD 5.2.1 "Difficult Terrain").
        With no battle, "ally" is not known, so only the Tiny exemption applies.
        """
        ruleset = getattr(self.session, 'ruleset', None)
        exempt = bool(
            ruleset is not None
            and ruleset.ally_or_tiny_ignores_difficult_terrain()
        )
        if not exempt:
            return True
        try:
            if occupant.size() == 'tiny':
                return False
        except Exception:
            pass
        if battle is not None:
            try:
                if not battle.opposing(mover, occupant):
                    return False
            except Exception:
                pass
        return True

    def wall(self, pos_x, pos_y):
        if pos_x < 0 or pos_y < 0:
            return True
        if pos_x >= self.size[0] or pos_y >= self.size[1]:
            return True
        if self.object_at(pos_x, pos_y) and self.object_at(pos_x, pos_y).wall():
            return True
        return False

    # Get object at map location
    # @param pos_x [Integer]
    # @param pos_y [Integer]
    # @return [List[Object]]
    def objects_at(self, pos_x, pos_y, match=None, reveal_concealed=False) -> List[Object]:
        if pos_x < 0 or pos_y < 0 or pos_x >= self.size[0] or pos_y >= self.size[1]:
            return []

        if match:
            if not isinstance(match, list):
                match = [match]
            objects = set()
            for klass in match:
                objects.update([obj for obj in self.objects[pos_x][pos_y] if isinstance(obj, klass)])
            return list(objects)
        return [obj for obj in self.objects[pos_x][pos_y]]

    # Natural20::Entity to look around
    # @param entity [Natural20::Entity] The entity to look around his line of sight
    # @return [Hash] entities in line of sight
    def look(self, entity, distance=None):
        visible_entities = {}
        for k, v in self.entities.items():
            if k == entity:
                continue

            pos1_x, pos1_y = v

            if not self.can_see(entity, k, distance=distance):
                # print(f"{entity.name} cannot see {k.name}")
                continue

            visible_entities[k] = [pos1_x, pos1_y]

        return visible_entities

    def jump_required(self, entity, pos_x, pos_y):
        for pos in self.entity_squares_at_pos(entity, pos_x, pos_y):
            r_x, r_y = pos
            if self.tokens[r_x][r_y] and self.tokens[r_x][r_y]['entity'] == entity:
                continue
            # Require a jump if the destination square contains an object marked as requiring a jump
            # and the entity is not currently flying.
            if self.object_at(r_x, r_y) and self.object_at(r_x, r_y).jump_required() and not entity.is_flying():
                return True
        # A too-steep elevation edge (cliff face / pit wall) is crossable by
        # jumping when the ledge is low enough (PHB long jump height limit).
        origin = self.entity_or_object_pos(entity)
        if origin is not None and self.elevation_jumpable_edge(entity, origin, (pos_x, pos_y)):
            return True
        return False
    
    # Get entity at map location
    # @param pos_x [Integer]
    # @param pos_y [Integer]
    # @return [Natural20::Entity]
    def entity_at(self, pos_x, pos_y):
        if pos_x < 0 or pos_y < 0 or pos_x >= self.size[0] or pos_y >= self.size[1]:
            return None

        entity_data = self.tokens[pos_x][pos_y]
        if entity_data is None or len(entity_data) == 0:
            return None

        return entity_data['entity']


    def squares_in_cone(
        self,
        origin_pos: Tuple[int, int],
        direction_pos: Tuple[int, int],
        range_cone: int,
        require_los: bool = False,
    ) -> List[Tuple[int, int]]:
        """
        Return every map square hit by a cone (D&D 5e).

        A 5e cone of N squares has a half‑apex angle of atan(0.5) ≈ 26.565°,
        because its width at distance d is d.  Optionally filter by line of sight.

        Args
        ----
        origin_pos  : (x, y) coordinate of the cone’s vertex (the caster’s square).
        direction_pos: (x, y) point that fixes the cone’s facing.
        range_cone  : Maximum length of the cone in squares.
        require_los : If True, only include squares with an unobstructed path from the origin.

        Returns
        -------
        Sorted list of (x, y) squares whose centers lie even partially within the cone.
        """
        ox, oy = origin_pos
        dx, dy = direction_pos[0] - ox, direction_pos[1] - oy
        if dx == 0 and dy == 0:
            raise ValueError("direction_pos must differ from origin_pos")

        # Direction and half‐angle for a “distance‐=‐width” cone
        facing = math.atan2(dy, dx)
        half_aperture = math.atan(0.5)         # ≈ 26.565°

        # To catch any partial overlap with a square, go out to range + √2/2
        max_dist = range_cone + math.sqrt(2) / 2

        affected: Set[Tuple[int, int]] = set()
        w, h = self.size  # map dimensions

        # bounding box around the cone
        for x in range(ox - range_cone, ox + range_cone + 1):
            for y in range(oy - range_cone, oy + range_cone + 1):
                # skip the caster’s own square
                if (x, y) == (ox, oy):
                    continue
                # stay on the map
                if not (0 <= x < w and 0 <= y < h):
                    continue

                vx, vy = x - ox, y - oy
                dist = math.hypot(vx, vy)
                if dist > max_dist:
                    continue

                # check angular spread
                angle = math.atan2(vy, vx)
                delta = (angle - facing + math.pi) % (2 * math.pi) - math.pi
                if abs(delta) > half_aperture:
                    continue

                # optional LOS check
                if require_los and not self.line_of_sight(
                        ox, oy, x, y,
                        passability_mode=True,
                        inclusive=True,
                    ):
                    continue

                affected.add((x, y))

        return sorted(affected)


    def squares_in_adjacent_cube(
        self,
        origin_pos: Tuple[int, int],
        direction_pos: Tuple[int, int],
        size_squares: int = 3,
    ) -> List[Tuple[int, int]]:
        """
        Return every map square in a size_squares x size_squares cube whose nearest face
        is adjacent to the origin and oriented toward direction_pos. Excludes the origin.

        The cube is axis-aligned to the grid; we choose the cardinal facing closest to the
        target direction.
        """
        ox, oy = origin_pos
        tx, ty = direction_pos
        dx = tx - ox
        dy = ty - oy

        # Determine cardinal facing by dominant axis
        if abs(dx) >= abs(dy):
            facing = 'E' if dx > 0 else 'W'
        else:
            facing = 'S' if dy > 0 else 'N'

        w, h = self.size
        half = size_squares // 2

        if facing == 'N':
            x_min, x_max = ox - half, ox + half
            y_min, y_max = oy - size_squares, oy - 1
        elif facing == 'S':
            x_min, x_max = ox - half, ox + half
            y_min, y_max = oy + 1, oy + size_squares
        elif facing == 'E':
            x_min, x_max = ox + 1, ox + size_squares
            y_min, y_max = oy - half, oy + half
        else:  # 'W'
            x_min, x_max = ox - size_squares, ox - 1
            y_min, y_max = oy - half, oy + half

        squares: List[Tuple[int, int]] = []
        for x in range(x_min, x_max + 1):
            for y in range(y_min, y_max + 1):
                if 0 <= x < w and 0 <= y < h:
                    if not (x == ox and y == oy):
                        squares.append((x, y))
        return squares


    def squares_in_radius(
        self,
        center_pos: Tuple[int, int],
        radius_ft: int,
        require_los: bool = False,
        include_center: bool = True,
    ) -> List[Tuple[int, int]]:
        """Return every grid square inside a sphere of ``radius_ft`` centered on ``center_pos``.

        Distance is measured 5e-style (Chebyshev), each square = ``feet_per_grid`` ft.
        Optionally filter by line of sight from the center.
        """
        cx, cy = center_pos
        radius_squares = max(0, int(radius_ft) // self.feet_per_grid)
        w, h = self.size
        squares: List[Tuple[int, int]] = []
        for x in range(cx - radius_squares, cx + radius_squares + 1):
            for y in range(cy - radius_squares, cy + radius_squares + 1):
                if not (0 <= x < w and 0 <= y < h):
                    continue
                if (x, y) == (cx, cy) and not include_center:
                    continue
                # Chebyshev distance in squares
                if max(abs(x - cx), abs(y - cy)) > radius_squares:
                    continue
                if require_los and (x, y) != (cx, cy):
                    if not self.line_of_sight(cx, cy, x, y, passability_mode=True, inclusive=True):
                        continue
                squares.append((x, y))
        return sorted(squares)

    def squares_in_emanation(
        self,
        entity,
        radius_ft: int,
        require_los: bool = False,
        include_origin: bool = False,
    ) -> List[Tuple[int, int]]:
        """Return squares within ``radius_ft`` of any square the entity occupies.

        Models 5e "emanation" effects (paladin auras, Spirit Guardians, etc.)
        that originate from a creature and move with it.
        """
        if entity not in self.entities:
            return []
        radius_squares = max(0, int(radius_ft) // self.feet_per_grid)
        occupied = set(tuple(s) for s in self.entity_squares(entity))
        w, h = self.size
        squares: Set[Tuple[int, int]] = set()
        for ox, oy in occupied:
            for x in range(ox - radius_squares, ox + radius_squares + 1):
                for y in range(oy - radius_squares, oy + radius_squares + 1):
                    if not (0 <= x < w and 0 <= y < h):
                        continue
                    if max(abs(x - ox), abs(y - oy)) > radius_squares:
                        continue
                    squares.add((x, y))
        if not include_origin:
            squares -= occupied
        if require_los:
            squares = {
                (x, y) for (x, y) in squares
                if any(self.line_of_sight(ox, oy, x, y, passability_mode=True, inclusive=True)
                       for (ox, oy) in occupied)
            }
        return sorted(squares)

    def squares_in_line(
        self,
        origin_pos: Tuple[int, int],
        direction_pos: Tuple[int, int],
        length_ft: int,
        width_ft: int = 5,
        require_los: bool = False,
        include_origin: bool = False,
    ) -> List[Tuple[int, int]]:
        """Return every square inside a line of ``length_ft`` and ``width_ft``
        starting at ``origin_pos`` and extending toward ``direction_pos``.

        The line is approximated on the grid by walking Chebyshev steps along
        the unit direction up to ``length_ft / feet_per_grid`` squares, and
        fattening the path by half the width on either side perpendicular to
        the dominant axis.
        """
        ox, oy = origin_pos
        tx, ty = direction_pos
        if (ox, oy) == (tx, ty):
            return []
        length_squares = max(1, int(length_ft) // self.feet_per_grid)
        width_squares = max(1, int(width_ft) // self.feet_per_grid)
        half = (width_squares - 1) // 2
        # Chebyshev-step direction: normalize each axis to {-1, 0, 1}.
        dx = (tx - ox)
        dy = (ty - oy)
        sx = (dx > 0) - (dx < 0)
        sy = (dy > 0) - (dy < 0)
        w, h = self.size
        squares: Set[Tuple[int, int]] = set()
        # Walk centerline; perpendicular axis = whichever sign is zero, else
        # both axes (diagonal lines fatten on the cross-diagonal).
        for step in range(0 if include_origin else 1, length_squares + 1):
            cx = ox + sx * step
            cy = oy + sy * step
            for ux in range(-half, half + 1):
                for uy in range(-half, half + 1):
                    # For axial lines fatten perpendicular only.
                    if sy == 0 and uy != 0 and ux == 0:
                        pass  # allow vertical thickness
                    if sx == 0 and ux != 0 and uy == 0:
                        pass
                    px, py = cx + ux, cy + uy
                    if not (0 <= px < w and 0 <= py < h):
                        continue
                    squares.add((px, py))
        if require_los:
            squares = {
                (x, y) for (x, y) in squares
                if self.line_of_sight(ox, oy, x, y, passability_mode=True, inclusive=True)
            }
        return sorted(squares)

    def find_empty_placeable_position(self, entity, pos_x, pos_y):
        for ofs_x in range(-1, 2):
            for ofs_y in range(-1, 2):
                if ofs_x == 0 and ofs_y == 0:
                    continue
                # make sure there is line of sight between
                # original position and new position
                if self.bidirectionally_passable(entity, pos_x, pos_y, (pos_x + ofs_x, pos_y + ofs_y)) is None:
                    continue

                if self.placeable(entity, pos_x + ofs_x, pos_y + ofs_y, squeeze=False):
                    return pos_x + ofs_x, pos_y + ofs_y

        return pos_x, pos_y

    def position_of(self, entity):
        if isinstance(entity, Object):
            return self.interactable_objects[entity]
        else:
            if not entity:
                raise ValueError('invalid entity')
            if not self.entities.get(entity):
                # might be a deepcopied object so we try with the uid
                _entity = self.entity_by_uid(entity.entity_uid)
                if not _entity:
                    raise ValueError(f'entity {entity} not found')
                return self.entities[_entity]
            return self.entities[entity]

    def position_of_uid(self, uid):
        """Return [x,y] position for an entity or object by UID, or raise if not found."""
        ent = self.entity_by_uid(uid)
        if ent and ent in self.entities:
            return self.entities[ent]
        obj = self.object_by_uid(uid)
        if obj and obj in self.interactable_objects:
            return self.interactable_objects[obj]
        raise ValueError(f'entity/object with uid {uid} not found on this map')

    def entity_squares_at_pos(self, entity, pos1_x, pos1_y, squeeze=None):
        entity_1_squares = []
        # Squeeze defaults to the creature's own status: a squeezed creature
        # occupies the reduced footprint at any position (see entity_squares).
        if squeeze is None:
            squeeze = entity.squeezed() if hasattr(entity, 'squeezed') else False
        # Do not let squeezing reduce occupied footprint below 1x1
        token_size = max(1, entity.token_size() - 1) if squeeze else entity.token_size()
        for ofs_x in range(token_size):
            for ofs_y in range(token_size):
                if pos1_x + ofs_x >= self.size[0] or pos1_y + ofs_y >= self.size[1]:
                    continue

                entity_1_squares.append([pos1_x + ofs_x, pos1_y + ofs_y])
        return entity_1_squares

    def kind_of_door(self, pos_x, pos_y):
        for obj in self.objects_at(pos_x, pos_y):
            # if obj.secret():
            #     continue
            if obj.kind_of_door() and not obj.dead():
                return obj
        return None

    def _secret_door_notice_message(self, viewer, door):
        door_properties = getattr(door, 'properties', {}) or {}
        map_properties = ((getattr(self, 'properties', {}) or {}).get('map', {}) or {})
        template = (
            door_properties.get('secret_message')
            or door_properties.get('secret_door_message')
            or map_properties.get('secret_message')
            or map_properties.get('secret_door_message')
        )

        viewer_label = viewer.label() if hasattr(viewer, 'label') else str(viewer)
        door_label = door.label() if hasattr(door, 'label') else str(door)
        values = {
            'viewer': viewer_label,
            'character': viewer_label,
            'actor': viewer_label,
            'source': viewer_label,
            'door': door_label,
            'target': door_label,
            'map': map_properties.get('name') or '',
        }

        if template:
            try:
                return template.format(**values)
            except Exception:
                return template

        return f"{viewer_label} notices a secret door hidden in the wall."

    def _log_secret_door_discovery(self, viewer, door, reason=None):
        event_manager = getattr(getattr(self, 'session', None), 'event_manager', None)
        viewer_uid = getattr(viewer, 'entity_uid', None)
        if event_manager is None or viewer_uid is None:
            return

        event_manager.received_event({
            'event': 'secret_door_discovered',
            'source': viewer,
            'target': door,
            'message': self._secret_door_notice_message(viewer, door),
            'reason': reason,
            'visibility': {
                'kind': 'entity_only',
                'entity_uids': [viewer_uid],
            }
        })

    def _sight_height_above_surface(self, entity) -> float:
        """Eye height above the entity's square SURFACE (elevation handled
        separately by the terrain ray), for elevation LOS occlusion.
        ``eye_height_ft`` already accounts for size and prone posture."""
        try:
            eye = float(entity.eye_height_ft())
        except Exception:
            eye = 3.0
        if getattr(entity, 'flying', False):
            eye += float(getattr(entity, 'altitude_ft', 0.0) or 0.0)
        return eye

    def can_see_square(self, entity, pos2: tuple, allow_dark_vision=True, force_dark_vision=False, inclusive=None):
        has_line_of_sight = False
        max_illumination = 0.0
        sighting_distance = None
        pos2_x, pos2_y = pos2
        entity_1_squares = self.entity_squares(entity)
        for pos1 in entity_1_squares:
            pos1_x, pos1_y = pos1
            if [pos1_x, pos1_y] == [pos2_x, pos2_y]:
                return True

            # for ascii map rendering we don't want to hide the walls themselves
            # so that the user is aware of the walls otherwise it will just 
            # look like an empty space. For web rendering we don't need to do this
            # since we have the map as an image background and the walls are visible
            if inclusive is None:
                inclusive = not self.session.render_for_text

            # Elevation occlusion: sight ray from this creature's eye above
            # its own square's surface.
            sight_heights = (self._sight_height_above_surface(entity), None)

            if self.line_of_sight(pos1_x, pos1_y, pos2_x, pos2_y, inclusive=inclusive,
                                  sight_heights=sight_heights) is None:
                # Obstacle-in-the-target-square peek: objects that opt in via
                # the ``see_own_square`` property (Wall of Thorns and similar
                # visible barriers) can be *seen* in their own square, you
                # just cannot see past them. Re-run the walk excluding the
                # endpoint square; squares BEHIND the obstacle still fail
                # because the ray must cross it mid-path. Only meaningful
                # when the first walk INCLUDED the endpoint (web render mode,
                # where ``inclusive`` defaults to True): if it already
                # excluded it, the identical retry would fail the same way.
                if not inclusive or not self._object_opaque_at(pos2_x, pos2_y):
                    continue
                if self.line_of_sight(pos1_x, pos1_y, pos2_x, pos2_y,
                                      inclusive=False, sight_heights=sight_heights) is None:
                    continue

            location_illumination = self.light_at(pos2_x, pos2_y)
            max_illumination = max(location_illumination, max_illumination)
            sighting_distance = math.floor(math.sqrt((pos1_x - pos2_x)**2 + (pos1_y - pos2_y)**2))
            has_line_of_sight = True

        if has_line_of_sight and max_illumination < 0.5:
            if self._devils_sight_covers(entity, sighting_distance):
                return True
            # Magical darkness can't be seen through, even with darkvision or blindsight.
            if self.magical_darkness_at(pos2_x, pos2_y):
                return False
            if allow_dark_vision and (force_dark_vision or entity.darkvision(sighting_distance * self.feet_per_grid)):
                return True
            blindsight = getattr(entity, "blindsight", None)
            if callable(blindsight) and blindsight(sighting_distance * self.feet_per_grid):
                return True
            return False

        return has_line_of_sight

    def can_see(self, entity, entity2, distance=None, entity_1_pos=None, entity_2_pos=None, \
                allow_dark_vision=True, active_perception=0, active_perception_disadvantage=0,\
                ignore_concealment=False,
                creature_size_min=None, heavy_cover=False):
        """
        Check if entity can see entity2
        """
        active_perception = active_perception or 0
        if entity.is_admin:
            return True
        if isinstance(entity, str):
            entity = self.entity_by_uid(entity)
        if isinstance(entity2, str):
            entity2 = self.entity_by_uid(entity2)

        if entity == entity2:
            return True

        if entity not in self.entities and entity not in self.interactable_objects:
            return False
        
        if entity2 not in self.entities and entity2 not in self.interactable_objects:
            return False

        hidden_undetected = False
        if entity2.hidden():
            _passive_perception_val = max(entity.passive_perception() or 0, active_perception)
            if _passive_perception_val < entity2.hidden_stealth:
                # Perception fails, but nonvisual senses (checked later in
                # this function) still locate the creature in range.
                hidden_undetected = True

        if entity2.concealed() and not ignore_concealment:
            if entity2.conceal_perception_dc() is None:
                return False
            if (entity.passive_perception() or 0) < entity2.conceal_perception_dc():
                return False
            if active_perception < entity2.conceal_perception_dc():
                return False

        entity2_properties = getattr(entity2, 'properties', {}) or {}
        entity2_opened = getattr(entity2, 'opened', None)

        secretish_door = bool(
            entity2.kind_of_door()
            and (
                entity2.secret()
                or entity2_properties.get('secret')
                or entity2_properties.get('secret_door')
                or entity2.secret_perception_dc() is not None
            )
        )
        viewer_revealed_secret = bool(
            getattr(entity2, 'perception_results', {}).get(entity, {}).get('revealed')
        )
        opened_secret_door = bool(
            secretish_door
            and callable(entity2_opened)
            and entity2_opened()
        )

        def mark_secret_door_revealed(reason):
            previous_result = getattr(entity2, 'perception_results', {}).get(entity, {}) or {}
            was_revealed = bool(previous_result.get('revealed'))
            if not hasattr(entity2, 'perception_results'):
                entity2.perception_results = {}
            entity2.perception_results[entity] = {
                'secret_dc': entity2.secret_perception_dc(),
                'perception_roll': None,
                'revealed': True,
                'reason': reason
            }
            if not was_revealed:
                self._log_secret_door_discovery(entity, entity2, reason=reason)

        def opened_secret_door_visible():
            if not opened_secret_door:
                return False

            origin_squares = self.entity_squares_at_pos(entity, *entity_1_pos) if entity_1_pos else self.entity_squares(entity)
            door_pos = self.position_of(entity2)
            door_edges = getattr(entity2, 'door_pos', None)
            edge_flags = [False, False, False, False]
            if isinstance(door_edges, list) and len(door_edges) == 4:
                edge_flags = [bool(edge) for edge in door_edges]
            elif isinstance(door_edges, int) and 0 <= door_edges <= 3:
                edge_flags[door_edges] = True

            target_squares = []
            edge_offsets = [(0, -1), (1, 0), (0, 1), (-1, 0)]
            for enabled, (dx, dy) in zip(edge_flags, edge_offsets):
                if not enabled:
                    continue
                target_x = door_pos[0] + dx
                target_y = door_pos[1] + dy
                if 0 <= target_x < self.size[0] and 0 <= target_y < self.size[1]:
                    target_squares.append((target_x, target_y))

            for pos1_x, pos1_y in origin_squares:
                for target_x, target_y in target_squares:
                    line_of_sight_info = self.line_of_sight(
                        pos1_x,
                        pos1_y,
                        target_x,
                        target_y,
                        distance=distance,
                        inclusive=True,
                        heavy_cover=heavy_cover,
                        creature_size_min=creature_size_min,
                    )
                    if line_of_sight_info is None:
                        continue

                    sighting_distance = math.floor(math.sqrt((pos1_x - target_x)**2 + (pos1_y - target_y)**2))
                    if sighting_distance and entity.has_blindsight():
                        if entity.blindsight(sighting_distance * self.feet_per_grid):
                            mark_secret_door_revealed('opened_visible')
                            return True
                        continue

                    if entity.is_admin:
                        mark_secret_door_revealed('opened_visible')
                        return True

                    max_illumination = max(self.light_at(target_x, target_y), self.light_at(*door_pos))
                    if allow_dark_vision and entity.darkvision(sighting_distance * self.feet_per_grid):
                        max_illumination += 0.5

                    if max_illumination > 0.0:
                        mark_secret_door_revealed('opened_visible')
                        return True

            return False

        if opened_secret_door and opened_secret_door_visible():
            return True

        if entity2.secret() and not viewer_revealed_secret and not opened_secret_door:
            secret_dc = entity2.secret_perception_dc()
            if secret_dc is None:
                return False
            _secret_perception_val = max(entity.passive_perception() or 0, active_perception)
            if _secret_perception_val < secret_dc:
                return False
            # Perception beats the DC — if this is a door, treat it as detected
            # (secret doors are opaque like walls, so normal LOS would block visibility
            # to the door's own square)
            if entity2.kind_of_door():
                mark_secret_door_revealed('perception')
                return True

        entity_1_squares = self.entity_squares_at_pos(entity, *entity_1_pos) if entity_1_pos else self.entity_squares(entity)
        entity_2_squares = self.entity_squares_at_pos(entity2, *entity_2_pos) if entity_2_pos else self.entity_squares(entity2)

        # Visible (non-secret, non-concealed) doors are always seen by an adjacent
        # viewer: a closed opaque door would otherwise block line of sight to its
        # own square, making it impossible to target the door for an attack from
        # the square next to it. A creature physically next to a door can clearly
        # see it regardless of the door's own opacity.
        if (
            entity2.kind_of_door()
            and not entity2.concealed()
            and (not entity2.secret() or viewer_revealed_secret)
        ):
            for pos1 in entity_1_squares:
                for pos2 in entity_2_squares:
                    if abs(pos1[0] - pos2[0]) <= 1 and abs(pos1[1] - pos2[1]) <= 1:
                        return True

        has_line_of_sight = False
        max_illumination = 0.0
        sighting_distance = None
        # print(f"entity_1_squares {entity_1_squares}")
        # print(f"entity_2_squares {entity_2_squares}")
        for pos1 in entity_1_squares:
            for pos2 in entity_2_squares:
                pos1_x, pos1_y = pos1
                pos2_x, pos2_y = pos2
                if pos1_x >= self.size[0] or pos1_x < 0 or pos1_y >= self.size[1] or pos1_y < 0:
                    # print(f"pos1_x {pos1_x} pos1_y {pos1_y} size {self.size}")
                    continue
                if pos2_x >= self.size[0] or pos2_x < 0 or pos2_y >= self.size[1] or pos2_y < 0:
                    # print(f"pos2_x {pos2_x} pos2_y {pos2_y} size {self.size}")
                    continue
                entity_sight_heights = (self._sight_height_above_surface(entity),
                                        self._sight_height_above_surface(entity2))
                line_of_sight_info = self.line_of_sight(pos1_x, pos1_y, pos2_x, pos2_y, distance=distance, \
                                                        inclusive=True, heavy_cover=heavy_cover,
                                                        creature_size_min=creature_size_min,
                                                        occupant=entity2,
                                                        sight_heights=entity_sight_heights)
                if line_of_sight_info is None:
                    # print(f"no line of sight from {pos1_x},{pos1_y} to {pos2_x},{pos2_y} {distance}")
                    # Obstacle-in-the-target-square peek (see can_see_square):
                    # opaque spell objects that opt in via ``see_own_square``
                    # (Wall of Thorns) are visible themselves; only what is
                    # behind them stays hidden.
                    if (distance or heavy_cover or creature_size_min
                            or not self._object_opaque_at(pos2_x, pos2_y)):
                        continue
                    line_of_sight_info = self.line_of_sight(
                        pos1_x, pos1_y, pos2_x, pos2_y,
                        inclusive=False, heavy_cover=heavy_cover,
                        creature_size_min=creature_size_min,
                        occupant=entity2, sight_heights=entity_sight_heights)
                    if line_of_sight_info is None:
                        continue

                location_illumination = self.light_at(pos2_x, pos2_y)
                # print(f"location_illumination {location_illumination}")
                max_illumination = max(location_illumination, max_illumination)
                sighting_distance = math.floor(math.sqrt((pos1_x - pos2_x)**2 + (pos1_y - pos2_y)**2))
                has_line_of_sight = True

        if not has_line_of_sight:
            return False
        
        if entity.is_admin or (entity2.kind_of_door() and not entity2.concealed() and (not entity2.secret() or viewer_revealed_secret)):
            # doors are always visible
            return True

        # Magical darkness: darkvision can't pierce it. If either the target or
        # the viewer occupies a magical-darkness square, suppress darkvision.
        in_magical_darkness = False
        for pos2 in entity_2_squares:
            if self.magical_darkness_at(pos2[0], pos2[1]):
                in_magical_darkness = True
                break
        if not in_magical_darkness:
            for pos1 in entity_1_squares:
                if self.magical_darkness_at(pos1[0], pos1[1]):
                    in_magical_darkness = True
                    break

        hidden_from_darkvision = False
        if max_illumination == 0.0 and callable(getattr(entity2, 'class_feature', None)):
            from natural20.utils.class_mechanics import evades_darkvision
            hidden_from_darkvision = evades_darkvision(entity2)

        if max_illumination < 0.5 and self._devils_sight_covers(entity, sighting_distance):
            max_illumination = 1.0
        elif (not in_magical_darkness and not hidden_from_darkvision and allow_dark_vision
                and entity.darkvision(sighting_distance * self.feet_per_grid)):
            max_illumination += 0.5

        line_of_sight_present = has_line_of_sight
        if max_illumination == 0.0:
            has_line_of_sight = False

        if (
            line_of_sight_present
            and not in_magical_darkness
            and entity.has_blindsight()
            and entity.blindsight((sighting_distance or 0) * self.feet_per_grid)
        ):
            return True

        if (
            line_of_sight_present
            and callable(getattr(entity2, 'invisible', None))
            and entity2.invisible()
        ):
            dist_ft = (sighting_distance or 0) * self.feet_per_grid
            if entity.has_blindsight() and entity.blindsight(dist_ft):
                return True
            if entity.has_effect('see_invisibility'):
                return True
            truesight = (getattr(entity, 'properties', {}) or {}).get('truesight')
            try:
                truesight = int(truesight) if truesight else 0
            except (TypeError, ValueError):
                truesight = 0
            if truesight and dist_ft <= truesight:
                return True
            return False

        if hidden_undetected:
            # Perception lost the contest: only nonvisual senses locate the
            # creature. Blindsight already returned above; truesight also
            # sees hidden creatures within range.
            truesight = (getattr(entity, 'properties', {}) or {}).get('truesight')
            try:
                truesight = int(truesight) if truesight else 0
            except (TypeError, ValueError):
                truesight = 0
            if truesight and (sighting_distance or 0) * self.feet_per_grid <= truesight:
                return True
            return False

        return has_line_of_sight

    def _devils_sight_covers(self, entity, sighting_distance):
        """Devil's Sight: normal vision in dim light and (magical) darkness in range."""
        if sighting_distance is None or not callable(getattr(entity, 'class_feature', None)):
            return False
        from natural20.utils.class_mechanics import devils_sight_range
        try:
            reach = devils_sight_range(entity)
        except Exception:
            return False
        return bool(reach) and sighting_distance * self.feet_per_grid <= reach

    def entity_squares(self, entity, squeeze=None):
        """The squares ``entity`` actually occupies on the map.

        ``squeeze=None`` (default) asks the creature: while it is squeezed
        its footprint is the reduced one the token was placed with, so
        reach, opportunity attacks, distance and targeting all see the
        single occupied cell instead of the full 2x2 — including cells
        inside the wall the body no longer covers (issue #6 item 2).
        Pass an explicit True/False to override.
        """
        if not entity:
            raise ValueError('invalid entity')
        if squeeze is None:
            squeeze = entity.squeezed() if hasattr(entity, 'squeezed') else False
        _position = self.entity_or_object_pos(entity)
        if _position is None:
            return []
        pos1_x, pos1_y = _position
        entity_1_squares = []
        # Do not let squeezing reduce occupied footprint below 1x1
        token_size = max(1, entity.token_size() - 1) if squeeze else entity.token_size()
        for ofs_x in range(token_size):
            for ofs_y in range(token_size):
                if pos1_x + ofs_x >= self.size[0] or pos1_y + ofs_y >= self.size[1]:
                    continue

                entity_1_squares.append([pos1_x + ofs_x, pos1_y + ofs_y])
        return entity_1_squares

    def bidirectionally_passable(self, entity, pos_x, pos_y, origin, battle=None, allow_squeeze=True, ignore_opposing=False):
        incorporeal = False # entity.class_feature('incorporeal_movement')
        if self.passable(entity, pos_x, pos_y, battle, allow_squeeze, origin=origin, ignore_opposing=ignore_opposing, incorporeal=incorporeal) and \
            self.passable(entity, *origin, battle, allow_squeeze, origin=(pos_x, pos_y), ignore_opposing=ignore_opposing, incorporeal=incorporeal):
            return True

    def passable(self, entity, pos_x, pos_y, battle=None, allow_squeeze=True, origin=None, ignore_opposing=False,
                 incorporeal=False, skip_elevation=False):
        def all_passable_objects(relative_x, relative_y, origin):
            for object in self.objects_at(relative_x, relative_y, reveal_concealed=True):
                if incorporeal:
                    continue
                checker = getattr(object, 'passable_for', None)
                if callable(checker):
                    if not checker(entity, origin):
                        return False
                elif not object.passable(origin):
                    return False
            return True

        if entity is None:
            return False
        if allow_squeeze and entity.token_size() > 1:
            # Squeezing only applies when terrain, objects, or map bounds block
            # the creature's normal footprint — never because another creature
            # occupies a square in open space (SRD 5.2.1 "Difficult Terrain" /
            # SRD 5.1 "Squeezing into a Smaller Space").
            terrain_fits_full = self.passable(
                entity, pos_x, pos_y, battle=None, allow_squeeze=False,
                origin=origin, ignore_opposing=True, incorporeal=incorporeal,
                skip_elevation=skip_elevation,
            )
            effective_token_size = entity.token_size() if terrain_fits_full else entity.token_size() - 1
        else:
            effective_token_size = entity.token_size()
        for ofs_x in range(effective_token_size):
            for ofs_y in range(effective_token_size):
                relative_x = pos_x + ofs_x
                relative_y = pos_y + ofs_y

                if relative_x < 0:
                    return False
                if relative_y < 0:
                    return False
                if relative_x >= self.size[0]:
                    return False
                if relative_y >= self.size[1]:
                    return False
                if self.base_map[relative_x][relative_y] == '#':
                    return False

                if not all_passable_objects(relative_x, relative_y, origin):
                    return False
                if origin and not incorporeal:
                    # Terrain elevation edges (cliffs, pits): a step that is
                    # too steep to climb or drop blocks the move unless the
                    # square is a ramp/stairs or the creature is flying.
                    if self.elevation_blocks_edge(origin, (relative_x, relative_y), entity):
                        return False
                if origin:
                    if not all_passable_objects(*origin, origin=(relative_x, relative_y)):
                        return False

                if battle and self.tokens[relative_x][relative_y]:
                    location_entity = self.tokens[relative_x][relative_y]['entity']

                    if self.tokens[relative_x][relative_y]['entity'] == entity:
                        continue
                    if not battle.opposing(location_entity, entity):
                        continue
                    if location_entity.incapacitated():
                        continue
                    if entity.class_feature('halfling_nimbleness') and (location_entity.size_identifier() - entity.size_identifier()) >= 1:
                        continue
                    if not ignore_opposing and battle.opposing(location_entity, entity) and abs(location_entity.size_identifier() - entity.size_identifier()) < 2:
                        return False

                if origin:
                    try:
                        from natural20.spell.objects.tiny_hut import force_dome_blocks_movement
                        if force_dome_blocks_movement(self, entity, tuple(origin), (relative_x, relative_y)):
                            return False
                    except Exception:
                        pass

        return True

    @staticmethod
    def _entities_can_share_space(entity, occupant):
        if occupant is None or entity is occupant:
            return entity is occupant
        # A dead creature is no longer a creature: its body is an
        # obstruction you can stand on (the game treats ordinary corpses as
        # terrain-sized objects). A corpse must never hold a square.
        try:
            if occupant.dead():
                return True
        except Exception:
            pass
        can_share = getattr(entity, 'class_feature', None)
        if callable(can_share) and can_share('swarm'):
            return True
        can_share = getattr(occupant, 'class_feature', None)
        if callable(can_share) and can_share('swarm'):
            return True
        return False
    
    def placeable(self, entity, pos_x, pos_y, battle=None, squeeze=True,
                  ignore_creature_occupants=False):
        """Can ``entity`` END here?

        ``ignore_creature_occupants=True`` asks only about terrain and
        objects ("is this square open?"), ignoring creature tokens. The SRD
        lets you move *through* any creature's square (you just can't end
        there), and creatures are not walls: a corner-cut or pass-through
        test must not fail because an ally, a downed ally or a body stands
        in the square (issue #6 items 47/50).
        """
        actually_squeezed = bool(
            squeeze and entity is not None and entity.token_size() > 1
            and not self.passable(entity, pos_x, pos_y, battle=None, allow_squeeze=False)
        )
        if not self.passable(entity, pos_x, pos_y, battle, actually_squeezed,
                             ignore_opposing=ignore_creature_occupants):
            return False

        for pos in self.entity_squares_at_pos(entity, pos_x, pos_y, actually_squeezed):
            p_x, p_y = pos
            if self.tokens[p_x][p_y] and self.tokens[p_x][p_y]['entity'] == entity:
                continue
            if self.tokens[p_x][p_y]:
                occupant = self.tokens[p_x][p_y]['entity']
                if ignore_creature_occupants:
                    pass
                elif self._entities_can_share_space(entity, occupant):
                    continue
                else:
                    return False
            if self.object_at(p_x, p_y) and not self.object_at(p_x, p_y).passable():
                return False
            if self.object_at(p_x, p_y):
                obj = self.object_at(p_x, p_y)
                # Allow ending on squares that require a jump (e.g., pits/traps);
                # these will be handled by area triggers or effects.
                if not obj.placeable() and not obj.jump_required():
                    return False

        return True

    def passable_through(self, entity, pos_x, pos_y, battle=None):
        """Can ``entity`` move THROUGH this square (SRD: you can enter any
        creature's square, you just can't end your move in a live one)?

        Terrain passability and objects still apply; creature tokens do not.
        """
        return self.placeable(entity, pos_x, pos_y, battle, squeeze=False,
                              ignore_creature_occupants=True)

    def entity_or_object_pos(self, thing):
        if isinstance(thing, Object):
            return self.interactable_objects[thing]
        else:
            return self.entities.get(thing, None)
        
    def line_of_sight(self, pos1_x, pos1_y, pos2_x, pos2_y, distance=None, \
                      inclusive=False, heavy_cover=False, entity=False, log_path=False,\
                      passability_mode=False,\
                        creature_size_min=None, occupant=None, sight_heights=None):
        squares = self.squares_in_path(pos1_x, pos1_y, pos2_x, pos2_y, inclusive=inclusive)
        squares_results = []
        prev_square = [pos1_x, pos1_y]
        # Precise eye/light heights above each square's surface for elevation
        # occlusion (e.g. (creature.eye_height_ft(), target.eye_height_ft())).
        sight_from_height_ft, sight_to_height_ft = (sight_heights or (None, None))
        elevation_blocks_los = bool(
            self.elevation_block_los and self.has_elevation()
            and elevation_rules.terrain_blocks_ray(
                self, pos1_x, pos1_y, pos2_x, pos2_y, squares=squares,
                from_height_ft=sight_from_height_ft,
                to_height_ft=sight_to_height_ft))
        try:
            from natural20.spell.objects.tiny_hut import force_dome_blocks_outside_vision
        except Exception:
            force_dome_blocks_outside_vision = None
        for index, s in enumerate(squares):
            if log_path:
                self.base_map[s[1]][s[0]] = 'H'

            if distance and index == (distance - 1):
                return None

            if passability_mode:
                for object in self.objects_at(*s):
                    if not object.passable(prev_square):
                        return None
                for object in self.objects_at(*prev_square):
                    if not object.passable(s):
                        return None
            else:
                if self.opaque(*s, origin=prev_square) or self.opaque(*prev_square, origin=s):
                    return None

                # Elevation: intervening high ground above the sight ray
                # blocks vision (ridge / pit walls).
                if elevation_blocks_los:
                    return None

                cover = self.cover_at(*s, origin=prev_square, occupant=occupant)
                if cover == 'total' and self._cover_blocks_vision(*s, origin=prev_square, occupant=occupant):
                    return None

                if heavy_cover and cover == 'three_quarter':
                    return None

                if creature_size_min and self.entity_at(*s) and self.entity_at(*s).size_identifier() >= creature_size_min:
                    return None

                if force_dome_blocks_outside_vision is not None:
                    try:
                        if force_dome_blocks_outside_vision(self, tuple(prev_square), tuple(s)):
                            return None
                    except Exception:
                        pass

            if passability_mode or entity:
                squares_results.append([self.cover_at(*s, entity=True, origin=prev_square, occupant=occupant), s])
            else:
                squares_results.append([cover, s])
            prev_square = s
        return squares_results


    def light_in_sight(self, pos1_x, pos1_y, pos2_x, pos2_y, min_distance=None, distance=None, inclusive=True, entity=False):
        squares = self.squares_in_path(pos2_x, pos2_y, pos1_x, pos1_y, inclusive=inclusive)
        min_distance_reached = True
        prev = [pos2_x, pos2_y]
        # Elevated ground between a light and a square shadows it (a light is
        # treated as ~3 ft above its surface unless the map says otherwise).
        if self.elevation_block_los and self.has_elevation() and elevation_rules.terrain_blocks_ray(
                self, pos2_x, pos2_y, pos1_x, pos1_y, squares=squares,
                from_height_ft=self.elevation_light_height_ft,
                to_height_ft=self.elevation_light_height_ft):
            return [False, False]
        for index, s in enumerate(squares):
            if min_distance and index > min_distance:
                min_distance_reached = False
            if distance and index > distance:
                return [False, False]
            if self.opaque(*s, prev) or self.opaque(*prev, s):
                return [False, False]
            if self.cover_at(*s, origin=prev, occupant=None) == 'total' and self._cover_blocks_vision(*s, origin=prev):
                return [False, False]
            prev = s

        return [min_distance_reached, True]

    def _object_opaque_at(self, pos_x, pos_y):
        """True when an object in this square marks itself as a visible obstacle.

        Opaque spell/terrain objects (Wall of Thorns, thick brush) must stay
        themselves visible: you can see the wall in front of you, you just
        cannot see what is behind it. Such objects set the ``see_own_square``
        property; ``can_see_square``/``can_see`` then allow an endpoint-only
        peek (``inclusive=False``). This is deliberately opt-in so it does NOT
        change the careful visibility rules already implemented for doors,
        secret doors and closed window shutters.
        """
        if pos_x < 0 or pos_y < 0 or pos_x >= self.size[0] or pos_y >= self.size[1]:
            return False
        if self.base_map[pos_x][pos_y] == '#':
            return False
        for obj in self.objects_at(pos_x, pos_y, reveal_concealed=True):
            if obj.properties.get('see_own_square') and obj.opaque(None):
                return True
        return False

    def opaque(self, pos_x, pos_y, origin=None):
        if pos_x < 0 or pos_y < 0 or pos_x >= self.size[0] or pos_y >= self.size[1]:
            # Out-of-bounds positions are treated as opaque (blocking line of sight)
            return True
        if self.base_map[pos_x][pos_y] == '#':
            return True
        else:
            if self.object_at(pos_x, pos_y):
                for object in self.objects_at(pos_x, pos_y, reveal_concealed=True):
                    if object.opaque(origin):
                        return True

            if origin:
                if self.object_at(*origin):
                    for object in self.objects_at(*origin, reveal_concealed=True):
                        if object.opaque((pos_x, pos_y)):
                            return True

            return False

    def squares_in_path(self, pos1_x, pos1_y, pos2_x, pos2_y, distance=None, inclusive=True):
        if [pos1_x, pos1_y] == [pos2_x, pos2_y]:
            return [(pos1_x, pos1_y)] if inclusive else []

        # Bresenham breaks ties towards its start square, so A->B and B->A
        # can clip different corners (issue #6 item 55: one-directional
        # line-of-sight through a wall corner handed the "unseen attacker"
        # advantage to whoever approached from the "lucky" direction).
        # Rasterize from a canonical endpoint so visibility is symmetric,
        # then restore the caller's start->end orientation. Skip the
        # canonicalization when a distance cutoff is requested: that limit
        # counts from the caller's own start square.
        swapped = False
        if distance is None and (pos2_x, pos2_y) < (pos1_x, pos1_y):
            cx1, cy1, cx2, cy2 = pos2_x, pos2_y, pos1_x, pos1_y
            swapped = True
        else:
            cx1, cy1, cx2, cy2 = pos1_x, pos1_y, pos2_x, pos2_y

        arrs = bresenham_line_of_sight(cx1, cy1, cx2, cy2)

        # Endpoint contract (unchanged from the pre-issue-55 behavior):
        # the caller's START square is always present; the caller's END
        # square is present only when inclusive. bresenham_line_of_sight
        # always includes its own raster start and may omit its end, so
        # fix the canonical end for the caller's start first, then the
        # canonical start for the caller's end, then restore orientation.
        if swapped:
            if arrs[-1] != (cx2, cy2):
                arrs.append((cx2, cy2))
            if not inclusive and arrs[0] == (cx1, cy1):
                arrs.pop(0)
            arrs = list(reversed(arrs))
        else:
            if inclusive and arrs[-1] != (cx2, cy2):
                arrs.append((cx2, cy2))
            if not inclusive and arrs[-1] == (cx2, cy2):
                arrs.pop()

        return remove_duplicates(arrs)

    def cover_at(self, pos_x, pos_y, entity=False, origin=None, occupant=None):
        rank = {'none': 0, 'half': 1, 'three_quarter': 2, 'total': 3}
        best = 'none'

        def consider_level(level):
            nonlocal best
            if rank.get(level, 0) > rank.get(best, 0):
                best = level

        to_pos = (pos_x, pos_y)
        from_pos = tuple(origin) if origin is not None else None
        objects = list(self.objects_at(pos_x, pos_y, reveal_concealed=True))
        if from_pos is not None:
            objects.extend(self.objects_at(from_pos[0], from_pos[1], reveal_concealed=True))
        for obj in objects:
            across = getattr(obj, 'cover_across', None)
            if not callable(across):
                continue
            try:
                consider_level(across(from_pos, to_pos, occupant) or 'none')
            except TypeError:
                consider_level(across(from_pos, to_pos) or 'none')

        obj = self.object_at(pos_x, pos_y)
        if obj is not None and not callable(getattr(obj, 'cover_across', None)):
            if obj.half_cover():
                consider_level('half')
            if obj.three_quarter_cover():
                consider_level('three_quarter')
            if obj.total_cover():
                consider_level('total')

        if best != 'none':
            return best
        if entity:
            occupant_here = self.entity_at(pos_x, pos_y)
            if occupant_here:
                return occupant_here.size_identifier()
        return 'none'

    def _cover_blocks_vision(self, pos_x, pos_y, origin=None, occupant=None):
        to_pos = (pos_x, pos_y)
        from_pos = tuple(origin) if origin is not None else None

        def consider(obj, allow_legacy_total):
            blocks = getattr(obj, 'cover_blocks_vision_across', None)
            if callable(blocks):
                try:
                    return bool(blocks(from_pos, to_pos, occupant))
                except TypeError:
                    return bool(blocks(from_pos, to_pos))
            return allow_legacy_total and bool(obj.total_cover())

        for obj in self.objects_at(pos_x, pos_y, reveal_concealed=True):
            if consider(obj, allow_legacy_total=True):
                return True
        if from_pos is not None:
            for obj in self.objects_at(from_pos[0], from_pos[1], reveal_concealed=True):
                if consider(obj, allow_legacy_total=False):
                    return True
        return False

    def has_total_cover_between(self, source, target, entity_1_pos=None, entity_2_pos=None):
        """True when a 5e total-cover obstacle (e.g. closed glass) sits between source and target."""
        source_squares = self.entity_squares_at_pos(source, *entity_1_pos) if entity_1_pos else self.entity_squares(source)
        target_squares = self.entity_squares_at_pos(target, *entity_2_pos) if entity_2_pos else self.entity_squares(target)
        for source_pos in source_squares:
            for target_pos in target_squares:
                path = self.squares_in_path(*source_pos, *target_pos, inclusive=True)
                prev = source_pos
                clear = True
                for square in path:
                    if self.cover_at(*square, origin=prev, occupant=target) == 'total':
                        clear = False
                        break
                    prev = square
                if clear:
                    return False
        return True


    def light_at(self, pos_x, pos_y):
        if pos_x < 0 or pos_y < 0 or pos_x >= self.size[0] or pos_y >= self.size[1]:
            return 0.0

        # Magical darkness overrides every other light source.
        if self._light_builder.magical_darkness_at(pos_x, pos_y):
            return 0.0

        interior_override = self._light_builder.tiny_hut_interior(pos_x, pos_y)

        if self._light_map is not None:
            intensity = self._light_map[pos_x][pos_y] + self._light_builder.light_at(pos_x, pos_y)
        else:
            intensity = self._light_builder.light_at(pos_x, pos_y)

        if interior_override is not None:
            return interior_override
        return intensity

    def magical_darkness_at(self, pos_x, pos_y):
        """True when the given square is inside a magical darkness sphere."""
        if pos_x < 0 or pos_y < 0 or pos_x >= self.size[0] or pos_y >= self.size[1]:
            return False
        return self._light_builder.magical_darkness_at(pos_x, pos_y)

    def magical_darkness_zones(self):
        """All active magical-darkness spheres on this map as plain dicts
        ``{x, y, radius_ft, spell_level}`` (see StaticLightBuilder)."""
        return self._light_builder.magical_darkness_zones()

    def light_at_entity(self, entity, pos_override=None):
        intensities = []
        if pos_override:
            entity_squares = self.entity_squares_at_pos(entity, *pos_override)
        else:
            entity_squares = self.entity_squares(entity)

        for entity_square in entity_squares:
            pos_x, pos_y = entity_square
            intensities.append(self.light_at(pos_x, pos_y))
        return max(intensities)


    def entities_in_range(self, entity, range):
        """
        Get all entities within a certain range of the entity
        @param entity: The entity to check the range of
        @param range: The range to check in feet
        @return: A list of entities within the range
        """
        entities = []
        for entity2, _position in self.entities.items():
            if entity == entity2:
                continue
            if entity2.dead():
                continue
            if self.distance(entity, entity2) * self.feet_per_grid <= range:
                entities.append(entity2)
        return entities

    def distance(self, entity1, entity2, entity_1_pos=None, entity_2_pos=None):
        if isinstance(entity1, str):
            entity1 = self.entity_by_uid(entity1)
        if isinstance(entity2, str):
            entity2 = self.entity_by_uid(entity2)
        if entity1 is None:
            raise ValueError('entity 1 param cannot be None')
        if entity2 is None:
            raise ValueError('entity 2 param cannot be None')

        if entity_1_pos is None:
            mount_uid = getattr(entity1, 'properties', {}).get('mount_uid')
            entity1 = self.entity_by_uid(mount_uid) or entity1 if mount_uid else entity1
        if entity_2_pos is None:
            mount_uid = getattr(entity2, 'properties', {}).get('mount_uid')
            entity2 = self.entity_by_uid(mount_uid) or entity2 if mount_uid else entity2


        # entity 1 squares
        entity_1_sq = self.entity_squares_at_pos(entity1, *entity_1_pos) if entity_1_pos else self.entity_squares(entity1)
        entity_2_sq = self.entity_squares_at_pos(entity2, *entity_2_pos) if entity_2_pos else self.entity_squares(entity2)

        # SRD 5.2.1 "Playing on a Grid" (p.13): a diagonal square counts
        # the same as an orthogonal one, so grid distance is the number of
        # squares travelled (Chebyshev), not the rounded-down Euclidean
        # length. (11,2)->(5,7) is six squares = 30 ft, not 35.
        distances = []
        for ent1_pos in entity_1_sq:
            for ent2_pos in entity_2_sq:
                pos1_x, pos1_y = ent1_pos
                pos2_x, pos2_y = ent2_pos
                dist = max(abs(pos1_x - pos2_x), abs(pos1_y - pos2_y))
                # Elevation: on a grid, vertical distance counts the same as
                # horizontal distance (DMG "vertical movement"), so a target
                # standing 10 ft above is 2 squares further away.
                dist = max(dist, self._elevation_distance_grids(ent1_pos, ent2_pos))
                distances.append(dist)

        return min(distances)

    def _elevation_distance_grids(self, pos1, pos2) -> int:
        if not self.has_elevation():
            return 0
        dz_ft = abs(self.elevation_ft_at(*pos1) - self.elevation_ft_at(*pos2))
        if dz_ft <= 0:
            return 0
        return int(math.ceil(dz_ft / float(self.feet_per_grid or 5)))

    def distance_to_square(self, entity, pos_x, pos_y):
        entity_squares = self.entity_squares(entity)
        distances = []
        for entity_square in entity_squares:
            pos1_x, pos1_y = entity_square
            dist = max(abs(pos1_x - pos_x), abs(pos1_y - pos_y))
            dist = max(dist, self._elevation_distance_grids((pos1_x, pos1_y), (pos_x, pos_y)))
            distances.append(dist)
        return min(distances)


    def area_trigger(self, entity, position, is_flying):
        trigger_results = []
        for k, _prop in self.area_triggers.items():
            if not k.dead():
                _area_handler_results = k.area_trigger_handler(entity, position, is_flying)
                if _area_handler_results:
                    trigger_results += _area_handler_results
        trigger_results = [result for result in trigger_results if result is not None]

        return trigger_results


    def activate_map_triggers(self, trigger_type, source, opt=None):
        if opt is None:
            opt = {}
        if trigger_type in self.triggers:
            entries = self.triggers[trigger_type]
            entries = entries if isinstance(entries, list) else [entries]
            for trigger in entries:
                if not isinstance(trigger, dict):
                    continue
                if trigger.get('if') and not source.eval_if(trigger.get('if'), opt):
                    continue

                if trigger['type'] == 'message':
                    ui = opt.get('ui_controller')
                    if ui is not None:
                        ui.show_message(trigger['content'])
                    else:
                        # No per-source UI controller (e.g. top-of-round map
                        # triggers): fall back to the shared console log.
                        self.session.event_manager.received_event(
                            {'event': 'console', 'source': source,
                             'message': trigger['content']})
                elif trigger['type'] == 'battle_end':
                    return 'battle_end'
                elif trigger['type'] == 'teleport_destinations':
                    # Map event grants/revokes Teleport destinations
                    # (docs/TELEPORT_DESTINATIONS.md).
                    from natural20.utils.teleport_destinations import apply_destination_ops
                    applied, errors = apply_destination_ops(
                        self.session, trigger.get('destinations') or [],
                        source=source, battle=opt.get('battle'))
                    for line in errors:
                        self.session.event_manager.received_event(
                            {'event': 'console', 'source': source, 'message': line})
                else:
                    raise ValueError(f"unknown trigger type {trigger['type']}")

    def items_on_the_ground(self, entity):
        target_squares = entity.melee_squares(self)
        target_squares += self.entity_squares(entity)

        available_objects = [obj for square in target_squares for obj in self.objects_at(*square) if obj]

        ground_objects = [obj for obj in available_objects if isinstance(obj, Ground)]
        result = []
        for obj in ground_objects:
            items = [name for name, meta in obj.inventory.items() if meta['qty'] > 0]
            if items:
                result.append((obj, items))

        return result

    def _serialize_entity_value(self, ent):
        if ent is None:
            return None
        uid = str(getattr(ent, 'entity_uid', None) or self.session.uid_for(ent) or '')
        seen = getattr(self.session, '_entity_serialize_seen', None)
        if seen is not None and uid and uid in seen:
            return {'_entity_uid': uid}
        if seen is not None and uid:
            seen.add(uid)
        return ent

    def _resolve_entity_stub(self, value):
        if isinstance(value, dict) and value.get('_entity_uid'):
            return self.session.entity_registry.get(value.get('_entity_uid'))
        return value

    @staticmethod
    def from_dict(data):
        session = data['session']
        battle_map = Map(session, None, properties=data['properties'], skip_setup=True)

        def _pin(entity):
            # Register (undo-instrumented) and hold a strong registry reference so
            # reloaded map objects survive GC exactly like freshly placed ones
            # (Map.place_object pins). Registry.register alone keeps only weak
            # refs, and a full gc.collect() can then reclaim the objects while the
            # ObjectsGrid still references their uids — leaving tiles silently
            # unresolvable (e.g. kind_of_door diverging between the original and
            # the reloaded map). See tests/test_serialization.py.
            try:
                session.register_entity(entity)
            except Exception:
                pass
            try:
                session.entity_registry.pin(entity)
            except Exception:
                pass

        # Pre-register entity instances from original mapping before wrapping
        resolved_entities = {}
        try:
            for ent, pos in list((data.get('entities') or {}).items()):
                live = battle_map._resolve_entity_stub(ent) if not isinstance(ent, str) else session.entity_registry.get(ent)
                if isinstance(ent, str):
                    live = live or session.entity_registry.get(ent)
                    if live is None:
                        continue
                    resolved_entities[live] = pos
                    _pin(live)
                    continue
                if live is None:
                    live = ent
                if isinstance(live, dict) and live.get('_entity_uid'):
                    live = session.entity_registry.get(live.get('_entity_uid'))
                if live is None:
                    continue
                _pin(live)
                resolved_entities[live] = pos
        except Exception:
            resolved_entities = data.get('entities') or {}
        if not resolved_entities:
            resolved_entities = data.get('entities') or {}
            try:
                for ent in list(resolved_entities.keys()):
                    if not isinstance(ent, str) and not isinstance(ent, dict):
                        _pin(ent)
            except Exception:
                pass
        # Entities/interactables as UID-backed maps (accepting object-keyed dicts)
        battle_map.entities = EntitiesUIDMap(session, resolved_entities)
        # Tokens grid reconstructed cell-by-cell
        battle_map.tokens = TokensGrid(session, battle_map.size[0], battle_map.size[1])
        battle_map.base_map = data['base_map']
        battle_map.base_map_1 = data['base_map_1']
        battle_map.base_map_2 = data['base_map_2']
        # Terrain elevation grid (meters) survives save/load even when the
        # map properties predate it.
        if 'raw_elevation' in data:
            battle_map.raw_elevation = data['raw_elevation']
            battle_map.elevation_ft = elevation_rules.elevation_grid_ft(battle_map.raw_elevation)
        # Rebuild objects grid and set map on contained objects
        battle_map.objects = ObjectsGrid(session, battle_map.size[0], battle_map.size[1])
        battle_map.legend = data['legend']
        battle_map.name = data['name']
        battle_map.area_triggers = data['area_triggers']

        for row in range(battle_map.size[0]):
            for column in range(battle_map.size[1]):
                # tokens
                token_cell = None
                try:
                    token_cell = data['tokens'][row][column]
                except Exception:
                    token_cell = None
                if token_cell:
                    raw_entity = token_cell.get('entity')
                    if isinstance(raw_entity, dict) and raw_entity.get('_entity_uid'):
                        raw_entity = session.entity_registry.get(raw_entity.get('_entity_uid'))
                    battle_map.tokens[row][column] = {
                        'entity': raw_entity,
                        'token': token_cell.get('token')
                    }
                # objects
                for obj in data['objects'][row][column]:
                    obj.map = battle_map
                    battle_map.objects[row][column].append(obj)

        interactable_objects = data['interactable_objects']
        for obj in interactable_objects:
            obj.map = battle_map
            try:
                _pin(obj)
            except Exception:
                pass
        battle_map.interactable_objects = EntitiesUIDMap(session, interactable_objects)
        battle_map.meta_map = data['meta_map']
        battle_map._compute_lights()

        # Restore player spawn slots (allocations survive save/load).
        raw_slots = data.get('player_spawn_points')
        if raw_slots:
            battle_map._load_player_spawn_points(raw_slots)
        else:
            battle_map._load_player_spawn_points(battle_map.properties.get('player_spawn_points') or [])

        try:
            for entity in list(data['entities'].keys()):
                _pin(entity)
        except Exception:
            pass
        try:
            for obj in list(interactable_objects):
                _pin(obj)
        except Exception:
            pass

        # Optionally backfill objects present in the object grid
        try:
            for x in range(battle_map.size[0]):
                for y in range(battle_map.size[1]):
                    for obj in battle_map.objects[x][y]:
                        _pin(obj)
        except Exception:
            pass

        # lazy resolve
        for entity in battle_map.entities:
            for casted_effects in entity.casted_effects:
                if 'target' in casted_effects:
                    if isinstance(casted_effects['target'], str):
                        casted_effects['target'] = battle_map.entity_by_uid(casted_effects['target'])
                    if 'effect' in casted_effects:
                        effect = casted_effects['effect']
                        for attr in ('source', 'target'):
                            value = getattr(effect, attr, None)
                            if isinstance(value, str):
                                setattr(effect, attr, battle_map.entity_by_uid(value))
                            elif isinstance(value, list):
                                setattr(effect, attr, [battle_map.entity_by_uid(v) if isinstance(v, str) else v
                                                       for v in value])

        return battle_map



    def to_dict(self)->dict:
        # Build UID-indexed helper maps for future-proof serialization
        try:
            entities_uid = {str(getattr(ent, 'entity_uid', self.session.uid_for(ent))): pos for ent, pos in self.entities.items()}
        except Exception:
            entities_uid = {}
        try:
            interactable_objects_uid = {str(getattr(obj, 'entity_uid', self.session.uid_for(obj))): pos for obj, pos in self.interactable_objects.items()}
        except Exception:
            interactable_objects_uid = {}

        serialized_entities = {}
        for ent, pos in self.entities.items():
            value = self._serialize_entity_value(ent)
            if isinstance(value, dict) and value.get('_entity_uid'):
                serialized_entities[value['_entity_uid']] = pos
            else:
                serialized_entities[ent] = pos

        # Backward-compatible shapes for objects and tokens
        objects_grid = [[list(self.objects[x][y]) for y in range(self.size[1])] for x in range(self.size[0])]
        tokens_grid = [[
            ({'entity': self._serialize_entity_value(self.tokens[x][y]['entity']), 'token': self.tokens[x][y]['token']} if self.tokens[x][y] else None)
            for y in range(self.size[1])
        ] for x in range(self.size[0])]

        map_hash = {
            'name': self.name,
            'size': self.size,
            'feet_per_grid': self.feet_per_grid,
            'legend': self.legend,
            'properties': self.properties,
            'session': self.session,
            'entities': serialized_entities,
            'entities_uid': entities_uid,
            'interactable_objects': {obj: pos for obj, pos in self.interactable_objects.items()},
            'interactable_objects_uid': interactable_objects_uid,
            'base_map': self.base_map,
            'base_map_1': self.base_map_1,
            'base_map_2': self.base_map_2,
            'raw_elevation': self.raw_elevation,
            'objects': objects_grid,
            'tokens': tokens_grid,
            'meta_map': self.meta_map,
            'area_triggers': self.area_triggers
        }

        # Snapshot player spawn slot allocations so save/load preserves who
        # owns which slot (slots themselves come from properties on reload).
        if self.player_spawn_points:
            map_hash['player_spawn_points'] = [dict(slot) for slot in self.player_spawn_points]

        return map_hash
