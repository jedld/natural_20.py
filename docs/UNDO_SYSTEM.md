# Takeback / action-reversal system (`natural20.undo`)

An **undo log over the live world state** — not save states. Every
world-changing action records *before* values for exactly the state it
touches; undoing replays those values backwards. Save/load
(`docs/WEBAPP_BLUEPRINTS.md` → save states) is a separate system; the two
never mix (loading a save clears the journal).

Typical uses:

- A player mis-clicks during their turn → **rewind the whole turn** and act
  again (the capstone feature).
- A DM (or a DM agent via MCP) steps back one action, or rolls a battle
  back to a specific point.

## Design

### Journal containers

`natural20/undo.py` provides journal-aware container subclasses
(`JDict`, `JList`, `JSet`). While an undo transaction is open, the **first
mutation** of a journal container inside the transaction snapshots its
contents (first-wins). Restore mutates the container **in place**, so
every external reference stays valid.

- Instrumented engine containers are *journalized at attach time*
  (`journalize()` returns a journal copy; CPython does not allow
  `__class__` reassignment of plain dict/list/set instances).
  `instrument_entity` / `instrument_battle` / `instrument_map` /
  `make_battle_state_journalized` reassign the attributes at the entity /
  battle / map chokepoints.
- Values **assigned through** journal containers are stored as-is (object
  identity is preserved — the "mutate it after storing it" idiom keeps
  working). To still capture mutations made *through* plain nested
  containers, container snapshots are **deep-copied** (bounded depth,
  plain dict/list/set subtrees only; entity references stay references).
- Top-level container *reassignments* must go through
  `undo.replace_contents(container, new_value)` (in-place content swap)
  rather than `obj.container = {...}`, or the journal wrapper is lost.
- Scalars (`hp`-adjacent flags, resources, `concentration`, `inspiration`,
  `flying`/`altitude_ft`, initiative/turn indices, …) are captured with
  `undo.save_attrs(obj, 'attr', …)` at instrumented chokepoints.
  `Entity.flying` / `Entity.altitude_ft` are self-journaling properties.

### Transactions

`undo.transaction(kind=…, token=…, label=…, actor=…, battle=…)` opens a
step. Entry points (chokepoints) already wrap everything:

| Chokepoint | Token / kind |
|---|---|
| `Battle.action` / `Battle.commit` / `Battle.execute_action` | `('action', action.uid)` — resolve + commit stages merge into one undo step |
| Async reaction resume (`/reaction` routes), bardic prompt resume | same token as the triggering action |
| Out-of-battle `GameManagement.commit_and_update` | `('action', action.uid)` |
| `Battle.start` | `('battle', id(battle))`, kind `battle_start` (forced anchor) |
| `Battle.start_turn` / `Entity.reset_turn` | `('turn', id(battle), battle.turn_seq)` — the **rewind anchor** (forced) |
| `Battle.end_turn` / `next_turn` / `_advance_turn_index` | same turn token + `'end'` / `'advance'` suffix |
| ~24 DM mutation routes (`blueprints/dm.py`) | `@as_undo_step('label')` (kind `dm`) |

Nested transactions that close while an outer transaction is open (an
opportunity attack fired inside a move, a counterspell inside a cast) are
**folded into the parent** — causality: undoing the move undoes the
reaction too. Empty transactions are dropped (validation failures never
enter the stack).

### The journal

Process-global singleton `natural20.undo._journal`, configured from
`game.yml`:

```yaml
undo:
  enabled: true     # default true; false disables journaling entirely
  limit: 200        # transactions kept, oldest evicted
```

A new `Session` (campaign boot / `--reset`) reconfigures and **clears**
the journal; loading a save clears it too (the journal refers to the
pre-load objects).

`rewind_to_turn_start(battle)` pops everything above the newest
`turn_boundary` transaction carrying the battle's current
`('turn', id(battle), battle.turn_seq)` token and restores it, so the
combatant is left exactly in its ready-to-act turn-start state
(`start_turn`/`reset_turn` themselves stay applied). If the anchor was
evicted by the limit, it **refuses** (`no_anchor`) instead of rewinding
too far.

## HTTP endpoints (`webapp/blueprints/undo_bp.py`)

| Route | Who | Effect |
|---|---|---|
| `GET /undo/status` | DM | enabled/limit/count/oldest_seq |
| `GET /undo/history` | DM | recent steps (seq, kind, label, actor, round, turn) |
| `POST /undo/turn` | DM **or** a controller of `battle.current_turn()` | rewind everything since the current turn began |
| `POST /undo/last` | DM | undo the newest logical step (action stages merge) |
| `POST /undo/to` | DM | roll back until `seq` is the newest kept step (`seq` stays applied) |

Refusals (409): game loop mid-turn, open reaction window, legendary
action phase, open bardic prompt, battle not started, anchor evicted.
After a successful undo the endpoints bump the render epoch and emit
`initiative` / `turn` / `refresh_map` / `undo_applied` socket messages so
every client re-renders from server truth.

## MCP tool: `dm.undo`

`op=list|last|turn|to` (see the AGENTS.md catalogue). Same busy guards;
DM-privileged like every `dm.*` tool.

## Deterministic dice (undo → redo replays the same rolls)

`game.yml`:

```yaml
dice_seed: 12345    # fixed base (reproducible across boots)
dice_seed: auto     # random base per boot, fixed for the run
dice_seed: false    # engine default: no turn reseeding at all
```

- The webapp (`webapp/app.py`) turns this **on by default** (`auto`) for
  real play unless the campaign opts out.
- With a seed set, `Battle.start` stores it (`dice_seed`, persisted in
  save games) and `Battle.seed_turn_dice()` reseeds the game RNG at every
  `start_turn` with `sha256("n20-dice:{battle_seed}:{round}:{turn_seq}")`
  — stable across processes (no hash-salt dependence).
- After any undo/rewind the endpoints and `dm.undo` call
  `battle.resync_turn_dice()`, so replaying the *same* choices in the
  rewound turn lands on the *same* dice.

The seed is drawn from `os.urandom`, never from the `random` module, so
seeded tests and callers see an unshifted stream when the feature is off.

## Limitations (documented for honesty)

- Side effects already **broadcast or persisted elsewhere** are not
  retracted: socketIO combat narration already shown to other clients,
  conversation logs, NPC memory stores, battle recaps. The VTT world
  state is what reverts; clients re-sync afterwards.
- Mutable state **inside effect/zone objects** is journaled only where it
  lives in an instrumented container or attribute.
- Plain containers that code *reassigns* instead of mutating must go
  through `replace_contents` (existing engine paths were converted).
- `undo: limit` also bounds turn-rewind: once the turn anchor is evicted,
  `/undo/turn` refuses rather than over-rewinding.

## Tests

- Engine: `tests/test_undo_system.py` (journal primitives, per-action
  undo for hp/moves/spells/death/healing/resources/battle membership,
  turn rewind incl. `no_anchor`, journal limit, serialization, turn-dice
  reproducibility, rewind→redo same-damage replay).
- Webapp: `n20-webapp/tests/webapp/test_undo_routes.py` (authorization,
  busy guards, refresh emits, `dm.undo` MCP envelope).
