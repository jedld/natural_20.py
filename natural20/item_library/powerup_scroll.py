"""Data-driven one-use power-up scrolls (``item_class: PowerUpScrollItem``).

A scroll targets one allied creature (or self) within ``range_ft`` and applies
a generic ``power_up.ops`` vocabulary. Everything campaign-specific stays in
campaign YAML; the ops here are generic mechanics.

Item YAML::

    some_scroll:
      item_class: PowerUpScrollItem
      type: scroll
      usable: true
      consumable: true
      activation: action
      power_up:
        range_ft: 30
        ops:
          - op: hit_rider          # extra weapon damage when the target hits
            dice: 1d6
            damage_type: force
            weapon: any            # any | melee | ranged
            once_per_turn: true
            duration_seconds: 60
          - op: temp_hp            # temporary hit points
            amount: 20
          - op: calm               # end one frightened or charmed effect
          - op: heal               # fixed hit-point recovery
            amount: 20
          - op: restore_slot       # one expended spell slot up to max_level;
            max_level: 3           # with alt_heal the user chooses between
            alt_heal: 20           # restoring a slot and healing
          - op: resistance         # resistance to a damage type
            damage_type: fire
            duration_seconds: 60
          - op: speed_bonus        # extra walking speed
            amount: 10
            duration_seconds: 60

``restore_slot`` with ``alt_heal`` adds a ``select_choice`` step (slot vs
heal); autobuild defaults to the slot, and picking the slot with nothing
expended falls back to the heal so AI/scripted uses never whiff.
"""

from __future__ import annotations

from natural20.die_roll import DieRoll
from natural20.item_library.object import Object
from natural20.utils.healing import effective_heal_roll


class PowerUpResistance:
    """Timed ``resistance_override`` effect holder (see PowerUpScrollItem)."""

    def __init__(self, source, damage_type, label='power_up'):
        self.source = source
        self.damage_type = str(damage_type or 'fire')
        self.label = label
        self.id = f"power_up_resistance:{self.damage_type}:{id(self)}"

    def __str__(self):
        return 'power_up'

    def apply_to(self, target, duration=None):
        target.register_effect('resistance_override', self, effect=self,
                               source=self.source, duration=duration)

    def resistance_override(self, entity, opt=None):
        opt = opt or {}
        base = list(opt.get('value') or [])
        if self.damage_type not in base:
            base.append(self.damage_type)
        return base


class PowerUpSpeed:
    """Timed ``speed_override`` effect holder (see PowerUpScrollItem)."""

    def __init__(self, source, amount, label='power_up'):
        self.source = source
        self.amount = int(amount or 0)
        self.label = label
        self.id = f"power_up_speed:{self.amount}:{id(self)}"

    def __str__(self):
        return 'power_up'

    def apply_to(self, target, duration=None):
        target.register_effect('speed_override', self, effect=self,
                               source=self.source, duration=duration)

    def speed_override(self, entity, opt=None):
        opt = opt or {}
        return int(opt.get('value') or 0) + self.amount


def _restore_lowest_slot(entity, max_level: int):
    """Restore one expended spell slot of ``max_level`` or lower (highest
    first). Returns a description or None. Mirrors PearlOfPowerItem but with
    a configurable cap and no higher-slot conversion."""
    slots = getattr(entity, 'spell_slots', None) or {}
    for klass, by_level in slots.items():
        if not isinstance(by_level, dict):
            continue
        for level in sorted((int(l) for l in by_level if int(l) <= max_level),
                            reverse=True):
            current = int(by_level.get(level, 0) or 0)
            try:
                maximum = int(entity.max_spell_slots(level, klass) or 0)
            except Exception:
                maximum = 0
            if current < maximum:
                by_level[level] = current + 1
                suffix = {1: 'st', 2: 'nd', 3: 'rd'}.get(level, 'th')
                return f"{klass} {level}{suffix}-level slot"
    return None


def _calm(target):
    """End one frightened or charmed effect on ``target``. Returns a label."""
    from natural20.utils.fear import active_fear_sources, end_fear
    from natural20.utils.monster_traits import active_charmers, end_charm

    for uid in list(active_fear_sources(target) or []):
        if end_fear(target, uid):
            return 'frightened'
    for uid in list(active_charmers(target) or []):
        if end_charm(target, uid):
            return 'charmed'
    return None


