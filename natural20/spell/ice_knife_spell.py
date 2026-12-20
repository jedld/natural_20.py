from natural20.die_roll import DieRoll
from natural20.utils.spell_attack_util import evaluate_spell_attack, spell_attack_is_critical
from natural20.spell.extensions.hit_computations import AttackSpell
from natural20.spell.extensions.save_check import SaveCheck
from natural20.spell.hold_person_spell import HoldPersonSpell


class IceKnifeSpell(AttackSpell):
    def build_map(self, orig_action):
        def set_target(target):
            if not target:
                raise ValueError("Invalid target")

            action = orig_action.clone()
            action.target = target
            return action
        return {
            'param': [
                {
                    'type': 'select_target',
                    'num': 1,
                    'range': self.properties['range'],
                    'target_types': ['enemies'],
                },
            ],
            'next': set_target,
        }

    def _damage(self, battle, opts=None, estimated=False, crit=False):
        entity = self.source
        return DieRoll.roll('1d10', crit=crit, battle=battle, entity=entity, description='dice_roll.spells.ice_knife', estimated=estimated)

    def avg_damage(self, battle, opts=None):
        return self._damage(battle, opts, estimated=True).expected()

    def resolve(self, entity, battle, spell_action, battle_map):
        target = spell_action.target
        results = []
        hit, attack_roll, advantage_mod, cover_ac_adjustments, adv_info, events_info = evaluate_spell_attack(self.session, entity, target, self.properties, battle=battle, opts={"action": spell_action})
        results.extend(events_info)
        if hit:
            damage_roll = self._damage(battle, crit=spell_attack_is_critical(attack_roll, entity, target, battle))
            results.append({
                'source': entity,
                'target': target,
                'attack_name': "spell.ice_knife",
                'damage_type': self.properties['damage_type'],
                'attack_roll': attack_roll,
                'damage_roll': damage_roll,
                'advantage_mod': advantage_mod,
                'adv_info': adv_info,
                'damage': damage_roll,
                'cover_ac': cover_ac_adjustments,
                'type': 'spell_damage',
                'spell': self.properties,
            })
        else:
            results.append({
                'type': 'spell_miss',
                'source': entity,
                'target': target,
                'attack_name': "spell.ice_knife",
                'damage_type': self.properties['damage_type'],
                'attack_roll': attack_roll,
                'advantage_mod': advantage_mod,
                'adv_info': adv_info,
                'cover_ac': cover_ac_adjustments,
                'spell': self.properties,
            })
        # The burst happens on either outcome. Its saving throws are
        # independent of the attack roll, including any critical hit.
        ability = HoldPersonSpell._caster_spell_ability(entity, spell_action)
        results.append({
            'source': entity,
            'target': target,
            'map': battle_map,
            'type': 'ice_knife',
            'at_level': getattr(spell_action, 'at_level', None) or 1,
            'dc': entity.spell_save_dc(ability),
            'effect': self,
            'attack_roll': attack_roll,
        })
        return results

    @staticmethod
    def apply(battle, item, session=None):
        if item['type'] != 'ice_knife':
            return
        source, target = item['source'], item['target']
        battle_map = item.get('map') or battle.map_for(source)
        session = session or source.session
        dc = item.get('dc') or source.spell_save_dc()
        damage_roll = None
        for creature in [target] + battle_map.entities_in_range(target, 5):
            if creature.dead():
                continue
            save = SaveCheck.make(creature, 'dexterity', dc, battle, {'is_magical': True})
            session.event_manager.received_event({
                'event': 'ice_knife',
                'source': source,
                'target': creature,
                'roll': save.roll,
                'save_type': 'dexterity',
                'dc': dc,
                'success': save.passed,
            })
            if save.passed:
                continue
            if damage_roll is None:
                count = item['at_level'] + 1
                damage_roll = DieRoll.roll(f"{count}d6", description='dice_roll.spells.ice_knife',
                                           entity=source, battle=battle)
            creature.take_damage(damage_roll.result(), damage_type='cold', critical=False,
                                 roll_info=damage_roll, session=session, battle=battle)
