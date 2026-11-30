"""Longstrider — 1st-level transmutation (SRD), concentration up to 1 hour.

The touched creature's walking speed increases by 10 feet for the duration
(the SRD spell has no upcast scaling).

Engine model: a stacked ``speed_override`` handler that *adds* 10 feet to
the creature's current speed (the same additive pattern Defensive Cast's
Bolster uses), so it composes with the fly-speed / class speed overlays in
``Entity.speed()``.
"""
from __future__ import annotations

import uuid

from natural20.spell.spell import Spell

SPEED_BONUS_FT = 10


class LongstriderEffect:

    def __init__(self, source):
        self.source = source
        self.uid = f"longstrider:{uuid.uuid4().hex[:10]}"
        self.ended = False

    @property
    def id(self):
        return self.uid

    def __str__(self):
        return 'longstrider'

    def label(self):
        return 'Longstrider'

    @staticmethod
    def speed_override(entity, opt=None):
        return int((opt or {}).get('value') or 0) + SPEED_BONUS_FT

    def dismiss(self, entity=None, descriptor=None, opts=None):
        """End the boost. The concentration auto-break passes the *caster*, so
        the stored target is cleaned up as well."""
        if self.ended:
            return
        self.ended = True
        source = self.source
        if source is not None and getattr(source, 'concentration', None) is self:
            source.drop_concentration()
        seen = set()
        targets = []
        for t in (getattr(self, 'target', None), entity):
            if t is not None and id(t) not in seen:
                seen.add(id(t))
                targets.append(t)
        for target in targets:
            target.remove_effect(self.id)
            for effect_type in ('longstrider', 'speed_override'):
                entries = getattr(target, 'effects', {}).get(effect_type)
                if not entries:
                    continue
                target.effects[effect_type] = [
                    d for d in entries if d.get('effect') is not self
                ]


class LongstriderSpell(Spell):

    def build_map(self, orig_action):
        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action

        return {
            'param': [{'type': 'select_target', 'num': 1,
                       'range': self.properties.get('range', 30),
                       'target_types': ['allies', 'self']}],
            'next': set_target,
        }

    def resolve(self, entity, battle, spell_action, battle_map):
        target = spell_action.target
        if target is None or isinstance(target, (list, tuple)):
            return [{'type': 'spell_miss', 'source': entity, 'target': entity,
                     'attack_name': 'Longstrider', 'message': 'no_target',
                     'spell': self.properties}]
        return [{
            'type': 'longstrider', 'source': entity, 'target': target,
            'effect': self, 'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'longstrider':
            return None
        target = item.get('target')
        source = item.get('source')
        if target is None or source is None or isinstance(target, (list, tuple)):
            return None
        if session is None and battle is not None:
            session = battle.session
        spell = item.get('spell') or {}
        duration = int(spell.get('duration_seconds', 3600) or 3600)

        # A new cast ends the caster's previous Longstrider: SpellAction's
        # concentration replacement already dismisses it (Battle.start_concentration
        # auto-breaks the prior concentration).
        effect = LongstriderEffect(source)
        effect.target = target
        target.register_effect('longstrider', LongstriderEffect,
                               effect=effect, source=source, duration=duration)
        target.register_effect('speed_override', LongstriderEffect,
                               method_name='speed_override',
                               effect=effect, source=source, duration=duration)
        source.add_casted_effect({'target': target, 'effect': effect,
                                  'expiration': (session.game_time if session else 0)
                                  + duration})
        if battle is not None and hasattr(battle, 'start_concentration'):
            battle.start_concentration(source, effect)
        else:
            source.concentration_on(effect)
        if session is not None:
            session.event_manager.received_event({
                'event': 'spell_buf', 'source': source, 'target': target,
                'spell': spell, 'effect_name': 'longstrider',
            })
        return effect
