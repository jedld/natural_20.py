"""Aid — 2nd-level abjuration (SRD 5.1 / SRD 5.2.1).

As an action you lay hands on up to three creatures within 30 feet (SRD
5.2.1; the 2014 wording says six — the YAML ``max_targets`` picks the
count); each target's Hit Point maximum and current Hit Points increase by
5 for 8 hours. Casting with a higher-level slot raises the bonus by 5 per
slot level above 2nd.

The maximum-HP lift is a generic stacked ``max_hp_bonus`` effect handled in
``Entity.max_hp``, so healing, overheal clamping and massive-damage checks
all see the raised maximum; when the effect expires the maximum drops back
(see ``docs/RULESETS.md`` -> "Aid and max-HP bonuses").
"""
from __future__ import annotations

from natural20.spell.spell import Spell


class AidSpell(Spell):
    def build_map(self, orig_action):
        max_targets = int(self.properties.get('max_targets', 3) or 3)

        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action

        return {
            'param': [{
                'type': 'select_target',
                'num': max_targets,
                'range': int(self.properties.get('range', 30) or 30),
                'target_types': ['allies', 'self'],
            }],
            'next': set_target,
        }

    def resolve(self, entity, battle, spell_action, battle_map):
        at_level = int(getattr(spell_action, 'at_level', None) or self.properties.get('level', 2) or 2)
        bonus = 5 * max(1, at_level - 1)
        targets = spell_action.target if isinstance(spell_action.target, (list, tuple)) else [spell_action.target]
        return [{
            'type': 'aid',
            'source': entity,
            'target': list(targets),
            'effect': self,
            'spell': self.properties,
            'bonus': bonus,
        }]

    @staticmethod
    def max_hp_bonus(entity, opt=None):
        opt = opt or {}
        effect = opt.get('effect')
        value = int((opt.get('value') or 0))
        if effect is None:
            return value
        return value + int(effect.properties.get('aid_bonus', 5) or 5)

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'aid':
            return
        if session is None and battle is not None:
            session = battle.session
        source = item['source']
        bonus = int(item.get('bonus', 5) or 5)
        duration = int((item.get('spell') or {}).get('duration_seconds', 8 * 60 * 60))
        spell = item.get('effect')
        # The per-cast bonus rides on the (shared) spell properties object so
        # the stacked handler above can read it.
        try:
            spell.properties['aid_bonus'] = bonus
        except Exception:
            pass
        for target in item.get('target') or []:
            if target is None or target.dead():
                continue
            source.add_casted_effect({
                'target': target,
                'effect': spell,
                'expiration': session.game_time + duration,
            })
            target.register_effect('max_hp_bonus', AidSpell, effect=spell, source=source,
                                   duration=duration)
            # Current HP gain rides on the raised maximum.
            target.heal(bonus)
            session.event_manager.received_event({
                'event': 'spell_buf',
                'spell': spell,
                'source': source,
                'target': target,
                'bonus': bonus,
            })
