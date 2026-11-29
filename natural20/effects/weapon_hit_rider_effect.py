"""Timed weapon-hit damage riders (power-up scrolls, ``PowerUpScrollItem``).

A rider is an ``additional_damage`` entry (the same shape ``feature_hit_riders``
feeds ``AttackAction._on_hit_riders``) granted to the *effect owner*: while it
lasts, once per turn, when the owner hits with a weapon attack the rider adds
extra damage of a configured type (e.g. 1d6 force).

Register it on the creature::

    WeaponHitRiderEffect(source, {'dice': '1d6', 'damage_type': 'force',
                                  'weapon': 'any', 'once_per_turn': True,
                                  'label': 'Forge of Phandelver'}).apply_to(
        target, duration=60)

``weapon``: ``any`` | ``melee`` | ``ranged``. The once-per-turn latch keys on
``(battle.round, battle.current_turn_index)`` so opportunity attacks (which
happen during someone else's turn) get their own window. The latch rides on
the effect instance, so it round-trips through the generic ``!effect_object``
save fallback.
"""

from __future__ import annotations

from typing import List

EFFECT_TYPE = 'weapon_hit_rider'


class WeaponHitRiderEffect:
    def __init__(self, source, config=None):
        config = dict(config or {})
        self.source = source
        self.dice = str(config.get('dice') or '1d6')
        self.damage_type = str(config.get('damage_type') or 'force')
        self.weapon = str(config.get('weapon') or 'any').lower()
        self.once_per_turn = bool(config.get('once_per_turn', True))
        self.label = str(config.get('label') or 'weapon_hit_rider')
        self.id = f"weapon_hit_rider:{self.label}:{id(self)}"
        self.fired_turn = None  # [round, turn_index] of the last fired turn

    def __str__(self):
        # Tile icon slug (assets/effect/weapon_hit_rider.png if authored).
        return 'weapon_hit_rider'

    def apply_to(self, target, duration=None):
        target.register_effect(EFFECT_TYPE, self, effect=self,
                               source=self.source, duration=duration)

    # --- firing ---------------------------------------------------------

    def weapon_hit_rider(self, entity, opt=None):
        """Handler entry point (unused directly; ``weapon_hit_riders`` below
        collects from the active effect descriptors so it can latch)."""
        return None

    def wants(self, weapon, thrown):
        kind = 'ranged' if thrown or 'ranged' in str((weapon or {}).get('type') or '') else 'melee'
        return self.weapon in ('any', kind)

    def spend(self, battle) -> bool:
        """Consume this turn's rider. Returns False when already spent."""
        if not self.once_per_turn or battle is None:
            return True
        token = [int(getattr(battle, 'round', 0) or 0),
                 int(getattr(battle, 'current_turn_index', 0) or 0)]
        if list(self.fired_turn or []) == token:
            return False
        self.fired_turn = token
        return True


def weapon_hit_riders(entity, weapon, battle=None, thrown=False) -> List[dict]:
    """Rider entries from active ``weapon_hit_rider`` effects, shaped like
    ``feature_hit_riders`` output (deduped via ``group``)."""
    entries: List[dict] = []
    effects = getattr(entity, 'effects', None) or {}
    game_time = getattr(getattr(entity, 'session', None), 'game_time', 0)
    for descriptor in list(effects.get(EFFECT_TYPE) or []):
        expiration = descriptor.get('expiration')
        if expiration and expiration <= game_time:
            continue
        effect = descriptor.get('effect')
        if effect is None or not effect.wants(weapon, thrown):
            continue
        if not effect.spend(battle):
            continue
        entries.append({
            'damage_die': effect.dice,
            'damage_type': effect.damage_type,
            'group': effect.id,
        })
    return entries