class PowerUpScrollItem(Object):
    """YAML-driven targeted power-up scroll (see module docstring)."""

    def __init__(self, session, map, properties):
        super().__init__(session, map, properties)
        self.properties = properties or {}

    # --- configuration ---------------------------------------------------

    def power_up(self):
        cfg = self.properties.get('power_up') or {}
        return cfg if isinstance(cfg, dict) else {}

    def ops(self):
        return [op for op in (self.power_up().get('ops') or [])
                if isinstance(op, dict) and op.get('op')]

    def has_choice(self):
        return any(op.get('op') == 'restore_slot' and op.get('alt_heal')
                   for op in self.ops())

    def label(self):
        return str(self.properties.get('name') or self.name)

    # --- use pipeline -----------------------------------------------------

    def consumable(self):
        return self.properties.get('consumable', True)

    def can_use(self, entity, battle):
        return True

    def build_map(self, action):
        power = self.power_up()
        range_ft = int(power.get('range_ft') or 30)

        def set_target(target):
            targeted = action.clone() if hasattr(action, 'clone') else action
            targeted.target = target
            return targeted

        target_step = {
            'param': [{'type': 'select_target', 'num': 1, 'range': range_ft,
                       'target_types': ['allies', 'self']}],
            'next': set_target,
        }

        if not self.has_choice():
            return target_step

        def set_choice(choice):
            chosen = action.clone() if hasattr(action, 'clone') else action
            chosen.power_up_choice = str(choice or 'slot').lower()

            def set_chosen_target(target):
                chosen.target = target
                return chosen

            return {'param': target_step['param'], 'next': set_chosen_target}

        return {
            'param': [{'type': 'select_choice', 'num': 1,
                       'choices': [['Restore a spell slot', 'slot'],
                                   ['Recover hit points', 'heal']],
                       # autobuild/AI default: try the slot; use() falls back
                       # to the heal when nothing is expended.
                       'match': 'slot'}],
            'next': set_choice,
        }

    def resolve(self, entity, battle, action, _battle_map):
        target = getattr(action, 'target', None) or entity
        choice = str(getattr(action, 'power_up_choice', None) or 'slot').lower()
        result = {'choice': choice, 'label': self.label()}
        for op in self.ops():
            kind = op['op']
            if kind == 'heal' or (kind == 'restore_slot' and choice == 'heal'
                                  and op.get('alt_heal')):
                amount = int(op.get('amount') or op.get('alt_heal') or 0)
                if amount:
                    result['hp_gain_roll'] = effective_heal_roll(
                        target, DieRoll.roll(str(amount), description=self.label(),
                                             entity=entity, battle=battle))
            elif kind == 'temp_hp':
                amount = int(op.get('amount') or 0)
                if amount:
                    result['temp_hp_roll'] = DieRoll.roll(
                        str(amount), description=f"{self.label()} temp hp",
                        entity=entity, battle=battle)
        return result

    def use(self, entity, result, session=None):
        result = result or {}
        target = result.get('target') or entity
        source = result.get('source') or entity
        battle = result.get('battle')
        choice = str(result.get('choice') or 'slot').lower()
        label = result.get('label') or self.label()
        restored = None
        healed = False
        for op in self.ops():
            kind = op['op']
            if kind == 'hit_rider':
                from natural20.effects.weapon_hit_rider_effect import WeaponHitRiderEffect
                WeaponHitRiderEffect(source, {
                    'dice': op.get('dice') or '1d6',
                    'damage_type': op.get('damage_type') or 'force',
                    'weapon': op.get('weapon') or 'any',
                    'once_per_turn': op.get('once_per_turn', True),
                    'label': label,
                }).apply_to(target, duration=op.get('duration_seconds'))
            elif kind == 'temp_hp':
                roll = result.get('temp_hp_roll')
                if roll is not None:
                    target.grant_temp_hp(roll.result(), source=source)
            elif kind == 'calm':
                ended = _calm(target)
                if ended and target.session is not None:
                    target.session.event_manager.received_event({
                        'event': 'power_up', 'source': source, 'target': target,
                        'label': label, 'ended': ended})
            elif kind == 'heal':
                roll = result.get('hp_gain_roll')
                if roll is not None:
                    target.heal(roll.result())
                    healed = True
            elif kind == 'restore_slot':
                if choice == 'heal' and op.get('alt_heal'):
                    roll = result.get('hp_gain_roll')
                    if roll is not None:
                        target.heal(roll.result())
                        healed = True
                else:
                    restored = _restore_lowest_slot(target, int(op.get('max_level') or 3))
                    if restored is None and op.get('alt_heal') and not healed:
                        # Slot chosen but nothing expended: heal instead.
                        amount = int(op.get('alt_heal') or 0)
                        if amount:
                            roll = DieRoll.roll(str(amount), description=label,
                                                entity=source, battle=battle)
                            target.heal(roll.result())
            elif kind == 'resistance':
                PowerUpResistance(source, op.get('damage_type') or 'fire',
                                  label=label).apply_to(
                    target, duration=op.get('duration_seconds'))
            elif kind == 'speed_bonus':
                PowerUpSpeed(source, op.get('amount') or 0,
                             label=label).apply_to(
                    target, duration=op.get('duration_seconds'))
        if restored and getattr(target, 'session', None) is not None:
            target.session.event_manager.received_event({
                'event': 'power_up', 'source': source, 'target': target,
                'label': label, 'restored': restored})
