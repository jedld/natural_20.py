from natural20.spell.spell import Spell, consume_resource
from natural20.action import Action, AsyncReactionHandler
from natural20.actions.spell_action import SpellAction
import pdb
class ShieldSpell(Spell):
    ends_at_start_of_turn = True

    def build_map(self, action):
        return action

    @staticmethod
    def apply(battle, item, session=None):
        if item['type'] == 'shield':
            item['source'].add_casted_effect({ "target" : item['source'], "effect" : item['effect']})
            item['target'].register_effect('ac_bonus', ShieldSpell, effect=item['effect'], source=item['source'], duration=8 * 60 * 60)

            item['target'].register_event_hook('start_of_turn', ShieldSpell, effect=item['effect'], source=item['source'])
            battle.session.event_manager.received_event({
                "event": 'spell_buf', "spell": item['effect'],
                "source": item['source'],
                "target": item['source']})

    @staticmethod
    def is_active_on(entity):
        game_time = entity.session.game_time
        return any(
            e.get('handler') is ShieldSpell
            and (not e.get('expiration') or e['expiration'] > game_time)
            for e in entity.effects.get('ac_bonus', [])
        )

    @staticmethod
    def ac_bonus(entity, effect):
        # AC bonuses from different sources stack (add onto any previous
        # active value). The Shield bonus comes from the ruleset hook
        # (+5 in both editions).
        try:
            bonus = entity.session.ruleset.shield_ac_bonus()
        except Exception:
            bonus = 5
        return (int((effect or {}).get('value') or 0)) + bonus

    @staticmethod
    def start_of_turn(entity, opts=None):
        if opts is None:
            opts = {}
        entity.dismiss_effect(opts['effect'])

    @staticmethod
    def after_attack_roll(battle, entity, attacker, attack_roll, effective_ac, opts=None):
        if opts is None:
            opts = {}

        if not battle:
            return [[], False]

        spell = battle.session.load_spell('shield')
        original_action = opts.get('original_action', None)
        # Shield is +5 AC in both editions (ruleset hook).
        try:
            shield_bonus = battle.session.ruleset.shield_ac_bonus()
        except Exception:
            shield_bonus = 5

        entity_controller = battle.controller_for(entity)
        if entity_controller is None:
            return [[], False]

        from natural20.generic_controller import GenericController
        human_any_hit = (
            not isinstance(entity_controller, GenericController)
            or bool(getattr(entity_controller, 'offer_shield_on_any_hit', False))
        )
        is_hit = attack_roll is None or (
            not attack_roll.nat_1()
            and (attack_roll.nat_20() or attack_roll.result() >= effective_ac)
        )
        is_near_miss = attack_roll is None or (
            attack_roll.result() in range(effective_ac, effective_ac + shield_bonus)
            and not attack_roll.nat_20()
            and not attack_roll.nat_1()
        )
        # ``blocks_attack`` (the UI preview: would the +5 turn this hit into
        # a miss?) is computed before the offer. The human any-hit offer is
        # not narrowed by it: Shield's trigger is any hit (SRD 5.2.1 p. 161:
        # "when you are hit by an attack roll") and its +5 AC lasts "until
        # the start of your next turn", so a cast on a hit it cannot flip
        # still guards against the next attacks. Whether that is worth the
        # slot is the caster's choice; the AI keeps the near-miss window.
        blocks_attack_preview = (
            attack_roll is None
            or (
                effective_ac is not None
                and not attack_roll.nat_20()
                and attack_roll.result() < effective_ac + shield_bonus
            )
        )
        if is_near_miss or (human_any_hit and is_hit):

            if ShieldSpell.is_active_on(entity):
                return [[], False]

            if not entity.conscious() or not entity.has_reaction(battle):
                return [[], False]

            if not SpellAction.can_cast(entity, battle, 'shield'):
                return [[], False]

            shield_spell = ShieldSpell(battle.session, entity, 'ShieldSpell', spell)
            action = SpellAction(battle.session, entity, 'spell')
            action.target = entity
            action.spell = spell
            action.at_level = spell.get('level', 1)
            slot_owner = entity.owner if entity.familiar() else entity
            if hasattr(slot_owner, 'next_spell_slot_level'):
                for klass in slot_owner.spell_list_classes_for(spell):
                    slot_level = slot_owner.next_spell_slot_level(klass.lower(), action.at_level)
                    if slot_level is not None:
                        action.at_level = slot_level
                        action.spellcasting_class = klass.lower()
                        break
            shield_spell.action = action
            action.spell_action = shield_spell
            valid_actions = [action]
            event = {
                'type': 'shield',
                'target': entity,
                'source': entity,
                'effect': shield_spell,
                'spell': spell,
                'trigger': 'shield',
                'blocks_attack': bool(blocks_attack_preview),
                'attack_total': attack_roll.result() if attack_roll is not None else None,
                'effective_ac': effective_ac,
            }
            if original_action:
                stored_reaction = original_action.has_async_reaction_for_source(entity, 'shield')
                result = stored_reaction if stored_reaction is not False else entity_controller.select_reaction(
                    entity, battle, battle.map_for(entity), valid_actions, event
                )
            else:
                result = entity_controller.select_action(battle, entity, valid_actions)

            if hasattr(result, 'send'):
                raise AsyncReactionHandler(entity, result, original_action, 'shield')
            if result:
                shield_spell.consume(battle)
                # The AC bonus already counts against the triggering attack.
                blocks_attack = (
                    attack_roll is not None
                    and effective_ac is not None
                    and not attack_roll.nat_20()
                    and attack_roll.result() < effective_ac + shield_bonus
                )
                return [[event], 'force_miss' if blocks_attack else False]
            else:
                return [[], False]
        else:
           return [[], False]

    def resolve(self, entity, battle, spell_action, _battle_map):
        return [{
            'type': 'shield',
            'target': spell_action.source,
            'source': spell_action.source,
            'effect': self,
            'spell': self.properties
        }]
