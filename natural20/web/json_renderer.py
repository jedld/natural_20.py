import numpy as np
import pdb
from natural20.map import Map
from natural20.battle import Battle
from natural20.item_library.door_object import DoorObject, DoorObjectWall
from natural20.item_library.window_object import WindowObjectWall
from natural20.item_library.common import Ground
from natural20.web.object_quick_interactions import (
    door_open_approach_anchors,
    door_quick_interact_anchor,
    entity_quick_interact_actions_for,
    object_quick_interact_anchor,
    pov_self_quick_interact_actions_for,
    pov_self_quick_interact_anchor,
    quick_interact_actions_for,
    quick_interact_layout_for,
)
from natural20.utils.localization import localize_quick_interact_actions
from natural20.item_library.teleporter import Teleporter
from natural20.item_library.chasm import Chasm
from natural20.spell.objects.grease_surface import GreaseSurface
from natural20.spell.objects.stinking_cloud_gas import StinkingCloudGas
from natural20.spell.objects.tiny_hut import TinyHutDome
from natural20.spell.mirror_image_spell import MirrorImageSpell
import logging
from natural20.web.terrain_tooltip import build_terrain_tooltip
from natural20.web.grapple_info import grapple_tile_attributes
from natural20.web.death_save_info import death_save_tile_attributes
from natural20.utils.magical_aura import magical_auras_for_tile, viewer_has_detect_magic
from natural20.utils.creature_auras import creature_auras


def _is_empty_terrain_object(obj):
    """True for floor tiles with nothing to show (no loot, notes, or token)."""
    if not isinstance(obj, Ground):
        return False
    inventory = getattr(obj, 'inventory', None) or {}
    if inventory:
        return False
    has_notes = getattr(obj, 'has_notes', None)
    if callable(has_notes) and has_notes():
        return False
    return True


def _call_flag(obj, name):
    method = getattr(obj, name, None)
    if callable(method):
        try:
            return bool(method())
        except Exception:
            return False
    return bool(method)


def _fixture_state(obj):
    """Opened/locked/cover/facing fields used by the 3D VTT fixture meshes."""
    props = getattr(obj, 'properties', None) or {}
    facing = None
    face_fn = getattr(obj, 'facing', None)
    if callable(face_fn):
        try:
            resolved = face_fn()
        except Exception:
            resolved = None
        facing = resolved or getattr(obj, 'front_direction', None)
    if facing == 'auto':
        facing = None
    obj_type = getattr(obj, 'type', None) or props.get('type')
    light = None
    try:
        lp = obj.light_properties() if hasattr(obj, 'light_properties') else None
        if isinstance(lp, dict) and (lp.get('bright') or lp.get('dim')):
            light = {'bright': lp.get('bright', 0), 'dim': lp.get('dim', 0)}
    except Exception:
        light = None
    if light is None:
        raw = props.get('light')
        if isinstance(raw, dict) and (raw.get('bright') or raw.get('dim')):
            light = {'bright': raw.get('bright', 0), 'dim': raw.get('dim', 0)}
    lit = getattr(obj, 'lit', None)
    if lit is None and callable(getattr(obj, 'is_lit', None)):
        try:
            lit = bool(obj.is_lit())
        except Exception:
            lit = None
    if lit is None:
        lit = bool(light)
    activated = getattr(obj, 'activated', None)
    disarmed = getattr(obj, 'disarmed', None)
    vtt = props.get('vtt3d') if isinstance(props.get('vtt3d'), dict) else {}
    squares = props.get('squares')
    if not isinstance(squares, list):
        squares = vtt.get('squares')
    height = props.get('height')
    if height is None:
        height = vtt.get('height')
    style = props.get('style') or vtt.get('style') or vtt.get('walls')
    if 'solid' in props:
        solid = bool(props.get('solid'))
    elif 'solid' in vtt:
        solid = bool(vtt.get('solid'))
    else:
        solid = None

    def _opt_bool(key):
        if key in props and props.get(key) is not None:
            return bool(props.get(key))
        if key in vtt and vtt.get(key) is not None:
            return bool(vtt.get(key))
        return None

    open_well = _opt_bool('open_well')
    wall_attached = _opt_bool('wall_attached')
    fall_distance = props.get('fall_distance')
    if fall_distance is None:
        fall_distance = vtt.get('fall_distance')
    return {
        'type': obj_type,
        'opened': _call_flag(obj, 'opened'),
        'locked': _call_flag(obj, 'locked') or bool(getattr(obj, 'is_locked', False)),
        'cover': props.get('cover'),
        'facing': facing,
        'hide_map_token': bool(props.get('hide_map_token')),
        'light': light,
        'lit': bool(lit),
        'activated': bool(activated) if activated is not None else False,
        'disarmed': bool(disarmed) if disarmed is not None else False,
        'concealed': _call_flag(obj, 'concealed'),
        'secret': _call_flag(obj, 'secret'),
        'squares': squares,
        'height': height,
        'style': style,
        'solid': solid,
        'open_well': open_well,
        'wall_attached': wall_attached,
        'fall_distance': fall_distance,
    }

