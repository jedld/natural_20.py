"""Levitate — 2nd-level transmutation (SRD), concentration up to 10 minutes.

One creature or object of Large size or smaller (not being worn or carried)
rises vertically up to 20 feet and hovers for the duration. Unwilling
targets make a Dexterity saving throw to resist. While airborne the target
can only move by pushing or pulling; when the spell ends the target falls
if nothing holds it up.

Engine model: a ``fly_speed`` effect with a 20 ft hovering budget
(``natural20/spell/fly_spell.py`` ``FlyEffect``), so the elevation rules
treat the target as airborne, hovering altitude changes work, and the
standard fall rules (``Entity.fall_if_airborne``) apply when the spell
ends. The vertical-only restriction is a documented simplification: the
levitating creature's 20 ft hover budget applies to altitude changes and
to horizontal push/pull movement alike.
"""
from __future__ import annotations

from natural20.spell.extensions.save_check import SaveCheck
from natural20.spell.fly_spell import FlyEffect
from natural20.spell.spell import Spell

LEVITATE_SPEED = 20  # feet of hover per turn

_CLASS_ABILITY = {
    'cleric': 'wisdom', 'druid': 'wisdom', 'ranger': 'wisdom',
    'bard': 'charisma', 'sorcerer': 'charisma',
    'wizard': 'intelligence', 'artificer': 'intelligence',
}


def casting_ability(entity, spell_properties):
    """Spellcasting ability for Levitate across classes / feat grants."""
    ability = entity.spell_source_ability(spell_properties)
    if ability:
        return ability
    for class_type in (entity.spell_list_classes_for(spell_properties) or ['wizard']):
        method = getattr(entity, f"{str(class_type).lower()}_spell_casting_modifier", None)
        if callable(method):
            return _CLASS_ABILITY.get(str(class_type).lower(), 'intelligence')
    return 'intelligence'


class LevitateSpell(Spell):
    def build_map(self, orig_action):
        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action

        return {
            'param': [
                {
                    'type': 'select_target',
                    'num': 1,
                    'range': self.properties.get('range', 60),
                    'target_types': ['allies', 'self', 'enemies'],
                }
            ],
            'next': set_target
        }

    def resolve(self, entity, battle, spell_action, battle_map):
        target = spell_action.target
        if target is None:
            return []
        if not isinstance(target, (list, tuple)):
            target = [target]

        dc = entity.spell_save_dc(casting_ability(entity, self.properties))

        events = []
        for creature in target:
            if creature is None or not hasattr(creature, 'register_effect'):
                continue
            hostile = battle is not None and not battle.allies(entity, creature)
            if hostile:
                save = SaveCheck.make(creature, 'dexterity', dc, battle=battle)
                if save:
                    continue
            events.append({
                'type': 'levitate',
                'source': entity,
                'target': creature,
                'dc': dc,
                'spell': self.properties,
            })
        return events

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'levitate':
            return
        target = item.get('target')
        source = item.get('source')
        if target is None or source is None or isinstance(target, (list, tuple)):
            return
        if session is None and battle is not None:
            session = battle.session
        duration = int((item.get('spell') or {}).get('duration_seconds', 600) or 600)
        added = 'flying' not in (getattr(target, 'statuses', None) or [])
        if added:
            target.statuses.append('flying')
        effect = FlyEffect(source, target, speed=LEVITATE_SPEED, added_status=added,
                           granted_flight=True)
        effect.uid = f"levitate_spell:{effect.uid.split(':')[-1]}"
        effect.apply_to(target, duration)
        source.add_casted_effect({'target': target, 'effect': effect,
                                  'expiration': session.game_time + duration})
        target._granted_flight = True
        if hasattr(target, 'fly'):
            target.fly()
        if battle is not None and hasattr(battle, 'start_concentration'):
            battle.start_concentration(source, effect)
        else:
            source.concentration_on(effect)
        if session is not None:
            session.event_manager.received_event({
                'event': 'levitate',
                'source': source,
                'target': target,
            })
