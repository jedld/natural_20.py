from natural20.actions.look_action import LookAction
from natural20.actions.stand_action import StandAction
from natural20.actions.attack_action import AttackAction
from natural20.actions.spell_action import SpellAction
from natural20.actions.dodge_action import DodgeAction
# from natural20.actions.prone_action import ProneAction
from natural20.actions.move_action import MoveAction
from natural20.actions.second_wind_action import SecondWindAction
from natural20.actions.use_item_action import UseItemAction
from natural20.actions.first_aid_action import FirstAidAction
from natural20.actions.lay_on_hands_action import LayOnHandsAction
from natural20.actions.help_action import HelpAction
from natural20.actions.shove_action import ShoveAction
from natural20.actions.grapple_action import GrappleAction
from natural20.actions.hide_action import HideAction
from natural20.gym.types import EnvObject, Environment
from natural20.entity import Entity
from natural20.action import Action
from natural20.controller import Controller
from natural20.ai.path_compute import PathCompute
from natural20.utils.movement import retrieve_opportunity_attacks, simplify_path
from natural20.utils.action_builder import autobuild
from natural20.utils.legendary_actions import is_legendary_move, legendary_action_cost, mark_legendary_move
from natural20.item_library.door_object import DoorObject
from natural20.item_library.trap_door import TrapDoor
import math
import copy
import pdb
from typing import Optional

def is_unbuilt_spell(action) -> bool:
    """A bare ``SpellAction`` placeholder (menu stub with no spell chosen)
    cannot be resolved; the AI must never pick it."""
    return isinstance(action, SpellAction) and getattr(action, 'spell_action', None) is None


