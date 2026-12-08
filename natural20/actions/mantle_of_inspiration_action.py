"""Mantle of Inspiration — College of Glamour feature (PHB 2024 / UA text).

As a bonus action, expend one use of Bardic Inspiration and roll the die.
Choose up to your Charisma modifier (or ``opts['max_targets']``) creatures
you can see within 60 feet of yourself. Each target temporarily gains hit
points equal to twice the number rolled (rolled once for all targets) and
— when in combat — gets a *reaction step window*
(see natural20/utils/reaction_steps.py): it may then use its reaction to
move up to its speed without provoking opportunity attacks, immediately
and out of its own turn. Each target answers through its own controller
(whatever player or AI owns it): AI controllers decide on the spot; human
players get a VTT prompt that briefly enables the move flow and waits for
them to confirm a finished step or pass.

RAW (PHB 2024 print) also lets you teleport each target up to 15 feet;
not modelled here (documented simplification — see
user_levels/dnd_pvp/IMPORT_NOTES.md). The reaction-move wording follows
the Unearthed Arcana "Subclasses Revealed" College of Glamour text.
"""

from __future__ import annotations

from natural20.action import Action
from natural20.die_roll import DieRoll
from natural20.utils.class_feature_registry import register_class_feature

RANGE_FEET = 60
STEP_KIND = 'mantle_step'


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

        override = (self.opts or {}).get('max_targets')
        if override is not None:
            try:
                cha_mod = max(1, int(override))
            except (TypeError, ValueError):
                cha_mod = max(1, int(self.source.ability_mod('charisma') or 0))
        else:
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
            'stepped_uids': [],
        }]
        # Reaction step: each target answers through its OWN controller
        # (which may belong to another player or AI), exactly like the
        # fixed-action reaction windows (Counterspell, opportunity attacks).
        # AI controllers answer synchronously; a human-controlled target
        # raises AsyncReactionHandler — the webapp pauses the loop, shows
        # the VTT prompt with a briefly-enabled move flow, and waits until
        # the player confirms a finished step or passes. The chosen step
        # rides this same commit and is paid / closed out by
        # MoveAction.apply (reaction_move).
        from natural20.utils import reaction_steps
        stepped = []
        if battle is not None:
            for creature in list(self.targets):
                if creature is None:
                    continue
                feet = creature.speed() if hasattr(creature, 'speed') else 0
                move = reaction_steps.offer_step_window(
                    battle, self, creature, feet, STEP_KIND, source=source,
                )
                if move is None:
                    continue
                step_map = battle.map_for(creature) or battle_map
                move.resolve(session, step_map, {'battle': battle})
                items = list(move.result or [])
                if not items:
                    continue
                for item in items:
                    self.result.append(item)
                uid = getattr(creature, 'entity_uid', None)
                if uid is not None:
                    stepped.append(str(uid))
        self.result[0]['stepped_uids'] = stepped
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
                    'event': 'mantle_of_inspiration_target',
                    'source': source,
                    'target': creature,
                    'value': amount,
                    'heal_roll': item.get('temp_hp_roll'),
                })
            # Reaction step windows are opened and answered during
            # resolve (reaction_steps.offer_step_window): AI targets step
            # or pass synchronously, human targets through the VTT
            # reaction prompt. A window a controller could not be asked
            # about stays open until the creature's next turn.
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
