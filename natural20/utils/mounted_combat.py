def _check_movement(rider, battle):
    cost = rider.speed() // 2
    if (battle is not None and battle.started and rider in battle.entities
            and battle.current_turn() is not rider):
        raise ValueError('Mounting and dismounting are only allowed on your turn')
    if rider.speed() <= 0 or rider.available_movement(battle) < cost:
        raise ValueError('Not enough movement to mount or dismount')
    if battle is not None and battle.session.ruleset.mount_once_per_turn():
        state = battle.entity_state_for(rider)
        if state is not None and state.get('mount_transition_turn') == battle.turn_seq:
            raise ValueError('Already mounted or dismounted this turn')
    return cost


def _consume_movement(rider, battle, cost):
    if battle is not None:
        battle.consume(rider, 'movement', cost)
        state = battle.entity_state_for(rider)
        if state is not None:
            state['mount_transition_turn'] = battle.turn_seq


def controlled_mount(rider, battle):
    if battle is None or not rider.properties.get('mount_controlled'):
        return None
    mount_entity = battle.entity_by_uid(rider.properties.get('mount_uid'))
    if mount_entity is None or mount_entity not in battle.entities:
        return None
    return mount_entity


def controlled_rider(mount_entity, battle):
    if battle is None:
        return None
    rider = battle.entity_by_uid(mount_entity.properties.get('rider_uid'))
    if rider is None or rider not in battle.entities:
        return None
    return rider if controlled_mount(rider, battle) is mount_entity else None


def begin_controlled_turn(rider, battle):
    mount_entity = controlled_mount(rider, battle)
    if mount_entity is None or not mount_entity.conscious() or mount_entity.incapacitated():
        return
    state = battle.entity_state_for(mount_entity)
    if state.get('mount_turn_seq') == battle.turn_seq:
        return
    state['mount_turn_seq'] = battle.turn_seq
    battle.trigger_event('start_of_turn', battle, {'target': mount_entity})
    mount_entity.reset_turn(battle)


def synchronize_controlled_mount(rider, mount_entity, battle, begin_turn=True):
    if battle is None or not rider.properties.get('mount_controlled'):
        return
    rider_state = battle.entity_state_for(rider)
    if rider_state is None:
        return
    if mount_entity not in battle.entities:
        battle.add(mount_entity, rider_state['group'])
    if rider in battle.combat_order:
        from natural20 import undo
        current = battle.current_turn()
        order = [entity for entity in battle.combat_order if entity is not mount_entity]
        order.insert(order.index(rider) + 1, mount_entity)
        undo.replace_contents(battle.combat_order, order)
        undo.save_attrs(battle, 'current_turn_index')
        battle.current_turn_index = order.index(current)
        mount_state = battle.entity_state_for(mount_entity)
        if rider_state.get('initiative') is not None:
            mount_state['initiative'] = rider_state['initiative']
        if begin_turn and current is rider:
            begin_controlled_turn(rider, battle)


def validate_mount(battle_map, rider, mount_entity, battle=None, controlled=None):
    cost = _check_movement(rider, battle)
    if mount_entity is None or not hasattr(mount_entity, 'properties'):
        raise ValueError('A creature must be selected as the mount')
    if rider not in battle_map.entities or mount_entity not in battle_map.entities:
        raise ValueError('Rider and mount must be on the same map')
    if rider is mount_entity or rider.size_identifier() >= mount_entity.size_identifier():
        raise ValueError('A mount must be at least one size larger than its rider')
    if not mount_entity.properties.get('mountable') or mount_entity.properties.get('mount_willing') is False:
        raise ValueError('Creature is not a willing, suitable mount')
    if controlled is True and not mount_entity.properties.get('mount_trained'):
        raise ValueError('A controlled mount must be trained to accept a rider')
    if (rider.properties.get('mount_uid') or rider.properties.get('rider_uid')
            or mount_entity.properties.get('rider_uid') or mount_entity.properties.get('mount_uid')):
        raise ValueError('Creature is already mounted')
    if battle_map.distance(rider, mount_entity) * battle_map.feet_per_grid > 5:
        raise ValueError('Mount is too far away')
    return cost


def mount(battle_map, rider, mount_entity, battle=None, controlled=None):
    cost = validate_mount(battle_map, rider, mount_entity, battle, controlled)
    if controlled is None:
        controlled = bool(mount_entity.properties.get('mount_trained'))
    position = list(battle_map.position_of(mount_entity))
    battle_map.remove(rider)
    rider.properties['mount_uid'] = mount_entity.entity_uid
    rider.properties['mount_controlled'] = controlled
    mount_entity.properties['rider_uid'] = rider.entity_uid
    battle_map.entities[rider] = position
    synchronize_controlled_mount(rider, mount_entity, battle)
    _consume_movement(rider, battle, cost)


def validate_dismount(battle_map, rider, position, battle=None):
    cost = _check_movement(rider, battle)
    mount_entity = battle_map.entity_by_uid(rider.properties.get('mount_uid'))
    if mount_entity is None:
        raise ValueError('Creature is not mounted')
    if not isinstance(position, (tuple, list)) or len(position) != 2 or not all(isinstance(value, int) for value in position):
        raise ValueError('A valid destination is required')
    if not battle_map.placeable(rider, *position, squeeze=False):
        raise ValueError('Dismount destination is occupied or inaccessible')
    if battle_map.distance(mount_entity, rider, entity_2_pos=position) * battle_map.feet_per_grid > 5:
        raise ValueError('Dismount destination is too far away')
    return mount_entity, cost


