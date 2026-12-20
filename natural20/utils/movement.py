from natural20.entity import Entity
from natural20.utils.grappling import drag_penalty
import json
import pdb

class Movement:
    def __init__(self, movement, original_budget, acrobatics_check_locations, athletics_check_locations, jump_locations, jump_start_locations, land_locations, jump_budget, budget, impediment):
        self.jump_start_locations = jump_start_locations
        self.athletics_check_locations = athletics_check_locations
        self.jump_locations = jump_locations
        self.land_locations = land_locations
        self.jump_budget = jump_budget
        self.movement = movement
        self.original_budget = original_budget
        self.acrobatics_check_locations = acrobatics_check_locations
        self.impediment = impediment
        self.budget = budget

    def __str__(self) -> str:
        return f"Movement: {self.movement} budget: {self.budget} jump_budget: {self.jump_budget} original_budget: {self.original_budget}"

    @staticmethod
    def empty():
        return Movement([], 0, [], [], [], [], [], 0, 0, None)

    @property
    def cost(self):
        return self.original_budget - self.budget

    def to_json(self):
        return json.dumps(self.__dict__)

    def to_dict(self):
        # Convert the object to a dictionary
        return {
            "jump_start_locations": self.jump_start_locations,
            "athletics_check_locations": self.athletics_check_locations,
            "jump_locations": self.jump_locations,
            "land_locations": self.land_locations,
            "jump_budget": self.jump_budget,
            "movement": self.movement,
            "original_budget": self.original_budget,
            "acrobatics_check_locations": self.acrobatics_check_locations,
            "impediment": self.impediment,
            "budget": self.budget
        }    

    @staticmethod
    def from_json(json_str):
        data = json.loads(json_str)
        return Movement(**data)

def valid_move_path(entity: Entity, path: list, battle, map, test_placement=True, manual_jump=None):
    return path == compute_actual_moves(entity, path, map, battle, entity.available_movement(battle) / map.feet_per_grid,
                                        test_placement=test_placement, manual_jump=manual_jump).movement


def simplify_path(path):
    """Remove backtracking/oscillation from a movement path.

    Walks the path and removes cycles: if a square appears more than once,
    the earlier segment that loops back is collapsed.  The result is the
    shortest non-repeating sub-path that still starts at path[0] and ends
    at the furthest unique destination.

    Example::

        simplify_path([[0,4],[0,3],[0,2],[1,2],[0,2],[1,2]])
        # => [[0,4],[0,3],[0,2],[1,2]]
    """
    if not path or len(path) <= 1:
        return path

    # Walk forward, tracking first occurrence of each square.
    # When we revisit a square, drop everything from the first occurrence onward
    # and restart from that square (keeping the prefix before the loop).
    seen = {}  # tuple(pos) -> index in result
    result = []
    for pos in path:
        key = tuple(pos)
        if key in seen:
            # Trim result back to (and including) the first occurrence
            result = result[:seen[key] + 1]
            # Rebuild seen index for trimmed result
            seen = {tuple(r): i for i, r in enumerate(result)}
        else:
            seen[key] = len(result)
            result.append(list(pos))
    return result


def diagonal_corners_open(entity, map, battle, origin, dest) -> bool:
    """A diagonal step may not cross the corner of a wall or other terrain.

    Both orthogonal shoulder squares have to be open terrain (SRD 5.2.1
    "Playing on a Grid"). A creature standing on a shoulder is not a wall.
    Orthogonal steps are always clear.
    """
    try:
        x, y = int(origin[0]), int(origin[1])
        nx, ny = int(dest[0]), int(dest[1])
    except (TypeError, ValueError, IndexError):
        return True
    dx, dy = nx - x, ny - y
    if abs(dx) != 1 or abs(dy) != 1:
        return True
    for fx, fy in ((x + dx, y), (x, y + dy)):
        if not map.bidirectionally_passable(entity, fx, fy, (x, y), battle,
                                            allow_squeeze=False, ignore_opposing=True):
            return False
        if not map.placeable(entity, fx, fy, battle, squeeze=False, ignore_creature_occupants=True):
            return False
    return True


def requires_squeeze(entity: Entity, pos_x, pos_y, map, battle=None):
    if entity is None or entity.token_size() <= 1:
        return False
    return (
        not map.passable(entity, pos_x, pos_y, battle=None, allow_squeeze=False)
        and map.passable(entity, pos_x, pos_y, battle, allow_squeeze=True)
    )


