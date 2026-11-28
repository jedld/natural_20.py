"""Read/write campaign map YAML for in-browser edit mode."""

from __future__ import annotations

import copy
import os
import tempfile
from pathlib import Path
from typing import Any

import yaml

from natural20.map_annotations import (
    annotation_by_id,
    annotation_label_anchor,
    delete_map_annotation,
    list_map_annotations,
    normalize_annotation,
    translate_annotation,
    upsert_map_annotation,
)
from natural20.yaml_loader import load_yaml

_FILLER_CHARS = {".", " ", None, ""}
_WALL_HINTS = ("wall", "stone_wall", "barrier")
_DOOR_HINTS = ("door",)
_TELEPORTER_HINTS = ("teleporter",)
_TERRAIN_OVERLAY_TYPES = frozenset({"water", "difficult_terrain", "briar", "ground", "lava"})
# Legend types that are never objects.yml entries. Looking them up via
# Session.load_object() reloads the whole catalog on every miss.
_NON_OBJECT_CATALOG_TYPES = frozenset({"npc", "pc", "player", "spawn_point", "note"})
_LAYER_GRID_KEYS = frozenset({"base", "base_1", "base_2", "meta"})
_LAYER_GRID_ATTR = {
    "base": "base_map",
    "base_1": "base_map_1",
    "base_2": "base_map_2",
}


def _existing_map_yaml_path(session, rel: str) -> Path | None:
    rel = str(rel or "").strip()
    if not rel:
        return None
    raw = Path(rel)
    if raw.is_file():
        return raw
    root = Path(getattr(session, "root_path", None) or ".")
    candidates = []
    if rel.endswith(".yml"):
        candidates.extend((root / rel, raw))
    else:
        candidates.extend((root / f"{rel}.yml", root / rel, Path(f"{rel}.yml")))
    for path in candidates:
        if path.is_file():
            return path
    return None


def resolve_map_yaml_path(session, map_name: str) -> Path:
    map_name = str(map_name or "").strip()
    if not map_name:
        raise KeyError("Unknown map: (empty)")

    maps = (session.game_properties or {}).get("maps") or {}
    configured = maps.get(map_name) if isinstance(maps, dict) else None
    live = (getattr(session, "maps", None) or {}).get(map_name)
    live_path = getattr(live, "map_file_path", None) if live is not None else None
    starting = (session.game_properties or {}).get("starting_map") if map_name in ("index", "battle") else None

    candidates: list[str] = []
    for rel in (configured, live_path, starting, f"maps/{map_name}"):
        if rel and str(rel) not in candidates:
            candidates.append(str(rel))

    last_missing = None
    for rel in candidates:
        path = _existing_map_yaml_path(session, rel)
        if path is not None:
            return path
        last_missing = rel

    if configured:
        raise FileNotFoundError(f"Map YAML not found for {map_name}: {last_missing}")
    raise KeyError(f"Unknown map: {map_name}")


def load_map_document(path: Path | str) -> dict[str, Any]:
    path = Path(path)
    return load_yaml(path, campaign_root=path.parent.parent) or {}


def save_map_document(path: Path | str, data: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _legend_for(data: dict[str, Any]) -> dict[str, Any]:
    return data.setdefault("legend", {})


def _map_block(data: dict[str, Any]) -> dict[str, Any]:
    block = data.setdefault("map", {})
    if not isinstance(block, dict):
        raise ValueError("map key must be a mapping")
    return block


def _map_dimensions(map_block: dict[str, Any]) -> tuple[int, int]:
    size = map_block.get("size")
    if isinstance(size, (list, tuple)) and len(size) >= 2:
        return int(size[0]), int(size[1])
    for key in ("base", "base_1", "base_2", "meta"):
        rows = map_block.get(key) or []
        if rows:
            return len(rows[0]), len(rows)
    return 16, 16


def _filler_char_for_layer(layer: str) -> str:
    return "."


def _layer_placements_list(map_block: dict[str, Any]) -> list[dict[str, Any]]:
    placements = map_block.setdefault("layer_placements", [])
    if not isinstance(placements, list):
        raise ValueError("map.layer_placements must be a list")
    return placements


def _slug_for_placement_id(value: str) -> str:
    cleaned = []
    for ch in str(value or "item").lower():
        if ch.isalnum():
            cleaned.append(ch)
        elif cleaned and cleaned[-1] != "_":
            cleaned.append("_")
    slug = "".join(cleaned).strip("_")
    return slug[:40] or "item"


def _new_placement_id(
    layer: str,
    token: str,
    x: int,
    y: int,
    *,
    object_type: str | None = None,
    existing_ids: set[str] | None = None,
) -> str:
    base = object_type or _slug_for_placement_id(token)
    candidate = f"lp_{layer}_{base}_{int(x)}_{int(y)}"
    if not existing_ids or candidate not in existing_ids:
        return candidate
    suffix = 2
    while f"{candidate}_{suffix}" in existing_ids:
        suffix += 1
    return f"{candidate}_{suffix}"


def _ensure_layer_grid(map_block: dict[str, Any], layer: str) -> list[str]:
    if layer not in _LAYER_GRID_KEYS:
        raise ValueError(f"Unsupported layer: {layer}")
    width, height = _map_dimensions(map_block)
    rows = map_block.get(layer)
    filler = _filler_char_for_layer(layer)
    if not rows:
        if layer == "base":
            rows = ["#" * width for _ in range(height)]
            if height >= 2:
                rows[1] = "#" + ("." * (width - 2)) + "#"
        else:
            rows = [filler * width for _ in range(height)]
        map_block[layer] = rows
        return rows
    normalized: list[str] = []
    for row in rows:
        text = str(row)
        if len(text) < width:
            text = text + (filler * (width - len(text)))
        normalized.append(text[:width])
    while len(normalized) < height:
        normalized.append(filler * width)
    map_block[layer] = normalized
    return normalized


def _write_layer_grid_cell(
    map_block: dict[str, Any],
    layer: str,
    x: int,
    y: int,
    token: str,
) -> None:
    grid = _ensure_layer_grid(map_block, layer)
    row_chars = list(grid[int(y)])
    row_chars[int(x)] = str(token)
    grid[int(y)] = "".join(row_chars)


def _clear_layer_grid_cell(
    map_block: dict[str, Any],
    layer: str,
    x: int,
    y: int,
    *,
    expected_token: str | None = None,
) -> None:
    grid = map_block.get(layer)
    if not grid or int(y) >= len(grid) or int(x) >= len(grid[int(y)]):
        return
    row_chars = list(grid[int(y)])
    if expected_token is not None and row_chars[int(x)] != expected_token:
        return
    row_chars[int(x)] = _filler_char_for_layer(layer)
    grid[int(y)] = "".join(row_chars)


def materialize_layer_placement(map_block: dict[str, Any], entry: dict[str, Any]) -> None:
    layer = str(entry.get("layer") or "base_1")
    token = entry.get("token")
    pos = entry.get("pos")
    if token is None or pos is None or len(pos) < 2:
        return
    _write_layer_grid_cell(map_block, layer, int(pos[0]), int(pos[1]), str(token))


def materialize_all_layer_placements(map_block: dict[str, Any]) -> None:
    for entry in map_block.get("layer_placements") or []:
        if isinstance(entry, dict):
            materialize_layer_placement(map_block, entry)


def _find_layer_placement(
    placements: list,
    *,
    placement_id: str | None = None,
    layer: str | None = None,
    x: int | None = None,
    y: int | None = None,
) -> dict[str, Any] | None:
    for entry in placements:
        if not isinstance(entry, dict):
            continue
        if placement_id and str(entry.get("id") or "") == str(placement_id):
            return entry
        if placement_id and str(placement_id).startswith("layer_placements:"):
            try:
                idx = int(str(placement_id).split(":", 1)[1])
            except (TypeError, ValueError, IndexError):
                idx = None
            if idx is not None and 0 <= idx < len(placements) and entry is placements[idx]:
                return entry
        if layer is not None and x is not None and y is not None:
            pos = entry.get("pos") or []
            if (
                str(entry.get("layer") or "") == str(layer)
                and len(pos) >= 2
                and int(pos[0]) == int(x)
                and int(pos[1]) == int(y)
            ):
                return entry
    return None


def layer_placement_property_overrides(
    map_properties: dict[str, Any] | None,
    token: str | None,
    x: int,
    y: int,
) -> dict[str, Any]:
    """Per-cell legend overrides stored on ``map.layer_placements`` extra keys."""
    extras: dict[str, Any] = {}
    if not map_properties or not token:
        return extras
    map_block = map_properties.get("map") or {}
    for entry in map_block.get("layer_placements") or []:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("token") or "") != str(token):
            continue
        pos = entry.get("pos") or []
        if len(pos) < 2 or int(pos[0]) != int(x) or int(pos[1]) != int(y):
            continue
        for key, value in entry.items():
            if key in _LAYER_PLACEMENT_STRUCTURAL_KEYS:
                continue
            extras[key] = copy.deepcopy(value)
    return extras


def _layer_placement_cells(map_block: dict[str, Any]) -> set[tuple[str, int, int]]:
    cells: set[tuple[str, int, int]] = set()
    for entry in map_block.get("layer_placements") or []:
        if not isinstance(entry, dict):
            continue
        pos = entry.get("pos") or []
        if len(pos) < 2:
            continue
        cells.add((str(entry.get("layer") or "base_1"), int(pos[0]), int(pos[1])))
    return cells


def _overlay_item_from_layer_placement(
    entry: dict[str, Any],
    *,
    index: int,
    legend: dict[str, Any],
    session: Any | None = None,
) -> dict[str, Any]:
    token = str(entry.get("token") or "")
    pos = entry.get("pos") or [0, 0]
    layer = str(entry.get("layer") or "base_1")
    leg = {**dict(legend.get(token) or {}), **{k: v for k, v in entry.items() if k not in {"id", "token", "pos", "layer"}}}
    type_name = leg.get("type")
    category = _overlay_display_category(type_name)
    label = leg.get("label") or leg.get("name") or token or entry.get("id") or f"placement:{index}"
    placement_id = str(entry.get("id") or f"layer_placements:{index}")
    if layer == "meta" and type_name == "npc":
        kind = "entity"
        category = "npc"
    elif layer == "meta":
        kind = "meta"
    else:
        kind = "terrain"
    item = {
        "id": placement_id,
        "kind": kind,
        "token": token,
        "layer": layer,
        "x": int(pos[0]),
        "y": int(pos[1]),
        "label": str(label),
        "category": category,
        "source": "layer_placements",
        "index": index,
        "object_type": str(type_name) if type_name else None,
        "editable": True,
    }
    _attach_fixture_edges(item, leg, type_name, session=session)
    return item


