"""Zone of Truth — 2nd-level enchantment (SRD 5.1 / SRD 5.2.1).

You create a 15-foot-radius sphere of guarded honesty (range 60 ft, no
concentration in SRD 5.2.1, 10 minutes; 2014 concentration is handled by
the YAML ``concentration`` flag). A creature that enters the area for the
first time on a turn or starts its turn there makes a Charisma saving
throw. On a failed save it cannot speak a deliberate lie while in the
radius; the caster knows whether each save succeeded (the result is logged
to the battle log).

Engine model: the sphere is a ``PersistentAoEZone`` (no concentration) and
a failed save attaches a ``zone_of_truth`` effect on the creature whose
``action_restriction`` handler forbids the ``speak`` action kind while the
creature stands in the area. Compelled *truthful* speech is roleplayed by
the DM/VTT chat (the engine blocks the in-combat SpeakAction only).
"""
from __future__ import annotations

from natural20.environment_zones import register_persistent_zone
from natural20.spell.extensions.persistent_zone import PersistentAoEZone
from natural20.spell.spell import Spell


class ZoneOfTruthEffect:
    """Attached to a creature that failed the save: truthful-forced."""

    def __init__(self, source, zone):
        self.source = source
        self.zone = zone
        self.id = f'zone_of_truth:{id(self)}'

    def __str__(self):
        return 'zone_of_truth'

    def in_area(self, entity):
        battle = getattr(entity, 'session', None)
        battle = getattr(battle, 'current_battle', None) or battle
        battle_map = None
        if self.zone is not None:
            battle_map = self.zone.map
        if battle_map is None:
            return True
        pos = battle_map.entity_or_object_pos(entity)
        if pos is None:
            return False
        return self.zone.contains(tuple(pos))

    @staticmethod
    def action_restriction(entity, opt=None):
        kinds = list((opt or {}).get('value') or [])
        effect = (opt or {}).get('effect')
        if effect is None:
            return kinds
        if effect.in_area(entity):
            kinds.append('speak')
        return kinds

    def dismiss(self, entity, effect, opts=None):
        self.end(entity)

    def end(self, entity=None):
        target = entity if entity is not None else self.target
        if target is None:
            return
        statuses = getattr(target, 'statuses', None)
        if isinstance(statuses, list):
            while 'zone_of_truth' in statuses:
                statuses.remove('zone_of_truth')
        try:
            target.remove_effect('action_restriction')
        except Exception:
            pass

    def restore_hooks(self):
        # No entity event hooks; zone containment is evaluated on demand.
        pass


class ZoneOfTruthZone(PersistentAoEZone):
    __slots__ = ('source', 'dc', '_struck', '_afflicted')

    zone_name = 'zone_of_truth'

    def __init__(self, source, battle, battle_map, spell, squares, dc,
                 duration_rounds=100):
        super().__init__(
            owner=source,
            battle=battle,
            map=battle_map,
            squares=list(squares),
            name=self.zone_name,
            shape='sphere',
            duration_rounds=duration_rounds,
            concentration=False,
            spell=spell,
        )
        self.source = source
        self.dc = dc
        self._struck = {}
        self._afflicted = []

    def contains(self, pos):
        return tuple(pos) in set(self.squares)

    def _turn_key(self):
        battle = self.battle
        if battle is None:
            return ('env',)
        return (battle.current_round(), getattr(battle, 'current_turn_index', 0))

    def force_save(self, entity, reason='enter'):
        """Charisma save; failure attaches the truthful-forced effect."""
        if entity is None or entity is self.source:
            return None
        if getattr(entity, 'dead', lambda: True)():
            return None
        if not hasattr(entity, 'save_throw'):
            return None
        key = self._turn_key()
        uid = getattr(entity, 'entity_uid', id(entity))
        if self._struck.get(uid) == key:
            return None
        self._struck[uid] = key

        battle = self.battle
        dc = self.dc
        roll = entity.save_throw('charisma', battle=battle,
                                 opts={'dc': dc, 'source': self.source})
        saved = roll.result() >= dc
        session = getattr(entity, 'session', None)
        if session is not None:
            session.event_manager.received_event({
                'event': 'zone_of_truth_save',
                'source': self.source,
                'target': entity,
                'roll': roll,
                'dc': dc,
                'saved': saved,
                'reason': reason,
            })
        if not saved:
            self._attach(entity)
        return saved

    def _attach(self, entity):
        uid = getattr(entity, 'entity_uid', id(entity))
        for entry in self._afflicted:
            if entry[0] == uid:
                return
        effect = ZoneOfTruthEffect(self.source, self)
        effect.target = entity
        entity.register_effect('action_restriction', ZoneOfTruthEffect,
                               effect=effect, source=self.source, duration=600)
        statuses = getattr(entity, 'statuses', None)
        if isinstance(statuses, list) and 'zone_of_truth' not in statuses:
            statuses.append('zone_of_truth')
        self._afflicted.append((uid, entity, effect))

    def on_enter(self, entity):
        self.force_save(entity, reason='enter')

    def on_turn_start(self, entity):
        self.force_save(entity, reason='turn_start')

    def dismiss(self):
        for _uid, entity, effect in self._afflicted:
            try:
                effect.end(entity)
            except Exception:
                pass
        self._afflicted = []
        super().dismiss()


class ZoneOfTruthSpell(Spell):
    def build_map(self, orig_action):
        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action

        radius = int(self.properties.get('radius', 15) or 15)
        return {
            'param': [{
                'type': 'select_square',
                'preview_radius': radius,
                'range': int(self.properties.get('range', 60) or 60),
            }],
            'next': set_target,
        }

    def resolve(self, entity, battle, spell_action, battle_map):
        dc = entity.spell_save_dc('charisma') if hasattr(entity, 'spell_save_dc') else 10
        return [{
            'type': 'zone_of_truth',
            'source': entity,
            'target': spell_action.target,
            'effect': self,
            'spell': self.properties,
            'map': battle_map,
            'dc': dc,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'zone_of_truth':
            return
        if session is None and battle is not None:
            session = battle.session
        source = item['source']
        battle_map = item.get('map') or (battle.map_for(source) if battle else None)
        if battle_map is None or item.get('target') is None:
            return
        x, y = item['target'][0], item['target'][1]
        radius = int((item.get('spell') or {}).get('radius', 15) or 15)
        squares = battle_map.squares_in_radius((x, y), radius) \
            if hasattr(battle_map, 'squares_in_radius') else [(x, y)]
        duration = int((item.get('spell') or {}).get('duration_seconds', 600))
        zone = ZoneOfTruthZone(source, battle, battle_map, item.get('effect'),
                               squares, int(item.get('dc', 10) or 10),
                               duration_rounds=max(1, duration // 6))
        register_persistent_zone(zone, battle)

        caster_effect = ZoneOfTruthEffect(source, zone)
        source.add_casted_effect({
            'target': (x, y),
            'effect': caster_effect,
            'expiration': session.game_time + duration if session else None,
        })

        # Creatures already standing in the area save immediately.
        for occupant in zone.occupants():
            zone.force_save(occupant, reason='enter')

        session.event_manager.received_event({
            'event': 'zone_of_truth',
            'source': source,
            'target': (x, y),
            'spell': item.get('effect'),
        })
        return zone
