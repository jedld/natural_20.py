"""Oath of Devotion auras: Smite of Protection and Holy Nimbus (SRD 5.2.1).

**Smite of Protection** — whenever you cast Divine Smite, you and your
allies in your Aura of Protection have Half Cover (+2 AC) until the start
of your next turn. Modelled as the generic stacked ``ac_bonus`` effect
(Haste's key) attached with an ``start_of_turn``-of-the-caster expiry hook.

**Holy Nimbus** — as a Bonus Action, imbue your Aura of Protection with
holy power for 10 minutes (1/Long Rest, recoverable by expending a level 5
paladin spell slot):

* *Holy Ward* — advantage on any saving throw you are *forced to make by a
  Fiend or an Undead*. Engine hook: ``Entity._roll_save_throw`` consults
  ``natural20.utils.holy_nimbus.holy_ward_save_advantage`` when the save
  passes ``opts['source']`` (the creature forcing the save); callers pass
  it whenever a save originates from a creature (attack riders, zone
  saves, command...).
* *Radiant Damage* — whenever an enemy starts its turn within the aura's
  range of you, it takes radiant damage equal to your Charisma modifier +
  proficiency bonus (a fixed-number ``HolyNimbusZone`` emanation, Spirit
  Guardians-shaped, no save).

Feature placement: SRD 5.2.1 puts Smite of Protection at Oath level 15 and
Holy Nimbus at 20; the Player's Handbook 2024 moves them to 3 and 11 —
that overlay lives in ``expansion_packs/players_handbook_2024/char_classes/paladin.yml``.
"""
from __future__ import annotations

from typing import List, Optional

from natural20.spell.extensions.persistent_zone import PersistentAoEZone

HOLY_NIMBUS_POOL = 'holy_nimbus'
HOLY_NIMBUS_DURATION_S = 10 * 60


def _creature_types_of(entity) -> List[str]:
    from natural20.utils.monster_traits import _creature_types_of as types_of
    try:
        return list(types_of(entity))
    except Exception:
        return []


def is_fiend_or_undead(entity) -> bool:
    types = _creature_types_of(entity)
    return any(('fiend' in t or 'undead' in t) for t in types)


def holy_ward_save_advantage(entity, source) -> bool:
    """True while a Holy Nimbus effect on ``entity`` covers a save whose
    forcing ``source`` is a Fiend or Undead creature."""
    if source is None or not is_fiend_or_undead(source):
        return False
    if not entity.has_effect('holy_nimbus'):
        return False
    for entry in (getattr(entity, 'effects', None) or {}).get('holy_nimbus', []):
        effect = entry.get('effect')
        if effect is None:
            continue
        expiration = entry.get('expiration')
        session = getattr(entity, 'session', None)
        if expiration is not None and session is not None and expiration <= session.game_time:
            continue
        return True
    return False


# ---------------------------------------------------------------------------
# Smite of Protection
# ---------------------------------------------------------------------------

class SmiteOfProtectionEffect:
    """Half cover (+2 AC) for one smite, until the paladin's next turn."""

    def __init__(self, source, target):
        self.source = source
        self.target = target
        self.id = f'smite_of_protection:{id(self)}'

    def __str__(self):
        return 'smite_of_protection'

    @staticmethod
    def ac_bonus(entity, opt=None):
        opt = opt or {}
        value = int(opt.get('value') or 0)
        if opt.get('effect') is None:
            return value
        return value + 2

    @staticmethod
    def start_of_turn(entity, opt=None):
        """Runs on the *caster's* next turn: the aura benefit ends."""
        effect = (opt or {}).get('effect')
        if effect is not None:
            effect.end()

    def end(self):
        target = self.target
        caster = self.source
        if target is not None:
            try:
                target.remove_effect(self)
            except Exception:
                pass
        if caster is not None and caster is not target:
            try:
                caster.remove_effect(self)
            except Exception:
                pass

    def restore_hooks(self):
        if self.source is not None:
            self.source.register_event_hook('start_of_turn', SmiteOfProtectionEffect,
                                            effect=self, source=self.source)


def apply_smite_of_protection(battle, caster, session=None):
    """Cast trigger from DivineSmiteAction.apply. No-op without the feature."""
    if battle is None or caster is None:
        return []
    try:
        if not caster.class_feature('smite_of_protection'):
            return []
    except Exception:
        return []
    from natural20.utils.auras import auras_of, _aura_active
    if not _aura_active(caster):
        return []
    aura_range = 10
    for aura in auras_of(caster):
        if 'save_bonus' in aura:
            aura_range = max(aura_range, int(aura.get('range', 10) or 10))
    battle_map = battle.map_for(caster)
    if battle_map is None:
        return []
    affected = [caster]
    feet = getattr(battle_map, 'feet_per_grid', 5) or 5
    for other in list(getattr(battle_map, 'entities', {}) or {}):
        if other is caster or getattr(other, 'dead', lambda: False)():
            continue
        try:
            if not battle.allies(caster, other):
                continue
            if battle_map.distance(caster, other) * feet > aura_range:
                continue
        except Exception:
            continue
        affected.append(other)
    effects = []
    for target in affected:
        effect = SmiteOfProtectionEffect(caster, target)
        target.register_effect('ac_bonus', SmiteOfProtectionEffect,
                               effect=effect, source=caster)
        effect.restore_hooks()
        caster.add_casted_effect({'target': target, 'effect': effect})
        effects.append(effect)
    if effects:
        session = session or getattr(battle, 'session', None)
        if session is not None:
            session.event_manager.received_event({
                'event': 'smite_of_protection',
                'source': caster,
                'targets': affected,
                'cover': 'half',
            })
    return effects


