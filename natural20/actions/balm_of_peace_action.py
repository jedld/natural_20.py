"""Channel Divinity: Balm of Peace — Peace Domain 2nd level (XGE p.18).

As an action, healing energy pours out of you: every creature within 5
feet of you that has no hostile intent toward you (including yourself)
regains hit points equal to 2d4 + your cleric level.

Engine model: the burst is resolved once, at activation, for you plus
allies within 5 feet (a documented automation of "no hostile intent";
RAW's later triggers when creatures enter the aura are not modelled).
"""

from __future__ import annotations

from natural20.action import Action
from natural20.die_roll import DieRoll
from natural20.utils.class_feature_registry import register_class_feature

AURA_FEET = 5
HEAL_DICE = '2d4'


class BalmOfPeaceAction(Action):
    def __init__(self, session, source, action_type='channel_divinity_balm_of_peace', opts=None):
        super().__init__(session, source, action_type, opts)

    @staticmethod
    def can(entity, battle):
        if not entity.class_feature('channel_divinity_balm_of_peace'):
            return False
        if not getattr(entity, 'has_channel_divinity', None) or not entity.has_channel_divinity():
            return False
        if battle is not None and battle.entity_state_for(entity) is not None:
            return entity.total_actions(battle) > 0
        return True

    def label(self):
        uses = getattr(self.source, 'channel_divinity_count', 0)
        return f"Channel Divinity: Balm of Peace ({uses})"

    def button_image(self):
        return 'balm_of_peace'

    def __str__(self):
        return "BalmOfPeace"

    __repr__ = __str__

    def build_map(self):
        return self

    @staticmethod
    def build(session, source):
        return BalmOfPeaceAction(session, source).build_map()

    def resolve(self, session, battle_map=None, opts=None):
        battle = (opts or {}).get('battle')
        source = self.source
        cleric_level = int(getattr(source, 'cleric_level', 0) or 0)
        roll = DieRoll.roll(f"{HEAL_DICE}+{cleric_level}",
                            description='dice_roll.balm_of_peace',
                            entity=source, battle=battle)
        targets = [source]
        if battle is not None and battle_map is not None:
            pos = battle_map.position_of(source)
            if pos:
                for x, y in battle_map.squares_in_radius(pos, AURA_FEET, require_los=False):
                    for creature in battle_map.entities_at(x, y):
                        if creature is source or creature.object():
                            continue
                        if not hasattr(creature, 'heal'):
                            continue
                        if not battle.allies(source, creature):
                            continue
                        targets.append(creature)
        self.result = [{
            'type': 'balm_of_peace',
            'source': source,
            'targets': targets,
            'heal_roll': roll,
            'cleric_level': cleric_level,
            'action_cost': 'action',
            'battle': battle,
        }]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'balm_of_peace':
            return
        if session is None and battle is not None:
            session = battle.session
        source = item['source']
        value = int(item['heal_roll'].result())
        for creature in item.get('targets') or []:
            if creature is None or not hasattr(creature, 'heal'):
                continue
            creature.heal(value)
            if session is not None:
                session.event_manager.received_event({
                    'event': 'spell_heal',
                    'source': source,
                    'target': creature,
                    'value': value,
                    'spell': {'name': 'Balm of Peace', 'level': 0},
                })
        if hasattr(source, 'channel_divinity'):
            source.channel_divinity()
        if battle is not None and item.get('action_cost'):
            battle.consume(source, item['action_cost'])
        if session is not None:
            session.event_manager.received_event({
                'event': 'balm_of_peace',
                'source': source,
                'healed': value,
            })


register_class_feature(
    feature_id='channel_divinity_balm_of_peace',
    action_class=BalmOfPeaceAction,
)
