"""Wall of Force (SRD) — invisible 5th-level force barrier.

SRD shape: a flat surface of up to ten 10-ft-by-10-ft panels, or a
hemispherical dome / sphere of up to 10 ft radius (the VTT additionally
offers a square ``cube`` ring). The build chain is:

1. ``select_choice`` — shape: ``wall`` (east-west), ``wall_ns``
   (north-south), ``sphere`` (dome), ``cube`` (hollow square ring).
2. ``select_slider`` — size in feet (wall length / dome radius / cube
   side), clamped to the YAML caps ``wall_length`` / ``sphere_radius`` /
   ``cube_side``. The web VTT shows a slider; AI / MCP callers pass a
   plain number (``opts.size`` or a numeric autobuild match).
3. ``select_square`` — the centered anchor point.

Rules implemented:
- The wall squares are impassable: nothing physically passes through
  (movement, forced movement, and spell/attack lines are all blocked;
  see ``natural20/spell/objects/wall_of_force.py``).
- If the wall cuts through a creature's space when it appears, that
  creature is pushed to one side of the wall (the side away from the
  caster, the practical stand-in for the caster's choice).
- Invisible: does not block line of sight.
- Immune to all damage; dispel magic has no effect (``undispellable``);
  disintegrate destroys it instantly (``disintegrate_destroys``, handled
  by ``DisintegrateSpell``).
- Duration: concentration, up to 10 minutes.

Rendering: tiles carry a ``wall_of_force`` marker flag picked up by the 2D
renderer (``wall_of_force_marker``) and the 3D map state classifier
(``wall_of_force_tile`` -> the ``force_wall`` fixture kind).
"""
from __future__ import annotations

from natural20.environment_zones import register_persistent_zone
from natural20.spell.extensions.persistent_zone import PersistentAoEZone  # noqa: F401
from natural20.spell.objects.wall_of_force import (
    CUBE_SIDE_FT,
    SPHERE_RADIUS_FT,
    WALL_HEIGHT_FT,
    WALL_LENGTH_FT,
    WallOfForceEffect,
    WallOfForceTile,
    WallOfForceZone,
    wall_of_force_squares,
)
from natural20.spell.spell import Spell
from natural20.utils.target_validation import add_validation_issue

SHAPES = ('wall', 'wall_ns', 'sphere', 'cube')


def _in_bounds(battle_map, pos) -> bool:
    x, y = int(pos[0]), int(pos[1])
    w, h = battle_map.size
    return 0 <= x < w and 0 <= y < h


def displacement_square(battle_map, entity, pos, shape, center, square_set,
                        caster_pos=None):
    """Where a creature caught inside the wall when it appears is pushed.

    SRD: "the creature is pushed to one side of the wall (your choice which
    side)" — the VTT takes the side away from the caster (outward for the
    dome). Returns an off-wall, placeable square, or None.
    """
    x, y = int(pos[0]), int(pos[1])
    cx, cy = int(center[0]), int(center[1])

    def ok(sx, sy):
        pos2 = (sx, sy)
        if pos2 in square_set or not _in_bounds(battle_map, pos2):
            return False
        try:
            return battle_map.placeable(entity, sx, sy)
        except Exception:
            return True

    candidates = []
    if shape in ('wall', 'wall_ns'):
        # Perpendicular to the wall, on the side away from the caster.
        if shape == 'wall':
            caster_side = 0
            if caster_pos is not None:
                caster_side = _sign(int(caster_pos[1]) - cy)
            push = -caster_side if caster_side else 1
            candidates = [(x, y + push), (x, y - push)]
        else:
            caster_side = 0
            if caster_pos is not None:
                caster_side = _sign(int(caster_pos[0]) - cx)
            push = -caster_side if caster_side else 1
            candidates = [(x + push, y), (x - push, y)]
    else:
        # Dome/sphere: push outward from the center.
        dx, dy = _sign(x - cx), _sign(y - cy)
        radial = [(x + dx, y + dy), (x + dx, y), (x, y + dy)]
        rings = [(sx, sy)
                 for sx in (x - 1, x, x + 1)
                 for sy in (y - 1, y, y + 1)
                 if (sx, sy) != (x, y)]
        rings.sort(key=lambda s: -((s[0] - cx) ** 2 + (s[1] - cy) ** 2))
        seen = set()
        candidates = [s for s in radial + rings
                      if not (s in seen or seen.add(s))]

    for cand in candidates:
        if ok(*cand):
            return cand
    return None


def _sign(value) -> int:
    return (value > 0) - (value < 0)


