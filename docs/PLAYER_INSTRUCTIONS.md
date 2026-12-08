# Player instructions (System One step-by-step)

Lets a human player type a **free-text instruction** for their character —
"open the door and walk into the room", "attack the goblin with your rapier
then back away" — and have the JEV / "System One" decision model carry it
out **one action at a time**, with live progress and a Stop button.

Design rule: this is a *decision-model* feature. There is **no
generative-LLM fallback**. The Instruct button and the endpoints only
exist while a decision provider (any provider exposing
`decide_action(state, options) -> {index, ...}`, e.g. `JevProvider`) is
live for that entity. Without one, nothing renders and the API answers
`503`.

## Engine core — `natural20/utils/instruction_follow.py`

- `InstructionPlanner(JevActionPlanner)` — one instruction step per
  `select_step(battle, available_actions)` call:
  - builds the same flattened leaf-action menu the NPC battle AI uses
    (attacks, spells, items, shove/grapple, interactions, move leaves;
    `_move_leaves` has an out-of-combat branch that offers plain legal
    destinations when there is no battle);
  - **approach leaves** (`_approach_leaves`): the strategic move scan only
    reasons about foes, so instructions like "move to the nearest chest"
    or "go to the door" get dedicated leaves that walk toward interactable
    map objects (any object with `available_interactions`, gated by
    `can_see` / proximity) and toward creatures on the map, addressed as
    `move toward <label> at (x, y) (N ft away)`. They are yielded **first**
    (the per-type `MAX_JEV_OPTIONS` cap would otherwise drop them behind
    the generic destination filler), capped at `MAX_JEV_LEAVES // 8`,
    closest targets first, pathfinding via `PathCompute` in combat;
  - the state block is the normal JEV state block plus
    `The player instructed you (their human): ...`, an
    `already done for this instruction:` history, and a task line that
    says to follow the instruction rather than its own tactics and to
    choose **stop** when nothing fits;
  - the always-present "pass (end turn)" leaf is removed and replaced by
    loop-control sentinels (never committed as actions):
    - `InstructionStop` — always offered (last option); the model can
      refuse or declare the instruction complete at any step;
    - `InstructionEndTurn` — offered **only** when the instruction text
      matches "end/finish/close (the|your|my...) turn";
    - `InstructionReady` — offered in combat while `ReadyAction.can(...)`;
      choosing it turns the whole instruction into a Ready (hold) action.
  - returns `(action_or_sentinel, description)`; the action is fully
    auto-targeted/enriched and can be committed as-is.
- `follow_instruction_step(...)` — one-step convenience entry point.
- `provider_can_follow_instructions(provider)` — availability gate
  (`is_available` + callable `decide_action`).
