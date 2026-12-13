from itertools import combinations, combinations_with_replacement, product
from natural20.action import Action
from natural20.actions.spell_action import SpellAction
from natural20.utils.movement import compute_actual_moves, pass_through_creature_run
from natural20.map_renderer import MapRenderer
import pdb


def _tile_has_avoidable_hazard(map, entity, x, y):
    """Return True if (x, y) holds a visible chasm or lava pool and ``entity``
    cannot fly.

    Used to keep the movement autobuilder from offering single-step moves that
    would dump a non-flying creature straight into a known pit or into lava.
    """
    if entity is not None:
        is_flying = getattr(entity, 'is_flying', None)
        if callable(is_flying):
            try:
                if is_flying():
                    return False
            except Exception:
                pass
    # Lazy import to avoid a circular import via item_library -> action_builder.
    from natural20.item_library.chasm import Chasm
    from natural20.item_library.lava_tile import LavaTile
    try:
        objs = map.objects_at(x, y, reveal_concealed=False)
    except TypeError:
        try:
            objs = map.objects_at(x, y)
        except Exception:
            return False
    except Exception:
        return False
    for obj in objs:
        if isinstance(obj, (Chasm, LavaTile)) and not obj.concealed():
            return True
    return False

def acquire_targets(param, entity, battle, map=None):
    """
    Acquire all possible targets based on the target_types in `param`,
    filtering by line-of-sight and range if applicable.
    """
    if battle and map is None:
        map = battle.map_for(entity)

    spell_range = param.get("range", 0)
    possible_targets = set()

    # Helper function to filter by range & visibility if we have a valid map.
    def in_range_and_visible(targets):
        if not map or spell_range <= 0:
            return {t for t in targets if t.allow_targeting()}
        visible = set()
        stack = getattr(map, 'map_stack', None) if map else None
        for t in targets:
            if not t.allow_targeting() or t.concealed():
                continue
            if battle:
                if not battle.can_see(entity, t):
                    continue
                caster_map = battle.map_for(entity)
                target_map = battle.map_for(t)
                if stack is not None and caster_map and target_map and caster_map is not target_map:
                    from natural20.map_stack_targeting import stack_entity_distance_ft
                    dist_ft = stack_entity_distance_ft(
                        stack, entity, caster_map, t, target_map,
                        feet_per_grid=caster_map.feet_per_grid,
                    )
                    if dist_ft > spell_range:
                        continue
                elif caster_map and battle.map_for(t):
                    if caster_map.distance(entity, t) * caster_map.feet_per_grid > spell_range:
                        continue
            elif not map.can_see(entity, t):
                continue
            elif map.distance(entity, t) * map.feet_per_grid > spell_range:
                continue
            visible.add(t)
        return visible

    target_types = param.get("target_types", ['enemies'])

    # Optional heuristic for spells: prefer enemies when available.
    prefer_enemies = bool(param.get("prefer_enemies", False))
    if prefer_enemies and battle and "enemies" in target_types:
        enemies = battle.opponents_of(entity)
        enemy_targets = in_range_and_visible(enemies)
        if enemy_targets:
            return enemy_targets

    # Handle multiple target types in a single param (if needed).
    # If your logic only ever expects one target type per param, 
    # just switch these to if/elif/else blocks accordingly.
    if "enemies" in target_types:
        enemies = battle.opponents_of(entity) if battle else []
        possible_targets |= in_range_and_visible(enemies)

    if "objects" in target_types:
        objects = map.objects_near(entity) if map else []
        possible_targets |= in_range_and_visible(objects)

    if "allies" in target_types:
        if battle:
            allies = battle.allies_of(entity)
        else:
            # If no battle is present, but a map is provided:
            allies = map.entities.keys() if map else []
        possible_targets |= in_range_and_visible(allies)

    if "unconscious_targets" in target_types:
        if battle:
            # SRD 5.2.1 p. 18: First Aid stabilizes "a creature with 0 Hit
            # Points", not a sleeper (see FirstAidAction.unconscious_targets).
            unconscious_targets = [
                target for target in battle.entities.keys()
                if target.unconscious() and target.hp() <= 0
                and not target.stable() and not target.dead()
            ]
        else:
            unconscious_targets = []
        possible_targets |= in_range_and_visible(unconscious_targets)

    if "self" in target_types:
        possible_targets.add(entity)

    if param.get("exclude_self", False):
        possible_targets = {target for target in possible_targets if target != entity}

    if param.get("candidates") is not None:
        allowed = set(param["candidates"])
        possible_targets = {target for target in possible_targets if target in allowed}

    if param.get("require_humanoid"):
        possible_targets = {
            target for target in possible_targets
            if getattr(target, 'humanoid', lambda: False)()
        }

    def _races(target):
        race = (getattr(target, 'properties', None) or {}).get('race') or []
        return [race] if isinstance(race, str) else race

    required_races = set(param.get("require_races") or [])
    if required_races:
        possible_targets = {
            target for target in possible_targets
            if required_races.intersection(_races(target))
        }

    excluded_statuses = set(param.get("exclude_statuses") or [])
    if excluded_statuses:
        possible_targets = {
            target for target in possible_targets
            if not excluded_statuses.intersection(getattr(target, 'statuses', None) or [])
        }

    excluded_races = set(param.get("exclude_races") or [])
    if excluded_races:
        possible_targets = {
            target for target in possible_targets
            if not excluded_races.intersection(_races(target))
        }

    return possible_targets