def _entry_uid(token: str, entry: dict[str, Any], legend: dict[str, Any]) -> str | None:
    leg = legend.get(token) or {}
    overrides = entry.get("overrides") or leg.get("overrides") or {}
    if isinstance(overrides, dict) and overrides.get("entity_uid"):
        return str(overrides["entity_uid"])
    for key in ("entity_uid",):
        if entry.get(key):
            return str(entry[key])
        if leg.get(key):
            return str(leg[key])
    return None


def _is_window_wall_type(type_name: str | None) -> bool:
    lowered = str(type_name or "").lower()
    return lowered.startswith("window_") or lowered.startswith("corner_window")


def _categorize_type(type_name: str | None) -> str:
    lowered = str(type_name or "").lower()
    if any(hint in lowered for hint in _TELEPORTER_HINTS):
        return "teleporter"
    if _is_window_wall_type(lowered):
        return "door"
    if any(hint in lowered for hint in _DOOR_HINTS):
        return "door"
    if any(hint in lowered for hint in _WALL_HINTS):
        return "wall"
    return "object"


def _overlay_display_category(type_name: str | None) -> str:
    """Finer-grained fixture categories for the edit-mode label overlay."""
    lowered = str(type_name or "").lower()
    if lowered == "note":
        return "note"
    if _is_window_wall_type(lowered):
        return "window"
    if "trigger" in lowered:
        return "trigger"
    if lowered in {"chest", "barrel"} or "container" in lowered:
        return "container"
    if "trap" in lowered or lowered.endswith("_pit") or lowered == "pit":
        return "trap"
    return _categorize_type(type_name)


def _legend_note_entries(leg: dict[str, Any]) -> list[Any]:
    entries: list[Any] = []
    raw = leg.get("notes")
    if isinstance(raw, list):
        entries.extend(raw)
    overrides = leg.get("overrides") or {}
    if isinstance(overrides, dict):
        override_notes = overrides.get("notes")
        if isinstance(override_notes, list):
            entries.extend(override_notes)
    return entries


def _note_text(entry: Any) -> str | None:
    if isinstance(entry, dict):
        for key in ("note", "content", "message"):
            value = entry.get(key)
            if value:
                return str(value)
        return None
    if entry is None:
        return None
    text = str(entry).strip()
    return text or None


def _note_preview(text: str, limit: int = 42) -> str:
    collapsed = " ".join(str(text or "").split())
    if len(collapsed) <= limit:
        return collapsed
    return f"{collapsed[: limit - 1]}…"


def _attach_note_offset(item: dict[str, Any], leg: dict[str, Any] | None) -> None:
    if not isinstance(leg, dict):
        return
    offset = leg.get("image_offset_px")
    if isinstance(offset, (list, tuple)) and len(offset) >= 2:
        try:
            item["image_offset_px"] = [int(offset[0]), int(offset[1])]
        except (TypeError, ValueError):
            pass


def _append_inline_note_items(
    items: list[dict[str, Any]],
    *,
    x: int,
    y: int,
    token: str,
    leg: dict[str, Any],
    parent_id: str,
    parent_kind: str = "object",
    parent_source: str | None = None,
    parent_index: int | None = None,
    parent_object_type: str | None = None,
    parent_layer: str | None = None,
) -> None:
    offset = leg.get("image_offset_px") if isinstance(leg, dict) else None
    for idx, entry in enumerate(_legend_note_entries(leg)):
        text = _note_text(entry)
        item = {
            "id": f"inline-note:{parent_id}:{idx}",
            "kind": parent_kind,
            "token": str(token),
            "x": int(x),
            "y": int(y),
            "label": f"Note: {_note_preview(text)}" if text else "Note (empty)",
            "category": "note",
            "source": "inline_note",
            "object_type": str(parent_object_type or "note"),
            "parent_id": str(parent_id),
            "parent_kind": parent_kind,
            "parent_source": parent_source,
            "parent_index": parent_index,
            "parent_object_type": str(parent_object_type or "note"),
            "note_index": idx,
        }
        if parent_layer:
            item["layer"] = parent_layer
        if isinstance(offset, (list, tuple)) and len(offset) >= 2:
            item["image_offset_px"] = [int(offset[0]), int(offset[1])]
        items.append(item)


_OBJECT_LEGEND_KEYS = (
    "door_pos",
    "border",
    "window",
    "state",
    "cover_pane",
    "inside_cover",
    "window_size",
    "max_pass_size",
    "barred",
    "difficult_terrain",
    "window_material",
    "wall_material",
)
_LAYER_PLACEMENT_STRUCTURAL_KEYS = frozenset({"id", "layer", "token", "pos", "type"})


def _copy_object_legend_keys(dest: dict[str, Any], obj: dict[str, Any] | None) -> None:
    if not isinstance(obj, dict):
        return
    for key in _OBJECT_LEGEND_KEYS:
        if key in obj and obj.get(key) is not None:
            dest[key] = copy.deepcopy(obj[key])


_WALL_SIDES = ("top", "right", "bottom", "left")
_WALL_SUFFIX_ALIASES = {
    "lt": "tl",
    "rt": "tr",
    "lb": "bl",
    "rb": "br",
}
_BORDER_BY_WALL_SUFFIX = {
    "tl": [1, 0, 0, 1],
    "t": [1, 0, 0, 0],
    "tr": [1, 1, 0, 0],
    "r": [0, 1, 0, 0],
    "br": [0, 1, 1, 0],
    "b": [0, 0, 1, 0],
    "bl": [0, 0, 1, 1],
    "l": [0, 0, 0, 1],
    "tb": [1, 0, 1, 0],
    "lr": [0, 1, 0, 1],
}
_DOOR_SUFFIX_TO_INDEX = {
    "t": 0,
    "top": 0,
    "r": 1,
    "right": 1,
    "b": 2,
    "bottom": 2,
    "l": 3,
    "left": 3,
}
_CORNER_WINDOW_PRESETS = {
    "corner_window_tl": {"door_pos": 0, "border": [0, 0, 0, 1]},
    "corner_window_tr": {"door_pos": 0, "border": [0, 1, 0, 0]},
    "corner_window_bl": {"door_pos": 2, "border": [0, 0, 0, 1]},
    "corner_window_br": {"door_pos": 2, "border": [0, 1, 0, 0]},
}
_CORNER_DOOR_PRESETS = {
    # Door replaces one arm of the matching stone_wall_* corner:
    # tl [top+left]  → door on top, keep left wall
    # tr [top+right] → door on top, keep right wall
    # bl [bottom+left] → door on bottom, keep left wall
    # br [bottom+right] → door on bottom, keep right wall
    "corner_door_tl": {"door_pos": 0, "border": [0, 0, 0, 1]},
    "corner_door_tr": {"door_pos": 0, "border": [0, 1, 0, 0]},
    "corner_door_bl": {"door_pos": 2, "border": [0, 0, 0, 1]},
    "corner_door_br": {"door_pos": 2, "border": [0, 1, 0, 0]},
}


def _fixture_leg_for_edges(leg: dict[str, Any], type_name: str | None) -> dict[str, Any]:
    type_key = str(type_name or leg.get("type") or "")
    window_preset = _CORNER_WINDOW_PRESETS.get(type_key)
    if window_preset:
        merged = dict(leg)
        merged.setdefault("item_class", "WindowObjectWall")
        merged.setdefault("door_pos", window_preset["door_pos"])
        merged.setdefault("border", window_preset["border"])
        return merged
    preset = _CORNER_DOOR_PRESETS.get(type_key)
    if not preset:
        return leg
    merged = dict(leg)
    merged.setdefault("item_class", "DoorObjectWall")
    merged.setdefault("door_pos", preset["door_pos"])
    merged.setdefault("border", preset["border"])
    return merged


def _border_list_to_edges(border: list[int]) -> dict[str, bool]:
    return {side: bool(border[idx]) for idx, side in enumerate(_WALL_SIDES)}


def _normalize_wall_suffix(type_name: str | None) -> str | None:
    lowered = str(type_name or "").lower()
    if not lowered:
        return None
    if lowered in ("stone_wall", "barrier") or lowered.endswith("_wall") and lowered.count("_") == 1:
        return "full"
    prefix = "stone_wall_"
    if not lowered.startswith(prefix):
        return None
    suffix = lowered[len(prefix) :]
    suffix = _WALL_SUFFIX_ALIASES.get(suffix, suffix)
    return suffix


def _resolve_wall_border_list(type_name: str | None, leg: dict[str, Any]) -> list[int] | None:
    border = leg.get("border")
    if isinstance(border, (list, tuple)) and len(border) >= 4:
        return [int(bool(x)) for x in border[:4]]

    item_class = str(leg.get("item_class") or "")
    type_key = str(type_name or leg.get("type") or "")
    suffix = _normalize_wall_suffix(type_key)

    if item_class == "StoneWall" or suffix == "full":
        return [1, 1, 1, 1]

    if suffix and suffix in _BORDER_BY_WALL_SUFFIX:
        return list(_BORDER_BY_WALL_SUFFIX[suffix])

    if item_class == "StoneWallDirectional":
        return [0, 0, 0, 0]

    if leg.get("wall") or _categorize_type(type_key) == "wall":
        return [1, 1, 1, 1]

    return None


def _door_pos_to_edges(door_pos: Any) -> dict[str, bool] | None:
    if door_pos is None:
        return None
    if isinstance(door_pos, (list, tuple)):
        if len(door_pos) < 4:
            return None
        edges = _border_list_to_edges([int(bool(x)) for x in door_pos[:4]])
        return edges if any(edges.values()) else None
    try:
        index = int(door_pos)
    except (TypeError, ValueError):
        return None
    if index < 0 or index >= len(_WALL_SIDES):
        return None
    edges = {side: False for side in _WALL_SIDES}
    edges[_WALL_SIDES[index]] = True
    return edges


def _infer_door_pos_from_type(type_name: str | None) -> int | None:
    lowered = str(type_name or "").lower()
    if "door" not in lowered and not _is_window_wall_type(lowered):
        return None
    for suffix, index in _DOOR_SUFFIX_TO_INDEX.items():
        if lowered.endswith(f"_{suffix}"):
            return index
    return None


