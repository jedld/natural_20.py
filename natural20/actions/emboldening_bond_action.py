"""Emboldening Bond — Peace Domain 1st-level feature (XGE p.18 / TCE 2024).

You establish a magical bond of peace among a number of willing creatures
within 30 feet of you (equal to your Wisdom modifier, minimum of one),
including yourself. The bond lasts for 1 hour. While it lasts:

* the bond has three charges; a bonded creature can expend one when it
  makes an Attack Roll, an Ability Check, or a Saving Throw, rolling a d4
  and adding the result;
* (RAW also grants a reaction advantage rider against whoever damages a
  bonded creature; not modelled — see the campaign notes.)

Engine model: one shared ``EmboldeningBondEffect`` instance registered on
every bonded creature (the charge pool lives on the shared object). The
dice are spent automatically whenever the bonded creature rolls one of the
affected checks and charges remain (a documented automation of the RAW
"it can").
"""

from __future__ import annotations

from natural20.action import Action
from natural20.die_roll import DieRoll
from natural20.utils.class_feature_registry import register_class_feature

BOND_DURATION_SECONDS = 3600
D4_CHARGES = 3
EFFECT_KEYS = ('attack_roll_bonus', 'skill_check_bonus', 'save_modifier')


class EmboldeningBondEffect:
    """Shared bond-of-peace state carried by every bonded creature."""

    def __init__(self, source):
        self.source = source
        self.members = []
        self.d4_charges = D4_CHARGES
        self.ended = False
        self.id = f"emboldening_bond:{id(self)}"

    def __str__(self):
        return 'emboldening_bond'

    def label(self):
        return 'Bond of Peace'

    def bind(self, creature, duration):
        self.members.append(creature)
        for key in EFFECT_KEYS:
            creature.register_effect(key, EmboldeningBondEffect, effect=self,
                                     source=self.source, duration=duration)

    def _take_d4(self, battle=None):
        if self.ended or self.d4_charges <= 0:
            return 0
        self.d4_charges -= 1
        return DieRoll.roll('1d4', description='dice_roll.emboldening_bond',
                            entity=self.source, battle=battle).result()

    @staticmethod
    def attack_roll_bonus(entity, opt=None):
        opt = opt or {}
        effect = opt.get('effect')
        value = opt.get('value') or 0
        if effect is None:
            return value
        return value + effect._take_d4(opt.get('battle'))

    @staticmethod
    def skill_check_bonus(entity, opt=None):
        opt = opt or {}
        effect = opt.get('effect')
        value = opt.get('value') or 0
        if effect is None:
            return value
        return value + effect._take_d4(opt.get('battle'))

    @staticmethod
    def save_modifier(entity, opt=None):
        opt = opt or {}
        effect = opt.get('effect')
        value = opt.get('value') or 0
        if effect is None:
            return value
        return value + effect._take_d4(opt.get('battle'))

    def end_bond(self):
        if self.ended:
            return
        self.ended = True
        self.d4_charges = 0
        for member in list(self.members):
            try:
                member.remove_effect(self)
            except Exception:
                pass
        self.members = []

    def dismiss(self, entity, _descriptor=None, opts=None):
        # Ends for the whole bond when any member's registration expires.
        self.end_bond()


class EmboldeningBondAction(Action):
    def __init__(self, session, source, action_type='emboldening_bond', opts=None):
        super().__init__(session, source, action_type, opts)
        self.targets = []

    def clone(self):
        action = EmboldeningBondAction(self.session, self.source, self.action_type, self.opts)
        action.targets = list(self.targets)
        return action

    @staticmethod
    def can(entity, battle):
        if not entity.class_feature('emboldening_bond'):
            return False
        if battle is not None and battle.entity_state_for(entity) is not None:
            return entity.total_bonus_actions(battle) > 0
        return True

    def label(self):
        return "Emboldening Bond"

    def button_image(self):
        return 'emboldening_bond'

    def __str__(self):
        return "EmboldeningBond"

    __repr__ = __str__

    def build_map(self):
        def set_targets(targets):
            action = self.clone()
            if isinstance(targets, (list, tuple, set)):
                action.targets = [t for t in targets if t is not None]
            elif targets is not None:
                action.targets = [targets]
            return action

        wis_mod = int(self.source.ability_mod('wisdom') or 0)
        return {
            'param': [
                {
                    'type': 'select_target',
                    'num': max(1, wis_mod),
                    'range': 30,
                    'target_types': ['allies', 'self'],
                }
            ],
            'next': set_targets,
        }

    def resolve(self, session, battle_map=None, opts=None):
        battle = (opts or {}).get('battle')
        self.result = [{
            'type': 'emboldening_bond',
            'source': self.source,
            'targets': list(self.targets) + [self.source],
            'duration': BOND_DURATION_SECONDS,
            'action_cost': 'bonus_action',
            'battle': battle,
        }]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'emboldening_bond':
            return
        if session is None and battle is not None:
            session = battle.session
        source = item['source']
        effect = EmboldeningBondEffect(source)
        duration = int(item.get('duration') or BOND_DURATION_SECONDS)
        targets = list(item.get('targets') or [])
        if source not in targets:
            targets.append(source)
        seen = set()
        for creature in targets:
            if creature is None or id(creature) in seen:
                continue
            if not hasattr(creature, 'register_effect'):
                continue
            seen.add(id(creature))
            effect.bind(creature, duration)
        if battle is not None and item.get('action_cost'):
            battle.consume(source, item['action_cost'])
        if session is not None:
            session.event_manager.received_event({
                'event': 'emboldening_bond',
                'source': source,
                'targets': [c for c in (item.get('targets') or []) if c is not None],
            })


register_class_feature(
    feature_id='emboldening_bond',
    action_class=EmboldeningBondAction,
)
