"""Reaction step windows — free out-of-turn movement paid with a reaction.

Generic engine support for "the target can use its reaction to move up to
its speed without provoking opportunity attacks" (the Mantle of Inspiration
feature of the College of Glamour, and any future feature or item with the
same shape). Spell/feature YAML may not carry campaign flavor; only this
generic mechanic lives in the engine.

The window lives in the battle's per-entity state (a plain dict, so it is
undo-journaled and save/load safe)::

    battle.entity_state_for(target)['reaction_step'] = {
        'kind': 'mantle_step',        # which feature opened the window
        'feet': 30,                   # movement budget for the step
        'source_uid': '<bard uid>',   # who granted it
    }

The window lasts until the creature:

  * uses it — a MoveAction flagged ``reaction_move`` (budget: the creature's
    full speed, opportunity attacks skipped, cost: its reaction). The webapp
    /action route sets those flags automatically whenever a creature with an
    open window moves out of its own turn, so the VTT move flow just works;
  * passes on it — ``POST /reaction_step/skip`` in the webapp (or "No
    reaction" in the reaction prompt);
  * starts its next turn — ``Entity.reset_turn`` clears the window;
  * or loses its reaction before using it — validated at commit time.

The offer itself runs through **each target's own controller** (which may
belong to a different player/AI than whoever granted the window), exactly
like the fixed-action reaction windows (Counterspell, opportunity attacks):
:func:`offer_step_window` asks ``battle.controller_for(target)
.select_reaction(...)`` with an event of type ``REACTION_STEP_TYPE`` and
heuristic candidate moves.

  * AI controllers answer synchronously (``GenericController`` picks the
    candidate it was handed or passes; JEV/LLM controllers decide).
  * ``WebController.select_reaction`` yields a generator, so
    ``offer_step_window`` raises ``AsyncReactionHandler``: the game loop /
    /action route pauses (``waiting_for_reaction``), the VTT shows the
    prompt, briefly enables the move flow, and **waits** until the player
    confirms a finished move (POST /reaction ``reaction=step-move`` + path)
    or passes (``no-reaction``). The chosen move is stored on the granting
    action (``add_reaction``) and folded into its re-resolution.

The ``reaction_step_window`` event (relayed by
``webapp/blueprints/helpers/effects.py``) additionally announces the grant
in the combat log / VTT toast.
"""

from __future__ import annotations

STEP_KEY = 'reaction_step'
REACTION_STEP_TYPE = 'reaction_step'


def step_window(entity, battle):
    """The creature's open step window (dict) or ``None``."""
    if battle is None or entity is None:
        return None
    state = battle.entity_state_for(entity)
    if state is None:
        return None
    window = state.get(STEP_KEY)
    return window if isinstance(window, dict) else None


def may_step(entity, battle):
    """Is ``entity`` a combatant that could open / use a step window?"""
    if battle is None or entity is None:
        return False
    if battle.entity_state_for(entity) is None:
        return False
    if entity.unconscious() or entity.incapacitated():
        return False
    if not entity.has_reaction(battle):
        return False
    speed = entity.speed() if hasattr(entity, 'speed') else 0
    return speed > 0 and battle.map_for(entity) is not None


def grant_step_window(battle, entity, kind, feet, source=None, notify=True):
    """Open a step window for ``entity``; returns the window or None.

    Emits a ``reaction_step_window`` event so the webapp can prompt human
    players (and the combat log narrates it).
    """
    if not may_step(entity, battle):
        return None
    try:
        feet = int(feet)
    except (TypeError, ValueError):
        feet = 0
    if feet <= 0:
        return None
    existing = step_window(entity, battle)
    if (existing is not None and existing.get('kind') == str(kind)
            and existing.get('source_uid') == str(getattr(source, 'entity_uid', '') or '')):
        # Re-resolution after an async reaction replay: keep the window and
        # do not re-announce it.
        return existing
    window = {
        'kind': str(kind),
        'feet': feet,
        'source_uid': str(getattr(source, 'entity_uid', '') or ''),
    }
    battle.entity_state_for(entity)[STEP_KEY] = window
    if notify:
        session = getattr(battle, 'session', None)
        if session is not None:
            session.event_manager.received_event({
                'event': 'reaction_step_window',
                'source': source,
                'target': entity,
                'kind': window['kind'],
                'feet': feet,
            })
    return window