def _numeric_values(value):
    """Flatten a match into numeric candidates (feet); [] when none."""
    if value is None:
        return []
    items = list(value) if isinstance(value, (list, tuple, set)) else [value]
    out = []
    for item in items:
        try:
            out.append(float(item))
        except (TypeError, ValueError):
            continue
    return out


class WallOfForceSpell(Spell):
    def clone(self):
        # Carry the chosen shape / size through the build-chain clones
        # (select_choice / select_slider store them on the spell instance).
        spell = super().clone()
        if hasattr(self, 'shape'):
            spell.shape = self.shape
        if hasattr(self, 'size_ft'):
            spell.size_ft = self.size_ft
        return spell

    def _shape(self):
        return getattr(self, 'shape', 'wall')

    def _size_limits(self, shape):
        """(min_ft, max_ft, default_ft, step_ft) per shape, from YAML."""
        wall = int(self.properties.get('wall_length', WALL_LENGTH_FT) or WALL_LENGTH_FT)
        radius = int(self.properties.get('sphere_radius', SPHERE_RADIUS_FT) or SPHERE_RADIUS_FT)
        cube = int(self.properties.get('cube_side', CUBE_SIDE_FT) or CUBE_SIDE_FT)
        if shape in ('wall', 'wall_ns'):
            return (5, wall, wall, 5)
        if shape == 'sphere':
            return (5, radius, radius, 5)
        return (10, cube, min(cube, 20), 5)

    def _clamp_size(self, shape, value):
        lo, hi, default, _step = self._size_limits(shape)
        nums = _numeric_values(value)
        size = nums[0] if nums else float(default)
        return max(float(lo), min(float(hi), size))

    def _size_ft(self, shape, spell_action=None):
        inner = getattr(spell_action, 'spell_action', None)
        for holder in (inner, self):
            size = getattr(holder, 'size_ft', None)
            if size is not None:
                nums = _numeric_values(size)
                if nums:
                    return self._clamp_size(shape, nums[0])
        return float(self._size_limits(shape)[2])

    def _squares(self, battle_map, center, shape, size_ft):
        return wall_of_force_squares(
            battle_map, center, shape,
            wall_length_ft=int(size_ft),
            sphere_radius_ft=int(size_ft),
            cube_side_ft=int(size_ft),
        )

    def build_map(self, orig_action):
        def choose_shape(choice):
            shape = str(choice).lower()
            if shape not in SHAPES:
                raise ValueError(f'Invalid Wall of Force shape: {choice}')

            action = orig_action.clone()
            action.spell_action.shape = shape
            lo, hi, default, step = self._size_limits(shape)

            def set_size(value):
                sized = action.clone()
                sized.spell_action.size_ft = self._clamp_size(shape, value)
                size_ft = sized.spell_action.size_ft

                def set_center(center):
                    targeted = sized.clone()
                    targeted.target = center
                    return targeted

                if shape in ('wall', 'wall_ns'):
                    width = size_ft if shape == 'wall' else 5
                    height = 5 if shape == 'wall' else size_ft
                elif shape == 'sphere':
                    width = height = size_ft * 2
                else:
                    width = height = size_ft
                return {
                    'param': [{
                        'type': 'select_square',
                        'num': 1,
                        'range': self.properties.get('range', 120),
                        'centered': True,
                        'width': int(width),
                        'height': int(height),
                    }],
                    'next': set_center,
                }

            labels = {
                'wall': 'Wall length (feet)',
                'wall_ns': 'Wall length (feet)',
                'sphere': 'Dome / sphere radius (feet)',
                'cube': 'Cube side length (feet)',
            }
            return {
                'param': [{
                    'type': 'select_slider',
                    'num': 1,
                    'field': 'size',
                    'label': labels[shape],
                    'min': int(lo),
                    'max': int(hi),
                    'step': int(step),
                    'default': int(default),
                    'unit': 'ft',
                }],
                'next': set_size,
            }

        wall = int(self.properties.get('wall_length', WALL_LENGTH_FT) or WALL_LENGTH_FT)
        radius = int(self.properties.get('sphere_radius', SPHERE_RADIUS_FT) or SPHERE_RADIUS_FT)
        cube = int(self.properties.get('cube_side', CUBE_SIDE_FT) or CUBE_SIDE_FT)
        return {
            'param': [{
                'type': 'select_choice',
                'num': 1,
                'choices': [
                    [f'Wall (up to {wall} ft long, east-west)', 'wall'],
                    [f'Wall (up to {wall} ft long, north-south)', 'wall_ns'],
                    [f'Sphere / dome (up to {radius} ft radius)', 'sphere'],
                    [f'Cube (up to {cube} ft sides)', 'cube'],
                ],
            }],
            'next': choose_shape,
        }

    def validate(self, battle_map, target=None, battle=None):
        super().validate(battle_map, target, battle=battle)
        center = target
        if center is not None and not isinstance(center, (list, tuple)):
            if battle_map is not None:
                center = battle_map.entity_or_object_pos(center)
        if center is None or battle_map is None:
            return
        # The wall may not be raised across another force wall.
        from natural20.spell.objects.wall_of_force import force_wall_blocks_line
        shape = self._shape()
        squares = self._squares(battle_map, center, shape,
                                self._size_ft(shape))
        if not squares:
            add_validation_issue(self, 'spell.wall_of_force.no_squares')
            return
        for sq in squares:
            if force_wall_blocks_line(battle_map, center, sq):
                add_validation_issue(self, 'spell.wall_of_force.blocks_spell_line')
                return

    def resolve(self, entity, battle, spell_action, battle_map):
        center = spell_action.target
        if not isinstance(center, (list, tuple)):
            center = battle_map.entity_or_object_pos(center)
        center = (int(center[0]), int(center[1]))
        shape = getattr(getattr(spell_action, 'spell_action', None), 'shape',
                        None) or self._shape()
        size_ft = self._size_ft(shape, spell_action)
        squares = self._squares(battle_map, center, shape, size_ft)
        return [{
            'type': 'wall_of_force',
            'source': entity,
            'target': list(center),
            'shape': shape,
            'size_ft': size_ft,
            'squares': [list(s) for s in squares],
            'effect': self,
            'spell': self.properties,
            'map': battle_map,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'wall_of_force':
            return None
        source = item['source']
        if session is None:
            session = battle.session if battle is not None else source.session
        battle_map = item.get('map') or (battle.map_for(source) if battle else None)
        if battle_map is None:
            return None
        spell = item.get('spell') or {}
        duration = int(spell.get('duration_seconds', 600))
        squares = [tuple(s) for s in item.get('squares', [])]
        shape = item.get('shape', 'wall')
        center = tuple(item.get('target') or (0, 0))
        height_ft = int(spell.get('wall_height', WALL_HEIGHT_FT) or WALL_HEIGHT_FT)

        source.remove_effect('wall_of_force')
        zone = WallOfForceZone(
            source, battle, battle_map, squares, item.get('effect'),
            shape=shape,
            center=center,
            height_ft=height_ft,
            duration_rounds=max(1, duration // 6))
        for pos in squares:
            tile = WallOfForceTile(session, battle_map, source, zone,
                                   height_ft=height_ft)
            battle_map.place_object(tile, pos[0], pos[1])
            zone._tile_objects.append(tile)
        register_persistent_zone(zone, battle)

        # SRD: if the wall cuts through a creature's space when it appears,
        # the creature is pushed to one side of the wall.
        square_set = {tuple(s) for s in squares}
        caster_pos = None
        try:
            caster_pos = battle_map.entity_or_object_pos(source)
        except Exception:
            caster_pos = None
        for entity in list(getattr(battle_map, 'entities', {}) or {}):
            if entity is source:
                continue
            if getattr(entity, 'object', lambda: False)():
                continue
            pos = battle_map.entities.get(entity)
            if pos is None or tuple(pos) not in square_set:
                continue
            dest = displacement_square(battle_map, entity, pos, shape, center,
                                       square_set, caster_pos)
            if dest is None:
                continue
            battle_map.forced_move_to(entity, dest[0], dest[1], battle,
                                      source=source,
                                      cause='a wall of force')
            session.event_manager.received_event({
                'event': 'wall_of_force_pushed',
                'source': source,
                'target': entity,
                'spell': item.get('effect'),
            })

        effect = WallOfForceEffect(source, zone)
        source.add_casted_effect({
            'target': zone,
            'effect': effect,
            'expiration': session.game_time + duration,
        })
        source.register_effect('wall_of_force', WallOfForceSpell, effect=effect,
                               source=source, duration=duration)
        if battle is not None and hasattr(battle, 'start_concentration'):
            battle.start_concentration(source, effect)
        else:
            source.concentration_on(effect)

        session.event_manager.received_event({
            'event': 'wall_of_force',
            'source': source,
            'target': item.get('target'),
            'shape': shape,
            'squares': item.get('squares', []),
            'spell': item.get('effect'),
        })
        return zone