def _resolve_door_edges(type_name: str | None, leg: dict[str, Any]) -> dict[str, bool] | None:
    item_class = str(leg.get("item_class") or "")
    type_key = str(type_name or leg.get("type") or "")
    is_door_wall = item_class in ("DoorObjectWall", "WindowObjectWall")
    is_door = is_door_wall or item_class == "DoorObject" or _categorize_type(type_key) == "door"
    if not is_door:
        return None

    door_pos = leg.get("door_pos")
    if door_pos is None:
        door_pos = _infer_door_pos_from_type(type_key)

    if is_door_wall or door_pos is not None:
        edges = _door_pos_to_edges(door_pos)
        if edges:
            return edges

    return {side: True for side in _WALL_SIDES}


def _object_catalog_entry(session: Any | None, type_name: str | None) -> dict[str, Any] | None:
    """Return objects.yml for ``type_name`` without deepcopy or miss-reloads."""
    type_key = str(type_name or "")
    if session is None or not type_key or type_key in _NON_OBJECT_CATALOG_TYPES:
        return None
    catalog = None
    if getattr(session, "root_path", None):
        try:
            from natural20.edit_schema import load_objects_catalog

            catalog = load_objects_catalog(session)
        except Exception:
            catalog = None
    if isinstance(catalog, dict):
        entry = catalog.get(type_key)
        return entry if isinstance(entry, dict) else None
    loader = getattr(session, "load_object", None)
    if not callable(loader):
        return None
    try:
        entry = loader(type_key)
    except Exception:
        return None
    return entry if isinstance(entry, dict) else None


def _merge_leg_with_object_catalog(
    session: Any | None,
    leg: dict[str, Any],
    type_name: str | None,
) -> dict[str, Any]:
    """Merge map legend with items/objects.yml so edit edges use border/door_pos."""
    merged = dict(leg or {})
    if type_name:
        merged.setdefault("type", type_name)
    catalog = _object_catalog_entry(session, type_name)
    if catalog:
        return {**catalog, **merged}
    return merged


def _attach_fixture_edges(
    entry: dict[str, Any],
    leg: dict[str, Any],
    type_name: str | None,
    session: Any | None = None,
) -> None:
    resolved_leg = _fixture_leg_for_edges(
        _merge_leg_with_object_catalog(session, leg, type_name),
        type_name,
    )
    border = _resolve_wall_border_list(type_name, resolved_leg)
    if border and any(border):
        entry["wall_edges"] = _border_list_to_edges(border)

    door_edges = _resolve_door_edges(type_name, resolved_leg)
    if door_edges:
        entry["door_edges"] = door_edges


def _token_category(token: str, legend: dict[str, Any]) -> str:
    leg = legend.get(token) or {}
    return _categorize_type(leg.get("type"))


def _is_filler_char(ch: str | None) -> bool:
    return ch in _FILLER_CHARS


def _should_preserve_destination_cell(dest_ch: str, *, moving_category: str, legend: dict[str, Any]) -> bool:
    if _is_filler_char(dest_ch):
        return False
    if moving_category == "wall":
        return False
    if dest_ch == "#":
        return True
    if dest_ch in legend:
        return True
    return True


def _clear_terrain_source_cell(grid: list[str], x: int, y: int, token: str) -> None:
    row_chars = list(grid[y])
    if row_chars[x] != token:
        return
    row_chars[x] = "."
    grid[y] = "".join(row_chars)


def _upsert_entity_placement(
    map_block: dict[str, Any],
    token: str,
    x: int,
    y: int,
    *,
    layer: str = "object",
) -> None:
    entities = map_block.setdefault("entities", [])
    for entry in entities:
        if not isinstance(entry, dict):
            continue
        if entry.get("token") == token and entry.get("layer", "object") == layer:
            entry["pos"] = [int(x), int(y)]
            return
    entities.append({"token": token, "pos": [int(x), int(y)], "layer": layer})


def _resolve_entity_entry_index(
    entities: list,
    legend: dict[str, Any],
    *,
    item_id: str,
    index: int | None = None,
    token: str | None = None,
    from_x: int | None = None,
    from_y: int | None = None,
) -> int | None:
    """Resolve a map.entities[] row index for edit-mode moves."""
    if index is not None:
        if 0 <= index < len(entities):
            return index
        return None

    if isinstance(item_id, str) and item_id.startswith("entities:"):
        try:
            parsed = int(item_id.split(":", 1)[1])
        except (ValueError, IndexError):
            parsed = None
        if parsed is not None and 0 <= parsed < len(entities):
            return parsed

    for i, entry in enumerate(entities):
        if not isinstance(entry, dict):
            continue
        tok = entry.get("token")
        if _entry_uid(str(tok or ""), entry, legend) == item_id:
            return i

    if token is not None and from_x is not None and from_y is not None:
        for i, entry in enumerate(entities):
            if not isinstance(entry, dict):
                continue
            if str(entry.get("token") or "") != str(token):
                continue
            pos = entry.get("pos") or []
            if len(pos) >= 2 and int(pos[0]) == int(from_x) and int(pos[1]) == int(from_y):
                return i

    return None


def enrich_edit_overlay_with_runtime_uids(battle_map, overlay: dict[str, Any]) -> dict[str, Any]:
    """Attach live entity UIDs so draggable tokens map back to YAML entity rows."""
    if battle_map is None:
        return overlay

    entities_by_pos: dict[tuple[int, int], list[Any]] = {}
    for entity, pos in (getattr(battle_map, "entities", None) or {}).items():
        if not pos or len(pos) < 2:
            continue
        key = (int(pos[0]), int(pos[1]))
        entities_by_pos.setdefault(key, []).append(entity)

    for item in overlay.get("items") or []:
        if item.get("source") != "entities":
            continue
        if item.get("kind") not in {"entity", "object"}:
            continue
        try:
            pos_key = (int(item["x"]), int(item["y"]))
        except (TypeError, ValueError, KeyError):
            continue
        candidates = entities_by_pos.get(pos_key) or []
        if not candidates:
            continue
        uid = getattr(candidates[0], "entity_uid", None)
        if uid:
            item["runtime_uid"] = str(uid)

    return overlay


def build_edit_overlay(map_properties: dict[str, Any], session: Any | None = None) -> dict[str, Any]:
    """Return editable placements and terrain markers for the client overlay."""
    legend = _legend_for(map_properties)
    map_block = map_properties.get("map") or {}
    items: list[dict[str, Any]] = []
    terrain: list[dict[str, Any]] = []

    for index, entry in enumerate(map_block.get("entities") or []):
        if not isinstance(entry, dict):
            continue
        token = entry.get("token")
        pos = entry.get("pos")
        if token is None or pos is None:
            continue
        leg = legend.get(token) or {}
        merged = {**leg, **{k: v for k, v in entry.items() if k not in {"token", "pos", "layer"}}}
        type_name = leg.get("type") or merged.get("type")
        layer = entry.get("layer")
        if type_name == "npc" and layer != "object":
            kind = "entity"
        else:
            kind = "object"
        uid = _entry_uid(str(token), entry, legend) or f"entities:{index}"
        label = (
            (merged.get("overrides") or {}).get("label")
            if isinstance(merged.get("overrides"), dict)
            else None
        ) or merged.get("label") or merged.get("name") or str(token)
        item = {
            "id": uid,
            "kind": kind,
            "token": str(token),
            "x": int(pos[0]),
            "y": int(pos[1]),
            "label": str(label),
            "category": _overlay_display_category(type_name),
            "source": "entities",
            "index": index,
            "object_type": str(type_name) if type_name else None,
        }
        _attach_fixture_edges(item, merged, type_name, session=session)
        _attach_note_offset(item, merged)
        items.append(item)
        _append_inline_note_items(
            items,
            x=int(pos[0]),
            y=int(pos[1]),
            token=str(token),
            leg=merged,
            parent_id=str(uid),
            parent_kind=kind,
            parent_source="entities",
            parent_index=index,
            parent_object_type=str(type_name) if type_name else None,
            parent_layer=str(layer) if layer else None,
        )

    for index, raw in enumerate(map_properties.get("player_spawn_points") or []):
        if isinstance(raw, dict):
            pos = raw.get("position")
            label = raw.get("name") or f"Spawn {index + 1}"
            group = raw.get("group")
        else:
            pos = raw
            label = f"Spawn {index + 1}"
            group = None
        if not pos:
            continue
        items.append(
            {
                "id": f"spawn:{index}",
                "kind": "spawn_point",
                "x": int(pos[0]),
                "y": int(pos[1]),
                "label": str(label),
                "category": "spawn_point",
                "source": "player_spawn_points",
                "index": index,
                "group": group,
                "object_type": "spawn_point",
            }
        )

    placement_cells = _layer_placement_cells(map_block)
    for index, entry in enumerate(map_block.get("layer_placements") or []):
        if not isinstance(entry, dict):
            continue
        placement_item = _overlay_item_from_layer_placement(entry, index=index, legend=legend, session=session)
        placement_leg = {
            **dict(legend.get(str(entry.get("token") or "")) or {}),
            **{k: v for k, v in entry.items() if k not in {"id", "token", "pos", "layer"}},
        }
        _attach_note_offset(placement_item, placement_leg)
        if placement_item.get("kind") == "terrain":
            terrain.append(placement_item)
        else:
            items.append(placement_item)
        _append_inline_note_items(
            items,
            x=int(placement_item["x"]),
            y=int(placement_item["y"]),
            token=str(entry.get("token") or ""),
            leg=placement_leg,
            parent_id=str(placement_item["id"]),
            parent_kind=str(placement_item.get("kind") or "terrain"),
            parent_source="layer_placements",
            parent_index=index,
            parent_object_type=placement_item.get("object_type"),
            parent_layer=placement_item.get("layer"),
        )

    meta_rows = map_block.get("meta") or []
    for y, row in enumerate(meta_rows):
        for x, ch in enumerate(row):
            if ch in _FILLER_CHARS:
                continue
            if ("meta", int(x), int(y)) in placement_cells:
                continue
            leg = legend.get(ch) or {}
            type_name = leg.get("type")
            uid = _entry_uid(str(ch), {}, legend) or f"meta:{ch}:{x}:{y}"
            label = (leg.get("overrides") or {}).get("label") if isinstance(leg.get("overrides"), dict) else None
            label = label or leg.get("label") or leg.get("name") or str(ch)
            kind = "meta"
            category = _overlay_display_category(type_name)
            if type_name == "npc":
                kind = "entity"
                category = "npc"
            item = {
                "id": uid,
                "kind": kind,
                "token": str(ch),
                "x": int(x),
                "y": int(y),
                "label": str(label),
                "category": category,
                "source": "meta",
                "object_type": str(type_name) if type_name else None,
            }
            _attach_fixture_edges(item, leg, type_name, session=session)
            _attach_note_offset(item, leg)
            items.append(item)
            _append_inline_note_items(
                items,
                x=int(x),
                y=int(y),
                token=str(ch),
                leg=leg,
                parent_id=str(uid),
                parent_kind=kind,
                parent_source="meta",
                parent_object_type=str(type_name) if type_name else None,
            )

    for layer_name in ("base", "base_1", "base_2"):
        grid = map_block.get(layer_name) or []
        for y, row in enumerate(grid):
            for x, ch in enumerate(row):
                if ch in _FILLER_CHARS:
                    continue
                if (layer_name, int(x), int(y)) in placement_cells:
                    continue
                if ch == "#":
                    terrain.append(
                        {
                            "id": f"terrain:{layer_name}:{x}:{y}",
                            "kind": "terrain",
                            "token": "#",
                            "layer": layer_name,
                            "x": int(x),
                            "y": int(y),
                            "label": "Solid wall",
                            "category": "wall",
                            "object_type": "stone_wall",
                            "wall_edges": {
                                "top": True,
                                "right": True,
                                "bottom": True,
                                "left": True,
                            },
                        }
                    )
                    continue
                leg = legend.get(ch)
                if not leg:
                    continue
                type_name = leg.get("type")
                category = _overlay_display_category(type_name)
                label = leg.get("label") or leg.get("name") or str(ch)
                terrain_id = f"terrain:{layer_name}:{x}:{y}"
                terrain_item = {
                    "id": terrain_id,
                    "kind": "terrain",
                    "token": str(ch),
                    "layer": layer_name,
                    "x": int(x),
                    "y": int(y),
                    "label": str(label),
                    "category": category,
                    "source": "legend",
                    "object_type": str(type_name) if type_name else None,
                }
                _attach_fixture_edges(terrain_item, leg, type_name, session=session)
                _attach_note_offset(terrain_item, leg)
                terrain.append(terrain_item)
                _append_inline_note_items(
                    items,
                    x=int(x),
                    y=int(y),
                    token=str(ch),
                    leg=leg,
                    parent_id=terrain_id,
                    parent_kind="terrain",
                    parent_source="legend",
                    parent_object_type=str(type_name) if type_name else None,
                    parent_layer=layer_name,
                )

    return {
        "items": items,
        "terrain": terrain,
        "annotations": _annotations_for_overlay(map_properties),
        # Elevation authoring layers (docs/ELEVATION.md): group paint groups
        # and individual per-tile overrides, rendered by the edit-mode
        # elevation editor.
        "elevation": {
            "regions": copy.deepcopy(map_block.get("elevation_regions") or []),
            "overrides": copy.deepcopy(map_block.get("elevation_overrides") or []),
        },
    }