def optimize_conal_targets(position_choices, entity, battle, map, range_cone):
    """
    Optimize the target choices for a cone spell.
    """
    selected_positions = []
    best_position = None
    best_score = 1
    entity_position = map.position_of(entity)
    aware = _awareness(entity, battle)
    for i, position in enumerate(position_choices):
        squares = map.squares_in_cone(entity_position, position, range_cone, require_los=True)
        if len(squares) > 0:
            score = _score_squares(squares, entity, battle, map, aware)
            if score >= best_score:
                best_score = score
                best_position = i
    if best_position is not None:
        selected_positions.append(position_choices[best_position])
    return selected_positions

def _optimize_cube_targets(position_choices, entity, battle, map, size_squares):
    selected_positions = []
    best_position = None
    best_score = 1
    entity_position = map.position_of(entity)
    aware = _awareness(entity, battle)
    for i, position in enumerate(position_choices):
        squares = map.squares_in_adjacent_cube(entity_position, tuple(position), size_squares)
        if len(squares) > 0:
            score = _score_squares(squares, entity, battle, map, aware)
            if score >= best_score:
                best_score = score
                best_position = i
    if best_position is not None:
        selected_positions.append(position_choices[best_position])
    return selected_positions

def _awareness(entity, battle):
    """Enemies the caster can see, squares where it senses an unseen one (with
    confidence weights), and its allies. AoE placement must not use the true
    position of a hidden foe."""
    opponents = battle.opponents_of(entity)
    allies = set(battle.allies_of(entity))
    ally_uids = {a.entity_uid for a in allies}
    seen = {e for e in opponents if battle.can_see(entity, e)}
    sensed = {}
    try:
        from natural20.utils.unseen_targets import sensed_creatures, CONFIDENCE, KIND_LAST_KNOWN
        sensed = {tuple(entry['pos']): CONFIDENCE.get(entry.get('kind'), 0.35)
                  for entry in sensed_creatures(battle, entity)
                  if entry.get('uid') not in ally_uids
                  # Stale "last known" squares only count for their
                  # confidence: the creature may have moved on.
                  }
    except Exception:
        sensed = {}
    return seen, sensed, allies


