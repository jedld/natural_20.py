import pdb


def _die_size(die_str):
    try:
        return int(die_str.split('d', 1)[1])
    except (ValueError, IndexError, AttributeError):
        return 0


def resolve_targeting_range_ft(session, spec, default=5):
    """Resolve targeting range (feet) from a param dict or weapon-backed action spec."""
    if not isinstance(spec, dict):
        if isinstance(spec, (int, float)):
            return int(spec)
        return default

    raw = spec.get('max_range', spec.get('range'))
    if raw is None:
        raw = spec.get('radius')

    if isinstance(raw, str):
        key = raw.strip().lower()
        if key in ('self', 'touch'):
            return 5
        if key == 'sight':
            return 120
        try:
            return int(raw)
        except ValueError:
            raw = None

    if raw is not None:
        try:
            return int(raw)
        except (TypeError, ValueError):
            pass

    weapon_key = spec.get('weapon')
    if weapon_key and session is not None:
        try:
            weapon = session.load_weapon(weapon_key)
            if spec.get('thrown') and weapon.get('thrown'):
                thrown = weapon['thrown']
                return thrown.get('range_max') or thrown.get('range') or default
            return weapon.get('range_max') or weapon.get('range', default)
        except Exception:
            pass

    param_type = (spec.get('type') or '').lower()
    if param_type == 'select_emanation':
        return int(spec.get('radius', 15))
    if param_type in ('select_cone', 'select_cube', 'select_line', 'select_radius', 'select_square'):
        fallback = spec.get('range', 30)
        try:
            return int(fallback)
        except (TypeError, ValueError):
            return 30

    return default


def compute_max_weapon_range(session, action, range=None):
    if isinstance(action, dict):
        return resolve_targeting_range_ft(session, action, default=None)

    if action.action_type == 'grapple':
        return 5
    elif action.action_type == 'help':
        return 5
    elif action.action_type in ['attack', 'two_weapon_attack']:
        if action.npc_action:
            return action.npc_action.get('range_max') or action.npc_action.get('range')
        elif action.using:
            weapon = session.load_weapon(action.using)
            if action.thrown:
                return weapon.get('thrown', {}).get('range_max') or weapon.get('thrown', {}).get('range') or weapon.get('range')
            else:
                return weapon.get('range_max') or weapon.get('range')
    elif action.action_type == 'spell':
        spell = action.spell_action.properties
        return resolve_targeting_range_ft(session, {'range': spell.get('range')}, default=None)

    return range

