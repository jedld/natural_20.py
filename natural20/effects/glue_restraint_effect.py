"""A mundane-alchemical restraint: the target is glued in place.

Used by Sovereign Glue (``item_class: EffectConsumableItem`` with a
``restraint:`` block, see ``natural20/item_library/effect_consumable.py``).
The bearer is Restrained (speed 0) until it or an ally breaks free with a
Strength (Athletics) check (``BreakFreeAction``,
``natural20/actions/break_free_action.py``). Universal solvent (RAW) or any
effect that removes statuses also ends it.
"""
from __future__ import annotations

import uuid


class GlueRestraintEffect:
    def __init__(self, source, target, escape_dc=20, escape_skill='athletics',
                 label='Glued'):
        self.source = source
        self.target = target
        self.escape_dc = int(escape_dc)
        self.escape_skill = str(escape_skill or 'athletics')
        self.escape_label = str(label or 'Glued')
        self.uid = f"glue_restraint:{uuid.uuid4().hex[:10]}"
        self.ended = False

    @property
    def id(self):
        return self.uid

    def __str__(self):
        return 'restrained'

    def label(self):
        return self.escape_label

    def apply_to(self, target, duration=None):
        statuses = getattr(target, 'statuses', None)
        if isinstance(statuses, list) and 'restrained' not in statuses:
            statuses.append('restrained')
        target.register_effect('escapable_restraint', GlueRestraintEffect,
                               effect=self, source=self.source, duration=duration)

    @staticmethod
    def escapable_restraint(entity, opt=None):
        return True

    def break_free(self, creature, by=None):
        """Ends the restraint (called by ``BreakFreeAction`` on a success)."""
        self.end(creature)

    def end(self, target=None, by=None):
        if self.ended:
            return
        self.ended = True
        target = target if target is not None else self.target
        if target is None:
            return
        try:
            target.remove_effect(self)
        except Exception:
            pass
        others = [e for e in (getattr(target, 'effects', None) or {}).get('escapable_restraint', [])
                  if e is not None and (e.get('effect') if isinstance(e, dict) else e) is not self]
        statuses = getattr(target, 'statuses', None)
        if not others and isinstance(statuses, list) and 'restrained' in statuses:
            statuses.remove('restrained')
        session = getattr(target, 'session', None)
        if session is not None:
            session.event_manager.received_event({
                'event': 'effect_ended', 'source': by or target, 'target': target,
                'effect_name': self.escape_label,
            })

    def dismiss(self, entity, _descriptor=None, opts=None):
        self.end(entity)
