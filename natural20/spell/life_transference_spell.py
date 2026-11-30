"""Life Transference — 3rd-level necromancy (Xanathar's Guide, p.160).

You sacrifice some of your health to mend another creature's injuries. You
take 4d8 necrotic damage, which can't be reduced in any way, and one
creature of your choice that you can see within range regains hit points
equal to twice the necrotic damage you take. Upcasting adds 1d8 necrotic
(and doubles again into the healing).
"""
from __future__ import annotations

from natural20.die_roll import DieRoll
from natural20.spell.cure_wounds_spell import slot_healing_dice
from natural20.spell.spell import Spell


class LifeTransferenceSpell(Spell):
    def build_map(self, orig_action):
        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action

        return {
            'param': [
                {
                    'type': 'select_target',
                    'num': 1,
                    'range': self.properties.get('range', 30),
                    'target_types': ['allies', 'self'],
                }
            ],
            'next': set_target
        }

    def _damage_dice(self, spell_action):
        return slot_healing_dice(self, '4d8')

    def avg_damage(self, battle, opts=None):
        # net healing on average: 2x roll taken back minus the roll itself
        est = DieRoll.estimate(self._damage_dice(None)).expected()
        return -est

    def compute_hit_probability(self, battle, opts=None):
        return 1.0

    def resolve(self, entity, battle, spell_action, _battle_map):
        target = spell_action.target
        if target is None:
            return []
        if isinstance(target, (list, tuple)):
            target = target[0] if len(target) == 1 else target
        dice = self._damage_dice(spell_action)
        return [{
            'type': 'life_transference',
            'source': entity,
            'target': target,
            'damage': DieRoll.roll(dice, description='dice_roll.spells.life_transference',
                                   entity=entity, battle=battle),
            'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'life_transference':
            return
        if session is None:
            session = battle.session
        caster = item['source']
        target = item['target']
        damage = item['damage'].result()
        # The self-damage can't be reduced in any way (RAW).
        caster.take_damage(damage, battle=battle, damage_type='necrotic')
        healed = 0
        if target is not None and hasattr(target, 'heal'):
            healed = int(target.heal(damage * 2) or 0)
            session.event_manager.received_event({
                'source': caster,
                'target': target,
                'value': damage * 2,
                'event': 'spell_heal',
                'spell': item.get('spell') or {},
            })
        session.event_manager.received_event({
            'event': 'life_transference',
            'source': caster,
            'target': target,
            'damage': damage,
            'healed': healed,
        })