class JsonRenderer:
    def __init__(self, map: Map, battle: Battle=None, padding=None, logger=None, reveal_all_notes=False):
        self.map = map
        self.battle = battle
        self.padding = padding
        self.reveal_all_notes = bool(reveal_all_notes)
        if logger is None:
            self.logger = logging.getLogger(__name__)
        else:
            self.logger = logger

    def _team_group_for(self, entity):
        """Battle group (team) for an entity, or None outside battle/team play.

        Used both for the border tints and for the generic ``team`` tile
        attribute (consumed by the VTT minimap to color ally/enemy dots).
        """
        if self.battle and hasattr(self.battle, 'entities') and entity in self.battle.entities:
            try:
                return self.battle.entity_group_for(entity)
            except Exception:
                return None
        return getattr(entity, 'group', None)

    def _pov_relation_for(self, entity, entity_pov):
        """'self' | 'ally' | 'enemy' for ``entity`` relative to the viewer's
        POV entity/entities (``None`` when the viewer has no POV, e.g. the
        DM). Consumed by the VTT minimap to color entity dots; battle
        allies/opposing and campaign group enemies take precedence, then a
        shared-team check, then an NPC-vs-PC fallback.
        """
        if entity_pov is None:
            return None
        if not isinstance(entity_pov, list):
            entity_pov = [entity_pov]
        if not entity_pov:
            return None
        uid = getattr(entity, 'entity_uid', None)
        for pov in entity_pov:
            if pov is entity or (uid is not None and getattr(pov, 'entity_uid', None) == uid):
                return 'self'
        pov0 = entity_pov[0]
        if self.battle is not None:
            try:
                if self.battle.allies(entity, pov0):
                    return 'ally'
                if self.battle.opposing(entity, pov0):
                    return 'enemy'
            except Exception:
                self.logger.exception('pov_relation battle check failed')
        g_ent = self._team_group_for(entity)
        g_pov = self._team_group_for(pov0)
        if g_ent is not None and g_pov is not None:
            if str(g_ent) == str(g_pov):
                return 'ally'
            session = getattr(self.map, 'session', None)
            if session is not None:
                try:
                    if session.opposing(g_ent, g_pov):
                        return 'enemy'
                except Exception:
                    pass
            # Distinct authored groups that are neither listed allies nor
            # battle mates read as opposing sides on the minimap.
            return 'enemy'

        def _is_npc(other):
            return callable(getattr(other, 'is_npc', None)) and other.is_npc()

        return 'enemy' if _is_npc(entity) != _is_npc(pov0) else 'ally'

    def _team_visuals_for(self, entity):
        web_extensions = (self.map.properties.get('extensions') or {}).get('web') or {}
        team_border_tints = web_extensions.get('team_border_tints') or {}
        if not team_border_tints:
            return None, None

        group = self._team_group_for(entity)
        if group is None:
            return None, None

        tint = team_border_tints.get(group)
        if not tint:
            return None, None

        return group, tint

    def _detect_magic_sense_tile(self, x, y, viewers, session, soft_shadow_direction):
        """Fog-of-war tile that only reveals magical auras sensed through obstacles."""
        if not viewers or session is None:
            return None
        auras = magical_auras_for_tile(session, self.map, x, y, viewers)
        if not auras:
            return None
        return {
            'x': x,
            'y': y,
            'difficult': False,
            'line_of_sight': False,
            'detect_magic_sense': True,
            'light': 0.0,
            'opacity': 1.0,
            'soft_shadow_direction': soft_shadow_direction,
            'magical_auras': auras,
            'conversation_languages': [],
            'objects': [],
        }

    def _resolve_entity_pov(self, entity_pov):
        """Return (pov entities, optional viewer map for cross-floor stack POV)."""
        if entity_pov is None:
            return None, None
        pov_list = entity_pov if isinstance(entity_pov, list) else [entity_pov]
        pov_list = [e for e in pov_list if e is not None]
        if not pov_list:
            return None, None

        on_map = [e for e in pov_list if e in self.map.entities]
        stack = getattr(self.map, 'map_stack', None)
        if stack is not None:
            placements = []
            for floor in stack.floors:
                on_floor = [e for e in pov_list if e in floor.map.entities]
                if on_floor:
                    placements.append((floor, on_floor))
            if placements:
                placements.sort(key=lambda item: item[0].elevation_ft, reverse=True)
                floor, on_floor = placements[0]
                resolved = on_floor if len(on_floor) > 1 else on_floor[0]
                if floor.map is self.map:
                    return resolved, None
                return resolved, floor.map
        if on_map:
            resolved = on_map if len(on_map) > 1 else on_map[0]
            return resolved, None

        return None, None

    def render(self, entity_pov=None, path=None, select_pos=None, stack_peek_config=None):
        if path is None:
           path = []
        pov_viewer_map = None
        if stack_peek_config is None:
            entity_pov, pov_viewer_map = self._resolve_entity_pov(entity_pov)
        if entity_pov is not None and not isinstance(entity_pov, list):
            entity_pov = [entity_pov]
        result = []
        entity_pov_locations = None
        width, height = self.map.size

        # Per-render memoization for Map.light_at (called up to 9x per tile via
        # the soft-shadow neighbor loop).
        _map_light_at = self.map.light_at
        _light_cache = {}
        def light_at(x, y):
            key = (x, y)
            v = _light_cache.get(key)
            if v is None:
                v = _map_light_at(x, y)
                _light_cache[key] = v
            return v

        # Per-render memoization for Map.opaque() (called by line_of_sight for
        # every tile along the LOS path).  This is the dominant cost during
        # render — opening a door extends LOS and triggers many opaque() calls.
        # Cache key: ((x, y), (origin_x, origin_y))  where origin is optional.
        _opaque_cache: dict = {}
        _map_opaque = self.map.opaque
        def cached_opaque(x, y, origin=None):
            # Convert list to tuple for hashable cache key (line_of_sight passes lists)
            if isinstance(origin, list):
                origin_key = tuple(origin)
            else:
                origin_key = origin
            key = (x, y, origin_key)
            v = _opaque_cache.get(key)
            if v is None:
                v = _map_opaque(x, y, origin=origin)
                _opaque_cache[key] = v
            return v

        _cover_cache: dict = {}
        _map_cover_at = self.map.cover_at
        def cached_cover_at(x, y, entity=False, origin=None, occupant=None):
            if isinstance(origin, list):
                origin_key = tuple(origin)
            else:
                origin_key = origin
            occ_key = id(occupant) if occupant is not None else None
            key = (x, y, bool(entity), origin_key, occ_key)
            v = _cover_cache.get(key)
            if v is None:
                v = _map_cover_at(x, y, entity, origin=origin, occupant=occupant)
                _cover_cache[key] = v
            return v

        # objects_at is queried by both tile rendering and difficult-terrain /
        # door checks. Reuse the same result for each tile during this render.
        _objects_cache: dict = {}
        _map_objects_at = self.map.objects_at
        def cached_objects_at(x, y, match=None, reveal_concealed=False):
            match_key = tuple(match) if isinstance(match, list) else match
            key = (x, y, match_key, bool(reveal_concealed))
            v = _objects_cache.get(key)
            if v is None:
                v = _map_objects_at(
                    x, y, match=match, reveal_concealed=reveal_concealed,
                )
                _objects_cache[key] = v
            return v

        # Monkey-patch Map.opaque / Map.light_at / Map.cover_at so line_of_sight
        # and can_see_square reuse this render's caches. objects_at also avoids
        # duplicate work between tile rendering and terrain/door lookups.
        _original_opaque = self.map.opaque
        _original_light_at = self.map.light_at
        _original_cover_at = self.map.cover_at
        _original_objects_at = self.map.objects_at
        self.map.opaque = cached_opaque
        self.map.light_at = light_at
        self.map.cover_at = cached_cover_at
        self.map.objects_at = cached_objects_at

        # Per-render memoization for the entity-geometry chain:
        # can_see_square asks entity_squares + _sight_height_above_surface per
        # (tile, viewer), and each rebuilds token_size/size/eye_height — which
        # used to re-scan equipped items per call. Entity positions/posture do
        # not change mid-render, so memoize them for this render.
        _squares_cache: dict = {}
        _map_entity_squares = self.map.entity_squares
        def cached_entity_squares(entity, squeeze=None):
            key = (id(entity), None if squeeze is None else bool(squeeze))
            v = _squares_cache.get(key)
            if v is None:
                v = [list(sq) for sq in _map_entity_squares(entity, squeeze=squeeze)]
                _squares_cache[key] = v
            # Fresh copy: callers historically got a new list each call.
            return [sq[:] for sq in v]

        _sight_height_cache: dict = {}
        _map_sight_height = self.map._sight_height_above_surface
        def cached_sight_height(entity):
            key = id(entity)
            v = _sight_height_cache.get(key)
            if v is None:
                v = _map_sight_height(entity)
                _sight_height_cache[key] = v
            return v

        _original_entity_squares = self.map.entity_squares
        _original_sight_height = self.map._sight_height_above_surface
        self.map.entity_squares = cached_entity_squares
        self.map._sight_height_above_surface = cached_sight_height

        # Per-render memoization for can_see_square (called per tile per POV entity).
        _can_see_square_cache: dict = {}

        def cached_can_see_square(entity, pos, force_dark_vision=False, inclusive=None):
            key = (id(entity), pos, force_dark_vision, inclusive)
            v = _can_see_square_cache.get(key)
            if v is None:
                if stack_peek_config is not None:
                    from natural20.map_stack_los import stack_peek_visible_at
                    v = stack_peek_visible_at(
                        stack_peek_config['stack'],
                        entity,
                        stack_peek_config['viewer_map'],
                        self.map,
                        pos[0],
                        pos[1],
                    )
                elif pov_viewer_map is not None and pov_viewer_map is not self.map:
                    stack = getattr(self.map, 'map_stack', None)
                    if stack is not None:
                        wx, wy, _ = stack.local_to_world(self.map.name, pos[0], pos[1])
                        viewer_local = stack.world_to_local(wx, wy, pov_viewer_map.name)
                        if viewer_local is not None:
                            v = pov_viewer_map.can_see_square(
                                entity,
                                viewer_local,
                                force_dark_vision=force_dark_vision,
                                inclusive=inclusive,
                            )
                        else:
                            from natural20.map_stack_los import stack_base_visible_from_overlay
                            v = stack_base_visible_from_overlay(
                                stack, entity, pov_viewer_map, self.map, wx, wy,
                            )
                    else:
                        v = False
                else:
                    v = self.map.can_see_square(
                        entity, pos, force_dark_vision=force_dark_vision, inclusive=inclusive,
                    )
                _can_see_square_cache[key] = v
            return v

        # Per-render memoization for can_see(entity, target) (called per object/entity).
        _can_see_entity_cache: dict = {}

        def cached_can_see(entity, target, allow_dark_vision=True, active_perception=0):
            key = (id(entity), id(target), allow_dark_vision, active_perception)
            v = _can_see_entity_cache.get(key)
            if v is None:
                if pov_viewer_map is not None and pov_viewer_map is not self.map:
                    stack = getattr(self.map, 'map_stack', None)
                    if stack is not None:
                        try:
                            if entity in pov_viewer_map.entities and target in self.map.entities:
                                from natural20.map_stack_los import stack_can_see
                                v = stack_can_see(
                                    stack, entity, target, pov_viewer_map, self.map, battle=self.battle,
                                )
                            elif self.battle is not None:
                                m1 = self.battle.map_for(entity)
                                m2 = self.battle.map_for(target)
                                if m1 and m2 and m1 is not m2:
                                    v = self.battle.can_see(
                                        entity, target,
                                        allow_dark_vision=allow_dark_vision,
                                        active_perception=active_perception,
                                    )
                        except Exception:
                            v = None
                    if v is None:
                        v = False
                else:
                    v = self.map.can_see(
                        entity, target,
                        allow_dark_vision=allow_dark_vision,
                        active_perception=active_perception,
                    )
                _can_see_entity_cache[key] = v
            return v

        if entity_pov is not None and len(entity_pov) > 0:
            entity_pov_locations = []
            if not isinstance(entity_pov, list):
                entity_pov = [entity_pov]
            for entity in entity_pov:
                if entity:
                    if stack_peek_config is not None:
                        viewer_map = stack_peek_config['viewer_map']
                        stack = stack_peek_config['stack']
                        for pos in viewer_map.entity_squares(entity):
                            wx, wy, _ = stack.local_to_world(viewer_map.name, pos[0], pos[1])
                            entity_pov_locations.append((wx, wy))
                    elif pov_viewer_map is not None:
                        stack = getattr(self.map, 'map_stack', None)
                        for pos in pov_viewer_map.entity_squares(entity):
                            if stack is not None:
                                wx, wy, _ = stack.local_to_world(pov_viewer_map.name, pos[0], pos[1])
                                local = stack.world_to_local(wx, wy, self.map.name)
                                if local is not None:
                                    entity_pov_locations.append(local)
                            else:
                                entity_pov_locations.append(pos)
                    else:
                        for pos in self.map.entity_squares(entity):
                            entity_pov_locations.append(pos)

        self.logger.debug(f"entity_pov_locations: {entity_pov_locations}")
        pov_list = entity_pov
        if pov_list is not None and not isinstance(pov_list, list):
            pov_list = [pov_list]
        pov_list = [e for e in (pov_list or []) if e]
        detect_magic_viewers = [e for e in pov_list if viewer_has_detect_magic(e)]
        session = getattr(self.map, 'session', None)
        unseen_markers = {}
        if self.battle is not None and pov_list:
            try:
                from natural20.utils.unseen_targets import markers_for
                unseen_markers = markers_for(
                    self.battle, [e for e in pov_list if self.battle.map_for(e) is self.map],
                )
            except Exception:
                self.logger.exception('unseen marker computation failed')
                unseen_markers = {}

        # Pre-compute adjacency cache: tiles adjacent (8-way) to any POV position
        # are always visible — skip the full can_see_square Bresenham walk.
        _adj_visible: set[tuple[int, int]] = set()
        _entity_pov_on_map = [e for e in pov_list if e in self.map.entities]
        for _ep in _entity_pov_on_map:
            for _sx, _sy in self.map.entity_squares(_ep):
                for _dx in (-1, 0, 1):
                    for _dy in (-1, 0, 1):
                        nx, ny = _sx + _dx, _sy + _dy
                        if 0 <= nx < self.map.size[0] and 0 <= ny < self.map.size[1]:
                            _adj_visible.add((nx, ny))
        # Also mark the POV position itself as always visible.
        for _ep in _entity_pov_on_map:
            for _sx, _sy in self.map.entity_squares(_ep):
                _adj_visible.add((_sx, _sy))

        if self.padding:
            width += self.padding[0]
            height += self.padding[1]
            x_offset = self.padding[0] // 2
            y_offset = self.padding[1] // 2
        else:
            x_offset = 0
            y_offset = 0

        try:
            for index_1 in range(width):
                x = index_1 - x_offset
                result_row = []
                for index_2 in range(height):
                    has_darkvision = False
                    hidden_door_tile = False
                    hidden_door_line_of_sight = False
    
                    y = height - index_2 - 1 - y_offset
                    soft_shadow_direction = [0,0,0,0,0,0,0,0]
    
                    # Padding tiles outside map bounds should not run LOS/light
                    # calculations; they are always hidden placeholders.
                    if x < 0 or y < 0 or x >= self.map.size[0] or y >= self.map.size[1]:
                        result_row.append({'x': x, 'y': y, 'difficult': False, 'line_of_sight': False, 'light': 0.0, 'opacity': 0.0, 'soft_shadow_direction': soft_shadow_direction})
                        continue
    
                    if entity_pov is not None:
                        # Optimized distance: avoid numpy array allocation per tile
                        if entity_pov_locations:
                            distance_to_square = min(
                                ((x - pos[0]) ** 2 + (y - pos[1]) ** 2) ** 0.5
                                for pos in entity_pov_locations
                            )
                        else:
                            distance_to_square = None

                        # Use generator expressions (no list brackets) to enable short-circuiting —
                        # stops evaluating entities as soon as one returns True instead of checking
                        # every POV entity for every tile.
                        if distance_to_square is not None and any(e.darkvision(distance_to_square * self.map.feet_per_grid) for e in entity_pov if e):
                            has_darkvision = True
                        else:
                            has_darkvision = False

                        # Adjacent-tile shortcut: skip full can_see_square Bresenham walk
                        # for tiles orthogonally or diagonally adjacent to any POV position.
                        if (x, y) in _adj_visible:
                            # Adjacent tiles are always visible — skip the "not visible"
                            # early-exit block and fall through to normal rendering.
                            pass
                        elif len(entity_pov) > 0:
                            if not any(cached_can_see_square(entity, (x, y)) for entity in entity_pov):
                                if any(cached_can_see_square(entity, (x, y), force_dark_vision=True) for entity in entity_pov):
                                    result_row.append({'x': x, 'y': y, 'difficult': self.map.difficult_terrain(entity, x, y), 'line_of_sight': True, 'light': 0.0, 'opacity': 0.95, 'soft_shadow_direction': soft_shadow_direction})
                                    continue
                                # check if there is a door like object in the square
                                if self.map.kind_of_door(x, y):
                                    hidden_door_tile = True
                                    hidden_door_line_of_sight = any(cached_can_see_square(entity, (x, y), force_dark_vision=True, inclusive=False) for entity in entity_pov)
                                else:
                                    sense_tile = self._detect_magic_sense_tile(
                                        x, y, detect_magic_viewers, session, soft_shadow_direction,
                                    )
                                    if sense_tile:
                                        result_row.append(sense_tile)
                                    else:
                                        result_row.append({'x': x, 'y': y, 'difficult': False, 'line_of_sight': False, 'light': 0.0, 'opacity': 1.0, 'soft_shadow_direction': soft_shadow_direction})
                                    continue
    
                    object_entities = self.map.objects_at(x, y)
                    entity = self.map.entity_at(x, y)
                    stack = getattr(self.map, 'map_stack', None)
                    peek_through = False
                    stack_opening = False
                    if stack is not None:
                        wx, wy, _ = stack.local_to_world(self.map.name, x, y)
                        peek_through = stack.is_window_at(wx, wy, self.map.name)
                        stack_opening = stack.is_stack_opening(wx, wy)
                    light = 0.0 if hidden_door_tile else light_at(x, y)
    
                    darkvision_color = False
                    if has_darkvision and not hidden_door_tile:
                        if light == 0.0:
                            darkvision_color = True
                        light += 0.5
    
                    opacity = 0.9 if hidden_door_tile else 1.0 - max(min(1.0, light), 0.2)
    
    
                    soft_shadow_index = 0
                    for offset_x in [-1, 0, 1]:
                        for offset_y in [-1, 0, 1]:
                            if offset_x == 0 and offset_y == 0:
                                continue
                            if x + offset_x < 0 or y + offset_y < 0 or x + offset_x >= self.map.size[0] or y + offset_y >= self.map.size[1]:
                                soft_shadow_direction[soft_shadow_index] = 0
                            elif light_at(x + offset_x, y + offset_y) > light:
                                soft_shadow_direction[soft_shadow_index] = 1
                            else:
                                soft_shadow_direction[soft_shadow_index] = 0
                            soft_shadow_index += 1
    
                    shared_attributes = {
                        'x': x,
                        'y': y,
                        'difficult': False if hidden_door_tile else self.map.difficult_terrain(entity, x, y),
                        'blocked': self.map.base_map[x][y] == '#',
                        'door': bool(self.map.kind_of_door(x, y)),
                        'line_of_sight': hidden_door_line_of_sight if hidden_door_tile else True,
                        'light': light,
                        'soft_shadow_direction': soft_shadow_direction,
                        'opacity': opacity,
                        'has_darkvision': has_darkvision,
                        'darkvision_color': darkvision_color,
                        'is_flying': entity.is_flying() if entity else False,
                        'conversation_languages': [],
                        'peek_through': peek_through,
                        'stack_opening': stack_opening,
                    }
                    # Magical Darkness (spell) square: the 2D VTT renders a
                    # rolling smoke cloud over these tiles.
                    shared_attributes['magical_darkness'] = self.map.magical_darkness_at(x, y)
                    # Terrain elevation (feet from baseline, may be negative
                    # for pits) + 8-bit edge masks for 2D contour rendering.
                    if self.map.has_elevation():
                        shared_attributes['elevation_ft'] = self.map.elevation_ft_at(x, y)
                        shared_attributes['elevation_edges'] = self.map.elevation_edge_lines(x, y)
                        shared_attributes['cliff_edges'] = self.map.elevation_cliff_edges(x, y)
                        if self.map.elevation_is_ramp(x, y):
                            shared_attributes['ramp'] = True
                    if stack is not None:
                        shared_attributes['world_x'] = wx
                        shared_attributes['world_y'] = wy
                    if detect_magic_viewers and session is not None:
                        shared_attributes['magical_auras'] = magical_auras_for_tile(
                            session, self.map, x, y, detect_magic_viewers,
                        )
    
                    def render_objects(entity_pov=None, shared_attrs=None, objects=None, current_entity=None):
                        shared_attrs['objects'] = []
                        for object_entity in objects:
                            if _is_empty_terrain_object(object_entity):
                                continue
                            viewer_revealed_secret = False
                            if entity_pov and entity_pov != current_entity:
                                viewer_revealed_secret = any([
                                    getattr(object_entity, 'perception_results', {}).get(entity_p, {}).get('revealed')
                                    for entity_p in entity_pov
                                ])
                                visible_to_pov = any([cached_can_see(entity_p, object_entity, allow_dark_vision=True,
                                                                       active_perception=self.battle.active_perception_for(entity_p) if self.battle and entity_p in self.battle.entities else 0)
                                                      for entity_p in entity_pov])
                                visible_to_pov = visible_to_pov or viewer_revealed_secret
                                if (isinstance(object_entity, DoorObject) or isinstance(object_entity, DoorObjectWall)) \
                                        and not object_entity.concealed() and not object_entity.secret():
                                    visible_to_pov = True
                                perceived_fn = getattr(object_entity, 'perceived_by_entity', None)
                                if callable(perceived_fn) and not visible_to_pov:
                                    try:
                                        if any(
                                            perceived_fn(entity_p)
                                            for entity_p in entity_pov
                                            if entity_p
                                        ):
                                            visible_to_pov = True
                                    except Exception:
                                        pass
                                if not visible_to_pov:
                                    # Same/adjacent fixtures stay mouse-overable in
                                    # darkness so loot/open UI is not lost when the
                                    # POV lacks darkvision.
                                    keep_for_notes = (
                                        self.reveal_all_notes
                                        and hasattr(object_entity, 'has_notes')
                                        and object_entity.has_notes()
                                    )
                                    if not keep_for_notes and not any(
                                        self.map.can_interact_by_proximity(entity_p, object_entity)
                                        for entity_p in entity_pov
                                        if entity_p
                                    ):
                                        continue
                            object_info = {
                                "id" : object_entity.entity_uid,
                                "name" : object_entity.name,
                                "label" : object_entity.label(),
                                "image" : object_entity.token_image(),
                                "transforms" : object_entity.token_image_transform()
                            }
                            object_info.update(_fixture_state(object_entity))

    
                            marker_edges = None
                            door_edges = getattr(object_entity, 'door_pos', None)
                            if isinstance(door_edges, list) and len(door_edges) == 4:
                                marker_edges = {
                                    'top': bool(door_edges[0]),
                                    'right': bool(door_edges[1]),
                                    'bottom': bool(door_edges[2]),
                                    'left': bool(door_edges[3]),
                                }
                            elif isinstance(door_edges, int):
                                marker_edges = {
                                    'top': door_edges == 0,
                                    'right': door_edges == 1,
                                    'bottom': door_edges == 2,
                                    'left': door_edges == 3,
                                }
    
                            originally_secret_door = bool(
                                object_entity.secret()
                                or viewer_revealed_secret
                                or object_entity.properties.get('secret')
                                or object_entity.secret_perception_dc() is not None
                                or object_entity.properties.get('secret_dc') is not None
                                or (
                                    object_entity.properties.get('secret_door')
                                    and (
                                        object_entity.secret()
                                        or viewer_revealed_secret
                                        or (hasattr(object_entity, 'opened') and object_entity.opened())
                                    )
                                )
                            )
                            is_secret_door = (
                                isinstance(object_entity, DoorObjectWall)
                                and originally_secret_door
                            )
                            object_info['secret_door_marker'] = bool(
                                is_secret_door
                                and not object_info['image']
                                and marker_edges
                                and any(marker_edges.values())
                            )
                            object_info['secret_door_marker_opened'] = bool(
                                object_info['secret_door_marker']
                                and hasattr(object_entity, 'opened')
                                and object_entity.opened()
                            )
                            object_info['secret_door_marker_edges'] = marker_edges or {
                                'top': False,
                                'right': False,
                                'bottom': False,
                                'left': False,
                            }
    
                            # Visible-teleporter marker (configurable per-instance via
                            # YAML ``visible: true`` on a teleporter). Excludes Chasms,
                            # which have their own visual treatment.
                            is_visible_teleporter = (
                                isinstance(object_entity, Teleporter)
                                and not isinstance(object_entity, Chasm)
                                and getattr(object_entity, 'is_visible_marker', lambda: False)()
                            )
                            object_info['teleporter_marker'] = bool(is_visible_teleporter)
                            object_info['teleporter_marker_color'] = (
                                object_entity.marker_color() if is_visible_teleporter else None
                            )
                            object_info['teleporter_destination'] = (
                                object_entity.destination_label() if is_visible_teleporter else None
                            )
                            object_info['teleporter_party_travel'] = bool(
                                is_visible_teleporter
                                and callable(getattr(object_entity, 'is_party_travel', None))
                                and object_entity.is_party_travel()
                            )
    
                            is_grease_surface = isinstance(object_entity, GreaseSurface) or bool(
                                object_entity.properties.get('grease_surface')
                            )
                            object_info['grease_marker'] = bool(is_grease_surface)
                            object_info['grease_marker_seed'] = (
                                object_entity.properties.get('grease_seed') if is_grease_surface else None
                            )
    
                            is_stinking_cloud_gas = isinstance(object_entity, StinkingCloudGas) or bool(
                                object_entity.properties.get('stinking_cloud_gas')
                            )
                            object_info['stinking_cloud_marker'] = bool(is_stinking_cloud_gas)
                            object_info['stinking_cloud_marker_seed'] = (
                                object_entity.properties.get('stinking_cloud_seed')
                                if is_stinking_cloud_gas else None
                            )
                            object_info['sleet_storm_marker'] = bool(object_entity.properties.get('sleet_storm')) and self.map.terrain_overlay_enabled('sleet_storm')
                            object_info['spike_growth_marker'] = bool(object_entity.properties.get('spike_growth')) and self.map.terrain_overlay_enabled('spike_growth')
                            object_info['lava_marker'] = bool(object_entity.properties.get('lava')) and self.map.terrain_overlay_enabled('lava')
                            object_info['wall_of_thorns_marker'] = bool(object_entity.properties.get('wall_of_thorns')) and self.map.terrain_overlay_enabled('wall_of_thorns')
                            object_info['wall_of_force_marker'] = bool(object_entity.properties.get('wall_of_force')) and self.map.terrain_overlay_enabled('wall_of_force')
                            object_info['silence_marker'] = bool(object_entity.properties.get('silenced'))
                            object_info['flaming_sphere_marker'] = bool(object_entity.properties.get('flaming_sphere'))
                            object_info['bonfire_marker'] = bool(object_entity.properties.get('bonfire'))
                            object_info['healing_spirit_marker'] = bool(object_entity.properties.get('healing_spirit'))
                            object_info['overgrowth_marker'] = bool(object_entity.properties.get('overgrowth'))
    
                            is_tiny_hut_dome = isinstance(object_entity, TinyHutDome) or bool(
                                object_entity.properties.get('tiny_hut_dome')
                            )
                            object_info['tiny_hut_dome'] = bool(is_tiny_hut_dome)
                            if is_tiny_hut_dome:
                                object_info['tiny_hut_center'] = list(getattr(object_entity, 'center', [x, y]))
                                object_info['tiny_hut_radius_ft'] = getattr(object_entity, 'radius_ft', 10)
                                object_info['tiny_hut_shell'] = [
                                    list(s) for s in getattr(object_entity, 'shell_squares', [])
                                ]
                                object_info['tiny_hut_lighting'] = getattr(
                                    object_entity, 'interior_lighting', 'default'
                                )
                                object_info['tiny_hut_color'] = getattr(
                                    object_entity, 'dome_color', 'sapphire'
                                )
    
                            is_door_fixture = isinstance(object_entity, (DoorObject, DoorObjectWall))
                            is_window_fixture = isinstance(object_entity, WindowObjectWall)
                            object_info['door_highlight'] = bool(is_door_fixture)
                            object_info['window_highlight'] = bool(is_window_fixture)
                            object_info['door_highlight_opened'] = bool(
                                is_door_fixture
                                and hasattr(object_entity, 'opened')
                                and object_entity.opened()
                            )
                            object_info['door_highlight_edges'] = marker_edges or {
                                'top': True,
                                'right': True,
                                'bottom': True,
                                'left': True,
                            }
    
                            object_info['notes'], _ = object_entity.list_notes(
                                entity_pov=entity_pov,
                                reveal_all=self.reveal_all_notes,
                            )
                            if object_entity.properties.get('image_offset_px'):
                                object_info['image_offset_px'] = object_entity.properties.get('image_offset_px')
                            else:
                                object_info['image_offset_px'] = [0, 0]
    
                            if object_entity.properties.get('token_offset_px'):
                                object_info['token_offset_px'] = object_entity.properties.get('token_offset_px')
                            else:
                                object_info['token_offset_px'] = [0, 0]
    
                            if entity_pov:
                                pov_for_interact = entity_pov[0] if len(entity_pov) == 1 else next(
                                    (ep for ep in entity_pov if ep and not (
                                        callable(getattr(ep, 'is_npc', None)) and ep.is_npc()
                                    )),
                                    entity_pov[0],
                                )
                                quick_actions = quick_interact_actions_for(
                                    object_entity, pov_for_interact, self.battle, admin=False,
                                )
                                if quick_actions:
                                    session = getattr(self.map, 'session', None)
                                    if session is not None:
                                        quick_actions = localize_quick_interact_actions(quick_actions, session)
                                    object_info['quick_interact'] = quick_actions
                                    object_info['quick_interact_layout'] = quick_interact_layout_for(quick_actions)
                                    if is_door_fixture:
                                        approach_anchors = door_open_approach_anchors(object_entity)
                                        if approach_anchors:
                                            object_info['door_approach_anchors'] = approach_anchors
    
                                        def _approach_tile_visible(ax, ay):
                                            viewers = entity_pov if isinstance(entity_pov, list) else [entity_pov]
                                            return any(
                                                cached_can_see_square(viewer, (ax, ay))
                                                for viewer in viewers
                                                if viewer
                                            )
    
                                        anchor = door_quick_interact_anchor(
                                            object_entity,
                                            pov_for_interact,
                                            approach_tile_visible=_approach_tile_visible,
                                        )
                                        if anchor:
                                            object_info['quick_interact_anchor'] = anchor
                                    else:
                                        anchor = object_quick_interact_anchor(
                                            object_entity,
                                            pov_for_interact,
                                        )
                                        if anchor:
                                            object_info['quick_interact_anchor'] = anchor
    
                            shared_attrs['objects'].append(object_info)
    
                            if object_entity.__class__.__name__ == 'Ground':
                                shared_attrs['ground_items'] = object_entity.inventory.keys()
    
                    if entity:
                        if entity_pov and len(entity_pov) > 0:
                            visible_to_pov = any([cached_can_see(entity_p, entity, allow_dark_vision=True) for entity_p in entity_pov])
                            if not visible_to_pov:
                                living_invisible = (
                                    callable(getattr(entity, 'invisible', None))
                                    and entity.invisible()
                                    and not entity.dead()
                                )
                                # Keep adjacent/same-tile lootable corpses available
                                # for mouse-over even when darkness blocks vision.
                                # Invisible living creatures stay hidden at melee range.
                                if not living_invisible:
                                    visible_to_pov = any(
                                        self.map.can_interact_by_proximity(entity_p, entity)
                                        for entity_p in entity_pov
                                        if entity_p
                                    )
                            if not visible_to_pov or hidden_door_tile:
                                shared_attributes['terrain_tooltip'] = build_terrain_tooltip(
                                    shared_attributes, self.map, self.battle,
                                    entity=entity, map_objects=object_entities,
                                )
                                result_row.append(shared_attributes)
                                continue
    
                        shared_attributes['in_battle'] = self.battle and entity in self.battle.combat_order
                        m_x, m_y = self.map.entities[entity]
                        render_objects(entity_pov=entity_pov, shared_attrs=shared_attributes, objects=object_entities, current_entity=entity)
                        attributes = shared_attributes.copy()
                        listener_languages = []
    
                        if entity_pov:
                            for _entity in entity_pov:
                                for language in _entity.languages():
                                    if language not in listener_languages:
                                        listener_languages.append(language)
    
                        is_npc_entity = callable(getattr(entity, 'is_npc', None)) and entity.is_npc()
                        attributes.update({
                        'id': entity.entity_uid,
                        'hp': entity.hp(),
                        'max_hp': entity.max_hp(),
                        'entity_size': entity.size(),
                        'dialog': entity.dialog,
                        'is_npc': is_npc_entity,
                        'conversation_buffer': entity.conversation(listener_languages=listener_languages),
                        'conversation_languages': ",".join(entity.languages() if entity.languages() and hasattr(entity.languages(), '__iter__') and not isinstance(entity.languages(), str) else ['common'])
                        })
                        assert entity.languages() is not None
                        if m_x == x and m_y == y:
                            team_group, team_border_tint = self._team_visuals_for(entity)
                            attributes.update({
                                'entity': entity.token_image(),
                                'name': entity.label(),
                                'label': entity.label(),
                                'hiding' : entity.hidden() or entity.invisible(),
                                'prone': entity.prone(),
                                'dead': entity.dead(),
                                'unconscious': entity.unconscious(),
                                # Hover state (docs/ELEVATION.md): flyers
                                # render a badge/3D lift at altitude_ft above
                                # their square's floor.
                                'flying': bool(entity.is_flying()),
                                'altitude_ft': float(getattr(entity, 'altitude_ft', 0.0) or 0.0),
                                'effects' : list(dict.fromkeys(
                                    str(effect['effect']) for effect in entity.current_effects())),
                                'creature_auras': creature_auras(
                                    entity, self.battle, self.map,
                                    feet_per_grid=self.map.feet_per_grid),
                                'mirror_images': MirrorImageSpell.images_remaining_for(entity),
                                'team_group': team_group,
                                'team_border_tint': team_border_tint,
                                # Always available battle group (independent of
                                # any campaign team_border_tints config); the
                                # minimap uses it to classify ally/enemy dots.
                                'team': self._team_group_for(entity),
                                # Relation to this viewer's POV ('self'/'ally'/
                                # 'enemy'; None for POV-less viewers like the DM).
                                'pov_relation': self._pov_relation_for(entity, entity_pov),
                            })
                            attributes.update(grapple_tile_attributes(entity))
                            attributes.update(death_save_tile_attributes(entity))
                            if entity_pov:
                                pov_for_interact = entity_pov[0] if len(entity_pov) == 1 else next(
                                    (ep for ep in entity_pov if ep and not (
                                        callable(getattr(ep, 'is_npc', None)) and ep.is_npc()
                                    )),
                                    entity_pov[0],
                                )
                                if pov_for_interact and getattr(entity, 'entity_uid', None) == getattr(
                                    pov_for_interact, 'entity_uid', None,
                                ):
                                    pov_self_quick = pov_self_quick_interact_actions_for(
                                        entity,
                                        self.battle,
                                        map_obj=self.map,
                                    )
                                    if pov_self_quick:
                                        session = getattr(self.map, 'session', None)
                                        if session is not None:
                                            pov_self_quick = localize_quick_interact_actions(
                                                pov_self_quick, session,
                                            )
                                        attributes['pov_self_quick_interact'] = pov_self_quick
                                        anchor = pov_self_quick_interact_anchor(self.map, entity)
                                        if anchor:
                                            attributes['pov_self_quick_interact_anchor'] = anchor
                                elif pov_for_interact and getattr(entity, 'entity_uid', None) != getattr(
                                    pov_for_interact, 'entity_uid', None,
                                ):
                                    entity_quick = entity_quick_interact_actions_for(
                                        entity,
                                        pov_for_interact,
                                        self.battle,
                                        map_obj=self.map,
                                        admin=False,
                                    )
                                    if entity_quick:
                                        session = getattr(self.map, 'session', None)
                                        if session is not None:
                                            entity_quick = localize_quick_interact_actions(entity_quick, session)
                                        attributes['quick_interact'] = entity_quick
                            rider_uid = entity.properties.get('rider_uid')
                            rider = self.map.entity_by_uid(rider_uid) if rider_uid else None
                            if rider is not None and (not entity_pov or any(
                                    cached_can_see(viewer, rider, allow_dark_vision=True)
                                    for viewer in entity_pov)):
                                attributes['mounted_rider'] = {
                                    'id': rider.entity_uid,
                                    'entity': rider.token_image(),
                                    'entity_size': rider.size(),
                                    'name': rider.label(),
                                    'label': rider.label(),
                                    'hp': rider.hp(),
                                    'max_hp': rider.max_hp(),
                                    'prone': rider.prone(),
                                    'dead': rider.dead(),
                                    'unconscious': rider.unconscious(),
                                    'hiding': rider.hidden() or rider.invisible(),
                                    'is_npc': bool(rider.is_npc()),
                                    'team': self._team_group_for(rider),
                                    'pov_relation': self._pov_relation_for(rider, entity_pov),
                                    'mount_uid': entity.entity_uid,
                                    'mount_size': entity.token_size(),
                                    'mount_flying': bool(entity.is_flying()),
                                    'mount_altitude_ft': float(getattr(entity, 'altitude_ft', 0.0) or 0.0),
                                    'x': x,
                                    'y': y,
                                }
                        attributes['terrain_tooltip'] = build_terrain_tooltip(
                            attributes, self.map, self.battle,
                            entity=entity, map_objects=object_entities,
                        )
                        result_row.append(attributes)
    
                    else:
                        render_objects(entity_pov=entity_pov, shared_attrs=shared_attributes, objects=object_entities, current_entity=entity)
                        shared_attributes['terrain_tooltip'] = build_terrain_tooltip(
                            shared_attributes, self.map, self.battle,
                            map_objects=object_entities,
                        )
                        result_row.append(shared_attributes)
                if unseen_markers:
                    for tile in result_row:
                        marker = unseen_markers.get((tile.get('x'), tile.get('y')))
                        if marker is not None:
                            tile['unseen_presence'] = marker
                result.append(result_row)
            return result
        finally:
            # Restore original Map.opaque / Map.light_at / Map.cover_at.
            self.map.opaque = _original_opaque
            self.map.light_at = _original_light_at
            self.map.cover_at = _original_cover_at
            self.map.objects_at = _original_objects_at
            self.map.entity_squares = _original_entity_squares
            self.map._sight_height_above_surface = _original_sight_height