def damage_modifier(entity, weapon, second_hand=False, thrown=False, drawing=None):
    from natural20.utils.item_mechanics import effective_item_meta
    weapon = effective_item_meta(entity, weapon)
    damage_mod = entity.attack_ability_mod(weapon)

    if second_hand and not entity.class_feature('two_weapon_fighting'):
        from natural20.utils.feat_mechanics import extra_attack_adds_ability
        if not extra_attack_adds_ability(entity, weapon):
            damage_mod = min(damage_mod, 0)

    # Magic weapon bonus to damage rolls
    magic_bonus = weapon.get('magic_bonus', 0)
    if magic_bonus:
        damage_mod += magic_bonus
    from natural20.utils.class_mechanics import enhancement_bonus
    damage_mod += enhancement_bonus(entity, weapon)

    # compute damage roll using versatile weapon property. The bigger die
    # applies only "when used with two hands to make a MELEE attack"
    # (SRD 5.2.1 p.90), so a thrown versatile weapon (Spear) always uses
    # the one-handed die.
    # A damage preview runs before resolve equips a carried weapon.
    # Count the hand it will use without moving any inventory items.
    draw_hands = entity.hand_slots_required(entity._to_item(drawing, weapon)) if drawing else 0
    two_handed_melee = (not thrown
                        and 'versatile' in weapon.get('properties', [])
                        and entity.used_hand_slots() + draw_hands <= 1.0)
    if two_handed_melee:
        damage_roll = weapon.get('damage_2')
    else:
        damage_roll = weapon.get('damage')

    # Monk - Martial Arts (5e SRD): unarmed strikes and monk weapons may
    # roll the Martial Arts die in place of the weapon's normal damage die.
    if (
        getattr(entity, 'class_feature', None)
        and entity.class_feature('martial_arts')
        and getattr(entity, 'martial_arts_die', None)
        and getattr(entity, 'is_monk_weapon', None)
        and entity.is_monk_weapon(weapon)
    ):
        ma_die = entity.martial_arts_die()
        if ma_die:
            damage_roll = ma_die

    # Tabaxi - Cat's Claws: unarmed strikes deal 1d4 slashing damage.
    # Only override when the weapon is the unarmed strike itself, and
    # avoid downgrading a larger Monk Martial Arts die.
    if (
        getattr(entity, 'class_feature', None)
        and entity.class_feature('cats_claws')
        and 'unarmed' in (weapon.get('properties') or [])
    ):
        cur = damage_roll
        cur_size = _die_size(cur) if isinstance(cur, str) and 'd' in cur else 0
        if cur_size < 4:
            damage_roll = '1d4'

    # Dueling applies to the weapon wielded in one hand (SRD 5.1 p. 24).
    if (entity.class_feature('dueling') and weapon.get('type') == 'melee_attack'
            and 'unarmed' not in weapon.get('properties', [])
            and not two_handed_melee
            and entity.used_hand_slots(weapon_only=True) + draw_hands <= 1.0):
        damage_mod += 2

    # Barbarian - Rage (5e SRD): while raging, gain a damage bonus on
    # melee weapon attacks that use STR (rage benefits require not
    # wearing heavy armor).
    if (
        getattr(entity, 'is_raging', None)
        and entity.is_raging()
        and not entity.wearing_heavy_armor()
        and weapon.get('type') == 'melee_attack'
        and entity.attack_ability_mod(weapon) == entity.str_mod()
    ):
        rage_bonus = entity.rage_damage_bonus()
        if rage_bonus:
            damage_mod += rage_bonus

    return f"{damage_roll}{f'+{damage_mod}' if damage_mod >= 0 else damage_mod}"


def target_advantage_condition(session, source, target, weapon, battle=None, source_pos=None, overrides=None, thrown=False,
                               consume_masteries=True):
    if overrides is None:
        overrides = {}
    if target is None:
        raise ValueError("target is mandatory")

    advantages, disadvantages = compute_advantages_and_disadvantages(session, source, target, weapon,
                                                                     battle=battle, source_pos=source_pos, overrides=overrides, thrown=thrown,
                                                                     consume_masteries=consume_masteries)
    advantage_ctr = 0
    advantage_ctr += 1 if advantages else 0
    advantage_ctr -= 1 if disadvantages else 0
    return [advantage_ctr, [advantages, disadvantages]]


def _attacker_within_5ft(battle, source, target, source_pos=None):
    """Whether ``source`` attacks ``target`` from within 5 feet.

    None when there is no battle map to measure on, or when one of the two
    is not on it.
    """
    attack_map = battle.map_for(source) if battle is not None else None
    if attack_map is None:
        return None
    try:
        squares = attack_map.distance(source, target, entity_1_pos=source_pos)
    except ValueError:
        return None
    return squares * attack_map.feet_per_grid <= 5


