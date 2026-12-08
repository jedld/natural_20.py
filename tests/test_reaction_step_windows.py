"""Reaction step windows (natural20/utils/reaction_steps.py) and the Mantle
of Inspiration reaction-move clause: a stepped creature pays its reaction,
gets a fresh full-speed budget, and provokes no opportunity attacks."""
from natural20.actions.mantle_of_inspiration_action import MantleOfInspirationAction
from natural20.actions.move_action import MoveAction
from natural20.action import AsyncReactionHandler
from natural20.npc import Npc
from natural20.utils import reaction_steps
from tests.ranger_spell_helpers import Arena


def _ally_next_to_goblin(arena):
    """Park the ally at (5, 2), inside the goblin's (6, 2) melee reach."""
    arena.map.move_to(arena.ally, 5, 2, arena.battle)
    arena.battle.entity_state_for(arena.ally)['turn_start_position'] = (5, 2)


# --- window plumbing --------------------------------------------------------

def test_grant_and_clear(tmp_path):
    arena = Arena(tmp_path)
    window = reaction_steps.grant_step_window(
        arena.battle, arena.ally, 'mantle_step', arena.ally.speed(),
        source=arena.caster)
    assert window is not None
    assert window['feet'] == arena.ally.speed()
    assert reaction_steps.step_window(arena.ally, arena.battle) is not None

    reaction_steps.clear_step_window(arena.battle, arena.ally)
    assert reaction_steps.step_window(arena.ally, arena.battle) is None

    # A creature outside the battle has no reaction state: no window.
    stranger = Npc(arena.session, 'goblin', {'name': 'offbattle'})
    arena.session.register_entity(stranger)
    arena.map.add(stranger, 9, 9, 'c')
    assert reaction_steps.grant_step_window(arena.battle, stranger, 'mantle_step', 30) is None


def test_window_expires_at_own_turn_start(tmp_path):
    arena = Arena(tmp_path)
    reaction_steps.grant_step_window(arena.battle, arena.ally, 'mantle_step', 30)
    assert reaction_steps.step_window(arena.ally, arena.battle) is not None
    arena.ally.reset_turn(arena.battle)
    assert reaction_steps.step_window(arena.ally, arena.battle) is None


def test_no_window_without_reaction(tmp_path):
    arena = Arena(tmp_path)
    arena.battle.consume(arena.ally, 'reaction')
    assert reaction_steps.grant_step_window(arena.battle, arena.ally, 'mantle_step', 30) is None


# --- the step itself ---------------------------------------------------------

def test_reaction_move_costs_reaction_not_movement(tmp_path):
    arena = Arena(tmp_path)
    _ally_next_to_goblin(arena)
    reaction_steps.grant_step_window(arena.battle, arena.ally, 'mantle_step',
                                     arena.ally.speed())
    state = arena.battle.entity_state_for(arena.ally)
    movement_before = state['movement']

    move = MoveAction(arena.session, arena.ally, 'move',
                      {'move_path': [[5, 2], [4, 3], [3, 4], [2, 5]]})
    move.reaction_move = True
    move.ignore_opportunity_attacks = True
    move.resolve(arena.session, arena.map, {'battle': arena.battle})
    arena.battle.commit(move)

    assert arena.map.position_of(arena.ally) == [2, 5]
    state = arena.battle.entity_state_for(arena.ally)
    assert state['reaction'] == 0            # the reaction was spent...
    assert state['movement'] == movement_before  # ...not the turn's movement
    assert reaction_steps.step_window(arena.ally, arena.battle) is None


def test_reaction_move_provokes_no_opportunity_attacks(tmp_path):
    arena = Arena(tmp_path)
    _ally_next_to_goblin(arena)
    reaction_steps.grant_step_window(arena.battle, arena.ally, 'mantle_step',
                                     arena.ally.speed())
    goblin_state = arena.battle.entity_state_for(arena.goblin)
    assert goblin_state['reaction'] == 1

    move = MoveAction(arena.session, arena.ally, 'move',
                      {'move_path': [[5, 2], [5, 3], [5, 4]]})
    move.reaction_move = True
    move.ignore_opportunity_attacks = True
    move.resolve(arena.session, arena.map, {'battle': arena.battle})
    arena.battle.commit(move)

    # The goblin never got a shot at the fleeing ally.
    assert arena.battle.entity_state_for(arena.goblin)['reaction'] == 1
    assert arena.map.position_of(arena.ally) == [5, 4]


