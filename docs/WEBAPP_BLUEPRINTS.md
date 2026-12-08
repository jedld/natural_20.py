# Webapp Blueprint Architecture

The Natural 20 web VTT was refactored from a monolithic `webapp/app.py` (~8,000 lines) into domain Flask blueprints and shared helpers. **HTTP paths and runtime behavior are unchanged**; only module layout changed.

## Composition root

`webapp/app.py` (~320 lines) is the bootstrap only:

- Flask / Flask-Session / CORS / SocketIO setup
- Campaign load (`load_campaign_config`, `Session`, `GameManagement`)
- `register_globals(...)` — wires lazy getters for shared runtime state
- Helper registration: template globals, effect listeners, LLM init, perf hooks
- `wire_conversation_service(...)` — registers `/talk` and related conversation helpers
- Blueprint registration (see table below)
- `register_socketio_handlers(socketio)` — SocketIO event handlers
- MCP blueprint registration
- Backward-compat re-exports on the `app` module for tests and lazy imports

Do **not** add new HTTP routes to `app.py` unless they are bootstrap-only (health checks, wiring). Put domain routes in the appropriate blueprint.

## Blueprint map

| Blueprint | Module | Example routes | Endpoint prefix |
|---|---|---|---|
| `assets` | `blueprints/assets.py` | `/assets/*`, `/create_map`, `/upload_map_background`, `/delete_map` | `assets.*` |
| `auth` | `blueprints/auth.py` | `/login`, `/logout`, `/character_selection`, `/select_character` | `auth.*` |
| `ai` | `blueprints/ai.py` | `/ai/*`, including `/ai/config*` (DM Console → AI Settings; `.ai.yaml` via `webapp/ai_config.py`, see [AI_CONFIG.md](AI_CONFIG.md)) | `ai.*` |
| `navigation` | `blueprints/navigation.py` | `/`, `/command`, `/path`, `/switch_map`, `/update`, `/map_state`, `/party/invite`, `/party/sidekick_follow` | `navigation.*` |
| `character` | `blueprints/character.py` | `/character_builder/*`, `/character_editor/*`, journal CRUD, `/inventory/container/*`, `/inventory/use` | `character.*` |
| `notebook` | `blueprints/notebook.py` | `/notebook`, `/notebook/items`, `/notebook/folders`, `/notebook/shared/<id>` — player/campaign notes (SQLite) | `notebook.*` |
| `battle` | `blueprints/battle.py` | `/start`, `/action`, `/target`, `/actions`, `/actions/batch`, turn order, combat log | `battle.*` |
| `dm` | `blueprints/dm.py` | `/admin/*`, `/spawn_*`, inventory, `/equipment`, `/item_card`, `/attunement` (attune / end / cancel; `force` is DM-only), `/rest`, audio, entity admin, `/update_resource_pool`, `/update_inspiration`, `/admin/map_sets`, `/admin/map_set/*`, `/admin/sidekick`, `/dm/notes`, `/dm/token_models*` (3D figure uploads/bindings, helper `helpers/token_models.py`; see [VTT_3D.md](VTT_3D.md) → "Token models"), `/admin/illumination`, `/move_entity`, `/delete_entity`, `/undo_delete_entity` (DM Delete-key + Ctrl+Z), `/admin/users` + `/admin/manage_users` (login/role/PC-assignment management, backed by `webapp/user_management.py`), `/dm/battle_script` (GET/POST, DM Console → Battle Scripts tab, `static/battle_scripts.js`; see [BATTLE_SCRIPTS.md](BATTLE_SCRIPTS.md)) | `dm.*` |
| `edit` | `blueprints/edit.py` | `/edit/session`, `/edit/overlay`, `/edit/move`, `/edit/map_graph`, `/edit/map_graph/layout` (campaign YAML authoring; per-DM-session edit mode) | `edit.*` |
| `merchant` | `blueprints/merchant.py` | `/merchant`, `/merchant/preview`, `/merchant/trade` | `merchant.*` |
| `undo` | `blueprints/undo_bp.py` | `/undo/status`, `/undo/history` (DM), `/undo/turn` (DM or the current combatant's controller; 409 while the game loop / a reaction / legendary / bardic window is open), `/undo/last`, `/undo/to` — takeback over the live world state via the `natural20.undo` journal (re-seeds the turn's deterministic dice after a rewind; see [UNDO_SYSTEM.md](UNDO_SYSTEM.md)) | `undo.*` |
| `client_3d` | `blueprints/client_3d.py` | `/3d` — Three.js VTT sibling (see [VTT_3D.md](VTT_3D.md)) | `client_3d.*` |
| *(none)* | `blueprints/socketio_handlers.py` | `connect`, `register`, `message`, `disconnect`, `request_effects` | N/A (SocketIO) |
| `mcp` | `mcp/` package | `POST /mcp` (Streamable HTTP JSON-RPC), `/mcp/manifest`, `/mcp/tools/list`, `/mcp/tools/call` | `mcp.*` |

Conversation routes (`/talk`, etc.) are registered by `conversation_service.register_conversation_routes` via `helpers/conversation_wiring.py`, not a blueprint.

## Roll Initiative (`POST /battle`)

- The `Battle` is built from the maps the combatants stand on (`_battle_maps_for`), not the campaign's starting map, so battles on maps created or edited at runtime work. Unknown combatant UIDs return 400.
- `_validate_opposing_groups` checks the battle roster (`battle.entities`) before `battle.start()`; `combat_order` is empty until initiative is rolled. The battle is only installed as current after validation passes.
- `controller: "manual"` entries use `GameControllerRegistry.manual_controller_for_entity`: the existing `WebController` (assigned players keep control) or a new one; whenever no user is attached, `dm` is added so the DM drives the turn.

## Pathfinding in battle mode

The webapp uses a **server-client pathfinding architecture** for combat movement:

