from natural20.action import Action
from natural20.action import AsyncReactionHandler
from natural20.die_roll import Rollable
import pdb
import math



def _reasons_text(reasons):
    """``['target_is_prone']`` -> `` (target is prone)``."""
    if not reasons:
        return ''
    if isinstance(reasons, str):
        reasons = [reasons]
    words = [str(r).replace('_', ' ').strip() for r in reasons if r]
    return f" ({', '.join(w for w in words if w)})" if words else ''


def to_advantage_str(item):
    if 'adv_info' not in item or item['adv_info'] is None:
        return ''
    advantage_info, disadvantage_info = item['adv_info']
    if item['advantage_mod'] > 0:
        return f' with advantage{_reasons_text(advantage_info)}'
    if item['advantage_mod'] < 0:
        return f' with disadvantage{_reasons_text(disadvantage_info)}'
    return ''


def _spell_class_key(spell_details):
    """Resolve loader key from YAML spell_class (mirrors SpellAction)."""
    spell_class_name = (spell_details or {}).get('spell_class', '')
    spell_class_key = str(spell_class_name).replace('Natural20::', '')
    if not spell_class_key.endswith('Spell'):
        spell_class_key = f'{spell_class_key}Spell'
    return spell_class_key


class UncannyDodgeChoice(Action):
    def __init__(self, session, source):
        super().__init__(session, source, 'uncanny_dodge')
        self.as_reaction = True

    def __str__(self):
        return 'Uncanny Dodge'


def offer_uncanny_dodge(battle, target, attacker, attack_roll, action, attack_index=None):
    if not battle or not attack_roll or not target.class_feature('uncanny_dodge') or not target.has_reaction(battle):
        return
    battle_map = battle.map_for(target)
    if attacker is target or battle_map is None or not battle_map.can_see(target, attacker):
        return
    if not hasattr(attack_roll, 'metadata'):
        attack_roll.metadata = {}
    if 'uncanny_dodge_choice' in attack_roll.metadata:
        return
    target_uid = str(target.entity_uid)
    reserved = getattr(action, '_uncanny_dodge_targets', set()) if action else set()
    if target_uid in reserved:
        attack_roll.metadata['uncanny_dodge_choice'] = False
        return
    reaction_type = f'uncanny_dodge_{attack_index}' if attack_index is not None else 'uncanny_dodge'
    stored = action.has_async_reaction_for_source(target, reaction_type) if action else False
    if stored is not False:
        selected = stored
    else:
        choice = UncannyDodgeChoice(target.session, target)
        controller = battle.controller_for(target)
        if controller is None:
            selected = choice
        else:
            selected = controller.select_reaction(target, battle, battle_map, [choice], {
                'type': 'uncanny_dodge', 'source': target, 'attacker': attacker,
            })
            if hasattr(selected, 'send'):
                if action is None:
                    selected.close()
                    return
                raise AsyncReactionHandler(target, selected, action, reaction_type)
    use = bool(selected)
    attack_roll.metadata['uncanny_dodge_choice'] = use
    if use and action is not None:
        reserved.add(target_uid)
        action._uncanny_dodge_targets = reserved

