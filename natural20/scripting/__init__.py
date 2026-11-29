"""Declarative battle scripts for maps and campaigns.

A **battle script** is a plain-YAML configuration (never code) that can arm a
map to start combat the moment the map loads — placing every placed entity on
the initiative — and run scripted effects around that battle: timed force
barriers around each party, per-round environmental hazards (top of the
round damage), one-off damage steps, messages and battle-end steps.

Layout:

* ``battle_script`` — map YAML key (inline dict, a library name string, or a
  dict with ``extends: <library name>``).
* ``battle_scripts`` — ``game.yml`` library of reusable script definitions.

Modules:

* :mod:`natural20.scripting.battle_script` — resolution + run bookkeeping
  (``session.session_state['battle_scripts']``, save/load safe).
* :mod:`natural20.scripting.runner` — builds the battle from the map's placed
  entities and runs the ``on_battle_start`` steps.
* :mod:`natural20.scripting.steps` — the step vocabulary registry
  (``message``, ``damage``, ``hazard``, ``barrier``, ``end_battle``).
* :mod:`natural20.scripting.zones` — :class:`BattleScriptZone`, a
  save/load-safe :class:`PersistentAoEZone` implementing the recurring
  ``top_of_round`` / turn-boundary environmental ticks.
* :mod:`natural20.scripting.barriers` — force barriers that enclose groups or
  entity sets (reuses the Wall of Force objects).

See ``docs/BATTLE_SCRIPTS.md`` for the full DSL reference.
"""

from natural20.scripting.battle_script import (
    battle_script_for_map,
    clear_active_script,
    get_active_script,
    has_script_run,
    mark_script_run,
    reset_script_run,
    script_is_once,
    script_id,
    set_active_script,
)
from natural20.scripting.runner import scripted_combatants, start_scripted_battle
from natural20.scripting.steps import SCRIPT_STEPS, execute_steps, script_step
from natural20.scripting.zones import BattleScriptZone

__all__ = [
    'battle_script_for_map',
    'clear_active_script',
    'get_active_script',
    'has_script_run',
    'mark_script_run',
    'reset_script_run',
    'script_is_once',
    'script_id',
    'set_active_script',
    'scripted_combatants',
    'start_scripted_battle',
    'SCRIPT_STEPS',
    'execute_steps',
    'script_step',
    'BattleScriptZone',
]
