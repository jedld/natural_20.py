"""Rope Trick — 2nd-level transmutation (SRD, 1 hour).

Full model on the pocket-dimension system (``natural20.utils.pocket_dimension``):
casting raises a rope at the caster's square (a visible entrance object on the
map, and the Dispel Magic anchor for the whole space) and opens an invisible
doorway at its top into a dynamically generated pocket-dimension map.
**Nobody is transported by the casting itself**: the rope appears and every
creature (the caster included) climbs in on its own — either by moving onto
the rope's square or with the entrance's ``climb_in`` free object interaction.
Only while a creature is inside does it carry the ``rope_trick`` marker plus
``action_restriction`` (attack, spell) and ``targettable = False``, so nothing
leaks out through the doorway; climbing back out lifts all of that again.
Anyone at the entrance (inside *or* outside) can pull the rope up so the
entrance becomes invisible on the original map — while it is stowed nothing
passes through the doorway — and let it back down.

The space lasts ``duration_seconds`` of game time (zone ticking expires it),
ends on Dispel Magic (click the rope square — the zone's square — or the rope
object, which carries a ``.zone`` link), or when the caster dismisses it.
When it ends everyone inside drops out next to the rope, the pocket map is
unregistered, and the rope vanishes.
"""
from __future__ import annotations

from natural20.spell.spell import Spell