def clear_step_window(battle, entity, notify=False):
    """Close the creature's step window; returns the removed window or None."""
    window = step_window(entity, battle)
    if window is None:
        return None
    state = battle.entity_state_for(entity)
    state.pop(STEP_KEY, None)
    if notify:
        session = getattr(battle, 'session', None)
        if session is not None:
            session.event_manager.received_event({
                'event': 'reaction_step_end',
                'source': entity,
                'kind': window.get('kind'),
            })
    return window


def is_human_controller(controller):
    """True when a human drives this controller (WebController, possibly
    wrapped by a control-override wrapper)."""
    seen = 0
    while controller is not None and seen < 8:
        if type(controller).__name__ == 'WebController':
            return True
        controller = getattr(controller, 'base', None)
        seen += 1
    return False


# --- AI decision -----------------------------------------------------------

def _threat_positions(battle, battle_map, entity):
    """Squares (Chebyshev, grid units) that hostile creatures would punish
    the mover for leaving: each conscious enemy's own square plus its reach."""
    threats = []
    here = battle_map.position_of(entity)
    if here is None:
        return threats
    feet_per_grid = getattr(battle_map, 'feet_per_grid', 5) or 5
    for other in list(battle.entities.keys()):
        if other is entity or not other.conscious() or other.incapacitated():
            continue
        if not battle.opposing(entity, other):
            continue
        if battle.map_for(other) is not battle_map:
            continue
        pos = battle_map.position_of(other)
        if pos is None:
            continue
        # Melee reach in squares: default 5 ft, 10 ft creatures reach 2.
        reach_ft = int(getattr(other, 'melee_reach_ft', 5) or 5)
        reach = max(1, reach_ft // feet_per_grid)
        dist = max(abs(pos[0] - here[0]), abs(pos[1] - here[1]))
        if dist <= reach:
            threats.append((tuple(pos), reach))
    return threats


def choose_ai_step(battle, entity, feet):
    """Heuristic reaction step for an AI creature: pay the reaction only to
    break out of melee (or while its nerve has broken), moving to the square
    that leaves every threat's reach and maximizes the distance from them.

    Returns a ready-to-commit MoveAction, or ``None`` to keep the reaction.
    """
    if not may_step(entity, battle):
        return None
    battle_map = battle.map_for(entity)
    if battle_map is None:
        return None
    threats = _threat_positions(battle, battle_map, entity)
    state = battle.entity_state_for(entity) or {}
    if not threats and not state.get('morale_broken'):
        # Nothing to escape: bank the reaction for an opportunity attack.
        return None

    feet_per_grid = getattr(battle_map, 'feet_per_grid', 5) or 5
    budget = max(0, int(feet) // feet_per_grid)
    if budget <= 0:
        return None

    here = battle_map.position_of(entity)
    # Breadth-first flood over squares the creature could STEP through
    # (ignoring difficult terrain detail; resolve() re-validates the path).
    from collections import deque
    size_x, size_y = battle_map.size
    best = None  # (safe, min_distance, steps, path)
    queue = deque([(tuple(here), [tuple(here)])])
    visited = {tuple(here)}
    while queue:
        (x, y), path = queue.popleft()
        steps = len(path) - 1
        if steps:
            clear_of_threats = all(
                max(abs(x - tx), abs(y - ty)) > reach
                for (tx, ty), reach in threats
            ) if threats else True
            min_distance = min(
                (max(abs(x - tx), abs(y - ty)) for (tx, ty), _reach in threats),
                default=0,
            )
            key = (1 if clear_of_threats else 0, min_distance, steps)
            if best is None or key > best[0]:
                best = (key, list(path))
        if steps >= budget:
            continue
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                nx, ny = x + dx, y + dy
                if not (0 <= nx < size_x and 0 <= ny < size_y):
                    continue
                if (nx, ny) in visited:
                    continue
                if not battle_map.passable(entity, nx, ny, battle):
                    continue
                visited.add((nx, ny))
                queue.append(((nx, ny), path + [(nx, ny)]))

    if best is None:
        return None
    (clear_of_threats, _min_distance, steps), path = best
    if threats and not clear_of_threats:
        # Could not get out of reach: a step that stays threatened is a
        # wasted reaction.
        return None
    if not threats and steps == 0:
        return None

    from natural20.actions.move_action import MoveAction
    move = MoveAction(battle.session, entity, 'move')
    move.move_path = [list(sq) for sq in path]
    move.reaction_move = True
    move.ignore_opportunity_attacks = True
    move.as_reaction = True
    return move


def step_move_options(battle, entity, feet):
    """Candidate step moves handed to the target's controller.

    The heuristic (:func:`choose_ai_step`) only produces a move when paying
    the reaction is actually worth it, so an empty list already means
    "the step is not worth it" — controllers answer by picking one of these
    or passing (``None``).
    """
    move = choose_ai_step(battle, entity, feet)
    return [move] if move is not None else []


def offer_step_window(battle, action, creature, feet, kind, source=None):
    """Open the window and ask *creature's own controller* to answer it.

    Mirrors the Counterspell reaction window (``utils/counterspell.py``):
    the answer comes from ``battle.controller_for(creature)``, which may be
    any player's or AI's controller — never the grantor's. Progress is
    tracked on the granting ``action`` (``add_reaction`` /
    ``has_async_reaction_for_source``) so re-resolution after an async
    (human) answer does not re-ask or double-step.

    Returns the chosen step ``MoveAction`` (NOT yet resolved) when the
    controller steps, or ``None`` when it passed / could not be asked.
    Raises ``AsyncReactionHandler`` for a human-controlled target: the game
    loop pauses and waits until the player confirms a move or declines.
    """
    window = grant_step_window(battle, creature, kind, feet, source=source)
    if window is None:
        return None
    controller = battle.controller_for(creature)

    from natural20.action import AsyncReactionHandler
    options = step_move_options(battle, creature, window['feet'])
    event = {
        'type': REACTION_STEP_TYPE,
        'trigger': REACTION_STEP_TYPE,
        'source': creature,
        'target': creature,
        'by': source,
        'kind': window['kind'],
        'feet': window['feet'],
        'battle': battle,
    }
    stored = action.has_async_reaction_for_source(creature, REACTION_STEP_TYPE)
    if stored is not False:
        chosen = stored
    elif controller is None or not hasattr(controller, 'select_reaction'):
        # Nobody to ask: fall back to the heuristic candidate (the step is
        # only pre-built when paying the reaction is worth it).
        chosen = options[0] if options else None
    else:
        chosen = controller.select_reaction(
            creature, battle, battle.map_for(creature), options, event,
        )
    if hasattr(chosen, 'send'):
        # WebController: pause the game loop and wait for the player to
        # complete a move (POST /reaction reaction=step-move + path) or
        # decline (no-reaction).
        handler = AsyncReactionHandler(creature, chosen, action, REACTION_STEP_TYPE)
        handler.step_window = dict(window)
        raise handler
    if chosen is None:
        # Passed on the opportunity *for now*: the wait ends, but the
        # window stays open (the reaction rules allow using it any time
        # before the creature's next turn; the VTT re-prompts or the
        # /action route converts a later step).
        return None
    return chosen
