# Reaction windows (human and AI)

Citable reference for how reactions are offered, ordered and resolved. This is
engine behavior (`natural20/`): the webapp and the gym environments share it
exactly — the webapp is only the prompt transport. Written up in response to
[issue #11](https://github.com/jedld/natural_20.py/issues/11) so mirror
engines can match semantics.

## One contract, per-feature candidate builders

There is **no single reaction registry**. Each feature calls its own hook at
its trigger site, and all hooks funnel into one controller method:

- **Opportunity attacks** are the only reactions with a dedicated listener:
  `controller.opportunity_attack_listener(battle, session, entity, map, event)`
  (built from `entity.available_actions(..., opportunity_attack=True)`, one
  clone per legal target, `as_reaction=True`).
- **Everything else** goes through
  `controller.select_reaction(entity, battle, map, valid_actions, event)`,
  where the controller either returns the chosen action or `None` (AI:
  `GenericController`, gym), or returns a *generator* that yields the offer
  and receives the answer through `.send(action_or_None)` (human:
  `WebController`; the engine wraps it as `AsyncReactionHandler` and the game
  loop parks in `waiting_for_reaction`).

Each caller builds its own `valid_actions` and a typed `event` dict
(`event['type']` identifies the window). Current windows:

| Window | Trigger site |
|---|---|
| Opportunity attack | `utils/movement.retrieve_opportunity_attacks` → `actions/move_action.MoveAction.check_opportunity_attacks` |
| Counterspell | `utils/counterspell.run_counterspell_window` |
| Shield (near-miss offer) | `spell/shield_spell.py` from `after_attack_roll` |
| Defensive Cast | `spell/defensive_cast_spell.py` |
| Silvery Barbs | `spell/silvery_barbs_spell.py` |
| Weapon-hit spells / smites | `spell/extensions/weapon_hit_spell.py`, `spell/extensions/post_hit_smite.py` |
| Wrath of the Storm | `actions/wrath_of_the_storm_action.py` |
| Weapon mastery pushes | `weapon_mastery.py` |
| Luck points (2024) | `utils/luck_points.py` |
| Hit reactions / giant ancestry | `utils/giant_ancestry.py`, entity `hit_reactions` |
| Mounted rider options | `utils/mounted_combat.py` |
| Reaction step windows | `utils/reaction_steps.py` (`REACTION_STEP_TYPE` event) |
| Ready trigger release | `battle.py::Battle._dispatch_readied_actions` (event type: ready_trigger) |
| Attack-option riders | `actions/attack_option_action.py` |
| Uncanny Dodge | `utils/attack_util.offer_uncanny_dodge` (event `type: uncanny_dodge`) |
| Reaction casts triggered by being hit (Hellish Rebuke, Absorb Elements, …) | `utils/reaction_casts.hit_reaction_window` |

Automatic (never prompted, even for humans): the **Riposte** maneuver —
`utils/attack_util` resolves it by itself when every RAW condition holds
(near-miss melee within 5 ft, superiority dice, reaction available).

Not currently implemented in this engine: the **Protection** fighting style
and **Cutting Words**. A mirror engine that models them should route them
through the same `select_reaction` contract.

Not `select_reaction`: **Bardic Inspiration** (`prompt_bardic_inspiration`)
and **legendary actions** (queue a legendary phase instead of a prompt).

## Ready action flow

The Ready (Hold) action is a two-phase reaction window: on its turn the
creature spends its action to **declare** a trigger and a prepared action,
then **releases** that action with its reaction when the trigger fires. The
state lives in `battle.readied_actions` (a dict keyed by entity uid, so it is
save/load safe via `ReadyActionState.to_dict`/`from_dict`); the record and
helpers are in `natural20/ready_action.py`, the action itself in
`natural20/actions/ready_action.py`.

### Declare

`ReadyAction.can` needs an unspent action, no Readied action already held (a
creature cannot stack Readies), and a reaction available to pay later.
`ReadyAction.apply` builds a `ReadyActionState` and registers it in
`battle.readied_actions`, consumes the action, and logs
`ready_action_declared`. The webapp parses the player's free-text declaration
("if the goblin steps next to me, I attack with my longsword") into the state's
normalized `trigger` + `action_spec` pair with an LLM-assisted parser
(`webapp/ready_action_handler.py`), falling back to a deterministic
rule-based parser when no provider is available.

Readying a **spell** is RAW-accurate: `prepare_held_spell` validates a
`1:action` casting time, pays the slot (and the casted-this-turn tally) up
front, and starts concentration on a `HeldSpellEffect` marker. A broken
concentration expires the state (`ready_action_dissipated`; the slot is
**not** refunded — the spell was already cast at ready time). At release the
built `SpellAction` carries `skip_consume_at_resolve` so the slot is not
charged twice, and releasing drops the held-spell concentration.

### Triggers

`Battle.trigger_event` runs `_dispatch_readied_actions` whenever
`battle.readied_actions` is non-empty. Supported trigger events
(`SUPPORTED_TRIGGER_EVENTS`):

| Event | Fires when |
|---|---|
| `movement` | a creature finishes a move |
| `start_of_turn` | a creature's turn begins |
| `attacked` | the readier is attacked |
| `becomes_visible` | synthesised from a move: the source was hidden at the path's start and is visible now |
| `goes_down` | synthesised from the `unconscious` / `died` events (a creature drops, falls unconscious or dies) |
| `on_command` | an ally utters a recognised command word (fired by the conversation pipeline; `command_phrase` substring match) |
| `object_interaction` | an object is interacted with (door opens/closes/unlocks; `object_action` scoping) |
| `ally_attacks` | an ally makes an attack (`attack_target_uid` scoping; auto-targets the enemy the ally hit) |

Each trigger also carries a `condition` and a `subject_filter`:

- **Conditions:** `always`, `starts_turn` (only fires on a turn start),
  `adjacent_to_self` (the actor ends within 5 ft), `within_range` (uses
  `range_ft`; for a movement trigger the actor must *enter* range — already
  being inside does not count). Unknown conditions fall through to `always`.
- **Subject filters:** `all` / `any` / `self` / `allies` / `enemies`, plus an
  explicit `subject_uids` list. `normalize_trigger` coerces malformed values
  to safe defaults (event defaults to `movement`; the filter defaults to
  `enemies`, or `allies` for the friendly events `goes_down`/`on_command`/
  `ally_attacks`).

### Release

Readiers are dispatched strictly in `battle.entities` registration order, and
the readier's own events never fire it. A readier is only considered when
conscious, not incapacitated, and still holding a reaction; held-spell
concentration is re-verified before the release is offered.

The resolver — the LLM-aware `resolve_fired_ready_action` registered via
`Battle.set_ready_action_resolver` in the webapp, or the deterministic
`default_resolver` — turns the state into a concrete Action (`attack`,
`spell`, `move`, `use_item`) or returns `None`. A `None` expires the state and
logs `ready_action_fizzled` with the recorded reason.

The release is then routed through the readier's controller when it offers
`select_reaction` and is **not** a `GenericController`, or when it sets
`prompt_ready_trigger`:

```python
choice = controller.select_reaction(owner, battle, map, [action], trigger_event)
```

with event `type: 'ready_trigger'` (carrying `trigger_source`,
`trigger_event`, `description`, `action_spec`):

- **Interactive controllers** get the release offered. A human controller
  yields, so the engine raises `AsyncReactionHandler` with
  `handler.trigger_event` attached and the game loop parks. The VTT renders
  `reactions/ready_trigger.html`; the player answers `POST /reaction` with the
  chosen action uid — or `no-reaction`, which ignores this occurrence (no
  reaction spent, the Ready stays active for later). A prepared *move* adds a
  destination picker whose drawn path rides along as the `path` form field.
- **`GenericController`-based controllers** (AI, and the plain `WebController`)
  skip the prompt and commit the resolver's pick directly.

Firing logs `ready_action_fired` and commits the action through the normal
`Battle.action`/`commit` pipeline with `as_reaction=True`; a resolver or
commit failure logs `ready_action_error`.

## Order when several creatures react to one trigger

`MoveAction.check_opportunity_attacks` iterates the mover's **move path step
by step**. `utils/movement.opportunity_attack_list` records each opponent at
the first step where it *loses* contact with a creature it had entered melee
against, so provocation belongs to a specific path step.

- Among opponents provoking at the same step, the order is
  `battle.opponents_of(mover)` order — iteration order of `battle.entities`,
  i.e. **the order combatants were added to the battle**, not initiative and
  not map order.
- Reactions resolve **strictly sequentially**, and each one observes the
  consequences of the previous:
  - a candidate is dropped if its reactor already spent its reaction
    (`has_reaction` gate, re-checked when its turn in the chain comes);
  - if the mover stops being **conscious** mid-chain, the remaining
    opportunity attacks are **skipped** — later reactors are never asked.
- In the webapp the same chain appears as **serial prompts**: the engine
  parks one prompt at a time (`GameManagement.waiting_for_reaction`);
  answering one replays the interrupted action, which re-raises the next
  surviving window (`blueprints/battle.py::handle_reaction` keeps the FIRST
  re-raised prompt and emits a fresh `reaction` socket message; when the
  replay opens no new window it emits `dismiss_reaction`).

## Where an opportunity attack interrupts a move

The attack fires "just before" the mover leaves reach, and interrupts rather
than ends the move:

- The mover is **physically snapped to the provoking square** while the
  attack resolves (cover/LOS/range/final-position math never evaluates
  against a stale square).
- If the mover is knocked unconscious **by this attack**, the move ends and
  the mover stays on that square (not back at its start).
- If the mover was already prone before the attack (crawling), it keeps
  moving afterwards.
- Otherwise the rest of the path continues from the provoking square. While
  a *deferred* (human) prompt is open the mover is snapped back to its
  start square — the board is never left mid-move during a pause, and the
  full path re-runs when the answer resumes the action.
- **Forced movement never provokes** (`Map.forced_move_to`: shove,
  Thunderwave, Repelling Blast, charge pushes).
- Disengage-then-move provokes nobody except reactors with **Sentinel**.
- Also skipped entirely for: `flyby`, the generic `no_opportunity_attacks`
  effect (Zephyr Strike), the mover's own grapplers, and fancy-footwork
  marked reactors.

## Saved games and replays

- A fired reaction is a **normal committed action**: same
  `Battle.execute_action`/`commit` pipeline, battle log entry, animation
  payload, undo-journal transaction, and it pays the reaction from battle
  entity state.
- The *human choice* is **not** recorded as a replayable input. The replay
  model is: saves are full snapshots; the undo journal rewinds world state;
  with deterministic dice (`battle.dice_seed` + per-turn reseed) a rewind
  plus the **same choices** replays identical rolls.
- A pending `AsyncReactionHandler` is a live generator and is **not
  serialized**. Loading a game that was saved with a prompt open restores
  the pre-interruption state (mover snapped back, triggering action not yet
  committed) and the prompt is simply re-asked.

Mirror engines should persist the *resolved* reaction, not the decision
prompt; after a load, re-ask.

## Decline

- Engine-side, declining is **`None`** — the listener / `select_reaction`
  returns no action, and nothing is logged as an action.
- The webapp protocol carries it explicitly anyway: `POST /reaction` with
  `reaction=no-reaction` → `handler.send(None)`.
- Recording an explicit Decline in a client-side input log is compatible
  with the replay model (inputs are re-entered on replay regardless).
- Either way, **re-validate at resolve time**: the reactor must still have
  `has_reaction` and the trigger must still be legal when the answer
  arrives.