def _annotations_for_overlay(map_properties: dict[str, Any]) -> list[dict[str, Any]]:
    overlay_items: list[dict[str, Any]] = []
    for entry in list_map_annotations(map_properties):
        item = dict(entry)
        item['source'] = 'map_annotations'
        overlay_items.append(item)
    return overlay_items


def list_map_annotation_documents(session, map_name: str) -> list[dict[str, Any]]:
    path = resolve_map_yaml_path(session, map_name)
    data = load_map_document(path)
    return list_map_annotations(data)


def save_map_annotation(session, map_name: str, annotation: dict[str, Any]) -> dict[str, Any]:
    path = resolve_map_yaml_path(session, map_name)
    normalized = normalize_annotation(annotation)
    data = upsert_map_annotation(load_map_document(path), normalized)
    save_map_document(path, data)
    return annotation_by_id(data, normalized['id']) or normalized


def remove_map_annotation(session, map_name: str, annotation_id: str) -> dict[str, Any]:
    path = resolve_map_yaml_path(session, map_name)
    data = delete_map_annotation(load_map_document(path), annotation_id)
    save_map_document(path, data)
    return data


def move_map_annotation(session, map_name: str, annotation_id: str, x: int, y: int) -> dict[str, Any]:
    path = resolve_map_yaml_path(session, map_name)
    data = load_map_document(path)
    existing = annotation_by_id(data, annotation_id)
    if existing is None:
        raise KeyError(f'annotation not found: {annotation_id}')

    anchor = annotation_label_anchor(existing)
    if anchor is None:
        raise ValueError(f'annotation {annotation_id} cannot be moved')

    dx = int(x) - int(anchor[0])
    dy = int(y) - int(anchor[1])
    if dx == 0 and dy == 0:
        return existing

    moved = translate_annotation(existing, dx, dy)
    data = upsert_map_annotation(data, moved)
    save_map_document(path, data)
    return annotation_by_id(data, moved['id']) or moved


def update_area_annotation_bounds(
    session,
    map_name: str,
    annotation_id: str,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
) -> dict[str, Any]:
    """Update the bounds of an area annotation."""
    path = resolve_map_yaml_path(session, map_name)
    data = load_map_document(path)
    existing = annotation_by_id(data, annotation_id)
    if existing is None:
        raise KeyError(f'annotation not found: {annotation_id}')
    if existing.get('kind') != 'area':
        raise ValueError(f'annotation {annotation_id} is not an area annotation')

    # Normalize so x1 <= x2 and y1 <= y2
    x1, x2 = min(x1, x2), max(x1, x2)
    y1, y2 = min(y1, y2), max(y1, y2)

    existing['bounds'] = {'x1': x1, 'y1': y1, 'x2': x2, 'y2': y2}
    data = upsert_map_annotation(data, existing)
    save_map_document(path, data)
    return annotation_by_id(data, annotation_id) or existing


def move_map_item(
    session,
    map_name: str,
    *,
    item_id: str,
    kind: str,
    x: int,
    y: int,
    token: str | None = None,
    layer: str | None = None,
    source: str | None = None,
    index: int | None = None,
    from_x: int | None = None,
    from_y: int | None = None,
) -> dict[str, Any]:
    """Move one editable map item and persist to the campaign YAML file."""
    path = resolve_map_yaml_path(session, map_name)
    data = copy.deepcopy(load_map_document(path))
    map_block = _map_block(data)
    legend = _legend_for(data)

    if kind in {"entity", "object"} and (source == "entities" or source is None):
        entities = map_block.setdefault("entities", [])
        target_idx = _resolve_entity_entry_index(
            entities,
            legend,
            item_id=item_id,
            index=index,
            token=token,
            from_x=from_x,
            from_y=from_y,
        )
        if target_idx is None:
            raise KeyError(f"Entity entry not found: {item_id}")
        entities[target_idx]["pos"] = [int(x), int(y)]
    elif kind == "spawn_point":
        slots = data.setdefault("player_spawn_points", [])
        target_idx = index
        if target_idx is None and item_id.startswith("spawn:"):
            target_idx = int(item_id.split(":", 1)[1])
        if target_idx is None or target_idx < 0 or target_idx >= len(slots):
            raise KeyError(f"Spawn point not found: {item_id}")
        entry = slots[target_idx]
        if isinstance(entry, dict):
            entry["position"] = [int(x), int(y)]
        else:
            slots[target_idx] = [int(x), int(y)]
    elif kind in {"entity", "meta"} and source == "meta":
        meta_rows = map_block.setdefault("meta", [])
        if not meta_rows:
            raise KeyError("meta layer missing")
        move_char = token
        if not move_char:
            for row in meta_rows:
                for cell in row:
                    if cell not in _FILLER_CHARS:
                        leg = legend.get(cell) or {}
                        if _entry_uid(str(cell), {}, legend) == item_id:
                            move_char = cell
                            break
                if move_char:
                    break
        if not move_char:
            raise KeyError(f"Meta token not found: {item_id}")
        old_pos = None
        for row_y, row in enumerate(meta_rows):
            for col_x, cell in enumerate(row):
                if cell == move_char and (
                    _entry_uid(str(cell), {}, legend) == item_id
                    or f"meta:{cell}:{col_x}:{row_y}" == item_id
                ):
                    old_pos = (col_x, row_y)
                    break
            if old_pos:
                break
        if old_pos is None:
            raise KeyError(f"Meta placement not found: {item_id}")
        ox, oy = old_pos
        row_chars = list(meta_rows[oy])
        row_chars[ox] = "."
        meta_rows[oy] = "".join(row_chars)
        if int(y) >= len(meta_rows) or int(x) >= len(meta_rows[int(y)]):
            raise IndexError("Target outside meta grid")
        dest_row = list(meta_rows[int(y)])
        dest_row[int(x)] = move_char
        meta_rows[int(y)] = "".join(dest_row)
    elif source == "layer_placements" or str(item_id).startswith("lp_"):
        placements = _layer_placements_list(map_block)
        target = _find_layer_placement(placements, placement_id=item_id)
        if target is None:
            raise KeyError(f"Layer placement not found: {item_id}")
        old_layer = str(target.get("layer") or "base_1")
        old_pos = target.get("pos") or [0, 0]
        old_token = str(target.get("token") or "")
        if len(old_pos) >= 2:
            _clear_layer_grid_cell(
                map_block,
                old_layer,
                int(old_pos[0]),
                int(old_pos[1]),
                expected_token=old_token or None,
            )
        target["pos"] = [int(x), int(y)]
        materialize_layer_placement(map_block, target)
    elif kind == "terrain":
        if not layer or not token:
            raise ValueError("terrain moves require layer and token")
        grid = map_block.get(layer)
        if not grid:
            raise KeyError(f"Layer not found: {layer}")
        old_pos = None
        for row_y, row in enumerate(grid):
            for col_x, cell in enumerate(row):
                if cell == token and f"terrain:{layer}:{col_x}:{row_y}" == item_id:
                    old_pos = (col_x, row_y)
                    break
            if old_pos:
                break
        if old_pos is None:
            raise KeyError(f"Terrain token not found: {item_id}")
        ox, oy = old_pos
        _clear_terrain_source_cell(grid, ox, oy, token)
        if int(y) >= len(grid) or int(x) >= len(grid[int(y)]):
            raise IndexError("Target outside terrain grid")
        dest_row = list(grid[int(y)])
        dest_ch = dest_row[int(x)]
        moving_category = _token_category(str(token), legend)
        if _should_preserve_destination_cell(dest_ch, moving_category=moving_category, legend=legend):
            _upsert_entity_placement(map_block, str(token), int(x), int(y))
        else:
            dest_row[int(x)] = token
            grid[int(y)] = "".join(dest_row)
    else:
        raise ValueError(f"Unsupported move kind: {kind}")

    save_map_document(path, data)
    return data


