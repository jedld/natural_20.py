"""Raulothim's Psychic Lance — 4th-level enchantment (Fizban's Treasury of
Dragons, p.21; current wording).

You unleash a shimmering lance of psychic power from your forehead at a
creature you can see within range (alternatively you can utter a creature's
name; a named target within range is affected even without sight).

The target must make an Intelligence saving throw. On a failed save it
takes 7d6 psychic damage and is Incapacitated until the start of your next
turn. On a success it takes half damage and isn't Incapacitated.

Engine model: the Incapacitation uses ``TimedConditionEffect`` (ends at the
end of the target's next turn — the closest engine window to "start of
your next turn").
"""
from __future__ import annotations

from natural20.die_roll import DieRoll
from natural20.effects.timed_condition_effect import TimedConditionEffect
from natural20.spell.extensions.save_check import SaveCheck
from natural20.spell.spell import Spell


class RaulothimsPsychicLanceSpell(Spell):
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
                    'range': self.properties.get('range', 120),
                    'target_types': ['enemies'],
                }
            ],
            'next': set_target
        }

    def _damage_dice(self, spell_action):
        """``damage`` at the spell's level plus ``damage_per_slot`` per slot
        level above it (At Higher Levels)."""
        base = self.properties.get('damage', '7d6')
        try:
            count, sides = int(base.split('d')[0]), base.split('d')[1]
        except (IndexError, ValueError):
            return base
        per_slot = self.properties.get('damage_per_slot')
        if per_slot:
            try:
                extra = int(str(per_slot).split('d')[0])
            except ValueError:
                extra = 0
            base_level = int(self.properties.get('level') or 4)
            at_level = getattr(spell_action, 'at_level', None) or base_level
            count += extra * max(0, int(at_level) - base_level)
        return f"{count}d{sides}"

    def avg_damage(self, battle, opts=None):
        return -DieRoll.estimate(self._damage_dice(None)).expected() * 0.75

    def compute_hit_probability(self, battle, opts=None):
        return 1.0

    def resolve(self, entity, battle, spell_action, _battle_map):
        target = spell_action.target
        if target is None:
            return []
        if isinstance(target, (list, tuple)):
            target = target[0] if len(target) == 1 else target
        from natural20.spell.mass_cure_wounds_spell import casting_ability
        dc = entity.spell_save_dc(casting_ability(entity, self.properties))
        return [{
            'type': 'raulothims_psychic_lance',
            'source': entity,
            'target': target,
            'dc': dc,
            'damage': DieRoll.roll(self._damage_dice(spell_action),
                                   description='dice_roll.spells.raulothims_psychic_lance',
                                   entity=entity, battle=battle),
            'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'raulothims_psychic_lance':
            return
        if session is None:
            session = battle.session
        caster = item['source']
        target = item['target']
        dc = item['dc']
        damage = item['damage']

        save = SaveCheck.make(target, 'intelligence', dc, battle=battle)
        dmg = damage.result() // 2 if save else damage.result()
        target.take_damage(dmg, battle=battle, damage_type='psychic')
        if not save:
            TimedConditionEffect.apply_to(target, 'incapacitated', source=caster, battle=battle)
        session.event_manager.received_event({
            'event': 'raulothims_psychic_lance',
            'source': caster,
            'target': target,
            'saved': bool(save),
            'damage': dmg,
        })