def dismount(battle_map, rider, position, battle=None):
    mount_entity, cost = validate_dismount(battle_map, rider, position, battle)
    rider.properties.pop('mount_uid', None)
    rider.properties.pop('mount_controlled', None)
    mount_entity.properties.pop('rider_uid', None)
    battle_map.place(position, rider)
    _consume_movement(rider, battle, cost)


def fall_off(battle_map, rider, mount_entity, battle=None, excluded=(), prone=True):
    mount_x, mount_y = battle_map.position_of(mount_entity)
    mount_size = mount_entity.token_size()
    fall_height = float(getattr(mount_entity, 'altitude_ft', 0) or 0)
    excluded = set(excluded)
    for pos_x in range(mount_x - 1, mount_x + mount_size + 1):
        for pos_y in range(mount_y - 1, mount_y + mount_size + 1):
            if not battle_map.placeable(rider, pos_x, pos_y, battle, squeeze=False):
                continue
            rider_squares = battle_map.entity_squares_at_pos(rider, pos_x, pos_y, squeeze=False)
            if any(tuple(square) in excluded for square in rider_squares):
                continue
            if battle_map.distance(mount_entity, rider, entity_2_pos=(pos_x, pos_y)) * battle_map.feet_per_grid > 5:
                continue
            rider.properties.pop('mount_uid', None)
            rider.properties.pop('mount_controlled', None)
            mount_entity.properties.pop('rider_uid', None)
            battle_map.place((pos_x, pos_y), rider, battle=battle)
            if prone:
                rider.do_prone(battle=battle)
            if fall_height > 0:
                from natural20.utils.elevation_falls import apply_fall
                apply_fall(rider, fall_height, battle=battle, session=battle_map.session,
                           source=mount_entity, cause='falls from a mount')
            return True
    return False


def prone_mount_or_rider(entity, battle=None, force_fall=False):
    if not entity.properties.get('mount_uid') and not entity.properties.get('rider_uid'):
        return
    battle_map = battle.map_for(entity) if battle is not None else entity.session.map_for_entity(entity)
    if battle_map is None:
        return
    if entity.properties.get('mount_uid'):
        rider = entity
        mount_entity = battle_map.entity_by_uid(entity.properties['mount_uid'])
    else:
        mount_entity = entity
        rider = battle_map.entity_by_uid(entity.properties['rider_uid'])
    if rider is None or mount_entity is None:
        return
    if force_fall or rider.dead() or rider.unconscious():
        fall_off(battle_map, rider, mount_entity, battle)
        return
    if entity is mount_entity and entity.session.ruleset.name == '5e-2014':
        if battle is not None and battle.entity_state_for(rider) is not None and rider.has_reaction(battle):
            battle.entity_state_for(rider)['mount_fall_pending'] = mount_entity.entity_uid
            return
        fall_off(battle_map, rider, mount_entity, battle)
        return
    save = rider.save_throw('dexterity', battle, {'dc': 10})
    if save.result() < 10:
        fall_off(battle_map, rider, mount_entity, battle)


def forced_mount_movement(battle_map, mount_entity, destination, battle=None):
    rider_uid = mount_entity.properties.get('rider_uid')
    rider = battle_map.entity_by_uid(rider_uid) if rider_uid else None
    if rider is None:
        return
    save = rider.save_throw('dexterity', battle, {'dc': 10})
    if save.result() >= 10:
        return
    destination_squares = {
        tuple(square) for square in battle_map.entity_squares_at_pos(mount_entity, *destination)
    }
    if not fall_off(battle_map, rider, mount_entity, battle, destination_squares):
        raise ValueError('No unoccupied space is available for the rider to fall')


def resolve_mount_fall(rider, battle, use_reaction):
    state = battle.entity_state_for(rider)
    if state is None:
        return
    mount_uid = state.pop('mount_fall_pending', None)
    mount_entity = battle.entity_by_uid(mount_uid) if mount_uid else None
    battle_map = battle.map_for(rider)
    if mount_entity is None or battle_map is None or rider.properties.get('mount_uid') != mount_uid:
        return
    use_reaction = bool(use_reaction and rider.has_reaction(battle))
    if fall_off(battle_map, rider, mount_entity, battle, prone=not use_reaction) and use_reaction:
        battle.consume(rider, 'reaction')


def process_mount_fall_reactions(battle):
    from natural20.action import AsyncReactionHandler
    from natural20.actions.mount_action import MountFallReactionAction, MountFallResolutionAction

    for rider in list(battle.entities):
        state = battle.entity_state_for(rider)
        if not state or not state.get('mount_fall_pending'):
            continue
        if not rider.has_reaction(battle) or rider.dead() or rider.incapacitated():
            resolve_mount_fall(rider, battle, False)
            continue
        controller = battle.controller_for(rider)
        if controller is None or not hasattr(controller, 'select_reaction'):
            resolve_mount_fall(rider, battle, False)
            continue
        option = MountFallReactionAction(battle.session, rider)
        event = {'type': 'mount_fall', 'trigger': 'mount_fall', 'source': rider,
                 'target': rider, 'battle': battle}
        chosen = controller.select_reaction(rider, battle, battle.map_for(rider), [option], event)
        if hasattr(chosen, 'send'):
            resolution = MountFallResolutionAction(battle.session, rider)
            raise AsyncReactionHandler(rider, chosen, resolution, 'mount_fall')
        resolve_mount_fall(rider, battle, bool(chosen))