def compute_advantages_and_disadvantages(session, source, target, weapon,
                                         battle=None, source_pos=None,
                                         overrides=None, thrown=False,
                                         consume_masteries=True):
    if target is None:
        raise ValueError("target is mandatory")
    if overrides is None:
        overrides = {}
    weapon = session.load_weapon(weapon) if isinstance(weapon, str) or isinstance(weapon, str) else weapon
    advantage = overrides.get('advantage', [])
    disadvantage = overrides.get('disadvantage', [])

    if source.has_effect('attack_advantage_modifier'):
        advantage_mod, disadvantage_mod = source.eval_effect('attack_advantage_modifier', { "target" : target }) or ([], [])
        advantage += advantage_mod
        disadvantage += disadvantage_mod

    if target.has_effect('targeted_advantage_override'):
        advantage_mod, disadvantage_mod = target.eval_effect('targeted_advantage_override', { "source" : source }) or ([], [])
        advantage += advantage_mod
        disadvantage += disadvantage_mod

    if source.grappled() and not source.grappled_by(target):
        ruleset = getattr(session, 'ruleset', None)
        try:
            grappled_penalty = bool(ruleset.grappled_attack_disadvantage()) if ruleset is not None else False
        except Exception:
            grappled_penalty = False
        if grappled_penalty:
            disadvantage.append('grappled')

    try:
        from natural20.weapon_mastery import (
            consume_sap_disadvantage, consume_vex_advantage,
            has_sap_disadvantage, has_vex_advantage,
        )
        # SRD 5.2.1 Sap: "On a hit, the target has disadvantage on its next
        # attack roll before the start of your next turn." The marker lives on
        # the sapped creature and is consumed when *it* attacks. Scoring paths
        # (AI hit-chance estimates, JEV, UI previews) only READ the marker;
        # only a real attack roll spends it.
        if consume_masteries:
            if consume_sap_disadvantage(source):
                disadvantage.append('weapon_mastery_sap')
            if consume_vex_advantage(source, target):
                advantage.append('weapon_mastery_vex')
        else:
            if has_sap_disadvantage(source):
                disadvantage.append('weapon_mastery_sap')
            if has_vex_advantage(source, target):
                advantage.append('weapon_mastery_vex')
    except Exception:
        pass

    if (getattr(source, 'attributes', None) or {}).get('frightened_by'):
        from natural20.utils.fear import fear_disadvantage
        disadvantage.extend(fear_disadvantage(source, battle))
    if (getattr(source, 'attributes', None) or {}).get('taunted_by'):
        from natural20.utils.taunt import taunt_disadvantage
        disadvantage.extend(taunt_disadvantage(source, target, battle))

    if source.prone():
        disadvantage.append('prone')
    # SRD 5.1 squeezing changes attack rolls (engine model: disadvantage for
    # the squeezing creature, advantage on attacks against it). SRD 5.2.1
    # (2024) squeezing is purely a movement constraint, so the modifiers are
    # edition-gated (issue #6 item 2).
    _ruleset = getattr(session, 'ruleset', None)
    try:
        _squeeze_mods = bool(_ruleset.squeeze_attack_modifiers()) if _ruleset is not None else True
    except Exception:
        _squeeze_mods = True
    if _squeeze_mods and source.squeezed():
        disadvantage.append('squeezed')
    if source.restrained():
        disadvantage.append('restrained')
    if target.restrained():
        advantage.append('restrained')
    if getattr(target, 'paralyzed', lambda: False)():
        advantage.append('target_paralyzed')
    elif 'stunned' in (getattr(target, 'statuses', None) or []):
        advantage.append('target_stunned')
    # SRD 5.2.1 Petrified (p. 186) and Unconscious (p. 191), as in SRD 5.1:
    # "Attack rolls against you have Advantage."
    if 'petrified' in (getattr(target, 'statuses', None) or []):
        advantage.append('target_petrified')
    if getattr(target, 'unconscious', lambda: False)():
        advantage.append('target_unconscious')

    # Poisoned affects the attacker's rolls (SRD 5.2.1 p. 186).
    if source.poisoned():
        disadvantage.append('poisoned')
    if not source.proficient_with_equipped_armor():
        disadvantage.append('armor_proficiency')
    if _squeeze_mods and target.squeezed():
        advantage.append('squeezed')

    if weapon and 'heavy' in weapon.get('properties', []) and source.size == 'small':
        disadvantage.append('small_creature_using_heavy')

    weapon_type = (weapon.get('type') or '') if isinstance(weapon, dict) else ''
    # Ranged/melee spell attacks take the same modifiers as weapon attacks
    # (SRD: disadvantage on a ranged attack within 5 ft of a hostile).
    is_melee_attack = (not thrown) and weapon_type in ('melee_attack', 'melee_spell_attack')
    is_ranged_attack = thrown or weapon_type in ('ranged_attack', 'ranged_spell_attack')

    if target.prone():
        # SRD 5.2.1 Prone (p. 186), as in SRD 5.1: "An attack roll against you
        # has Advantage if the attacker is within 5 feet of you. Otherwise,
        # that attack roll has Disadvantage." Distance decides, not the attack
        # type: a ranged attack from 5 ft has Advantage, a reach attack from
        # 10 ft has Disadvantage.
        within_5ft = _attacker_within_5ft(battle, source, target, source_pos)
        if within_5ft is None:
            # No map to measure on: fall back to the attack type.
            if weapon and is_melee_attack:
                advantage.append('target_is_prone')
            elif weapon and is_ranged_attack:
                disadvantage.append('target_is_prone_range')
        elif within_5ft:
            advantage.append('target_is_prone')
        else:
            disadvantage.append('target_is_prone_range')

    if battle:
        close_penalty_ft = weapon.get('disadvantage_within_ft_2014') if isinstance(weapon, dict) else None
        if close_penalty_ft and getattr(getattr(session, 'ruleset', None), 'name', '5e-2014') == '5e-2014':
            source_map = battle.map_for(source)
            if source_map is not None and source_map.distance(source, target, entity_1_pos=source_pos) * source_map.feet_per_grid <= close_penalty_ft:
                disadvantage.append('weapon_too_close')
        # SRD Dodge: "attack rolls against that creature have disadvantage"
        # only while the dodger can SEE the attacker. A hidden archer in the
        # dark takes no penalty from a defender who cannot perceive them at
        # all (issue #6 item 60). Compute the dodger's sight once and reuse
        # it for both modifiers.
        target_sees_source = battle.can_see(target, source, entity_2_pos=source_pos)
        if target.dodge(battle) and target_sees_source:
            disadvantage.append('target_dodge')
        if not target_sees_source:
            advantage.append('unseen_attacker')

        if not battle.can_see(source, target, entity_1_pos=source_pos):
            disadvantage.append('target_unseen')

        distract_helpers = [
            helper
            for helper, help_type in battle.help_with(target).items()
            if help_type == 'distract' and helper != source and helper.conscious() and battle.allies(source, helper)
        ]
        if distract_helpers:
            advantage.append('being_helped')

        if weapon and is_ranged_attack:
            from natural20.utils.feat_mechanics import (
                no_adjacent_enemy_disadvantage, no_long_range_disadvantage,
            )
            if (battle.enemy_in_melee_range(source, source_pos=source_pos)
                    and not no_adjacent_enemy_disadvantage(source, weapon, thrown=thrown)):
                disadvantage.append('ranged_with_enemy_in_melee')
            normal_range = weapon.get('range')
            if thrown and isinstance(weapon.get('thrown'), dict):
                normal_range = weapon['thrown'].get('range') or normal_range
            source_map = battle.map_for(source)
            if (isinstance(normal_range, (int, float)) and normal_range and source_map is not None
                    and source_map.distance(source, target, entity_1_pos=source_pos) * source_map.feet_per_grid > normal_range
                    and not no_long_range_disadvantage(source, weapon, thrown=thrown)):
                disadvantage.append('target_long_range')

        if source.class_feature('pack_tactics') and battle.ally_within_enemy_melee_range(source, target, source_pos=source_pos):
            advantage.append('pack_tactics')

    # Barbarian - Reckless Attack (5e SRD): the attacker has advantage on
    # melee weapon attack rolls using STR; in return, attack rolls against
    # the attacker have advantage until the start of their next turn.
    if weapon and not thrown and weapon.get('type') == 'melee_attack':
        if (
            getattr(source, 'is_reckless', None)
            and source.is_reckless()
            and source.attack_ability_mod(weapon) == source.str_mod()
        ):
            advantage.append('reckless_attack')
        if getattr(target, 'is_reckless', None) and target.is_reckless():
            advantage.append('target_is_reckless')
    elif weapon and (thrown or weapon.get('type') == 'ranged_attack'):
        if getattr(target, 'is_reckless', None) and target.is_reckless():
            advantage.append('target_is_reckless')

    return [advantage, disadvantage]