def test_reaction_move_budget_is_full_speed(tmp_path):
    arena = Arena(tmp_path)
    # Own-turn movement already gone; the step still gets a fresh budget.
    arena.battle.consume(arena.ally, 'movement',
                         arena.battle.entity_state_for(arena.ally)['movement'])
    reaction_steps.grant_step_window(arena.battle, arena.ally, 'mantle_step',
                                     arena.ally.speed())
    path = [[3, 2], [4, 2], [5, 2], [6, 3]]
    move = MoveAction(arena.session, arena.ally, 'move', {'move_path': path})
    move.reaction_move = True
    move.ignore_opportunity_attacks = True
    move.resolve(arena.session, arena.map, {'battle': arena.battle})
    arena.battle.commit(move)
    # Speed 30 ft = 6 squares; a 4-square path fits easily.
    assert arena.map.position_of(arena.ally) == [6, 3]


def test_ai_step_breaks_out_of_melee(tmp_path):
    arena = Arena(tmp_path)
    _ally_next_to_goblin(arena)
    move = reaction_steps.choose_ai_step(arena.battle, arena.ally,
                                         arena.ally.speed())
    assert move is not None and move.reaction_move
    move.resolve(arena.session, arena.map, {'battle': arena.battle})
    arena.battle.commit(move)
    ax, ay = arena.map.position_of(arena.ally)
    gx, gy = arena.map.position_of(arena.goblin)
    assert max(abs(ax - gx), abs(ay - gy)) > 1
    assert arena.battle.entity_state_for(arena.ally)['reaction'] == 0


def test_ai_step_declines_when_safe(tmp_path):
    arena = Arena(tmp_path)
    # Ally (3, 2) is far from the goblins: bank the reaction instead.
    assert reaction_steps.choose_ai_step(arena.battle, arena.ally,
                                         arena.ally.speed()) is None


# --- Mantle of Inspiration integration --------------------------------------

def _bard(arena):
    """Give the arena caster a bard-like Mantle surface (the feature itself
    is covered by tests/test_pvp_ddb_content.py; here we exercise the flow)."""
    caster = arena.caster
    caster.bardic_inspiration_die = lambda: '1d10'
    caster.has_bardic_inspiration = lambda qty=1: True
    caster.consume_bardic_inspiration = lambda qty=1: None
    caster.bardic_inspiration_count = 3
    return caster


def _cast_mantle(arena, targets):
    caster = _bard(arena)
    action = MantleOfInspirationAction(arena.session, caster)
    action.targets = list(targets)
    arena.battle.action(action)
    arena.battle.commit(action)
    return action


def test_mantle_grants_temp_hp_and_step_window(tmp_path):
    arena = Arena(tmp_path)
    _cast_mantle(arena, [arena.ally])
    assert arena.ally.temp_hp() >= 2
    window = reaction_steps.step_window(arena.ally, arena.battle)
    assert window is not None
    assert window['kind'] == 'mantle_step'
    assert window['feet'] == arena.ally.speed()
    # Safe ally: the heuristic declined, movement untouched, reaction held.
    assert arena.map.position_of(arena.ally) == [3, 2]
    assert arena.battle.entity_state_for(arena.ally)['reaction'] == 1


def test_mantle_generic_controller_steps_out_of_melee(tmp_path):
    """The offer goes through the *target's* controller: a GenericController
    (any controller, not the caster's) answers synchronously and steps."""
    from natural20.generic_controller import GenericController
    arena = Arena(tmp_path)
    _ally_next_to_goblin(arena)
    arena.battle.entities[arena.ally]['controller'] = GenericController(arena.session)
    _cast_mantle(arena, [arena.ally])
    assert arena.ally.temp_hp() >= 2
    # The ally's controller used its reaction to disengage...
    ax, ay = arena.map.position_of(arena.ally)
    gx, gy = arena.map.position_of(arena.goblin)
    assert max(abs(ax - gx), abs(ay - gy)) > 1
    assert arena.battle.entity_state_for(arena.ally)['reaction'] == 0
    # ...and no window is left dangling.
    assert reaction_steps.step_window(arena.ally, arena.battle) is None
    # No opportunity attack was provoked by the step.
    assert arena.battle.entity_state_for(arena.goblin)['reaction'] == 1


def test_mantle_window_usable_via_move_action(tmp_path):
    arena = Arena(tmp_path)
    _cast_mantle(arena, [arena.ally])
    move = MoveAction(arena.session, arena.ally, 'move',
                      {'move_path': [[3, 2], [3, 3], [3, 4]]})
    move.reaction_move = True
    move.ignore_opportunity_attacks = True
    move.resolve(arena.session, arena.map, {'battle': arena.battle})
    arena.battle.commit(move)
    assert arena.map.position_of(arena.ally) == [3, 4]
    assert arena.battle.entity_state_for(arena.ally)['reaction'] == 0
    assert reaction_steps.step_window(arena.ally, arena.battle) is None


# --- human confirmation (async reaction window) ------------------------------

