"""Beguiling Magic — College of Glamour 6th level (PHB 2024).

As an action, you present yourself so enchantingly that each creature
within 30 feet of you that can see you (other than yourself and willing
creatures) must succeed on a Wisdom saving throw or be Charmed by you
until the start of your next turn. Once used, it can't be used again
until you finish a short or long rest (pool: ``beguiling_magic``).
"""

from __future__ import annotations

from natural20.action import Action
from natural20.effects.timed_condition_effect import TimedConditionEffect
from natural20.spell.extensions.save_check import SaveCheck
from natural20.utils.class_feature_registry import register_class_feature

RADIUS_FEET = 30
POOL = 'beguiling_magic'


class BeguilingMagicAction(Action):
    @staticmethod
    def can(entity, battle):
        if not entity.class_feature('beguiling_magic'):
            return False
        if not entity.has_resource(POOL):
            return False
        if battle is not None and battle.entity_state_for(entity) is not None:
            return entity.total_actions(battle) > 0
        return True

    def label(self):
        try:
            resource = self.source.get_resource(POOL)
            uses = resource.current if resource is not None else 0
        except Exception:
            uses = 0
        return f"Beguiling Magic ({uses})"

    def button_image(self):
        return 'beguiling_magic'

    def __str__(self):
        return "BeguilingMagic"

    __repr__ = __str__

    def build_map(self):
        return self

    @staticmethod
    def build(session, source):
        return BeguilingMagicAction(session, source).build_map()

    def resolve(self, session, battle_map=None, opts=None):
        battle = (opts or {}).get('battle')
        source = self.source
        dc = source.spell_save_dc('charisma')
        targets = []
        if battle is not None and battle_map is not None:
            pos = battle_map.position_of(source)
            if pos:
                for x, y in battle_map.squares_in_radius(pos, RADIUS_FEET, require_los=False):
                    for creature in battle_map.entities_at(x, y):
                        if creature is source or creature.object():
                            continue
                        if not hasattr(creature, 'save_throw'):
                            continue
                        if battle.allies(source, creature):
                            continue
                        targets.append(creature)
        self.result = [{
            'type': 'beguiling_magic',
            'source': source,
            'targets': targets,
            'dc': dc,
            'action_cost': 'action',
            'battle': battle,
        }]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'beguiling_magic':
            return
        if session is None and battle is not None:
            session = battle.session
        source = item['source']
        if not source.consume_resource(POOL):
            return
        dc = item.get('dc') or 0
        charmed = []
        for creature in item.get('targets') or []:
            if creature is None or not hasattr(creature, 'save_throw'):
                continue
            save = SaveCheck.make(creature, 'wisdom', dc, battle=battle)
            if save:
                continue
            TimedConditionEffect.apply_to(creature, 'charmed', source=source, battle=battle)
            charmed.append(creature)
        if battle is not None and item.get('action_cost'):
            battle.consume(source, item['action_cost'])
        if session is not None:
            session.event_manager.received_event({
                'event': 'beguiling_magic',
                'source': source,
                'charmed': charmed,
                'dc': dc,
            })


register_class_feature(
    feature_id='beguiling_magic',
    action_class=BeguilingMagicAction,
)
