from typing import List
from dataclasses import dataclass
from enum import Enum
from typing import Optional
from typing import Dict
from typing import Tuple
from typing import Any
from natural20.entity import Entity
from natural20.die_roll import DieRoll
from natural20.exceptions import GameLoopControl
from natural20.utils.action_builder import autobuild
from natural20.actions.interact_action import InteractAction
from natural20.concern.event_loader import EventLoader
from natural20.concern.container import Container
from natural20.concern.annotatable import Annotatable
from natural20.utils.contextual_sound import build_contextual_sound
from natural20.concern.inventory import yaml_inventory_source_item, serialize_inventory_for_yaml
import uuid
import pdb


class InvalidInteractionAction(GameLoopControl):
    def __init__(self, action: str, valid_actions: List[str] = []) -> None:
        self.action = action
        self.valid_actions = valid_actions

    def message(self) -> str:
        return f"Invalid action specified {self.action}. should be in {','.join(self.valid_actions)}"


@dataclass
class Object(Entity, Container, EventLoader, Annotatable):
    def __init__(self, session, map: Any, properties: Dict[str, Any]) -> None:
        Entity.__init__(self, properties.get('name'), properties.get('description', ''), properties)
        self.entity_uid = properties.get('entity_uid', str(uuid.uuid4()))
        self._name = properties.get('name')
        self._description = properties.get('description', self.name)
        self.map = map
        self.session = session
        self.type = properties.get('type')
        self.concentration = None
        self.effects = {}
        self.inventory = None
        self._temp_hp = 0
        self.interact_distance = properties.get('interact_distance', 5)
        # fake attributes for dungeons and dragons objects
        self.attributes = properties.get('attributes', {
        })
        self.ability_scores = properties.get('ability_scores', {
            "str": 0,
            "dex": 0,
            "con": 0,
            "int": 0,
            "wis": 0,
            "cha": 0
        })

        self.statuses = []
        self.properties = properties
        self.resistances = properties.get('resistances', [])
        self.is_concealed = properties.get('concealed', False)
        self.is_secret = self.properties.get("secret", False)
        self.perception_dc = properties.get('perception_dc', None)
        self.setup_other_attributes()
        if properties.get('hp_die', None):
            self.attributes["hp"] = DieRoll.roll(properties['hp_die']).result()
        else:
            self.attributes["hp"] = properties.get('max_hp', None)

        self.targettable = properties.get("targettable", self.attributes.get("hp") is not None)
        if properties.get('inventory'):
            self.inventory = {}
            for inventory in properties.get('inventory') or []:
                source = yaml_inventory_source_item(inventory)
                if source is None:
                    continue
                self.add_item(source['type'], source['qty'], source_item=source)

        if properties.get('buttons'):
            for button in properties['buttons']:
                self.buttons[button['action']] = button

        for ability, skills in self.SKILL_AND_ABILITY_MAP.items():
            for skill in skills:
                setattr(self, f"{skill}_mod", self.make_skill_mod_function(skill, ability))
                setattr(self, f"{skill}_check", self.make_skill_check_function(skill))

        self.events = self.register_event_handlers(session, map, properties)

    def __str__(self) -> str:
        if self.name:
            return self.name
        return self.__class__.__name__

    def __repr__(self):
        """
        Return the string representation of the object
        """
        if self.name:
            return self.name
        return self.__class__.__name__

    def __hash__(self) -> int:
        return id(self)

    def after_setup(self):
        pass

    def conceal_perception_dc(self) -> int:
        return self.perception_dc

    def reveal(self):
        self.is_concealed = False
        self.trigger_event('reveal', None, self.session, self.map, None)

    def name(self) -> str:
        return self._name

    def label(self) -> str:
        return self.properties.get('label') or self.properties.get('name') or self.__class__.__name__

    def position(self) -> Any:
        return self.map.position_of(self)

    def toast_message(self, source, message: str) -> Dict[str, Any]:
        return {
            'type': 'message',
            'source': source,
            'message': message,
            'position': self.position()
        }

    def contextual_sound_at(
        self,
        message,
        source=None,
        *,
        position=None,
        duration_ms=4000,
        label=None,
        sound_id=None,
    ) -> Dict[str, Any]:
        """Emit a contextual sound toast at this object's tile."""
        return build_contextual_sound(
            source or self,
            message,
            position or self.position(),
            duration_ms=duration_ms,
            label=label,
            sound_id=sound_id,
            anchor=self,
        )

    def interaction_sound_toast(
        self,
        locale_key: str,
        source=None,
        *,
        label: str = 'Unlock',
    ) -> Dict[str, Any]:
        """Localized on-map sound toast for object interactions (unlock, lock, etc.)."""
        message = self.session.t(locale_key)
        return self.contextual_sound_at(message, source=source, label=label)

    def color(self) -> Optional[str]:
        return self.properties.get('color')

    def armor_class(self) -> Optional[int]:
        return self.properties.get('default_ac')

    def opaque(self, origin=None) -> Optional[bool]:
        return self.properties.get('opaque')
    

    def dead(self) -> bool:
        """
        Check if the object is dead.
        An object is considered dead if it has no HP or its HP is less than or equal to 0.
        """
        return self.max_hp() is not None and self.hp() is not None and self.hp() <= 0

    def half_cover(self) -> Optional[bool]:
        return self.properties.get('cover') == 'half'

    def cover_ac(self) -> int:
        cover = self.properties.get('cover')
        if cover == 'half':
            return 2
        elif cover == 'three_quarter':
            return 5
        else:
            return 0

    def three_quarter_cover(self) -> Optional[bool]:
        return self.properties.get('cover') == 'three_quarter'

    def total_cover(self) -> Optional[bool]:
        return self.properties.get('cover') == 'total'

    def can_hide(self) -> bool:
        return self.properties.get('allow_hide', False)

    def interactable(self):
        if 'ability_check' in self.properties:
            if len(self.properties['ability_check'].items()) > 0:
                return True
        return False

    def swimmable(self) -> bool:
        return self.properties.get('swimmable', False)

    def immune_to_condition(self, condition):
        return True

    def damage_threshold(self) -> int:
        return self.properties.get('damage_threshold', 0)

    def swim_movement_cost(self) -> int:
        if not self.swimmable():
            return self.movement_cost()
        return self.properties.get('movement_cost_swim', self.properties.get('movement_cost', 1))

    def placeable(self) -> bool:
        return self.properties.get('placeable', True)

    def movement_cost(self) -> int:
        return self.properties.get('movement_cost', 1)
    
    def swim_movement_cost(self) -> int:
        return self.properties.get('movement_cost_swim', self.properties.get('movement_cost', 1))

    def token(self) -> Optional[str]:
        return self.properties.get('token')
    
    def token_image(self):
        if self.properties.get('hide_map_token'):
            return None
        if self.properties.get('token_image'):
            return f"objects/{self.properties.get('token_image')}"
        return None
    
    def profile_image(self):
        if self.properties.get('profile_image'):
            return self.properties.get('profile_image') + ".png"
        if self.properties.get('token_image'):
            return self.properties.get('token_image') + ".png"
        return self.properties.get('name') + ".png"
        
    
    def token_image_transform(self):
        return None

    def size(self) -> str:
        return self.properties.get('size', 'medium')

    def available_interactions(self, entity, battle=None, admin=False):
        interactions = {}
        if self.inventory:
            interactions['loot'] = {
                "prompt": "Loot"
            }
        if 'ability_checks' in self.properties:
            ability_check_properties = self.properties.get('ability_checks')
            for ability, ability_check_properties in ability_check_properties.items():
                disabled = False
                if entity in self.check_results and f"{ability}_check" in self.check_results[entity]:
                    disabled = True
                interactions[f"{ability}_check"] = {
                    "prompt" : ability_check_properties['prompt'],
                    "disabled": disabled,
                    "disabled_text": "Already checked"
                }
        if self.properties.get('portable_item') and entity is not None and entity is not self:
            from natural20.utils.portable_object import can_pickup_object
            ok, reason = can_pickup_object(entity, self)
            interactions['pick_up'] = {} if ok else {
                'disabled': True,
                'disabled_text': reason or 'Cannot pick up',
            }
        return interactions

    def allow_targeting(self):
        if not self.targettable:
            return False

        if self.max_hp() is None:
            return False

        return self.hp() > 0
    
    def kind_of_door(self) -> bool:
        return self.properties.get('kind_of_door', False)

    def _ability_check_outcome_message(self, ability, success, roll, dc):
        details = self.properties.get('ability_checks', {}).get(ability, {})
        outcome_key = 'success' if success else 'failure'
        outcome = details.get(outcome_key)
        if isinstance(outcome, str):
            return outcome
        if isinstance(outcome, dict):
            return outcome.get('message')

        tiers = (details.get('outcomes_by_margin') or {}).get(outcome_key) or []
        if not tiers:
            return None

        roll_total = roll.result() if hasattr(roll, 'result') else int(roll)
        if success:
            margin = roll_total - dc
            best = None
            for tier in tiers:
                need = tier.get('min_margin', tier.get('min_success_margin', 0))
                if margin >= need and (best is None or need > best[0]):
                    best = (need, tier)
            if best:
                return best[1].get('message')
            return None

        fail_by = dc - roll_total
        ordered = sorted(tiers, key=lambda tier: tier.get('max_fail_by', 999))
        for tier in ordered:
            if fail_by <= tier.get('max_fail_by', 999):
                return tier.get('message')
        if ordered:
            return ordered[-1].get('message')
        return None

    def investigate_details(self, entity):
        investigate_details = []

        if self.properties.get('ability_checks'):
            for investigation_type, details in self.properties.get('ability_checks').items():
                if self.check_results.get(entity) and self.check_results.get(entity).get(f"{investigation_type}_check"):
                    roll = self.check_results.get(entity).get(f"{investigation_type}_check")
                    dc = details.get('dc', 0)
                    success = roll.result() >= dc if hasattr(roll, 'result') else roll >= dc
                    message = self._ability_check_outcome_message(
                        investigation_type, success, roll, dc
                    )
                    if message:
                        investigate_details.append(message)
                    elif success:
                        success_details = details.get('success')
                        if success_details and isinstance(success_details, str):
                            investigate_details.append(success_details)
                        elif isinstance(success_details, dict):
                            investigate_details.append(success_details.get('message'))
                    else:
                        failure_details = details.get('failure')
                        if failure_details and isinstance(failure_details, str):
                            investigate_details.append(failure_details)
                        elif isinstance(failure_details, dict):
                            investigate_details.append(failure_details.get('message'))

        return investigate_details

    @staticmethod
    def _roll_check_for(entity, ability, battle=None):
        """Roll ``entity``'s skill check, or a plain ability check for an
        ability name (``strength``/``str``)."""
        roller = entity if entity is not None and hasattr(entity, f"{ability}_check") else None
        if roller is not None:
            return getattr(roller, f"{ability}_check")(battle)
        if entity is not None and hasattr(entity, 'ability_check'):
            short = Entity.ABILITY_SHORT_NAMES.get(ability, ability)
            if short in Entity.ABILITY_SHORT_NAMES.values():
                return entity.ability_check(short, battle)
        return None

    def resolve(self, entity, action, other_params, opts=None):
        if opts is None:
            opts = {}
        if 'ability_checks' in self.properties:
            for ability, ability_checks in self.properties.get('ability_checks').items():
                if action == f"{ability}_check":
                    check_type_roll = self._roll_check_for(entity, ability, opts.get('battle'))
                    if check_type_roll is not None:
                        return {
                            'action': action,
                            'ability': ability,
                            'check_type': "check",
                            'roll': check_type_roll,
                            'dc': ability_checks.get('dc'),
                            'success': check_type_roll.result() >= ability_checks.get('dc')
                        }

        if action in ['loot', 'store']:
            return {
                'action': action,
                'items': other_params,
                'source': entity,
                'target': self,
                'battle': opts.get('battle')
            }
        if action == 'pick_up' and self.properties.get('portable_item'):
            return {
                'action': action,
                'source': entity,
                'target': self,
                'battle': opts.get('battle')
            }
        return None

    def use(self, entity, result, session=None):
        action = result.get('action')
        if action == 'pick_up':
            from natural20.utils.portable_object import pickup_object
            pickup_object(result.get('source') or entity, self, battle=result.get('battle'), session=session)
            return True
        if action == 'loot':
            rejections = self.transfer(result.get('battle'), result.get('source'),
                                       result.get('target'), result.get('items')) or []
            # Surface "why did the take fail" (e.g. carrying capacity) as
            # position toasts instead of silently skipping the transfer.
            source_entity = result.get('source') or entity
            toasts = []
            for rejection in rejections:
                item_name = rejection.get('item') or 'that item'
                try:
                    definition = self.session.load_thing(item_name) or {}
                except Exception:
                    definition = {}
                label = definition.get('name') or item_name
                toasts.append(self.toast_message(
                    source_entity, f"Cannot take {label}: {rejection.get('reason')}"))
            return toasts or True
        elif action.endswith('_check'):
            if entity not in self.check_results:
                self.check_results[entity] = {}
            self.check_results[entity][action] = result.get('roll')

            ability = result.get('ability')
            outcome = 'success' if result.get('success') else 'failure'
            self.session.event_manager.received_event({
                "event": f"ability_check",
                "ability": ability,
                "roll": result.get('roll'),
                "dc": result.get('dc'),
                "success": result.get('success'),
                "source": entity,
                "target": self
            })
            # Surface the configured success/failure text to the chat log so
            # the player sees the outcome narration. When the YAML provides
            # the dict form (e.g. {message: ..., events: [...]}) the events
            # list is registered separately via event_loader and will emit
            # its own messages, so we only auto-broadcast the plain-string
            # form here to avoid duplication.
            dc = result.get('dc')
            roll = result.get('roll')
            outcome_message = None
            if dc is not None and roll is not None:
                outcome_message = self._ability_check_outcome_message(
                    ability, result.get('success'), roll, dc
                )
            outcome_props = (self.properties.get('ability_checks', {})
                             .get(ability, {})
                             .get(outcome))
            if outcome_message is None:
                outcome_message = outcome_props if isinstance(outcome_props, str) else None
            if outcome_message:
                self.session.event_manager.received_event({
                    "event": "message",
                    "source": entity,
                    "target": self,
                    "message": outcome_message,
                })
            self.resolve_trigger(f"{ability}_check_{outcome}")
            return True
        return False

    def available_actions(self, session, battle, opportunity_attack=False, map=None, auto_target=True, **opts):
        if opts is None:
            opts = {}

        actions = []
        execpt_interact = opts.get('except_interact', False)

        if execpt_interact:
            return []

        admin_actions = opts.get('admin_actions', False)

        for k, details in self.available_interactions(self, battle, admin = admin_actions).items():
            action = InteractAction(session, self, 'interact')
            action.object_action = [k, details]
            actions.append(action)
        return actions

    def light_properties(self) -> Optional[Dict[str, Any]]:
        return self.properties.get('light', None)

    def jump_required(self) -> Optional[bool]:
        return self.properties.get('jump')

    def passable(self, origin=None) -> Optional[bool]:
        return self.properties.get('passable')

    def wall(self) -> Optional[bool]:
        return self.properties.get('wall')

    def concealed(self) -> bool:
        return self.is_concealed

    def describe_health(self) -> str:
        return ''

    def object(self) -> bool:
        return True

    def npc(self) -> bool:
        return False

    def pc(self) -> bool:
        return False

    def items_label(self) -> str:
        return f"object.{self.__class__.__name__}.item_label"
    
    def setup_other_attributes(self):
        pass

    def build_map(self, action, action_object):
        if action == 'loot':
            def next_action(items):
                action_object.other_params = items
                return action_object
            return {
                'action': action_object,
                'param': [{
                    'type': 'select_items',
                    'label': self.items_label(),
                    'items': self.inventory
                }],
                'next': next_action
            }
        return None
    
    def on_enter(self, entity, map, battle):
        # Generic map-object event: YAML ``teleport_destinations:`` on the
        # object grants/revises Teleport destinations when a creature steps
        # onto its square (scrying pools, ruin markers, waygates).
        grants = (self.properties or {}).get('teleport_destinations')
        if grants:
            from natural20.utils.teleport_destinations import apply_destination_ops
            session = getattr(map, 'session', None) or self.session
            apply_destination_ops(session, grants, source=entity, battle=battle)

    def update_state(self, state):
        super().update_state(state)
        if state == 'activated':
            self.activated = True
        if state == 'deactivated':
            self.activated = False

    def to_dict(self):
        _inventory = serialize_inventory_for_yaml(self.inventory)
        return {
            'session': self.session,
            'entity_uid': self.entity_uid,
            'type': self.type,
            'attributes': self.attributes,
            'ability_scores': self.ability_scores,
            'statuses': list(self.statuses),
            'resistances': self.resistances,
            'is_concealed': self.is_concealed,
            'perception_dc': self.perception_dc,
            'inventory': _inventory,
            'properties': self.properties
        }

    def from_dict(data):
        object =  Object(data['session'], None, data['properties'])
        object.entity_uid = data['entity_uid']
        object.type = data['type']
        object.is_concealed = data['is_concealed']
        return object

class ItemLibrary:
    class AreaTrigger:
        @staticmethod
        def area_trigger_handler(entity: Any, entity_pos: Any, is_flying: bool) -> None:
            pass