def _score_squares(squares, entity, battle, map, aware=None, center=None):
    seen, sensed, allies = aware if aware is not None else _awareness(entity, battle)
    score = 0
    for sx, sy in squares:
        if center is not None:
            # A creature with no line of effect from the area's center is in
            # total cover from the burst: it never counts for placement.
            try:
                if map.line_of_sight(center[0], center[1], sx, sy) is None:
                    continue
            except Exception:
                continue
        weight = sensed.get((sx, sy))
        if weight is not None:
            score += weight
            continue
        ent = map.entity_at(sx, sy)
        if ent is None or (hasattr(ent, 'dead') and ent.dead()):
            continue
        if ent in seen:
            # A downed foe is out of the fight; hitting only those wastes the slot.
            score += 1 if ent.conscious() else 0.5
        elif ent in allies:
            score -= 1
    return score

def _optimize_radius_targets(position_choices, entity, battle, map, radius_ft):
    """Pick the center square that maximizes (enemies - allies) inside a sphere."""
    best_position = None
    best_score = 1
    aware = _awareness(entity, battle)
    for i, position in enumerate(position_choices):
        squares = map.squares_in_radius(tuple(position), radius_ft)
        score = _score_squares(squares, entity, battle, map, aware, center=tuple(position))
        if score >= best_score:
            best_score = score
            best_position = i
    return [position_choices[best_position]] if best_position is not None else []

def _optimize_line_targets(position_choices, entity, battle, map, length_ft, width_ft):
    best_position = None
    best_score = 1
    entity_position = map.position_of(entity)
    aware = _awareness(entity, battle)
    for i, position in enumerate(position_choices):
        squares = map.squares_in_line(entity_position, tuple(position), length_ft, width_ft)
        score = _score_squares(squares, entity, battle, map, aware)
        if score >= best_score:
            best_score = score
            best_position = i
    return [position_choices[best_position]] if best_position is not None else []

def _rank_auto_pick(targets, mode):
    """Order candidates for an ``auto_pick`` multi-target param.

    ``most_wounded``: creatures missing hit points, lowest HP fraction first
    (downed allies lead); untouched creatures are left out.
    """
    if mode != 'most_wounded':
        return list(targets)

    def missing(t):
        try:
            return t.max_hp() - t.hp()
        except Exception:
            return 0

    def fraction(t):
        try:
            return t.hp() / max(1, t.max_hp())
        except Exception:
            return 1.0

    wounded = [t for t in targets if hasattr(t, 'dead') and not t.dead() and missing(t) > 0]
    return sorted(wounded, key=fraction)