def damage_event(item, battle):
    if battle:
        session = battle.session
    else:
        session = item['source'].session

    target = item['target']
    attacker = item.get('source')
    target_map = battle.map_for(target) if battle else None
    choice = getattr(item.get('attack_roll'), 'metadata', {}).get('uncanny_dodge_choice')
    if (
        battle
        and item.get('attack_roll') is not None
        and target.class_feature('uncanny_dodge')
        and target.has_reaction(battle)
        and attacker is not target
        and target_map is not None
        and target_map.can_see(target, attacker)
        and choice is not False
    ):
        if hasattr(item['damage'], 'half'):
            item['damage'] = item['damage'].half()
        else:
            item['damage'] = int(item['damage']) // 2
        sneak = item.get('sneak_attack')
        if sneak is not None and sneak is not False:
            item['sneak_attack'] = sneak.half() if hasattr(sneak, 'half') else int(sneak) // 2
        item['uncanny_dodge'] = True
        hit_state = item.get('_hit_state')
        if isinstance(hit_state, dict):
            hit_state['uncanny_dodge'] = True
        battle.consume(target, 'reaction')
        session.event_manager.received_event({
            'source': target,
            'target': item.get('source'),
            'event': 'uncanny_dodge',
        })

    hit_marker = None
    if item.get('attack_roll') is not None and item.get('source') is not target:
        from natural20.utils.reaction_casts import consume_hit_marker
        hit_marker = consume_hit_marker(target, item.get('source'))
        if hit_marker and hit_marker.get('halve_damage') and not item.get('uncanny_dodge'):
            if hasattr(item['damage'], 'half'):
                item['damage'] = item['damage'].half()
            else:
                item['damage'] = int(item['damage']) // 2
            sneak = item.get('sneak_attack')
            if sneak is not None and sneak is not False:
                item['sneak_attack'] = sneak.half() if hasattr(sneak, 'half') else int(sneak) // 2

    dmg = item['damage'].result() if isinstance(item['damage'], Rollable) else item['damage']
    dmg += item['sneak_attack'].result() if item.get('sneak_attack') is not None else 0

    if item.get('critical') is not None:
        critical = bool(item['critical'])
    else:
        critical = item['attack_roll'].nat_20() if item.get('attack_roll') else False

    session.event_manager.received_event({
        'critical': critical,
        'source': item['source'],
        'attack_roll': item.get('attack_roll', None),
        'target': item['target'],
        'event': 'attacked',
        'attack_name': item['attack_name'],
        'damage_type': item['damage_type'],
        'advantage_mod': item.get('advantage_mod', None),
        'as_legendary_action': item.get('as_legendary_action', False),
        'as_reaction': item.get('as_reaction', False),
        'damage_roll': item['damage'],
        'sneak_attack': item.get('sneak_attack',False),
        'adv_info': item.get('adv_info', None),
        'thrown': item.get('thrown', False),
        'spell_save': item.get('spell_save', None),
        'dc': item.get('dc', None),
        'trigger': item.get('trigger'),
        'resistant': target.resistant_to(item['damage_type'], source=item.get('source'), weapon=item.get('weapon')),
        'vulnerable': target.vulnerable_to(item['damage_type']),
        'value': dmg
    })

    if item.get('grapple_instead') and not dmg:
        return

    source = item.get('source')
    if dmg and source is not None and source is not target and hasattr(source, 'resolve_trigger'):
        source.resolve_trigger('dealt_damage', {'target': target, 'battle': battle, 'item': item})

    hp_before = target.hp() if hit_marker else None
    item['target'].take_damage(dmg, battle=battle, critical=critical,
                               session=session,
                               damage_type=item['damage_type'],
                               roll_info=item['damage'] if isinstance(item['damage'], Rollable) else None,
                               sneak_attack=item.get('sneak_attack', False),
                               item=item)
    if hit_marker and hit_marker.get('retaliate'):
        from natural20.utils.reaction_casts import retaliate
        taken = max(0, int(hp_before or 0) - int(target.hp() or 0)) or int(dmg or 0)
        retaliate(hit_marker, target, item.get('source'), taken, battle)



