# pyright: reportGeneralTypeIssues=false

from natural20.action import Action
from natural20.exceptions import GameLoopControl
from natural20.die_roll import DieRoll
from natural20.entity import Entity
from natural20.item_library.common import Ground
from natural20.weapons import damage_modifier, target_advantage_condition
from natural20.utils.weapon_swap import weapon_to_draw
from natural20.utils.attack_util import after_attack_roll_hook, damage_event
from natural20.utils.ac_utils import effective_ac
from natural20.spell.effects.life_drain_effect import LifeDrainEffect
from natural20.spell.effects.strength_drain_effect import StrengthDrainEffect
from natural20.spell.effects.engulf_effect import EngulfEffect
# from natural20.async_reaction_handler import AsyncReactionHandler
import pdb

# Heuristic weight of an attack on a creature already at 0 HP (YAML
# ``finish_downed: true`` on the attacker keeps the full value).
DOWNED_TARGET_WEIGHT = 0.1


class AttackAction(Action):
    def __init__(self, session, source, action_type, opts=None):
        super().__init__(session, source, action_type, opts)
        self.target = None
        self.using = None
        self.npc_action = None
        self.as_reaction = None
        self.thrown = None
        self.advantage_mod = None
        self.attack_roll = None
        self.as_bonus_action = False
        self.hit_result = None
        self.knock_unconscious = False
        self.grapple_instead = False
        # Blind attack (5e unseen targets): the attacker picks a square instead
        # of a creature; resolve() decides what, if anything, is there.
        self.target_square = None
        self.blind_attack = False
        # Held weapon stowed after this attack (natural20/utils/weapon_swap.py).
        self.stow_after = None

    def second_hand(self):
        return False

    def to_dict(self):
        return {
            'action_type': self.action_type,
            'source': getattr(self.source, 'entity_uid', self.source),
            'target': getattr(self.target, 'entity_uid', self.target) if self.target else None,
            'using': self.using,
            'npc_action': (
                self.npc_action.to_dict() 
                if self.npc_action and hasattr(self.npc_action, 'to_dict') 
                else self.npc_action
            ),
            'as_reaction': self.as_reaction,
            'thrown': self.thrown,
            'second_hand': self.second_hand(),
            'knock_unconscious': bool(self.knock_unconscious),
            'legendary_action': bool(self.legendary_action),
            'grapple_instead': bool(self.grapple_instead),
            'target_square': list(self.target_square) if self.target_square else None,
            'stow_after': self.stow_after,
        }

    @staticmethod
    def from_dict(hash):
        # ``source``/``session`` are absent from older saves; they are relinked
        # after load by ``relink_battle_log``.
        action = AttackAction(hash.get('session'), hash.get('source'), hash['action_type'], hash.get('opts'))
        action.target = hash.get('target')
        action.using = hash.get('using')
        action.npc_action = hash.get('npc_action')
        action.as_reaction = hash.get('as_reaction')
        action.thrown = hash.get('thrown')
        action.knock_unconscious = bool(hash.get('knock_unconscious'))
        action.legendary_action = bool(hash.get('legendary_action'))
        action.grapple_instead = bool(hash.get('grapple_instead'))
        square = hash.get('target_square')
        action.target_square = tuple(square) if square else None
        action.stow_after = hash.get('stow_after')
        return action

    @staticmethod
    def can(entity: Entity, battle, options=None):
        if options is None:
            options = {}

        if entity.properties.get('spiritual'):
           entity = entity.owner

        from natural20.utils.action_restrictions import is_restricted
        if is_restricted(entity, 'attack'):
            return False

        if battle and options.get('as_bonus_action'):
            return entity.total_bonus_actions(battle) > 0

        if battle and options.get('opportunity_attack'):
            return entity.total_reactions(battle) > 0

        if battle and options.get('legendary_action'):
            from natural20.utils.legendary_actions import legendary_action_cost
            cost = legendary_action_cost(options.get('npc_action'))
            return (entity.total_legendary_actions(battle) or 0) >= cost

        if battle is None:
            return True

        if entity.total_actions(battle) > 0:
            return True

        from natural20.sidekick import extra_attacks_remaining
        if extra_attacks_remaining(entity, battle) > 0:
            npc_action = options.get('npc_action')
            if npc_action and isinstance(npc_action, dict) and npc_action.get('multiattack_group'):
                return False
            return True

        npc_action = options.get('npc_action')
        if npc_action and entity.multiattack(battle, npc_action):
            entity_state = battle.entity_state_for(entity)
            return bool(entity_state and entity_state.get('multiattack_started', False))

        return False

    def clone(self):
        action = AttackAction(self.session, self.source, self.action_type, self.opts)
        action.target = self.target
        action.using = self.using
        action.npc_action = self.npc_action
        action.as_reaction = self.as_reaction
        action.thrown = self.thrown
        action.knock_unconscious = bool(self.knock_unconscious)
        action.grapple_instead = bool(self.grapple_instead)
        action.legendary_action = bool(self.legendary_action)
        action.advantage_mod = self.advantage_mod
        action.attack_roll = self.attack_roll
        action.target_square = self.target_square
        action.stow_after = self.stow_after
        return action

    def __str__(self):
        weapon = self.npc_action['name'] if self.npc_action else self.using
        base_str = f"{self.source} {'throws' if self.thrown else 'uses'} {weapon}"
        if self.target is None and self.target_square is not None:
            target_str = f" on unseen square {list(self.target_square)}"
        else:
            target_str = f"{'at' if self.thrown else ''} on {self.target}"
        attack_roll_str = f" ({self.attack_roll} = {self.attack_roll.result()})" if self.attack_roll else ""

        full_action = f"{base_str}{target_str}"
        if self.as_reaction:
            full_action = f"{full_action} as a reaction"

        return f"{full_action}{attack_roll_str}"

    def __repr__(self):
        return f"AttackAction({self.source}, {self.action_type}, {self.opts})"

    def label(self):
        if self.npc_action:
            label = self.t('action.npc_action', name=str(self.action_type), action_name=self.npc_action['name'])
            if self.grapple_instead:
                label = f"{label} (grapple)"
            return label
        else:
            weapon = self.session.load_weapon(self.opts.get('using') or self.using)
            attack_mod = self.source.attack_roll_mod(weapon)
            i18n_token = 'action.attack_action_throw' if self.thrown else 'action.attack_action'
            weapon_name = weapon['name']
            # Tabaxi - Cat's Claws: relabel unarmed strike as "Cat's Claws"
            if (
                getattr(self.source, 'class_feature', None)
                and self.source.class_feature('cats_claws')
                and 'unarmed' in (weapon.get('properties') or [])
            ):
                weapon_name = "Cat's Claws"
            drawing = weapon_to_draw(self)
            label = self.t(i18n_token, name=str(self.action_type), weapon_name=weapon_name,
                     mod=f"+{attack_mod}" if attack_mod >= 0 else attack_mod,
                     dmg=damage_modifier(self.source, weapon, second_hand=self.second_hand(),
                                         drawing=drawing,
                                         thrown=bool(self.thrown)))
            from natural20.weapon_mastery import active_masteries, MASTERY_LABELS
            masteries = active_masteries(self.source, weapon)
            if masteries:
                names = ", ".join(MASTERY_LABELS.get(m, m.title()) for m in masteries)
                label = f"{label} [{names}]"
            if drawing:
                label = f"{label} {self.t('action.attack_draws', weapon_name=weapon_name)}"
            if self.stow_after:
                stowed = self.session.load_weapon(self.stow_after) or {}
                label = f"{label} {self.t('action.attack_then_stows', weapon_name=stowed.get('name', self.stow_after))}"
            return label

    def weapon_icon(self):
        """Asset slug for the action button image. Returns None to fall
        back to the default `using`-based asset path.
        """
        if self.npc_action or not self.using:
            return None
        try:
            weapon = self.session.load_weapon(self.using)
        except Exception:
            return None
        if not weapon:
            return None
        if (
            getattr(self.source, 'class_feature', None)
            and self.source.class_feature('cats_claws')
            and 'unarmed' in (weapon.get('properties') or [])
        ):
            return 'cats_claws'
        return None

    def weapon_mastery_badge(self):
        """Short mastery label for the action-bar overlay, or None."""
        if self.npc_action or not self.using:
            weapon = self.npc_action
        else:
            try:
                weapon = self.session.load_weapon(self.using)
            except Exception:
                weapon = None
        if not weapon:
            return None
        from natural20.weapon_mastery import active_masteries, MASTERY_LABELS
        masteries = active_masteries(self.source, weapon)
        if not masteries:
            return None
        return MASTERY_LABELS.get(masteries[0], masteries[0].title())

    def ranged_attack(self):
        weapon = self.get_attack_info(self.opts)
        return weapon['type'] == 'ranged_attack' or self.thrown

    def can_knock_unconscious(self):
        """True for melee attacks eligible for the 5e knockout rule.

        Ranged and thrown attacks cannot knock a creature out. The flag may
        still be set by the UI; resolve() ignores it unless this is True.
        """
        if self.thrown:
            return False
        try:
            return not self.ranged_attack()
        except Exception:
            return False

    def unarmed(self):
        weapon = self.get_attack_info(self.opts)
        return 'unarmed' in weapon.get('properties', [])

    def validate(self, battle_map=None, target=None, battle=None):
        super().validate(battle_map, target=target, battle=battle)
        from natural20.utils.weapon_loading import action_blocked, ammunition_issue
        issue = ammunition_issue(self)
        if issue:
            self.add_validation_issue(issue)
        if action_blocked(self, battle):
            self.add_validation_issue('validation.attack.loading')
        from natural20.utils.weapon_swap import swap_issue
        swap_key = swap_issue(self, battle)
        if swap_key:
            self.add_validation_issue(swap_key)
        target = target if target is not None else self.target
        if target is None or not hasattr(target, 'entity_uid'):
            return
        from natural20.utils.monster_traits import attack_target_issue
        npc_action = self.npc_action if isinstance(self.npc_action, dict) else None
        issue_key = attack_target_issue(self.source, target, npc_action)
        if issue_key:
            self.add_validation_issue(issue_key)
        self._validate_force_wall(battle_map, target)

    def _validate_force_wall(self, battle_map, target):
        """SRD Wall of Force: nothing can physically pass through the wall —
        arrows, bolts and thrown weapons stop dead at it."""
        if battle_map is None:
            return
        try:
            from natural20.spell.objects.wall_of_force import force_wall_blocks_line
        except Exception:
            return
        try:
            src = battle_map.entity_or_object_pos(self.source)
            dst = battle_map.entity_or_object_pos(target)
        except Exception:
            return
        if src is None or dst is None:
            return
        # Flyers above the 10 ft wall can shoot over it.
        flying = getattr(self.source, 'is_flying', None)
        if callable(flying) and flying() and float(
                getattr(self.source, 'altitude_ft', 0.0) or 0.0) >= 10.0:
            return
        if force_wall_blocks_line(battle_map, tuple(src), tuple(dst)):
            self.add_validation_issue('validation.attack.force_wall')

    def build_map(self):
        def set_weapon(weapon):
            action2 = self.clone()
            if self.source.npc():
                action2.npc_action = weapon
            else:
                action2.using = weapon
            def set_target(target):
                action = action3.clone()
                action.target = target
                return action

            action3 = action2.clone()
            weapon_spec = {'type': 'select_target', 'weapon': action3.using}
            try:
                weapon_info = self.session.load_weapon(action3.using)
                weapon_spec['range'] = weapon_info.get('range_max') or weapon_info.get('range', 5)
            except Exception:
                weapon_spec['range'] = 5
            return {
                'action': action3,
                'param': [
                    {
                        'type': 'select_target',
                        'num': 1,
                        'weapon': action3.using,
                        'range': weapon_spec['range'],
                        'target_types': ['enemies', 'objects'],
                    }
                    ],
                'next': set_target
            }

        return {
                'param': [
                    {'type': 'select_weapon'}
                ],
                'next': set_weapon
        }

    def build(session, source):
        action = AttackAction(session, source, 'attack')
        return action.build_map()

    @staticmethod
    def apply(battle, item, session=None):
        if session is None:
            session = battle.session
        if 'flavor' in item and item['flavor']:
            flavor = item.get('flavor', item.get('description', None))
            session.event_manager.received_event({'event': 'flavor', 'source': item['source'], 'target': item.get('target', None), 'text': flavor})
        if item['type'] == 'save_success':
            session.event_manager.received_event({'event': 'save_success', 'source': item['source'], 'save_type': item['save_type'], 'roll': item['roll'], 'dc': item['dc']})
        elif item['type'] == 'save_fail':
            session.event_manager.received_event({'event': 'save_fail', 'source': item['source'], 'save_type': item['save_type'], 'roll': item['roll'], 'dc': item['dc']})
        elif item['type'] == 'prone':
            item['source'].do_prone(battle=battle)
        elif item['type'] == 'weapon_mastery_push':
            target = item.get('target')
            source = item.get('source')
            dest = None
            if target is not None and source is not None and battle is not None:
                battle_map = battle.map_for(source)
                if battle_map is not None:
                    src_pos = battle_map.entity_or_object_pos(source)
                    if src_pos is not None:
                        dest = target.push_from(
                            battle_map, *src_pos, distance=item.get('distance', 10)
                        )
                        if dest:
                            occupied = battle_map.entity_at(*dest)
                            if occupied is None or occupied is target:
                                still_on_map = False
                                try:
                                    still_on_map = battle_map.entity_or_object_pos(target) is not None
                                except Exception:
                                    still_on_map = False
                                if still_on_map:
                                    battle_map.forced_move_to(
                                        target, dest[0], dest[1], battle,
                                        source=source, cause='is pushed')
            session.event_manager.received_event({
                'event': 'weapon_mastery',
                'mastery': 'push',
                'source': item.get('source'),
                'target': target,
                'destination': dest,
            })
        elif item['type'] == 'weapon_mastery_topple':
            target = item.get('target')
            if target is not None and hasattr(target, 'do_prone'):
                target.do_prone(battle=battle)
            session.event_manager.received_event({
                'event': 'weapon_mastery',
                'mastery': 'topple',
                'source': item.get('source'),
                'target': target,
            })
        elif item['type'] == 'weapon_mastery_graze':
            target = item.get('target')
            source = item.get('source')
            dmg = int(item.get('damage') or 0)
            if target is not None and dmg > 0:
                target.take_damage(
                    dmg,
                    battle=battle,
                    damage_type=item.get('damage_type'),
                    session=session,
                )
            session.event_manager.received_event({
                'event': 'weapon_mastery',
                'mastery': 'graze',
                'source': source,
                'target': target,
                'damage': dmg,
            })
        elif item['type'] in ('weapon_mastery_sap', 'weapon_mastery_vex', 'weapon_mastery_slow'):
            if item['type'] in ('weapon_mastery_vex', 'weapon_mastery_slow'):
                hit = item.get('hit_result') or {}
                if not (hit.get('_damage_dealt', 0) or (hit.get('_hit_state') or {}).get('mastery_damage_dealt', 0)):
                    return
                from natural20.weapon_mastery import _entity_uid
                source, target = item['source'], item['target']
                if item['type'] == 'weapon_mastery_vex':
                    if getattr(source, '_vex_advantage_vs', None) is None:
                        source._vex_advantage_vs = {}
                    source._vex_advantage_vs[str(_entity_uid(target))] = True
                    source._vex_applied_this_turn = True
                else:
                    target._mastery_slow_ft = 10
                    target._mastery_slow_from = _entity_uid(source)
            session.event_manager.received_event({
                'event': 'weapon_mastery',
                'mastery': item['type'].replace('weapon_mastery_', ''),
                'source': item.get('source'),
                'target': item.get('target'),
            })
        elif item['type'] == 'effect':
            if item['effect'] == 'life_drain':
                from natural20.utils.monster_traits import reduce_max_hp
                drained = (item['context'].get('info') or {}).get('_applied_damage')
                if drained is None:
                    drained = item['context']['damage'].result()
                reduce_max_hp(item['source'], drained, battle)
            elif item['effect'] == 'no_healing':
                from natural20.effects.no_healing_effect import NoHealingEffect
                target = item['source']
                attacker = item['context'].get('source')
                if not target.object() and not target.dead():
                    NoHealingEffect.apply_to(target, attacker)
                    session.event_manager.received_event({
                        'event': 'no_healing',
                        'source': attacker,
                        'target': target,
                    })
            elif item['effect'] == 'engulf':
                if not item['context'].get('source').has_casted_effect('engulf'):
                    if not item['source'].immune_to_condition('grappled'):
                        effect = EngulfEffect(session, battle, item['context']['source'], item['source'], 15, '1d8+4')
                        effect.source = item['context']['source']
                        effect.engulf(item['source'])
            elif item['effect'] == 'strength_drain':
                reduction_value = DieRoll.roll("1d4").result()
                if item['source'].strength() - reduction_value < 1:
                    item['source'].make_dead()
                else:
                    effect = StrengthDrainEffect(battle, item['source'], reduction_value)
                    item['source'].register_effect('strength_override', effect, effect=effect)
                    item['source'].register_event_hook('long_rest', effect)
                    item['source'].register_event_hook('short_rest', effect)
        elif item['type'] == 'damage':
            if item['target'].passive():
                item['target'].is_passive = False

            if not (isinstance(item.get('npc_action'), dict) and item['npc_action'].get('no_damage')):
                damage_event(item, battle)
            from natural20.utils.great_weapon_master import note_hew_trigger
            note_hew_trigger(battle, item, crit=bool(item.get('critical')))
            if item.get('maneuver') in ['disarming_attack', 'riposte']:
                item['source'].consume_resource('superiority_dice')
            if (
                battle
                and item.get('as_reaction')
                and item['source'].class_feature('sentinel')
                and battle.entity_state_for(item['target'])
            ):
                battle.entity_state_for(item['target'])['movement'] = 0
            __class__.consume_resource(battle, item)
        elif item['type'] == 'miss':
            if item['target'].passive():
                item['target'].is_passive = False
            if item.get('maneuver') == 'riposte':
                item['source'].consume_resource('superiority_dice')
            __class__.consume_resource(battle, item)
            if item.get('blind_square') is not None:
                __class__._emit_blind_miss(battle, item, session)
            elif item.get('mirror_image'):
                from natural20.spell.mirror_image_spell import MirrorImageSpell
                MirrorImageSpell.emit_duplicate_event(battle, item, session)
            else:
                session.event_manager.received_event({'attack_roll': item['attack_roll'],
                                                      'attack_name': item['attack_name'],
                                                      'attack_thrown': item['thrown'],
                                                      'advantage_mod': item['advantage_mod'],
                                                      'as_reaction': bool(item['as_reaction']),
                                                      'adv_info': item['adv_info'],
                                                      'thrown': item['thrown'],
                                                      'source': item['source'],
                                                      'target': item['target'],
                                                      'as_legendary_action': bool(item['as_legendary_action']),
                                                      'event': 'miss'})
        elif item['type'] == 'blind_miss':
            __class__.consume_resource(battle, item)
            __class__._emit_blind_miss(battle, item, session)
        elif item['type'] == 'targeting_ward':
            from natural20.utils.targeting_ward import apply_ward_item
            apply_ward_item(battle, item, session)
            if item.get('consume_attack'):
                __class__.consume_resource(battle, item)
        elif item['type'] == 'disarm':
            target = item['target']
            disarmed_item = item.get('item')
            if disarmed_item:
                target.unequip(disarmed_item)
                session.event_manager.received_event({
                    'event': 'disarm',
                    'source': item['source'],
                    'target': target,
                    'item': disarmed_item,
                })
        elif item['type'] == 'additional_damage':
            __class__._apply_additional_damage(battle, item, session)
            from natural20.utils.great_weapon_master import note_hew_trigger
            note_hew_trigger(battle, item)
        elif item['type'] == 'charge_rider':
            __class__._apply_charge_rider(battle, item, session)
        elif item['type'] == 'attack_weapon_swap':
            from natural20.utils.weapon_swap import apply_swap
            apply_swap(battle, item, session)
        elif item['type'] == 'grapple_on_hit':
            target, source = item['target'], item['source']
            if not target.dead() and not target.immune_to_condition('grappled'):
                target.do_grappled_by(source)
                if item.get('escape_dc'):
                    target.attributes.setdefault('grapple_escape_dcs', {})[source.entity_uid] = int(item['escape_dc'])
                session.event_manager.received_event({
                    'event': 'grappled_on_hit',
                    'source': source,
                    'target': target,
                    'escape_dc': item.get('escape_dc') or '-',
                    'damage_type': item.get('damage_type') or 'weapon',
                })
        elif item['type'] == 'charmed':
            from natural20.utils.monster_traits import apply_charm
            context = item.get('context') or {}
            apply_charm(
                item['source'], context.get('source'),
                save_dc=context.get('save_dc'),
                duration=context.get('duration'),
                repeat_save_when_harmed=context.get('repeat_save_when_harmed', True),
            )

    @staticmethod
    def _emit_blind_miss(battle, item, session):
        """Log a blind-attack miss without revealing whether anything was there."""
        session.event_manager.received_event({
            'event': 'blind_miss',
            'source': item['source'],
            'square': list(item['blind_square']),
            'attack_name': item['attack_name'],
            'attack_roll': item['attack_roll'],
            'thrown': item['thrown'],
            'as_reaction': bool(item['as_reaction']),
            'as_legendary_action': bool(item['as_legendary_action']),
        })

    @staticmethod
    def _apply_charge_rider(battle, item, session):
        """Charge trait rider (e.g. the minotaur's Charge): after the charging
        attack hits, the target makes the configured save or is pushed away
        from the charger and knocked prone."""
        target, source = item['target'], item['source']
        cfg = item.get('charge') or {}
        if target.dead():
            return
        save_type, _, dc_text = str(cfg.get('save_dc', '')).partition(':')
        try:
            dc = int(dc_text)
        except ValueError:
            return
        roll = target.save_throw(save_type, battle=battle, opts={
            'dc': dc, 'save_tags': cfg.get('save_tags') or []})
        event = {
            'event': 'charge_rider',
            'source': source,
            'target': target,
            'attack_name': item.get('attack_name'),
            'save_type': save_type,
            'dc': dc,
            'roll': roll,
        }
        if roll.result() >= dc:
            event['saved'] = True
            session.event_manager.received_event(event)
            return
        event['saved'] = False
        battle_map = battle.map_for(source) if battle is not None else None
        if battle_map is None:
            battle_map = getattr(target, 'current_map', lambda: None)()
        if battle_map is not None and cfg.get('push_ft'):
            pos = battle_map.position_of(source)
            if pos:
                push_to = target.push_from(battle_map, pos[0], pos[1],
                                           distance=int(cfg['push_ft']))
                if push_to and tuple(push_to) != tuple(battle_map.position_of(target)):
                    battle_map.forced_move_to(target, push_to[0], push_to[1], battle,
                                              source=source, cause='is knocked back')
        if cfg.get('prone', True) and not target.immune_to_condition('prone'):
            target.do_prone(battle=battle)
        session.event_manager.received_event(event)

    @staticmethod
    def _apply_additional_damage(battle, item, session):
        target, source = item['target'], item['source']
        if target.dead():
            return
        # Uncanny Dodge halves the whole attack, riders included.
        if (item.get('_hit_state') or {}).get('uncanny_dodge') and not item.get('_dodged'):
            item['damage'] = item['damage'].half() if hasattr(item['damage'], 'half') else int(item['damage'] or 0) // 2
            item['_dodged'] = True
        amount = item['damage'].result() if hasattr(item['damage'], 'result') else int(item['damage'] or 0)
        session.event_manager.received_event({
            'event': 'additional_damage',
            'source': source,
            'target': target,
            'value': amount,
            'damage_type': item['damage_type'],
            'attack_name': item.get('attack_name'),
        })
        target.take_damage(amount, battle=battle, damage_type=item['damage_type'],
                           session=session, roll_info=item['damage'], item=item,
                           critical=bool(item.get('critical')))
        drained = int(item.get('_applied_damage', amount) or 0)
        if item.get('life_drain') and drained > 0 and not target.object():
            from natural20.utils.monster_traits import reduce_max_hp
            session.event_manager.received_event({
                'event': 'life_drain',
                'source': source,
                'target': target,
                'value': drained,
            })
            reduce_max_hp(target, drained, battle)
            if not source.dead():
                source.heal(drained)

    def consume_resource(battle, item):
        if item.get('source'):
            if item['source'].properties.get('spiritual'):
                item['source'] = item['source'].owner

        if item.get('ammo'):
            item['source'].deduct_item(item['ammo'], 1)

        if item.get('thrown'):
            if item['source'].item_count(item['weapon']) > 0:
                item['source'].deduct_item(item['weapon'], 1)
            else:
                item['source'].unequip(item['weapon'], transfer_inventory=False)

            # A thrown weapon that hits lands in (or near) the target's
            # space; picking it back up is an Object Interaction. It never
            # ends up in the target's inventory.
            if item.get('target') is not None:
                ground_pos = item['battle'].entity_or_object_pos(item['target'])
            else:
                ground_pos = tuple(item['blind_square'])
            ground_object = next((o for o in item['battle'].map_for(item['source']).objects_at(*ground_pos) if isinstance(o, Ground)), None)
            if ground_object:
                ground_object.add_item(item['weapon'])

        if battle:
            entity_state = battle.entity_state_for(item['source'])
            if entity_state:
                # Reckless Attack gating: "when you make your first attack
                # on this turn."
                entity_state['attacks_this_turn'] = int(entity_state.get('attacks_this_turn') or 0) + 1
            if entity_state and item.get('npc_action') and item['npc_action'].get('multiattack_group') and not item.get('as_reaction') and not item.get('as_bonus_action') and not item.get('as_legendary_action') and not item.get('second_hand'):
                entity_state['multiattack_started'] = True

            # Free attacks granted by other features (e.g., Monk Flurry of
            # Blows) must not consume action economy or set follow-up flags.
            if item.get('_hew') and entity_state:
                entity_state['hew_pending'] = None
            if item.get('_granted_attack') and entity_state:
                entity_state['granted_attack'] = None

            if item.get('_free_attack'):
                item['source'].break_stealth()
                battle.dismiss_help_for(item['target'], attacker=item['source'])
                return

            if item.get('as_reaction'):
                battle.consume(item['source'], 'reaction')
            elif item.get('as_bonus_action'):
                battle.consume(item['source'], 'bonus_action')
            elif item.get('as_legendary_action'):
                from natural20.utils.legendary_actions import legendary_action_cost
                battle.consume(item['source'], 'legendary_actions',
                               legendary_action_cost(item.get('npc_action')))
            elif item.get('second_hand'):
                battle.consume(item['source'], 'bonus_action')
            else:
                state = battle.entity_state_for(item['source'])
                extra_left = 0
                if state:
                    try:
                        extra_left = int(state.get('extra_attacks_remaining') or 0)
                    except (TypeError, ValueError):
                        extra_left = 0
                if extra_left > 0:
                    state['extra_attacks_remaining'] = extra_left - 1
                else:
                    battle.consume(item['source'], 'action')
                    using_multiattack = bool(
                        item.get('npc_action')
                        and isinstance(item.get('npc_action'), dict)
                        and item['npc_action'].get('multiattack_group')
                    )
                    if not using_multiattack and state is not None:
                        from natural20.sidekick import extra_attack_count
                        count = extra_attack_count(item['source'])
                        if count > 1:
                            state['extra_attacks_remaining'] = count - 1
                from natural20.utils.weapon_loading import record_attack
                record_attack(battle, item, new_action=extra_left <= 0)

            item['source'].break_stealth()

            weapon = battle.session.load_weapon(item['weapon']) if item.get('weapon') else None

            if weapon and 'light' in weapon.get('properties', []) and not battle.two_weapon_attack(item['source']) and not item['second_hand']:
                battle.entity_state_for(item['source'])['two_weapon'] = item['weapon']
            elif battle.entity_state_for(item['source']):
                battle.entity_state_for(item['source'])['two_weapon'] = None

            # Monk - Martial Arts: taking the Attack action with an unarmed
            # strike or a monk weapon grants a bonus-action unarmed strike.
            source_entity = item['source']
            if (
                weapon is not None
                and not item.get('as_reaction')
                and not item.get('as_bonus_action')
                and not item.get('as_legendary_action')
                and not item.get('second_hand')
                and not item.get('_free_attack')
                and getattr(source_entity, 'class_feature', None)
                and source_entity.class_feature('martial_arts')
                and getattr(source_entity, 'is_monk_weapon', None)
                and source_entity.is_monk_weapon(weapon)
            ):
                state_ma = battle.entity_state_for(source_entity)
                if state_ma is not None:
                    state_ma['martial_arts_pending'] = True

            state = battle.entity_state_for(item['source'])
            if state:
                attack_name = item.get('attack_name')
                narrowed = False
                if (
                    attack_name is not None
                    and state.get('multiattack_combos')
                    and isinstance(item.get('npc_action'), dict)
                    and item['npc_action'].get('multiattack_group')
                    and not item.get('as_reaction')
                    and not item.get('as_bonus_action')
                    and not item.get('as_legendary_action')
                ):
                    from natural20.utils.multiattack import narrow_multiattack_groups
                    narrow_multiattack_groups(state, attack_name)
                    narrowed = True
                    if not any(state.get('multiattack', {}).values()):
                        item['source'].clear_multiattack(battle)
                if attack_name is not None:
                    for attacks in state.get('multiattack', {}).values():
                        if narrowed and not item.get('multiattack_clear'):
                            continue
                        if attack_name in attacks:
                            attacks.remove(attack_name)
                            if not attacks or item.get('multiattack_clear'):
                                item['source'].clear_multiattack(battle)

                    for attacks in state.get('multiattack_hits', {}).values():
                        if attack_name not in attacks:
                            attacks[attack_name] = attack_name

            battle.dismiss_help_for(item['target'], attacker=item['source'])

    def with_advantage(self):
        return self.advantage_mod > 0

    def with_disadvantage(self):
        return self.advantage_mod < 0

    BLIND_ASSUMED_AC = 14

    def compute_hit_probability(self, battle, opts = None):
        if self.target is None and self.target_square is not None:
            _, _, attack_mod, _, _ = self.get_weapon_info(opts or {})
            confidence = float(getattr(self, 'blind_confidence', 0.35))
            return confidence * DieRoll.estimate(DieRoll.d20(attack_mod), disadvantage=True).prob(self.BLIND_ASSUMED_AC)
        advantage_mod, adv_info, attack_mod = self.compute_advantage_info(battle, opts)
        target_ac, _cover_ac = effective_ac(battle, self.source, self.target,
                                            weapon=self.get_attack_info(opts or {}), thrown=self.thrown)

        return DieRoll.estimate(DieRoll.d20(attack_mod),
                                advantage=advantage_mod > 0,
                                disadvantage=advantage_mod < 0).prob(target_ac)

    def compute_advantage_info(self, battle, opts=None):
        if opts is None:
            opts = {}

        weapon, _, attack_mod, _, _ = self.get_weapon_info(opts)
        # Scoring/preview path: peek at Sap/Vex markers without spending them.
        advantage_mod, adv_info = target_advantage_condition(self.session, self.source, self.target, weapon, battle=battle, thrown=self.thrown,
                                                            consume_masteries=False)
        return advantage_mod, adv_info, attack_mod


    def avg_damage(self, battle, opts=None):
        if opts is None:
            opts = {}
        weapon, _, _, damage_roll, _ = self.get_weapon_info(opts)
        from natural20.utils.monster_traits import additional_damage_entries, average_roll
        total = 0.0
        if damage_roll and not self.grapple_instead:
            total += DieRoll.estimate(damage_roll).expected()
        for entry in additional_damage_entries(weapon):
            total += average_roll(entry['damage_die'])
        return total

    def ai_value(self, battle):
        """Expected value of this attack for heuristic controllers.

        Adds to plain hit-chance x damage: life-drain healing when hurt, the
        follow-up attack a grapple enables (e.g. a bite that needs a grappled
        target), and save-or-condition riders such as Charm.
        """
        value = self._ai_value(battle)
        from natural20.utils.pointless_actions import _downed, finishes_downed
        if self.target is not None and _downed(self.target) and not finishes_downed(self.source):
            # Damage past 0 HP only adds death save failures (the auto-crit
            # inflates the raw number); standing foes come first.
            value *= DOWNED_TARGET_WEIGHT
        from natural20.utils.polymorph import polymorphed_by_side_of
        if self.target is not None and polymorphed_by_side_of(self.target, self.source, battle):
            # Hitting a beast form our side imposed ends that control early.
            value *= DOWNED_TARGET_WEIGHT
        return value

    def _ai_value(self, battle):
        from natural20.utils.monster_traits import (
            additional_damage_entries, attack_target_issue, average_roll, is_charmed_by,
        )
        hit_chance = self.compute_hit_probability(battle)
        value = hit_chance * self.avg_damage(battle)
        weapon = self.get_attack_info(self.opts) if (self.npc_action or self.using) else None
        if not isinstance(weapon, dict):
            return value
        target = self.target
        source = self.source
        if source.hp() < source.max_hp():
            drain = sum(average_roll(e['damage_die']) for e in additional_damage_entries(weapon) if e.get('life_drain'))
            value += hit_chance * min(drain, source.max_hp() - source.hp()) * 0.5
        if self.grapple_instead and target is not None and source not in (getattr(target, 'grapples', None) or []):
            state = battle.entity_state_for(source) if battle else None
            allowed = set()
            for names in ((state or {}).get('multiattack') or {}).values():
                allowed.update(names)
            for follow_up in getattr(source, 'npc_actions', None) or []:
                if follow_up is weapon or not follow_up.get('target_if'):
                    continue
                if allowed and follow_up['name'] not in allowed:
                    continue
                conditions = follow_up['target_if']
                if isinstance(conditions, str):
                    conditions = conditions.replace('|', ',').split(',')
                if 'grappled_by_source' not in [str(c).strip() for c in conditions]:
                    continue
                if attack_target_issue(source, target, follow_up) is None:
                    continue
                follow = average_roll(follow_up['damage_die']) if follow_up.get('damage_die') else 0
                follow += sum(average_roll(e['damage_die']) for e in additional_damage_entries(follow_up))
                value += hit_chance * follow
                break
        for effect in weapon.get('on_hit') or []:
            outcome = str(effect.get('fail') or '')
            if not outcome.startswith('status:') or target is None:
                continue
            condition = outcome.split(':', 1)[1]
            if target.immune_to_condition(condition):
                continue
            if condition == 'charmed' and is_charmed_by(target, source):
                continue
            if condition in getattr(target, 'statuses', []):
                continue
            fail_chance = 1.0
            if effect.get('save_dc'):
                save_type, _, dc = str(effect['save_dc']).partition(':')
                try:
                    mod = int(target.saving_throw_mod(save_type) or 0)
                    fail_chance = 1.0 - DieRoll.estimate(DieRoll.d20(mod)).prob(int(dc))
                except Exception:
                    fail_chance = 0.5
            weight = float(effect.get('ai_value', weapon.get('ai_value', 8)) or 0)
            value += hit_chance * fail_chance * weight
        return value

    def resolve(self, session, map, opts=None):
        # Equipping and Unequipping Weapons (natural20/utils/weapon_swap.py):
        # a carried weapon is drawn before the attack roll, a stowed one goes
        # back into the inventory after the attack.
        from natural20.utils.weapon_loading import ammunition_issue
        from natural20.utils.weapon_swap import draw_weapon, swap_item
        # A previous shot may have used the last piece of ammunition.
        if ammunition_issue(self):
            self.result.clear()
            return self
        drawn = draw_weapon(self)
        if drawn:
            self._drawn_weapon = drawn
        self._resolve_attack(session, map, opts)
        item = swap_item(self, (opts or {}).get('battle'), getattr(self, '_drawn_weapon', None))
        if item is not None:
            self.result.append(item)
        return self

    def _resolve_attack(self, session, map, opts=None):
        if opts is None:
            opts = {}
        self.result.clear()
        self.forced_miss = False
        battle = opts.get('battle')
        target = opts.get('target') or self.target
        if target is None and self.target_square is not None and battle is not None:
            return self._resolve_blind_attack(session, map, battle, opts)
        if target is None:
            raise Exception('target is a required option for :attack')

        if battle is not None:
            from natural20.utils.targeting_ward import attack_ward_items
            warded, ward_items = attack_ward_items(self, battle, target)
            self.result.extend(ward_items)
            if warded:
                return self

        weapon, attack_name, attack_mod, damage_roll, ammo_type = self.get_weapon_info(opts)
        if (
            battle
            and self.source.class_feature('fancy_footwork')
            and weapon.get('type') == 'melee_attack'
            and target is not None
        ):
            battle.entity_state_for(self.source).setdefault(
                'fancy_footwork_targets',
                set()
            ).add(getattr(target, 'entity_uid', target))

        if self.npc_action and self.npc_action.get('force_hit'):
            self.attack_roll = None
            adv_info = [[],[]]
            self.advantage_mod = 0
        else:
            self.advantage_mod, adv_info = target_advantage_condition(session, self.source, target, weapon, battle=battle, thrown=self.thrown)

            if map:
                self.evaluate_feature_protection(battle, map, target, adv_info)

            if self.attack_roll is None:
                self.attack_roll = DieRoll.roll_with_lucky(self.source, DieRoll.d20(attack_mod), disadvantage=self.with_disadvantage(),
                                            advantage=self.with_advantage(), description='dice_roll.attack', battle=battle)
                if not hasattr(self.attack_roll, 'metadata'):
                    self.attack_roll.metadata = {}
                self.attack_roll.metadata['is_attack_roll'] = True
                self.attack_roll.metadata['roll_kind'] = 'attack_roll'

                if self.source.has_effect('bless'):
                    bless_roll = DieRoll.roll("1d4", description='dice_roll.bless', entity=self.source, battle=battle)
                    self.attack_roll += bless_roll
                from natural20.effects.consumable_buff_effect import attack_roll_dice
                for extra_die in attack_roll_dice(self.source, battle):
                    self.attack_roll += extra_die
                if self.source.has_effect('bane'):
                    bane_roll = DieRoll.roll("1d4", description='dice_roll.bane', entity=self.source, battle=battle)
                    self.attack_roll += DieRoll.roll("-" + str(bane_roll.result()), battle=battle, entity=self.source)
                from natural20.utils.attack_penalties import apply_targeted_penalties
                self.attack_roll = apply_targeted_penalties(self.attack_roll, self.source, target, battle)

                # Phase 3 modifier registry: any effect that registered an
                # ``attack_roll`` modifier contributes here.
                try:
                    registry_mods = self.source.collect_modifiers('attack_roll', {
                        'target': target, 'battle': battle,
                    })
                except Exception:
                    registry_mods = []
                for entry in registry_mods:
                    v = entry['value']
                    if isinstance(v, str) and v:
                        self.attack_roll += DieRoll.roll(
                            v, description=f"attack_modifier:{entry.get('source')}",
                            entity=self.source, battle=battle,
                        )
                    else:
                        try:
                            iv = int(v)
                        except Exception:
                            continue
                        if iv == 0:
                            continue
                        sign = '+' if iv >= 0 else ''
                        self.attack_roll += DieRoll.roll(
                            f"{sign}{iv}", description=f"attack_modifier:{entry.get('source')}",
                            entity=self.source, battle=battle,
                        )

                if self.source.has_effect('attack_roll_bonus'):
                    effect_bonus = self.source.eval_effect('attack_roll_bonus', {
                        'stacked': True, 'value': 0, 'weapon_name': self.using,
                        'target': target, 'battle': battle,
                    })
                    if effect_bonus:
                        sign = '+' if int(effect_bonus) >= 0 else ''
                        self.attack_roll += DieRoll.roll(
                            f"{sign}{int(effect_bonus)}", description='attack_modifier:effects',
                            entity=self.source, battle=battle,
                        )

                from natural20.sidekick import consume_inspiring_help
                self.attack_roll = consume_inspiring_help(self.source, self.attack_roll, battle=battle)

            # print(f"{self.source.name} rolls a {attack_roll} to attack {target.name}")
            self.source.resolve_trigger('attack_resolved', {'target': target})

            from natural20.utils.luck_points import has_reroll_ones_trait
            if has_reroll_ones_trait(self.source) and self.attack_roll.nat_1():
                self.session.log_event({'event': 'lucky_reroll', 'source': self.source, 'roll': self.attack_roll})
                prev_roll = self.attack_roll
                self.attack_roll = self.attack_roll.reroll(lucky=True)
                self.session.event_manager.received_event({'event': 'lucky_reroll', 'source': self.source, 'old_roll': prev_roll, 'roll': self.attack_roll})
                # print(f"{self.source.name} uses lucky to reroll the attack roll to {attack_roll}")

            target_ac, _cover_ac = effective_ac(battle, self.source, target, weapon=weapon, thrown=self.thrown)

            if battle is not None and getattr(self, '_luck_checked_roll', None) is not self.attack_roll:
                from natural20.utils.luck_points import luck_against_attack, luck_on_own_roll
                self.attack_roll = luck_on_own_roll(self.source, self.attack_roll, target_ac, battle=battle,
                                                    target=target)
                self.attack_roll = luck_against_attack(target, self.source, self.attack_roll, target_ac,
                                                       battle=battle)
                self._luck_checked_roll = self.attack_roll

            force_miss, events = after_attack_roll_hook(battle, target, self.source, self.attack_roll, target_ac, {'original_action': self })
            self.forced_miss = bool(force_miss)
            for event in events:
                self.result.append(event)

        self._resolve_hit(battle, target, weapon, self.attack_roll, damage_roll, attack_name, ammo_type, adv_info)
        from natural20.actions.post_attack_teleport_action import window_item
        teleport_window = window_item(self, battle)
        if teleport_window is not None:
            self.result.append(teleport_window)
        return self

    def _resolve_blind_attack(self, session, map, battle, opts):
        """Attack a square the attacker can't see into (5e unseen targets).

        An unseen occupant is attacked normally (the ``target_unseen``
        condition supplies disadvantage). An empty square is an automatic
        miss. Either kind of miss is logged identically so the attacker never
        learns whether the guess was right.
        """
        from natural20.utils.unseen_targets import unseen_occupant
        square = (int(self.target_square[0]), int(self.target_square[1]))
        self.blind_attack = True
        occupant = unseen_occupant(battle, self.source, square)
        if occupant is not None:
            self.resolve(session, map, {**opts, 'target': occupant})
            missed = False
            for item in self.result:
                if item.get('type') == 'miss' and item.get('target') is occupant:
                    item['blind_square'] = square
                    missed = True
            self.target = None if missed else occupant
            return self

        self.result.clear()
        self.forced_miss = False
        weapon, attack_name, attack_mod, _damage_roll, ammo_type = self.get_weapon_info(opts)
        self.advantage_mod = -1
        self.attack_roll = DieRoll.roll_with_lucky(
            self.source, DieRoll.d20(attack_mod), disadvantage=True,
            description='dice_roll.attack', battle=battle,
        )
        self.result.append({
            'type': 'blind_miss',
            'attack_name': attack_name,
            'source': self.source,
            'target': None,
            'blind_square': square,
            'weapon': self.using,
            'battle': battle,
            'thrown': self.thrown,
            'advantage_mod': self.advantage_mod,
            'adv_info': [[], ['target_unseen']],
            'second_hand': self.second_hand(),
            'attack_roll': self.attack_roll,
            'as_reaction': bool(self.as_reaction),
            'as_bonus_action': bool(self.as_bonus_action),
            'as_legendary_action': bool(self.legendary_action),
            'ammo': ammo_type,
            'npc_action': self.npc_action,
            'multiattack_clear': self.npc_action and self.npc_action.get('multiattack_clear_on_miss'),
            'multiattack_hits': False,
        })
        return self

    def _on_hit_riders(self, battle, target, weapon, attack_name, crit):
        """``additional_damage`` and ``grapple_instead`` results for an NPC attack hit."""
        from natural20.utils.monster_traits import additional_damage_entries, grapple_instead_config
        results = []
        # Riders are part of the same hit: they share its death-save failure
        # and massive-damage accounting (see Entity.take_damage).
        hit_state = self.hit_result.setdefault('_hit_state', {}) if isinstance(self.hit_result, dict) else {}
        grapple = grapple_instead_config(weapon) if self.grapple_instead else None
        if grapple is not None:
            results.append({
                'type': 'grapple_on_hit',
                'source': self.source,
                'target': target,
                'battle': battle,
                'escape_dc': grapple.get('escape_dc'),
                'damage_type': weapon.get('damage_type'),
            })
        from natural20.utils.feature_hit_riders import feature_hit_riders
        from natural20.utils.great_weapon_master import gwm_hit_riders
        from natural20.effects.weapon_hit_rider_effect import weapon_hit_riders
        entries = list(additional_damage_entries(weapon, target=target))
        entries += feature_hit_riders(self.source, weapon, thrown=bool(self.thrown))
        entries += weapon_hit_riders(self.source, weapon, battle, thrown=bool(self.thrown))
        entries += gwm_hit_riders(self.source, weapon, battle, as_reaction=bool(self.as_reaction))
        from natural20.utils.monster_traits import charge_config, charge_met
        charge = charge_config(weapon)
        if charge is not None and battle is not None and charge_met(
                battle, self.source, target, charge):
            charge_entry = dict(charge)
            entries.append(charge_entry)
            if charge.get('save_dc'):
                # The push/prone rider resolves in apply() (it needs the map
                # and a save), like the wolf trip but with a shove first.
                results.append({
                    'type': 'charge_rider',
                    'source': self.source,
                    'target': target,
                    'battle': battle,
                    'attack_name': attack_name,
                    'charge': charge,
                })
        for entry in entries:
            results.append({
                'type': 'additional_damage',
                'source': self.source,
                'target': target,
                'battle': battle,
                'attack_name': attack_name,
                'weapon': self.using if isinstance(self.using, str) else None,
                'thrown': bool(self.thrown),
                '_hew': bool(getattr(self, 'is_hew', False)),
                'damage_type': entry.get('damage_type', 'necrotic'),
                'damage': DieRoll.roll(str(entry['damage_die']), crit=crit,
                                       description='dice_roll.additional_damage',
                                       entity=self.source, battle=battle),
                'life_drain': bool(entry.get('life_drain')),
                'critical': crit,
                '_hit_state': hit_state,
            })
        return results

    def _resolve_hit(self, battle, target, weapon, attack_roll, damage_roll, attack_name, ammo_type, adv_info):
        sneak_attack_roll = None
        hit = False
        if attack_roll is None:
            hit = True

        crit = bool(attack_roll is not None and attack_roll.nat_20())
        if not crit and attack_roll is not None and self.source.class_feature('improved_critical'):
            nat = attack_roll.natural_d20() if hasattr(attack_roll, 'natural_d20') else None
            if nat is not None and nat >= 19:
                crit = True
        if (not crit and attack_roll is not None
                and (getattr(target, 'paralyzed', lambda: False)()
                     or getattr(target, 'unconscious', lambda: False)())
                and battle is not None):
            # Any hit on a paralyzed or unconscious creature is a critical
            # hit if the attacker is within 5 feet of it, whatever weapon
            # (or ranged/spell attack) was used.
            attack_map = battle.map_for(self.source)
            if attack_map is not None and attack_map.distance(self.source, target) * attack_map.feet_per_grid <= 5:
                crit = True

        if (
            attack_roll is not None
            and hasattr(self.source, 'can_sneak_attack')
            and self.source.can_sneak_attack(
                battle,
                target,
                weapon,
                advantage=self.with_advantage(),
                disadvantage=self.with_disadvantage(),
            )
        ):
            sneak_attack_roll = DieRoll.roll(self.source.sneak_attack_level(), crit=crit,
                                                description='dice_roll.sneak_attack', entity=self.source, battle=battle)

        if damage_roll is not None:
            from natural20.utils.feat_mechanics import should_roll_damage_twice
            if should_roll_damage_twice(self.source, weapon, battle):
                # Savage Attacker: roll the weapon's damage dice twice and
                # use either total.
                first = DieRoll.roll(damage_roll, crit=crit, description='dice_roll.damage',
                                     entity=self.source, battle=battle)
                second = DieRoll.roll(damage_roll, crit=crit, description='dice_roll.savage_attacker',
                                      entity=self.source, battle=battle)
                damage = first if first.result() >= second.result() else second
            else:
                damage = DieRoll.roll(damage_roll, crit=crit, description='dice_roll.damage',
                                        entity=self.source, battle=battle)

            # Half-Orc Savage Attacks: on a melee weapon crit, add one extra
            # weapon damage die to the critical damage.
            if (self.source.class_feature('savage_attacks')
                    and crit
                    and weapon.get('type') == 'melee_attack'):
                extra = DieRoll.roll(f"1d{damage.die_sides}",
                                     description='dice_roll.savage_attacks',
                                     entity=self.source, battle=battle)
                damage += extra

            # Great Weapon Fighting: melee weapons only (crossbows and bows
            # are Two-Handed too).
            if (self.source.class_feature('great_weapon_fighting')
                    and weapon.get('type') == 'melee_attack'
                    and (weapon.get('properties') and 'two_handed' in weapon['properties'] or (weapon.get('properties') and 'versatile' in weapon['properties'] and self.source.used_hand_slots() <= 1.0))):
                for i, roll in enumerate(damage.rolls):
                    if roll in [1, 2]:
                        r = DieRoll.roll(f"1d{damage.die_sides}", description='dice_roll.great_weapon_fighting_reroll',
                                            entity=self.source, battle=battle)
                        battle.session.log_event({'roll': r, 'prev_roll': roll,
                                                'source': self.source, 'event': 'great_weapon_fighting_roll'})
                        damage.rolls[i] = r.result()

            damage = self.check_weapon_bonuses(battle, weapon, damage, attack_roll)

            # Vorpal weapons (2024 DMG): a natural 20 with a weapon whose
            # YAML sets ``vorpal: true`` removes the target's head — instant
            # death for creatures that need one. Slashing-immune, headless
            # (construct/ooze/plant/swarm) or too-big (Huge+) creatures take
            # an extra 30 slashing damage instead.
            if crit and isinstance(weapon, dict) and weapon.get('vorpal'):
                from natural20.utils.vorpal import vorpal_beheading_roll
                vorpal_roll = vorpal_beheading_roll(self.source, target, weapon, battle)
                if vorpal_roll is not None:
                    damage += vorpal_roll

            target_uid = getattr(target, 'entity_uid', None)
            if getattr(self.source, '_coordinated_strike_uid', None) and target_uid:
                if self.source._coordinated_strike_uid == target_uid:
                    extra = DieRoll.roll(
                        '2d6',
                        crit=crit,
                        description='dice_roll.coordinated_strike',
                        entity=self.source,
                        battle=battle,
                    )
                    damage += extra
                    self.source._coordinated_strike_uid = None

            # Phase 3 modifier registry: any effect that registered a
            # ``damage_roll`` modifier (e.g. Divine Favor, Hunter's Mark)
            # contributes here. Crit doubles dice if value is a dice
            # expression.
            try:
                dmg_mods = self.source.collect_modifiers('damage_roll', {
                    'target': target, 'battle': battle, 'weapon': weapon,
                    'attack_roll': attack_roll,
                })
            except Exception:
                dmg_mods = []
            is_crit = crit
            for entry in dmg_mods:
                v = entry['value']
                if isinstance(v, str) and v:
                    extra = DieRoll.roll(
                        v, crit=is_crit,
                        description=f"damage_modifier:{entry.get('source')}",
                        entity=self.source, battle=battle,
                    )
                    damage += extra
                else:
                    try:
                        iv = int(v)
                    except Exception:
                        continue
                    if iv == 0:
                        continue
                    sign = '+' if iv >= 0 else ''
                    damage += DieRoll.roll(
                        f"{sign}{iv}",
                        description=f"damage_modifier:{entry.get('source')}",
                        entity=self.source, battle=battle,
                    )
            maneuver = getattr(self, 'maneuver', None)
            superiority_roll = None
            if (
                maneuver in ['disarming_attack', 'riposte']
                and getattr(self.source, 'superiority_die', None)
            ):
                superiority_roll = DieRoll.roll(
                    self.source.superiority_die(),
                    crit=is_crit,
                    description=f'dice_roll.maneuver.{maneuver}',
                    entity=self.source,
                    battle=battle,
                )
                damage += superiority_roll
        else:
            damage = DieRoll.roll("0")
            maneuver = getattr(self, 'maneuver', None)
            superiority_roll = None

        if self.grapple_instead and isinstance(weapon, dict) and weapon.get('grapple_instead'):
            damage = DieRoll.roll("0")

        cover_ac_adjustments = 0
        mirror_image = None

        if attack_roll:
            if attack_roll.nat_20():
                hit = True
            elif attack_roll.nat_1():
                hit = False
            else:
                target_ac, cover_ac_adjustments = effective_ac(battle, self.source, target,
                                                               weapon=weapon, thrown=self.thrown)
                from natural20.effects.bardic_inspiration_effect import apply_bardic_inspiration_to_roll
                self.attack_roll = apply_bardic_inspiration_to_roll(
                    self.attack_roll, self.source, target_ac, 'ge', battle=battle,
                )
                attack_roll = self.attack_roll
                hit = attack_roll.result() >= target_ac and not getattr(self, 'forced_miss', False)
            # Re-resolving after an async reaction reuses the attack roll; reuse
            # its duplicate roll too so a duplicate isn't destroyed twice.
            cached = getattr(self, '_mirror_image_check', None)
            if cached is not None and cached[0] is attack_roll and cached[1] is target:
                mirror_image = cached[2]
            else:
                from natural20.spell.mirror_image_spell import MirrorImageSpell
                mirror_image = MirrorImageSpell.check_attack(self.source, target, attack_roll, hit, battle)
                self._mirror_image_check = (attack_roll, target, mirror_image)
            if mirror_image is not None:
                hit = False

        if damage is None:
            raise Exception('damage should is required')

        if hit:
            from natural20.utils.attack_util import offer_uncanny_dodge
            offer_uncanny_dodge(battle, target, self.source, attack_roll, self)
            if not self.hit_result:
                if sneak_attack_roll is not None and hasattr(self.source, 'mark_sneak_attack_used'):
                    self.source.mark_sneak_attack_used(battle)
                if self.source.class_feature('martial_advantage') and battle:
                    for entity in battle.allies_of(self.source):
                        entity_map = battle.map_for(entity)
                        if entity != target and entity_map.distance(entity, target) <= 5:
                            damage += DieRoll.roll("2d6", description='dice_roll.martial_advantage', entity=self.source, battle=battle)
                            break
                self.hit_result = {
                    'source': self.source,
                    'target': target,
                    'type': 'damage',
                    'thrown': self.thrown,
                    'weapon': self.using,
                    'battle': battle,
                    'advantage_mod': self.advantage_mod,
                    'damage_roll': damage_roll,
                    'attack_name': attack_name,
                    'attack_roll': attack_roll,
                    'sneak_attack': sneak_attack_roll,
                    'target_ac': target.armor_class,
                    'cover_ac': cover_ac_adjustments,
                    'adv_info': adv_info,
                    'hit?': hit,
                    'critical': crit,
                    'damage_type': weapon.get('damage_type', None),
                    'damage': damage,
                    'ammo': ammo_type,
                    'as_reaction': bool(self.as_reaction),
                    'as_bonus_action': bool(self.as_bonus_action),
                    'as_legendary_action': bool(self.legendary_action),
                    'second_hand': self.second_hand(),
                    'npc_action': self.npc_action,
                    'multiattack_clear': False,
                    'multiattack_hits': True,
                    'knock_unconscious': bool(self.knock_unconscious) and self.can_knock_unconscious(),
                    '_hew': bool(getattr(self, 'is_hew', False)),
                }
                if self.grapple_instead and isinstance(weapon, dict) and weapon.get('grapple_instead'):
                    self.hit_result['grapple_instead'] = True
                if maneuver:
                    self.hit_result['maneuver'] = maneuver
                    self.hit_result['superiority_die_roll'] = superiority_roll

            self.result.append(self.hit_result)

            stored_reaction = self.has_async_reaction_for_source(self.source, 'on_attack_hit')
            results = self.source.resolve_trigger('on_attack_hit', {
                'result': self.hit_result,
                'stored_reaction': stored_reaction,
                'action': self
            })
            if results:
                if isinstance(results, list):
                    self.result.extend(results)
                else:
                    self.result.append(results)

            self.result.extend(self._on_hit_riders(battle, target, weapon, attack_name, crit))

            try:
                from natural20.weapon_mastery import resolve_mastery_on_hit
                self.result.extend(
                    resolve_mastery_on_hit(self, battle, target, weapon, True, damage)
                )
            except GameLoopControl:
                raise
            except Exception:
                pass

            if maneuver == 'disarming_attack' and target is not None:
                dc = self.source.maneuver_save_dc()
                save_roll = target.save_throw('strength', battle=battle, opts={'dc': dc})
                if save_roll.result() >= dc:
                    self.result.append({
                        'type': 'save_success',
                        'source': target,
                        'save_type': 'strength',
                        'roll': save_roll,
                        'dc': dc,
                    })
                else:
                    self.result.append({
                        'type': 'save_fail',
                        'source': target,
                        'save_type': 'strength',
                        'roll': save_roll,
                        'dc': dc,
                    })
                    disarmed_item = None
                    if getattr(target, 'equipped_weapons', None):
                        weapons = target.equipped_weapons(self.session, valid_weapon_types=['melee_attack', 'ranged_attack'])
                        disarmed_item = weapons[0] if weapons else None
                    if disarmed_item:
                        self.result.append({
                            'type': 'disarm',
                            'source': self.source,
                            'target': target,
                            'item': disarmed_item,
                        })
            
            if weapon.get('on_hit'):
                print(f"Applying on_hit effects for {weapon}")
                for effect in weapon['on_hit']:
                    if effect.get('if') and not self.source.eval_if(effect['if'], {
                         "weapon": weapon, "target":target
                    }):
                        print(f"Skipping on_hit effect {effect}")
                        continue
                    if effect.get('save_dc'):
                        save_type, dc = effect['save_dc'].split(':')
                        if not save_type or not dc:
                            raise Exception('invalid values: save_dc should be of the form <save>:<dc>')
                        # if save_type not in Natural20.Entity.ATTRIBUTE_TYPES:
                        #     raise Exception('invalid save type')
                        description = effect.get('description', 'save')

                        self.result.append({
                            'type': 'flavor',
                            'source': self.source,
                            'target': target,
                            'description': description
                        })

                        save_roll = target.save_throw(save_type, battle=battle, opts={
                            'dc': int(dc), 'save_tags': effect.get('save_tags') or [],
                        })
                        if save_roll.result() >= int(dc):
                            self.result.append({
                                'type': 'save_success',
                                'source': target,
                                'save_type': save_type,
                                'roll': save_roll,
                                'dc': dc
                            })

                            if effect.get('success'):
                                self.result.append(target.apply_effect(effect['success'], {
                                    "battle": battle,
                                    "target": target,
                                    "flavor" : effect.get('flavor_success',None)}))
                        elif effect.get('fail'):
                            self.result.append({
                                'type': 'save_fail',
                                'source': target,
                                'save_type': save_type,
                                'roll': save_roll,
                                'dc': dc
                            })

                            self.result.append(target.apply_effect(effect['fail'], { "battle" : battle,
                                                                    "target": target,
                                                                    "damage": damage,
                                                                    "source": self.source,
                                                                    "flavor": effect.get('flavor_fail'),
                                                                    "save_dc": effect['save_dc'],
                                                                    "duration": effect.get('duration'),
                                                                    "repeat_save_when_harmed": effect.get('repeat_save_when_harmed', True),
                                                                    "info" : self.hit_result}))
                    else:
                        self.result.append(target.apply_effect(effect['fail'], {
                                                                    "battle" : battle,
                                                                    "target": target,
                                                                    "damage": damage,
                                                                    "source": self.source,
                                                                    "flavor": effect.get('flavor_fail'),
                                                                    "duration": effect.get('duration'),
                                                                    "info" : self.hit_result}))
        else:
            self.result.append({
                'attack_name': attack_name,
                'source': self.source,
                'target': target,
                'weapon': self.using,
                'battle': battle,
                'thrown': self.thrown,
                'type': 'miss',
                '_hew': bool(getattr(self, 'is_hew', False)),
                'advantage_mod': self.advantage_mod,
                'adv_info': adv_info,
                'second_hand': self.second_hand(),
                'damage_roll': damage_roll,
                'attack_roll': attack_roll,
                'as_reaction': bool(self.as_reaction),
                'as_bonus_action': bool(self.as_bonus_action),
                'as_legendary_action': bool(self.legendary_action),
                'target_ac': target.armor_class,
                'cover_ac': cover_ac_adjustments,
                'ammo': ammo_type,
                'npc_action': self.npc_action,
                'multiattack_clear': self.npc_action and self.npc_action.get('multiattack_clear_on_miss'),
                'multiattack_hits': False
            })
            if maneuver:
                self.result[-1]['maneuver'] = maneuver
            if mirror_image is not None:
                from natural20.spell.mirror_image_spell import MirrorImageSpell
                self.result[-1]['mirror_image'] = MirrorImageSpell.summary(mirror_image)

            try:
                from natural20.weapon_mastery import resolve_mastery_on_hit
                self.result.extend(
                    resolve_mastery_on_hit(self, battle, target, weapon, False, None)
                )
            except Exception:
                pass

        return self

    def get_attack_info(self, opts=None):
        if opts is None:
            opts = {}

        npc_action = opts.get('npc_action') or self.npc_action

        using = opts.get('using') or self.using
        if using is None and npc_action is None:
            raise Exception('using or npc_action is a required option for :attack')

        if self.source.npc() and using:
            npc_action = next((a for a in self.source.npc_actions if a['name'].lower() == using.lower()), None)

        if self.source.npc():
            if npc_action is None:
                npc_action = next((action for action in self.source.properties['actions'] if action['name'].lower() == using.lower()), None)
            weapon = npc_action
        else:
            weapon = self.session.load_weapon(using)
        return weapon

    def get_weapon_info(self, opts):
        npc_action = opts.get('npc_action') or self.npc_action

        using = opts.get('using') or self.using
        if using is None and npc_action is None:
            raise Exception('using or npc_action is a required option for :attack')

        attack_name = None
        damage_roll = None
        ammo_type = None

        if self.source.npc() and using:
            npc_action = next((a for a in self.source.npc_actions if a['name'].lower() == using.lower()), None)
        
        if self.source.npc():
            if npc_action is None:
                npc_action = next((action for action in self.source.properties['actions'] if action['name'].lower() == using.lower()), None)

            weapon = npc_action
            attack_name = npc_action["name"]
            attack_mod = npc_action.get("attack", None)
            damage_roll = npc_action.get("damage_die", None)
            half_hp_die = npc_action.get("damage_die_half_hp")
            if half_hp_die:
                max_hp = self.source.max_hp()
                current_hp = self.source.hp()
                if max_hp and current_hp is not None and current_hp <= max_hp // 2:
                    damage_roll = half_hp_die
            # NPC YAML ``damage_mod`` (e.g. goblin Shortbow: 1d6 + 2): add the
            # flat bonus to the damage die unless it is already baked into
            # damage_die.
            damage_mod = npc_action.get("damage_mod")
            if damage_roll and damage_mod not in (None, 0, '') and '+' not in str(damage_roll):
                try:
                    mod_val = int(damage_mod)
                except (TypeError, ValueError):
                    mod_val = 0
                if mod_val:
                    damage_roll = f"{damage_roll}{f'+{mod_val}' if mod_val >= 0 else mod_val}"
            ammo_type = npc_action.get("ammo", None)
            if self.source.class_feature('martial_role_attacker'):
                try:
                    attack_mod = int(attack_mod or 0) + 2
                except (TypeError, ValueError):
                    attack_mod = 2
        else:
            weapon = self.session.load_weapon(using)
            if not weapon:
                raise Exception(f"weapon {using} not found")
            from natural20.utils.item_mechanics import effective_item_meta
            weapon = effective_item_meta(self.source, weapon, using)
            attack_name = weapon['name']
            ammo_type = weapon.get('ammo', None)
            attack_mod = self.source.attack_roll_mod(weapon)
            damage_roll = damage_modifier(self.source, weapon, second_hand=self.second_hand(),
                                          drawing=weapon_to_draw(self),
                                          thrown=bool(self.thrown))

            # Tabaxi - Cat's Claws: unarmed strikes deal slashing damage.
            if (
                getattr(self.source, 'class_feature', None)
                and self.source.class_feature('cats_claws')
                and 'unarmed' in (weapon.get('properties') or [])
            ):
                weapon = dict(weapon)
                weapon['damage_type'] = 'slashing'

            # Tortle - Claws: unarmed strikes deal slashing damage (1d6+STR).
            if (
                getattr(self.source, 'class_feature', None)
                and self.source.class_feature('tortle_claws')
                and 'unarmed' in (weapon.get('properties') or [])
            ):
                weapon = dict(weapon)
                weapon['damage_type'] = 'slashing'

        return weapon, attack_name, attack_mod, damage_roll, ammo_type

    def evaluate_feature_protection(self, battle, map, target, adv_info):
        melee_sqaures = target.melee_squares(map, adjacent_only=True)
        for pos in melee_sqaures:
            entity = map.entity_at(*pos)
            if entity == self.source or entity == target or not entity:
                continue
            if not getattr(entity, 'class_feature', None):
                continue

            uses_protection = entity.class_feature('protection') and entity.shield_equipped()
            uses_defender = entity.class_feature('martial_role_defender')
            if not (uses_protection or uses_defender) or not entity.has_reaction(battle):
                continue
            if battle and hasattr(battle, 'can_see') and not battle.can_see(entity, self.source):
                continue

            controller = battle.controller_for(entity)
            if hasattr(controller, 'reaction') and not controller.reaction('feature_protection', target=target,
                                                                            source=entity, attacker=self.source):
                continue

            battle.session.event_manager.received_event({
                "event" : 'feature_protection', "target" : target, "source": entity,
                                                    "attacker": self.source})
            _advantage, disadvantage = adv_info
            disadvantage.append('protection')
            self.advantage_mod = -1
            battle.consume(entity, 'reaction')

    def check_weapon_bonuses(self, battle, weapon, damage_roll, attack_roll):
        if weapon.get('bonus') and weapon['bonus'].get('additional') and weapon['bonus']['additional'].get('restriction') == 'nat20_attack' and attack_roll.nat_20():
            additional_damage = DieRoll.roll(weapon['bonus']['additional']['die'],
                                                description='dice_roll.special_weapon_damage', entity=self.source, battle=battle)
            damage_roll += additional_damage

        return damage_roll
    
    def to_h(self):
        payload = {
            "action_type": self.action_type,
            "target": self.target.entity_uid if self.target else None,
            "using": self.using,
            "npc_action": self.npc_action,
            "as_reaction": self.as_reaction,
            "thrown": self.thrown,
            "second_hand": self.second_hand()
        }
        if self.grapple_instead:
            payload["grapple_instead"] = True
        if self.stow_after:
            payload["stow_after"] = self.stow_after
        return payload


