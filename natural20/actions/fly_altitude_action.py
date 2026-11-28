"""Hover altitude: a flying creature rises or descends above its square.

A flyer can change how high it hovers as part of its movement: climbing or
descending costs 1 foot of flying movement per foot of altitude. The VTT
shows an altitude stepper for flying tokens (2D map and 3D tabletop); both
post this action with an absolute target altitude in feet
(``opts['altitude_ft']``), and the engine clamps the move to the movement
the creature still has (``natural20/utils/elevation.hover_altitude``).

Altitude is relative to the square's floor elevation, so a hovering token
sits ``floor_elevation_ft + altitude_ft`` off the map baseline
(``Entity.elevation_ft()`` already models this, and LOS/light follow).
"""
from __future__ import annotations

from natural20.action import Action
from natural20.utils import elevation as elevation_rules


class FlyAltitudeAction(Action):
    """Change a flyer's hover altitude (feet above the current square)."""

    action_name = 'Fly up or down'

    @staticmethod
    def can(entity, battle=None, options=None):
        """Only flyers hover, and only with movement left (in combat)."""
        if not (hasattr(entity, 'is_flying') and entity.is_flying()):
            return False
        if battle is not None and entity.available_movement(battle) <= 0:
            return False
        return True

    def __init__(self, session, source, action_type='fly_altitude', opts=None):
        super().__init__(session, source, action_type, opts)
        opts = opts or {}
        self.target_altitude_ft = opts.get('altitude_ft')
        if self.target_altitude_ft is None:
            self.target_altitude_ft = getattr(source, 'altitude_ft', 0.0)

    def to_dict(self):
        hash = super().to_dict()
        hash['target_altitude_ft'] = self.target_altitude_ft
        return hash

    @staticmethod
    def from_dict(hash):
        action = FlyAltitudeAction(hash.get('session'), hash.get('source'),
                                   hash.get('action_type', 'fly_altitude'))
        action.target_altitude_ft = hash.get('target_altitude_ft', 0.0)
        return action

    def clone(self):
        action = FlyAltitudeAction(self.session, self.source, self.action_type, self.opts)
        action.target_altitude_ft = self.target_altitude_ft
        return action

    def __str__(self):
        return f"fly to altitude {self.target_altitude_ft} ft"

    def __repr__(self):
        return str(self)

    def build_map(self):
        # No targeting step: the stepper UI supplies the altitude directly.
        return {'action': self, 'param': [], 'next': lambda: self}

    def resolve(self, _session, map, opts=None):
        opts = opts or {}
        battle = opts.get('battle')
        self.result = []
        entity = self.source
        if not (hasattr(entity, 'is_flying') and entity.is_flying()):
            # On the ground: nothing to do (landing is instant elsewhere).
            entity.altitude_ft = 0.0
            return self
        available_ft = None
        if battle is not None:
            available_ft = entity.available_movement(battle)
        current = float(getattr(entity, 'altitude_ft', 0.0) or 0.0)
        altitude_ft, cost_ft = elevation_rules.hover_altitude(
            entity, self.target_altitude_ft, available_ft)
        self.result.append({
            'type': 'fly_altitude',
            'source': entity,
            'battle': battle,
            'from_altitude': current,
            'altitude_ft': altitude_ft,
            'cost_ft': cost_ft,
        })
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if not isinstance(item, dict) or item.get('type') != 'fly_altitude':
            return None
        entity = item.get('source')
        if entity is None:
            return None
        entity.altitude_ft = float(item.get('altitude_ft') or 0.0)
        cost_ft = float(item.get('cost_ft') or 0.0)
        if battle is not None and cost_ft > 0:
            state = battle.entity_state_for(entity)
            if state is not None:
                state['movement'] = (state.get('movement') or 0) - cost_ft
        if session is None and battle is not None:
            session = getattr(battle, 'session', None)
        if session is not None and getattr(session, 'event_manager', None) is not None:
            session.event_manager.received_event({
                'event': 'fly_altitude',
                'source': entity,
                'from_altitude': item.get('from_altitude', 0.0),
                'altitude_ft': entity.altitude_ft,
                'cost_ft': cost_ft,
            })
        return entity
