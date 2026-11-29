"""Build a battle from a map's placed entities and run the script opening.

``start_scripted_battle`` is the engine half of ``battle_script:``: it
creates the :class:`Battle`, adds every placed (living, non-object) entity
with its authored faction group, rolls initiative via ``battle.start()`` and
runs the ``on_battle_start`` steps. The webapp passes a ``controller_for``
factory so human players keep their WebControllers while NPCs follow the
script's ``combat.controller`` default.
"""

from __future__ import annotations

from typing import Callable, List, Optional, Tuple

from natural20.battle import Battle


def scripted_combatants(battle_map, combat_cfg=None) -> List[Tuple[object, str]]:
    """``(entity, group)`` for every placeable combatant on ``battle_map``.

    ``combat_cfg`` (the script's ``combat:`` block) supports ``groups:``
    (faction filter) and ``exclude:`` (entity_uid list).
    """
    cfg = combat_cfg if isinstance(combat_cfg, dict) else {}
    groups_filter = ({str(g).lower() for g in cfg['groups']}
                     if cfg.get('groups') else None)
    exclude = {str(u) for u in (cfg.get('exclude') or [])}

    out: List[Tuple[object, str]] = []
    for entity in list(battle_map.entities.keys()):
        try:
            if getattr(entity, 'object', lambda: False)():
                continue
            if entity.dead():
                continue
        except Exception:
            continue
        uid = str(getattr(entity, 'entity_uid', '') or '')
        if uid in exclude:
            continue
        group = getattr(entity, 'group', None)
        if group is None and isinstance(getattr(entity, 'properties', None), dict):
            group = entity.properties.get('group')
        group = str(group or 'a')
        if groups_filter is not None and group.lower() not in groups_filter:
            continue
        out.append((entity, group))
    return out


def start_scripted_battle(session, battle_map, script, *,
                          controller_for: Optional[Callable] = None,
                          animation_log_enabled: bool = False) -> Battle:
    """Create + start the scripted battle and run ``on_battle_start`` steps.

    ``controller_for(entity) -> controller | None`` assigns combat
    controllers (optional; without it entities have no controller, i.e.
    manual-style turns).
    """
    from natural20.scripting.steps import execute_steps

    script = script or {}
    battle = Battle(session, battle_map, animation_log_enabled=animation_log_enabled)
    for entity, group in scripted_combatants(battle_map, script.get('combat')):
        controller = controller_for(entity) if controller_for else None
        battle.add(entity, group, controller=controller)
    battle.start()
    battle.script_end_battle = False
    execute_steps(script.get('on_battle_start'), battle=battle, session=session,
                  battle_map=battle_map)
    return battle
