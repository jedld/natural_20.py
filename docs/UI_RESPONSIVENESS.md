# UI responsiveness against slow server calls

Goal: buttons react **instantly**, never double-submit, and any server-side
work (state update, AI/combat loop, LLM decision) is visibly "in progress"
instead of looking frozen.

## The two sources of "busy"

| Source | Who knows it | Signal |
|---|---|---|
| This client's own POST is still in flight | `ajaxPost` / `Utils.ajaxPost` | local in-flight counter |
| The server's game loop is running (AI turns, LLM decisions, scripted battles) — other clients' actions, chained AI turns, `ai_turn_delay` pauses | server only | `server_busy` socket broadcast |

While the game loop holds `game_state_lock`, mutation POSTs queue behind it;
without a signal the VTT looks dead between a click and the resulting socket
updates.

## Server → client: `server_busy`

`GameManagement` (`n20-webapp/webapp/utils.py`) emits

```json
{ "type": "server_busy", "message": { "busy": true|false, "reason": "game_loop" } }
```

whenever the **game-loop task slot** is claimed (`_begin_game_loop_task`) or
actually released (`_end_game_loop_task`, only when the owning token ends it —
a superseded task stays silent). One pair of messages per loop run. Tests:
`n20-webapp/tests/webapp/test_server_busy_emit.py`.

The existing `battle_pacing_state()` (`/battle_pacing` GET, diagnostics)
already exposes `game_loop_running` for on-demand checks; the broadcast is the
push twin of it.

## Client: `N20Busy` (engine.js)

A single global badge (`#n20-busy-indicator`, styled in `styles.css`) shown
when `local > 0 || serverBusy`:

- `beginLocal()/endLocal()` — driven automatically by **every** `ajaxPost`
  and `Utils.ajaxPost`; callers do nothing.
- `setServerBusy(busy, label)` — driven by the EventQueue `server_busy` case
  ("Combat is resolving…").
- Show is **delayed 250 ms** so fast requests never flicker the badge; the
  label updates live once visible.

`turn.jinja` also spins a small icon on "Waiting for &lt;creature&gt;" and the
legendary-action line so AI turns read as activity, not a stall.

## Double-press protection

Layered so each mistake class has a matching guard:

1. **`ajaxPost` duplicate-POST guards** (engine.js):
   - `MoveAction`: pre-existing per-entity fingerprint guard (in-flight +
     900 ms repeat window).
   - All other `/action` POSTs (`__n20ActionPostGuard`): fingerprint =
     `id + action + opts + target + path`; the same identity is dropped while
     in flight and for 600 ms after completion. Distinct actions (different
     target/spell/opts) are unaffected.
   - `ajaxPost` now returns `true` when dispatched, `false` when suppressed
     (all guards included), so callers can roll back visual state.
2. **Action bar lock**: clicking an action button immediately adds
   `.action-pending` to the button and `.action-bar-pending` (dims +
   `pointer-events: none`) to `.actions-container` until the response lands;
   `actionBarPendingCount` ignores further clicks and hotkey activations.
   Errors restore the bar and toast the server's message.
3. **`postWithBusyButton($btn, url, data, onSuccess, isJSON, onError)`**:
   disables the button (+ `.btn-busy` cursor) while pending, restores on
   error. Applied to: `#start-match`, `#start-initiative`, `#end-battle`,
   `#next-turn` (plus an 800 ms click cooldown — the POST only schedules the
   loop), `.remove-turn-order-item`, `#submitTalk` (NPC conversation).
