from natural20.item_library.object import Object
from natural20.utils.key_utils import entity_has_key
from natural20.concern.inventory import yaml_inventory_source_item, serialize_inventory_for_yaml

import pdb

class Chest(Object):
    def __init__(self, session, map, properties=None):
        super().__init__(session, map, properties)
        self.front_direction = self.properties.get('front_direction', 'auto')
        self.properties = properties or {}
        self.state = (self.properties.get('state') or 'closed')

        self.lockable = self.properties.get('lockable', True)
        if self.lockable:
            self.is_locked = self.properties.get('locked', False)
            self.key_name = self.properties.get('key', None)
        else:
            self.is_locked = False
            self.key_name = None

        inventory = self.properties.get('inventory', [])
        self.inventory = {}
        for item in inventory or []:
            source = yaml_inventory_source_item(item)
            if source is None:
                continue
            self.add_item(source['type'], source['qty'], source_item=source)
        # random_inventory: loot is rolled once at spawn and then persists
        # as normal inventory (see natural20/utils/random_inventory.py).
        from natural20.utils.random_inventory import roll_random_inventory
        for item in roll_random_inventory(self.properties.get('random_inventory')):
            source = yaml_inventory_source_item(item)
            if source is None:
                continue
            self.add_item(source['type'], source['qty'], source_item=source)

    def facing(self):
        # face away from a wall if possible
        if self.front_direction == 'auto':
            pos = self.map.position_of(self)
            if self.map.wall(pos[0] - 1, pos[1]):
                self.front_direction = 'up'
            elif self.map.wall(pos[0] + 1, pos[1]):
                self.front_direction = 'down'
            elif self.map.wall(pos[0], pos[1] - 1):
                self.front_direction = 'left'
            elif self.map.wall(pos[0], pos[1] + 1):
                self.front_direction = 'right'
            else:
                self.front_direction = 'up'

    def build_map(self, action, action_object):
        if action in ('loot', 'store'):
            # Both interactions open the same bidirectional transfer dialog:
            # players can take from the chest and deposit into it in a single
            # exchange. The action label only changes which side the UI puts
            # the visual focus on (loot = take side, store = deposit side).
            def next_action(items):
                action_object.other_params = items
                return action_object
            return {
                'action': action_object,
                'param': [{
                    'type': 'select_items',
                    'label': self.items_label(),
                    'items': self.inventory,
                    'mode': 'transfer',
                    'focus': 'deposit' if action == 'store' else 'take',
                    'source_items': action_object.source.inventory,
                }],
                'next': next_action
            }
        return action_object

    def opaque(self, origin=None):
        return False

    def unlock(self):
        self.is_locked = False

    def lock(self):
        self.is_locked = True

    def locked(self):
        return self.is_locked

    def passable(self, origin=None):
        return True

    def closed(self):
        return self.state == 'closed'

    def opened(self):
        return self.state == 'opened'

    def open(self):
        self.state = 'opened'

    def close(self):
        self.state = 'closed'

    def token_image(self):
        if self.properties.get('hide_map_token'):
            return None
        if self.properties.get('token_image'):
            if self.opened():
                return f"objects/{self.properties.get('token_image')}" + '_opened'
            else:
                return f"objects/{self.properties.get('token_image')}" + '_closed'

        return None
    
    def token_image_transform(self):
        # apply css style to rotate the image relative to the right hinge
        # depending on the direction of the door
        # Set transform-origin based on facing direction
        transform = " transform: translate(50%, 50%)"

        # Now apply rotation and translation

        if self.facing() == "up":
            transform += " rotate(0deg);"
        elif self.facing() == "down":
            transform += " rotate(180deg);"
        elif self.facing() == "left":
            transform += " rotate(-90deg)"
        elif self.facing() == "right":
            transform += " rotate(90deg);"
        return transform

    def token(self):
        # dead? was not defined in snippet; adapt or remove as needed
        return ["\u2610"]  # Example placeholder

    def color(self):
        return 'white' if self.is_opened() else 'default'

    def available_interactions(self, entity, battle=None, admin=False):
        interactions = super().available_interactions(entity, battle, admin)
        if self.locked():
            interactions['unlock'] = {
                    'disabled': not entity_has_key(entity, self.key_name),
                    'disabled_text': 'Key required'
                }
            # Example lockpick check
            if entity.item_count('thieves_tools') > 0 and entity.proficient('thieves_tools'):
                interactions['lockpick'] = {
                    'disabled': not entity.has_action(battle),
                    'disabled_text': 'Action needed'
                }
        else:
            if self.opened():
                interactions.update({
                    'close': {},
                    'store': {},
                    'loot': {}
                })
            else:
                interactions['open'] = {}
                if self.key_name:
                    interactions['lock'] = {
                        'disabled': not (entity and entity_has_key(entity, self.key_name)),
                        'disabled_text': 'Key required'
                    }

        return interactions


    def resolve(self, entity, action, other_params, opts=None):
        if opts is None:
            opts = {}

        result = super().resolve(entity, action, other_params, opts)
        if result:
            return result

        if action == 'open':
            return {'action': action } if not self.locked() else {'action': 'door_locked'}
        elif action in ['loot', 'store']:
            return {
                'action': action,
                'items': other_params,
                'source': entity,
                'target': self,
                'battle': opts.get('battle')
            }
        elif action == 'close':
            return {'action': action}
        elif action == 'lockpick':
            roll = entity.lockpick(opts.get('battle'))
            if roll.result() >= self.lockpick_dc():
                return {'action': 'lockpick_success', 'roll': roll, 'cost': 'action'}
            else:
                return {'action': 'lockpick_fail', 'roll': roll, 'cost': 'action'}
        elif action == 'unlock':
            return {'action': 'unlock'} if entity_has_key(entity, self.key_name) else {'action': 'unlock_failed'}
        elif action == 'lock':
            return {'action': 'lock'} if entity_has_key(entity, self.key_name) else {'action': 'lock_failed'}
        return None

    def use(self, entity, result, session=None):
        results = []
        _result = super().use(entity, result, session)
        if not _result:
            action = result.get('action')

            if action == 'store':
                rejections = self.store(result.get('battle'), result.get('source'),
                                        result.get('target'), result.get('items')) or []
                for rejection in rejections:
                    item_name = rejection.get('item') or 'that item'
                    try:
                        definition = self.session.load_thing(item_name) or {}
                    except Exception:
                        definition = {}
                    label = definition.get('name') or item_name
                    results.append(self.toast_message(
                        entity, f"Cannot store {label}: {rejection.get('reason')}"))
            elif action == 'loot':
                self.transfer(result.get('battle'), result.get('source'), result.get('target'), result.get('items'))
            elif action == 'open':
                if self.closed():
                    self.open()
                    if session:
                        session.event_manager.received_event({
                            'source': entity,
                            'target': self,
                            'event': 'object_interaction',
                            'sub_type': 'open',
                            'result': 'success',
                            'reason': 'Chest opened'
                        })
            elif action == 'close':
                if self.opened():
                    self.close()
                    if session:
                        session.event_manager.received_event({
                            'source': entity,
                            'target': self,
                            'event': 'object_interaction',
                            'sub_type': 'close',
                            'result': 'success',
                            'reason': 'Chest closed'
                        })
            elif action == 'lockpick_success':
                if self.is_locked:
                    self.unlock()
                    results.append(self.toast_message(entity, f"{entity} successfully lockpicked {self.label()} with {result['roll']} = {result['roll'].result()}."))
                    results.append(self.interaction_sound_toast('object.chest.unlock', source=entity))
                    if session:
                        session.event_manager.received_event({
                            'source': entity,
                            'target': self,
                            'event': 'object_interaction',
                            'sub_type': 'unlock',
                            'result': 'success',
                            'lockpick': True,
                            'roll': result['roll'],
                            'reason': 'Chest unlocked using lockpick.'
                        })
            elif action == 'lockpick_fail':
                if self.is_locked:
                    entity.deduct_item('thieves_tools')
                    results.append(self.toast_message(entity, f"{entity} failed to lockpick {self.label()} with {result['roll']} = {result['roll'].result()}."))
                    if session:
                        session.event_manager.received_event({
                            'source': entity,
                            'target': self,
                            'event': 'object_interaction',
                            'sub_type': 'unlock',
                            'result': 'failed',
                            'lockpick': True,
                            'roll': result['roll'],
                            'reason': 'Lockpicking failed and the thieves tools are now broken.'
                        })
            elif action == 'unlock':
                if self.is_locked:
                    self.unlock()
                    results.append(self.interaction_sound_toast('object.chest.unlock', source=entity))
                    if session:
                        session.event_manager.received_event({
                            'source': entity,
                            'target': self,
                            'event': 'object_interaction',
                            'sub_type': 'unlock',
                            'result': 'success',
                            'reason': 'Chest unlocked'
                        })
            elif action == 'lock':
                if not self.is_locked:
                    self.lock()
                    if session:
                        session.event_manager.received_event({
                            'source': entity,
                            'target': self,
                            'event': 'object_interaction',
                            'sub_type': 'lock',
                            'result': 'success',
                            'reason': 'Chest locked'
                        })

        return results if results else _result

    def lockpick_dc(self):
        return self.properties.get('lockpick_dc', 10)

    def interactable(self, entity=None):
        return True
    
    def to_dict(self):
        hash = super().to_dict()
        hash.update({
            'state': self.state,
            'locked': self.is_locked,
            'inventory': serialize_inventory_for_yaml(self.inventory) or [],
        })
        return hash
    
    @staticmethod
    def from_dict(data):
        session = data['session']
        chest = Chest(session, None, data['properties'])
        chest.entity_uid = data['entity_uid']
        chest.state = data['state']
        chest.is_locked = data['locked']
        chest.inventory = {}
        for item in data.get('inventory') or []:
            source = yaml_inventory_source_item(item)
            if source is None:
                continue
            chest.add_item(source['type'], source['qty'], source_item=source)
        return chest