def _remove_fixture_at_position(map_block: dict[str, Any], x: int, y: int) -> dict[str, Any]:
    """Remove a layer_placements row and/or painted terrain cell at (x, y)."""
    placements = _layer_placements_list(map_block)
    for entry in list(placements):
        if not isinstance(entry, dict):
            continue
        pos = entry.get("pos") or []
        if len(pos) < 2 or int(pos[0]) != int(x) or int(pos[1]) != int(y):
            continue
        old_layer = str(entry.get("layer") or "base_1")
        old_token = str(entry.get("token") or "")
        _clear_layer_grid_cell(
            map_block,
            old_layer,
            int(x),
            int(y),
            expected_token=old_token or None,
        )
        placements.remove(entry)
        return {
            "x": int(x),
            "y": int(y),
            "layer": old_layer,
            "token": old_token,
            "source": "layer_placements",
        }

    for layer_name in ("base_2", "base_1", "base"):
        grid = map_block.get(layer_name)
        if not grid or int(y) >= len(grid) or int(x) >= len(grid[int(y)]):
            continue
        cell_token = grid[int(y)][int(x)]
        if cell_token in _FILLER_CHARS:
            continue
        _clear_layer_grid_cell(
            map_block,
            layer_name,
            int(x),
            int(y),
            expected_token=cell_token,
        )
        return {
            "x": int(x),
            "y": int(y),
            "layer": layer_name,
            "token": cell_token,
        }

    raise KeyError(f"No removable fixture at ({x}, {y})")


def remove_map_item(
    session,
    map_name: str,
    *,
    item_id: str,
    kind: str,
    token: str | None = None,
    layer: str | None = None,
    source: str | None = None,
    index: int | None = None,
    x: int | None = None,
    y: int | None = None,
) -> dict[str, Any]:
    """Remove one editable map fixture and persist to the campaign YAML file."""
    path = resolve_map_yaml_path(session, map_name)
    data = copy.deepcopy(load_map_document(path))
    map_block = _map_block(data)
    legend = _legend_for(data)
    removed: dict[str, Any] = {
        "item_id": item_id,
        "kind": kind,
        "source": source,
    }

    if kind in {"entity", "object"} and (source == "entities" or source is None):
        entities = map_block.get("entities") or []
        target_idx = _resolve_entity_entry_index(
            entities,
            legend,
            item_id=item_id,
            index=index,
            token=token,
            from_x=x,
            from_y=y,
        )
        if target_idx is None:
            raise KeyError(f"Entity entry not found: {item_id}")
        entry = entities.pop(target_idx)
        pos = entry.get("pos") or []
        if len(pos) >= 2:
            removed["x"] = int(pos[0])
            removed["y"] = int(pos[1])
        removed["token"] = entry.get("token")
    elif source == "layer_placements" or str(item_id).startswith("lp_"):
        placements = _layer_placements_list(map_block)
        target = _find_layer_placement(placements, placement_id=item_id)
        if target is None and layer is not None and x is not None and y is not None:
            target = _find_layer_placement(placements, layer=layer, x=int(x), y=int(y))
        if target is None:
            raise KeyError(f"Layer placement not found: {item_id}")
        old_layer = str(target.get("layer") or "base_1")
        old_pos = target.get("pos") or [0, 0]
        old_token = str(target.get("token") or "")
        if len(old_pos) >= 2:
            _clear_layer_grid_cell(
                map_block,
                old_layer,
                int(old_pos[0]),
                int(old_pos[1]),
                expected_token=old_token or None,
            )
            removed["x"] = int(old_pos[0])
            removed["y"] = int(old_pos[1])
        placements.remove(target)
        removed["layer"] = old_layer
        removed["token"] = old_token
    elif kind in {"entity", "meta"} and source == "meta":
        meta_rows = map_block.get("meta") or []
        if not meta_rows:
            raise KeyError("meta layer missing")
        move_char = token
        if not move_char:
            for row in meta_rows:
                for cell in row:
                    if cell not in _FILLER_CHARS:
                        leg = legend.get(cell) or {}
                        if _entry_uid(str(cell), {}, legend) == item_id:
                            move_char = cell
                            break
                if move_char:
                    break
        if not move_char:
            raise KeyError(f"Meta token not found: {item_id}")
        old_pos = None
        for row_y, row in enumerate(meta_rows):
            for col_x, cell in enumerate(row):
                if cell == move_char and (
                    _entry_uid(str(cell), {}, legend) == item_id
                    or f"meta:{cell}:{col_x}:{row_y}" == item_id
                ):
                    old_pos = (col_x, row_y)
                    break
            if old_pos:
                break
        if old_pos is None:
            raise KeyError(f"Meta placement not found: {item_id}")
        ox, oy = old_pos
        row_chars = list(meta_rows[oy])
        row_chars[ox] = "."
        meta_rows[oy] = "".join(row_chars)
        removed["x"] = int(ox)
        removed["y"] = int(oy)
        removed["token"] = move_char
        removed["layer"] = "meta"
    elif kind == "terrain":
        if not layer and str(item_id).startswith("terrain:"):
            parts = str(item_id).split(":")
            if len(parts) >= 4:
                layer = parts[1]
                if x is None:
                    x = int(parts[2])
                if y is None:
                    y = int(parts[3])
        if x is not None and y is not None and (
            str(item_id).startswith("pos:") or not layer
        ):
            pos_removed = _remove_fixture_at_position(map_block, int(x), int(y))
            removed.update(pos_removed)
        else:
            if not layer:
                raise ValueError("terrain removal requires layer")
            if x is None or y is None:
                raise ValueError("terrain removal requires x and y")
            grid = map_block.get(layer)
            if not grid:
                raise KeyError(f"Layer not found: {layer}")
            cell_token = grid[int(y)][int(x)]
            expected = token or (cell_token if cell_token not in _FILLER_CHARS else None)
            _clear_layer_grid_cell(
                map_block,
                layer,
                int(x),
                int(y),
                expected_token=expected,
            )
            removed["layer"] = layer
            removed["x"] = int(x)
            removed["y"] = int(y)
            removed["token"] = expected or cell_token
    else:
        raise ValueError(f"Unsupported remove kind: {kind}")

    save_map_document(path, data)
    return removed


def _terrain_token_char(session, object_type: str) -> str:
    try:
        obj = session.load_object(object_type)
    except Exception:
        obj = {}
    token_spec = obj.get("token")
    if isinstance(token_spec, list) and token_spec:
        raw = token_spec[0]
        if raw is None:
            candidate = ""
        else:
            candidate = str(raw)
    elif isinstance(token_spec, str):
        candidate = token_spec
    else:
        candidate = object_type[:1] or "?"
    if candidate in {"", "None", "none"}:
        candidate = ""
    if len(candidate) != 1:
        fallback = {
            "water": "^",
            "difficult_terrain": "~",
            "briar": "▓",
            "stone_wall": "#",
            "lava": "L",
        }
        candidate = fallback.get(object_type, "?")
    return candidate


def _allocate_legend_token(legend: dict[str, Any], preferred: str) -> str:
    if preferred and preferred not in legend:
        return preferred
    for ch in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789~^*+":
        if ch not in legend:
            return ch
    raise ValueError("No free legend tokens available for terrain")


def _allocate_instance_legend_token(legend: dict[str, Any], prefix: str) -> str:
    base = str(prefix or "n") or "n"
    if base not in legend:
        return base
    n = 2
    while True:
        candidate = f"{base}{n}"
        if candidate not in legend:
            return candidate
        n += 1


def _ensure_instance_legend_token(data: dict[str, Any], session, object_type: str) -> str:
    """Allocate a unique legend token so instance fields (notes, teleporter dest) do not collide."""
    legend = data.setdefault("legend", {})
    preferred = _terrain_token_char(session, object_type)
    token = _allocate_instance_legend_token(legend, preferred)
    try:
        obj = session.load_object(object_type)
    except Exception:
        obj = {}
    legend[token] = {
        "name": obj.get("name", object_type.replace("_", " ").title()),
        "type": object_type,
    }
    _copy_object_legend_keys(legend[token], obj)
    return token


def _ensure_legend_token(data: dict[str, Any], session, object_type: str) -> str:
    legend = data.setdefault("legend", {})
    for token, entry in legend.items():
        if isinstance(entry, dict) and entry.get("type") == object_type:
            return str(token)
    preferred = _terrain_token_char(session, object_type)
    token = _allocate_legend_token(legend, preferred)
    try:
        obj = session.load_object(object_type)
    except Exception:
        obj = {}
    legend[token] = {
        "name": obj.get("name", object_type.replace("_", " ").title()),
        "type": object_type,
    }
    # Persist door/wall/window metadata so edit-mode markers and property
    # forms match the object definition even when map presets are incomplete.
    _copy_object_legend_keys(legend[token], obj)
    return token


def _placement_mode_for_type(type_name: str | None) -> str:
    """Terrain paint writes the ASCII grid; object overlay uses map.entities."""
    category = _categorize_type(type_name)
    if category in ("wall", "door"):
        return "terrain"
    if type_name and str(type_name) in _TERRAIN_OVERLAY_TYPES:
        return "terrain"
    return "object"


