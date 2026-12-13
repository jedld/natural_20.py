from natural20.spell.spell import Spell
from natural20.die_roll import DieRoll
from natural20.utils.spell_attack_util import evaluate_spell_attack, spell_attack_is_critical
from natural20.weapons import damage_modifier, target_advantage_condition
from natural20.utils.ac_utils import effective_ac
from natural20.spell.extensions.hit_computations import AttackSpell


def _beam_count(entity):
    """Eldritch Blast gains additional beams at levels 5, 11, and 17."""
    level = entity.cantrip_level()
    if level >= 17:
        return 4
    if level >= 11:
        return 3
    if level >= 5:
        return 2
    return 1


class EldritchBlastSpell(AttackSpell):
    def __init__(self, session, source, spell_name, details):
        super().__init__(session, source, spell_name, details)
        self.range = 120
        self.damage_type = "force"

    def build_map(self, orig_action):
        entity = self.source
        num_beams = _beam_count(entity)

        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action

        target_param = {
            'type': 'select_target',
            'num': num_beams,
            'range': self.properties['range'],
            'allow_retarget': True,
            'target_types': ['enemies']
        }

        from natural20.utils.class_mechanics import cantrip_push
        max_push = cantrip_push(entity, 'eldritch_blast', None)
        if not max_push:
            return {'param': [target_param], 'next': set_target}

        # Issue #34 Q4: Repelling Blast's push is optional — the caster picks
        # how far each hit shoves its target, up to the invocation's maximum.
        # Same menu shape as Hex: choose the push first, then the targets.
        choices = [[f'Push {max_push} ft', max_push]]
        if max_push > 5:
            choices.append([f'Push {max_push - 5} ft', max_push - 5])
        choices.append(['No push', 0])

        def set_push(choice):
            action = orig_action.clone()
            # None keeps the invocation's full distance; 0 means no push.
            action.push_choice_ft = None if choice is None else int(choice)

            def set_target(target):
                action2 = action.clone()
                action2.target = target
                return action2

            return {'param': [target_param], 'next': set_target}

        return {
            'param': [
                {
                    'type': 'select_choice',
                    'choices': choices,
                    'num': 1,
                    # AI builds take the full push instead of multiplying
                    # every target combination by every push choice.
                    'ai_first_only': True,
                }
            ],
            'next': set_push
        }

    def _damage(self, battle, crit=False, opts=None, estimated=False):
        # Each beam does 1d10 force damage (+ Agonizing Blast style riders).
        from natural20.utils.class_mechanics import cantrip_damage_bonus
        bonus = cantrip_damage_bonus(self.source, 'eldritch_blast')
        expr = '1d10' if not bonus else f"1d10{('+' if bonus > 0 else '')}{bonus}"
        return DieRoll.roll(expr, crit=crit, battle=battle, entity=self.source, description=self.t('dice_roll.spells.generic_damage', spell=self.t('spell.eldritch_blast')), estimated=estimated)

    def avg_damage(self, battle, opts=None):
        return self._damage(battle, crit=False, opts=opts, estimated=True).expected()

    def resolve(self, entity, battle, spell_action, _battle_map):
        targets = spell_action.target

        # Handle single target or multiple targets
        if not isinstance(targets, (list, tuple)):
            targets = [targets]
        else:
            targets = list(targets)

        # Determine number of beams based on character level
        num_beams = _beam_count(entity)

        # If we have fewer targets than beams, repeat the last target
        while len(targets) < num_beams:
            targets.append(targets[-1] if targets else entity)

        # Issue #34 Q4: the player's push choice for this cast (None = the
        # invocation's full distance) narrows Repelling Blast per hit.
        push_choice_ft = getattr(spell_action, 'push_choice_ft', None)

        # Issue #34 Q3: beams resolve beam-after-beam like Scorching Ray's
        # rays (issue #28). SRD 5.2.1 p. 127: "Make a separate attack roll
        # for each beam." Each beam's damage and Repelling Blast push land
        # before the next beam is rolled, so a later beam sees the target
        # pushed away (range, cover, a hostile no longer within 5 ft) or
        # dropped, and a beam whose target an earlier beam killed re-aims at
        # the nearest living enemy before it is rolled.
        from natural20.spell.wizard_spells import _apply_ray_damage_now, _ray_retarget_candidate
        from natural20.utils.class_mechanics import apply_spell_roll_bonuses
        sequential = battle is not None
        battle_map = _battle_map
        if battle_map is None and battle is not None:
            battle_map = battle.map_for(entity)

        result = []

        # Resolve each beam separately
        for i, target in enumerate(targets[:num_beams]):
            from_name = None
            if (sequential and battle_map is not None and target is not entity
                    and hasattr(target, 'dead') and target.dead()):
                replacement = _ray_retarget_candidate(
                    entity, target, battle, battle_map, self.properties.get('range', 120))
                if replacement is not None:
                    from_name = getattr(target, 'name', None)
                    target = replacement

            hit, attack_roll, advantage_mod, cover_ac_adjustments, adv_info, events = evaluate_spell_attack(
                self.session, entity, target, self.properties, battle=battle,
                opts={"action": spell_action, "attack_index": i}
            )

            for event in events:
                result.append(event)

            if from_name is not None:
                retarget_event = {
                    'type': 'spell_ray_retarget',
                    'event': 'spell_ray_retarget',
                    'source': entity,
                    'target': target,
                    'attack_name': 'eldritch_blast',
                    'from_target_name': from_name,
                    'roll': attack_roll,
                }
                self.session.event_manager.received_event(retarget_event)
                result.append(retarget_event)

            if hit:
                damage_roll = self._damage(battle, crit=spell_attack_is_critical(attack_roll, entity, target, battle))
                item = {
                    "source": entity,
                    "target": target,
                    "attack_name": "eldritch_blast",
                    "damage_type": self.damage_type,
                    "attack_roll": attack_roll,
                    "damage_roll": damage_roll,
                    "advantage_mod": advantage_mod,
                    "adv_info": adv_info,
                    "damage": damage_roll,
                    "cover_ac": cover_ac_adjustments,
                    "type": "spell_damage",
                    "spell": self.properties,
                    "effect": self,
                    "action": spell_action,
                    "beam": i + 1
                }
                if sequential:
                    # Rolled against the target as it stands now: no
                    # commit-time re-aim. Land it before the next beam.
                    item['_beam_retargeted'] = True
                    apply_spell_roll_bonuses(entity, self.properties, [item], battle)
                    _apply_ray_damage_now(item, battle)
                result.append(item)
                push = self._push_item(entity, target, battle, _battle_map, push_choice_ft)
                if push:
                    if sequential:
                        EldritchBlastSpell._land_push(battle, push, self.session)
                    result.append(push)
            else:
                miss = {
                    "type": "spell_miss",
                    "source": entity,
                    "target": target,
                    "attack_name": "eldritch_blast",
                    "damage_type": self.damage_type,
                    "attack_roll": attack_roll,
                    "damage_roll": None,
                    "advantage_mod": advantage_mod,
                    "adv_info": adv_info,
                    "cover_ac": cover_ac_adjustments,
                    "spell": self.properties,
                    "effect": self,
                    "action": spell_action,
                    "beam": i + 1
                }
                if sequential:
                    miss['_beam_retargeted'] = True
                result.append(miss)

        return result

    def _push_item(self, entity, target, battle, battle_map, push_choice_ft=None):
        """Repelling Blast style push on a hit (``cantrip_riders`` ``push``).

        ``push_choice_ft`` (issue #34 Q4) is the caster's chosen push
        distance for this cast; ``None`` means the invocation's full
        distance. The choice only narrows the push, never extends it.
        """
        from natural20.utils.class_mechanics import cantrip_push
        feet = cantrip_push(entity, 'eldritch_blast', target)
        if not feet:
            return None
        if push_choice_ft is not None:
            feet = min(int(push_choice_ft), feet)
        if not feet:
            return None
        if battle_map is None and battle is not None:
            battle_map = battle.map_for(entity)
        if battle_map is None:
            return None
        return {
            'type': 'cantrip_push',
            'source': entity,
            'target': target,
            'distance': feet,
            'map': battle_map,
            'effect': self,
            'spell': self.properties,
        }

    @staticmethod
    def _land_push(battle, item, session):
        """Shove the target for one Repelling Blast hit. Each push item lands
        once: at resolve when the beams resolve beam-after-beam, otherwise
        at commit."""
        if item.get('_push_applied'):
            return None
        item['_push_applied'] = True
        source, target, battle_map = item['source'], item['target'], item.get('map')
        if target is None or battle_map is None or target.dead():
            return None
        try:
            src = battle_map.position_of(source)
            push_to = target.push_from(battle_map, src[0], src[1], distance=int(item['distance']))
        except Exception:
            return None
        if push_to is None or tuple(push_to) == tuple(battle_map.position_of(target)):
            return None
        battle_map.forced_move_to(target, push_to[0], push_to[1], battle,
                                  source=source, cause='is repelled')
        session.event_manager.received_event({
            'event': 'forced_push', 'source': source, 'target': target,
            'distance': int(item['distance']), 'position': list(push_to),
        })
        return target

    @staticmethod
    def apply(battle, item, session=None):
        if battle is None:
            return None
        if session is None:
            session = getattr(battle, 'session', None)
        if session is None:
            return None
        item_type = item.get('type')
        if item_type == 'cantrip_push':
            return EldritchBlastSpell._land_push(battle, item, session)
        if item_type not in ('spell_damage', 'spell_miss'):
            return None
        # Issue #34 Q3: beams resolve like Scorching Ray's rays — the target
        # list is locked at cast time, but when an earlier beam (or an
        # interrupting reaction) kills a target before a later beam lands,
        # that beam should not be wasted on a corpse. It re-aims at the
        # nearest living enemy the caster can see within range and makes a
        # fresh attack roll; the retarget is logged so the DM can follow it.
        # Beams resolved in a battle already re-aimed in ``resolve`` (they
        # carry ``_beam_retargeted``); this pass covers the others.
        if item.get('beam') is None or item.get('_beam_retargeted'):
            return None
        caster = item.get('source')
        old_target = item.get('target')
        if caster is None or old_target is None or caster.dead():
            return None
        if not (hasattr(old_target, 'dead') and old_target.dead()):
            return None
        if caster not in getattr(battle, 'entities', {}):
            return None
        battle_map = battle.map_for(caster)
        if battle_map is None:
            return None
        props = item.get('spell') or {}
        rng = props.get('range', 120)
        candidates = []
        for other in list(battle.entities.keys()):
            if other is caster or other is old_target:
                continue
            if other.dead() or (hasattr(other, 'passive') and other.passive()):
                continue
            if not battle.opposing(caster, other):
                continue
            if battle_map.distance(caster, other) * battle_map.feet_per_grid > rng:
                continue
            if battle_map.has_total_cover_between(caster, other):
                continue
            if not battle.can_see(caster, other):
                continue
            candidates.append(other)
        if not candidates:
            return None
        candidates.sort(key=lambda e: (battle_map.distance(caster, e),
                                       getattr(e, 'entity_uid', '')))
        new_target = candidates[0]
        beam = int(item['beam'])
        # A distinct attack_index (beam + 1000) so the original cast's roll
        # cache is never reused.
        reopts = {'attack_index': beam + 1000}
        if item.get('action') is not None:
            reopts['action'] = item['action']
        hit, attack_roll, advantage_mod, cover_ac, adv_info, hook_events = evaluate_spell_attack(
            session, caster, new_target, props, battle=battle, opts=reopts)
        item['_beam_retargeted'] = True
        session.event_manager.received_event({
            'event': 'spell_ray_retarget',
            'source': caster,
            'target': new_target,
            'attack_name': item.get('attack_name'),
            'from_target_name': getattr(old_target, 'name', None),
            'roll': attack_roll,
        })
        item['target'] = new_target
        item['attack_roll'] = attack_roll
        item['advantage_mod'] = advantage_mod
        item['adv_info'] = adv_info
        item['cover_ac'] = cover_ac
        extra = list(hook_events) if hook_events else []
        if hit:
            from natural20.utils.class_mechanics import cantrip_damage_bonus
            bonus = cantrip_damage_bonus(caster, 'eldritch_blast')
            expr = '1d10' if not bonus else f"1d10{('+' if bonus > 0 else '')}{bonus}"
            damage_roll = DieRoll.roll(
                expr, crit=spell_attack_is_critical(attack_roll, caster, new_target, battle),
                battle=battle, entity=caster,
                description='dice_roll.spells.generic_damage')
            item['type'] = 'spell_damage'
            item['damage'] = damage_roll
            item['damage_roll'] = damage_roll
            # The retargeted hit carries its own Repelling Blast push for the
            # new target (the cast's original push item no-ops on the corpse).
            push_choice_ft = getattr(item.get('action'), 'push_choice_ft', None)
            from natural20.utils.class_mechanics import cantrip_push
            feet = cantrip_push(caster, 'eldritch_blast', new_target)
            if feet:
                if push_choice_ft is not None:
                    feet = min(int(push_choice_ft), feet)
            if feet:
                extra.append({
                    'type': 'cantrip_push',
                    'source': caster,
                    'target': new_target,
                    'distance': feet,
                    'map': battle_map,
                    'effect': item.get('effect'),
                    'spell': props,
                })
        else:
            item['type'] = 'spell_miss'
            item.pop('damage', None)
            item.pop('damage_roll', None)
        return extra if extra else None