- `parse_player_instruction(...)` — the System One Ready parser: two flat
  Choice questions ("which trigger event?" over
  `natural20.ready_action.SUPPORTED_TRIGGER_EVENTS`, "which action?" over
  the entity's actual weapons/spells/items) return normalized
  `trigger` / `action_spec` structures. Two Choice calls cost far less
  than prose generation and cannot invent equipment the entity lacks.
- Budgets: `DEFAULT_INSTRUCTION_BUDGET = 8` steps per run,
  `MAX_INSTRUCTION_HISTORY = 12` completed steps echoed into the state.

## Webapp wiring

- Helper: `webapp/blueprints/helpers/instruction_follow.py`
  - `instruction_decision_provider(entity)` — resolves like battle AI
    (`ai_config.combat_llm_provider_for`: per-NPC `.ai.yaml` →
    `combat.llm_provider` → battle provider → DM provider), then gates
    with `provider_can_follow_instructions`.
  - `start_instruction` / `run_instruction_step` / `stop_instruction` —
    ownership (`current_user in entity_owners(entity)` or DM), turn
    gating, commit through `GameManagement.commit_and_update`, sentinel
    handling.
  - Run state: `session_state['active_instructions'][entity_uid]`
    (instruction, done labels, step count) — shared with MCP; the Flask
    session stores only the entity pointer.
- Routes (`blueprints/battle.py`):
  - `POST /instruction` `{id, instruction}` → first step;
  - `POST /instruction/step` `{id?}` → next step;
  - `POST /instruction/stop` `{id?}` → cancel.
  - Responses: `{status: 'step', step{label}, steps, remaining}`,
    `{status: 'done', reason}`, `{status: 'end_turn', ...}` (the route
    then runs the normal end-turn path),
    `{status: 'waiting_for_reaction', reason}` (the step opened an async
    reaction window — see below), or an error with a message.
- Turn gating (mirrors the action bar):
  - out of combat — any time;
  - in combat — only the creature's own turn or its legendary-action
    phase; refused while a reaction / bardic-inspiration prompt is open;
  - out-of-turn intent in combat is expressed via the Ready action
    (the planner's `ready` sentinel, or a normal `ReadyAction` from the
    action bar).
- Action bar: `action_bar.py` adds the `instruction_available` context
  flag (never for map objects, dead or incapacitated creatures);
  `_action_tabs.html` renders an **Instruct** pill in the action bar's tab
  row (beside Common / All / Spells), so it stays visible on every tab and is
  never hidden below a full combat action list in the collapsed bar.
- UI: `openInstructionModal` in `static/engine.js` — textarea + Run, a
  live step list, Stop/Close that POST `/instruction/stop`. Steps
  auto-continue while the status is `step`.
  - **Executing out of the way:** once the run is accepted (first `step`
    response), the modal closes itself and the run *detaches*: the action
    bar is hidden via the `action-bar-suppressed` class on
    `#centerActionBar` (CSS `display:none !important`, so `refreshTurn`
    re-renders cannot bring it back mid-run), the viewport focuses the
    acting entity (`centerOnEntityId`), and each step surfaces as a
    bottom-center toast (`showBottomToast` → `#bottomToaster`, shared
    with the 3D client through `styles.css`). The "Instruction: …" toast
    carries a Stop link. Every step also calls `scheduleRefreshMap()` so
    map state (tokens, tiles, HP) repaints immediately alongside the
    socket `refresh_map` events `commit_and_update` already emits.
    On finish / end_turn / waiting_for_reaction / error the suppression
    is lifted, the final reason (or error) shows as a toast and
    `refreshTurn` runs.
  - 3D mirror: `client-3d/src/ui/instructionPanel.js` (same detached
    flow; `main.js` passes `onStep`/`onStarted` toasts +
    `scene.focusEntity`), and `describeInstructionResponse` normalizes
    the shared response contract.

### Async reaction windows during an instruction step

An instruction attack can open an async reaction window (Sneak Attack /
on-hit class riders via `on_attack_hit`, an opportunity attack from a
move, Counterspell...). `commit_and_update` raises
`natural20.action.AsyncReactionHandler`; `_run_instruction_step` catches
it and parks the prompt exactly like the `/action` route does
(`set_waiting_for_reaction_input` + the socket `reaction` message), so
the VTT reaction modal opens for the player instead of the raw handler
repr surfacing as a 500 "Could not perform the step: …". The
instruction run is cleared (its status becomes `waiting_for_reaction`).

### Error surfacing (no silent stalls)

Every refusal is a JSON body the modal can display, and the modal wires
the same handler to jQuery's error path:

- `ajaxPost(url, data, onSuccess, isJSON, onError)` — the optional
  `onError` receives `jqXHR.responseJSON` (or a synthetic
  `{status:'error', message}` for non-JSON/HTML failures). Without it a
  4xx/5xx only hits `console.error` and any polling loop would freeze.
- The Instruct modal passes its `handle()` as both success and error
  callback for `/instruction` and `/instruction/step`, so a 409
  ("It is not this character's turn…", "Resolve the pending reaction
  first…"), a 503 (no decision model) or a 500 shows its message in the
  status line and re-enables Run instead of sitting at "Starting..."
  forever. (This was the "click Instruct, everything stalls" bug: the
  off-turn 409 was returned correctly but never rendered, while the
  manual character's turn waited for input.)
- `start_instruction` / `run_instruction_step` wrap their whole body in
  try/except so unexpected engine errors also return
  `{status:'error', message}` with a 500 rather than an HTML traceback
  page.

### The real "stuck at Starting..." root cause (`natural20/concurrency.py`)

A movement instruction stalling with **no response at all** (curl hangs,
server CPU idle) was a `run_blocking` deadlock, not a UI problem:

- `JevActionPlanner._decide` runs the JEV HTTP call through
  `natural20.concurrency.run_blocking`.
- `run_blocking` used eventlet's `tpool.execute` whenever eventlet was
  merely *importable*. The dev server runs Socket.IO in **threading**
  mode (`socketio_async_mode()` returns `threading` without gunicorn;
  no monkey patching), so each request executes in a plain OS thread.
  `tpool.execute` from such a thread creates a nested hub whose greenlet
  switch targets another thread — the call hangs **forever**
  (`greenlet.error: Cannot switch to a different thread` fires
  harmlessly on the other hub).
- Fix: the tpool path is gated on `eventlet.patcher.is_monkey_patched
  ("socket")` (eventlet's real async runtime, e.g. gunicorn-eventlet
  production); otherwise the work runs on the `ThreadPoolExecutor`. A
  `threading.local` busy-marker makes **nested** `run_blocking` calls run
  inline so a pool worker can never queue behind itself.
- Every `run_blocking` caller benefits (JEV battle decisions in
  `llm_controller`, `llm_handler.send_message`, instruction steps).
  Tests: `tests/test_concurrency.py` (plain-thread + nested regression).

## Ready (Hold) is System One too

`webapp/ready_action_handler.parse_ready_action_request` now prefers
`parse_player_instruction` when a decision provider is live for the
entity, keeping the generative-LLM path and the rule-based heuristic
purely as fallbacks, and always re-validating with
`_validate_5e_legality`.

## MCP mirror

`actions.instruction` (`webapp/mcp/tools_actions.py`),
`op=start|step|stop` with `entity_uid` and `instruction`; runs as `dm`.
`end_turn` results advance the turn like `actions.end_turn` does.

## Configuration

Same switches as the battle LLM (see `docs/JEV_NPC_BATTLE_AI.md` and
`docs/AI_CONFIG.md`): `BATTLE_LLM_PROVIDER=jev` + `TYPESAFE_*` (or
`BATTLE_TYPESAFE_*`), or any `.ai.yaml` combat profile whose provider
exposes `decide_action`.

## Tests

- `tests/test_instruction_follow.py` — leaf pick, stop/end-turn/ready
  sentinels, history in state, out-of-combat moves, ready parse call
  budget, provider gating, and approach leaves (`TestApproachMovementLeaves`:
  "move to the nearest chest" yields a `move toward` leaf and a committed
  `MoveAction` both in and out of combat).
- `tests/test_concurrency.py` — `run_blocking` disable env, plain-OS-thread
  regression (threading-mode dev server must not hang on `tpool.execute`),
  and nested `run_blocking` running inline (no bounded-pool deadlock).
- `n20-webapp/tests/webapp/test_instruction_follow.py` — Ready parsing
  prefers System One (and never calls the generative provider),
  fallback path intact, `/instruction` route wiring (400 / 404 / 503),
  JSON error payloads, and parking an `AsyncReactionHandler` from a step
  (reaction socket emit instead of a 500).
- `n20-webapp/client-3d/src/ui/instructionPanel.test.js` — the shared
  response contract (`describeInstructionResponse`), including
  `waiting_for_reaction`.
