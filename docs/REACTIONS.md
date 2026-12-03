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