def pass_through_creature_run(entity, map, battle, cur_x, cur_y, dx, dy, max_steps):
    """Walk the ray from (cur_x, cur_y) in direction (dx, dy) across a run
    of consecutive squares blocked ONLY by creatures you may move through
    (allies, downed or dead creatures, corpses), and return the square just
    beyond the run — or None when the ray does not open onto a placeable
    square within *max_steps*.

    SRD "Move Around Other Creatures": you can move through a nonhostile
    creature's square, and a hostile square only when it is prone or
    incapacitated — you just can't END the move in a live creature's
    square. One creature in the way used to be handled, but two allies in a
    row (or a diagonal line of bodies) still stranded the mover (Nov-23
    report item 6). Diagonal steps keep the corner rule for terrain
    (creatures are not walls, issue #6 item 47).
    """
    x, y = cur_x, cur_y
    steps = 0
    while steps < max_steps:
        nx, ny = x + dx, y + dy
        if nx < 0 or ny < 0 or nx >= map.size[0] or ny >= map.size[1]:
            return None
        if dx != 0 and dy != 0:
            # Corner rule for this diagonal step: terrain (and objects) on
            # both flanks must be open. Occupying creatures do not count.
            blocked = False
            for fx, fy in ((x + dx, y), (x, y + dy)):
                if not map.placeable(entity, fx, fy, battle, squeeze=False,
                                     ignore_creature_occupants=True):
                    blocked = True
                    break
            if blocked:
                return None
        if not map.bidirectionally_passable(entity, nx, ny, (x, y), battle,
                                            allow_squeeze=False):
            return None
        if map.placeable(entity, nx, ny, battle, squeeze=False):
            # Only useful when at least one creature-blocked square was
            # crossed; otherwise this is the ordinary one-step option.
            return (nx, ny) if steps >= 1 else None
        if not map.passable_through(entity, nx, ny, battle):
            # Terrain/object (or a hostile living body): cannot pass.
            return None
        x, y = nx, ny
        steps += 1
    return None


def compute_actual_moves(entity: Entity, current_moves, map, battle, movement_budget, fixed_movement=False, test_placement=True, manual_jump=None, phb_2024_rules=None):
    if phb_2024_rules is None:
        session = getattr(entity, "session", None)
        ruleset = getattr(session, "ruleset", None) if session is not None else None
        phb_2024_rules = bool(
            ruleset.phb_2024_grapple_move_cost() if ruleset is not None else False
        )
    actual_moves = []
    provisional_moves = []
    jump_budget = int(entity.standing_jump_distance() / map.feet_per_grid)
    running_distance = 1
    jump_distance = 0
    jumped = False
    acrobatics_check_locations = []
    athletics_check_locations = []
    jump_start_locations = []
    land_locations = []
    jump_locations = []
    impediment = None
    original_budget = movement_budget

    for index, m in enumerate(current_moves):
        if len(m) != 2:
            raise Exception('invalid move coordinate')  # assert move correctness

        if index == 0:
            actual_moves.append(m)
            continue
        
        incorporeal_movement = False
        # When this step is a jump segment, allow passing through opposing creatures
        is_jump_step = (not fixed_movement) and (map.jump_required(entity, *m) or (manual_jump and index in manual_jump))
        ignore_opposing = True if is_jump_step else False
        prev_square = current_moves[index - 1]
        if not map.passable(entity, *m, battle, True, prev_square, ignore_opposing, skip_elevation=is_jump_step):
            if entity.class_feature('incorporeal_movement') and map.passable(entity, *m, battle, True, prev_square, ignore_opposing, skip_elevation=is_jump_step):
                incorporeal_movement = True
            elif is_jump_step and map.placeable(entity, *m, battle):
                # Jumping over a cliff edge / into or out of a pit: the jump
                # machinery below enforces the jump-distance budget.
                pass
            else:
                impediment = 'path_blocked'
                break

        if not fixed_movement and not diagonal_corners_open(entity, map, battle, prev_square, m):
            impediment = 'corner'
            break

        if fixed_movement:
            movement_budget -= 1
        else:
            if incorporeal_movement or (map.difficult_terrain(entity, *m, battle, from_pos=current_moves[index - 1]) and not entity.is_flying() and (not manual_jump or len(manual_jump)==0 or index not in manual_jump)):
                movement_budget -= 2
                if not incorporeal_movement and hasattr(map, 'extra_terrain_cost'):
                    movement_budget -= map.extra_terrain_cost(*m)
            else:
                movement_budget -= 1

            # Elevation: climbing costs extra movement (PHB: 1 extra foot per
            # foot climbed; a climb speed uses that speed instead).
            if not incorporeal_movement and not is_jump_step and hasattr(map, 'elevation_climb_cost_grids'):
                movement_budget -= map.elevation_climb_cost_grids(prev_square, m, entity)

            if requires_squeeze(entity, *m, map, battle):
                movement_budget -= 1
            if entity.prone():
                movement_budget -= 1

            if entity.is_grappling() and drag_penalty(entity, phb_2024_rules):
                movement_budget -= 1

        if movement_budget < 0:
            impediment = 'movement_budget'
            break

        if not fixed_movement and (map.jump_required(entity, *m) or (manual_jump and index in manual_jump)):
            if entity.prone():  # can't jump if prone
                impediment = 'prone_need_to_jump'
                break

            if not jumped:
                jump_start_locations.append(m)
                # A single running square before the jump grants the long
                # jump distance (5e: a long jump is up to your speed).
                if running_distance > 1:
                    jump_budget = int(entity.long_jump_distance() / map.feet_per_grid)
                else:
                    jump_budget = int(entity.standing_jump_distance() / map.feet_per_grid)

            jump_locations.append(m)
            # Each jump square is one grid unit of distance. The budget was
            # set at the start of this jump segment to the full jump distance
            # in grid units, so consume 1 per square.
            jump_budget -= 1
            jump_distance += 1

            if not fixed_movement and jump_budget < 0:
                impediment = 'jump_distance_not_enough'
                break

            running_distance = 0
            jumped = True
            provisional_moves.append(m)

            entity_at_square = map.entity_at(*m)
            if entity_at_square and entity_at_square.conscious() and not entity_at_square.prone():
                athletics_check_locations.append(m)
        else:
            actual_moves += provisional_moves
            provisional_moves.clear()

            if jumped:
                land_locations.append(m)
            if jumped and map.difficult_terrain(entity, *m, battle):
                acrobatics_check_locations.append(m)
            running_distance += 1

            # if jump not required reset jump budgets
            if running_distance > 1:
                jump_budget = int(entity.long_jump_distance() / map.feet_per_grid)
            else:
                jump_budget = int(entity.standing_jump_distance() / map.feet_per_grid)
            jumped = False
            jump_distance = 0
            actual_moves.append(m)

    # handle case where end is a jump, in that case we land if this is possible
    if provisional_moves:
        actual_moves += provisional_moves
        m = actual_moves[-1]
        if jumped:
            land_locations.append(m)
        if jumped and map.difficult_terrain(entity, *m, battle):
            acrobatics_check_locations.append(m)
        jump_locations.remove(actual_moves[-1])

    while test_placement and actual_moves and not map.placeable(entity, *actual_moves[-1], battle):
        if impediment is None:
            impediment = 'not_placeable'
        if actual_moves[-1] in jump_locations:
            try:
                jump_locations.remove(actual_moves[-1])
            except ValueError:
                pass
        actual_moves.pop()

    return Movement(actual_moves, original_budget, acrobatics_check_locations, athletics_check_locations, jump_locations, jump_start_locations, land_locations, jump_budget,
                    movement_budget, impediment)


