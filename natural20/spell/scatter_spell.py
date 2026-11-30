"""Scatter — 6th-level conjuration (Xanathar's Guide, p.164; 2024 text).

The air quivers around up to five creatures of your choice that you can
see within range. An unwilling creature must succeed on a Wisdom saving
throw to resist this spell. You teleport each affected target to an
unoccupied space that you can see within 120 feet of you; that space must
be on the ground or on a floor.

Engine model (documented simplification): the caster picks ONE destination
point; every affected target lands in the nearest unoccupied visible
square within 5 feet of that point (RAW gives each target its own
destination, up to 120 feet from the caster — the shared budget and the
per-target picker are not modelled in the VTT).
"""
from __future__ import annotations

from natural20.spell.extensions.save_check import SaveCheck
from natural20.spell.spell import Spell

DESTINATION_BUDGET = 120   # feet, from the caster
CLUSTER_RADIUS = 5         # feet, from the chosen point


class ScatterSpell(Spell):
    def build_map(self, orig_action):
        def choose_destination(targets):
            action = orig_action.clone()
            action.target = targets

            def set_destination(point):
                final = action.clone()
                final.scatter_destination = point
                return final

            return {
                'param': [
                    {
                        'type': 'select_empty_space',
                        'num': 1,
                        'range': DESTINATION_BUDGET,
                    }
                ],
                'next': set_destination,
            }

        return {
            'param': [
                {
                    'type': 'select_target',
                    'num': int(self.properties.get('max_targets', 5)),
                    'range': self.properties.get('range', 30),
                    'target_types': ['allies', 'self', 'enemies'],
                }
            ],
            'next': choose_destination,
        }

    def validate(self, battle_map, target=None):
        super().validate(battle_map, target)
        action = self.action
        if battle_map is not None:
            point = getattr(action, 'scatter_destination', None)
            if not point:
                self.errors.append('Scatter needs a destination square')
        return len(self.errors) == 0

    def resolve(self, entity, battle, spell_action, battle_map):
        point = getattr(spell_action, 'scatter_destination', None)
        raw = spell_action.target
        if battle_map is None or not point or raw is None:
            return []
        if isinstance(raw, (list, tuple, set)):
            targets = [t for t in raw if t is not None]
        else:
            targets = [raw]

        from natural20.spell.mass_cure_wounds_spell import casting_ability
        dc = entity.spell_save_dc(casting_ability(entity, self.properties))
        events = []
        for creature in targets:
            hostile = battle is not None and not battle.allies(entity, creature)
            if hostile:
                save = SaveCheck.make(creature, 'wisdom', dc, battle=battle)
                if save:
                    continue
            square = self._square_for(battle_map, entity, int(point[0]), int(point[1]), battle)
            if square is None:
                continue
            events.append({
                'type': 'scatter_step',
                'map': battle_map,
                'target': [square[0], square[1]],
                'from': None,
                'source': creature,
                'spell': self.properties,
                'battle': battle,
                'refresh_map': True,
            })
        if events:
            events.insert(0, {
                'type': 'scatter',
                'source': entity,
                'spell': self.properties,
            })
        return events

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'scatter_step':
            return
        battle_map = item.get('map')
        source = item.get('source')
        point = item.get('target')
        if battle_map is None or source is None or not point:
            return
        tx, ty = int(point[0]), int(point[1])
        if not battle_map.placeable(source, tx, ty, battle):
            # Another scatter target already took the spot: land next to it.
            square = ScatterSpell._square_for(battle_map, source, tx, ty, battle)
            if square is None:
                return
            tx, ty = square
        battle_map.move_to(source, tx, ty, battle)
        if session is None and battle is not None:
            session = battle.session
        if session is not None:
            session.event_manager.received_event({
                'event': 'misty_step',
                'source': source,
                'position': [tx, ty],
                'from': item.get('from'),
            })

    @staticmethod
    def _square_for(battle_map, caster, point_x, point_y, battle):
        """Nearest unoccupied visible square within CLUSTER_RADIUS of the point."""
        squares = battle_map.squares_in_radius((point_x, point_y), CLUSTER_RADIUS,
                                               require_los=False)
        squares = sorted(squares,
                         key=lambda s: abs(s[0] - point_x) + abs(s[1] - point_y))
        for x, y in squares:
            try:
                if not battle_map.can_see_square(caster, [x, y]):
                    continue
                if battle_map.placeable(caster, x, y, battle):
                    return (x, y)
            except Exception:
                continue
        return None