def build_params(session, entity, battle, build_info, map=None, auto_target=True, match=None, is_verbose=False):
    """
    Build a list (parallel to build_info["param"]) containing all possible
    parameter choices for each param in build_info["param"].
    """
    if battle and map is None:
        map = battle.map_for(entity)

    params_list = []

    for param in build_info["param"]:
        param_type = param["type"]

        if isinstance(match, dict):
            _match = match.get(param_type, None)
            # A param missing from the match dict means "no filter for this
            # param" — wrapping the None into [None] would filter every
            # option out (e.g. an un-matched select_choice stage).
            if _match is not None and not isinstance(_match, list):
                _match = [_match]
        else:
            _match = match

        # -----------------------------
        # 1) SELECT SPELL
        # -----------------------------
        if param_type == "select_spell":
            possible_spells = []
            for spell_name in entity.available_spells(battle):
                # Check if the entity can cast the spell
                if SpellAction.can_cast(entity, battle, spell_name):
                    spell_info = session.load_spell(spell_name)
                    possible_spells.append((spell_name, spell_info["level"]))
            if not possible_spells:
                return None

            if _match:
                possible_spells = [spell for spell in possible_spells if spell[0] in _match]

            params_list.append(possible_spells)

        # -----------------------------
        # 2) SELECT ITEM
        # -----------------------------
        elif param_type == "select_item":
            usable_items = [item["name"] for item in entity.usable_items()]
            params_list.append(usable_items)

        # -----------------------------
        # 3) SELECT TARGET
        # -----------------------------
        elif param_type == "select_target":
            possible_targets = acquire_targets(param, entity, battle, map)
            if not possible_targets:
                # No valid targets => entire build fails
                if is_verbose:
                    print(f"Unable to select target, no possible targets. for {entity.name}: {param}")
                    print(MapRenderer(map).render(entity=entity, line_of_sight=True))
                return None

            if _match:
                possible_targets = [target for target in possible_targets if target in _match]

            if is_verbose and len(possible_targets) == 0:
                print(f"Unable to select target, possible targets: {possible_targets}")

            selected_target_combinations = []
            total_targets = param.get("num", 1)
            min_targets = param.get("min", total_targets)
            max_targets = param.get("max", total_targets)
            allow_retarget = param.get("allow_retarget", False)

            combo_func = (
                combinations_with_replacement if allow_retarget else combinations
            )

            if param.get("auto_pick") and total_targets > 1:
                # "Up to N creatures": one combination of the best candidates
                # instead of every subset.
                ranked = _rank_auto_pick(possible_targets, param["auto_pick"])
                if ranked:
                    params_list.append([tuple(ranked[:max_targets])])
                    continue
                return None

            # Generate all combinations of targets from min to max count
            for n in range(min_targets, max_targets + 1):
                for combo in combo_func(possible_targets, n):
                    # If only 1 target, flatten the tuple
                    if total_targets == 1:
                        selected_target_combinations.append(combo[0])
                    else:
                        selected_target_combinations.append(combo)

            params_list.append(selected_target_combinations)

        # -----------------------------
        # 4) MOVEMENT
        # -----------------------------
        elif param_type == "movement":
            if not map:
                # Cannot determine movement without a map
                return None

            cur_x, cur_y = map.position_of(entity)
            selected_movement_options = []

            # Check all 8 directions (3x3 grid minus the center)
            for dx in range(-1, 2):
                for dy in range(-1, 2):
                    if dx == 0 and dy == 0:
                        continue

                    new_x = cur_x + dx
                    new_y = cur_y + dy
                    if (map.bidirectionally_passable(entity, new_x, new_y, (cur_x, cur_y), battle, allow_squeeze=False)
                            and map.placeable(entity, new_x, new_y, battle, squeeze=False)):

                        if _match and [new_x, new_y] not in _match:
                            continue

                        # Don't offer one-step moves that would walk a
                        # non-flying creature into a visible chasm. Path
                        # planning already filters this for longer paths but
                        # the movement autobuilder enumerates raw neighbours.
                        if (not _match) and _tile_has_avoidable_hazard(map, entity, new_x, new_y):
                            continue
                        chosen_path = [[cur_x, cur_y], [new_x, new_y]]
                        max_moves = entity.available_movement(battle) // 5
                        
                        movement_result = compute_actual_moves(
                            entity, chosen_path, map, battle, max_moves
                        )

                        # We only add this option if movement is actually possible
                        shortest_path = movement_result.movement
                        if len(shortest_path) > 1:
                            # The second element ([]) might be for additional param data
                            selected_movement_options.append([shortest_path, []])
                    elif (map.bidirectionally_passable(entity, new_x, new_y, (cur_x, cur_y), battle, allow_squeeze=False)
                            and map.passable_through(entity, new_x, new_y, battle)):
                        # Step blocked only by a creature (corpse, ally,
                        # downed foe): the SRD lets you pass through a
                        # creature's square, so offer the path that crosses
                        # the whole run of occupied squares and ends beyond
                        # it — straight or diagonal, one body or several in
                        # a row (issue #6 item 50, Nov-23 report item 6).
                        end_square = pass_through_creature_run(
                            entity, map, battle, cur_x, cur_y, dx, dy,
                            max(2, entity.available_movement(battle)
                                // map.feet_per_grid))
                        if end_square and (not _match or list(end_square) in _match):
                            through_path = [[cur_x, cur_y]]
                            walk_x, walk_y = cur_x, cur_y
                            while (walk_x, walk_y) != tuple(end_square):
                                walk_x, walk_y = walk_x + dx, walk_y + dy
                                through_path.append([walk_x, walk_y])
                            movement_result = compute_actual_moves(
                                entity, through_path, map, battle,
                                entity.available_movement(battle) // 5)
                            if (len(movement_result.movement) > 1
                                    and movement_result.impediment is None
                                    and len(movement_result.movement) == len(through_path)):
                                selected_movement_options.append([movement_result.movement, []])

            params_list.append(selected_movement_options)

        # -----------------------------
        # 5) SELECT OBJECT
        # -----------------------------
        elif param_type == "select_object":
            possible_objects = []
            if map:
                nearby_objects = map.objects_near(entity)
                # ``objects_near`` may include adjacent creatures; only map/object
                # types implement ``interactable``.
                for obj in nearby_objects:
                    ig = getattr(obj, 'interactable', None)
                    if not callable(ig):
                        continue
                    try:
                        ok = ig(entity)
                    except TypeError:
                        try:
                            ok = ig()
                        except Exception:
                            ok = False
                    except Exception:
                        ok = False
                    if ok:
                        possible_objects.append(obj)

                if _match:
                    possible_objects = [obj for obj in possible_objects if obj in match]
                    if is_verbose and not possible_objects:
                        print(f"No interactable objects matching {_match} found nearby.")

                params_list.append(possible_objects)
            else:
                if is_verbose:
                    print("No map found for object selection.")
                return None

        # -----------------------------
        # 6) INTERACT
        # -----------------------------
        elif param_type == "interact":
            object = param["target"]
            interaction_actions = object.available_interactions(entity, battle, admin = entity.is_admin)
            _interaction_actions = []
            for k, v in interaction_actions.items():
                _interaction_actions.append([k, v])

            if _match:
                _interaction_actions = [ action for action in _interaction_actions if action[0] in _match]

            params_list.append(_interaction_actions)
        elif param_type == "select_weapon":
            if hasattr(entity, 'attack_options'):
                _usable_weapons = entity.attack_options(battle)
                if _match:
                    usable_weapons = [ weapon for weapon in _usable_weapons if weapon['name'].lower() in _match]
                else:
                    usable_weapons = _usable_weapons
            else:
                _usable_weapons = entity.equipped_weapons(session)
                if _match:
                    usable_weapons = [weapon for weapon in _usable_weapons if weapon in _match]
                else:
                    usable_weapons = _usable_weapons

            if is_verbose and not usable_weapons:
                print(f"Unable to select weapons {_usable_weapons}")

            params_list.append(usable_weapons)
        elif param_type == "select_choice":
            choice_options = []
            for choice in param["choices"]:
                if _match and choice[1] not in _match:
                    continue
                # ``next`` handlers take the choice value, as the web UI sends it.
                if isinstance(choice, (list, tuple)) and len(choice) == 2:
                    choice = choice[1]
                choice_options.append(choice)
            # Optional add-ons listed best-first: AI builds take the first only
            # instead of multiplying every option by every choice.
            if param.get('ai_first_only') and not _match:
                choice_options = choice_options[:1]
            if not choice_options:
                if is_verbose:
                    print(f"No matching choices for {entity.name}")
                return None
            params_list.append(choice_options)
        elif param_type == "select_items":
            return None
        elif param_type == 'select_empty_space':
            # select adjacent empty space
            if not map:
                if is_verbose:
                    print(f"No map found for {entity.name}")
                return None
            cur_x, cur_y = map.position_of(entity)
            selected_movement_options = []

            # Check all 8 directions (3x3 grid minus the center)
            position_choices = []
            _range = param.get("range", 5) // 5
            require_los = param.get("require_los", True)
            x_lo, x_hi = max(0, cur_x - _range), min(map.size[0] - 1, cur_x + _range)
            y_lo, y_hi = max(0, cur_y - _range), min(map.size[1] - 1, cur_y + _range)

            for new_x in range(x_lo, x_hi + 1):
                for new_y in range(y_lo, y_hi + 1):
                    if new_x == cur_x and new_y == cur_y:
                        continue

                    if (map.passable(entity, new_x, new_y, battle, allow_squeeze=False)
                        and (not require_los or map.can_see_square(entity, (new_x, new_y)))
                            and map.placeable(entity, new_x, new_y, battle, squeeze=False)):
                        if match and [new_x, new_y] not in match:
                            continue

                        position_choices.append([new_x, new_y])
            max_choices = param.get("max_choices")
            if not match and max_choices and len(position_choices) > int(max_choices):
                stride = len(position_choices) / float(max_choices)
                position_choices = [position_choices[int(i * stride)] for i in range(int(max_choices))]
            params_list.append(position_choices)
            if len(position_choices)==0:
                if is_verbose:
                    print(f"No valid empty space found for {entity.name} from {params_list}")
                return None
        elif param_type == "select_cone":
            if not map:
                if is_verbose:
                    print(f"No map found for {entity.name}")
                return None
            _range = param.get("range", 5) // map.feet_per_grid
            require_los = param.get("require_los", False)
            # generate the border 5x5 squares around the entity
            cur_x, cur_y = map.position_of(entity)
            position_choices = []
            for dx in range(-2, 3):
                for dy in range(-2, 3):
                    if abs(dx) == 1 or abs(dy) == 1:
                        continue

                    if dx == 0 and dy == 0:
                        continue

                    if cur_x + dx < 0 or cur_x + dx > map.size[0] - 1:
                        continue

                    if cur_y + dy < 0 or cur_y + dy > map.size[1] - 1:
                        continue

                    squares = map.squares_in_cone((cur_x, cur_y), (cur_x + dx, cur_y + dy), _range, require_los=require_los)

                    if len(squares) == 0:
                        continue

                    position_choices.append([cur_x + dx, cur_y + dy])

            if len(position_choices) > 0 and auto_target:
                position_choices = optimize_conal_targets(position_choices, entity, battle, map, _range)

            params_list.append(position_choices)
        elif param_type == "select_cube":
            if not map:
                if is_verbose:
                    print(f"No map found for {entity.name}")
                return None
            size_squares = param.get("range", 15) // map.feet_per_grid
            cur_x, cur_y = map.position_of(entity)
            position_choices = []
            # Check the 4 cardinal + 4 diagonal adjacent squares as direction targets
            for dx in range(-1, 2):
                for dy in range(-1, 2):
                    if dx == 0 and dy == 0:
                        continue
                    dir_x, dir_y = cur_x + dx, cur_y + dy
                    if dir_x < 0 or dir_x >= map.size[0]:
                        continue
                    if dir_y < 0 or dir_y >= map.size[1]:
                        continue
                    squares = map.squares_in_adjacent_cube((cur_x, cur_y), (dir_x, dir_y), size_squares)
                    if len(squares) == 0:
                        continue
                    position_choices.append([dir_x, dir_y])

            if len(position_choices) > 0 and auto_target:
                # Reuse cone optimizer — it scores by counting enemies/allies in the AoE
                position_choices = _optimize_cube_targets(position_choices, entity, battle, map, size_squares)

            params_list.append(position_choices)
        elif param_type == "select_radius":
            # Sphere AoE centered on a chosen square within range.
            if not map:
                if is_verbose:
                    print(f"No map found for {entity.name}")
                return None
            spell_range_ft = param.get("range", 60)
            radius_ft = param.get("radius", 20)
            require_los = param.get("require_los", False)
            cur_x, cur_y = param.get("origin") or map.position_of(entity)
            max_squares = max(0, int(spell_range_ft) // map.feet_per_grid)
            position_choices = []
            for dx in range(-max_squares, max_squares + 1):
                for dy in range(-max_squares, max_squares + 1):
                    nx, ny = cur_x + dx, cur_y + dy
                    if nx < 0 or ny < 0 or nx >= map.size[0] or ny >= map.size[1]:
                        continue
                    # Chebyshev distance in squares
                    if max(abs(dx), abs(dy)) > max_squares:
                        continue
                    if require_los and not map.line_of_sight(cur_x, cur_y, nx, ny,
                                                             passability_mode=True, inclusive=True):
                        continue
                    # A match list can mix kinds (spell slug, menu choice,
                    # slider size...): only coordinate entries constrain
                    # position choices.
                    _coord_match = [m for m in (_match or ())
                                    if isinstance(m, (list, tuple)) and len(m) == 2]
                    if _coord_match and [nx, ny] not in _coord_match:
                        continue
                    position_choices.append([nx, ny])
            if len(position_choices) > 0 and auto_target and battle:
                position_choices = _optimize_radius_targets(position_choices, entity, battle, map, radius_ft)
            params_list.append(position_choices)
        elif param_type == "select_square":
            # Square AoE centered on a chosen square within range.
            if not map:
                if is_verbose:
                    print(f"No map found for {entity.name}")
                return None
            spell_range_ft = param.get("range", 60)
            require_los = param.get("require_los", False)
            corpse_criteria = None
            if param.get("require_corpse"):
                from natural20.utils.corpses import corpse_criteria_from_param, corpses_at
                corpse_criteria = corpse_criteria_from_param(param)
            cur_x, cur_y = map.position_of(entity)
            max_squares = max(0, int(spell_range_ft) // map.feet_per_grid)
            position_choices = []
            for dx in range(-max_squares, max_squares + 1):
                for dy in range(-max_squares, max_squares + 1):
                    nx, ny = cur_x + dx, cur_y + dy
                    if nx < 0 or ny < 0 or nx >= map.size[0] or ny >= map.size[1]:
                        continue
                    if max(abs(dx), abs(dy)) > max_squares:
                        continue
                    if require_los and not map.line_of_sight(cur_x, cur_y, nx, ny,
                                                             passability_mode=True, inclusive=True):
                        continue
                    # Only coordinate entries in a mixed match list constrain
                    # position choices (spell slug / choice / size entries
                    # live in the same flat list).
                    _coord_match = [m for m in (_match or ())
                                    if isinstance(m, (list, tuple)) and len(m) == 2]
                    if _coord_match and [nx, ny] not in _coord_match:
                        continue
                    if corpse_criteria is not None:
                        found = corpses_at(map, nx, ny, **corpse_criteria)
                        if param.get("corpse_allies_only"):
                            from natural20.utils.corpses import ally_corpses_only
                            found = ally_corpses_only(found, entity, battle)
                        if not found:
                            continue
                    position_choices.append([nx, ny])
            params_list.append(position_choices)
        elif param_type == "select_line":
            # Line AoE from caster toward a chosen anchor square.
            if not map:
                if is_verbose:
                    print(f"No map found for {entity.name}")
                return None
            length_ft = param.get("range", 30)
            cur_x, cur_y = map.position_of(entity)
            length_squares = max(1, int(length_ft) // map.feet_per_grid)
            position_choices = []
            # 8 cardinal/diagonal anchors at the line's far end.
            for dx, dy in [(1, 0), (-1, 0), (0, 1), (0, -1),
                           (1, 1), (1, -1), (-1, 1), (-1, -1)]:
                ax, ay = cur_x + dx * length_squares, cur_y + dy * length_squares
                ax = max(0, min(map.size[0] - 1, ax))
                ay = max(0, min(map.size[1] - 1, ay))
                if [ax, ay] == [cur_x, cur_y]:
                    continue
                if match and [ax, ay] not in match:
                    continue
                position_choices.append([ax, ay])
            if len(position_choices) > 0 and auto_target and battle:
                position_choices = _optimize_line_targets(
                    position_choices, entity, battle, map,
                    length_ft, param.get("width", 5))
            params_list.append(position_choices)
        elif param_type == "select_emanation":
            # Emanation centered on caster — only choice is "self".
            params_list.append([[None, None]])
        elif param_type == "text_input":
            # Free text (Message cantrip whisper, Sending). The auto-builder
            # has no way to compose prose; use the param's default (None →
            # the spell logs without a message body).
            if _match:
                params_list.append(list(_match) if isinstance(_match, list) else [_match])
            else:
                params_list.append([param.get('default')])
        elif param_type == "select_slider":
            # Numeric size/distance slider (Wall of Force length/radius).
            # Agents can pass a number through match; otherwise use the
            # param's default (usually the SRD maximum).
            if _match:
                options = list(_match) if isinstance(_match, list) else [_match]
            else:
                options = [param.get('default')]
            lo = param.get('min')
            hi = param.get('max')
            bounded = []
            for value in options:
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if lo is not None:
                    number = max(float(lo), number)
                if hi is not None:
                    number = min(float(hi), number)
                if number not in bounded:
                    bounded.append(number)
            params_list.append(bounded or [param.get('default')])
        else:
            raise ValueError(f"Unknown param type: {param_type}")

    return params_list


def autobuild(session, action_class, entity, battle, map=None, auto_target=True, match=None, **opts):
    """
    Orchestrates the building of possible actions by repeatedly calling
    `build_info['next'](...)` with all combinations of parameters
    until the next step is an Action or None.
    """
    # Build the initial set of parameters from the action class
    build_info = opts.get('build_info')
    if build_info is None:
        build_info = action_class.build(session, entity)
    previous_builds = [build_info]
    next_builds = []
    is_verbose = opts.get("verbose", False)
    if map is None and battle:
        map = battle.map_for(entity)

    while any(isinstance(item, dict) for item in previous_builds):
        next_builds.clear()

        for current_info in previous_builds:
            # If it's already an Action or None, just carry it forward
            if isinstance(current_info, Action) or current_info is None:
                next_builds.append(current_info)
                continue

            # Build a list of possible parameter options
            possible_params = build_params(session, entity, battle, current_info, map=map, auto_target=auto_target, match=match, is_verbose=is_verbose)

            if possible_params is None:
                if is_verbose:
                    print(f"Failed to build parameters for {current_info}")
                # If we can't build any parameters, we append None
                # to represent a failed/invalid build path
                next_builds.append(None)
                continue

            # For each combination of parameter choices, call `current_info['next']`
            # Instead of a custom permutator, use itertools.product
            for choice_combo in product(*possible_params):
                result = current_info["next"](*choice_combo)
                next_builds.append(result)

        # Prepare for the next iteration
        previous_builds = next_builds[:]

    # Remove any None values which represent invalid/failed builds
    final_actions = [act for act in previous_builds if act is not None]
    return [act for act in final_actions
            if not _npc_attack_target_blocked(act) and not _charm_blocks_harmful_target(act)]


def _charm_blocks_harmful_target(action) -> bool:
    """Drop options that would attack / harmfully target a creature's charmer.

    Weapon attacks are covered by ``attack_target_issue``; this also catches
    SpellAction (Sacred Flame, etc.) and other harmful actions autobuild emits.
    """
    source = getattr(action, 'source', None)
    if source is None:
        return False
    try:
        from natural20.utils.friendly_fire import is_harmful
        from natural20.utils.monster_traits import action_targets_charmer
        if not is_harmful(action):
            return False
        return action_targets_charmer(source, action)
    except Exception:
        return False


def _npc_attack_target_blocked(action) -> bool:
    """NPC attacks with ``target_if`` / ``target_creature_types`` (e.g. a
    vampire's Bite) may only be aimed at targets that satisfy them."""
    npc_action = getattr(action, 'npc_action', None)
    target = getattr(action, 'target', None)
    if not isinstance(npc_action, dict) or target is None or not hasattr(target, 'entity_uid'):
        return False
    from natural20.utils.monster_traits import attack_target_issue
    try:
        return attack_target_issue(action.source, target, npc_action) is not None
    except Exception:
        return False
