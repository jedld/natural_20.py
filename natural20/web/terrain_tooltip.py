"""Build per-tile terrain tooltips for map rendering (used by JsonRenderer)."""

import html

from natural20.item_library.object import Object
from natural20.utils import elevation as elevation_rules
from natural20.web.grapple_info import grapple_info, grapple_tooltip_lines


def _light_description(tile, battle_map):
    lights = tile.get('light')
    if lights is None and battle_map is not None:
        lights = battle_map.light_at(tile['x'], tile['y'])
    if lights is None:
        lights = 0.0
    if battle_map is not None and hasattr(battle_map, '_light_builder') and battle_map._light_builder.obscuring_gas_at(tile['x'], tile['y']):
        return "Stinking Cloud (heavily obscured)"
    if lights == 0.0:
        if battle_map is not None and battle_map.magical_darkness_at(tile['x'], tile['y']):
            return "Magical Darkness (heavily obscured)"
        return "Darkness (heavily obscured)"
    if lights == 0.5:
        return "Dim Light"
    return "Bright Light"


def _thing_descriptions(thing, battle):
    description = [thing.label()]
    if isinstance(thing, Object):
        if thing.dead():
            description.append("Destroyed")
        extra = getattr(thing, 'terrain_tooltip_details', None)
        if callable(extra):
            try:
                details = extra() or []
            except Exception:
                details = []
            for line in details:
                if line:
                    description.append(str(line))
        return description
    if thing.prone():
        description.append("Prone")
    if thing.hidden():
        description.append("Hiding")
    if thing.unconscious() and not thing.stable():
        description.append("Unconscious")
    if thing.dead():
        description.append("Dead")
    grapple_lines = grapple_tooltip_lines(grapple_info(thing))
    if grapple_lines:
        description.extend(html.escape(line) for line in grapple_lines)
    elif thing.grappled():
        description.append("Grappled")
    if battle and thing.dodge(battle):
        description.append("Dodge")
    if thing.stable():
        description.append("Unconscious (but Stable)")
    for effect in thing.current_effects():
        description.append(str(effect['effect']))
    return description


def build_terrain_tooltip(tile, battle_map=None, battle=None, entity=None, map_objects=None):
    """Return HTML tooltip text for a map tile.

    Prefer passing ``entity`` / ``map_objects`` from JsonRenderer to avoid
    per-tile ``thing_at`` lookups during Jinja rendering.
    """
    description = []
    if tile.get('difficult'):
        description.append("Difficult Terrain")
    elev_ft = tile.get('elevation_ft')
    if elev_ft:
        label = "Elevation" if elev_ft > 0 else "Depression"
        steps = abs(float(elev_ft)) / elevation_rules.STEP_FT
        description.append(f"{label}: {elev_ft:g} ft{' — climb' if steps > 1 else ''}")
    if tile.get('ramp'):
        description.append("Ramp / Stairs")

    things = []
    if entity is not None:
        things.append(entity)
    if map_objects:
        things.extend(map_objects)
    if not things and battle_map is not None:
        things = battle_map.thing_at(tile['x'], tile['y']) or []

    for thing in things:
        description.extend(_thing_descriptions(thing, battle))

    description.append(_light_description(tile, battle_map))
    return "".join(f"<p>{d}</p>" for d in description)