class _HumanishController:
    """WebController-shaped: select_reaction yields a prompt generator, so
    the offer pauses the resolution and waits for the player's answer."""

    def select_reaction(self, entity, battle, map, valid_actions, event):
        self.asked = {'valid_actions': valid_actions, 'event': event}
        yield battle, entity, valid_actions


def _pending_mantle(arena):
    """Resolve a Mantle aimed at a manually-controlled ally; returns
    (action, AsyncReactionHandler) — the webapp pauses at this point."""
    import pytest
    arena.battle.entities[arena.ally]['controller'] = _HumanishController()
    caster = _bard(arena)
    action = MantleOfInspirationAction(arena.session, caster)
    action.targets = [arena.ally]
    with pytest.raises(AsyncReactionHandler) as excinfo:
        arena.battle.action(action)
    return action, excinfo.value


def test_mantle_human_target_pauses_until_move_confirmed(tmp_path):
    """A different controller than the caster's: the loop waits, the player
    confirms a finished path, and the step commits with the Mantle."""
    arena = Arena(tmp_path)
    _ally_next_to_goblin(arena)
    action, handler = _pending_mantle(arena)

    assert handler.reaction_type == reaction_steps.REACTION_STEP_TYPE
    assert handler.step_window['feet'] == arena.ally.speed()
    # The window opened but nothing moved or was spent while waiting.
    assert reaction_steps.step_window(arena.ally, arena.battle) is not None
    assert arena.map.position_of(arena.ally) == [5, 2]
    assert arena.ally.temp_hp() == 0
    # Drain the prompt like the webapp's _await_reaction does.
    prompts = list(handler.resolve())
    assert prompts[-1][1] is arena.ally
    # The prompt was asked of the ALLY's own controller, with the grantor
    # named in the event — never the bard's controller.
    ctrl = arena.battle.entities[arena.ally]['controller']
    assert ctrl.asked['event']['type'] == reaction_steps.REACTION_STEP_TYPE
    assert ctrl.asked['event']['by'] is arena.caster

    # POST /reaction reaction=step-move + path: the chosen move is stored
    # on the granting action...
    move = MoveAction(arena.session, arena.ally, 'move',
                      {'move_path': [[5, 2], [4, 3], [3, 4]]})
    move.reaction_move = True
    move.ignore_opportunity_attacks = True
    move.as_reaction = True
    handler.send(move)
    # ...and the /reaction route replays action+commit.
    arena.battle.action(action)
    arena.battle.commit(action)

    assert arena.map.position_of(arena.ally) == [3, 4]
    assert arena.battle.entity_state_for(arena.ally)['reaction'] == 0
    assert reaction_steps.step_window(arena.ally, arena.battle) is None
    assert arena.ally.temp_hp() >= 2
    # The step provoked no opportunity attack.
    assert arena.battle.entity_state_for(arena.goblin)['reaction'] == 1


def test_mantle_human_target_can_decline_and_step_later(tmp_path):
    """Declining ends the wait without spending the reaction; the window
    stays open until the creature's next turn."""
    arena = Arena(tmp_path)
    _ally_next_to_goblin(arena)
    action, handler = _pending_mantle(arena)
    list(handler.resolve())

    # POST /reaction reaction=no-reaction: answer stored, replay proceeds.
    handler.send(None)
    arena.battle.action(action)
    arena.battle.commit(action)

    assert arena.map.position_of(arena.ally) == [5, 2]
    assert arena.battle.entity_state_for(arena.ally)['reaction'] == 1
    assert arena.ally.temp_hp() >= 2
    window = reaction_steps.step_window(arena.ally, arena.battle)
    assert window is not None

    # The player changes their mind during the same battle: the VTT /action
    # route converts the out-of-turn move into the reaction step.
    move = MoveAction(arena.session, arena.ally, 'move',
                      {'move_path': [[5, 2], [5, 3], [5, 4]]})
    move.reaction_move = True
    move.ignore_opportunity_attacks = True
    move.resolve(arena.session, arena.map, {'battle': arena.battle})
    arena.battle.commit(move)
    assert arena.map.position_of(arena.ally) == [5, 4]
    assert arena.battle.entity_state_for(arena.ally)['reaction'] == 0
    assert reaction_steps.step_window(arena.ally, arena.battle) is None


def test_mantle_window_survives_save_load(tmp_path):
    arena = Arena(tmp_path)
    _cast_mantle(arena, [arena.ally])
    assert reaction_steps.step_window(arena.ally, arena.battle) is not None
    _session2, battle2, _maps2 = arena.round_trip()
    ally2 = battle2.entity_by_uid(arena.ally.entity_uid)
    state = battle2.entity_state_for(ally2)
    assert isinstance(state.get('reaction_step'), dict)
    assert state['reaction_step']['kind'] == 'mantle_step'