class TwoWeaponAttackAction(AttackAction):
    def __init__(self, session, source, action_type, opts=None):
        super().__init__(session, source, action_type, opts)

    @staticmethod
    def can(entity, battle, options=None):
        if options is None:
            options = {}
        if not battle:
            return False

        session = options.get('session', battle.session)

        return battle and (
            entity.total_bonus_actions(battle) > 0
            and battle.two_weapon_attack(entity)
            and (
                options.get('weapon') != battle.first_hand_weapon(entity)
                or len([a for a in entity.equipped_weapons(session) if a == battle.first_hand_weapon(entity)]) >= 1
            )
        )

    def second_hand(self):
        return True

    def label(self):
        return f"Bonus Action -> {super().label()}"

    def __str__(self):
        return f"TwoWeaponAttack({self.using})"

class LinkedAttackAction(AttackAction):
    def __init__(self, session, source, action_type, opts=None):
        super().__init__(session, source, action_type, opts)

    def clone(self):
        linked_attack = LinkedAttackAction(self.session, self.source, self.action_type, self.opts)
        linked_attack.npc_action = self.npc_action
        linked_attack.as_bonus_action = self.as_bonus_action
        linked_attack.as_reaction = self.as_reaction
        linked_attack.using = self.using
        linked_attack.target = self.target
        linked_attack.thrown = self.thrown
        linked_attack.knock_unconscious = bool(self.knock_unconscious)
        linked_attack.attack_roll = self.attack_roll
        linked_attack.result = self.result
        return linked_attack
