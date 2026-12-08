# Battle scripts (map/campaign YAML scripting)

Declarative, campaign-authored battle scripts that **auto-start a battle when
a map loads** (initiative already rolled) and drive scripted events around it:
opening messages, recurring environmental hazards (e.g. *1d8 fire to all
creatures at the top of each round*), timed **Wall of Force barriers** around
each party, and closing steps when the battle ends.

Reference campaign: `user_levels/dnd_pvp` (`maps/start.yml` `battle_script:` +
`game.yml` `battle_scripts:`-style groups). Engine package:
`natural20/scripting/`. Webapp glue: `n20-webapp/webapp/scripted_battles.py`.

Nothing campaign-specific lives in the engine — scripts are pure YAML data;
the step vocabulary is generic and extensible.

## Where scripts live

| Level | Key | Meaning |
|---|---|---|
| Map YAML | `battle_script:` (top level) | The script for this map. Either an inline dict, a **string** naming an entry in the campaign library, or a dict with `extends: <library name>` (the map dict's top-level keys override the library entry's). |
| `game.yml` | `battle_scripts:` | Library `{<name>: <script dict>}` for reuse across maps. |

A script dict:

```yaml
battle_script:
  id: pvp_arena            # bookkeeping id (defaults to the map name)
  trigger: on_map_load     # on_map_load | manual   (default on_map_load)
  once: true               # do not re-arm after it has run (default true)
  combat:
    groups: [a, b]         # optional: only these placed faction groups fight
    exclude: []            # entity_uids to leave out of the battle
    controller: ai         # default combat controller kind for non-player entities
  on_battle_start:         # steps run right after Battle.start()
    - message: "The gates grind shut."
    - barrier: {around: groups, duration_rounds: 1}
    - hazard:
        id: arena_burn
        when: top_of_round
        damage: {dice: 1d8, damage_type: fire}
        targets: {kind: all}
  on_battle_end:           # steps run when the scripted battle ends
    - message: "The arena falls silent."
```

## How it runs (webapp)

- On the first SocketIO `connect` after boot (one-shot,
  `blueprints/socketio_handlers.py::_arm_battle_scripts_once`),
  `maybe_start_scripted_battles(game)` walks every loaded map: the first map
  with an un-run `trigger: on_map_load` script has its battle built from the
  **placed entities** — every living non-object entity on the map joins, with
  its authored `group:` — initiative is rolled via `battle.start()`, the
  `on_battle_start` steps run, and the normal game loop is scheduled.
- **Edit mode never auto-starts a battle.** While the campaign is being
  authored — started with `--edit` (`EDIT_MODE` config) or with campaign edit
  mode enabled on the connecting session — the auto-arm is skipped
  (`battle_scripts_auto_arm_allowed()`), and the one-shot flag stays unset.
  The DM can still **run scripts manually** at any time: DM Console →
  **Battle Scripts** tab (`GET/POST /dm/battle_script`,
  `static/battle_scripts.js`) or MCP `dm.battle_script op=run`. Turning edit
  **off** (`POST /edit/session`) auto-arms the pending scripts, so the
  scripted battle starts as soon as the campaign enters play mode.
- **Controllers:** human player characters always keep their WebControllers
  (people act on their turns); NPCs get the script's `combat.controller` kind
  (`ai` | `llm` | `manual`), else the campaign default.
- **Once semantics:** run bookkeeping lives in
  `session.session_state['battle_scripts']` (`{'ran': {id: ...}, 'active':
  {id, map}}`, plain values — save/load safe). `once: true` scripts do not
  re-arm after their battle ends; `dm.battle_script op=reset` clears that
  (and re-arms the one-shot connect hook).
- **Battle end:** `GameManagement.end_current_battle` calls
  `finish_scripted_battle(game, battle)`, which runs the `on_battle_end`
  steps and clears the active-script pointer. `combat_only` zones (hazards
  and barriers, the default) burn out when the battle demotes to environment
  ticking — `demote_battle_zones_to_environment` retires any zone that is
  `expired()` the moment its battle is gone, so barrier tiles leave the map
  immediately instead of waiting for the next environment tick.