def _default_legend_props(
    session,
    object_type: str,
    map_name: str,
    x: int,
    y: int,
) -> dict[str, Any]:
    if object_type == "teleporter":
        return {
            "target_map": map_name,
            "target_position": [int(x), int(y)],
        }
    if object_type == "note":
        return {
            "label": "Note",
            "hide_map_token": True,
            "image_offset_px": [0, 0],
            "notes": [{"note": "", "perception_dc": 0}],
        }
    if object_type == "stairs":
        props = {
            "squares": [[int(x), int(y)]],
            "height": 8,
            "style": "",
            "solid": True,
            "open_well": False,
            "wall_attached": False,
            "hide_map_token": True,
        }
        try:
            from natural20.web.vtt3d_catalog import load_vtt3d_catalog, lookup_catalog
            spec = lookup_catalog({"type": "stairs"}, load_vtt3d_catalog(session)) or {}
        except Exception:
            spec = {}
        if spec.get("open_well") is not None:
            props["open_well"] = bool(spec["open_well"])
        if spec.get("wall_attached") is not None:
            props["wall_attached"] = bool(spec["wall_attached"])
        return props
    if _is_window_wall_type(object_type):
        try:
            obj = session.load_object(object_type) or {}
        except Exception:
            obj = {}
        defaults: dict[str, Any] = {}
        _copy_object_legend_keys(defaults, obj)
        if obj.get("name"):
            defaults.setdefault("name", obj.get("name"))
        return defaults
    return {}


def _apply_legend_defaults(
    legend: dict[str, Any],
    token: str,
    session,
    object_type: str,
    map_name: str,
    x: int,
    y: int,
) -> None:
    entry = legend.setdefault(str(token), {})
    if not entry.get("type"):
        entry["type"] = object_type
    if not entry.get("name"):
        try:
            obj = session.load_object(object_type)
        except Exception:
            obj = {}
        entry["name"] = obj.get("name", object_type.replace("_", " ").title())
    for key, value in _default_legend_props(session, object_type, map_name, x, y).items():
        entry.setdefault(key, copy.deepcopy(value))


def _place_object_layer_fixture(
    map_block: dict[str, Any],
    *,
    token: str,
    x: int,
    y: int,
    extra_fields: dict[str, Any] | None = None,
) -> None:
    """Place an interactable object without overwriting terrain in the ASCII grid."""
    entities = map_block.setdefault("entities", [])
    entities[:] = [
        entry
        for entry in entities
        if not (
            isinstance(entry, dict)
            and str(entry.get("layer") or "object") == "object"
            and list(entry.get("pos") or []) == [int(x), int(y)]
        )
    ]
    entry: dict[str, Any] = {"token": str(token), "pos": [int(x), int(y)], "layer": "object"}
    if extra_fields:
        for key, value in extra_fields.items():
            if key in {"id", "layer", "token", "pos", "type"}:
                continue
            entry[key] = copy.deepcopy(value)
    entities.append(entry)


def _target_terrain_layer(map_block: dict[str, Any], x: int, y: int) -> tuple[str, list[str]]:
    """Pick the topmost layer with a writable filler cell at (x, y)."""
    for layer_name in ("base_2", "base_1", "base"):
        grid = map_block.get(layer_name)
        if not grid:
            continue
        if y < 0 or y >= len(grid) or x < 0 or x >= len(grid[y]):
            continue
        if grid[y][x] in _FILLER_CHARS:
            return layer_name, grid
    raise ValueError(f"No writable terrain layer at ({x}, {y})")


def _resolve_terrain_target_layer(
    map_block: dict[str, Any],
    x: int,
    y: int,
    object_type: str | None,
) -> str:
    """Resolve terrain layer for painting; walls/doors may overwrite occupied base cells."""
    try:
        layer_name, _grid = _target_terrain_layer(map_block, x, y)
        return layer_name
    except ValueError:
        if object_type and _categorize_type(object_type) in ("wall", "door"):
            grid = map_block.get("base")
            if grid and 0 <= y < len(grid) and 0 <= x < len(grid[y]):
                return "base"
        raise


