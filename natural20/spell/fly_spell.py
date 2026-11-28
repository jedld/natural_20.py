"""Fly — 3rd-level transmutation (SRD), concentration up to 10 minutes.

The touched creature gains a flying speed of 60 feet (YAML ``fly_speed``)
while the spell lasts. Like Gaseous Form / Wind Walk this wires real flight
into the engine: a ``fly_speed`` effect plus ``Entity.fly()``, so elevation
edges (cliffs, pits) stop applying to the target's movement
(``natural20/utils/elevation.py`` checks ``is_flying()``) and its movement
speed switches to the fly speed. When the spell ends (expiry, concentration
break or dismiss) a creature that cannot fly on its own lands.
"""
from __future__ import annotations

import uuid

from natural20.spell.spell import Spell

FLY_SPEED = 60


class FlyEffect:
    """Registered ``fly_speed`` effect; ends by landing the target."""

    def __init__(self, source, target, speed=FLY_SPEED, added_status=True,
                 granted_flight=False):
        self.source = source
        self.target = target
        self.speed = int(speed or FLY_SPEED)
        self.added_status = bool(added_status)
        self.granted_flight = bool(granted_flight)
        self.uid = f"fly_spell:{uuid.uuid4().hex[:10]}"
        self.ended = False

    @property
    def id(self):
        return self.uid

    def __str__(self):
        return 'fly_spell'

    def label(self):
        return 'Fly'

    @staticmethod
    def fly_speed(entity, opt=None):
        effect = (opt or {}).get('effect')
        return int(getattr(effect, 'speed', FLY_SPEED) or 0)

    def apply_to(self, target, duration):
        target.register_effect('fly_speed', FlyEffect, effect=self,
                               source=self.source, duration=duration)

    def dismiss(self, entity, _descriptor=None, opts=None):
        """End the flight: drop concentration, effects, status; land the target."""
        if self.ended:
            return
        self.ended = True
        target = self.target
        source = self.source
        if source is not None and getattr(source, 'concentration', None) is self:
            source.drop_concentration()
        if target is None or isinstance(target, str):
            return
        if target is not entity and hasattr(target, 'remove_effect'):
            target.remove_effect(self)
        if self.added_status and 'flying' in (getattr(target, 'statuses', None) or []):
            target.statuses.remove('flying')
        if self.granted_flight and hasattr(target, 'fly_speed') and not target.fly_speed():
            target._granted_flight = False
            # SRD Fly: "When the spell ends, the target falls if it is still
            # aloft, unless it can stop the fall." A creature with no flying
            # speed of its own drops from its hover altitude (1d6 per 10 ft).
            if hasattr(target, 'fall_if_airborne'):
                target.fall_if_airborne(session=target.session,
                                        cause='the Fly spell ends and falls')
            elif hasattr(target, 'land'):
                target.land()


class FlySpell(Spell):
    def build_map(self, orig_action):
        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action

        return {
            'param': [{
                'type': 'select_target',
                'num': 1,
                'range': self.properties.get('range', 5),
                'target_types': ['allies', 'self'],
            }],
            'next': set_target,
        }

    def resolve(self, entity, battle, spell_action, battle_map):
        target = spell_action.target
        if isinstance(target, (list, tuple)):
            creatures = [t for t in target if not isinstance(t, (list, tuple))]
            target = creatures[0] if creatures else entity
        return [{
            'type': 'fly_spell',
            'source': entity,
            'target': target or entity,
            'effect': self,
            'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'fly_spell':
            return None
        source, target = item['source'], item['target']
        if target is None or isinstance(target, (list, tuple)):
            return None
        if session is None:
            session = battle.session if battle is not None else source.session
        spell = item.get('spell') or {}
        duration = int(spell.get('duration_seconds', 600))
        speed = int(spell.get('fly_speed', FLY_SPEED))
        added = 'flying' not in (getattr(target, 'statuses', None) or [])
        if added:
            target.statuses.append('flying')
        granted = not (target.properties.get('speed_fly') or 0)
        effect = FlyEffect(source, target, speed=speed, added_status=added,
                           granted_flight=granted)
        effect.apply_to(target, duration)
        source.add_casted_effect({'target': target, 'effect': effect,
                                  'expiration': session.game_time + duration})
        if granted:
            target._granted_flight = True
        if hasattr(target, 'fly'):
            target.fly()
        if battle is not None and hasattr(battle, 'start_concentration'):
            battle.start_concentration(source, effect)
        else:
            source.concentration_on(effect)
        session.event_manager.received_event({
            'event': 'spell_buf',
            'spell': spell,
            'source': source,
            'target': target,
        })
        return target