- **Map refresh (no browser reload):** zone tile changes are pushed to all
  VTT clients through the generic **`zone_changed`** EventManager seam (see
  below). `start_battle_script` also emits one `refresh_map` after starting
  (covering message steps and entity placement), and `end_current_battle`
  emits one after the battle ends.
- **Slot races:** if a battle appears between the "no battle active" guard
  and battle creation (an `on_map_load` auto-arm racing a forced DM/MCP
  run), `start_battle_script` demotes the displaced battle when claiming
  the slot — its combat-only barriers/hazards burn out instead of leaking
  tiles onto the map (their zones would never expire, since the orphaned
  battle object still references them).

## Map refresh for zone lifecycle (the `zone_changed` seam)

Barrier/hazard tiles appear and vanish on engine ticks — battle start, top-
of-round expiry, battle end — with no player action behind them, and
`/update` caches rendered map HTML keyed on the render epoch. Without a
push, clients keep a stale map until a browser reload. The engine therefore
emits a `zone_changed` event (`{'event': 'zone_changed', 'phase':
'created'|'dismissed', 'zone_id', 'zone_name'}`) through the shared session
`EventManager`:

- `created` — `Battle.register_zone(...)` and
  `natural20.environment_zones.register_environment_zone(...)` when a zone's
  tiles newly appear (pass `notify=False` for re-registrations that do not
  change the map: promotion at battle start, save/load relink, battle-end
  demotion).
- `dismissed` — `PersistentAoEZone.dismiss()` (the single chokepoint for
  tile removal: expiry ticks, dispel, owner death, battle-end burnout).

The webapp listener (`webapp/blueprints/helpers/effects.py`, registered by
`register_effect_listeners`) coalesces bursts of zone events into one
`{'type': 'refresh_map'}` socket push; the `app.py` epoch guard bumps the
render epoch. Tests: `tests/test_zone_change_events.py`,
`n20-webapp/tests/webapp/test_zone_refresh_listener.py`.

- **Manual trigger / DM control:** `trigger: manual` scripts (or forced
  re-runs) go through `run_battle_script(game, map_name=..., sid=...,
  force=True)`, exposed as the DM-only Flask route **`/dm/battle_script`**
  (GET status; POST `op=list|run|reset` with `map`/`id`/`force`) behind the
  DM Console → **Battle Scripts** tab, and as MCP tool
  **`dm.battle_script`** (`op=list|run|reset`). Both work in edit mode.

Engine-only (no webapp): `natural20.scripting.runner.start_scripted_battle`
builds and starts the battle; pass a `controller_for` factory if wanted.

## Step vocabulary