# ---------------------------------------------------------------------------
# Holy Nimbus
# ---------------------------------------------------------------------------

class HolyNimbusEffect:
    """The caster-side 10-minute marker (Holy Ward hook reads it)."""

    def __init__(self, source, zone=None):
        self.source = source
        self.zone = zone
        self.id = f'holy_nimbus:{id(self)}'

    def __str__(self):
        return 'holy_nimbus'

    def dismiss(self, entity, effect, opts=None):
        self.end()

    def end(self):
        if self.zone is not None:
            try:
                self.zone.dismiss()
            except Exception:
                pass
            self.zone = None

    def restore_hooks(self):
        pass


class HolyNimbusZone(PersistentAoEZone):
    """Emanation around the caster: enemies starting their turn nearby take
    fixed radiant damage (Cha mod + PB), no save. Spirit-Guardians-shaped
    PersistentAoEZone (not concentration, no spell); it ticks in combat and
    in the exploration environment alike."""

    __slots__ = ('source', 'damage', 'radius_ft', '_struck')

    zone_name = 'holy_nimbus'

    def __init__(self, source, battle, battle_map, damage, radius_ft,
                 duration_rounds=100):
        super().__init__(
            owner=source,
            battle=battle,
            map=battle_map,
            squares=[],
            name=self.zone_name,
            shape='emanation',
            duration_rounds=duration_rounds,
            concentration=False,
            spell=None,
        )
        self.source = source
        self.damage = int(damage)
        self.radius_ft = int(radius_ft)
        self._struck = {}

    # --- zone interface ------------------------------------------------

    def area(self):
        if self.map is None or self.source not in getattr(self.map, 'entities', {}):
            return set()
        return set(self.map.squares_in_emanation(self.source, self.radius_ft,
                                                 include_origin=True))

    def contains(self, pos):
        if pos is None:
            return False
        return tuple(pos) in self.area()

    def occupants(self):
        return [e for e in super().occupants() if e is not self.source]

    def affects(self, entity) -> bool:
        if entity is None or entity is self.source or self.battle is None:
            return False
        if getattr(entity, 'dead', lambda: True)():
            return False
        try:
            return bool(self.battle.opposing(self.source, entity))
        except Exception:
            return False

    def strike(self, entity):
        if not self.affects(entity):
            return
        from natural20.die_roll import DieRoll
        from natural20.utils.attack_util import damage_event
        roll = DieRoll.roll(str(self.damage), battle=self.battle, entity=self.source,
                            description='dice_roll.holy_nimbus')
        item = {
            'type': 'spell_damage',
            'source': self.source,
            'target': entity,
            'attack_name': 'Holy Nimbus',
            'damage_type': 'radiant',
            'damage_roll': roll,
            'damage': roll,
            'spell': None,
            'trigger': 'holy_nimbus',
        }
        damage_event(item, self.battle)

    def on_turn_start(self, entity):
        if self._pos(entity) is not None and self.contains(self._pos(entity)):
            self.strike(entity)

    def on_enter(self, entity):
        # SRD: damage only when an enemy *starts* its turn in the aura.
        return None

    def _pos(self, entity):
        try:
            return self.map.position_of(entity)
        except Exception:
            return None

    def on_dismiss(self):
        # End the caster-side Holy Ward effect together with the zone.
        for entry in list(getattr(self.owner, 'casted_effects', []) or []):
            effect = entry.get('effect')
            if isinstance(effect, HolyNimbusEffect):
                try:
                    self.owner.remove_effect(effect)
                    self.owner.casted_effects.remove(entry)
                except Exception:
                    pass
                break


def register_holy_nimbus(battle, zone):
    """Attach the zone to the battle (combat) or the map environment."""
    if zone is None:
        return
    from natural20.environment_zones import register_persistent_zone
    register_persistent_zone(zone, battle)


def holy_nimbus_damage(source) -> int:
    """Cha modifier + proficiency bonus (minimum 1)."""
    cha = 0
    try:
        cha = int(source.ability_mod('charisma') or 0)
    except Exception:
        try:
            cha = int(source.cha_mod() or 0)
        except Exception:
            cha = 0
    try:
        pb = int(source.proficiency_bonus() or 0)
    except Exception:
        pb = 2
    return max(1, cha + pb)


def aura_range_ft(source, session=None) -> int:
    from natural20.utils.auras import auras_of
    radius = 10
    for aura in auras_of(source):
        if 'save_bonus' in aura:
            radius = max(radius, int(aura.get('range', 10) or 10))
    return radius
