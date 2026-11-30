"""Thaumaturgy — 0th-level transmutation cantrip (SRD).

The caster produces one of these minor magical effects within 30 feet:
booming whispering voice (3× louder, 1 minute), changing flame hues and
flickering, harmless sensory effects (torrent footsteps, sudden chill,
faint phantom sounds), or phantom vibrating excrescences on the caster's
body (1 hour).

Engine model: a free-text choice of the effect, logged to the battle/scene
log for roleplay. Like Dancing Lights the effects are cosmetic and
DM-adjudicated (e.g. Stealth checks against an unnaturally loud voice).
"""
from __future__ import annotations

from natural20.spell.spell import Spell

DEFAULT_EFFECT = "a harmless sensory effect within 30 feet"


class ThaumaturgySpell(Spell):

    def build_map(self, orig_action):
        def set_message(message):
            clone = orig_action.clone()
            clone.message = (message or '').strip() or None
            return clone

        return {
            'param': [{
                'type': 'text_input',
                'field': 'message',
                'label': 'What thaumaturgic effect do you produce?',
                'placeholder': 'booming voice / strange flames / harmless sensory effect',
                'default': DEFAULT_EFFECT,
            }],
            'next': set_message,
        }

    def resolve(self, entity, battle, spell_action, battle_map):
        effect = (getattr(spell_action, 'message', None) or DEFAULT_EFFECT)
        return [{
            'type': 'thaumaturgy', 'source': entity, 'target': entity,
            'message': effect, 'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'thaumaturgy':
            return None
        source = item.get('source')
        session = getattr(source, 'session', None) or session
        if session is not None:
            session.event_manager.received_event({
                'event': 'thaumaturgy', 'source': source,
                'message': item.get('message'),
                'spell': item.get('spell') or {},
            })
        return None