class GenericController(Controller):
    # Versioned name for the current heuristic. Benchmarks cite this so a
    # scoring change can become ``generic@2`` without rewriting old reports.
    POLICY_ID = "generic@1"

    # Consider a broader set so AI can open doors, reposition, or defend
    VALID_AI_MOVE_TYPES = [
        "attack",
        "spell",
        "move",
        "interact",
        "use_item",
        "first_aid",
        "lay_on_hands",
        "second_wind",
        "dash",
        "dash_bonus",
        "disengage",
        "disengage_bonus",
        "dodge",
        "hide",
        "hide_bonus",
        "help",
        "shove",
        "grapple",
        "drop_grapple",
        "escape_grapple",
        "break_free",
        "look"
    ]

    def __init__(self, session, valid_move_types=None):
        self.state = {}
        self.session = session
        self.battle_data = {}
        self.valid_moves_types = valid_move_types or self.VALID_AI_MOVE_TYPES
        # When set, ``_sort_actions_with_scores`` stores the top three choices
        # on ``last_explanation``. Scoring weights are unchanged.
        self.explain = False
        self.last_explanation = None

    def to_dict(self):
        # ``battle_data`` is per-battle tactical memory keyed by live Battle /
        # entity objects; it can't round-trip through YAML and is rebuilt from
        # observation, so it is not persisted.
        return {
            "session": self.session,
            "state": self.state,
            "battle_data": {}
        }

    @staticmethod
    def from_dict(data):
        controller = GenericController(data['session'])
        controller.state = data.get('state') or {}
        return controller

    # @param entity [Natural20::Entity]
    def register_handlers_on(self, entity):
        entity.attach_handler("opportunity_attack", self.opportunity_attack_listener)

    def begin_turn(self, entity):
        # print(f"{entity.name} begins turn")
        pass

    def roll_for(self, entity, stat, advantage=False, disadvantage=False):
        return None

    def legendary_action_listener(self, battle, session, entity, map, event):
        """Pick one legendary action at the end of another creature's turn.

        Uses the fast tactical heuristic for every controller type (including
        LLM-driven ones) so legendary windows never add a model round-trip.
        """
        if (entity.total_legendary_actions(battle) or 0) <= 0:
            return None
        from natural20.utils.grappling import ai_release_candidates, release
        for held in ai_release_candidates(entity, battle):
            release(entity, held, battle)
        candidates = self.legendary_action_candidates(battle, session, entity)
        return self.select_legendary_action(battle, entity, candidates)

    def legendary_action_candidates(self, battle, session, entity):
        candidates = []
        for action in entity.available_actions(session, battle, legendary_actions=True):
            if not isinstance(action, Action) or getattr(action, 'target', None) is None:
                continue
            action.legendary_action = True
            candidates.append(action)
        candidates.extend(self._legendary_move_candidates(battle, entity))
        return candidates

    def select_legendary_action(self, battle, entity, candidates) -> Optional[Action]:
        best_attack, best_score = None, 0.0
        moves = []
        for action in candidates:
            if isinstance(action, MoveAction):
                moves.append(action)
                continue
            try:
                if isinstance(action, AttackAction):
                    score = action.ai_value(battle)
                else:
                    score = action.compute_hit_probability(battle) * action.avg_damage(battle)
            except Exception:
                score = 0.0
            score /= legendary_action_cost(getattr(action, 'npc_action', None))
            if score > best_score:
                best_attack, best_score = action, score
        if best_attack is not None:
            from natural20.utils.pointless_actions import _downed, finishes_downed
            target = getattr(best_attack, 'target', None)
            if not (moves and target is not None and _downed(target) and not finishes_downed(entity)):
                return best_attack
        if moves and entity.hp() > entity.max_hp() * 0.25:
            return min(moves, key=lambda a: len(a.move_path))
        return None

    def _legendary_move_candidates(self, battle, entity):
        """Legendary ``type: move`` options that close to melee reach of the
        nearest visible enemy, so later legendary strikes become possible."""
        if not hasattr(entity, 'legendary_move_options'):
            return []
        options = entity.legendary_move_options(battle)
        if not options:
            return []
        melee_reaches = [
            int(a.get('range') or 5) for a in (entity.legendary_actions or [])
            if not is_legendary_move(a) and a.get('type') == 'melee_attack'
        ]
        if not melee_reaches:
            return []
        current_map = battle.map_for(entity)
        if current_map is None:
            return []
        feet = current_map.feet_per_grid or 5
        reach = max(melee_reaches) / feet

        from natural20.utils.pointless_actions import _downed, finishes_downed
        enemies = [e for e in self._get_enemy_positions(battle, entity) if battle.map_for(e) == current_map
                   and (finishes_downed(entity) or not _downed(e))]
        if not enemies:
            return []
        if any(current_map.distance(entity, e) <= reach for e in enemies):
            return []

        max_x, max_y = current_map.size
        destinations = set()
        for enemy in enemies:
            lx, ly = current_map.position_of(enemy)
            size = enemy.token_size() if hasattr(enemy, 'token_size') else 1
            for x in range(lx - 1, lx + size + 1):
                for y in range(ly - 1, ly + size + 1):
                    if not (0 <= x < max_x and 0 <= y < max_y):
                        continue
                    if not current_map.placeable(entity, x, y, battle, squeeze=False):
                        continue
                    if current_map.distance(entity, enemy, entity_1_pos=(x, y)) <= reach:
                        destinations.add((x, y))
        if not destinations:
            return []

        ex, ey = current_map.position_of(entity)
        paths = PathCompute(battle, current_map, entity).compute_paths_to_multiple_destinations(ex, ey, list(destinations))
        from natural20.utils.grappling import drag_cost_multiplier
        max_steps = entity.speed() // (feet * drag_cost_multiplier(entity))
        reachable = [p for p in paths.values() if p and 1 < len(p) <= max_steps + 1]
        if not reachable:
            return []
        path = min(reachable, key=len)

        action = MoveAction(self.session, entity, 'move')
        action.move_path = [list(p) for p in path]
        mark_legendary_move(action, min(options, key=legendary_action_cost))
        return [action]


    def opportunity_attack_listener(self, battle, session, entity, map, event):
        actions = [s for s in entity.available_actions(session, battle, opportunity_attack=True)]
        print(f"Opportunity attack: {actions}")
        valid_actions = []
        for action in actions:
            valid_targets = battle.valid_targets_for(entity, action)
            for target in event.get('targets', [event['target']]):
                if target in valid_targets:
                    candidate = action.clone()
                    candidate.target = target
                    candidate.as_reaction = True
                    valid_actions.append(candidate)
        selected_action = self.select_action(battle, entity, valid_actions )

        return selected_action

    def select_action(self, battle, entity, available_actions = None) -> Optional[Action]:
        if available_actions is None:
            available_actions = []
        # Incapacitated creatures (banished, stunned, paralyzed, petrified,
        # unconscious, dead) can't take actions; return None so the turn ends.
        if getattr(entity, 'incapacitated', lambda: False)():
            return None
        # Turn Undead (natural20/actions/turn_undead_action.py): a turned
        # creature's turns are spent fleeing; it takes no action of its own.
        from natural20.utils.fear import flee_source, turn_spent_fleeing
        if flee_source(entity) is not None and turn_spent_fleeing(entity):
            return None
        from natural20.utils.escape_plan import escape_action
        escape = escape_action(battle, entity)
        if escape is not None:
            return escape
        # Command (natural20/spell/command_spell.py): a creature under a
        # one-word command obeys it instead of choosing its own action.
        command = self._command_directive(entity)
        if command is not None and (battle is None or battle.current_turn() is entity):
            return self._command_action(entity, battle, command, available_actions)
        # Battle psychology: once its nerve has broken, a coward spends the
        # action getting away (Dash, then move_for carries it off) instead of
        # trading blows. A cornered creature has no Dash that gains distance
        # and fights normally.
        from natural20.utils.combat_psychology import morale_directive
        if morale_directive(battle, entity):
            dashes = [a for a in available_actions
                      if getattr(a, 'action_type', None) == 'dash']
            if dashes:
                return dashes[0]
        from natural20.utils.pointless_actions import ai_forbidden_interaction
        available_actions = [a for a in available_actions
                             if not is_unbuilt_spell(a) and not ai_forbidden_interaction(a)]
        if len(available_actions) > 0:
            action = self._sort_actions(entity, battle, available_actions)
            if len(action) > 0:
                return action[0]
        # no action, end turn
        return None

    def select_reaction(self, entity, battle, map, valid_actions, event) -> Optional[Action]:
        if len(valid_actions) == 0:
            return None
        if (event or {}).get('type') == 'counterspell':
            from natural20.utils.counterspell import choose_counterspell
            return choose_counterspell(entity, battle, valid_actions, event)
        if (event or {}).get('type') == 'defensive_cast':
            from natural20.spell.defensive_cast_spell import choose_defensive_cast_option
            return choose_defensive_cast_option(entity, battle, valid_actions, event)
        if (event or {}).get('type') == 'uncanny_dodge':
            return valid_actions[0]
        if (event or {}).get('type') == 'reaction_step':
            # Reaction step window (Mantle of Inspiration, natural20/utils/
            # reaction_steps.py): the candidate list was already filtered by
            # the step heuristic — take it when stepping is worth it.
            return valid_actions[0]
        if (event or {}).get('type') == 'mount_fall':
            return valid_actions[0]
        action = self._sort_actions(entity, battle, valid_actions)[0]
        return action

    def prompt_bardic_inspiration(self, entity, battle, context):
        from natural20.effects.bardic_inspiration_effect import would_bardic_inspiration_help
        return would_bardic_inspiration_help(
            context.get('base_total'),
            context.get('threshold'),
            context.get('comparator'),
            context.get('die'),
        )

    # --- Command spell enforcement (natural20/spell/command_spell.py) ---

    def _command_directive(self, entity):
        """(command, effect) of a live CommandedEffect on ``entity``."""
        from natural20.spell.command_spell import commanded_effect
        effect = commanded_effect(entity)
        if effect is None:
            return None
        return effect

    def _command_action(self, entity, battle, effect, available_actions):
        """select_action side of the command: halt/grovel/drop, else normal."""
        from natural20.actions.prone_action import ProneAction
        command = effect.command
        if command in ('halt', 'drop', 'grovel'):
            if command == 'grovel' and not entity.prone():
                return ProneAction.build(self.session, entity)
            if command == 'drop':
                self._drop_held_weapons(entity, battle)
            return None
        if command == 'flee':
            dashes = [a for a in available_actions
                      if getattr(a, 'action_type', None) == 'dash']
            if dashes:
                return dashes[0]
            return None
        # approach: the creature may act normally (the move side closes in).
        return None

    def _drop_held_weapons(self, entity, battle):
        """Command: Drop — drop what it is holding (weapons/shields unequipped)."""
        dropped = []
        for item in list(entity.equipped_items() or []):
            if item.get('type') == 'weapon' or item.get('subtype') == 'weapon' \
                    or item.get('type') == 'shield':
                try:
                    entity.unequip(item['name'])
                    dropped.append(item['name'])
                except Exception:
                    pass
        if dropped and battle is not None:
            battle.event_manager.received_event({
                'event': 'command_drop',
                'source': entity,
                'target': entity,
                'items': dropped,
            })

    def _command_move(self, entity, battle, effect, available_moves):
        """move_for side of the command: flee away / approach the commander."""
        from natural20.utils.fear import flee_choice
        command = effect.command
        if command in ('halt', 'grovel', 'drop'):
            return None
        battle_map = battle.map_for(entity)
        if battle_map is None:
            return None
        if command == 'flee':
            return flee_choice(entity, battle, available_moves, source=effect.source)
        if command == 'approach':
            source = effect.source
            if source not in getattr(battle_map, 'entities', {}):
                return None
            here = battle_map.position_of(entity)
            target_pos = battle_map.position_of(source)
            if here is None or target_pos is None:
                return None
            if max(abs(here[0] - target_pos[0]), abs(here[1] - target_pos[1])) <= 1:
                return None  # already adjacent: stop within 5 ft
            best, best_dist = None, None
            for action in available_moves:
                if not isinstance(action, MoveAction) or not action.move_path:
                    continue
                end = tuple(action.move_path[-1])
                dist = max(abs(end[0] - target_pos[0]), abs(end[1] - target_pos[1]))
                if best_dist is None or dist < best_dist:
                    best, best_dist = action, dist
            return best
        return None

    def grapple_release_action(self, entity: Entity, battle) -> Optional[Action]:
        """Free release of a held creature that only costs us speed."""
        from natural20.utils.grappling import ai_release_candidates
        from natural20.actions.grapple_action import DropGrappleAction
        candidates = ai_release_candidates(entity, battle)
        if not candidates:
            return None
        action = DropGrappleAction(self.session, entity, 'drop_grapple')
        action.target = candidates[0]
        return action

    def move_for(self, entity: Entity, battle) -> Optional[Action]:
        if self.explain:
            self.last_explanation = None
        # Incapacitated creatures keep moving in 2024 (SRD 5.2.1 Stunned has
        # no Speed clause, issue #34 Q5); the zero-speed statuses (paralyzed,
        # unconscious, petrified, asleep, restrained) come out with a 0
        # movement budget through available_movement instead.
        from natural20.utils.escape_plan import escape_action, escape_pending
        if escape_pending(entity):
            return None
        escape = escape_action(battle, entity)
        if escape is not None:
            return escape
        release = self.grapple_release_action(entity, battle)
        if release is not None:
            return release
        # choose available moves at random and return it
        available_actions = self._compute_available_moves(entity, battle)
        # Command (natural20/spell/command_spell.py): obey the order instead
        # of picking our own position play.
        effect = self._command_directive(entity)
        if effect is not None:
            return self._command_move(entity, battle, effect, available_actions)
        from natural20.utils.fear import flee_source, flee_choice
        if flee_source(entity) is not None:
            flee = flee_choice(entity, battle, available_actions)
            # Cornered before dashing: nowhere to run, so the creature may act normally.
            if flee is not None or (battle.entity_state_for(entity) or {}).get('action', 0) <= 0:
                return flee
        # Battle psychology: a coward whose nerve has broken runs for the exit
        # instead of trading blows (natural20.utils.combat_psychology).
        from natural20.utils.combat_psychology import flee_threat, morale_directive
        if morale_directive(battle, entity):
            threat = flee_threat(battle, entity)
            if threat is not None:
                flee = flee_choice(entity, battle, available_actions, source=threat)
                # Cornered: a creature with nowhere to run defends itself.
                if flee is not None:
                    return flee
        # environment, entity = self._build_environment(battle, entity)
        scored = self._sort_actions_with_scores(entity, battle, available_actions)
        if not scored:
            return None
        selected_action, selected_score = scored[0]
        if isinstance(selected_action, MoveAction):
            # If the best available move actively makes the situation worse
            # (negative score) AND the entity is already engaged in melee,
            # forfeit the remaining movement instead of wandering. This
            # avoids NPCs that have exhausted their attacks walking away
            # from adjacent melee targets and provoking opportunity attacks.
            # We deliberately *do* allow negative-scored moves when not in
            # melee, so out-of-combat exploration still works.
            if selected_score < 0 and battle.enemy_in_melee_range(entity):
                return None
            # Remove backtracking/oscillation from move paths
            if selected_action.move_path:
                selected_action.move_path = simplify_path(selected_action.move_path)
            if not selected_action.move_path or len(selected_action.move_path) < 2:
                return None
            battle_data = self._battle_data(battle, entity)
            for p in selected_action.move_path:
                battle_data['visited_location'][tuple(p)] = True
            destination = tuple(selected_action.move_path[-1])
            recent_destinations = battle_data['recent_destinations']
            recent_destinations.append(destination)
            if len(recent_destinations) > 4:
                recent_destinations.pop(0)
        return selected_action

    # Build a suitable environment for Reinforcement Learning
    def _build_environment(self, battle, entity):
        enemy_positions = {}
        self._observe_enemies(battle, entity, enemy_positions)
        objects = []

        for enemy, location in enemy_positions.items():
            equipped_items = []
            for item in enemy.equipped_items():
                equipped_items.append(item['name'])
            is_enemy = enemy in battle.opponents_of(entity)
            env_object = EnvObject(enemy.name, 'pc', enemy.hp()/enemy.max_hp(), location, equipped_items, is_enemy=is_enemy)
            objects.append(env_object)
        environment = Environment(battle.map, objects, {
            "available_movement" : entity.available_movement(battle),
            "available_actions" : entity.total_actions(battle),
            "available_reactions" : entity.total_reactions(battle),
            "available_bonus_actions" : entity.total_bonus_actions(battle)
        })
        # clone a copy of entity
        entity = copy.deepcopy(entity)
        return environment, entity

    # gain information about enemies in a fair and realistic way (e.g. using line of sight)
    # @param battle [Natural20::Battle]
    # @param entity [Natural20::Entity]
    def _observe_enemies(self, battle, entity, enemy_positions=None):
        if enemy_positions is None:
            enemy_positions = {}
        current_map = battle.map_for(entity)
        if current_map is None:
            return enemy_positions
        objects_around_me = current_map.look(entity)

        entity_x, entity_y = current_map.position_of(entity)

        for object, location in objects_around_me.items():
            group = battle.entity_group_for(object)
            if group == "none":
                continue
            if not group:
                continue
            if not object.conscious():
                continue
            if battle.opposing(entity, object):
                path = PathCompute(battle, current_map, entity, ignore_opposing=True).compute_path(
                    entity_x, entity_y, location[0], location[1]
                )
                enemy_positions[object] = (location, path)

        # Update memory: track last known enemy locations and investigation targets
        battle_data = self._battle_data(battle, entity)
        known_positions = battle_data['known_enemy_positions']
        investigate_location = battle_data['investigate_location']

        # Record current sightings
        for enemy, (loc, _path) in enemy_positions.items():
            known_positions[enemy] = tuple(loc)
            # Seeing an enemy clears any investigate marker at that exact location
            if tuple(loc) in investigate_location:
                investigate_location.pop(tuple(loc), None)

        # If we previously saw enemies that are no longer visible, mark their last known
        # position as an investigation target (if still reachable on this map)
        invisible_known = [e for e in list(known_positions.keys()) if e not in enemy_positions]
        for e in invisible_known:
            try:
                last_loc = known_positions.get(e)
                if last_loc is None:
                    continue
                # Only keep markers on same map
                if battle.map_for(e) == current_map:
                    investigate_location.setdefault(tuple(last_loc), {"priority": 1.0, "age": 0})
                else:
                    # Enemy crossed onto a linked map (e.g. through stairs/portal).
                    # Seed the teleporter tile leading toward them so the NPC can
                    # chase across maps.
                    other_map = battle.map_for(e)
                    if other_map is None:
                        continue
                    try:
                        ex, ey = other_map.position_of(e)
                    except Exception:
                        continue
                    plan = PathCompute(battle, current_map, entity, ignore_opposing=True) \
                        .compute_cross_map_path(current_map, entity_x, entity_y,
                                                other_map, ex, ey)
                    if not plan:
                        continue
                    first_seg = plan[0]
                    if first_seg.get('teleporter') is None:
                        continue
                    portal_tile = tuple(first_seg['path'][-1])
                    investigate_location.setdefault(portal_tile,
                                                    {"priority": 1.5, "age": 0})
            except Exception:
                # If entity e no longer exists on map, discard
                known_positions.pop(e, None)

        self._investigate_heard_enemies(battle, entity, enemy_positions, investigate_location)

    def _investigate_heard_enemies(self, battle, entity, enemy_positions, investigate_location):
        """Seed investigation targets from enemies the creature hears but can't see.

        Uses the hearing rules in ``utils/unseen_targets``: only a creature that
        isn't hidden, within hearing range, is heard, and never by a deafened or
        otherwise non-hearing observer or from inside magical silence. The marker
        follows the enemy: when it is heard somewhere else or seen, the old square
        is dropped. When it falls silent, its last heard square stays as a lead,
        like a last-seen position.
        """
        from natural20.utils.unseen_targets import sensed_creatures, KIND_HEARD
        battle_data = self._battle_data(battle, entity)
        heard_positions = battle_data.setdefault('heard_enemy_positions', {})
        heard_now = {}
        try:
            entries = sensed_creatures(battle, entity)
        except Exception:
            entries = []
        for entry in entries:
            if entry.get('kind') != KIND_HEARD:
                continue
            enemy = battle.entity_by_uid(entry['uid'])
            if enemy is None or enemy in enemy_positions or not enemy.conscious():
                continue
            if not battle.opposing(entity, enemy):
                continue
            heard_now[enemy] = tuple(entry['pos'])
        for enemy, old_loc in list(heard_positions.items()):
            moved = enemy in heard_now and heard_now[enemy] != old_loc
            if moved or enemy in enemy_positions or enemy.dead():
                investigate_location.pop(old_loc, None)
                heard_positions.pop(enemy, None)
        for enemy, loc in heard_now.items():
            heard_positions[enemy] = loc
            investigate_location.setdefault(loc, {"priority": 1.0, "age": 0})

    def _initialize_battle_data(self, battle, entity):
        if battle not in self.battle_data:
            self.battle_data[battle] = {}
        if entity not in self.battle_data[battle]:
            self.battle_data[battle][entity] = {
                'known_enemy_positions': {},
                'hiding_spots': {},
                'investigate_location': {},
                'visited_location': {},
                'recent_destinations': []
            }

    def _compute_available_moves(self, entity, battle):
        self._initialize_battle_data(battle, entity)

        battle_data = self._battle_data(battle, entity)
        investigate_location = battle_data['investigate_location']

        enemy_positions = {}
        self._observe_enemies(battle, entity, enemy_positions)
        available_actions = entity.available_actions(self.session, battle)
        current_map = battle.map_for(entity)
        available_movement = entity.available_movement(battle)
        # generate available targets
        valid_actions = []

        # Proactive look when we can't see enemies
        # - If we have no targets in sight and no investigation leads and can't move, use Look
        look_added = False
        if len(enemy_positions.keys()) == 0 and len(investigate_location) == 0 and \
            available_movement == 0 and LookAction.can(entity, battle):
            valid_actions.append(LookAction(self.session, entity, "look"))
            look_added = True

        # If we have no visible enemies but we can move, also allow Look as an option
        if len(enemy_positions.keys()) == 0 and LookAction.can(entity, battle) and not look_added:
            valid_actions.append(LookAction(self.session, entity, "look"))
            look_added = True

        if len(enemy_positions.keys()) == 0 and entity.available_movement(battle) == 0 and DodgeAction.can(entity, battle):
            valid_actions.append(DodgeAction(None, entity, "dodge"))

        # try to stand if prone
        if entity.prone() and StandAction.can(entity, battle):
            valid_actions.append(StandAction(None, entity, "stand"))

        for action in available_actions:
            if action.action_type in self.valid_moves_types:
                if getattr(action, 'disabled', False):
                    continue
                if is_unbuilt_spell(action):
                    continue
                if getattr(action, 'target', None) is None and isinstance(action, (FirstAidAction, LayOnHandsAction, HelpAction, ShoveAction, GrappleAction)):
                    built_actions = autobuild(self.session, action.__class__, entity, battle, map=current_map)
                    if built_actions:
                        valid_actions.extend([built_action for built_action in built_actions if not getattr(built_action, 'disabled', False)])
                        continue
                # Avoid appending duplicate LookActions
                if isinstance(action, LookAction) and look_added:
                    continue
                if isinstance(action, LookAction):
                    look_added = True
                valid_actions.append(action)

        return valid_actions

    def _get_enemy_positions(self, battle, entity):
        enemy_positions = {}
        self._observe_enemies(battle, entity, enemy_positions)
        return enemy_positions

    def _battle_data(self, battle, entity):
        if battle not in self.battle_data:
            self.battle_data[battle] = {}
        if entity not in self.battle_data[battle]:
            self.battle_data[battle][entity] = {
                'known_enemy_positions': {},
                'hiding_spots': {},
                'investigate_location': {},
                'visited_location': {},
                'recent_destinations': []
            }
        return self.battle_data[battle][entity]

    def _score_hide(self, entity, battle, current_map, enemy_positions):
        """Score a Hide action for the heuristic controller.

        Mirrors the rules checks in HideAction.resolve: hiding while a
        creature can currently see you clearly (2014) or without cover /
        heavy obscurement from every foe's line of sight (2024) auto-
        fails, and hiding again while already hidden is a waste of the
        action.  Only hide attempts that can actually succeed earn a
        bonus score.
        """
        if entity.hidden():
            return -1.0
        if not enemy_positions:
            return 0.0
        opponents = [opp for opp in enemy_positions if opp.conscious()]
        if not opponents:
            return 0.0
        if current_map is None:
            return 0.0
        ruleset = getattr(getattr(entity, 'session', None), 'ruleset', None)
        if ruleset is not None and getattr(ruleset, 'name', '') == '5e-2024':
            can_h, _reasons = current_map.can_hide(entity, None, battle)
            if not can_h:
                return 0.0
        else:
            for opp in opponents:
                if current_map.can_see(opp, entity):
                    # In plain sight: the hide attempt would fail outright.
                    return 0.0
        # Out of every foe's sight line: hiding gives real value
        # (attacks against us get disadvantage, our next attack has
        # advantage). Score it above the filler bonus actions but below
        # ordinary attacks.
        return 0.6

    # Sort actions based on success rate and damage
    def _sort_actions(self, entity, battle, available_actions):
        return [a for a, _ in self._sort_actions_with_scores(entity, battle, available_actions)]

    def _sort_actions_with_scores(self, entity, battle, available_actions):
        """
        Simple rules for performing combat actions:
        - Attack if available
        - Move towards the closest enemy

        Returns a list of ``(action, score)`` tuples sorted by score descending.
        """

        current_map = battle.map_for(entity)
        enemy_positions = self._get_enemy_positions(battle, entity)
        battle_data = self._battle_data(battle, entity)
        investigate_location = battle_data['investigate_location']
        visited_location = battle_data['visited_location']
        recent_destinations = battle_data['recent_destinations']

        def action_targets(action):
            target = getattr(action, 'target', None)
            if target is None:
                return []
            if isinstance(target, (list, tuple)):
                return [candidate for candidate in target if isinstance(candidate, Entity)]
            if isinstance(target, Entity):
                return [target]
            return []

        def has_melee_pressure(target):
            return bool(target) and target.conscious() and battle.enemy_in_melee_range(target)

        def missing_hp(target):
            return max(0, target.max_hp() - target.hp()) if target else 0

        def score_heal_target(target, expected_heal, prefer_bonus_action=False):
            if target is None:
                return 0

            target_missing_hp = missing_hp(target)
            if target_missing_hp <= 0 and not target.unconscious():
                return -0.5

            restored_hp = max(1, min(target_missing_hp if target_missing_hp > 0 else expected_heal, expected_heal))
            urgency = 1.0
            if target.unconscious():
                urgency += 3.5
            else:
                hp_ratio = target.hp() / max(1, target.max_hp())
                if hp_ratio <= 0.25:
                    urgency += 2.0
                elif hp_ratio <= 0.5:
                    urgency += 1.0

            if has_melee_pressure(target):
                urgency += 0.5
            if prefer_bonus_action:
                urgency += 0.5

            return (restored_hp / 3.0) * urgency

        def score_support_spell(action):
            spell = getattr(action, 'spell_action', None)
            if spell is None:
                return 0

            spell_name = spell.short_name()
            targets = action_targets(action)

            if spell_name == 'revivify':
                # A fallen ally back in the fight beats almost anything else.
                return 12.0

            if action.avg_damage(battle) < 0 and targets:
                expected_heal = -action.avg_damage(battle) / len(targets)
                bonus = action.casting_time == 'bonus_action'
                scores = [score_heal_target(target, expected_heal, prefer_bonus_action=bonus) for target in targets]
                if len(scores) > 1:
                    return sum(s for s in scores if s > 0)
                return scores[0]

            if spell_name in ('bless', 'guidance', 'resistance', 'shield_of_faith', 'protection_from_poison'):
                score = 0
                for target in targets:
                    if battle.allies(entity, target):
                        if spell_name == 'protection_from_poison' and getattr(target, 'poisoned', lambda: False)():
                            score += 2.5
                            continue
                        if hasattr(target, 'has_effect') and target.has_effect(spell_name):
                            score -= 0.25
                        else:
                            score += 1.0
                            if has_melee_pressure(target):
                                score += 0.5
                if len(enemy_positions) > 0:
                    score -= 0.3
                return score

            if spell_name == 'mage_armor':
                # Value the buff by the AC it actually grants: the higher of
                # (13 + DEX) over the target's current AC. A target that
                # already wears armor or already has Mage Armor gains
                # nothing.
                score = 0
                for target in targets:
                    if not battle.allies(entity, target):
                        continue
                    try:
                        if target.wearing_armor() or target.has_spell_effect('mage_armor'):
                            continue
                        current_ac = target.armor_class()
                        gain = (13 + target.dex_mod()) - current_ac
                    except Exception:
                        continue
                    if gain <= 0:
                        continue
                    # Roughly: each extra AC point avoids ~5% of incoming
                    # attacks over the fight; weighted like other buffs.
                    score += 0.25 * gain * (1.5 if has_melee_pressure(target) else 1.0)
                return score

            return 0

        def score_use_item(action):
            if not isinstance(action, UseItemAction) or action.target_item is None:
                return 0

            item_name = getattr(action.target_item, 'name', None)
            if item_name == 'healing_potion':
                targets = action_targets(action) or [entity]
                return max(score_heal_target(target, expected_heal=7.0) for target in targets) - 0.35
            return 0

        def score_second_wind(action):
            if not isinstance(action, SecondWindAction):
                return 0
            fighter_level = getattr(entity, 'fighter_level', 1)
            expected_heal = 5.5 + fighter_level
            return score_heal_target(entity, expected_heal, prefer_bonus_action=True) + 0.75

        def score_first_aid(action):
            if not isinstance(action, FirstAidAction):
                return 0
            targets = action_targets(action)
            if not targets:
                return 0
            target = targets[0]
            if not battle.allies(entity, target):
                return -2.0
            if target.unconscious() and not target.stable():
                return 5.0
            return -0.5

        def score_lay_on_hands(action):
            if not isinstance(action, LayOnHandsAction):
                return 0
            target = getattr(action, 'target', None)
            if target is None:
                return 0
            if action.mode == 'cure':
                return 3.0 if action.cure_targets else 0
            expected_heal = action.heal_amt or 1
            return score_heal_target(target, expected_heal)

        def score_help(action):
            if not isinstance(action, HelpAction):
                return 0
            targets = action_targets(action)
            if not targets:
                return 0
            target = targets[0]
            if not target.conscious():
                return -1.0
            if battle.allies(entity, target):
                return 1.25 if has_melee_pressure(target) else 0.5
            # Distracting an enemy (Help against an opponent) only matters if
            # an ally is in melee range of that enemy and could capitalize on
            # the granted advantage. A lone NPC distracting a foe wastes its
            # action because no one else attacks the target.
            try:
                target_map = battle.map_for(target)
                allies_in_melee = False
                for nearby in target_map.look(target):
                    if nearby is entity or nearby is target:
                        continue
                    if not getattr(nearby, 'conscious', lambda: False)():
                        continue
                    if not battle.allies(entity, nearby):
                        continue
                    reach = max(5, nearby.melee_distance() if hasattr(nearby, 'melee_distance') else 5)
                    if target_map.distance(nearby, target) <= (reach / target_map.feet_per_grid):
                        allies_in_melee = True
                        break
                if not allies_in_melee:
                    return -0.5
            except Exception:
                return 0
            return 0.9

        def score_control_action(action):
            target = getattr(action, 'target', None)
            if target is None or not battle.opposing(entity, target):
                return 0

            base_score = 0.8
            if isinstance(action, ShoveAction):
                if getattr(action, 'knock_prone', False):
                    if target.prone():
                        base_score -= 0.5
                    elif has_melee_pressure(target):
                        base_score += 0.35
                else:
                    base_score += 0.25
            elif isinstance(action, GrappleAction):
                if target.grappled():
                    base_score -= 0.4
                elif has_melee_pressure(entity):
                    base_score += 0.35
            return base_score

        # Build target-driven movement scores
        def build_move_scores():
            # Guard: if the entity has no map loaded in this battle, skip movement scoring
            if current_map is None:
                return {}, [], None
            scores = {}
            targets = []
            target_kind = None
            # Visible enemies first
            for _, (loc, path) in enemy_positions.items():
                if path is None or len(path) < 2:
                    continue
                targets.append(tuple(loc))
            if targets:
                target_kind = 'enemy'
            # Then investigation spots if no visible enemies
            if not targets and len(investigate_location) > 0:
                targets = list(investigate_location.keys())
                target_kind = 'investigate'
            # If still nothing to go on, head to doors we can potentially open
            if not targets:
                door_adjacents = []
                for obj, pos in current_map.interactable_objects.items():
                    if not isinstance(obj, (DoorObject, TrapDoor)):
                        continue
                    # Consider only closed, visible doors
                    try:
                        is_closed = hasattr(obj, 'closed') and obj.closed()
                    except Exception:
                        is_closed = False
                    if not is_closed:
                        continue
                    if not current_map.can_see(entity, obj):
                        continue
                    dx, dy = pos
                    # Candidate squares where inside_range_for_opening would be true
                    facing = getattr(obj, 'facing', lambda: 'up')()
                    offsets = {
                        'up': [(0, -1), (0, 1)],
                        'down': [(0, 1), (0, -1)],
                        'left': [(-1, 0), (1, 0)],
                        'right': [(1, 0), (-1, 0)]
                    }.get(facing, [(0, -1), (0, 1), (-1, 0), (1, 0)])
                    for ox, oy in offsets:
                        tx, ty = dx + ox, dy + oy
                        # Only consider tiles on the map, passable and placeable
                        if 0 <= tx < current_map.size[0] and 0 <= ty < current_map.size[1]:
                            if current_map.bidirectionally_passable(entity, tx, ty, (dx, dy), battle, allow_squeeze=False) and \
                               current_map.placeable(entity, tx, ty, battle, squeeze=False):
                                door_adjacents.append((tx, ty))
                # Deduplicate
                if door_adjacents:
                    targets = list({t for t in door_adjacents})
                    target_kind = 'door'

            # Precompute path to each target and score the first step towards the closest one
            if not targets:
                return scores, targets, target_kind

            ex, ey = current_map.position_of(entity)
            path_compute = PathCompute(battle, current_map, entity, ignore_opposing=True)
            # Compute to multiple destinations
            paths = path_compute.compute_paths_to_multiple_destinations(ex, ey, targets)
            for dest, path in paths.items():
                if not path or len(path) < 2:
                    continue
                first_step = tuple(path[1])
                distance = len(path)
                # Prefer shorter paths
                base = 1.0 / max(1, distance)
                # Exploration bonus: prefer unvisited squares
                if first_step not in visited_location:
                    base += 0.1
                # Age-based investigate boost
                if dest in investigate_location:
                    base += 0.2 + 0.05 * investigate_location[dest].get('age', 0)
                scores[first_step] = max(scores.get(first_step, 0), base)
            return scores, targets, target_kind

        move_square_score, move_targets, move_target_kind = build_move_scores()

        def progress_score_for(position_key):
            if not move_targets:
                return 0

            ex, ey = current_map.position_of(entity)
            path_compute = PathCompute(battle, current_map, entity, ignore_opposing=True)
            current_paths = path_compute.compute_paths_to_multiple_destinations(ex, ey, move_targets)
            destination_paths = path_compute.compute_paths_to_multiple_destinations(position_key[0], position_key[1], move_targets)

            current_lengths = [len(path) - 1 for path in current_paths.values() if path]
            destination_lengths = [len(path) - 1 for path in destination_paths.values() if path]
            if not current_lengths or not destination_lengths:
                return 0

            progress = min(current_lengths) - min(destination_lengths)
            score = progress * 0.45
            if move_target_kind == 'investigate':
                score += progress * 0.1
            elif move_target_kind == 'door':
                score += progress * 0.05
            elif progress <= 0:
                score -= 0.2
            return score

        def score_interact(action):
            # Favor opening doors when no enemies are visible or target investigation requires it
            if not hasattr(action, 'target') or action.target is None:
                return 0
            target = action.target
            act_name = action.object_action_name() if hasattr(action, 'object_action_name') else None
            score = 0
            if isinstance(target, (DoorObject, TrapDoor)):
                # Opening a closed door is valuable for exploration or chasing last-known positions
                if act_name == 'open' or act_name == 'unlock' or act_name == 'lockpick':
                    score = 0.6
                    # If we have investigate targets on the other side (rough heuristic: door blocks LOS now)
                    if len(enemy_positions) == 0 and len(investigate_location) > 0:
                        score += 0.3
            else:
                # Non-door interactions (loot, etc.) are low priority during active combat
                if len(enemy_positions) > 0:
                    score = -1.0  # strongly deprioritize when enemies are visible
            return score

        sorted_actions = []
        for action in available_actions:
            if isinstance(action, AttackAction) or isinstance(action, SpellAction):
                if isinstance(action, SpellAction):
                    support_score = score_support_spell(action)
                    if support_score != 0:
                        sorted_actions.append((action, support_score))
                        continue
                if isinstance(action, AttackAction):
                    base_score = action.ai_value(battle)
                else:
                    base_score = action.compute_hit_probability(battle) * action.avg_damage(battle)
                sorted_actions.append((action, base_score))
            elif action.action_type == 'speak':
                # Speaking costs nothing, so it would otherwise be picked forever.
                continue
            elif action.action_type in ('summon_creatures', 'npc_area_ability'):
                sorted_actions.append((action, action.ai_value(battle, len(enemy_positions))))
            elif action.action_type == 'dismiss_summons':
                continue
            elif action.action_type == 'drop_grapple':
                # Pointless releases are handled by grapple_release_action();
                # keep holding conscious enemies otherwise.
                continue
            elif isinstance(action, MoveAction):
                if not action.move_path or len(action.move_path) < 2:
                    sorted_actions.append((action, -2.0))
                    continue
                new_position = action.move_path[-1]
                position_key = (new_position[0], new_position[1])
                score = move_square_score.get(position_key, 0)
                score += progress_score_for(position_key)

                if position_key in recent_destinations:
                    recency = len(recent_destinations) - recent_destinations.index(position_key)
                    score -= 0.75 + (0.2 * recency)

                if position_key in visited_location:
                    score -= 0.15

                # avoid opportunity attacks
                opportunity_list = retrieve_opportunity_attacks(entity, action.move_path, battle)
                if len(opportunity_list) > 0:
                    # Strongly deprioritize; keep as last resort if truly stuck
                    score -= 1.0

                sorted_actions.append((action, score))
            elif isinstance(action, SecondWindAction):
                sorted_actions.append((action, score_second_wind(action)))
            elif isinstance(action, UseItemAction):
                sorted_actions.append((action, score_use_item(action)))
            elif isinstance(action, FirstAidAction):
                sorted_actions.append((action, score_first_aid(action)))
            elif isinstance(action, LayOnHandsAction):
                sorted_actions.append((action, score_lay_on_hands(action)))
            elif isinstance(action, HelpAction):
                sorted_actions.append((action, score_help(action)))
            elif isinstance(action, (ShoveAction, GrappleAction)):
                sorted_actions.append((action, score_control_action(action)))
            elif action.action_type == 'interact':
                sorted_actions.append((action, score_interact(action)))
            elif action.action_type == 'look':
                # Look is useful when we can't see anyone
                score = 0.3 if len(enemy_positions) == 0 else 0.0
                sorted_actions.append((action, score))
            elif action.action_type == 'post_attack_teleport':
                sorted_actions.append((action, action.ai_value(battle)))
            elif action.action_type == 'break_free':
                sorted_actions.append((action, action.ai_value(battle)))
            elif action.action_type in ('dash', 'disengage', 'dodge', 'hide',
                                        'dash_bonus', 'disengage_bonus', 'dodge_bonus', 'hide_bonus'):
                if action.action_type in ('hide', 'hide_bonus'):
                    # Hide has real combat value (attacks against the hider
                    # get disadvantage; the hider's next attack has
                    # advantage), but it auto-fails in the clear sight of a
                    # foe (2014) or without cover (2024). Score it so
                    # Cunning Action / Nimble Escape goblins actually hide
                    # instead of tying at zero with the other bonus options.
                    score = self._score_hide(entity, battle, current_map, enemy_positions)
                elif action.action_type in ('dash', 'disengage', 'dodge',
                                            'dash_bonus', 'disengage_bonus', 'dodge_bonus'):
                    # Mild default value; will be preferred only when other options are poor
                    score = 0.1
                else:
                    score = 0.0
                sorted_actions.append((action, score))
            else:
                sorted_actions.append((action, 0))

        # Sort by score desc
        sorted_actions.sort(key=lambda a: a[1], reverse=True)
        if self.explain:
            self.last_explanation = [
                _choice_summary(action, score) for action, score in sorted_actions[:3]
            ]
        # Age investigation markers to decay/boost choices over time
        for k in list(investigate_location.keys()):
            investigate_location[k]['age'] = investigate_location[k].get('age', 0) + 1
        return sorted_actions


def _choice_summary(action, score):
    """One explained alternative: action type, target label, score."""
    try:
        numeric = round(float(score), 3)
    except (TypeError, ValueError):
        numeric = 0.0
    return {
        'action': getattr(action, 'action_type', '') or '',
        'target': _explain_target(getattr(action, 'target', None)),
        'score': numeric,
    }


def _explain_target(target) -> str:
    if target is None:
        return ''
    if hasattr(target, 'name'):
        return str(target.name)
    if isinstance(target, (list, tuple)):
        if len(target) == 2 and all(isinstance(v, (int, float)) for v in target):
            return f"{int(target[0])},{int(target[1])}"
        names = [_explain_target(item) for item in target]
        return ",".join(name for name in names if name)
    return ''
