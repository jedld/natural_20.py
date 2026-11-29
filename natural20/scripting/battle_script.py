"""Battle script lookup and run bookkeeping.

Scripts live entirely in YAML:

* ``battle_script`` — top-level map YAML key. Either an inline script dict,
  a string naming an entry in the campaign ``battle_scripts`` library, or a
  dict with ``extends: <library name>`` (the map dict's top-level keys
  override the library entry's).
* ``battle_scripts`` — ``game.yml`` library: ``{<name>: <script dict>}``.

A script dict::

    battle_script:
      id: pvp_arena          # bookkeeping id (defaults to the map name)
      trigger: on_map_load   # on_map_load | manual
      once: true             # don't re-arm after the battle ended (default)
      combat:
        groups: [a, b]       # optional: restrict which placed groups fight
        exclude: []          # entity_uids to leave out of the battle
        controller: ai       # default controller kind for non-human entities
      on_battle_start:       # steps run right after Battle.start()
        - message: "..."
        - barrier: {...}
        - hazard: {...}
      on_battle_end:         # steps run when the scripted battle ends
        - message: "..."

Run bookkeeping is stored in ``session.session_state['battle_scripts']``
(plain values only), so ``once:`` gating and the active-script pointer survive
save/load. Recurring effects themselves are durable as ``!persistent_zone``
zones registered on the battle.
"""

from __future__ import annotations

import copy
from typing import Optional

STATE_KEY = 'battle_scripts'


def _library(session) -> dict:
    return (getattr(session, 'game_properties', None) or {}).get('battle_scripts') or {}


def battle_script_for_map(session, battle_map) -> Optional[dict]:
    """Resolve the (possibly library-backed) battle script for one map.

    Returns a plain deep-copied dict, or ``None`` when the map has no script.
    """
    props = getattr(battle_map, 'properties', None) or {}
    raw = props.get('battle_script')
    if raw is None:
        return None
    if isinstance(raw, str):
        entry = _library(session).get(raw)
        return copy.deepcopy(entry) if isinstance(entry, dict) else None
    if not isinstance(raw, dict):
        return None
    script = copy.deepcopy(raw)
    base_name = script.pop('extends', None) or script.pop('uses', None)
    if base_name:
        base = _library(session).get(str(base_name))
        if isinstance(base, dict):
            merged = copy.deepcopy(base)
            merged.update(script)
            script = merged
    return script


def script_id(script: dict, battle_map) -> str:
    return str((script or {}).get('id') or getattr(battle_map, 'name', None) or 'battle_script')


def script_is_once(script: dict) -> bool:
    """``once`` defaults to True: a script does not re-arm after it ran."""
    return bool((script or {}).get('once', True))


def _state(session) -> dict:
    if getattr(session, 'session_state', None) is None:
        session.session_state = {}
    state = session.session_state.get(STATE_KEY)
    if not isinstance(state, dict):
        state = {'ran': {}, 'active': None}
        session.session_state[STATE_KEY] = state
    state.setdefault('ran', {})
    state.setdefault('active', None)
    return state


def has_script_run(session, sid: str) -> bool:
    return bool(_state(session).get('ran', {}).get(sid))


def mark_script_run(session, sid: str, battle_map=None) -> None:
    _state(session).setdefault('ran', {})[sid] = {
        'map': getattr(battle_map, 'name', None),
    }


def reset_script_run(session, sid: str) -> None:
    _state(session).get('ran', {}).pop(sid, None)


def set_active_script(session, info: Optional[dict]) -> None:
    """Record the scripted battle currently running (plain dict or None)."""
    _state(session)['active'] = info


def get_active_script(session) -> Optional[dict]:
    return _state(session).get('active')


def clear_active_script(session) -> None:
    _state(session)['active'] = None
