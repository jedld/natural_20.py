"""``BattleScriptZone`` — a scripted environmental effect.

One zone class implements the recurring battle-script ticks. The zone is a
:class:`PersistentAoEZone` with ``owner=None`` anchored on its map by name,
so it serializes through the generic ``!persistent_zone`` machinery and
re-registers itself on save/load.

``config`` is a plain dict (authorable in YAML)::

    {
      id: arena_burn,             # dedup key for repeated `hazard` steps
      name: "Scorching Arena",    # shown in the log
      when: top_of_round,         # top_of_round | start_of_turn | end_of_turn
      damage: {dice: 1d8, damage_type: fire, save: {dc: 12, ability: dex}},
      targets: {kind: all},       # see natural20.scripting.targets
      first_round: 1,             # player-facing round the effect starts on
      duration_rounds: null,      # rounds it lasts (null = whole battle)
      combat_only: true,          # dismiss itself when the battle ends
      steps: [],                  # extra script steps run on every tick
      squares: [[x, y], ...],     # optional footprint (null = whole area)
    }
"""

from __future__ import annotations

from typing import Iterable, Optional, Tuple

from natural20.spell.extensions.persistent_zone import PersistentAoEZone


class BattleScriptZone(PersistentAoEZone):
    """A durable battle-script hazard ticking on its configured phase."""

    __slots__ = ("map_name", "config", "_square_set", "_tile_objects")

    def __init__(self, battle_map, config: dict, battle=None,
                 squares: Optional[Iterable[Tuple[int, int]]] = None):
        config = dict(config or {})
        name = str(config.get('name') or config.get('id') or 'battle_script')
        super().__init__(
            owner=None,
            battle=battle,
            map=battle_map,
            squares=squares if squares is not None else [],
            name=name,
            shape='area',
            duration_rounds=None,
            concentration=False,
            spell=None,
        )
        self.config = config
        self.map_name = getattr(battle_map, 'name', None)
        self._square_set = {tuple(s) for s in (squares or [])}
        self._tile_objects = []
        duration = config.get('duration_rounds')
        if battle is not None and duration is not None:
            # A zone created during player round 1 (battle.round == 0) with
            # duration_rounds: 1 expires at the start of player round 2.
            self.expiration_round = (battle.current_round()
                                     + max(1, int(duration)) - 1)

    # --- identity / configuration --------------------------------------

    def zone_id(self):
        value = self.config.get('id')
        return str(value) if value is not None else None

    def phase(self) -> str:
        return str(self.config.get('when') or 'top_of_round')

    def combat_only(self) -> bool:
        return bool(self.config.get('combat_only', True))

    def first_round(self) -> int:
        try:
            return max(1, int(self.config.get('first_round', 1) or 1))
        except (TypeError, ValueError):
            return 1

    # --- geometry (an empty footprint covers the whole map) ------------

    def contains(self, pos) -> bool:
        if not self._square_set:
            return True
        return tuple(pos) in self._square_set

    # --- lifecycle -------------------------------------------------------

    def expired(self) -> bool:
        if self._dismissed:
            return True
        if self.combat_only() and self.battle is None:
            # The scripted battle ended (the zone was demoted to environment
            # ticking): combat-only hazards burn out with the battle.
            return True
        if (self.expiration_round is not None and self.battle is not None
                and self.battle.current_round() > self.expiration_round):
            return True
        return False

    def relink(self, session, map_list):
        """Anchor on the map by name after save/load (owner is None)."""
        if self.map is None and map_list:
            for m in map_list:
                if getattr(m, 'name', None) == self.map_name:
                    self.map = m
                    break
        self._square_set = {tuple(s) for s in (self.squares or [])}

    def on_dismiss(self):
        if self.map is not None:
            for tile in list(self._tile_objects):
                try:
                    if tile in self.map.interactable_objects or tile in self.map.entities:
                        self.map.remove(tile)
                except Exception:
                    pass
        self._tile_objects.clear()

    # --- phase hooks ------------------------------------------------------

    def on_round_start(self, battle):
        if self.phase() != 'top_of_round':
            return None
        return self._tick(battle=battle)

    def on_turn_start(self, entity):
        if self.phase() != 'start_of_turn':
            return None
        return self._tick(entity=entity)

    def on_turn_end(self, entity):
        if self.phase() != 'end_of_turn':
            return None
        return self._tick(entity=entity)

    # --- ticking ----------------------------------------------------------

    def _tick(self, battle=None, entity=None):
        battle = battle or self.battle
        if battle is None:
            return None
        if entity is None and battle.current_round() < self.first_round():
            return None
        if entity is not None:
            from natural20.scripting.targets import matches_selector
            if not matches_selector(entity, self.config.get('targets'), battle):
                return None

        session = getattr(battle, 'session', None)
        damage = self.config.get('damage')
        if isinstance(damage, dict):
            from natural20.scripting.damage import apply_script_damage
            from natural20.scripting.targets import scripted_target_pool
            pool = ([entity] if entity is not None
                    else scripted_target_pool(battle, self.config.get('targets')))
            apply_script_damage(
                pool,
                battle=battle,
                session=session,
                dice=damage.get('dice') or damage.get('damage') or '1d8',
                damage_type=damage.get('damage_type') or damage.get('type') or 'fire',
                save=damage.get('save'),
                label=self.config.get('name') or self.config.get('id'),
                source=self,
            )

        extra_steps = self.config.get('steps')
        if extra_steps:
            from natural20.scripting.steps import execute_steps
            execute_steps(extra_steps, battle=battle, session=session,
                          battle_map=self.map, zone=self,
                          target_pool=([entity] if entity is not None else None))
        return True