1. **Server-side** (`natural20/ai/path_compute.py`): Full A* pathfinding with `map.passable()` which checks `map.tokens[]` for battle entities. Respects DnD 5e creature blocking rules (you cannot move through another creature's space unless two sizes larger or squeezing).
2. **Client-side** (`webapp/static/path_compute.js`): Lightweight A* using a **pathfinding snapshot** built by `natural20/ai/pathfinding_cost_map.build_pathfinding_snapshot()`. The snapshot precomputes tile flags (blocked, difficult, hazard, passability bitmasks) for O(1) client-side lookups.

### Waypoints (`accumulatedPath`)

Both clients support mid-move waypoints (2D: `Q` key pivot points; 3D: `Q` key, `client-3d/src/main.js`). When a request carries `accumulatedPath` (JSON list of `[x, y]` starting at the entity's current square):

- The entity is resolved at `accumulatedPath[0]` (the entity has not actually moved yet).
- A* runs from the **last** accumulated square (the newest pivot) to the destination, so the response `path` is only the new segment; the accumulated route is charged against the movement budget (`PathCompute.compute_path(accumulated_path=...)`).
- Clients join the full route as `accumulatedPath.slice(0, -1) + path` (drop the duplicated join square) and send that as `/action`'s `path`; the server's own cost view is `full_path = accumulated_path + path[1:]`.

### Battle entity blocking

When `build_pathfinding_snapshot()` receives a `battle` argument, it collects opposing combatant positions and marks them as blocked in the snapshot's `blocked` array and passability bitmasks. This ensures client-side A* avoids walking through enemies — the same behavior as server-side pathfinding.

**Key implementation details:**

- `navigation.py:compute_path()` (line ~544) calls `PathCompute(battle, battle_map, entity)` for server-side paths.
- `navigation.py:path_cost_map()` (line ~741) calls `build_pathfinding_snapshot(battle_map, entity, battle)` for client-side cost maps.
- `build_pathfinding_snapshot()` filters combatants by: `battle.opposing()`, `incapacitated()` check, and `token_size()` for multi-tile entities.
- Enemies at `battle.entity_or_object_pos(combatant)` positions are marked in the `blocked` array and excluded from `pass_normal`/`pass_squeeze` bitmasks.
- The `ignore_opposing` flag (used for out-of-combat movement) skips enemy blocking entirely.

### Movement distance computation

Server-side `PathCompute.trim_path_by_movement()` correctly converts grid distance to feet:

```python
# distances[px][py] = grid steps from source
grid_steps = distances[px][py]
available_movement_cost = grid_steps * self.map.feet_per_grid
# Compare against entity's available movement (feet)
if available_movement_cost > entity.available_movement(battle):
    # Trim path here
```

This conforms with DnD 5e where movement is measured in feet (5 ft = 1 grid square by default).

### Tests

- `tests/test_pathfinding_cost_map.py` — parity between `PathCompute` and `SnapshotPathCompute`
- `tests/test_pathfinding_battle_entities.py` — battle combatant blocking verification (mock + real `Battle` object tests)

## Shared helpers

`webapp/blueprints/helpers/` holds cross-cutting logic. Helpers must **not** import blueprint modules (avoid cycles).

| Module | Role |
|---|---|
| `runtime_state.py` | Lazy getters/setters: `get_current_game()`, `get_socketio()`, `get_event_manager()`, tile/map padding, etc. |
| `undo_tx.py` | `as_undo_step(label)` decorator: wraps a DM mutation route in one `natural20.undo` transaction so `POST /undo/last` / MCP `dm.undo` can reverse it (endpoint name preserved); ~24 `dm.py` routes use it (see [UNDO_SYSTEM.md](UNDO_SYSTEM.md)) |
| `auth_utils.py` | `logged_in`, `roles_for_username`, `user_role` |
| `template_globals.py` | Jinja globals/filters (`t`, `describe_terrain`, `process_action_hash`, …) |
| `action_utils.py` | Action class resolution (falls back to `class_feature_registry.action_class_named`, so registry-only actions such as `SacredWeaponAction` or `AttackOptionAction` need no extra mapping), battle action helpers |
| `effects.py` | Effect caches, `register_effect_listeners()` (battle-end narration, control override, turn-skipped, reaction-step window relay, coalesced `zone_changed` → `refresh_map`), `register_battle_end_hook_handlers()` (campaign hooks + combat recap + NPC kill reactions) |
| `special_effects.py` | Client effect payload filtering |
| `journal_utils.py` | `_record_narration_for_pcs` (shared by effects and battle) |
| `character_builder_utils.py` | Character builder/import helpers |
| `character_builder_restrictions.py` | Campaign min/max level and class/spell/feat/ability blacklists |
| `character_selection.py` | Login PC vs sidekick partition and `character_selection.sidekick_slots` |
| `pvp.py` | PvP team config and battle autofill |
| `map_sets.py` | Activate / create / assign / place-party / party-travel for campaign map sets (`docs/MAP_SETS.md`) |
| `party_travel.py` | Confirmation prompt when a PC steps on a `party_travel` teleporter; Interact / tile hover retries after cancel |
| `sidekick_control.py` | Join/leave party sidekicks, WebController owner registration, and the auto-follow toggle (`set_auto_follow_and_control`) |
| `npc_stat_block.py` | 5e creature stat-block payload, NPC sheet access (`/info`) |
| `llm_init.py` | LLM handler init, game-context function registration |
| `object_spawner_utils.py` | Object catalog categories for the object spawner |
| `npc_spawner_utils.py` | NPC catalog CR labels, unique flags, and live map-set presence |
| `asset_utils.py` | Static URL helpers; `/assets/items` and `/assets/objects` resolve campaign (then imports / expansion packs) before bundled static |
| `token_models.py` | 3D VTT token-model library (`<campaign>/assets/models/tokens/`): upload + auto-convert (STL / `.unity3d` / zip → GLB via `webapp/model_convert/`), assignments in `vtt3d.yml` `tokens:` (`/dm/token_models*`, MCP `dm.token_model`; `docs/VTT_3D.md` → "Token models") |
| `campaign_config.py` | Campaign path / index loading |
| `cors_config.py` | CORS origins, SocketIO async mode |
| `perf.py` | Request timing instrumentation |
| `conversation_wiring.py` | `ConversationService` setup and `/talk` route registration |
| `teleport_destinations.py` | Teleport-spell destination databases: `/dm/teleport_destinations` (GET list + POST op=add/update/delete/set_familiarity) and MCP `dm.teleport_destination` share `apply_op`; destinations live in `entity.properties['teleport_destinations']` (`natural20/utils/teleport_destinations.py`, `docs/TELEPORT_DESTINATIONS.md`) |
| `instruction_follow.py` | Player free-text instruction runs executed step by step by the System One (JEV) decision model; per-entity run state in `session_state['active_instructions']`; provider gating via `combat_llm_provider_for` (`docs/PLAYER_INSTRUCTIONS.md`) |

Blueprints read shared state through `runtime_state` accessors, **not** by importing from `webapp.app`.

### LLM providers

Provider adapters live in `webapp/llm_handler.py` behind an `LLMProvider` ABC. `LLMHandler` owns a
`providers` registry (`ollama`, `openai`, `anthropic`, `llama_cpp`, `mock`, and `jev`) and
instantiates the configured one via `_instantiate_provider(name)`. Env wiring for the DM provider is in
`configure_llm_handler_from_environment()` and for the NPC provider in
`configure_npc_provider_from_environment()` (both in `blueprints/helpers/llm_init.py`).

`JevProvider` (TypeSafe "System One") is a **decision** provider, not a prose generator:

- Native API: `decide_action(state, options)` → `{index, choice, confidence, probabilities}` and
  `decide_bool(state, question)` → `{noul, confidence}`, wrapping `TypeSafeClient.system_one` with
  `Choice` / `Noul` questions.
- `send_message()` intentionally returns a note (Jev cannot narrate); keep NPC `/talk` on a
  generative provider (`ollama`/`openai`/`llama_cpp`).
- **NPC battle AI (recursive action tree):** when the attached provider is a `JevProvider`,
  `LlmMcpController.select_action` / `move_for` route through `JevActionPlanner` in
  `natural20/utils/jev_decision.py`, which recommends the action *type* first (attack, spell,
  move, help, dodge, ...) and then recursively formulates the full tree —
  `attack -> weapon -> target`, `spell -> spell name (and level) -> target`, and special
  movement handling `move -> entity (melee range) | defensive square | hide | offensive square`.
  See `docs/JEV_NPC_BATTLE_AI.md`. Any planner failure falls back to the flat `decide_action`
  index path (`_ask_llm_for_choice`) or the generic heuristic controller.
- Requires `pip install typesafe-sdk`; degrades gracefully (provider reports unavailable) if the SDK
  or `TYPESAFE_API_KEY` is missing. Env: `LLM_PROVIDER=jev`, `TYPESAFE_API_KEY`, `TYPESAFE_BASE_URL`
  (default `https://api.typesafe.ai`), `TYPESAFE_MODEL` / `TYPESAFE_DEFAULT_MODEL` (default
  `jev-latest`), `JEV_TIMEOUT` (default `8`).
- Tests: `tests/webapp/test_jev_provider.py` (provider) and `tests/test_npc_battle_ai.py`
  (recursive planner + controller wiring).

### Campaign character builder limits

Set in `user_levels/<campaign>/game.yml` (or `index.json`) under `character_builder`:

```yaml
character_builder:
  min_level: 1
  max_level: 3
  # Optional allow-list. Omit or leave empty to offer every loaded
  # background (campaign + templates). A non-empty list hides the rest.
  # allowed_backgrounds: [haunted_one]
  blacklist:
    classes: [warlock, paladin]
    spells: [fireball, wish]
    feats: [sharpshooter]
    abilities: [action_surge]   # class features / subclasses by slug
    backgrounds: []             # optional denylist (used when no allow-list)
```

`game.yml` overrides `index.json` when both define the same keys. The builder UI and `/create_character` / `/update_character` enforce these limits server-side. Death House omits `allowed_backgrounds` so Haunted One and the SRD template backgrounds are all selectable.

Login character select can also require a companion. In `game.yml`:

```yaml
character_selection:
  sidekick_slots: 1   # 0 = one hero; 1 = one PC and one sidekick
```

The UI splits **Player Characters** and **Sidekicks**. Death House sets `sidekick_slots: 1`.

## Adding or moving routes

1. Pick the blueprint by domain (combat → `battle`, DM admin → `dm`, etc.).
2. Keep the **same URL path and HTTP method** unless intentionally changing the API.
3. Use blueprint-local `@<bp>.route(...)`; endpoint names become `<blueprint>.<function_name>`.
4. Update templates/JS `url_for(...)` if endpoint names change (prefer keeping function names stable).
5. For DM-only endpoints, extend the matching MCP tool in `webapp/mcp/tools_dm.py` and update `AGENTS.md` catalogue.
6. Regenerate parity baselines and run parity tests (below).

### Import conventions

- Action classes: `from natural20.actions.attack_action import AttackAction` (not `natural20.action`).
- Session/game: `get_current_game()` from `runtime_state`, not module-level `app.current_game` inside blueprints.
- Optional lazy imports from `webapp.app` remain for MCP and legacy tests; prefer `runtime_state` in new code.

## Parity harness

Route and SocketIO inventories are frozen in `plans/artifacts/`:

- `routes_baseline.json` — URL rules and endpoint names
- `endpoints_baseline.json` — Flask endpoint map
- `socketio_events_baseline.json` — SocketIO event names

Regenerate after route moves:

```bash
python scripts/generate_baseline_artifacts.py
```

Run parity tests:

```bash
pytest -q tests/webapp/test_route_inventory_parity.py \
       tests/webapp/test_endpoint_name_parity.py \
       tests/webapp/test_socketio_event_parity.py
```

Blueprint smoke tests live in `tests/webapp/test_*_blueprint.py` and `tests/webapp/test_socketio_handlers.py`.

## Bootstrap wiring checklist

When adding startup-side behavior, wire it from `app.py` in this order (approximate):

1. `register_globals(...)`
2. `register_template_globals(app)`
3. `register_effect_listeners(...)` — required for battle-end narration and control-override events
4. LLM / conversation / PvP helpers, then `register_battle_end_hook_handlers(...)` (campaign `battle_end_hooks`, post-combat journal/memory recaps, and the `died` listener for NPC kill reactions in `webapp/npc_kill_reaction.py`)
5. `register_perf_instrumentation()`
6. Register blueprints
7. `register_socketio_handlers(socketio)`

`wire_conversation_service` uses **live getters** (`lambda: current_game`) so tests can monkeypatch `app.current_game` after import.

## Campaign edit mode

Logged-in DMs can enter and leave campaign edit mode at any time from the VTT hamburger menu (**Enter Edit Mode** / **Exit Edit Mode**), including mid-game. Edit chrome (fixture overlays, landmarks panel, YAML spawners, Map Connections) is limited to **that DM's Flask session**; other players keep a normal play session.

Bottom-of-map chrome is stacked in two docks so panels do not cover each other: `#map-chrome-left` (zoom controls, then landmarks above them in edit mode) and `#map-chrome-right` (minimized local chat above DM notes). The DM POV portrait dock is content-sized and centered between those columns.

The hamburger (`#floating-menu`) uses the same dark chrome. DM entries are grouped as Combat, Table, Spawn, Authoring (edit mode, map pins, AI assistant), then Session (notes, journal, combat log, world time, log out). Icons are Glyphicons already used elsewhere in the VTT.

`POST /edit/session` with `{ "enabled": true|false }` toggles `session['edit_mode']`. YAML mutations (`/edit/move`, place/remove, etc.) still write `maps/*.yml` via `natural20/map_editor.py` and reload the live map, so the world changes are shared — only the authoring UI is session-scoped. Tokens with no `entities` entry are moved live (`_move_live_entity`). For player characters, `_persist_player_position` then writes the square to the map YAML `player:` list through `map_editor.place_player_in_map`. It updates the PC's entry, matched by `overrides.entity_uid` or sheet name, or adds one with the resolved sheet, so the PC respawns there after a restart, including deferred spawns. The response has `persisted: true` for those. Other runtime tokens, such as spawned NPCs, return `persisted: false`, so their position lasts until the map reloads unless the game is saved.

`GET /edit/overlay` is rebuilt from map YAML on each request. It must not call `Session.load_object()` for NPC/PC legend types: those names are missing from `items/objects.yml`, and a catalog miss used to reload the whole YAML file once per entity (about 1.5s on tavern). The client also coalesces overlay reloads so a tile refresh does not fire the endpoint twice. The payload includes an `elevation` block (`regions` + `overrides`) that `edit_mode.js` hands to `MapElevationEdit.render` so elevation markers survive tile refreshes.

### Elevation authoring (edit mode)

The **Elevation panel** (`webapp/static/map_elevation_edit.js`, docked in `#map-chrome-left` and enabled from `edit_mode.js` `setEnabled`) edits per-square elevation in **two separately-managed layers**: a **Groups** tab for the `map.elevation_regions` paint groups (rect/circle two-corner click, polygon vertices + Finish, Set-to / Raise-by / Lower-by value, select → Apply value / Resize bounds / delete) and an **Individual tiles** tab for `map.elevation_overrides` (paint/erase by click or click-drag rectangle; overrides always prevail over any group covering the square; erasing restores the group value). Armed modes intercept map clicks: `edit_mode.js` skips the fixture editor while `MapElevationEdit.isIntercepting()`.

Routes (`edit.*`): `GET /edit/elevation` (both layers + grid rows + size), `POST /edit/elevation/region` (`op=create|update|delete`, `region`, `index`), `POST /edit/elevation/tiles` (`op=set|clear|clear_all`, `squares`, `elevation` ft). All are DM + edit-mode gated, validate against the live map size, and write the map YAML through `natural20/map_editor.py` (`elevation_edit_state`, `normalize_elevation_region`, `create/update/delete_elevation_region`, `set/clear_elevation_tile_overrides`), then `reload_map_by_name` + `refresh_map`. Rules/precedence: `docs/ELEVATION.md` ("Editing elevation (edit mode)"); tests: `tests/test_elevation.py::ElevationTileOverrides`, the elevation helpers in `tests/test_map_editor.py`, and `n20-webapp/tests/webapp/test_elevation_edit_route.py`. After editing the JS run `npm run build:assets`.

`--edit` / `N20_EDIT_MODE=1` is optional: it no longer auto-logs anyone in or grants DM to every user. After a real DM login, that session starts already in edit mode. The DM menu includes **Map Connections** (`GET /edit/map_graph`, opens in a new tab) while edit mode is on. Dragging map tiles persists their positions to campaign `map_graph.yml` via `POST /edit/map_graph/layout`; reload restores that layout.

## DM entity delete (Delete / Ctrl+Z)

DMs can remove the currently focused entity — the active action-bar entry, or the
POV entity when no bar is open — by pressing **Delete**, and restore the most
recent removal with **Ctrl+Z** (Cmd+Z on macOS).

- `POST /delete_entity` (`blueprints/dm.py`) captures undo state *before* removal:
  map, square, group, battle membership + initiative, and whether the DM's POV
  was on the entity. State is kept in `session_state['entity_delete_undo']`
  (per-DM in-memory stack, newest last, capped at 20).
- `POST /undo_delete_entity` restores the token to its original square (nearest
  free square via spiral search if it is now occupied), re-adds it to the active
  battle with its saved initiative when it was deleted mid-battle, and restores
  the DM POV if it had pointed at the removed entity. Emits `initiative`,
  `turn`, and `refresh_map`.
- Client side lives in `webapp/static/engine.js` (`keydown.dmEntityDelete`
  handler + `DmDeleteUndo` surface). The hotkeys are suppressed while typing in
  inputs/modals, while targeting/movement selection is active, and while
  binding action-bar hotkeys (where Backspace/Delete clears the pending
  binding). In campaign edit mode the Delete key still removes the map YAML
  fixture via `window.EditMode.removeFixture(...)` (persisted, not undo-stack).
- Players get 403 on both routes; only the DM of a session sees the hotkeys act.
- Tests: `n20-webapp/tests/webapp/test_entity_delete_undo.py` (server round-trips)
  and the `DM Delete / Ctrl+Z` block in `n20-webapp/webapp/static/engine.test.js`.

## Map settings panel (DM)

The **Maps & Map Sets** modal (`#mapModal`) has a **Map Settings** section
below the map cards (DM-only, like the whole modal): a map picker
(`#map-settings-target`) plus one control per setting; every control id is
`map-setting-<key>` (checkbox for `bool`, `input` for `int`). The panel loads
values on modal show / map change (`GET /map_settings?map=…`) and posts on
change (`POST /map_settings` with `{map, settings}` JSON).

- Shared helper: `webapp/blueprints/helpers/map_settings.py` owns the
  `MAP_SETTINGS_FIELDS` whitelist (`key -> (default, kind, getter)`), the
  generic apply/persist (`apply_map_settings`, writes top-level keys into the
  map YAML, omitting default values) and the socket broadcast
  (`broadcast_map_settings` → `message {type:'map_settings', message:{map, settings}}`).
- Routes: `GET/POST /map_settings` in `blueprints/assets.py` (403 for
  non-DMs; unknown keys → 400, unknown map → 404).
- Client: the `map_settings` socket case in `engine.js`
  (`EventQueue.applyMapSettingsBroadcast`) live-applies settings to the
  displayed map; `Utils.updateMapDisplay` and `processMapEvent` honor the
  `stretch` flag carried by POV-switch JSON and `map` socket payloads
  (`Map.background_stretch()` engine accessor, added to the `index.html`
  render context as `background_stretch`).
- Current setting: `background_stretch` — stretches the background
  image/video to exactly fit the battlefield grid (`object-fit: fill` +
  explicit height) instead of cropping with `cover`.
- MCP mirror: `dm.map_settings` (op=get|set) in `webapp/mcp/tools_dm.py`.
- To add a setting: extend `MAP_SETTINGS_FIELDS`, add a `map-setting-<key>`
  control in `index.html`; the endpoint, persistence, broadcast, MCP tool and
  panel JS are generic.

## Create new map (unified form)

The map-picker's **Create New Map** tile (`#create-new-map` inside `#mapModal`)
opens a single unified Bootstrap modal (`#newMapModal`, DM-only, sibling of
`#mapModal` in `webapp/templates/index.html`) instead of four sequential
`window.prompt()` dialogs plus a separate image upload. One form configures
everything and posts one multipart request:

- Fields: map **name** (slug-validated on the client), **width/height**
  (2–100 tiles), **illumination** slider (0–100% → `0..1`), **description**,
  **map set** select (existing sets from the `map_sets` render context +
  `+ New map set…` which reveals a label input), and a **background image**
  dropzone (file browse + drag-drop, live `URL.createObjectURL` preview,
  clear button).
- Submit: `NewMapForm` (`webapp/static/engine.js`) builds a `FormData`
  (`name`, `width`, `height`, optional `description` / `illumination` /
  `map_set` / `map_set_label` / `image`) and `$.ajax`-posts it (multipart;
  `ajaxPost` cannot) to `POST /create_map` (`blueprints/assets.py`).
- Server: writes `maps/<name>.yml` (with `description`,
  `map.illumination`, and `background_image` when an image is uploaded),
  saves the image as PNG under `assets/maps/<name>.png` (PIL RGBA
  conversion, raw-save fallback) or generates a placeholder thumbnail,
  registers the map via `Session.register_map(..., map_set=...)`, and
  persists `maps` + `map_sets` to `game.yml` (new sets are pre-created with
  the user-supplied label via `MapSetRegistry.ensure_set` so the label is
  not lost to the default) and `other_maps` to `index.json`. Returns
  `{status: 'ok', name: <map_id>}`; errors are 400s with `{error}`.
- Post-create (client): inserts/refreshes the map tile with a cache-busted
  thumbnail, then `Utils.switchMap(...)` to the new map and re-centers the
  POV entity — the legacy behavior of the prompt flow is preserved.
- Tests: `TestCreateMapBlueprint` in
  `n20-webapp/tests/webapp/test_assets_blueprint.py` (multipart round-trips,
  placeholder, new map-set label persistence, name/duplicate rejection).

## Autosave error toaster (DM)

When background autosave (`autosave: true`) fails, the DM sees a dismissible
error toaster with the full error details — no need to dig through server
logs.

- Server: `GameManagement._emit_autosave_error` (`webapp/utils.py`) is called
  from the save worker's failure paths and emits a SocketIO `message` with
  `type: 'autosave_error'` to the SIDs of all logged-in DMs. The payload
  carries `title`, `error_type`, `error`, the last 4000 chars of the
  traceback, `target_file`, `save_dir`, and the `autosave` flag. Emitting
  never breaks the save worker (double-guarded).
- Client: the `EventQueue` `autosave_error` case
  (`webapp/static/engine.js`) renders via `showAutosaveErrorToaster(msg)` —
  a red toast in the toast container with the error summary (type, message,
  target file, save dir), the full traceback in a `<pre>` block, and a close
  button; it auto-expires after 60 s (longer than normal toasts). Players are
  never shown the toaster (defensive `isDmUser()` check on top of the
  server-side DM-only targeting).
- Tests: `n20-webapp/tests/webapp/test_autosave_error_emit.py` (payload shape,
  DM-only targeting, worker non-interruption).

## Combat turn loop and reaction resume

`GameManagement.game_loop()` (`webapp/utils.py`) runs turns via `_run_turns`:
`Battle.skip_dead_turns()` (dead creatures get no turn, no end-of-turn
effects and no legendary window), `start_turn()`, `ai_loop()` for conscious
combatants (unconscious ones only roll their death save), then `_finish_turn`
(`end_turn()` → legendary actions, `next_turn()`). Do not call
`entity.resolve_trigger('end_of_turn')` before `battle.end_turn()`: `end_turn`
already does it, and `next_turn` skips its own `end_of_turn` event when
`end_turn` fired one for the same slot.

Headless loops (tests, `scripts/simulate_priest_quarters.py`) drive
`Battle.while_active(max_rounds, callback)` instead: it runs
`skip_dead_turns` → `start_turn` → `begin_turn` → `reset_turn` (conscious
only) → `callback(entity)` (the per-turn action loop; return falsy to
proceed) → `end_of_turn` trigger → legendary window → `next_turn`. The
`max_rounds` cap is enforced on both advance paths (`skip_dead_turns`
forwards it to `_advance_turn_index`, and `while_active` re-checks
`battle.round > max_rounds` after each skip) — a dead-combatant cluster that
wraps the initiative index used to bypass the cap, running stalemate battles
forever. Note `battle.round` starts at 0 (first lap) and only increments on
initiative wrap; `top_of_the_round` fires on wrap with the incremented value,
so the human round number is `battle.round + 1`.

### Turn order round indicator

`GET /turn_order` re-renders `templates/battle.html`, whose first element is a
stylized **Round N** badge (`#battle-turn-order .round-indicator` in
`styles.css`: dark banner, gold d20 icon and pill, matching the top-of-round
gold accents). It follows the D&D 5e convention — the engine's 0-based
`battle.round` is shown as `round + 1` — and is rendered for **all roles**
(DM and players). The template prefers the `battle_round` context var passed
by `blueprints/battle.py::get_turn_order` and falls back to `battle.round` for
the initial server-side include from `index.html` (which passes no
`battle_round`). Clients refresh it with the existing debounced
`refreshTurnOrder` (`static/engine.js`), so the badge advances on every
initiative wrap. Tests: `tests/webapp/test_round_indicator.py`.

The current turn's row is a "champion's banner" (`styles.css`
`.turn-order-item.active`): deep crimson brocade gradient, faint gold d20
SVG watermark, gold left trim + token glow ring, warm-white bold label. The
top-of-round pale glow rule is scoped `:not(.active)` so the banner survives
the first initiative slot (the gold border pulse still marks it).

**Minimize (all roles)** — `static/turn_order_minimize.js` (loaded from
`index.html` after `minimap.js`): the header's `#turn-order-minimize` button
collapses `#battle-turn-order` to just its header bar
(`.minimized` → the DM controls bar and `#turn-order` hide, height goes to
auto with a `static` header; `resize: none` while collapsed) so the panel
stops covering the battlefield. The preference persists in localStorage
(`n20.turnOrder.minimized`) and is restored at load; a single delegated
document capture listener survives re-renders and double script loads
(`window.__n20TurnOrderMinBound` guard; the `#turn-order` fragment refresh
never touches the header). Header dragging already ignores button clicks.
Tests: `static/turn_order_minimize.test.js`.

### Measure tool (2D, all users)

`static/measure_tool.js` (loaded from `index.html` next to `minimap.js`;
styles in `static/measure_tool.css`) is a standalone client-only module, no
server round-trips. The **View** section of the main VTT menu (`#menu`)
carries a "Measure" item (`#measure-toggle`, all roles); the module binds to
it and only falls back to a `#map-chrome-left` dock button on pages without
that item. The panel docks in `#map-chrome-left` and offers **Line / Sphere
/ Cone / Cube** plus a 5–60 ft size. Click a
square/token/object to set the start (clicks skip modifier keys so POV/focus
still work), click again to finish; hover gives a live preview, Esc clears.
Input is grabbed with **capture-phase** document listeners (the engine's
`.tiles-container` handlers stop propagation, so a bubbled delegate never
fires); while the tool is on the click is consumed, so no action popover or
move drag starts. Measure mode is **exclusive**: `mousedown`/`mouseover`
inside the tile grid are also stopped at the capture phase, existing hover
"Move here" chips are stripped on activation, and the engine itself no-ops
`renderMoveQuickAction`, the `.move-quick-action` click handler and the tile
`mouseover` hover-preview while `body.measure-mode` is set (belt and
braces, in case the ruler listeners ever fail to load). The mode is visually loud while on: a gold
`#measure-mode-banner` chip (drops under the turn bar in combat via
`body.measure-in-combat`), a dashed gold viewport frame
(`body.measure-mode::after`), hidden hover chips
(`body.measure-mode .move-quick-action-layer`), a crosshair cursor over
tiles, and the active menu item. `measure_tool.js` logs
`[measure_tool] capture-phase build loaded` at init — **if the console
never shows that line, the browser is running a stale cached copy of the
script**. Asset freshness chain: static files carry a 24 h max-age
(`N20_STATIC_MAX_AGE`), every `asset_url()` gets a `?v=` token (per-file
manifest version / mtime), and `app.py` sets `TEMPLATES_AUTO_RELOAD` so a
rebuilt bundle shows up in rendered pages without a server restart — a
cached template pinned to old `?v=` URLs is what previously made JS fixes
appear to "do nothing". The panel also shows a live gold status line
("Start (3,4) — now click the END point") so a registered click is visible
even when the overlay canvas itself fails; the rAF draw loop is
exception-guarded and logs `[measure_tool] draw failed` once.
**Gotcha (`utilsApi()`):** `utils.js` declares `const Utils = {...}` at top
level — a global *lexical* binding, not a `window` property (`window.Utils`
is `undefined` in the browser). Anything that reads `window.Utils`/
`root.Utils` silently sees nothing; `measure_tool.js` resolves the bare
`Utils` identifier first via `utilsApi()`. Reading only `window.Utils` made
`gridOrigin()` return null and the whole overlay stay invisible while
clicks/status lines worked.)
Measuring works click-then-click **and** press-drag-release (mousedown sets
the start, the rAF loop previews live, mouseup finishes; the synthetic click
is swallowed). Every shape renders live during the whole process: a ghost
footprint (sphere/cone/cube aimed along the pointer direction) follows the
cursor before any anchor, and once anchored the ruler paints the line /
circle / cone / square continuously while you move. Realtime numeric
readouts accompany each frame: line → **length in ft** (+ squares and
compass direction); sphere → **radius and diameter**; cone → **length and
mouth width** (+ facing); cube → **side in ft** (n×n squares + facing). The
readouts appear as a multi-line canvas chip at the shape anchor, a
cursor-following primary number, and a `.measure-live` line in the panel.
Entity/object anchors are read from the DOM (`.entity[data-token-squares]`,
`.object-container`) so multi-square tokens measure footprint-to-footprint.
Everything draws on a dedicated fixed `#measure-canvas`
(`Utils._getMovementGridOrigin` coordinate math, redrawn every rAF while
active, so pan/zoom and tile refreshes cost nothing to hook into). The grid
math deliberately mirrors `natural20/map.py` (`Map.distance` Chebyshev,
`squares_in_radius`, `squares_in_cone` with the atan(0.5) half-apex,
`squares_in_adjacent_cube` cardinal snap); tests pin it in
`static/measure_tool.test.js`. The 3D sibling is
`client-3d/src/scene/measure.js` — same live previews (incl. the pre-anchor
ghost footprint) and the same multi-line readouts projected as a HUD chip
(`.measure-chip` uses `white-space: pre-line`); see [VTT_3D.md](VTT_3D.md) →
Controls.