def retrieve_opportunity_attacks(entity, move_list, battle):
    if entity.any_class_feature(['flyby']):
        return []
    # Effects such as Zephyr Strike: "your movement doesn't provoke opportunity attacks".
    if entity.has_effect('no_opportunity_attacks'):
        return []

    battle_map = battle.map_for(entity)
    if not battle_map:
        raise Exception('battle map not found')
    
    opportunity_attacks = opportunity_attack_list(entity, move_list, battle, battle_map)
    state = battle.entity_state_for(entity) or {}
    fancy_footwork_targets = state.get('fancy_footwork_targets', set())
    results = []
    for enemy_opportunity in opportunity_attacks:
        source = enemy_opportunity['source']
        if not source.has_reaction(battle):
            continue
        if source in entity.grappling_targets():
            continue
        if getattr(source, 'entity_uid', source) in fancy_footwork_targets:
            continue
        if entity.disengage(battle) and not source.class_feature('sentinel'):
            continue
        results.append(enemy_opportunity)
    return results


def opportunity_attack_list(entity, current_moves, battle, map):
    from natural20.utils.monster_traits import is_charmed_by
    opponents = battle.opponents_of(entity)
    entered_melee_range = set()
    left_melee_range = []
    for index, path in enumerate(current_moves):
        for enemy in opponents:
            if enemy not in map.entities:
                continue

            if battle:
                if not enemy.has_reaction(battle):
                    continue
            if enemy.entered_melee(map, entity, *path):
                entered_melee_range.add(enemy)
            elif enemy in entered_melee_range and not enemy.entered_melee(map, entity, *path) and not (entity.class_feature('flyby') and entity.flying):
                # SRD 5.2.1 pp. 185, 190: OA requires seeing the mover at the
                # provoking square and not being Charmed by the mover.
                # Provoking square: the square just stepped FROM, where the
                # mover left the enemy's reach. At index == 0 the
                # entered_melee_range set is still empty so the elif cannot
                # fire — the else branch is unreachable in practice, kept for
                # totality (there path == current_moves[0] anyway).
                provoking_pos = current_moves[index - 1] if index > 0 else current_moves[0]
                charmed_by_mover = is_charmed_by(enemy, entity)
                # can_see already accounts for altitude/elevation: the sight
                # height adds altitude_ft for flyers
                # (_sight_height_above_surface) and terrain_blocks_ray occludes
                # rays over intervening high ground.
                if not charmed_by_mover and map.can_see(enemy, entity, entity_2_pos=provoking_pos):
                    left_melee_range.append({'source': enemy, 'path': index})
    return left_melee_range