def place_map_layer_item(
    session,
    map_name: str,
    *,
    object_type: str | None = None,
    token: str | None = None,
    layer: str | None = None,
    x: int,
    y: int,
    placement_id: str | None = None,
    extra_fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Place or replace a map fixture and persist to the campaign YAML file."""
    path = resolve_map_yaml_path(session, map_name)
    data = copy.deepcopy(load_map_document(path))
    map_block = _map_block(data)

    resolved_type = object_type
    if not resolved_type and token:
        resolved_type = (_legend_for(data).get(str(token)) or {}).get("type")

    if resolved_type and _placement_mode_for_type(str(resolved_type)) == "object":
        if not object_type:
            object_type = str(resolved_type)
        if str(object_type) in ("note", "stairs"):
            token = _ensure_instance_legend_token(data, session, str(object_type))
        else:
            token = _ensure_legend_token(data, session, str(object_type))
        if str(object_type) != "stairs":
            _apply_legend_defaults(
                data.setdefault("legend", {}),
                str(token),
                session,
                str(object_type),
                map_name,
                int(x),
                int(y),
            )
        else:
            legend = data.setdefault("legend", {})
            entry = legend.setdefault(str(token), {})
            if not entry.get("type"):
                entry["type"] = object_type
            if not entry.get("name"):
                entry["name"] = "Stairs"
        entity_extras = dict(extra_fields or {})
        if str(object_type) in ("note", "stairs"):
            defaults = _default_legend_props(session, str(object_type), map_name, int(x), int(y))
            for key, value in defaults.items():
                entity_extras.setdefault(key, copy.deepcopy(value))
        if extra_fields:
            legend_entry = data["legend"][str(token)]
            for key, value in extra_fields.items():
                if key in {"id", "layer", "token", "pos", "type"}:
                    continue
                if str(object_type) in ("note", "stairs"):
                    continue
                legend_entry[key] = value
        _place_object_layer_fixture(
            map_block,
            token=str(token),
            x=int(x),
            y=int(y),
            extra_fields=entity_extras or None,
        )
        save_map_document(path, data)
        return {
            "id": _entry_uid(str(token), {"token": token, "pos": [int(x), int(y)]}, _legend_for(data))
            or f"entities:{token}:{x}:{y}",
            "placement_kind": "object",
            "token": str(token),
            "x": int(x),
            "y": int(y),
            "object_type": object_type,
        }

    if object_type:
        token = _ensure_legend_token(data, session, object_type)
    if not token:
        raise ValueError("token or object_type is required")

    target_layer = layer
    if not target_layer:
        target_layer = _resolve_terrain_target_layer(map_block, int(x), int(y), object_type)

    placements = _layer_placements_list(map_block)
    placements[:] = [
        entry
        for entry in placements
        if not (
            isinstance(entry, dict)
            and str(entry.get("layer") or "base_1") == str(target_layer)
            and list(entry.get("pos") or []) == [int(x), int(y)]
        )
    ]

    existing_ids = {
        str(entry.get("id"))
        for entry in placements
        if isinstance(entry, dict) and entry.get("id")
    }
    pid = placement_id or _new_placement_id(
        str(target_layer),
        str(token),
        int(x),
        int(y),
        object_type=object_type,
        existing_ids=existing_ids,
    )

    entry: dict[str, Any] = {
        "id": pid,
        "layer": str(target_layer),
        "token": str(token),
        "pos": [int(x), int(y)],
    }
    if extra_fields:
        for key, value in extra_fields.items():
            if key in {"id", "layer", "token", "pos"}:
                continue
            entry[key] = value

    placements.append(entry)
    materialize_layer_placement(map_block, entry)
    save_map_document(path, data)
    return {
        "id": pid,
        "placement_kind": "terrain",
        "layer": str(target_layer),
        "token": str(token),
        "x": int(x),
        "y": int(y),
        "object_type": object_type,
    }


def place_map_terrain(
    session,
    map_name: str,
    *,
    object_type: str,
    x: int,
    y: int,
) -> dict[str, Any]:
    """Paint terrain into the campaign map YAML (edit mode)."""
    return place_map_layer_item(
        session,
        map_name,
        object_type=object_type,
        x=int(x),
        y=int(y),
    )


def _yaml_char_to_grid_cell(layer: str, ch: str | None) -> str | None:
    if ch is None:
        return None
    if layer == "base":
        return ch if ch != "_" else None
    if ch in _FILLER_CHARS:
        return None
    return ch


def _terrain_object_type(obj) -> str | None:
    props = getattr(obj, "properties", None) or {}
    obj_type = getattr(obj, "type", None) or props.get("type")
    if obj_type and str(obj_type) in _TERRAIN_OVERLAY_TYPES:
        return str(obj_type)
    return None


def _sync_map_properties_from_disk(battle_map, session, map_name: str) -> dict[str, Any]:
    path = resolve_map_yaml_path(session, map_name)
    data = load_map_document(path)
    battle_map.properties = data
    battle_map.legend = data.get("legend") or {}
    return data


def _sync_layer_from_yaml(battle_map, map_block: dict[str, Any], layer: str) -> None:
    grid_attr = _LAYER_GRID_ATTR.get(layer)
    if not grid_attr:
        return
    grid = getattr(battle_map, grid_attr)
    rows = map_block.get(layer) or []
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            if x >= len(grid) or y >= len(grid[x]):
                continue
            grid[x][y] = _yaml_char_to_grid_cell(layer, ch)


def _is_removable_map_fixture(obj) -> bool:
    """Return True for map-authored tiles (walls, doors, terrain overlays)."""
    from natural20.item_library.common import StoneWall, StoneWallDirectional
    from natural20.item_library.door_object import DoorObject, DoorObjectWall
    from natural20.item_library.window_object import WindowObjectWall

    if isinstance(obj, (StoneWall, StoneWallDirectional, DoorObject, DoorObjectWall, WindowObjectWall)):
        return True
    return _terrain_object_type(obj) is not None


def _fixture_token_for_tile(map_block: dict[str, Any], legend: dict[str, Any], x: int, y: int) -> str | None:
    """Return the topmost non-filler YAML token that should spawn objects at (x, y)."""
    for layer_name in ("base_2", "base_1", "base"):
        grid = map_block.get(layer_name)
        if not grid or int(y) >= len(grid) or int(x) >= len(grid[int(y)]):
            continue
        ch = grid[int(y)][int(x)]
        if ch in _FILLER_CHARS:
            continue
        if ch == "#":
            return "#"
        if legend.get(ch):
            return str(ch)
    return None


def _resync_terrain_tile(battle_map, x: int, y: int) -> None:
    from natural20.item_library.common import Ground
    from natural20.npc import Npc
    from natural20.player_character import PlayerCharacter

    for obj in list(battle_map.objects_at(x, y)):
        if isinstance(obj, (PlayerCharacter, Npc)):
            continue
        if obj in battle_map.entities:
            continue
        if _is_removable_map_fixture(obj):
            battle_map.remove(obj)

    map_block = (getattr(battle_map, "properties", None) or {}).get("map") or {}
    legend = (getattr(battle_map, "properties", None) or {}).get("legend") or {}
    token = _fixture_token_for_tile(map_block, legend, int(x), int(y))
    if token:
        battle_map._setup_object_with_token(token, (int(x), int(y)))
        return

    if not any(isinstance(obj, Ground) for obj in battle_map.objects_at(x, y)):
        battle_map._setup_object_with_token(".", (int(x), int(y)))


def apply_terrain_placement_to_live_map(
    battle_map,
    session,
    map_name: str,
    placement: dict[str, Any],
) -> None:
    """Apply a single layer placement to the in-memory map without a full reload."""
    data = _sync_map_properties_from_disk(battle_map, session, map_name)
    map_block = data.get("map") or {}
    materialize_all_layer_placements(map_block)
    layer = str(placement.get("layer") or "base_1")
    if layer in _LAYER_GRID_ATTR:
        _sync_layer_from_yaml(battle_map, map_block, layer)
    elif layer == "meta" and map_block.get("meta") is not None:
        battle_map.meta_map = [
            [None for _ in range(len(row))] for row in map_block.get("meta") or []
        ]
        for y, row in enumerate(map_block.get("meta") or []):
            for x, ch in enumerate(row):
                if ch not in _FILLER_CHARS:
                    battle_map.meta_map[x][y] = ch
    _resync_terrain_tile(battle_map, int(placement["x"]), int(placement["y"]))
    if hasattr(battle_map, "_compute_lights"):
        battle_map._compute_lights()


def _unique_uid_for_npc_type(session, npc_type: str, overrides: dict[str, Any] | None) -> str | None:
    from natural20.map_set import unique_npc_uid_for_type

    try:
        return unique_npc_uid_for_type(session, npc_type, overrides)
    except Exception:
        return None


def _find_unique_npc_entity_index(entities: list, legend: dict[str, Any], uid: str) -> int | None:
    for index, entry in enumerate(entities):
        if not isinstance(entry, dict):
            continue
        token = str(entry.get("token") or "")
        if _entry_uid(token, entry, legend) == str(uid):
            return index
    return None


def _find_unique_npc_list_index(npc_list: list, uid: str) -> int | None:
    for index, entry in enumerate(npc_list):
        if not isinstance(entry, dict):
            continue
        overrides = entry.get("overrides") if isinstance(entry.get("overrides"), dict) else {}
        candidate = overrides.get("entity_uid") or entry.get("entity_uid")
        if candidate and str(candidate) == str(uid):
            return index
    return None


def _remove_unique_npc_from_map_yaml(session, map_name: str, uid: str) -> bool:
    """Remove a unique NPC placement from ``map_name`` YAML. Returns True if removed."""
    try:
        path = resolve_map_yaml_path(session, map_name)
    except Exception:
        return False
    if not path.exists():
        return False
    data = copy.deepcopy(load_map_document(path))
    map_block = _map_block(data)
    legend = _legend_for(data)
    removed = False

    entities = map_block.get("entities") or []
    idx = _find_unique_npc_entity_index(entities, legend, uid)
    if idx is not None:
        entities.pop(idx)
        map_block["entities"] = entities
        removed = True

    npc_list = data.get("npc")
    if isinstance(npc_list, list):
        npc_idx = _find_unique_npc_list_index(npc_list, uid)
        if npc_idx is not None:
            npc_list.pop(npc_idx)
            removed = True

    if removed:
        save_map_document(path, data)
    return removed


def _maps_in_set_for(session, map_name: str) -> list[str]:
    lookup = getattr(session, "maps_in_set", None)
    set_for = getattr(session, "map_set_for", None)
    if callable(lookup) and callable(set_for):
        try:
            return list(lookup(set_for(map_name)))
        except Exception:
            return [map_name]
    maps = getattr(session, "maps", None) or {}
    if maps:
        return list(maps.keys())
    props = getattr(session, "game_properties", None) or {}
    configured = props.get("maps")
    if isinstance(configured, dict):
        return list(configured.keys())
    return [map_name]


def place_npc_in_map(
    session,
    map_name: str,
    *,
    npc_type: str,
    x: int,
    y: int,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Place an NPC entity into the campaign map YAML (edit mode persistence).

    Adds a legend entry for the NPC sub_type and an entity placement row.
    Unique NPCs already present on this map (or elsewhere in the same map set)
    are moved instead of duplicated.
    Returns the placement result dict.
    """
    unique_uid = _unique_uid_for_npc_type(session, npc_type, overrides)
    moved_from = None
    if unique_uid:
        merged_overrides = dict(overrides or {})
        merged_overrides.setdefault("entity_uid", unique_uid)
        overrides = merged_overrides

        path = resolve_map_yaml_path(session, map_name)
        data = copy.deepcopy(load_map_document(path))
        map_block = _map_block(data)
        legend = _legend_for(data)
        entities = map_block.setdefault("entities", [])
        existing_idx = _find_unique_npc_entity_index(entities, legend, unique_uid)
        if existing_idx is not None:
            entities[existing_idx]["pos"] = [int(x), int(y)]
            if overrides:
                existing_overrides = entities[existing_idx].get("overrides")
                if isinstance(existing_overrides, dict):
                    existing_overrides.update(overrides)
                else:
                    entities[existing_idx]["overrides"] = dict(overrides)
            save_map_document(path, data)
            token = str(entities[existing_idx].get("token") or "")
            return {
                "id": unique_uid,
                "placement_kind": "entity",
                "token": token,
                "x": int(x),
                "y": int(y),
                "npc_type": str(npc_type),
                "moved": True,
                "from_map": map_name,
                "entity_uid": unique_uid,
            }

        npc_list = data.get("npc") if isinstance(data.get("npc"), list) else []
        npc_idx = _find_unique_npc_list_index(npc_list, unique_uid)
        if npc_idx is not None:
            npc_list[npc_idx]["position"] = [int(x), int(y)]
            save_map_document(path, data)
            return {
                "id": unique_uid,
                "placement_kind": "entity",
                "token": str(npc_list[npc_idx].get("token") or ""),
                "x": int(x),
                "y": int(y),
                "npc_type": str(npc_type),
                "moved": True,
                "from_map": map_name,
                "entity_uid": unique_uid,
            }

        for other_name in _maps_in_set_for(session, map_name):
            if str(other_name) == str(map_name):
                continue
            if _remove_unique_npc_from_map_yaml(session, str(other_name), unique_uid):
                moved_from = str(other_name)
                break

    path = resolve_map_yaml_path(session, map_name)
    data = copy.deepcopy(load_map_document(path))
    map_block = _map_block(data)
    legend = _legend_for(data)

    # Determine or allocate a legend token for this NPC sub_type
    token = None
    for existing_token, entry in legend.items():
        if isinstance(entry, dict):
            if entry.get("type") == "npc" and entry.get("sub_type") == str(npc_type):
                token = existing_token
                break
            if entry.get("sub_type") == str(npc_type):
                token = existing_token
                break

    if token is None:
        token = _allocate_legend_token(legend, "")
        legend[token] = {
            "name": str(npc_type).replace("_", " ").title(),
            "type": "npc",
            "sub_type": str(npc_type),
        }
    else:
        legend_entry = legend[token]
        if not legend_entry.get("name"):
            legend_entry["name"] = str(npc_type).replace("_", " ").title()

    # Add entity placement
    entities = map_block.setdefault("entities", [])
    entity_entry: dict[str, Any] = {
        "token": str(token),
        "pos": [int(x), int(y)],
    }
    if overrides:
        entity_entry["overrides"] = overrides
    entities.append(entity_entry)

    save_map_document(path, data)
    uid = _entry_uid(str(token), entity_entry, legend) or f"entities:{len(entities) - 1}"
    result = {
        "id": uid,
        "placement_kind": "entity",
        "token": str(token),
        "x": int(x),
        "y": int(y),
        "npc_type": str(npc_type),
    }
    if unique_uid:
        result["entity_uid"] = unique_uid
        result["moved"] = bool(moved_from)
        result["from_map"] = moved_from
    return result


def character_sheet_ref(session, sheet_path) -> str:
    """Return a ``PlayerCharacter.load``-compatible sheet path relative to the campaign root."""
    return os.path.relpath(os.path.abspath(str(sheet_path)), os.path.abspath(session.root_path))


def find_character_sheet(session, entity_uid: str) -> str | None:
    """Locate the character sheet for ``entity_uid`` across campaign/import character roots.

    Matches the sheet's ``entity_uid`` first, then the file stem (sheets without an
    explicit ``entity_uid`` are identified by file name in the PC spawner).
    """
    entity_uid = str(entity_uid or "").strip()
    iter_files = getattr(session, "_iter_category_files", None)
    if not entity_uid or iter_files is None:
        return None
    stem_match = None
    for sheet_path in iter_files("characters"):
        try:
            with open(sheet_path, "r", encoding="utf-8") as handle:
                raw = yaml.safe_load(handle) or {}
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(raw, dict) and str(raw.get("entity_uid") or "") == entity_uid:
            return character_sheet_ref(session, sheet_path)
        if stem_match is None and sheet_path.stem.lower() == entity_uid.lower():
            stem_match = sheet_path
    if stem_match is not None:
        return character_sheet_ref(session, stem_match)
    return None


def _validated_sheet_ref(session, sheet: str | None) -> str | None:
    if not sheet:
        return None
    sheet = str(sheet).strip()
    candidate = sheet if sheet.endswith(".yml") else f"{sheet}.yml"
    if not os.path.isfile(os.path.join(session.root_path, candidate)):
        raise ValueError(f"Character sheet not found: {sheet}")
    return sheet


def place_player_in_map(
    session,
    map_name: str,
    *,
    entity_uid: str,
    x: int,
    y: int,
    sheet: str | None = None,
) -> dict[str, Any]:
    """Place or move a Player Character in the campaign map YAML (edit mode persistence).

    Updates the ``player`` list in the map YAML with the new position.
    If the PC is already placed, its position is updated; otherwise a new
    entry is created with the character ``sheet`` (resolved from ``entity_uid``
    when not supplied) so the map can instantiate the PC on load.
    Returns the placement result dict.
    """
    sheet = _validated_sheet_ref(session, sheet)
    path = resolve_map_yaml_path(session, map_name)
    data = copy.deepcopy(load_map_document(path))

    player_list = data.get("player")
    if not isinstance(player_list, list):
        player_list = data.setdefault("player", [])

    entity_uid = str(entity_uid)
    updated = False

    for entry in player_list:
        if not isinstance(entry, dict):
            continue
        overrides = entry.get("overrides") or {}
        if isinstance(overrides, dict) and str(overrides.get("entity_uid")) == entity_uid:
            entry["position"] = [int(x), int(y)]
            if not entry.get("sheet"):
                resolved = sheet or find_character_sheet(session, entity_uid)
                if resolved:
                    entry["sheet"] = resolved
            updated = True
            break

    if not updated:
        for entry in player_list:
            if not isinstance(entry, dict):
                continue
            entry_sheet = entry.get("sheet", "")
            if entity_uid in str(entry_sheet):
                entry["position"] = [int(x), int(y)]
                updated = True
                break

    if not updated:
        sheet = sheet or find_character_sheet(session, entity_uid)
        if not sheet:
            raise ValueError(f"No character sheet found for {entity_uid}")
        new_entry: dict[str, Any] = {
            "position": [int(x), int(y)],
            "sheet": sheet,
            "overrides": {"entity_uid": entity_uid},
        }
        player_list.append(new_entry)

    save_map_document(path, data)
    return {
        "id": f"player:{entity_uid}",
        "placement_kind": "player",
        "entity_uid": entity_uid,
        "x": int(x),
        "y": int(y),
    }


def apply_terrain_removal_to_live_map(
    battle_map,
    session,
    map_name: str,
    removal: dict[str, Any],
) -> None:
    """Apply a single fixture removal to the in-memory map without a full reload."""
    if removal.get("x") is None or removal.get("y") is None:
        return
    data = _sync_map_properties_from_disk(battle_map, session, map_name)
    map_block = data.get("map") or {}
    layer = str(removal.get("layer") or "base_1")
    if layer in _LAYER_GRID_ATTR:
        _sync_layer_from_yaml(battle_map, map_block, layer)
    elif layer == "meta" and map_block.get("meta") is not None:
        battle_map.meta_map = [
            [None for _ in range(len(row))] for row in map_block.get("meta") or []
        ]
        for y, row in enumerate(map_block.get("meta") or []):
            for x, ch in enumerate(row):
                if ch not in _FILLER_CHARS:
                    battle_map.meta_map[x][y] = ch
    _resync_terrain_tile(battle_map, int(removal["x"]), int(removal["y"]))
    if hasattr(battle_map, "_compute_lights"):
        battle_map._compute_lights()


# ---------------------------------------------------------------------------
# Elevation authoring (edit mode)
#
# Two separately-managed layers (docs/ELEVATION.md):
#
# * group level     — ``map.elevation_regions`` paint groups (rect / circle /
#                     polygon with an absolute ``elevation`` or a
#                     ``raise``/``lower`` delta), plus the authored
#                     ``map.elevation`` grid rows.
# * individual tile — ``map.elevation_overrides`` per-square entries.
#
# The engine applies overrides *after* the grid rows and every group, so an
# individual tile-level setting prevails over a group-level one
# (``natural20/utils/elevation.py``).
# ---------------------------------------------------------------------------

ELEVATION_REGION_SHAPES = ("rect", "circle", "polygon")


def _elevation_ft(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _elevation_cell(value: Any) -> int:
    return int(_elevation_ft(value))


def elevation_edit_state(session, map_name: str) -> dict[str, Any]:
    """Return the editable elevation layers of a map YAML document.

    ``{"grid_rows": [...], "regions": [...], "overrides": [...], "size": [w, h]}``
    — the raw authored ``map.elevation`` rows (group grid), the
    ``elevation_regions`` paint groups, and the per-tile
    ``elevation_overrides``.
    """
    path = resolve_map_yaml_path(session, map_name)
    block = _map_block(load_map_document(path))
    return {
        "grid_rows": copy.deepcopy(block.get("elevation") or []),
        "regions": copy.deepcopy(block.get("elevation_regions") or []),
        "overrides": copy.deepcopy(block.get("elevation_overrides") or []),
        "size": list(_map_dimensions(block)),
    }


def normalize_elevation_region(region: Any) -> dict[str, Any]:
    """Validate one paint-group spec and rewrite it into canonical keys."""
    if not isinstance(region, dict):
        raise ValueError("elevation region must be a mapping")
    shape = str(region.get("shape") or "").strip().lower()
    if shape in ("rectangle", "box"):
        shape = "rect"
    elif shape == "disc":
        shape = "circle"
    elif shape == "poly":
        shape = "polygon"
    if shape not in ELEVATION_REGION_SHAPES:
        raise ValueError(f"unsupported elevation region shape: {region.get('shape')}")

    normalized: dict[str, Any] = {"shape": shape}
    if shape == "rect":
        normalized["x"] = _elevation_cell(region.get("x"))
        normalized["y"] = _elevation_cell(region.get("y"))
        width = _elevation_cell(region.get("width", region.get("w")))
        height = _elevation_cell(region.get("height", region.get("h")))
        if width <= 0 or height <= 0:
            raise ValueError("rect regions need a positive width and height")
        normalized["width"] = width
        normalized["height"] = height
    elif shape == "circle":
        normalized["cx"] = _elevation_cell(region.get("cx", region.get("x")))
        normalized["cy"] = _elevation_cell(region.get("cy", region.get("y")))
        radius = _elevation_ft(region.get("radius", region.get("r")))
        if radius <= 0:
            raise ValueError("circle regions need a positive radius")
        normalized["radius"] = radius
    else:
        raw_points = region.get("points") or region.get("polygon") or []
        points = []
        for point in raw_points:
            parts = point.replace(",", " ").split() if isinstance(point, str) else list(point)
            if len(parts) < 2:
                raise ValueError("polygon points need an x and y coordinate")
            points.append([_elevation_cell(parts[0]), _elevation_cell(parts[1])])
        if len(points) < 3:
            raise ValueError("polygon regions need at least 3 points")
        normalized["points"] = points

    if region.get("elevation") is not None and str(region.get("elevation")).strip() != "":
        normalized["elevation"] = _elevation_ft(region.get("elevation"))
    elif region.get("raise") is not None and str(region.get("raise")).strip() != "":
        normalized["raise"] = _elevation_ft(region.get("raise"))
    elif region.get("lower") is not None and str(region.get("lower")).strip() != "":
        normalized["lower"] = _elevation_ft(region.get("lower"))
    else:
        raise ValueError("elevation region needs an elevation, raise or lower value")
    return normalized


def _override_positions(overrides: Any) -> dict[tuple[int, int], dict[str, Any]]:
    by_pos: dict[tuple[int, int], dict[str, Any]] = {}
    for entry in overrides or []:
        if not isinstance(entry, dict) or entry.get("x") is None or entry.get("y") is None:
            continue
        by_pos[(_elevation_cell(entry.get("x")), _elevation_cell(entry.get("y")))] = entry
    return by_pos


def set_elevation_tile_overrides(
    session,
    map_name: str,
    squares,
    elevation_ft: float,
) -> list[dict[str, Any]]:
    """Set the individual (per-tile) elevation of ``squares`` to
    ``elevation_ft`` in the map YAML and return the resulting override list."""
    path = resolve_map_yaml_path(session, map_name)
    data = load_map_document(path)
    block = _map_block(data)
    by_pos = _override_positions(block.get("elevation_overrides"))
    value = _elevation_ft(elevation_ft)
    for square in squares or []:
        if isinstance(square, dict):
            x, y = _elevation_cell(square.get("x")), _elevation_cell(square.get("y"))
        else:
            x, y = _elevation_cell(square[0]), _elevation_cell(square[1])
        by_pos[(x, y)] = {"x": x, "y": y, "elevation": value}
    overrides = [by_pos[key] for key in sorted(by_pos)]
    block["elevation_overrides"] = overrides
    save_map_document(path, data)
    return overrides


def clear_elevation_tile_overrides(
    session,
    map_name: str,
    squares=None,
    clear_all: bool = False,
) -> list[dict[str, Any]]:
    """Remove individual tile elevation overrides from the map YAML (the
    squares fall back to their group-level value) and return what remains."""
    path = resolve_map_yaml_path(session, map_name)
    data = load_map_document(path)
    block = _map_block(data)
    by_pos = _override_positions(block.get("elevation_overrides"))
    if clear_all:
        by_pos.clear()
    else:
        for square in squares or []:
            if isinstance(square, dict):
                x, y = _elevation_cell(square.get("x")), _elevation_cell(square.get("y"))
            else:
                x, y = _elevation_cell(square[0]), _elevation_cell(square[1])
            by_pos.pop((x, y), None)
    overrides = [by_pos[key] for key in sorted(by_pos)]
    block["elevation_overrides"] = overrides
    save_map_document(path, data)
    return overrides


def create_elevation_region(session, map_name: str, region: dict[str, Any]) -> dict[str, Any]:
    """Append one group-level paint group to ``map.elevation_regions``."""
    path = resolve_map_yaml_path(session, map_name)
    data = load_map_document(path)
    block = _map_block(data)
    regions = list(block.get("elevation_regions") or [])
    normalized = normalize_elevation_region(region)
    regions.append(normalized)
    block["elevation_regions"] = regions
    save_map_document(path, data)
    return {"regions": regions, "index": len(regions) - 1, "region": normalized}


def update_elevation_region(
    session,
    map_name: str,
    index: int,
    region: dict[str, Any],
) -> dict[str, Any]:
    """Replace the group-level paint group at ``index``."""
    path = resolve_map_yaml_path(session, map_name)
    data = load_map_document(path)
    block = _map_block(data)
    regions = list(block.get("elevation_regions") or [])
    index = int(index)
    if index < 0 or index >= len(regions):
        raise IndexError(f"elevation region index out of range: {index}")
    normalized = normalize_elevation_region(region)
    regions[index] = normalized
    block["elevation_regions"] = regions
    save_map_document(path, data)
    return {"regions": regions, "index": index, "region": normalized}


def delete_elevation_region(session, map_name: str, index: int) -> list[dict[str, Any]]:
    """Remove the group-level paint group at ``index``."""
    path = resolve_map_yaml_path(session, map_name)
    data = load_map_document(path)
    block = _map_block(data)
    regions = list(block.get("elevation_regions") or [])
    index = int(index)
    if index < 0 or index >= len(regions):
        raise IndexError(f"elevation region index out of range: {index}")
    del regions[index]
    block["elevation_regions"] = regions
    save_map_document(path, data)
    return regions