class RopeTrickSpell(Spell):
    def __init__(self, session, source, spell_name, details):
        super().__init__(session, source, spell_name, details)
        self.member_uids = ''
        self.zone_id = ''
        self.pocket_map_name = ''

    def __str__(self):
        return 'rope_trick'

    def build_map(self, orig_action):
        action = orig_action.clone()
        action.target = self.source
        return action

    def resolve(self, entity, battle, spell_action, battle_map):
        try:
            square = list(battle_map.position_of(entity))
        except Exception:
            square = None
        return [{
            'type': 'rope_trick',
            'source': entity,
            'target': entity,
            'effect': self,
            'spell': self.properties,
            'square': square,
        }]

    @staticmethod
    def action_restriction(entity, opts=None):
        return list((opts or {}).get('value') or []) + ['attack', 'spell']

    @staticmethod
    def rope_trick(entity, opts=None):
        return True

    def members(self):
        """The creatures currently inside the space (zone membership wins;
        ``member_uids`` is the legacy/save fallback)."""
        zone = self.zone()
        session = getattr(self.source, 'session', None) or self.session
        if zone is not None:
            uids = zone.member_uid_list()
        else:
            uids = [u for u in str(self.member_uids or '').split(',') if u]
        out = []
        for uid in uids:
            member = session.entity_by_uid(uid) if session is not None else None
            if member is not None:
                out.append(member)
        return out

    # --- pocket dimension plumbing ------------------------------------------

    def zone(self, battle=None):
        """The live ``PocketDimensionZone`` for this cast, if any."""
        from natural20.utils.pocket_dimension import PocketDimensionZone, find_pocket_zone
        for entry in list(getattr(self.source, 'casted_effects', None) or []):
            if isinstance(entry, dict) and entry.get('effect') is self:
                target = entry.get('target')
                if isinstance(target, PocketDimensionZone) and not getattr(target, '_dismissed', False):
                    return target
        session = getattr(self.source, 'session', None) or self.session
        if session is None:
            return None
        return find_pocket_zone(
            session,
            zone_id=getattr(self, 'zone_id', '') or None,
            map_name=getattr(self, 'pocket_map_name', '') or None,
            battle=battle,
        )

    # --- on-entry / on-exit hooks (called by PocketDimensionZone) -----------

    def _duration(self):
        return int((self.properties or {}).get('duration_seconds', 3600) or 3600)

    def on_member_enter(self, entity):
        """Apply the inside-the-space state: untargetable from outside plus
        the no-attack/no-spell restriction, and track the member so dismissal
        and expiry can find it."""
        if entity is None or not hasattr(entity, 'register_effect'):
            return
        source = self.source
        for key in ('rope_trick', 'action_restriction'):
            entity.register_effect(key, RopeTrickSpell, effect=self,
                                    source=source, duration=self._duration())
        entity.targettable = False
        if source is not None:
            casted = getattr(source, 'casted_effects', None)
            already = isinstance(casted, list) and any(
                isinstance(d, dict) and d.get('effect') is self
                and d.get('target') is entity
                for d in casted
            )
            if not already:
                session = getattr(source, 'session', None) or self.session
                start = getattr(session, 'game_time', 0) if session is not None else 0
                source.add_casted_effect({'target': entity, 'effect': self,
                                          'expiration': start + self._duration()})

    def on_member_exit(self, entity):
        """Climbing back out: the creature is targetable again and no longer
        restricted."""
        if entity is None:
            return
        if hasattr(entity, 'targettable'):
            entity.targettable = True
        for key in ('rope_trick', 'action_restriction'):
            effects = getattr(entity, 'effects', {}).get(key) or []
            kept = [f for f in effects if f.get('effect') is not self]
            if kept:
                entity.effects[key] = kept
            elif key in getattr(entity, 'effects', {}):
                entity.effects.pop(key, None)
        source = self.source
        if source is not None:
            casted = getattr(source, 'casted_effects', None)
            if isinstance(casted, list):
                source.casted_effects = [
                    d for d in casted
                    if not (isinstance(d, dict) and d.get('effect') is self
                            and d.get('target') is entity)
                ]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'rope_trick':
            return None
        from natural20.utils.pocket_dimension import create_pocket_dimension

        source, effect = item['source'], item['effect']
        session = session or (battle.session if battle is not None else source.session)
        battle_map = battle.map_for(source) if battle is not None else session.map_for(source)
        if battle_map is None:
            return None
        square = item.get('square')
        if not square:
            square = list(battle_map.position_of(source))

        props = effect.properties or {}
        duration = int(props.get('duration_seconds', 3600) or 3600)

        zone = create_pocket_dimension(
            session, source, battle, battle_map, square,
            name='rope_trick',
            label=props.get('pocket_label') or 'The Rope Trick space',
            capacity=int(props.get('max_creatures', 8) or 8),
            duration_seconds=duration,
            size_ft=int(props.get('pocket_size_ft', 30) or 30),
            illumination=float(props.get('pocket_illumination', 0.9) or 0.9),
            token_image=props.get('entrance_token') or 'rope_trick.png',
            background_image=(props['pocket_background']
                              if 'pocket_background' in props else None),
            narration=props.get('pocket_narration') or '',
            spell=effect,
        )
        effect.zone_id = zone.id
        effect.pocket_map_name = zone.pocket_map_name

        # Owner-side effects: the caster's own entry (sheet display + dismiss)
        # and the entry targeting the zone itself, which Dispel Magic's
        # end_spell_zone routes through the caster's dismiss hook.
        source.add_casted_effect({'target': source, 'effect': effect,
                                  'expiration': session.game_time + duration})
        source.add_casted_effect({'target': zone, 'effect': effect,
                                  'expiration': session.game_time + duration})

        session.event_manager.received_event({
            'event': 'rope_trick', 'source': source, 'target': source,
            'members': [source.label() if hasattr(source, 'label') else str(source)],
            'map': zone.pocket_map_name,
            'zone_id': zone.id,
        })
        return source

    def restore_hooks(self):
        for member in self.members():
            if member.has_effect('rope_trick'):
                member.targettable = False

    def dismiss(self, entity, _descriptor=None, opts=None):
        zone = self.zone()
        if zone is not None and not getattr(zone, '_dismissed', False):
            # Zone teardown ejects everyone inside next to the rope and clears
            # the member-side effects (targettable, restrictions).
            zone.dismiss('dismissed')
            if entity is not None and hasattr(entity, 'targettable') and entity.has_effect('rope_trick'):
                entity.targettable = True
            return
        # Zone already gone (expired mid-save, legacy effect): plain cleanup.
        for member in self.members():
            member.targettable = True
            if member is entity:
                continue
            for key in ('rope_trick', 'action_restriction'):
                effects = member.effects.get(key) or []
                kept = [f for f in effects if f.get('effect') is not self]
                if kept:
                    member.effects[key] = kept
                else:
                    member.effects.pop(key, None)
        if entity is not None and hasattr(entity, 'targettable'):
            entity.targettable = True
