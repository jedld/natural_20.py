"""Mass Cure Wounds — 5th-level conjuration (SRD), 60 ft, 30-ft-radius sphere.

A wave of healing energy washes out from a point you can see. Choose up to
six creatures in a 30-foot-radius Sphere centered on that point. Each
target regains Hit Points equal to 5d8 plus your spellcasting ability
modifier (``heal_dice`` / ``heal_dice_per_slot`` in YAML; +1d8 per slot
above 5th). Friendly area: the VTT asks the click point; AI auto-target
picks the point covering the most injured allies.
"""
from __future__ import annotations

from natural20.die_roll import DieRoll
from natural20.spell.cure_wounds_spell import CureWoundsSpell, slot_healing_dice

CASTING_ABILITY = {
    'bard': 'charisma', 'cleric': 'wisdom', 'druid': 'wisdom', 'ranger': 'wisdom',
    'artificer': 'intelligence', 'wizard': 'intelligence',
    'sorcerer': 'charisma', 'warlock': 'charisma',
}


def casting_ability(entity, spell_properties):
    """Spellcasting ability name for a multiclass/feat-granted spell."""
    best = None
    ability = None
    for class_type in (entity.spell_list_classes_for(spell_properties) or []):
        method = getattr(entity, f"{str(class_type).lower()}_spell_casting_modifier", None)
        if callable(method):
            try:
                mod = method()
            except Exception:
                continue
            if best is None or mod > best:
                best = mod
                ability = CASTING_ABILITY.get(str(class_type).lower())
    if ability:
        return ability
    return entity.spell_source_ability(spell_properties) or 'intelligence'


def _casting_modifier(entity, spell_properties, battle=None):
    return entity.ability_mod(casting_ability(entity, spell_properties))


class MassCureWoundsSpell(CureWoundsSpell):
    def build_map(self, orig_action):
        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action

        radius = self.properties.get('aoe_radius', 30)
        return {
            'param': [
                {
                    'type': 'select_square',
                    'preview_radius': radius,
                    'range': self.properties.get('range', 60),
                }
            ],
            'next': set_target
        }

    def validate(self, battle_map, target=None):
        super().validate(battle_map, target)
        if target is not None and not isinstance(target, (list, tuple)):
            self.errors.append('Invalid target type, should be a position')
            return False
        return len(self.errors) == 0

    def _heal(self, battle, spell_action=None, estimated=False):
        entity = self.source
        dice = slot_healing_dice(self, '5d8')
        return DieRoll.roll(f'{dice}+{_casting_modifier(entity, self.properties, battle)}',
                            description='dice_roll.spells.mass_cure_wounds',
                            entity=entity, battle=battle, estimated=estimated)

    def compute_hit_probability(self, battle, opts=None):
        return 1.0

    def avg_damage(self, battle, opts=None):
        return -self._heal(battle, estimated=True).expected()

    def resolve(self, entity, battle, spell_action, battle_map):
        target = spell_action.target
        if battle_map is None or target is None or not isinstance(target, (list, tuple)):
            return []
        radius = int(self.properties.get('aoe_radius', 30))
        max_targets = int(self.properties.get('max_targets', 6))
        cx, cy = int(target[0]), int(target[1])

        candidates = []
        for x, y in battle_map.squares_in_radius((cx, cy), radius, require_los=False):
            for creature in battle_map.entities_at(x, y):
                if creature is entity:
                    candidates.append(creature)
                    continue
                if creature.object() or not hasattr(creature, 'heal'):
                    continue
                if battle is not None and not battle.allies(entity, creature):
                    continue
                candidates.append(creature)
        # Heal the most injured first (RAW lets the caster choose; this is
        # the optimal ordering).
        candidates.sort(key=lambda c: getattr(c, 'hp', lambda: 0)())
        chosen = candidates[:max_targets]

        return [{
            'type': 'spell_heal',
            'source': entity,
            'target': creature,
            'heal_roll': self._heal(battle, spell_action),
            'at_level': getattr(spell_action, 'at_level', 5) or 5,
            'spell': self.properties,
        } for creature in chosen]
