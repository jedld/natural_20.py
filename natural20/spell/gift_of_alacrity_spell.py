"""Gift of Alacrity — 1st-level divination (Bigby Presents: Glory of the
Giants, p.186; 2024 wording).

You touch a willing creature. For the duration (8 hours, no concentration;
casting time 10 minutes) the target adds 1d8 to its initiative rolls.

Engine model: a ``gift_of_alacrity`` effect whose handler is consulted by
``Entity.initiative`` (generic ``initiative_dice`` effect key) and adds a
fresh d8 roll to the initiative result.
"""
from __future__ import annotations

import uuid

from natural20.die_roll import DieRoll
from natural20.spell.spell import Spell

DURATION_SECONDS = 8 * 60 * 60
BONUS_DIE = '1d8'


class GiftOfAlacrityEffect:
    """Registered ``initiative_dice`` effect: +1d8 to initiative rolls."""

    def __init__(self, source, target):
        self.source = source
        self.target = target
        self.uid = f"gift_of_alacrity:{uuid.uuid4().hex[:10]}"
        self.ended = False

    @property
    def id(self):
        return self.uid

    def __str__(self):
        return 'gift_of_alacrity'

    def label(self):
        return 'Gift of Alacrity'

    @staticmethod
    def initiative_dice(entity, opt=None):
        return list((opt or {}).get('value') or []) + [BONUS_DIE]

    def dismiss(self, entity, _descriptor=None, opts=None):
        self.ended = True


class GiftOfAlacritySpell(Spell):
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
                    'range': self.properties.get('range', 5),
                    'target_types': ['allies', 'self'],
                }
            ],
            'next': set_target
        }

    def resolve(self, entity, battle, spell_action, _battle_map):
        target = spell_action.target
        if target is None:
            return []
        if isinstance(target, (list, tuple)):
            target = target[0] if len(target) == 1 else target
        return [{
            'type': 'gift_of_alacrity',
            'source': entity,
            'target': target,
            'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'gift_of_alacrity':
            return
        if session is None:
            session = battle.session
        target = item.get('target')
        source = item.get('source')
        if target is None or source is None:
            return
        duration = int((item.get('spell') or {}).get('duration_seconds', DURATION_SECONDS)
                       or DURATION_SECONDS)
        effect = GiftOfAlacrityEffect(source, target)
        target.register_effect('initiative_dice', GiftOfAlacrityEffect,
                               effect=effect, source=source, duration=duration)
        session.event_manager.received_event({
            'event': 'spell_buf',
            'spell': item.get('spell') or {},
            'source': source,
            'target': target,
        })
