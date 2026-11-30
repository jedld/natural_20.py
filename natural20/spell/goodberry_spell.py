"""Goodberry — 1st-level transmutation (SRD).

Up to ten special berries appear in your hand; eating one regains 1 hit
point and provides as much nourishment as one day of food for a Medium
creature. The berries lose their potency if they have left your grasp by
the end of the day (they are not a long-term ration).

Engine model: the cast adds 10 ``goodberry`` consumables (an
``EffectConsumableItem`` healing 1 HP, see ``templates/items/magic_items.yml``)
to the caster's inventory — shareable with the party through the normal
give/loot interactions. Documented simplifications: the "wither by the end
of the day" expiry is not tracked (the DM can remove leftovers), and each
berry counts as one day of rations by its item text.
"""
from __future__ import annotations

from natural20.spell.spell import Spell

BERRIES_PER_CAST = 10


class GoodberrySpell(Spell):

    def build_map(self, orig_action):
        return {
            'param': [{'type': 'select_emanation', 'range': 0}],
            'next': lambda _target: orig_action,
        }

    def resolve(self, entity, battle, spell_action, battle_map):
        return [{
            'type': 'goodberry', 'source': entity, 'target': entity,
            'count': BERRIES_PER_CAST, 'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'goodberry':
            return None
        source = item.get('source')
        if source is None:
            return None
        count = int(item.get('count') or BERRIES_PER_CAST)
        source.add_item('goodberry', count)
        session = getattr(source, 'session', None) or session
        if session is not None:
            session.event_manager.received_event({
                'event': 'goodberry', 'source': source, 'count': count,
                'spell': item.get('spell') or {},
            })
        return None