def after_attack_roll_hook(battle, target, source, attack_roll, effective_ac, opts=None):
    if opts is None:
        opts = {}
    force_miss = False

    # check prepared spells of target for a possible reaction
    events = []

    if attack_roll:
        results = target.resolve_trigger('after_attack_roll_target', { 'attack_roll': attack_roll } )
        if results:
            events.append(results)

    original_action = opts.get('original_action')
    if (
        battle is not None
        and attack_roll is not None
        and not getattr(original_action, 'maneuver', None) == 'riposte'
        and not attack_roll.nat_20()
        and attack_roll.result() < effective_ac
        and target is not None
        and source is not None
        and getattr(target, 'has_maneuver', lambda _m: False)('riposte')
        and target.has_resource('superiority_dice')
        and target.has_reaction(battle)
        and target.conscious()
    ):
        try:
            battle_map = battle.map_for(target)
            melee_attack = (
                original_action is not None
                and not original_action.ranged_attack()
                and battle_map is not None
                and battle_map.distance(target, source) * battle_map.feet_per_grid <= 5
            )
        except Exception:
            melee_attack = False
        if melee_attack:
            from natural20.actions.attack_action import AttackAction
            weapons = target.equipped_weapons(
                target.session,
                valid_weapon_types=['melee_attack']
            )
            if weapons:
                riposte = AttackAction(target.session, target, 'attack')
                riposte.using = weapons[0]
                riposte.target = source
                riposte.as_reaction = True
                riposte.maneuver = 'riposte'
                riposte.resolve(target.session, battle_map, {'battle': battle})
                events.append(riposte.result)

    if not isinstance(target, list) and not isinstance(target, tuple):
        targets = [target]
    else:
        targets = target

    for target in targets:
        if hasattr(target, 'prepared_spells'):
            for spell in target.prepared_spells():
                spell_details = target.session.load_spell(spell)
                qty, resource = spell_details['casting_time'].split(':')

                if target.has_reaction(battle) and target.conscious() and resource == 'reaction':
                    # Only consider reaction spells whose trigger is an attack
                    # roll (e.g. Shield). Damage-triggered reactions (e.g.
                    # Hellish Rebuke) are handled by after_take_damage_hook.
                    if spell_details.get('triggers_on_damage'):
                        continue

                    spell_name = spell_details['spell_class'].replace("Natural20::", "")
                    from natural20.utils.spell_loader import load_spell_class
                    try:
                        spell_class = load_spell_class(f"{spell_name}Spell")
                    except Exception:
                        continue
                    if spell_class is None or not hasattr(spell_class, 'after_attack_roll'):
                        continue
                    result, force_miss_result = spell_class.after_attack_roll(battle, target, source, attack_roll,
                                                                            effective_ac, opts)
                    force_miss = True if force_miss_result == 'force_miss' else force_miss
                    events.append(result)

        events = [item for sublist in events for item in sublist]

    # Third-party reaction scan: spells like Silvery Barbs trigger from any
    # creature within range that can see the attacker, not just the target.
    third_party_events = _third_party_reaction_scan(
        battle, target if not isinstance(target, list) else (target[0] if target else None),
        source, attack_roll, effective_ac, opts,
    )
    events.extend(third_party_events)

    # Phase 3 reaction registry: any handler registered via
    # ``Battle.register_reaction_trigger('attack_roll', ...)`` is fired
    # here. Handlers may set ``context['force_miss'] = True`` to short-
    # circuit the attack.
    if battle is not None and getattr(battle, 'reaction_handlers', None):
        primary_target = target if not isinstance(target, list) else (target[0] if target else None)
        ctx = {
            'target': primary_target,
            'attacker': source,
            'attack_roll': attack_roll,
            'effective_ac': effective_ac,
            'opts': opts,
            'force_miss': force_miss,
        }
        registry_events = battle.fire_reaction_window('attack_roll', ctx)
        if registry_events:
            events.extend(registry_events)
        if ctx.get('force_miss'):
            force_miss = True

    if not force_miss and battle is not None and attack_roll is not None:
        from natural20.utils.reaction_casts import hit_reaction_window
        primary_target = target if not isinstance(target, list) else (target[0] if target else None)
        events.extend(hit_reaction_window(battle, primary_target, source, attack_roll, effective_ac,
                                          opts.get('original_action') or opts.get('hit_reaction_action')))

    return force_miss, events


def _third_party_reaction_scan(battle, target, source, attack_roll, effective_ac, opts):
    """Scan all entities on the map for reaction spells that fire on a
    successful attack made by another creature (e.g. Silvery Barbs).

    Returns a flat list of resolved event dicts.
    """
    events = []
    if battle is None or attack_roll is None or source is None:
        return events

    # Only scan when the attack has actually succeeded — third-party reactions
    # like Silvery Barbs are only triggered on a hit.
    if attack_roll.nat_1():
        return events
    if not attack_roll.nat_20() and attack_roll.result() < effective_ac:
        return events

    try:
        bmap = battle.map_for(source)
    except Exception:
        bmap = None
    if bmap is None:
        return events

    try:
        candidates = list(battle.entities.keys())
    except Exception:
        return events

    from natural20.utils.spell_loader import load_spell_class

    seen = set()
    for caster in candidates:
        if caster is None or caster is source or caster is target:
            continue
        if id(caster) in seen:
            continue
        seen.add(id(caster))
        if not hasattr(caster, 'prepared_spells'):
            continue
        if not caster.conscious() or not caster.has_reaction(battle):
            continue

        for spell in caster.prepared_spells():
            spell_details = caster.session.load_spell(spell)
            if not spell_details:
                continue
            if not spell_details.get('triggers_on_attack_success'):
                continue
            casting_time = spell_details.get('casting_time', '')
            if ':' not in casting_time:
                continue
            _, resource = casting_time.split(':')
            if resource != 'reaction':
                continue

            spell_class_name = _spell_class_key(spell_details)
            try:
                spell_class = load_spell_class(spell_class_name)
            except Exception:
                continue
            if spell_class is None or not hasattr(spell_class, 'after_attack_roll'):
                continue
            try:
                result, _force = spell_class.after_attack_roll(
                    battle, caster, source, attack_roll, effective_ac, opts,
                )
            except Exception:
                continue
            if result:
                events.extend(result)
            # Stop scanning further spells for this caster — they only get
            # one reaction.
            if not caster.has_reaction(battle):
                break

    return events