A step is one list item in a phase (`on_battle_start`, `on_battle_end`, a
hazard's `steps`). Both spellings work: `- message: "text"` and
`{type: message, text: "text"}`. Custom campaigns can register new verbs with
`@script_step('verb')` from `natural20.scripting.steps` — keep campaign
flavor in campaign code (see AGENTS.md copyright rules).

| Step | Payload | Effect |
|---|---|---|
| `message` | text | Console/narration line (also reaches the VTT chat). |
| `damage` | `dice` (default `1d8`), `damage_type` (default `fire`), optional `save: {dc, ability}`, `targets:` selector, `name` label | One-shot damage roll to the selected pool, logged with a source. |
| `hazard` | full zone config (below) | Registers a recurring `BattleScriptZone`. Repeating the same `id:` while it is still live is a no-op. |
| `barrier` | barrier spec (below) | Raises force barriers; each enclosed cluster gets one Wall of Force shell. |
| `end_battle` | optional `message` | Sets `battle.script_end_battle`; `battle_ends()` ends the battle after the current turn. |

### Hazards (`BattleScriptZone`, `natural20/scripting/zones.py`)

```yaml
hazard:
  id: arena_burn            # dedup key
  name: "Scorching Arena"   # log label
  when: top_of_round        # top_of_round | start_of_turn | end_of_turn
  damage: {dice: 1d8, damage_type: fire, save: {dc: 12, ability: dex}}
  targets: {kind: all}      # see target selectors
  first_round: 1            # player round the effect starts on
  duration_rounds: null     # null = whole battle
  combat_only: true         # expires when the battle ends
  steps: []                 # extra script steps run on every tick
  squares: [[x, y], ...]    # optional footprint; empty = whole map
```

- `top_of_round` ticks come from the engine hook added to
  `Battle._advance_turn_index` → `Battle._fire_top_of_round()`, which also
  calls `zone.on_round_start(battle)` for every active zone and then
  `trigger_event('top_of_round', ...)` — so plain map `triggers:` with
  `type: top_of_round` work too.
- Per-entity phases (`start_of_turn` / `end_of_turn`) use the existing
  `PersistentAoEZone` hooks; `targets:` filters the ticking entity.

### Barriers (`natural20/scripting/barriers.py`)

Built from the SRD Wall of Force objects (`WallOfForceTile` /
`WallOfForceZone`), ownerless (no concentration) and `combat_only`:

```yaml
barrier:
  around: groups            # groups | entities | center
  groups: [a, b]            # optional filter when around: groups
  entities: [uid, ...]      # when around: entities
  center: [x, y]            # when around: center (needs a point shape)
  shape: ring               # ring | cube | sphere|dome | wall | wall_ns
  padding_ft: 5             # ring: empty floor kept around the members (default 5)
  margin: 2                 # ring: raw square offset, overrides padding_ft
  size_ft: 30               # explicit size for cube/sphere/wall (0 = auto-fit)
  height_ft: 10
  duration_rounds: 1
```

The default `ring` is the hollow rectangle around each cluster's bounding box
kept **5 ft (`padding_ft`, one square) of empty floor clear** so the enclosed
creatures have room around them (set `padding_ft: 0` or an explicit
`margin: 1` for the old directly-adjacent wall). (Passable walls, opaque,
block movement like the spell.)
Creatures caught in a wall segment are force-moved to a free interior square;
a segment whose occupant cannot be displaced is simply left open.

### Target selectors (`natural20/scripting/targets.py`)

```yaml
targets: {kind: all}                        # every living combatant (default)
targets: {kind: groups, groups: [a, b]}
targets: {kind: entities, entities: [uid1, uid2]}
targets: {kind: all, exclude: [uid1]}       # any kind may add exclude
```

### Round semantics

Player-facing round N is `battle.current_round()` (round 1 = before the first
turn completes). A hazard/barrier created during player round 1 with
`duration_rounds: N` expires at the **start of player round N+1**
(`first_round: N` gates the first tick the same way).

## Save/load

- Script bookkeeping (`ran` / `active`) is plain data in
  `session_state['battle_scripts']`.
- Hazards and barriers are `PersistentAoEZone`s registered on the battle and
  serialize via `!persistent_zone`; `Battle.to_dict` gained an
  **`active_zones`** list because hazards have no marker tiles to anchor
  them. `relink_spell_entities`/`relink_persistent_zones` re-anchor zones by
  `map_name` on load. Barrier marker tiles persist through their normal
  `!zone_tile` back-refs.
- `battle.script_end_battle` persists so a pending scripted end survives a
  save.

## Testing hooks

- Engine: `tests/test_battle_script.py` (DSL resolution, barriers, hazards,
  round gating, save/load, end_battle), `tests/test_zone_change_events.py`
  (zone_created/dismissed UI events, battle-end burnout).
- Webapp glue: `n20-webapp/tests/webapp/test_scripted_battles.py`,
  `n20-webapp/tests/webapp/test_zone_refresh_listener.py`.

## dnd_pvp example

`user_levels/dnd_pvp/maps/start.yml` arms the `pvp_arena` script: a message,
a `ring` barrier around each of the four party groups (`duration_rounds: 1`)
and the `arena_burn` hazard (1d8 fire, all combatants, every top of round);
parties fight all-vs-all via `game.yml` `groups:` with authored `group:`
entries on the map's `player:` list. The arena also places four `C` legend
chests at (14,9), (25,9), (14,20) and (25,20) whose contents roll at map load
(one random power-up scroll + one random +4 weapon) — see
`docs/CAMPAIGN_BUILDING.md` → "Random loot (`random_inventory:`)" and
"Power-up scrolls (`PowerUpScrollItem`)".