### POV token ring

Each user's current point-of-view entity gets a discreet gold ring on its
map token: `templates/map.html` adds `.is-pov` server-side when
`tile.id == pov_entity.entity_uid` (every render — initial and `/update` —
is POV-scoped, so the ring survives tile refreshes and never leaks between
users); `styles.css` draws the band (`.entity.is-pov img.npc` box-shadow).
The 3D client mirrors it with a gold floor band
(`MapScene.setPovEntity`, see [VTT_3D.md](VTT_3D.md) → Controls).

State changed outside `commit_and_update` (legendary actions and end-of-turn
effects in `end_turn()`, regeneration and death saves in `start_turn()`) must
bump the `/update` render epoch, or clients get cached tiles with tokens in
their old squares. `push_end_of_turn_animations` and `emit_current_turn_state`
do this. `push_end_of_turn_animations` emits only the `move` event. Don't add
a `refresh_map` after it: that refresh runs outside the client's event queue,
and its sprite cleanup cuts the walk animation short. The client refreshes the
tiles itself once the animation finishes.

An `AsyncReactionHandler` (Shield, opportunity attack, ...) pauses the loop.
`end_turn_state` records where: `True` when it was raised while the turn was
ending (e.g. a legendary attack at the end of someone else's turn), `False`
mid-turn (and for `/action`). After `/reaction` commits the choice,
`schedule_after_reaction` → `resume_after_reaction()` either lets the active
combatant finish its turn (mid-turn; never replays `start_turn`/`reset_turn`)
or goes straight to `next_turn()` (end of turn), checking `battle_ends()`
first so a reaction-window knockout can still end the fight. Tests:
`tests/webapp/test_reaction_resume.py`.

### Reaction prompt queue (multiple simultaneous prompts)

Several reactions can come due at once — two defenders' opportunity attacks
on one move, a Counterspell queued behind an attack, a Mantle of Inspiration
step window under a pending prompt. The engine still parks **one** prompt in
`GameManagement.waiting_for_reaction`: answering one replays the interrupted
action, which re-raises the next pending `AsyncReactionHandler`. `POST
/reaction`'s replay path (`blueprints/battle.py::handle_reaction`) keeps the
**first** re-raised prompt and emits a fresh `{'type': 'reaction'}` socket
message; when the replay opens no new window it emits `dismiss_reaction` so
viewers drop the unanswerable modal. `GameManagement._await_reaction` uses
the same keep-first rule.

On the client, `static/engine.js::ReactionQueue` is the single owner of the
`#reaction-modal`. Every trigger — socket `reaction` / `dismiss_reaction` /
`reaction_step_window` / `reaction_step_end`, the answer POSTs (form submit,
step-move, step skip), a 409 from `/end_turn`, and page load — funnels
through one serialized `ReactionQueue.refresh()`:

1. `GET /reaction` (the async prompt the game loop waits on);
2. else `GET /reaction_step` (a passive step window; a failed/missing route
   counts as "no step" so the modal still closes);
3. else close the modal and sweep any stale `.modal-backdrop` /
   body `.modal-open` (`sweepReactionBackdrop`).

While prompts remain the modal **stays open and its content is swapped in
place** — it is never hide-then-shown between prompts, because re-showing a
Bootstrap modal mid-hide leaves an orphan backdrop over the map with no
dialog (the "answered one reaction, lightbox stays, next prompt needs a page
refresh" bug). A `show()` attempted during an in-flight `hide()` transition
is deferred, and concurrent triggers coalesce into one fetch chain
(`_running` / `_rerun`) so racing socket events and the answer POST cannot
double-drive the modal. `ReactionQueue.close()` is the no-fetch close used
while the step-move flow owns the map; its POST refreshes the queue again.
Tests: `static/engine.test.js` (ReactionQueue suite) and
`tests/webapp/test_reaction_endpoint.py` (chained prompt + dismiss
broadcast).

Reaction prompt transport details:

- `GET /reaction` renders `reaction_template_for(handler.reaction_type)` —
  `reactions/<type>.html` with a `reactions/generic.html` fallback
  (`helpers/template_globals.py`). Current partials: `counterspell.html`,
  `ready_trigger.html` (Ready trigger release — reads `handler.trigger_event`
  for the description, the firing event and the action spec; a prepared
  `kind: move` adds a **Pick a destination** button) and `reaction_step.html`
  (reaction step windows).
- `POST /reaction` accepts `reaction=no-reaction` (pass),
  `reaction=step-move` (reaction step window: the drawn path becomes a
  `reaction_move`-flagged `MoveAction` via `_reaction_step_move`), or an
  action uid from `valid_actions_str`. Any held/prepared move may carry a
  `path` form field (JSON `[[x, y], ...]`) that re-anchors
  `handler.action.move_path` — that is how the ready-trigger destination
  picker and the step-move flow deliver the drawn route.
- **Reaction step windows** (Mantle of Inspiration and friends,
  `natural20/utils/reaction_steps.py`): `GET /reaction_step` renders the
  passive prompt for every combatant holding an open window that was never
  asked about (silent while an async `reaction_step` offer owns the UI);
  `POST /reaction_step/skip` closes a window early without spending the
  reaction. `MoveAction` carries `reaction_move` (init/to_dict/from_dict/
  clone): a fresh full-speed budget paid with the reaction, opportunity
  attacks skipped, and the open window closes when it fires. The `/action`
  route auto-converts an out-of-turn move by a windowed creature into the
  reaction step, and MCP `actions.move` takes the same `altitude_ft`/path
  flow.
- `engine.js`: `ReactionQueue._pump` fetches `/reaction` then
  `/reaction_step`; socket cases `reaction_step_window` / `reaction_step_end`
  (emitted by `helpers/effects.py::_on_reaction_step_window` /
  `_on_reaction_step_end`, registered in `register_effect_listeners`) toast
  the grant and refresh the queue; `.reaction-step-move` starts the move flow
  (`beginReactionStepMove`) and `.ready-trigger-move` opens the destination
  picker for a held move.
- Ready trigger release (`battle.py::Battle._dispatch_readied_actions`)
  attaches `handler.trigger_event` (trigger source, firing event, description,
  action spec) before raising the handler, so `ready_trigger.html` can render
  the full context. See `docs/REACTIONS.md` → "Ready action flow".

### Who may end a turn (`/end_turn`)

`POST /end_turn` ends **whatever turn is current**, so it is authorized twice:

- `blueprints/battle.py::_may_end_turn_for` requires the session user to be a
  DM (`'dm' in user_role()`) or a controller of the current turn
  (`template_globals.controller_of`, the same helper `turn.jinja` uses to draw
  the button, and `_action_tabs.html` gates the action-bar button with the
  `can_end_turn` context flag computed in `helpers/action_bar.py`). Anyone else
  gets 403 "It is <name>'s turn."
- `GameManagement.try_begin_turn_transition()` / `end_turn_transition()` claim
  a single turn-ending slot around `end_turn()` → `next_turn()` →
  `schedule_continue_game_loop()`. A repeat click (double-click, retried POST,
  a second tab) gets 409 "That turn is already ending." instead of skipping the
  next combatant as well. The claim also fails while a game-loop task is
  running, unless `_game_loop_task_appears_stale()` says that task is wedged.
- `/next_turn` (force-advance, DM turn-order panel) is DM-only.

The clients match: `static/engine.js::requestEndTurn` and
`client-3d/src/main.js::requestEndTurn` keep one request in flight, disable the
button, and re-render the turn UI from `GET /turn` / a map refresh. Tests:
`tests/webapp/test_end_turn_authorization.py`.

Every rejection answers `{"status": "error", "message": ...}` **and** logs via
`blueprints/battle.py::_end_turn_blocked` (reason + `waiting_for_reaction` /
`legendary_phase` / `dm_turn_hold` / `loop_running` / `transition_in_flight`),
so a stuck campaign is diagnosable instead of a bare "POST /end_turn 409".
The client (`requestEndTurn` → `reportEndTurnBlocked`, both top-level in
`engine.js`) toasts the message and, on 409, re-fetches `GET /reaction` so a
reaction modal this client missed (page reload mid-window, tile rebuild)
reopens — a parked reaction window is the usual reason a turn can never be
ended, since `_game_loop_task_appears_stale()` deliberately never declares a
loop stale while `waiting_for_reaction` is set. Watch the `ajaxPost` onError
contract: it hands the handler the parsed JSON **body** first and the raw
jqXHR third (`(body, textStatus, jqXHR)`), not a jqXHR first.

## Hybrid controller (`hybrid` kind): build sites

The `llm` and `hybrid` combat controllers are built in exactly five places,
all via `webapp.ai_config.build_llm_combat_controller(game_session, handler,
entity, kind)`: `/battle` (`blueprints/battle.py`), the PvP autofill start and
`/update_controller` in `app.py`, `/update_controller` in
`blueprints/dm.py`, MCP `dm.set_controller`, and
`GameControllerRegistry._build_controller_by_kind` (campaign / per-NPC
defaults). `hybrid` (`HybridStrategistController`, engine-side) additionally
resolves a generative **strategist** provider via
`ai_config.strategist_llm_provider_for` (per-NPC `strategist_provider`
profile → `combat.strategist_provider` → DM provider; never a JEV provider)
that writes step-by-step turn plans for the JEV executor; plans are logged
DM-only (`strategist_plan` event). Controller kind values are validated
against `ai_config.CONTROLLER_KINDS` (`ai`, `llm`, `hybrid`, `manual`); the
VTT turn-order select and the AI Settings panel take the list from
`GET /ai/config` (`controller_kinds`). Restore rebinding (both providers) is
installed by `ai_config.install_combat_provider_resolver`. Details:
[JEV_NPC_BATTLE_AI.md](JEV_NPC_BATTLE_AI.md) → "Hybrid LLM strategist + JEV
executor". Tests: `tests/test_hybrid_strategist_controller.py`.

Each hybrid build site also stamps the planner scope from `.ai.yaml`
`combat.strategist` (`ai_config.strategist_mode_for` + `stamp_strategist_mode`,
agent-bundle `strategist:` first): `auto` (default, plans only as far as the
creature's Intelligence allows), `always` or `off`. The AI Settings panel
exposes it ("Hybrid planner scope" globally, per sidekick and per NPC row, and
"Planner scope" inside an agent bundle), validated by the `strategist_mode`
kind in `ai_config._coerce`. Tests: `tests/webapp/test_ai_config.py`
("combat.strategist" section).

**Named agent bundles (`agent:<name>`)**: the `/battle` start, both
`/update_controller` routes and MCP `dm.set_controller` also accept
`agent:<name>` specs (named bundles from the `.ai.yaml` `agents:` registry:
controller kind + provider profiles + standing directives) and validate them
with `ai_config.is_controller_spec`. `/start` sites and
`GameControllerRegistry._build_controller_by_kind` route every spec through
`ai_config.build_combat_controller_for_spec`, which dispatches manual/ai/llm/
hybrid and `build_combat_controller_from_agent`; `stamp_agent_identity_for_entity`
attaches the bundle (`agent_name`/`agent_persona` + profile names) so plain
kinds configured with `combat.agent` still carry their directives. The
Command Console "Default NPC controller" select (`/update_npc_default_controller`)
lists agents too (`ai_agent_options()` template global feeds all three
selects: `battle.html`, `add.html`, `index.html`). Unknown agent specs are a
400 from the routes and a `tool_error` from MCP; a bundle whose own
`controller:` is `manual` builds a DM `WebController`. Details:
[AI_CONFIG.md](AI_CONFIG.md) → "Named agent bundles". Tests:
`tests/webapp/test_ai_config.py` (agents section).

## Battle pacing: DM ends AI turns

Optional pause so the DM can narrate before combat moves on. When enabled, an
AI/LLM/JEV combatant (anything not a `WebController`) acts as usual, but its
turn is *held* instead of ended. The hold does not depend on a DM being
online: a human DM is assumed, and the turn waits until a DM logs in and ends
it.

- Setting: `GameManagement.dm_ends_ai_turns()`. The runtime toggle in
  `session_state['battle_pacing']['dm_ends_ai_turns']` (saved with the game)
  overrides the campaign default in `game.yml`:

  ```yaml
  battle_pacing:
    dm_ends_ai_turns: true
  ```

- Hold: `_run_turns` and the mid-turn branch of `resume_after_reaction` call
  `_hold_for_dm(battle, entity)` after `ai_loop()`. It sets
  `GameManagement.dm_turn_hold` (entity UID, not persisted) and returns before
  `_finish_turn`. While held, `game_loop()` and `resume_after_reaction()` are
  no-ops, so nothing replays the turn. Dead/unconscious combatants are not held.
- Release: `release_dm_turn_hold()` runs `_finish_turn` and `_run_turns` in a
  background task (waits for the game-loop task slot). Triggers: `/end_turn` or
  `/next_turn` from a DM (players get 409), MCP `actions.end_turn` and
  `dm.battle_admin` `next_turn`, and turning the toggle off. A DM
  disconnecting does not release it. Battle end and save load clear the hold.
- Routes: DM-only `GET/POST /battle_pacing` accepts `dm_ends_ai_turns` and/or
  `ai_turn_delay` and returns
  `{dm_ends_ai_turns, dm_connected, held_uid, game_loop_running,
  waiting_for_reaction, ai_turn_delay}` — the loop diagnostics are
  combat-freeze diagnostics (see "Stalled combat game loop"). MCP:
  `dm.battle_admin` `op=pacing` (optional `enabled`, `ai_turn_delay`).

## Battle pacing: delay between AI turns

Consecutive AI turns can chain in well under a second (deterministic AI), so
their `move`/`turn` socket bursts outrun the browser's animation queue.
`GameManagement._pause_after_ai_turn` sleeps `socketio.sleep(delay)` after
each AI (non-`WebController`) turn in `_run_turns` — including
incapacitated-skip turns — so each turn's animation batch plays before the
next turn's events land.

- Setting precedence: `session_state['battle_pacing']['ai_turn_delay']`
  (runtime toggle, saved with the game; `set_ai_turn_delay`) → `game.yml` →
  `battle_pacing.ai_turn_delay` → constructor `ai_turn_delay=` →
  `GameManagement.DEFAULT_AI_TURN_DELAY_SECONDS` (0.6). `0` disables.
- The pause is skipped when the delay is 0, when the battle has already
  ended, and when no browser is connected (`username_to_sid` all empty) —
  headless runs, tests and server-only automation never wait. It is not
  applied after manual turns or DM-held turns.
- UI: the DM pacing bar has an "AI turn delay" number input
  (`.dm-pacing-delay`, POSTs `{ai_turn_delay}` to `/battle_pacing`).
- Tests: `tests/webapp/test_dm_turn_hold.py` (AI-turn delay block).
- SocketIO `message` types: `dm_turn_hold` (`{id, label}`),
  `dm_turn_hold_end` (`{id}`), `battle_pacing` (state); the client refreshes the
  turn order panel.
- UI: `battle.html` renders a DM-only pacing bar (checkbox
  `.dm-pacing-toggle`, and during a hold a banner with `.end-held-turn`);
  players see "Waiting for the DM to end this turn…". The existing **Next Turn** button also
  ends a held turn.
- Tests: `tests/webapp/test_dm_turn_hold.py`.

## Stalled combat game loop and reaction windows

Combat turns advance in a single `GameManagement` background task guarded by
`_game_loop_task_running` (token-owned; see `_begin_game_loop_task` /
`_end_game_loop_task`). Symptom of a wedged task: End Turn returns 200, the
turn index in `/turn_order` moves, but no AI acts and no socket events arrive.

- **Diagnose:** `GET /battle_pacing` (or MCP `dm.battle_admin op=pacing`)
  reports `game_loop_running`, `waiting_for_reaction`, `held_uid`.
  `game_loop_running: true` with no reaction and no held turn means the task
  is wedged.
- **Self-heal:** `schedule_game_loop` revives a stalled task via
  `_game_loop_task_appears_stale()` after `GAME_LOOP_STALE_SECONDS` (300 s —
  longer than any single 180 s-capped LLM decision) when no legitimate
  waiting state exists; it logs at ERROR level and takes the slot with a new
  token, so the old task's `finally` cannot clear the new owner's flag.
  Skipped schedules log at WARNING (they used to be DEBUG and invisible).
- **Pending reactions:** `POST /end_turn` answers **409**
  (`Waiting for a reaction.`) while `waiting_for_reaction` is set, so a second
  End Turn click can no longer advance initiative under an open reaction
  window and orphan its generator. The client (`reportEndTurnBlocked` in
  `engine.js`) toasts the reason and re-fetches `GET /reaction` to render the
  window if the socket event was missed.
- **`GET /reaction`** returns an **empty 200 body** when nothing is pending
  (resolved race / duplicate event / late page load) instead of crashing on
  `waiting_for_reaction_input()[1]`; the client hides the modal on empty
  content. A 500 here used to leave the reaction UI unrendered while combat
  waited forever for an input nobody was shown — the usual "End Turn did
  nothing" freeze.
- Tests: `tests/webapp/test_game_loop_async.py` (stale revive, token
  ownership, waiting states) and `tests/webapp/test_reaction_endpoint.py`.

## Legendary action phase (manual legendary creatures)

When a legendary creature uses the manual (`WebController`) controller, the
end of every other creature's turn opens a *legendary action phase* instead
of advancing initiative (AI/LLM controllers still auto-pick in the engine).

- Engine: `Battle.eval_legendary_action` resets the queue; the controller's
  `legendary_action_listener` calls `Battle.queue_legendary_phase(entity)`.
  `Battle.begin_legendary_phase()` / `end_legendary_phase()` /
  `legendary_phase_entity()` / `in_legendary_phase(entity)` manage
  `battle.legendary_phase` (a UID, serialized with the battle). While the
  phase is open, `NPC.available_actions` returns only legendary attacks plus a
  legendary `MoveAction`, and `Entity.available_movement` returns full speed
  when a `type: move` option is affordable (so `/path` budgets work).
- Server: `GameManagement.begin_legendary_phase(battle)` is called after
  `end_turn()` in `game_loop`, `/end_turn` and `/next_turn`; when it returns
  True the caller stops before `next_turn()`. `commit_and_update` converts the
  creature's action with `prepare_legendary_phase_action` (rejecting anything
  that isn't a legendary option), commits it, flushes animations, then calls
  `advance_legendary_phase` (next queued creature, else `next_turn()` +
  `schedule_continue_game_loop()`). `/end_turn` during a phase ("End
  Legendary Action") also advances; only the creature's controller or the DM
  may end it. Attack builders in `blueprints/battle.py` flag
  `action.legendary_action` so target validation uses the legendary pool.
  The `/path` and cost-map caches include the phase in their keys.
- SocketIO `message` types: `legendary_phase` (`{id, label, remaining}`) and
  `legendary_phase_end` (`{id}`); the client refreshes the turn panel and
  initiative list and closes a stale action bar for that creature.
- UI: `turn.jinja` (gold banner, `LA` pool indicator, **End Legendary Action**
  button reusing `#player-end-turn`), `_action_tabs.html` (phase banner and
  `action-end-legendary` end button), `_action_button.html` (`L<cost>` badge),
  `battle.html` (`legendary-phase` row class). `action_bar.py` hides spells and
  items during the phase.
- Tests: `tests/test_legendary_actions.py::TestManualLegendaryPhase`,
  `n20-webapp/tests/webapp/test_legendary_phase.py`.

## Action bar presentation

The 2D and 3D clients share the `/actions` and `/actions/batch` fragments.
Standard actions and usable items show their names below their icons, matching
the labelled spell cards; missing action, item and spell icons fall back to
text. The action bar uses a compact responsive grid, and the Kill/Knock toggle
occupies a normal grid cell instead of a dedicated row. Rows wrap to the
available width while retaining the existing table cells and descriptors used
by pinning, hotkeys and action submission. The collapsed bar scrolls when
content exceeds its height; the 2D expand control offers more room. Keyboard
focus is highlighted on bar controls.

### Multi-occupant tiles use entity tabs

When a clicked tile holds several entities (creatures and/or objects), the
centered action bar (`engine.js::renderCenteredActionBarSections`) shows **one
entity's action grid at a time** instead of laying the per-entity grids
side-by-side. With two or more actionable occupants the stack gets
`.is-tabbed` (only `.center-action-entry.is-active` is visible) and
`buildCenterActionEntityTabs` renders a `.center-action-entity-tabs` strip
above it: one pill per occupant, each carrying a small round **token/profile
thumb** — the tile's own token `<img>` when present, otherwise the portrait
dock's `img.portrait-image` for that uid (`pushOccupant` collects `thumb` on
tile click) — plus the entity label. Clicking a tab (or **Alt+Left /
Alt+Right**, `cycleCenterActionEntityTab`) calls the existing
`activateCenterActionEntry`, so hotkeys, customization and the active-entry
state keep working per entity; `syncCenterActionEntityTabs` mirrors the active
state onto the tabs (`is-active` / `aria-selected`). Styles live in
`styles.css` under `.center-action-entity-tab*`. Single-occupant tiles keep
the previous untabbed layout. Tests:
`n20-webapp/webapp/static/engine.test.js::multi-occupant action bar entity tabs`.

Customize mode turns the grid into a drag-and-drop loadout surface. Users can
reorder actions within a category and pin frequently used actions to Common;
the arrangement is saved in the selected character's profile under
`action_bar`, so it survives logout, restart and a different browser. A
browser-local copy remains as a compatibility fallback for older preferences.
The existing action-bar configuration in campaign/character properties still
controls the default categories and tab order.

The shared presentation lives in `webapp/templates/_action_button.html`,
`_usable_item_buttons.html`, `_spell_tab.html` and `webapp/static/styles.css`.
Category selection, character configuration and action availability are
unchanged. Tests: `n20-webapp/tests/webapp/test_action_bar.py` and
`tests/test_action_bar.py`.

## Concentration panel (action bar)

When `/actions` renders an entity that is concentrating, the fragment carries a
dedicated dock on the **right of the action bar** showing the active
concentration and a **Dismiss** button (replaces the old tiny Common-tab icon).

- Context: `helpers/action_bar.py::_concentration_info(entity)` reads
  `entity.current_concentration()` and produces `{label, id}` (nicest of the
  effect's `properties.label` / `spell_name` / `name` / `id`, snake-case
  prettified); exposed as the `concentration` template key.
- Markup: `_action_tabs.html` wraps the tabs in `.action-bar-tabs-main` and
  appends `<aside class="concentration-panel">` when `concentration` is set.
  The Dismiss button is a plain `.action-button` with
  `data-action-type="DropConcentrationAction"` and
  `data-action-opts='{"action_type": "drop_concentration"}'`, so **both**
  clients bind it with their existing delegated handlers (2D `engine.js`,
  3D `client-3d/src/main.js`) — no JS changes, and it even supports action-bar
  hotkey binding. The entity uid resolves through `.closest('.center-action-entry')`.
- POST `/action`: generic build → validate → commit path.
  `natural20/actions/drop_concentration_action.py` — `can()` now checks
  `entity.concentration is not None` (it used to gate on `action_surge_count`,
  a Second Wind copy-paste bug), and `apply()` dismisses the concentrated
  effect, which also removes its map object (e.g. the Darkness sphere).
- Tests: `n20-webapp/tests/webapp/test_concentration_panel_route.py`,
  `tests/test_darkness_spell.py::test_drop_concentration_action_dismisses_darkness`.

## Attacking unseen squares (blind attacks)

`blueprints/battle.py` lets attack target mode aim at a square instead of a creature (5e unseen targets; engine side in `docs/UNSEEN_TARGETS.md`).

- `_blind_attack_target_square(...)` decides when a hover or click is a blind attack: no creature the attacker can see is there, and there is no targetable object. The decision never depends on what is actually in the square.
- `/target` returns `_blind_attack_preview(...)`. It has `blind_attack`, `sensed`, `adv_info: [[], ['unseen_target']]` and `blind_hint`, or the `validation.unseen.*` reason the square can't be attacked (out of range, wall, no path).
- `/action`: a coordinate target becomes `AttackAction.target_square`. The `select_target` step returns `unseen_squares` (squares the attacker hears) and `blind_attacks` (whether the campaign allows blind attacks).
- `engine.js`:
  - `highlightUnseenTargetSquares` outlines the sensed squares while in target mode.
  - The validation cache keeps `blind_attack` / `sensed` / `blind_hint`.
  - `confirmBlindAttackGuess` asks before attacking a square where the player neither sees nor hears anything.
- `map.html` renders `tile.unseen_presence` as `.unseen-presence-marker` (heard: pulsing; last known: faded).
- Tests: `n20-webapp/tests/webapp/test_unseen_target_attack_route.py`, `tests/test_unseen_targets.py`.

## Grapple indicators (who is grappling whom)

The 2D VTT shows grapples three ways: a chain drawn between the grappler and the
grappled creature, a chain badge on each token, and the tile hover hint.

- Engine: `natural20/web/grapple_info.py` builds the summary from
  `entity.grapples` (creatures grappling this one) and `entity.grappling_targets()`
  (creatures it grapples), adding `escape_dc` from
  `attributes['grapple_escape_dcs']` when a fixed escape DC applies.
  `grapple_tile_attributes(entity)` adds `grappled`, `grappled_by`, `grappling`
  (`[{id, name, escape_dc?}]`) and `grapple_tooltip` to token tiles. Both
  `JsonRenderer` and `stack_renderer._apply_overlay_entity_to_tile` call it.
  `map_state.entities_from_tiles` forwards the IDs (`grappled_by`, `grappling`)
  and `grapple_tooltip` to the 3D client.
- Hover hint: `terrain_tooltip._thing_descriptions` lists
  "Grappled by X (escape DC N)" or "Grappling Y" instead of a bare "Grappled".
- Templates: `map.html` and `map_overlay_tiles.html` put `data-token-squares`
  plus JSON `data-grappled-by` / `data-grappling` on `.entity`, add an
  `is-grappled` class, and include `_grapple_token_badge.html` (badge with a
  native `title` tooltip).
- Client: `static/grapple_links.js` (`window.GrappleLinks`) reads those
  attributes and draws an SVG chain layer (`#grapple-links-layer`, z-index
  1115, above tokens and below quick-interact buttons) inside
  `.tiles-container`. Each chain also gets a midpoint badge whose `title` reads
  "X is grappling Y (escape DC N)". The layer uses layout offsets, not bounding
  rects, so it stays correct under map zoom. A `MutationObserver` on
  `.tiles-container` redraws it after both full and optimized `/update`
  refreshes; a position/pair signature skips no-op redraws. A chain is drawn
  only when both tokens are rendered (fog of war hides the other end).
- Tests: `tests/test_grapple_info.py`, `webapp/static/grapple_links.test.js`.

## Minimap (floating panel)

The 2D VTT has a draggable, hideable minimap (`static/minimap.js`,
`window.Minimap`; styles in `static/minimap.css`; included from `index.html`
next to `notebook.js`). It renders the current map in a small canvas: the
background image (when present), blocked/wall squares, doors, difficult
terrain, colored entity dots, an unexplored fog-of-war hatch, a lighter veil
over explored-but-not-currently-visible squares, and a rectangle showing the
main viewport.

- **Toggle:** the **View** section of the main VTT menu (`#menu`) carries a
  "Minimap" item (`#minimap-toggle`, all roles); `ensureToggleButton()`
  binds to it (`is-active` while open) and only falls back to a
  `#map-chrome-left` dock button on pages without that item. Visibility
  persists per user via localStorage.
- **Data source:** a DOM scan of `#main-map-area .tiles-container .tile` —
  `data-coords-x/y`, `data-blocked`, `data-door`, `data-difficult`, the
  `.fog-of-war` child (visibility) and `.entity` (`data-id`, `data-team`,
  `data-npc`, `data-relation`). The client only ever sees what its POV is
  allowed to see, so the minimap can't leak hidden entities or unexplored
  layout.
- **Engine support:** `JsonRenderer` always emits a `team` tile attribute
  (the battle group via `_team_group_for`, independent of the campaign
  `team_border_tints` web extension) plus `pov_relation` — `'self'`/`'ally'`/
  `'enemy'` computed against the viewer's POV entity by
  `_pov_relation_for(...)` (battle `allies`/`opposing` first, then
  campaign `groups:` enemies / shared-team checks, then an NPC-vs-PC
  fallback; `None` for POV-less viewers like the DM). `map.html` puts
  `data-team`, `data-npc` and `data-relation` on `.entity`.
- **Dot colors:** POV = white with gold ring, ally = green, enemy = red,
  from `data-relation` first (so opposing PvP PCs are red even outside
  battle), then team comparison, then the NPC heuristic. With no POV (DM
  view) entities are colored per team from a fixed palette, so opposing
  groups never both read as ally-green.
- **Click to navigate:** a minimap click maps the stretched canvas rect
  directly into grid cells (`clientPx * cols / rect.width`), pathfinds with
  `GET /path` (`from` = POV tile, `to` = clicked square) and commits the
  same `{id, action: 'MoveAction', opts: {}, path}` POST to `/action` that
  the keyboard move flow uses (through engine.js `ajaxPost` for the busy
  badge + duplicate guards). Alt/Shift/right-click — or a viewer without a
  POV entity (e.g. DM) — only centers the main viewport via
  `centerViewportOnTile`. Clicks into unexplored squares are refused.
- **Fog persistence:** explored squares (currently in line of sight at any
  refresh) are stored per map in localStorage
  (`n20.minimap.explored.<map>`); panel position/size/visibility persist
  under `n20.minimap.ui.v1`.
- **Refresh:** a debounced `MutationObserver` on `#main-map-area` rebuilds
  the grid after tile refreshes; a `.image-container` style observer + a
  1.5 s interval redraw the viewport rectangle under pan/zoom. Everything
  pauses while the panel is hidden.
- **Toggle:** the "Minimap" button injected into `#map-chrome-left`
  (fallback: fixed bottom-left), the header ✕ hides it.
- Tests: `n20-webapp/webapp/static/minimap.test.js` (grid scan, fog/explored,
  relation/team dot classification, click → `/path` + MoveAction, panel
  toggling) and `tests/test_pov_relation.py` (engine-side relation rules,
  including opposing PvP PCs).

## New campaign at startup (`--new`)

`./start_web.sh --new <dir-or-slug>` creates a bootable campaign skeleton
before the app starts, if `<dir>` has no `index.json` / `game.yml` yet. An
existing campaign is left untouched and simply booted. A bare slug lands in
`$N20_CAMPAIGNS_DIR` (`user_levels/`). An argument containing `/` is a path
relative to the current directory.

The shell calls `python -m natural20.campaign_scaffold --if-missing <path>`
(`natural20/campaign_scaffold.py`; `scaffold_campaign()` is the reusable API).
It writes:

- `index.json`: title, `tile_size`, map size, `login_background`, empty `soundtracks` and `default_controllers`, and the DM login `dm` / `admin`.
- `game.yml`: `ruleset: 5e-2014` (`--ruleset 5e-2024` when calling the module directly), `starting_map`, `maps`, `player_profiles`, and default groups.
- `maps/start.yml`: an empty 20x15 floor.
- `assets/title.png`: a placeholder login background.
- Empty `characters/`, `npcs/`, `items/` and `assets/maps/` folders.

Items, spells, classes, races and NPCs come from `templates/` until the
campaign overrides them. Combine the flag with `--edit` to start authoring
right away.

`load_campaign_config` treats `login_background`, `soundtracks` and
`default_controllers` as optional in `index.json`; `title`, `tile_size`,
`map` and `logins` are required.

## Replacing a running server (`--kill-existing`)

A second `./start_web.sh` while a natural_20 server still holds the port used
to die with Flask's bare `Address already in use`. The launcher
(`n20-webapp/start_web.sh`, inherited by the root `start_web.sh`) now checks
the port (`$PORT` / `FLASK_RUN_PORT`, default 5001) **before** exec'ing the
app:

- It lists the PIDs listening on the port (`lsof` → `fuser` → `ss`, first
  available) and classifies each from `/proc/<pid>/cmdline`: a process whose
  command line contains `webapp.app`, `webapp/app.py`, `app:app`, `gunicorn`
  or `start_web.sh` is treated as another natural_20 server.
- **natural_20 occupant** → prints its pid and asks
  `Kill it and start this server here? [Y/n]`. Yes: `SIGTERM`, up to 5 s
  grace, then `SIGKILL`, and booting continues once the port is free.
  No (`n`) or a still-occupied port after killing → exit 1.
  Non-interactive (no TTY, e.g. CI or piped stdin) exits 1 with a hint
  instead of hanging on the prompt.
- **Foreign occupant** (anything else, including the plain-`sleep` case) is
  reported with its command line and never killed; exit 1.

Skip the prompt with `--kill-existing` (position-independent flag) or
`N20_KILL_EXISTING=1` — handy in scripts/tmux workflows:

```bash
./start_web.sh --kill-existing ../user_levels/dnd_pvp   # replace the old server
N20_KILL_EXISTING=1 ./start_web.sh wild_sheep_chase
```

Note: a server kept alive by a supervisor (tmux respawn loop, systemd) will
grab the port again immediately after the kill; stop it there instead.

## Reset saves at startup (`--reset`)

Booting the webapp with `--reset` (or `N20_RESET_SAVES=1`) wipes the
persisted save state so the campaign starts fresh from its YAML templates:

```bash
./start_web.sh wild_sheep_chase --reset     # flag before or after campaign
./start_web.sh --edit --reset death_house   # composes with --edit
```

- **Shell**: `n20-webapp/start_web.sh` scans all arguments for `--edit` /
  `--reset` (position-independent); the first non-flag argument is the
  campaign. It exports `N20_RESET_SAVES=1` (and `N20_EDIT_MODE=1` for
  `--edit`). The root `start_web.sh` passes arguments through unchanged.
- **App**: `webapp/app.py` resolves the flag via `_reset_saves_requested()`
  (env `N20_RESET_SAVES` or `--reset` in `sys.argv`), passes
  `reset_saves=` into `GameManagement(...)`, and reports it in the
  `[Boot] ... reset_saves=%s` log line.
- **Engine**: `GameManagement.__init__` (`webapp/utils.py`) accepts
  `reset_saves=False`. When set, it runs `_wipe_save_state()` *after* the
  save dir is finalized but *before* the sqlite DBs are opened and before the
  autosave autoload block, so `campaign_logs.sqlite` / `notebook.sqlite`
  start empty and no stale save is loaded. `_wipe_save_state()` deletes under
  `SAVE_DIR/<game>/`: `save_*.yml[.gz]`, `last_save.txt`,
  `*.log.json` / `*.read_notes.json`, both sqlite files, and the
  `notebook_files/` directory (unrelated files are preserved), then resets
  `save_states` / `current_save_index`. NPC memory files
  (`<campaign>/npc_memories/*.json`) are cleared via the existing
  `_clear_npc_memory_files()` right after the memory store is created. All
  wipe work is exception-guarded — a failure logs and never blocks boot.
  This is distinct from the in-game `POST /admin/campaign/reset`
  (`reset_to_fresh_campaign`), which reloads a fresh `Session` at runtime
  without deleting the sqlite DBs.
- **Tests**: `n20-webapp/tests/webapp/test_reset_saves.py` (wipe scope,
  preservation of unrelated files, empty/missing dir no-ops, NPC memory
  clear, flag resolution from env and argv).

## Sidekick auto-follow toggle (portrait dock)

Players who control an in-party sidekick (assigned owners, or the DM) can
toggle its auto-follow directly from the lower-left portrait dock: hovering a
sidekick portrait reveals a road-icon button in the existing
`.portrait-quick-actions` hover overlay. The button glows green (`.is-on`)
while auto-follow is active.

- **Context**: `pov_utils.sidekick_follow_state()` maps
  `entity_uid → {auto_follow, can_control}` for in-party sidekicks and is
  included as `sidekick_follow` in `build_portrait_render_context()` (both
  the full index render and `GET /refresh-portraits`), so the dock always
  shows server-rendered state.
- **Endpoint**: `POST /party/sidekick_follow` (`blueprints/navigation.py`,
  endpoint `navigation.party_sidekick_follow`) accepts
  `{entity_uid, enabled?}` — when `enabled` is omitted it toggles (inverts)
  the current state. Only the DM or a listed owner may call it (403
  otherwise; 404 for unknown entities; 400 for non-sidekicks). It delegates
  to `sidekick_control.set_auto_follow_and_control`, which updates the record,
  realigns `mode='follow'` tasks, and emits `party_membership` +
  `refresh_map` — every client then re-renders the dock via
  `Utils.refreshPortraits()` (same loop as party join/leave).
- **Client**: the click handler in `webapp/static/engine.js` posts via
  `ajaxPost(..., isJSON=true)`, applies the returned state to the button
  locally (`applySidekickFollowState`), and triggers the portrait refresh.
  Styles: `.portrait-quick-action-sidekick-follow` in `webapp/static/styles.css`.
- **Tests**: `n20-webapp/tests/webapp/test_sidekick_follow.py` (endpoint
  auth/permission/toggle paths) and the `sidekick_follow_state` /
  `build_portrait_render_context` cases in
  `n20-webapp/tests/webapp/test_pov_utils.py`.

## Render cache epoch invariant (refresh_map pushes)

`/update` (blueprints/navigation.py) caches the fully rendered map HTML per
user keyed on the GameManagement **render epoch**
(`bump_render_epoch()` / `render_epoch_for_user()` in `webapp/utils.py`,
cache `_UPDATE_RESPONSE_CACHE`). Any server push of
`{'type': 'refresh_map'}` must advance the epoch **first**, or clients keep
polling a stale snapshot — the reported symptom was "dropping a second NPC
makes the first one vanish".

Enforced in two layers:

- Explicit `get_current_game().bump_render_epoch()` immediately before every
  `refresh_map` emit in `blueprints/dm.py` / `app.py` legacy routes, and in
  `MCPContext.emit_refresh()` (`mcp/context.py`).
- A global safety net in `app.py`: `_install_refresh_map_epoch_guard()` wraps
  `socketio.emit` and bumps the epoch for any `refresh_map` message emitted
  anywhere else in the codebase.

Test doubles that stand in for GameManagement must therefore provide
`bump_render_epoch` (see `FakeGame` in
`tests/webapp/test_entity_delete_undo.py`). Regression coverage:
`tests/webapp/test_pc_placement_drag.py`.

## PC tray drag-and-drop placement (runtime mode)

The party tray (`/available_pcs`, DM spawner panel PCs tab) lists every
campaign character sheet, but only *placed* PCs are registered entities.
Dragging one onto the VTT posts `/move_entity`; when the uid has no token on
any map the route now **spawns** it from the sheet
(`ensure_character_entity_loaded` / `find_character_sheet` +
`PlayerCharacter.load` + `place_entity_instance`, group `'a'`) instead of
404-ing; unknown uids return 400 with a hint. A second drag of the same uid
is a plain move. Covered by `tests/webapp/test_pc_placement_drag.py`.

## Campaign spawner library (add / delete / unique / duplicate)

The combined Spawner panel (NPCs | PCs | Objects tabs) edits the **campaign
YAML**, not just the runtime map:

- **PCs tab** — "+ New" opens `/character_builder` in a new browser tab.
- **Objects tab** — "+ New" creates an entry in
  `<campaign>/items/objects.yml`; per-object ✕ (only when
  `campaign_defined`) deletes the campaign entry, or writes a
  `key: null` **tombstone** for bundled template objects. Tombstones are
  stripped by `natural20/yaml_loader._drop_tombstones` for merged item
  catalogues (`TEMPLATE_MERGE_RESOURCES`).
- **NPCs tab** — "+ New" creates `<campaign>/npcs/<slug>.yml` (optionally
  based on an existing type; the copy is flattened through the effective
  inherit-resolved sheet). Per-row buttons: **★ unique** toggles the type's
  authored `entity_uid` (see below), **⧉ duplicate** spawns a second
  independent copy of a unique NPC at an auto-chosen free square, **✕
  delete** (only when `campaign_owned`) removes the campaign sheet — bundled
  (templates / imports / expansion) types and types with placed tokens are
  refused; deleting a campaign override re-reveals the bundled base.

Backend: `POST /dm/library` (`blueprints/dm.py`) with
`op=create_npc|delete_npc|set_unique_npc|create_object|delete_object`,
implemented in `blueprints/helpers/campaign_library.py` and mirrored by the
MCP tool `dm.library` (same ops) plus `duplicate` on `dm.spawn_npc`.
`/available_npcs` carries `campaign_owned` + `unique`/`entity_uid`/`on_map`;
`/available_objects` carries `campaign_defined` — these flags drive which
buttons the UI shows. Every mutation calls
`campaign_library.invalidate_spawner_caches()` (drops
`app._available_npcs_cache` / `app._available_objects_cache` and reloads the
session object catalogue).

Unique semantics come from the engine
(`natural20/npc.py::authored_unique_entity_uid`): an NPC sheet with a
non-UUID authored `entity_uid` is one-instance-per-map-set —
`natural20/map_set.py::spawn_or_move_npc` moves the existing token instead
of adding another. `set_unique_npc` rewrites the *campaign* copy of the
effective sheet (adding/removing `entity_uid` + `unique: true`), so bundled
sheets are never edited.

Duplicate semantics: `spawn_or_move_npc(..., duplicate=True)` always creates
a fresh instance; if the type carries an authored uid,
`map_set._anonymize_npc_instance` re-keys the copy to a spawn UUID
(`_first_placeable_spot` picks the square when x/y are omitted).

Tests: `n20-webapp/tests/webapp/test_campaign_spawner_library.py` (routes +
flags + tombstone + duplicate) and `tests/test_campaign_library_engine.py`
(engine duplicate + tombstone loader).

## Player instructions (System One step-by-step)

Human players can type a free-text intent ("open the door and walk in") and have the JEV/"System One" decision model carry it out **one legal action at a time**. No generative-LLM fallback: the Instruct button and endpoints exist only while a decision provider (anything exposing `decide_action`) is live for the entity.

- Engine core: `natural20/utils/instruction_follow.py` — `InstructionPlanner` reuses the `JevActionPlanner` leaf menu (plus out-of-combat move leaves in `_move_leaves`) and returns one built action per `select_step()`, or a loop-control sentinel: `InstructionStop` (nothing fits / done), `InstructionEndTurn` (offered only when the instruction text mentions ending the turn), `InstructionReady` (out-of-turn intent in combat). `parse_player_instruction()` answers the Ready trigger/action questions with two flat Choice calls enumerated from the entity's sheet.
- Webapp: `webapp/blueprints/helpers/instruction_follow.py` (ownership + turn gating + commit) and battle blueprint routes `POST /instruction` (start), `POST /instruction/step` (advance one step), `POST /instruction/stop`. Responses: `{status: step|done|end_turn|error, step{label}, reason}`. `end_turn` reuses the normal `/end_turn` path.
- Run state lives in `session_state['active_instructions'][entity_uid]` (instruction text, done-step labels, step count; budget `DEFAULT_INSTRUCTION_BUDGET = 8`), so MCP callers share it; the Flask session keeps only the entity pointer.
- Availability: `instruction_available(entity, battle)` (action-bar flag `instruction_available`, rendered as a pill in the action bar's **tab row** in `_action_tabs.html`, next to Common/All/Spells so it stays visible on every tab and is never clipped by the collapsed bar) resolves the provider via `ai_config.combat_llm_provider_for` and gates with `provider_can_follow_instructions`.
- Turn gating: own turn / legendary phase in combat, any time out of combat, refused while a reaction or bardic-inspiration prompt is open; out-of-turn intent becomes a Ready action through the `ready` sentinel.
- Ready (Hold) parsing also prefers System One: `webapp/ready_action_handler.parse_ready_action_request` tries `parse_player_instruction` first (two Choice calls, options enumerated from the entity's actual weapons/spells/items), then the generative LLM, then the heuristic parser; `_validate_5e_legality` still applies.
- MCP mirror: `actions.instruction` (op=start|step|stop).
- Frontend: `openInstructionModal` in `engine.js` (textarea, Run, live step list, Stop) driven by `.action-instruction` clicks; auto-continues `/instruction/step` while status is `step`.
- The Instruct button lives in the normal action bar, so anything that breaks bar access (a 403 from `/actions` when the clicked token has no controller entry for the player) also removes it — see "Character selection ownership (sheet-stem uids)".
- Tests: `tests/test_instruction_follow.py` (engine), `n20-webapp/tests/webapp/test_instruction_follow.py` (ready parsing + route wiring).

## Character selection ownership (sheet-stem uids)

`/actions` and `/actions/batch` render a PC's action bar only for the DM or for users listed in that **entity uid**'s controllers entry (`helpers/action_bar.resolve_actions_for_id` → `entity_owners`). A selectable entry in `index.json` is keyed by *display name* (`crysania`), but a PC loaded straight from its sheet keeps the **sheet stem** as `entity_uid` (`characters/high_elf_mage.yml` → `high_elf_mage`). If selection and entity uid drift apart, the played token ends up with no controllers entry and its whole bar (attacks, spells, Instruct) silently disappears with `403 Forbidden` — typically after a server restart clears in-memory controllers.

`helpers/pvp.ensure_character_entity_loaded` therefore **adopts** an already-loaded entity whose uid equals the sheet stem instead of spawning a duplicate token at a `player_spawn_point` (NPC/sidekick sheets are never adopted). `auth._materialize_login_pick` then claims the controller under the **entity's real uid** as well as the selection name, and refuses the pick ("Character is already taken") when another player already controls that entity.

DM repair for an already-orphaned token: `POST /admin/users` `{"op":"assign_character","username":...,"character_uid":<entity uid>,"spawn":false}` (also MCP `dm.user_admin`), and `POST /delete_entity` for any duplicate tokens (undoable via Ctrl+Z).

Tests: `n20-webapp/tests/webapp/test_character_materialization.py` (adoption, no-duplicate, npc exclusion, uid claim + second-player refusal).

## PvP factions in the initiative panel

Battle hostility is the per-entity **battle group** (`Battle.allies` /
`Battle.opposing` over `battle.entities[e]['group']`, hostile pairs from
`game.yml` `groups:` via `build_opposing_groups`). PvP campaigns author
factions there (dnd_pvp: a/b/c/d, mutual enemies) and place PCs on them
with map `player:` `group:` entries, which `Map.add` stores as
`entity.group`. The group dropdowns must therefore be campaign-driven:
the template global `helpers/template_globals.campaign_group_options()`
lists the campaign's groups (fallback a/b/c; `flavor_labels=True` adds
the classic Allies/Enemies/Neutral suffixes for the entity info card),
and `templates/add.html` (pre-battle panel), `templates/battle.html`
(in-battle dropdown) and `templates/info.html.jinja` loop over it while
pre-selecting the entity's authored group. `/add` and `/battle` also
default a missing group to `entity.group` instead of PC→a / NPC→b.
A hard-coded Group A default (or a dropdown that cannot name faction
"d") registers opposing PCs under one battle group, so hostile spells
fail with "The target must be an enemy" between real opponents. Tests:
`n20-webapp/tests/webapp/test_pvp_group_assignment.py`.

## Scripted battles (`battle_script:` maps) — edit-mode gating

Full DSL reference: [BATTLE_SCRIPTS.md](BATTLE_SCRIPTS.md). Webapp glue lives
in `webapp/scripted_battles.py` (not a blueprint; used by the socketio
connect hook, `GameManagement.end_current_battle` and MCP).

Wiring points:

- `blueprints/socketio_handlers.py::_arm_battle_scripts_once` — first
  SocketIO `connect` auto-arms the first pending `trigger: on_map_load`
  script, but only when `scripted_battles.battle_scripts_auto_arm_allowed()`
  is true: **false while the app started with `--edit` (`EDIT_MODE` config)
  or the connecting session has campaign edit mode on**. While suppressed the
  one-shot `_battle_scripts_armed` flag stays unset, so the script can still
  arm later.
- `blueprints/edit.py::edit_session_mode` — `POST /edit/session`
  `enabled=false` calls `arm_battle_scripts(...)`: leaving authoring mode
  starts any pending scripted battle.
- `blueprints/dm.py::battle_script` — `GET/POST /dm/battle_script`
  (`op=list|run|reset`) behind the DM Console → **Battle Scripts** tab
  (`static/battle_scripts.js`). Manual runs are allowed **even in edit
  mode**; `reset` also clears the `_battle_scripts_armed` one-shot flag.
  Mirrored by MCP `dm.battle_script`.
- `utils.py::GameManagement.end_current_battle` — runs the script's
  `on_battle_end` steps via `finish_scripted_battle`.

Tests: `n20-webapp/tests/webapp/test_scripted_battles.py` (arming, once
bookkeeping, on_battle_end steps, edit-mode suppression + later arming).

## Character sheet header backgrounds

`templates/info.html.jinja` paints a mood background behind the character sheet
header. The URL is now resolved **server-side** in
`blueprints/helpers/npc_stat_block.py::render_info_page` via
`blueprints/helpers/asset_utils.py::sheet_background_url`, which picks the
first file that actually exists (the page's `data-sheet-background` attribute
carries the result), probing in order:

- `static/assets/class_race_backgrounds/<class>_<race>.webp` (e.g. `fighter_dwarf.webp`)
- `static/assets/class_backgrounds/<class>.webp`
- `static/assets/race_backgrounds/<race>.webp`

Keys come from `class_and_level()[0][0]` / `race()` (spaces → `_`,
non `[a-z0-9_]` stripped). Because existence is checked on the server, the
browser never requests a missing image (the old client-side probe chain 404'd
for every sheet without a combo backdrop). The JS keeps a legacy probe
fallback only when the attribute is absent. URLs must use the `/assets/...`
prefix: this app mounts static at `/` (`Flask(static_url_path='/')`), so a
`/static/...` URL 404s.

Generate missing backdrops with `python scripts/generate_character_backgrounds.py
--race <name> --class <name> --combo <class>:<race>` (writes 1024x576 PNG +
WebP pairs; per-race/visual hints live in `_RACE_BACKGROUND_HINTS` /
`_CLASS_BACKGROUND_HINTS` in `natural20/image_gen/prompts.py`). The character
builder lists the same folders through
`GET /character_builder/{class,race,combo}_backgrounds`
(`blueprints/character.py`).

- `AGENTS.md` — agent orientation, MCP catalogue, battle/spell conventions
- `docs/PLAYER_INSTRUCTIONS.md` — System One step-by-step player instructions + System One Ready parsing
- `docs/CONVERSATION_RAG.md` — NPC `/talk` RAG pipeline
- `plans/app_refactor_plan.md` — original refactor plan (completed)
- `plans/pr_status.md` — PR-by-PR extraction log
