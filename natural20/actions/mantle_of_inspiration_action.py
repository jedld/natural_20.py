"""Mantle of Inspiration — College of Glamour 3rd level (PHB 2024 / DMG).

As a bonus action, expend one use of Bardic Inspiration and choose up to
your Charisma modifier (minimum one) creatures you can see within 60 feet
of yourself. Each target temporarily gains hit points equal to twice your
Bardic Inspiration die (rolled once for all targets), and may then use its
reaction to move up to its speed without provoking opportunity attacks —
a reaction step window (natural20/utils/reaction_steps.py) offered through
each target's own controller: AI controllers answer synchronously, a human
controller pauses the loop until the player confirms a move or declines.
"""

from __future__ import annotations

from natural20.action import Action
from natural20.die_roll import DieRoll
from natural20.utils.class_feature_registry import register_class_feature

RANGE_FEET = 60


class MantleOfInspirationAction(Action):
    def __init__(self, session, source, action_type='mantle_of_inspiration', opts=None):
        super().__init__(session, source, action_type, opts)
        self.targets = []

    def clone(self):
        action = MantleOfInspirationAction(self.session, self.source, self.action_type, self.opts)
        action.targets = list(self.targets)
        return action

    @staticmethod
    def can(entity, battle):
        if not entity.class_feature('mantle_of_inspiration'):
            return False
        if not getattr(entity, 'has_bardic_inspiration', None) or not entity.has_bardic_inspiration(1):
            return False
        if getattr(entity, 'bardic_inspiration_die', None) is None or not entity.bardic_inspiration_die():
            return False
        if battle is not None and battle.entity_state_for(entity) is not None:
            return entity.total_bonus_actions(battle) > 0
        return True

    def label(self):
        return "Mantle of Inspiration"

    def button_image(self):
        return 'mantle_of_inspiration'

    def __str__(self):
        return "MantleOfInspiration"

    __repr__ = __str__

    def build_map(self):
        def set_targets(targets):
            action = self.clone()
            if isinstance(targets, (list, tuple, set)):
                action.targets = [t for t in targets if t is not None]
            elif targets is not None:
                action.targets = [targets]
            return action

        cha_mod = max(1, int(self.source.ability_mod('charisma') or 0))
        return {
            'param': [
                {
                    'type': 'select_target',
                    'num': cha_mod,
                    'range': RANGE_FEET,
                    'target_types': ['allies', 'self'],
                }
            ],
            'next': set_targets,
        }

    def resolve(self, session, battle_map=None, opts=None):
        battle = (opts or {}).get('battle')
        source = self.source
        die = source.bardic_inspiration_die() or '1d6'
        roll = DieRoll.roll(die, description='dice_roll.mantle_of_inspiration',
                            entity=source, battle=battle)
        self.result = [{
            'type': 'mantle_of_inspiration',
            'source': source,
            'targets': list(self.targets),
            'temp_hp': 2 * int(roll.result()),
            'temp_hp_roll': roll,
            'action_cost': 'bonus_action',
            'battle': battle,
        }]
        # Reaction step window: each target may use its reaction to move up
        # to its speed without provoking opportunity attacks. The offer goes
        # to each target's OWN controller (natural20/utils/reaction_steps.py)
        # — never the grantor's: an AI controller answers synchronously and
        # its step is folded into this action's result; a WebController
        # pauses the loop (AsyncReactionHandler) until the player confirms a
        # move or declines, and the window then stays open for the creature
        # to use later in the battle.
        if battle is not None:
            from natural20.utils import reaction_steps
            for creature in self.targets:
                if creature is None:
                    continue
                feet = creature.speed() if hasattr(creature, 'speed') else 0
                chosen = reaction_steps.offer_step_window(
                    battle, self, creature, feet, 'mantle_step', source=source)
                if chosen is not None:
                    step_map = battle.map_for(creature) or battle_map
                    resolved = chosen.resolve(session, step_map, opts)
                    if hasattr(resolved, 'result'):
                        self.result.extend(resolved.result)
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'mantle_of_inspiration':
            return
        if session is None and battle is not None:
            session = battle.session
        source = item['source']
        amount = int(item.get('temp_hp') or 0)
        for creature in item.get('targets') or []:
            if creature is None or not hasattr(creature, 'grant_temp_hp'):
                continue
            creature.grant_temp_hp(amount, source=source)
            if session is not None:
                session.event_manager.received_event({
                    'event': 'spell_heal',
                    'source': source,
                    'target': creature,
                    'value': amount,
                    'spell': {'name': 'Mantle of Inspiration', 'level': 0},
                })
        if hasattr(source, 'consume_bardic_inspiration'):
            source.consume_bardic_inspiration(1)
        if battle is not None and item.get('action_cost'):
            battle.consume(source, item['action_cost'])
        if session is not None:
            session.event_manager.received_event({
                'event': 'mantle_of_inspiration',
                'source': source,
                'temp_hp': amount,
            })


register_class_feature(
    feature_id='mantle_of_inspiration',
    action_class=MantleOfInspirationAction,
)
