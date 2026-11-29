"""Generic scripted damage application (environmental hazards, damage steps).

Mirrors the lava hazard path (``natural20.item_library.lava_tile``): roll the
dice, log a console line, then route through ``Entity.take_damage`` so death
attribution, massive damage and deferral all behave like any other damage.
"""

from __future__ import annotations

from typing import Iterable, Optional

from natural20.die_roll import DieRoll


def apply_script_damage(entities: Iterable, *, battle, session=None,
                        dice: str = '1d8', damage_type: str = 'fire',
                        save: Optional[dict] = None, label: str = None,
                        source=None) -> int:
    """Deal ``dice`` of ``damage_type`` to each entity.

    ``save`` (optional): ``{dc: 12, ability: dexterity, half: true}`` — a
    successful save halves the damage (or negates it with ``half: false``).
    Immune creatures take nothing. Returns the number of creatures damaged.
    """
    label = str(label or 'the environment')
    session = (session
               or getattr(battle, 'session', None)
               or None)
    event_manager = getattr(session, 'event_manager', None)
    hit_count = 0

    for entity in list(entities or []):
        if entity is None:
            continue
        try:
            if entity.dead():
                continue
        except Exception:
            continue
        try:
            if entity.immune_to(damage_type):
                continue
        except Exception:
            pass

        damage_type = str(damage_type or 'fire')
        roll = DieRoll.roll(str(dice))
        dmg = roll.result() if hasattr(roll, 'result') else int(roll)

        succeeded = False
        if isinstance(save, dict) and save.get('dc') is not None:
            dc = int(save['dc'])
            ability = str(save.get('ability') or save.get('save') or 'dexterity')
            try:
                save_roll = entity.save_throw(ability, battle,
                                              {'is_magical': bool(save.get('magical', True)),
                                               'dc': dc})
                succeeded = save_roll.result() >= dc
            except Exception:
                succeeded = False
            if succeeded:
                if save.get('half', True):
                    dmg = max(0, int(dmg) // 2)
                else:
                    if event_manager is not None:
                        event_manager.received_event({
                            'event': 'console',
                            'source': source,
                            'target': entity,
                            'message': (f"{entity} succeeds their {ability} save "
                                        f"against {label} and takes no damage."),
                        })
                    continue

        if event_manager is not None:
            event_manager.received_event({
                'event': 'console',
                'source': source,
                'target': entity,
                'message': (f"{entity} takes {dmg} {damage_type} damage from "
                            f"{label} ({dice})."),
            })
        entity.take_damage(int(dmg), battle=battle, damage_type=damage_type,
                           session=session, item={'source': source} if source else None)
        hit_count += 1
    return hit_count
