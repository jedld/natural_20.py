"""Etherealness — 7th-level conjuration (PHB 2024), self, 8 hours.

You step into the Border Ethereal. While there you can perceive the plane
you left out to 60 feet, and you can affect and be affected only by things
on the Ethereal Plane: creatures on the material plane can neither perceive
nor target you, and you cannot attack, cast on, or interact with them.

Engine model: the creature keeps its square but is sent "off plane"
(``natural20/utils/off_plane.py`` — untargetable and skipped by AoE
gatherers, like Banishment/Blink) and gets an ``action_restriction``
effect forbidding attacks, spells and interaction. Ethereal movement and
seeing 60 ft into the material plane are not modelled (documented
simplification); the creature returns when the duration expires or the
effect is dispelled.
"""
from __future__ import annotations

import uuid

from natural20.spell.spell import Spell


class EtherealnessEffect:
    """Registered ``ethereal`` effect: off-plane + action restrictions."""

    def __init__(self, source, target):
        self.source = source
        self.target = target
        self.uid = f"etherealness:{uuid.uuid4().hex[:10]}"
        self.ended = False

    @property
    def id(self):
        return self.uid

    def __str__(self):
        return 'ethereal'

    def label(self):
        return 'Ethereal'

    def apply_to(self, target, duration):
        from natural20.utils.off_plane import send_off_plane
        send_off_plane(target, 'ethereal', source=self.source)
        target.register_effect('action_restriction', EtherealnessEffect,
                               effect=self, source=self.source, duration=duration)

    @staticmethod
    def action_restriction(entity, opt=None):
        return list((opt or {}).get('value') or []) + ['attack', 'spell', 'interact']

    def dismiss(self, entity, _descriptor=None, opts=None):
        if self.ended:
            return
        self.ended = True
        from natural20.utils.off_plane import return_to_plane
        battle = getattr(entity, 'battle', None)
        return_to_plane(entity, battle)


class EtherealnessSpell(Spell):
    def build_map(self, action):
        return action.clone()

    def resolve(self, entity, battle, spell_action, _battle_map):
        return [{
            'type': 'etherealness',
            'source': entity,
            'target': entity,
            'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'etherealness':
            return
        if session is None:
            session = battle.session
        target = item.get('target')
        source = item.get('source')
        if target is None or source is None:
            return
        duration = int((item.get('spell') or {}).get('duration_seconds', 28800) or 28800)
        effect = EtherealnessEffect(source, target)
        effect.apply_to(target, duration)
        session.event_manager.received_event({
            'event': 'etherealness',
            'source': source,
            'target': target,
        })
