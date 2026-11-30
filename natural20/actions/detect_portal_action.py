"""Detect Portal — Horizon Walker 3rd level (XGE p.15).

As a bonus action, you magically sense portals within a mile of you,
learning their location and where they lead.

Engine model: scans the current map for authored portal markers — map
objects with a ``portal: true`` property (or teleporter objects) and map
annotations of type ``portal`` — and logs what it finds. The knowledge is
also carried as a short-lived ``detect_portal`` effect so the LLM battle
context can mention it.
"""

from __future__ import annotations

from natural20.action import Action
from natural20.utils.class_feature_registry import register_class_feature

SCAN_SECONDS = 600


def _is_portal(obj):
    props = getattr(obj, 'properties', None) or {}
    if props.get('portal'):
        return True
    kind = str(getattr(obj, 'kind', '') or props.get('kind') or props.get('type') or '')
    return kind in ('teleporter', 'portal')


def scan_portals(battle, entity):
    """Return ``[(label, map, x, y, plane), ...]`` portals on entity's map."""
    found = []
    if battle is None:
        return found
    battle_map = battle.map_for(entity)
    if battle_map is None:
        return found
    for obj, pos in list((getattr(battle_map, 'interactable_objects', None) or {}).items()):
        if obj is None or obj is entity or not _is_portal(obj):
            continue
        if not pos:
            continue
        props = getattr(obj, 'properties', None) or {}
        label = getattr(obj, 'name', None) or props.get('label') or 'Portal'
        found.append((str(label), getattr(battle_map, 'name', ''),
                      int(pos[0]), int(pos[1]),
                      str(props.get('destination') or props.get('plane') or 'unknown plane')))
    from natural20.map_annotations import list_map_annotations
    for entry in list_map_annotations(getattr(battle_map, 'properties', None)):
        if str(entry.get('type') or entry.get('kind') or '') != 'portal':
            continue
        found.append((str(entry.get('annotation') or entry.get('name') or 'Portal'),
                      getattr(battle_map, 'name', ''),
                      int(entry.get('x') or 0), int(entry.get('y') or 0),
                      str(entry.get('plane') or entry.get('destination') or 'unknown plane')))
    return found


class DetectPortalAction(Action):
    @staticmethod
    def can(entity, battle):
        if not entity.class_feature('detect_portal'):
            return False
        if battle is not None and battle.entity_state_for(entity) is not None:
            return entity.total_bonus_actions(battle) > 0
        return True

    def label(self):
        return "Detect Portal"

    def button_image(self):
        return 'detect_portal'

    def __str__(self):
        return "DetectPortal"

    __repr__ = __str__

    def build_map(self):
        return self

    @staticmethod
    def build(session, source):
        return DetectPortalAction(session, source).build_map()

    def resolve(self, session, battle_map=None, opts=None):
        battle = (opts or {}).get('battle')
        self.result = [{
            'type': 'detect_portal',
            'source': self.source,
            'portals': scan_portals(battle, self.source),
            'action_cost': 'bonus_action',
            'battle': battle,
        }]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'detect_portal':
            return
        if session is None and battle is not None:
            session = battle.session
        source = item['source']
        portals = item.get('portals') or []
        if battle is not None and item.get('action_cost'):
            battle.consume(source, item['action_cost'])
        if session is not None:
            session.event_manager.received_event({
                'event': 'detect_portal',
                'source': source,
                'portals': portals,
                'visibility': 'dm',
            })


register_class_feature(
    feature_id='detect_portal',
    action_class=DetectPortalAction,
)