4. **End Turn** keeps its dedicated `requestEndTurn` single-flight (plus the
   server's `try_begin_turn_transition` 409); the DM's `.end-held-turn`
   button now goes through the same `requestEndTurn` path.
5. **Reaction modal** (`POST /reaction`, reaction-step skip/move prompts):
   in-flight flag + all modal buttons disabled while pending; failures toast
   and drop a stale modal (the window may have resolved elsewhere).
6. **DM Delete / Ctrl+Z**: `dmEntityMutationInFlight` serializes
   `/delete_entity` and `/undo_delete_entity` so the client undo stack cannot
   desync from racing callbacks (`DmDeleteUndo.inFlight()` for tests).
7. Error surfacing: guarded routes pass an `onError` → `reportPostFailure`
   toast (the server's `message`/`error` body), so a rejected click explains
   itself instead of silently re-enabling.

## Shared POST helpers

- `ajaxPost` (engine.js) — VTT choke-point: guards + busy counting + error
  body forwarding to `onError`.
- `Utils.ajaxPost(url, data, onSuccess, onError, isJSON)` (utils.js) —
  companion for console/admin pages (this also fixed two call sites,
  bardic inspiration and `#reload-map`, that referenced the previously
  nonexistent function). Drives the same busy badge when present.

## Render and pathfinding performance

POV switching (`GET /update?pov=true`) and move-hover (`GET /path`) were the
slowest server calls in play (measured on `dnd_pvp` map `start`, 40x30, 12
entities: render 519 ms, hover A* 270–420 ms per call). Profiling pointed at
engine hot paths, fixed generically in `natural20/`:

- **`Entity.has_effect` fast path** (`natural20/entity.py`): called from
  `Map.passable` (every A* neighbor test) and the per-tile LOS/size chain.
  It used to call `equipped_items()`, rebuilding a 40-key display dict
  (`_to_item`) per equipped item per call. It now scans the raw equipped item
  definitions via `session.load_thing` + `is_attuned` directly (same
  semantics: effects only count while attuned/magic-active).
- **`StaticLightBuilder.light_at` memo** (`natural20/utils/static_light_builder.py`):
  one raycast per in-reach emitter per square. Per-`(x, y)` results are now
  memoized across renders; the memo is dropped by `invalidate_dynamic_cache()`
  (map place/remove/move/load, light spells). Fireplaces are "live" emitters
  that can be lit without a map mutation, so their current radii join the
  memo key (`_live_emitter_signature`).
- **`JsonRenderer.render` per-render memos** (`natural20/web/json_renderer.py`):
  alongside the existing `Map.opaque`/`light_at`/`cover_at` patches, the
  renderer now also memoizes `Map.entity_squares` and
  `Map._sight_height_above_surface` per render (entity geometry cannot change
  mid-render) and restores all patched methods in `finally`.
- **Client refresh coalescing** (`engine.js`): `refreshTurn` and
  `refreshTurnOrder` debounce bursts of socket `turn`/`initiative` events
  (POV switch + action response + socket burst) into one `GET /turn` /
  `GET /turn_order` per 120 ms window.
- **POV switch feedback** (`engine.js::switchPOV` + `#pov-switch-indicator`
  in `index.html`): a HAR of a POV switch showed the server leg at ~300 ms
  but the perceived freeze is ~1 s — the rest is the client-side full tile
  DOM rebuild in `Utils.refreshTileSet`. So the switch now gives immediate,
  staged feedback: the clicked portrait gets a `.pov-pending` spinner ring
  synchronously on click; after a 150 ms flicker window `body.pov-switching`
  shows an "Updating view…" chip over the map center and dims `#tiles-area`
  slightly; the global badge reads "Updating view…". Everything is
  reference-counted (`povSwitchStart`/`povSwitchDone`) and clears in the
  `refreshTileSet` completion callback (also on the `ajaxPost` error path and
  via a 15 s watchdog), so rapid portrait clicks coalesce into one indicator.
- **End Turn blocked feedback** (`engine.js::requestEndTurn`/
  `reportEndTurnBlocked`, now top-level; `blueprints/battle.py::_end_turn_blocked`):
  a DM clicking End Turn on a stuck battle got silent 409s. Each rejection
  now carries its reason, is logged with the full block state, and a 409 also
  re-fetches `GET /reaction` to reopen a reaction modal the client missed —
  an orphaned reaction window is why turns get permanently un-endable. The
  original bug: the error handler read the ajaxPost **body** as if it were a
  jqXHR (`.responseJSON`/`.status` undefined), so neither toast nor modal
  re-offer fired. Tests: `engine.test.js` (toast + `/reaction` re-fetch on
  409, no re-fetch on 403, in-flight dedupe), `test_end_turn_authorization.py`
  (`TestEndTurnBlockedReasons`).
- **`/path` response cache** (`blueprints/navigation.py`): `_PATH_RESPONSE_CACHE`
  keyed by (map, entity, from, to, movement state) repeats identical hover
  requests cheaply.

Measured after the fixes (same bench, `/tmp/opencode/bench_pov.py` style):
POV render ~330–365 ms (was ~1765 ms unpatched / 519 ms in the field log),
`/path` A* ~70 ms (was ~263 ms). Set `N20_DEBUG_TIMING=1` to log per-step
`/path` timings (`[timing] path:…`) and watch `[perf] slow GET /update`
metrics (`json_render_ms`, `render_cache`).

Regression tests: `tests/test_render_perf_caches.py` (has_effect equipment
riders, light memo invalidation incl. live fireplace, renderer method
restore), plus the pre-existing `tests/test_dynamic_light_cache.py`.

## Tests

- `n20-webapp/webapp/static/engine.test.js` — duplicate `/action` guard
  (in-flight, post-completion window, non-`/action`, move regression),
  `N20Busy` counting, `postWithBusyButton`, DM delete/undo single-flight.
- `n20-webapp/webapp/static/utils.test.js` — `Utils.ajaxPost` POST shapes +
  JSON error forwarding.
- `n20-webapp/tests/webapp/test_server_busy_emit.py` — begin/end/revive
  broadcast pairing and quiet superseded ends.

## Follow-ups (not yet done)

- DM Console (`info.html.jinja`) and `manage_saves/manage_users` pages use
  raw `fetch()` with status-text only; migrate their mutation handlers to
  `Utils.ajaxPost` (+ `onError` toast) to inherit busy + error surfacing.
- `/3d` client (`client-3d/`) has its own engine; mirror the busy badge there.
- Consider a per-user server-side idempotency key for `/action` if clients
  behind flaky networks retry POSTs at the transport layer.