def reaction_spell_damage_gated(source_spell, session):
    """True when damage from ``source_spell`` (a reaction spell) must not open
    another damage reaction. Under 5e-2024 a Rebuke's damage opens it (SRD
    5.2.1 p. 140); Absorb Elements' damage, and 5e-2014, keep the gate."""
    if source_spell not in ('hellish_rebuke', 'absorb_elements'):
        return False
    modern = getattr(getattr(session, 'ruleset', None), 'name', None) == '5e-2024'
    return not (modern and source_spell == 'hellish_rebuke')


def after_take_damage_hook(battle, target, attacker, damage_opts=None):
    """Trigger reaction-cost spells that fire when an entity takes damage.

    Iterates the target's prepared spells, looking for entries flagged with
    ``triggers_on_damage: true`` (e.g. Hellish Rebuke). For each such spell
    that the target can still cast, the controller is asked whether to spend
    the reaction. Returns a list of resolved event dicts (already applied via
    ``damage_event``) for inclusion in the battle log.
    """
    if damage_opts is None:
        damage_opts = {}

    events = []

    if target is None or attacker is None or attacker is target:
        return events
    if not hasattr(target, 'prepared_spells'):
        return events
    if not target.conscious():
        return events
    # Damage that originates from the spell itself must not loop back into
    # another reaction cast on the same hit. 5e-2024 exempts Hellish Rebuke:
    # SRD 5.2.1 p. 140 answers "taking damage from a creature", so the
    # victim of a Rebuke may rebuke back, and one Reaction per round (p. 10)
    # ends the chain.
    if reaction_spell_damage_gated(damage_opts.get('source_spell'), target.session):
        return events

    if battle is not None and not target.has_reaction(battle):
        return events

    session = target.session

    for spell in target.prepared_spells():
        spell_details = session.load_spell(spell)
        if spell_details is None:
            continue
        casting_time = spell_details.get('casting_time', '')
        if ':' not in casting_time:
            continue
        _, resource = casting_time.split(':')
        if resource != 'reaction':
            continue
        if not spell_details.get('triggers_on_damage'):
            continue

        # Build a SpellAction inline (mirrors the Shield reaction wiring) so
        # that resource accounting and consume() behave normally.
        from natural20.actions.spell_action import SpellAction
        from natural20.utils.spell_loader import load_spell_class

        spell_class_name = _spell_class_key(spell_details)
        try:
            spell_class = load_spell_class(spell_class_name)
        except Exception:
            continue

        from natural20.spell.absorb_elements_spell import AbsorbElementsSpell

        is_absorb_elements = AbsorbElementsSpell.is_absorb_elements(spell_details, spell)
        trigger_damage_type = AbsorbElementsSpell.elemental_damage_type(damage_opts, damage_opts)
        if is_absorb_elements:
            if trigger_damage_type is None:
                continue

        action = SpellAction(session, target, 'spell')
        action.spell = spell_details
        action.level = spell_details.get('level', 1)
        action.at_level = action.level
        action.spell_class = spell_class
        spell_instance = spell_class(session, target, spell_class_name, spell_details)
        spell_instance.action = action
        action.spell_action = spell_instance
        action.target = target if is_absorb_elements else attacker
        action.trigger_damage_type = trigger_damage_type
        action.trigger_attacker = attacker

        # Charmed: can't target the charmer with harmful reaction spells
        # (Hellish Rebuke). Absorb Elements targets self and is fine.
        if not is_absorb_elements:
            try:
                from natural20.utils.monster_traits import is_charmed_by
                if is_charmed_by(target, attacker):
                    continue
            except Exception:
                pass

        was_resistant = False
        if is_absorb_elements and trigger_damage_type:
            try:
                was_resistant = bool(target.resistant_to(
                    trigger_damage_type,
                    source=attacker,
                    weapon=damage_opts.get('weapon'),
                ))
            except Exception:
                was_resistant = False
            applied_damage = int(damage_opts.get('applied_damage') or 0)
            raw_damage = damage_opts.get('raw_damage')
            if raw_damage is None and damage_opts.get('damage') is not None:
                damage_val = damage_opts.get('damage')
                if hasattr(damage_val, 'result'):
                    raw_damage = damage_val.result()
                else:
                    raw_damage = damage_val
            try:
                raw_damage = int(raw_damage or 0)
            except (TypeError, ValueError):
                raw_damage = applied_damage
            if not was_resistant and raw_damage > 0:
                # Resistance from Absorb Elements retroactively halves the
                # triggering hit (heal back the mitigated portion).
                action.trigger_heal_amount = raw_damage // 2
            else:
                action.trigger_heal_amount = max(0, raw_damage - applied_damage)
            spell_instance.chosen_damage_type = trigger_damage_type

        # Pick a spell slot (warlock/innate). We only require one if the spell
        # is leveled and the caster has slots available.
        slot_owner = target.owner if target.familiar() else target
        if action.at_level > 0 and hasattr(slot_owner, 'next_spell_slot_level'):
            for spell_class_str in spell_details.get('spell_list_classes', []):
                class_key = spell_class_str.lower()
                slot_level = slot_owner.next_spell_slot_level(class_key, action.at_level)
                if slot_level is not None:
                    action.at_level = slot_level
                    action.spellcasting_class = class_key
                    break

        # Confirm the caster actually has resources for this reaction spell.
        if not SpellAction.can_cast(target, battle, spell, at_level=action.at_level):
            continue

        if not is_absorb_elements:
            # Range check: Hellish Rebuke and similar must reach the attacker.
            distance_ft = 0
            if battle is not None:
                try:
                    bmap = battle.map_for(target)
                    if bmap is not None:
                        distance_ft = bmap.distance(target, attacker) * 5
                except Exception:
                    distance_ft = 0
            if distance_ft > spell_details.get('range', 60):
                continue

        controller = battle.controller_for(target) if battle else None
        chosen = action  # default: cast it (no-controller / test scenarios)
        if controller is not None and hasattr(controller, 'select_reaction'):
            try:
                chosen = controller.select_reaction(
                    target,
                    battle,
                    battle.map_for(target) if battle else None,
                    [action],
                    {
                        'trigger': 'on_damage_taken',
                        'attacker': attacker,
                        'target': target,
                        'spell': spell_details,
                    },
                )
            except Exception:
                chosen = None

        if not chosen:
            continue

        results = spell_instance.resolve(target, battle, action, None)
        spell_instance.consume(battle)

        for r in results:
            if r.get('type') == 'absorb_elements':
                AbsorbElementsSpell.apply(battle, r, session)
                events.append(r)
            elif r.get('type') == 'spell_damage':
                # Mark so the recursive damage from this spell does not retrigger.
                r['source_spell'] = 'hellish_rebuke'
                damage_event(r, battle)
                events.append(r)

    from natural20.actions.wrath_of_the_storm_action import wrath_of_the_storm_reaction
    events.extend(wrath_of_the_storm_reaction(battle, target, attacker, damage_opts))

    from natural20.utils.giant_ancestry import storms_thunder_reaction
    events.extend(storms_thunder_reaction(battle, target, attacker, damage_opts))

    # Phase 3 reaction registry: trigger 'damage_taken' window for any
    # handler registered via ``Battle.register_reaction_trigger``.
    if battle is not None and getattr(battle, 'reaction_handlers', None):
        ctx = {
            'target': target,
            'attacker': attacker,
            'damage_opts': damage_opts,
        }
        registry_events = battle.fire_reaction_window('damage_taken', ctx)
        if registry_events:
            events.extend(registry_events)

    return events
