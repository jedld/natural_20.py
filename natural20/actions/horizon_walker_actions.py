"""Horizon Walker level 6/7 features (XGE p.15).

Horizon Shift (6th): when you would be seen, you slip between the planes —
teleport up to 30 feet to an unoccupied space you can see and become
invisible until the start of your next turn. RAW triggers it as a reaction
when you take damage or at the end of your turn; the engine offers it as a
bonus action on your turn (documented simplification).

Ethereal Step (7th): as a bonus action you step halfway onto the Ethereal
Plane until the end of your turn. Engine model: the Etherealness effect
(off-plane + no interaction) with a one-round duration, using a
Wisdom-modifier-per-long-rest pool.
"""

from __future__ import annotations

from natural20.action import Action
from natural20.utils.class_feature_registry import register_class_feature

SHIFT_FEET = 30
POOL = 'ethereal_step'


class HorizonShiftAction(Action):
    def __init__(self, session, source, action_type='horizon_shift', opts=None):
        super().__init__(session, source, action_type, opts)
        self.target = None

    def clone(self):
        action = HorizonShiftAction(self.session, self.source, self.action_type, self.opts)
        action.target = self.target
        return action

    @staticmethod
    def can(entity, battle):
        if not entity.class_feature('horizon_shift'):
            return False
        if battle is not None and battle.entity_state_for(entity) is not None:
            return entity.total_bonus_actions(battle) > 0
        return True

    def label(self):
        return "Horizon Shift"

    def button_image(self):
        return 'horizon_shift'

    def __str__(self):
        return "HorizonShift"

    __repr__ = __str__

    def build_map(self):
        def set_target(target):
            action = self.clone()
            action.target = target
            return action

        return {
            'param': [
                {
                    'type': 'select_empty_space',
                    'num': 1,
                    'range': SHIFT_FEET,
                }
            ],
            'next': set_target,
        }

    def resolve(self, session, battle_map=None, opts=None):
        battle = (opts or {}).get('battle')
        self.result = [{
            'type': 'horizon_shift',
            'source': self.source,
            'target': self.target,
            'map': battle_map,
            'action_cost': 'bonus_action',
            'battle': battle,
        }]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'horizon_shift':
            return
        if session is None and battle is not None:
            session = battle.session
        source = item['source']
        battle_map = item.get('map') or (battle.map_for(source) if battle is not None else None)
        point = item.get('target')
        if battle_map is not None and point:
            tx, ty = int(point[0]), int(point[1])
            if battle_map.placeable(source, tx, ty, battle):
                battle_map.move_to(source, tx, ty, battle)
            from natural20.effects.fleeting_invisibility_effect import FleetingInvisibilityEffect
            FleetingInvisibilityEffect(source, label='Horizon Shift').start()
        if battle is not None and item.get('action_cost'):
            battle.consume(source, item['action_cost'])
        if session is not None:
            session.event_manager.received_event({
                'event': 'horizon_shift',
                'source': source,
                'position': [int(point[0]), int(point[1])] if point else None,
            })


class EtherealStepAction(Action):
    @staticmethod
    def can(entity, battle):
        if not entity.class_feature('ethereal_step'):
            return False
        if not entity.has_resource(POOL):
            return False
        if battle is not None and battle.entity_state_for(entity) is not None:
            return entity.total_bonus_actions(battle) > 0
        return True

    def label(self):
        uses = entity_uses(self.source, POOL)
        return f"Ethereal Step ({uses})"

    def button_image(self):
        return 'ethereal_step'

    def __str__(self):
        return "EtherealStep"

    __repr__ = __str__

    def build_map(self):
        return self

    @staticmethod
    def build(session, source):
        return EtherealStepAction(session, source).build_map()

    def resolve(self, session, battle_map=None, opts=None):
        battle = (opts or {}).get('battle')
        self.result = [{
            'type': 'ethereal_step',
            'source': self.source,
            'action_cost': 'bonus_action',
            'battle': battle,
        }]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'ethereal_step':
            return
        if session is None and battle is not None:
            session = battle.session
        source = item['source']
        if not source.consume_resource(POOL):
            return
        from natural20.spell.etherealness_spell import EtherealnessEffect
        effect = EtherealnessEffect(source, source)
        # One round of etherealness (6 seconds of game time).
        effect.apply_to(source, 6)
        if battle is not None and item.get('action_cost'):
            battle.consume(source, item['action_cost'])
        if session is not None:
            session.event_manager.received_event({
                'event': 'ethereal_step',
                'source': source,
            })


def entity_uses(entity, pool):
    try:
        resource = entity.get_resource(pool)
        return resource.current if resource is not None else 0
    except Exception:
        return 0


register_class_feature(
    feature_id='horizon_shift',
    action_class=HorizonShiftAction,
)

register_class_feature(
    feature_id='ethereal_step',
    action_class=EtherealStepAction,
)
