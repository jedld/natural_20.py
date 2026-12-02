"""Prayer of Healing — 2nd-level abjuration (SRD 5.1 / SRD 5.2.1).

A 10-minute ritual (``casting_time: 10:minute`` — uncastable while a battle
is in progress, per SpellAction.can_cast). Up to five creatures of your
choice that remain within 30 feet for the entire casting each gain the
benefits of a Short Rest and regain 2d8 Hit Points (+1d8 per slot level
above 2nd). A creature can't be affected again until it finishes a Long
Rest — tracked as ``properties['prayer_of_healing']`` (game time of the
last prayer) and cleared by ``long_rest``.

Short-rest benefits ride the generic ``Entity.short_rest(force=True)``
(hit dice spent greedily back up to max HP, class short-rest hooks,
short-rest resource pools), before the flat 2d8 healing.
"""
from __future__ import annotations

from natural20.die_roll import DieRoll
from natural20.spell.spell import Spell


def can_receive_prayer(entity):
    """SRD gate: once per Long Rest per creature."""
    last = (getattr(entity, 'properties', None) or {}).get('prayer_of_healing')
    if last is None:
        return True
    long_rest_at = (getattr(entity, 'properties', None) or {}).get('last_long_rest')
    try:
        last = float(last)
    except (TypeError, ValueError):
        return True
    if long_rest_at is not None and float(long_rest_at) >= last:
        return True
    # No recorded long rest: the SRD still allows one prayer per 24 h.
    session = getattr(entity, 'session', None)
    now = getattr(session, 'game_time', 0) if session else 0
    return float(now) - last >= 24 * 60 * 60


class PrayerOfHealingSpell(Spell):
    def build_map(self, orig_action):
        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action

        return {
            'param': [{
                'type': 'select_target',
                'num': int(self.properties.get('max_targets', 5) or 5),
                'range': int(self.properties.get('range', 30) or 30),
                'target_types': ['allies', 'self'],
            }],
            'next': set_target,
        }

    def validate(self, battle_map, target=None):
        ok = super().validate(battle_map, target)
        if not ok:
            return False
        targets = self.target if isinstance(self.target, (list, tuple)) else [self.target]
        for target in targets:
            if target is not None and not can_receive_prayer(target):
                self.errors.append(
                    f"{getattr(target, 'name', target)} cannot benefit again until a long rest")
        return not self.errors

    def resolve(self, entity, battle, spell_action, battle_map):
        at_level = int(getattr(spell_action, 'at_level', None) or self.properties.get('level', 2) or 2)
        dice = f"2d8+{max(0, at_level - 2)}d8"
        targets = (spell_action.target if isinstance(spell_action.target, (list, tuple))
                   else [spell_action.target])
        return [{
            'type': 'prayer_of_healing',
            'source': entity,
            'target': list(targets),
            'heal_dice': dice,
            'effect': self,
            'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'prayer_of_healing':
            return
        if session is None and battle is not None:
            session = battle.session
        source = item['source']
        dice = item.get('heal_dice', '2d8')
        for target in item.get('target') or []:
            if target is None or target.dead() or not can_receive_prayer(target):
                continue
            # 1) Benefits of a short rest (hit dice + class/resource hooks).
            try:
                target.short_rest(battle, prompt=False, force=True)
            except Exception:
                pass
            # 2) Flat 2d8 (+1d8/slot) healing on top.
            roll = DieRoll.roll(dice, battle=battle, entity=target,
                                description="Prayer of Healing")
            target.heal(roll.result())
            # 3) The once-per-long-rest gate.
            target.properties['prayer_of_healing'] = getattr(session, 'game_time', 0)
            session.event_manager.received_event({
                'event': 'prayer_of_healing',
                'source': source,
                'target': target,
                'roll': roll,
                'spell': item.get('effect'),
            })


def clear_prayer_gate(entity):
    """long_rest hook helper: prayer of healing becomes available again."""
    if 'prayer_of_healing' in (getattr(entity, 'properties', None) or {}):
        entity.properties['prayer_of_healing'] = None
    entity.properties['last_long_rest'] = getattr(
        getattr(entity, 'session', None), 'game_time', 0)
