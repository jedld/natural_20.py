"""Greater Restoration — 5th-level abjuration (SRD), touch, instantaneous.

You touch a creature and magically remove one of the following effects:

* one level of Exhaustion
* the Charmed or Petrified condition
* a curse (including attunement to a cursed magic item)
* any reduction to one of the target's ability scores
* any reduction to the target's Hit Point maximum

Without an explicit choice (``spell_action.opts['condition']``) the most
debilitating available effect is ended. Engine model: statuses/effects are
ended via the ``lesser_restoration`` helpers; exhaustion drops a level
through ``Entity.set_exhaustion_level``; curse markers are statuses/effects
named ``cursed`` / ``curse``. Ability-score and hit-point-maximum
reductions are not modelled and are only narrated.
"""
from __future__ import annotations

from natural20.spell.lesser_restoration_spell import (
    LesserRestorationSpell,
    curable_conditions,
    end_condition,
)

PRIORITY = ('petrified', 'charmed', 'paralyzed', 'poisoned', 'disease', 'cursed')


def curable_effects(target):
    found = [c for c in ('petrified', 'charmed') if c in (getattr(target, 'statuses', None) or [])]
    found += [c for c in curable_conditions(target) if c not in found]
    statuses = getattr(target, 'statuses', None) or []
    if any(isinstance(s, str) and 'curse' in s.lower() for s in statuses):
        found.append('cursed')
    try:
        if callable(getattr(target, 'exhaustion_level', None)) and target.exhaustion_level() > 0:
            found.append('exhaustion')
    except Exception:
        pass
    return found


class GreaterRestorationSpell(LesserRestorationSpell):
    def resolve(self, entity, battle, spell_action, battle_map):
        target = spell_action.target
        if target is None:
            return []
        if isinstance(target, (list, tuple)):
            target = target[0] if len(target) == 1 else target
        choice = None
        for attr in ('condition',):
            choice = choice or getattr(spell_action, attr, None)
        choice = choice or (getattr(spell_action, 'opts', None) or {}).get('condition')

        curable = curable_effects(target)
        if choice and choice in curable:
            chosen = choice
        elif curable:
            chosen = next((c for c in PRIORITY if c in curable), curable[0])
        else:
            chosen = None

        return [{
            'type': 'greater_restoration',
            'source': entity,
            'target': target,
            'choice': chosen,
            'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'greater_restoration':
            return
        if session is None:
            session = battle.session
        target = item.get('target')
        chosen = item.get('choice')
        ended = None
        if target is not None and chosen:
            if chosen == 'exhaustion':
                try:
                    target.set_exhaustion_level(max(0, target.exhaustion_level() - 1))
                    ended = 'exhaustion'
                except Exception:
                    pass
            elif chosen == 'cursed':
                statuses = getattr(target, 'statuses', None) or []
                for status in list(statuses):
                    if isinstance(status, str) and 'curse' in status.lower():
                        while status in statuses:
                            statuses.remove(status)
                        ended = status
                        break
            else:
                ended = end_condition(target, chosen)
        session.event_manager.received_event({
            'event': 'greater_restoration',
            'source': item.get('source'),
            'target': target,
            'ended': ended,
        })
