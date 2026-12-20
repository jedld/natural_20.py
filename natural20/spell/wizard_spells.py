from __future__ import annotations

from natural20.die_roll import DieRoll
from natural20.spell.spell import Spell
from natural20.spell.extensions.damage_scaling import DamageScalingMixin
from natural20.spell.extensions.hit_computations import AttackSpell
from natural20.spell.extensions.save_check import SaveCheck
from natural20.spell.hold_person_spell import HoldPersonSpell
from natural20.spell.extensions.save_for_half import SaveForHalfMixin
from natural20.utils.spell_attack_util import evaluate_spell_attack, spell_attack_is_critical


def _spell_dc(entity, spell_action=None, default='intelligence'):
    ability = default
    if spell_action is not None:
        ability = HoldPersonSpell._caster_spell_ability(entity, spell_action)
    return entity.spell_save_dc(ability)


def _entities_in_squares(battle_map, squares, source):
    targets = []
    for x, y in squares:
        for entity in battle_map.entities_at(x, y):
            if entity is not source and entity not in targets:
                targets.append(entity)
    return targets


class UtilityWizardSpell(Spell):
    """Low-risk tactical representation for utility/narrative wizard spells."""

    TARGET_TYPES = ['self']

    def build_map(self, orig_action):
        target_types = self.properties.get('target_types') or self.TARGET_TYPES
        if target_types == ['point']:
            def set_point(target):
                action = orig_action.clone()
                action.target = target
                return action
            return {'param': [{'type': 'select_square', 'num': 1, 'range': self.properties.get('range', 30)}],
                    'next': set_point}

        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action

        return {'param': [{'type': 'select_target', 'num': 1,
                           'range': self.properties.get('range', 5),
                           'target_types': target_types}],
                'next': set_target}

    @staticmethod
    def _creature_target(target):
        """Single creature from a target that may be ``[entity]`` (auto-targeting) or ``[x, y]`` (point)."""
        if isinstance(target, (list, tuple)):
            creatures = [t for t in target if hasattr(t, 'register_effect')]
            return creatures[0] if creatures else None
        return target if hasattr(target, 'register_effect') else None

    def resolve(self, entity, battle, spell_action, battle_map):
        raw_target = spell_action.target
        target = self._creature_target(raw_target)
        if target is None and not raw_target:
            target = entity
        return [{
            'type': 'wizard_spell_effect',
            'source': entity,
            'target': target,
            'effect': self,
            'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'wizard_spell_effect':
            return None
        if battle and session is None:
            session = battle.session
        target = UtilityWizardSpell._creature_target(item.get('target'))
        spell = item.get('spell') or {}
        effect = item.get('effect')
        status = spell.get('status') or spell.get('id')
        if target is not None and hasattr(target, 'statuses') and status and status not in target.statuses:
            target.statuses.append(status)
        if target is not None and effect is not None:
            duration = spell.get('duration_seconds')
            target.register_effect(status or 'wizard_spell_effect', UtilityWizardSpell,
                                   effect=effect, source=item.get('source'), duration=duration)
        if session:
            session.event_manager.received_event({
                'event': 'spell_buf',
                'spell': effect,
                'source': item.get('source'),
                # Point-targeted casts have no creature; log them as self-cast.
                'target': target if target is not None else item.get('source'),
            })


class ProtectionFromEnergySpell(UtilityWizardSpell):
    TARGET_TYPES = ['allies', 'self']

    @staticmethod
    def resistance_override(entity, opts=None):
        opts = opts or {}
        base = list(opts.get('value') or [])
        effect = opts.get('effect')
        damage_type = getattr(effect, 'chosen_damage_type', None) or getattr(effect, 'properties', {}).get('damage_type')
        if damage_type and damage_type not in base:
            base.append(damage_type)
        return base

    def build_map(self, orig_action):
        choices = [[dt.capitalize(), dt] for dt in ('acid', 'cold', 'fire', 'lightning', 'thunder')]

        def set_damage_type(choice):
            action = orig_action.clone()
            action.spell_action.chosen_damage_type = str(choice).lower()

            def set_target(target):
                next_action = action.clone()
                next_action.target = target
                return next_action

            return {'param': [{'type': 'select_target', 'num': 1,
                               'range': self.properties.get('range', 5),
                               'target_types': ['allies', 'self']}],
                    'next': set_target}

        return {'param': [{'type': 'select_choice', 'choices': choices, 'num': 1}],
                'next': set_damage_type}

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'protection_from_energy':
            return None
        if battle and session is None:
            session = battle.session
        target = item.get('target')
        effect = item.get('effect')
        if target is not None:
            target.register_effect('resistance_override', ProtectionFromEnergySpell,
                                   effect=effect, source=item.get('source'),
                                   duration=(item.get('spell') or {}).get('duration_seconds'))
            if 'protection_from_energy' not in target.statuses:
                target.statuses.append('protection_from_energy')
        if session:
            session.event_manager.received_event({
                'event': 'spell_buf',
                'spell': effect,
                'source': item.get('source'),
                'target': target,
            })

    def resolve(self, entity, battle, spell_action, battle_map):
        return [{
            'type': 'protection_from_energy',
            'source': entity,
            'target': spell_action.target,
            'effect': spell_action.spell_action,
            'spell': self.properties,
        }]


class AreaSaveSpell(DamageScalingMixin, SaveForHalfMixin, Spell):
    SHAPE = 'radius'
    SAVE = 'dexterity'
    BASE_DAMAGE = '1d6'
    PER_SLOT_DAMAGE = '1d6'
    BASE_LEVEL = 1
    DAMAGE_TYPE = None
    RANGE_KEY = 'range'
    SIZE_KEY = 'radius'

    def build_map(self, orig_action):
        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action

        selector = {
            'radius': 'select_radius',
            'line': 'select_line',
            'cone': 'select_cone',
            'square': 'select_square',
        }.get(self.SHAPE, 'select_radius')
        param = {'type': selector, 'num': 1, 'range': self.properties.get(self.RANGE_KEY, 60)}
        if self.SHAPE == 'radius':
            param['radius'] = self.properties.get(self.SIZE_KEY, 20)
        elif self.SHAPE == 'line':
            param['width'] = self.properties.get('width', 5)
        elif self.SHAPE == 'cone':
            param['range'] = self.properties.get('range_cone', self.properties.get('range', 60))
        param['require_los'] = self.properties.get('require_los', False)
        return {'param': [param], 'next': set_target}

    def _damage(self, battle, opts=None, estimated=False):
        return self._scaled_damage_roll(
            battle, self.BASE_DAMAGE, self.PER_SLOT_DAMAGE,
            opts=opts, base_level=self.BASE_LEVEL,
            description=f"dice_roll.spells.{self.properties.get('id', self.name)}",
            estimated=estimated)

    def _target_squares(self, entity, battle_map, target):
        if self.SHAPE == 'line':
            squares = battle_map.squares_in_line(
                battle_map.position_of(entity), target,
                self.properties.get('length', self.properties.get('range', 60)),
                width_ft=self.properties.get('width', 5),
                require_los=self.properties.get('require_los', False))
        elif self.SHAPE == 'cone':
            squares = battle_map.squares_in_cone(
                battle_map.position_of(entity), target,
                self.properties.get('range_cone', self.properties.get('range', 60)) // battle_map.feet_per_grid,
                require_los=self.properties.get('require_los', False))
        elif self.SHAPE == 'square':
            x, y = int(target[0]), int(target[1])
            size = max(1, self.properties.get('area_size', 10) // battle_map.feet_per_grid)
            squares = [(x + dx, y + dy) for dx in range(size) for dy in range(size)]
        else:
            squares = battle_map.squares_in_radius(
                (int(target[0]), int(target[1])),
                self.properties.get(self.SIZE_KEY, 20),
                require_los=self.properties.get('require_los', False))
        return squares

    def _area_targets(self, entity, battle_map, squares):
        # A sphere includes its point of origin and can catch its caster.
        # Keep the existing origin exclusion for lines and cones.
        excluded = None if self.SHAPE == 'radius' else entity
        return _entities_in_squares(battle_map, squares, excluded)

    def _target_entities(self, entity, battle_map, target):
        return self._area_targets(entity, battle_map, self._target_squares(entity, battle_map, target))

    def animation_extra(self):
        """Generic ``action_animator`` hook payload for area spells.

        ``special_effect``/``spell`` pick the registered 2D/3D renderer by
        spell id, ``target_squares`` carries the exact footprint, and
        ``lingering`` asks both clients for a cosmetic post-blast effect
        (burnt decals + flickering flames) on the affected squares. Fire
        areas linger by default; YAML ``vfx_lingering`` overrides the kind
        or sets ``false`` to disable it."""
        spell_id = str(self.properties.get('id') or str(self)).lower().replace(' ', '_')
        extra = {'special_effect': spell_id, 'spell': spell_id}
        if getattr(self, 'footprint_squares', None):
            extra['target_squares'] = self.footprint_squares
        linger = self.properties.get('vfx_lingering')
        if linger is None:
            damage_type = str(self.DAMAGE_TYPE or self.properties.get('damage_type') or '').lower()
            linger = 'fire' if damage_type == 'fire' else None
        if isinstance(linger, str) and linger:
            extra['lingering'] = {'kind': linger, 'seconds': 6}
        return extra

    def resolve(self, entity, battle, spell_action, battle_map):
        at_level = getattr(spell_action, 'at_level', None) or self.properties.get('level', self.BASE_LEVEL)
        try:
            squares = self._target_squares(entity, battle_map, spell_action.target)
        except Exception:
            squares = None
        self.footprint_squares = [list(s) for s in squares] if squares is not None else None
        targets = (self._area_targets(entity, battle_map, squares)
                   if squares is not None
                   else self._target_entities(entity, battle_map, spell_action.target))
        return self.resolve_save_for_half(
            targets,
            ability=self.SAVE,
            dc=_spell_dc(entity, spell_action),
            damage_roll=self._damage(battle, opts={'at_level': at_level}) if targets else None,
            attack_name=self.properties.get('id', str(self)),
            damage_type=self.DAMAGE_TYPE or self.properties.get('damage_type'),
            battle=battle,
        )

    def validate(self, battle_map, target=None, battle=None):
        self.errors.clear()
        if target is None:
            target = self.target
        if not isinstance(target, (list, tuple)) or len(target) != 2:
            self.errors.append('Choose a point on the map within range.')
            return
        try:
            tx, ty = int(target[0]), int(target[1])
        except (TypeError, ValueError):
            self.errors.append('Choose a point on the map within range.')
            return
        if tx < 0 or ty < 0 or tx >= battle_map.size[0] or ty >= battle_map.size[1]:
            self.errors.append('Target point is outside the map.')
            return
        caster = getattr(self, 'source', None) or getattr(getattr(self, 'action', None), 'source', None)
        if caster is None:
            return
        cx, cy = battle_map.position_of(caster)
        range_ft = self.properties.get(self.RANGE_KEY, 60)
        max_squares = max(0, int(range_ft) // battle_map.feet_per_grid)
        if max(abs(tx - cx), abs(ty - cy)) > max_squares:
            self.errors.append('Target point is out of range.')


class FireballSpell(AreaSaveSpell):
    BASE_DAMAGE = '8d6'
    BASE_LEVEL = 3
    SHAPE = 'radius'


class LightningBoltSpell(AreaSaveSpell):
    BASE_DAMAGE = '8d6'
    BASE_LEVEL = 3
    SHAPE = 'line'


class AganazzarsScorcherSpell(AreaSaveSpell):
    BASE_DAMAGE = '3d8'
    PER_SLOT_DAMAGE = '1d8'
    BASE_LEVEL = 2
    SHAPE = 'line'


class ConeOfColdSpell(AreaSaveSpell):
    BASE_DAMAGE = '8d8'
    PER_SLOT_DAMAGE = '1d8'
    BASE_LEVEL = 5
    SHAPE = 'cone'
    SAVE = 'constitution'


class CloudkillSpell(AreaSaveSpell):
    BASE_DAMAGE = '5d8'
    PER_SLOT_DAMAGE = '1d8'
    BASE_LEVEL = 5
    SHAPE = 'radius'
    SAVE = 'constitution'


class SunburstSpell(AreaSaveSpell):
    BASE_DAMAGE = '12d6'
    PER_SLOT_DAMAGE = '0d6'
    BASE_LEVEL = 8
    SHAPE = 'radius'
    SAVE = 'constitution'


class SunbeamSpell(AreaSaveSpell):
    BASE_DAMAGE = '6d8'
    PER_SLOT_DAMAGE = '0d8'
    BASE_LEVEL = 6
    SHAPE = 'line'
    SAVE = 'constitution'


def _apply_ray_damage_now(item, battle):
    """Apply one ray/beam's damage immediately at resolve time (issue #28),
    so the next attack of the same spell sees the updated state: HP and
    consciousness (the Shield offer window, advantage on unconscious
    targets) and the combat-log order (each ray's damage line lands before
    the next ray's reaction events).

    Mirrors the ``spell_damage`` branch of ``SpellAction.apply``. Items
    damaged here carry ``_damage_applied`` so the commit-time pass does not
    apply them twice; a retargeted ray clears the flag so its fresh roll
    lands on the new target at commit."""
    if battle is None or item.get('_damage_applied'):
        return
    target = item.get('target')
    if target is not None and target.passive():
        target.is_passive = False
    try:
        from natural20.sidekick import extra_spell_damage_bonus
        bonus = extra_spell_damage_bonus(item.get('source'), item.get('spell'))
        if bonus:
            dmg = item.get('damage')
            if dmg is not None and hasattr(dmg, '__add__'):
                item['damage'] = dmg + DieRoll.roll(
                    f"{bonus}",
                    description='dice_roll.potent_cantrips',
                    entity=item.get('source'),
                    battle=battle,
                )
                if item.get('damage_roll') is not None:
                    item['damage_roll'] = item['damage']
    except Exception:
        pass
    from natural20.utils.attack_util import damage_event
    damage_event(item, battle)
    item['_damage_applied'] = True


def _ray_retarget_candidate(caster, old_target, battle, battle_map, rng):
    """Nearest living enemy the caster can see within ``rng`` feet with no
    total cover between (issue #54 re-aim target), or None."""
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
    return candidates[0]


class ScorchingRaySpell(AttackSpell):
    def build_map(self, orig_action):
        cast_level = orig_action.at_level or self.properties.get('level', 2)
        rays = 3 + max(0, cast_level - 2)

        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action

        return {'param': [{'type': 'select_target', 'num': rays,
                           'range': self.properties.get('range', 120),
                           'allow_retarget': True,
                           'target_types': ['enemies']}],
                'next': set_target}

    def resolve(self, entity, battle, spell_action, battle_map):
        targets = list(spell_action.target) if isinstance(spell_action.target, (list, tuple)) else [spell_action.target]
        events = []
        from natural20.utils.class_mechanics import apply_spell_roll_bonuses
        for index, target in enumerate(targets):
            # Issue #54: an earlier ray of this cast may have killed the
            # assigned target; re-aim this ray at the nearest living enemy
            # before rolling it, so it is not wasted on a corpse.
            from_name = None
            if battle is not None and battle_map is not None \
                    and hasattr(target, 'dead') and target.dead():
                replacement = _ray_retarget_candidate(
                    entity, target, battle, battle_map,
                    self.properties.get('range', 120))
                if replacement is not None:
                    from_name = getattr(target, 'name', None)
                    target = replacement
            hit, attack_roll, advantage_mod, cover_ac, adv_info, hook_events = evaluate_spell_attack(
                self.session, entity, target, self.properties, battle=battle,
                opts={'action': spell_action, 'attack_index': index})
            events.extend(hook_events)
            if from_name is not None:
                retarget_event = {
                    'type': 'spell_ray_retarget',
                    'event': 'spell_ray_retarget',
                    'source': entity,
                    'target': target,
                    'attack_name': 'scorching_ray',
                    'from_target_name': from_name,
                    'roll': attack_roll,
                }
                self.session.event_manager.received_event(retarget_event)
                events.append(retarget_event)
            if hit:
                damage_roll = DieRoll.roll('2d6', crit=spell_attack_is_critical(attack_roll, entity, target, battle), battle=battle, entity=entity,
                                           description='dice_roll.spells.scorching_ray')
                item = {'source': entity, 'target': target, 'attack_name': 'scorching_ray',
                        'damage_type': self.properties.get('damage_type'), 'attack_roll': attack_roll,
                        'damage_roll': damage_roll, 'advantage_mod': advantage_mod, 'adv_info': adv_info,
                        'damage': damage_roll, 'cover_ac': cover_ac, 'type': 'spell_damage',
                        'ray_index': index,
                        '_ray_retargeted': True,
                        'spell': self.properties}
                # Each ray is a separate damage roll, so each can carry a
                # per-ray spell roll bonus (Alchemical Savant).
                apply_spell_roll_bonuses(entity, self.properties, [item], battle)
                # Issue #28 (SRD 5.2.1 p.161 "Make a ranged spell attack for
                # each ray"): land this ray before rolling the next one.
                _apply_ray_damage_now(item, battle)
                events.append(item)
            else:
                events.append({'source': entity, 'target': target, 'attack_name': 'scorching_ray',
                               'damage_type': self.properties.get('damage_type'), 'attack_roll': attack_roll,
                               'advantage_mod': advantage_mod, 'adv_info': adv_info, 'cover_ac': cover_ac,
                               'ray_index': index,
                               '_ray_retargeted': True,
                               'type': 'spell_miss', 'spell': self.properties})
        return events

    @staticmethod
    def apply(battle, item, session=None):
        """Issue #6 item 54: every ray is a separate attack. The UI locks
        the target list when the spell is cast, but when an earlier ray (or
        an interrupting reaction) kills a target before a later ray lands,
        that ray should not be wasted on a corpse. It re-aims at the
        nearest living enemy the caster can see within range and makes a
        fresh attack roll; the retarget is logged so the DM can follow
        it."""
        if battle is None:
            return None
        if session is None:
            session = getattr(battle, 'session', None)
        if session is None:
            return None
        if item.get('type') not in ('spell_damage', 'spell_miss'):
            return None
        if item.get('ray_index') is None or item.get('_ray_retargeted'):
            return None
        caster = item.get('source')
        old_target = item.get('target')
        if caster is None or old_target is None or caster.dead():
            return None
        if not (hasattr(old_target, 'dead') and old_target.dead()):
            return None
        if not battle or caster not in getattr(battle, 'entities', {}):
            return None
        battle_map = battle.map_for(caster)
        if battle_map is None:
            return None
        props = item.get('spell') or {}
        rng = props.get('range', 120)
        new_target = _ray_retarget_candidate(caster, old_target, battle, battle_map, rng)
        if new_target is None:
            return None
        # Fresh attack roll for the new target: a distinct attack_index
        # (ray + 1000) so the original cast's roll cache is never reused.
        hit, attack_roll, advantage_mod, cover_ac, adv_info, hook_events = evaluate_spell_attack(
            session, caster, new_target, props, battle=battle,
            opts={'attack_index': int(item['ray_index']) + 1000})
        item['_ray_retargeted'] = True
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
        # The resolve-time pass already damaged the (now dead) original
        # target; clear the flag so the commit-time pass runs the sidekick
        # bonus and damage_event again on the fresh roll / new target.
        item.pop('_damage_applied', None)
        if hit:
            damage_roll = DieRoll.roll(
                '2d6', crit=spell_attack_is_critical(attack_roll, caster, new_target, battle),
                battle=battle, entity=caster,
                description='dice_roll.spells.scorching_ray')
            item['type'] = 'spell_damage'
            item['damage'] = damage_roll
            item['damage_roll'] = damage_roll
            # The fresh damage roll should carry the per-ray roll bonus too.
            item.pop('roll_bonuses', None)
            from natural20.utils.class_mechanics import apply_spell_roll_bonuses
            apply_spell_roll_bonuses(caster, props, [item], battle)
        else:
            item['type'] = 'spell_miss'
            item.pop('damage', None)
            item.pop('damage_roll', None)
        return list(hook_events) if hook_events else None


class ChainLightningSpell(Spell):
    """Chain Lightning (SRD, 6th level): one bolt to a primary target, then
    up to three bolts leap from the PRIMARY to other targets, each within
    30 feet of the primary. Each target rolls a Dexterity save (10d8
    lightning, half on success); a target is hit by only one bolt. One
    additional leap per slot level above 6th.

    The VTT only asks the caster to pick the PRIMARY target (the old
    ``num: 4`` multi-pick let players pick four unrelated targets and the
    confirmation flow broke when fewer than four enemies existed). The
    leaping bolts are auto-selected by RAW constraints: hostile creatures
    within 30 ft of the primary, nearest first. Objects can be RAW targets
    too; the auto-leap approximates them away and only prefers creatures."""

    def build_map(self, orig_action):
        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action
        return {'param': [{'type': 'select_target', 'num': 1,
                           'range': self.properties.get('range', 150),
                           'allow_retarget': False,
                           'target_types': ['enemies']}],
                'next': set_target}

    def _jump_targets(self, entity, battle, battle_map, primary, limit):
        """Hostile creatures within the jump range of the primary target,
        nearest first, excluding the caster and the primary itself."""
        if primary is None or limit <= 0:
            return []
        position = battle_map.entity_or_object_pos(primary)
        if position is None:
            return []
        px, py = int(position[0]), int(position[1])
        per_grid = battle_map.feet_per_grid or 5
        radius = int(self.properties.get('jump_range', 30)) // per_grid
        group = battle.entity_group_for(entity)
        candidates = []
        seen = set()
        for dx in range(-radius, radius + 1):
            for dy in range(-radius, radius + 1):
                if not (dx or dy):
                    continue
                for target in battle_map.entities_at(px + dx, py + dy):
                    if target is entity or target is primary:
                        continue
                    if battle.entity_group_for(target) == group:
                        continue
                    if id(target) in seen:
                        continue
                    seen.add(id(target))
                    candidates.append((max(abs(dx), abs(dy)), target))
        candidates.sort(key=lambda item: item[0])
        return [target for _distance, target in candidates[:limit]]

    def resolve(self, entity, battle, spell_action, battle_map):
        primaries = (list(spell_action.target)
                     if isinstance(spell_action.target, (list, tuple))
                     else [spell_action.target])
        primary = primaries[0] if primaries else None

        base_level = int(self.properties.get('level', 6))
        at_level = int(getattr(spell_action, 'at_level', 0) or base_level)
        bolt_count = int(self.properties.get('bolts', 3)) + max(0, at_level - base_level)
        secondary = self._jump_targets(entity, battle, battle_map,
                                       primary, bolt_count)

        # Grid squares of the leaping bolts so the 2D/3D renderers can draw
        # source -> primary -> each bolt (see animation_extra).
        self.chain_bolts = []
        for target in secondary:
            position = battle_map.entity_or_object_pos(target)
            if position is not None:
                self.chain_bolts.append([int(position[0]), int(position[1])])

        targets = [t for t in [primary] + secondary if t is not None]
        spell = AreaSaveSpell(self.session, entity, self.name, self.properties)
        return spell.resolve_save_for_half(
            targets, ability='dexterity', dc=_spell_dc(entity, spell_action),
            damage_roll=DieRoll.roll(
                '10d8', battle=battle, entity=entity,
                description='dice_roll.spells.chain_lightning') if targets else None,
            attack_name='chain_lightning', damage_type='lightning', battle=battle)

    def animation_extra(self):
        """Renderer payload: jagged lightning arcs from the caster to the
        primary, then from the primary to each leaping bolt's square."""
        return {
            'special_effect': 'chain_lightning',
            'spell': 'chain_lightning',
            'bolts': list(getattr(self, 'chain_bolts', []) or []),
        }


class DisintegrateSpell(Spell):
    """A ray of decaying force. Against a Wall of Force (SRD): "A disintegrate
    spell destroys the wall instantly" — clicking a square the wall covers
    (``allow_effects`` targeting) ends the zone with no save and no damage."""

    def build_map(self, orig_action):
        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return action
        return {'param': [{'type': 'select_target', 'num': 1,
                           'range': self.properties.get('range', 60),
                           'target_types': ['enemies'],
                           # Square clicks are legal too: the wall itself has
                           # no token to click (same mechanism as Dispel Magic).
                           'allow_effects': True}],
                'next': set_target}

    def resolve(self, entity, battle, spell_action, battle_map):
        target = spell_action.target

        # --- magical-effect target: a Wall of Force is destroyed instantly --
        from natural20.utils.dispel import zone_for_target, zone_label
        zone = zone_for_target(target, battle, battle_map,
                               effect_id=getattr(spell_action, 'effect_id', None))
        if zone is not None and (getattr(spell_action, 'effect_id', None)
                                 or not hasattr(target, 'register_effect')):
            destroyable = getattr(zone, 'disintegrate_destroys', False)
            return [{
                'type': 'disintegrate_wall',
                'source': entity,
                'target': target,
                'effect': self,
                'spell': self.properties,
                'zone': zone,
                'wall_label': zone_label(zone),
                'destroyed': bool(destroyable),
            }]

        save = SaveCheck.make(target, 'dexterity', _spell_dc(entity, spell_action), battle, {'is_magical': True})
        if save.passed:
            return [{'source': entity, 'target': target, 'attack_name': 'disintegrate',
                     'damage_type': 'force', 'type': 'spell_miss', 'spell_save': save.roll,
                     'dc': _spell_dc(entity), 'spell': self.properties}]
        damage_roll = DieRoll.roll('10d6+40', battle=battle, entity=entity,
                                   description='dice_roll.spells.disintegrate')
        return [{'source': entity, 'target': target, 'attack_name': 'disintegrate',
                 'damage_type': 'force', 'damage_roll': damage_roll, 'damage': damage_roll,
                 'spell_save': save.roll, 'save_failed': True, 'dc': _spell_dc(entity),
                 'type': 'spell_damage', 'spell': self.properties}]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'disintegrate_wall':
            return None
        if session is None and battle is not None:
            session = battle.session
        zone = item.get('zone')
        if item.get('destroyed') and zone is not None:
            from natural20.utils.dispel import end_spell_zone
            end_spell_zone(zone)
        if session is not None:
            session.event_manager.received_event({
                'event': 'disintegrate_wall',
                'source': item.get('source'),
                'target': item.get('target'),
                'wall_label': item.get('wall_label'),
                'destroyed': item.get('destroyed'),
                'spell': item.get('spell'),
            })
        return item.get('zone')


class CounterspellSpell(UtilityWizardSpell):
    TARGET_TYPES = ['enemies']

    def _abjuration_check(self, entity, battle, dc):
        bonus = entity.int_mod()
        if entity.class_feature('improved_abjuration'):
            bonus += entity.proficiency_bonus()
        sign = '+' if bonus >= 0 else ''
        return DieRoll.roll(f"1d20{sign}{bonus}", battle=battle, entity=entity,
                            description=f"dice_roll.spells.{self.properties.get('id', self.name)}")

    @staticmethod
    def _target_spell_level(spell_action):
        level = (getattr(spell_action, 'opts', {}) or {}).get('target_spell_level')
        return 3 if level is None else int(level)

    def _resolve_2014(self, entity, battle, spell_action):
        """2014: auto-succeed at/above slot level; else INT check DC 10 + spell level."""
        target_spell_level = self._target_spell_level(spell_action)
        cast_level = int(getattr(spell_action, 'at_level', self.properties.get('level', 3)) or 3)
        dc = 10 + target_spell_level
        check = None
        success = cast_level >= target_spell_level
        if not success:
            check = self._abjuration_check(entity, battle, dc)
            success = check.result() >= dc
        return [{
            'type': 'abjuration_check',
            'source': entity,
            'target': spell_action.target,
            'spell': self.properties,
            'roll': check,
            'dc': dc,
            'success': success,
            'cast_level': cast_level,
            'target_spell_level': target_spell_level,
            'resolution': 'auto_at_or_above',
        }]

    def _resolve_2024_con_save(self, entity, battle, spell_action):
        """2024 / SRD 5.2: target caster makes a CON save vs your spell save DC."""
        target = spell_action.target
        target_spell_level = self._target_spell_level(spell_action)
        cast_level = int(getattr(spell_action, 'at_level', self.properties.get('level', 3)) or 3)
        try:
            dc = _spell_dc(entity, spell_action)
        except Exception:
            dc = entity.spell_save_dc('intelligence')
        save_roll = None
        success = False
        if target is not None and hasattr(target, 'save_throw'):
            save_roll = target.save_throw('constitution', battle=battle, opts={'is_magical': True, 'dc': dc})
            # Failed CON save → spell interrupted (counterspell succeeds)
            success = save_roll.result() < dc
        return [{
            'type': 'abjuration_check',
            'source': entity,
            'target': target,
            'spell': self.properties,
            'roll': save_roll,
            'dc': dc,
            'success': success,
            'cast_level': cast_level,
            'target_spell_level': target_spell_level,
            'resolution': 'caster_con_save',
            'save_type': 'constitution',
        }]

    def resolve(self, entity, battle, spell_action, battle_map):
        # Only Counterspell itself uses the 2024 CON-save path; subclasses
        # (Dispel Magic, etc.) keep the 2014 abjuration-check resolution.
        session = getattr(entity, 'session', None) or getattr(self, 'session', None)
        ruleset = getattr(session, 'ruleset', None) if session is not None else None
        is_counterspell = (
            type(self) is CounterspellSpell
            or (self.properties or {}).get('id') == 'counterspell'
        )
        if (
            is_counterspell
            and ruleset is not None
            and ruleset.counterspell_resolution() == 'caster_con_save'
        ):
            return self._resolve_2024_con_save(entity, battle, spell_action)
        return self._resolve_2014(entity, battle, spell_action)

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') not in ('abjuration_check', 'spell_countered'):
            return
        if battle and session is None:
            session = battle.session
        if session and item.get('type') == 'spell_countered':
            session.event_manager.received_event({
                'event': 'spell_countered',
                'source': item.get('source'),
                'target': item.get('target'),
                'spell_label': (item.get('spell') or {}).get('label')
                or (item.get('spell') or {}).get('name', 'a spell'),
            })
            return
        if session:
            if item.get('roll') is None and item.get('resolution') != 'caster_con_save':
                session.event_manager.received_event({
                    'event': 'counterspell',
                    'resolution': 'auto_at_or_above',
                    'success': item.get('success'),
                    'source': item.get('source'),
                    'target': item.get('target'),
                    'cast_level': item.get('cast_level'),
                    'target_spell_level': item.get('target_spell_level'),
                    'spell_label': (item.get('spell') or {}).get('label', 'Counterspell'),
                })
            elif item.get('resolution') == 'caster_con_save':
                session.event_manager.received_event({
                    'event': 'save_success' if not item.get('success') else 'save_fail',
                    'source': item.get('target'),
                    'save_type': item.get('save_type', 'constitution'),
                    'roll': item.get('roll'),
                    'dc': item.get('dc'),
                })
                session.event_manager.received_event({
                    'event': 'counterspell',
                    'resolution': 'caster_con_save',
                    'success': item.get('success'),
                    'source': item.get('source'),
                    'target': item.get('target'),
                    'dc': item.get('dc'),
                    'roll': item.get('roll'),
                })
            else:
                session.event_manager.received_event({
                    'event': 'counterspell',
                    'resolution': 'ability_check',
                    'roll': item.get('roll'),
                    'dc': item.get('dc'),
                    'success': item.get('success'),
                    'source': item.get('source'),
                    'target': item.get('target'),
                    'spell_label': (item.get('spell') or {}).get('label', 'Counterspell'),
                })


class DispelMagicSpell(CounterspellSpell):
    """Ends spells on one creature, object, or magical effect: those at or
    below the slot level end outright, higher ones need a spellcasting check
    vs DC 10 + spell level.

    The "magical effect" option covers persistent spell zones (Spike Growth,
    Web, ...): aim at any square the zone covers. When several zones overlap
    the clicked square the web UI shows an effect picker and re-posts with
    ``opts.effect_id``; the engine resolves it through
    ``natural20.utils.dispel.zone_for_target``."""

    TARGET_TYPES = ['enemies', 'allies', 'self']

    def build_map(self, orig_action):
        built = super().build_map(orig_action)
        # Tell the web /action route that coordinate clicks are legal here
        # (a spell zone has no token to click).
        for param in built.get('param') or []:
            if param.get('type') == 'select_target':
                param['allow_effects'] = True
        return built

    def _dispel_check(self, entity, battle, spell_action):
        from natural20.spell.hold_person_spell import HoldPersonSpell
        ability = HoldPersonSpell._caster_spell_ability(entity, spell_action)
        bonus = entity.ability_mod(ability) if ability else None
        if bonus is None:
            bonus = entity.int_mod()
        if entity.class_feature('improved_abjuration'):
            bonus += entity.proficiency_bonus()
        sign = '+' if bonus >= 0 else ''
        return DieRoll.roll(f"1d20{sign}{bonus}", battle=battle, entity=entity,
                            description=f"dice_roll.spells.{self.properties.get('id', self.name)}")

    def resolve(self, entity, battle, spell_action, battle_map):
        from natural20.utils.dispel import (
            creature_target, spell_level, spells_on,
            zone_for_target, zone_label, zone_spell_level,
        )
        cast_level = int(getattr(spell_action, 'at_level', None) or self.properties.get('level', 3))

        # --- magical-effect (spell zone) target ---------------------------
        effect_id = getattr(spell_action, 'effect_id', None)
        zone = zone_for_target(spell_action.target, battle, battle_map,
                               effect_id=effect_id)
        creature = creature_target(spell_action.target)
        if zone is not None and (effect_id or creature is None):
            level = zone_spell_level(zone, getattr(entity, 'session', None))
            check = None
            # SRD: a Wall of Force "can't be dispelled by dispel magic"
            # (zone flag ``undispellable``).
            ended = (level <= cast_level
                     and not getattr(zone, 'undispellable', False))
            if not ended and not getattr(zone, 'undispellable', False):
                check = self._dispel_check(entity, battle, spell_action)
                ended = check.result() >= 10 + level
            return [{
                'type': 'dispel_magic',
                'source': entity,
                'target': entity,
                'effect': self,
                'spell': self.properties,
                'cast_level': cast_level,
                'zone': zone,
                'outcomes': [{
                    'label': zone_label(zone), 'zone': zone, 'level': level,
                    'roll': check, 'dc': 10 + level, 'ended': ended,
                    'undispellable': bool(getattr(zone, 'undispellable', False)),
                }],
            }]

        # --- creature / object target --------------------------------------
        target = creature or entity
        outcomes = []
        for effect, caster in spells_on(target, battle):
            level = spell_level(effect)
            check = None
            ended = level <= cast_level
            if not ended:
                check = self._dispel_check(entity, battle, spell_action)
                ended = check.result() >= 10 + level
            outcomes.append({'effect': effect, 'caster': caster, 'level': level,
                             'roll': check, 'dc': 10 + level, 'ended': ended})
        return [{
            'type': 'dispel_magic',
            'source': entity,
            'target': target,
            'effect': self,
            'spell': self.properties,
            'cast_level': cast_level,
            'outcomes': outcomes,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'dispel_magic':
            return CounterspellSpell.apply(battle, item, session)
        if session is None:
            session = battle.session if battle else item['source'].session
        from natural20.utils.dispel import end_spell_on, end_spell_zone
        zone = item.get('zone')
        if zone is not None:
            # A single magical effect (persistent spell zone).
            outcome = (item.get('outcomes') or [{}])[0]
            session.event_manager.received_event({
                'event': 'dispel_magic',
                'source': item['source'],
                'zone_label': outcome.get('label') or 'a magical effect',
                'cast_level': item.get('cast_level'),
                'outcomes': [
                    {'label': o.get('label'), 'level': o.get('level', 0),
                     'ended': o.get('ended'), 'roll': o.get('roll'), 'dc': o.get('dc'),
                     'undispellable': o.get('undispellable')}
                    for o in item.get('outcomes') or []
                ],
            })
            if outcome.get('ended'):
                end_spell_zone(zone)
            return
        target = item['target']
        session.event_manager.received_event({
            'event': 'dispel_magic',
            'source': item['source'],
            'target': target,
            'cast_level': item.get('cast_level'),
            'outcomes': [
                {'label': o['effect'].label(), 'level': o['level'], 'ended': o['ended'],
                 'roll': o.get('roll'), 'dc': o.get('dc')}
                for o in item.get('outcomes') or []
            ],
        })
        for outcome in item.get('outcomes') or []:
            if outcome['ended']:
                end_spell_on(target, outcome['effect'], outcome.get('caster'))


class BigbysHandSpell(UtilityWizardSpell):
    TARGET_TYPES = ['point']


class OtilukesResilientSphereSpell(CounterspellSpell):
    TARGET_TYPES = ['enemies', 'allies', 'self']


class KnockSpell(UtilityWizardSpell):
    TARGET_TYPES = ['point']


class HideousLaughterSpell(UtilityWizardSpell):
    TARGET_TYPES = ['enemies']


class BlindnessDeafnessSpell(UtilityWizardSpell):
    TARGET_TYPES = ['enemies']


class ComprehendLanguagesSpell(UtilityWizardSpell):
    """Self-only; the ``comprehend_languages`` effect is read by
    ``language_comprehension.understands_language``."""

    def build_map(self, orig_action):
        action = orig_action.clone()
        action.target = self.source
        return action

    def resolve(self, entity, battle, spell_action, battle_map):
        return [{'type': 'wizard_spell_effect', 'source': entity, 'target': entity,
                 'effect': self, 'spell': self.properties}]


class GustOfWindSpell(AreaSaveSpell):
    BASE_DAMAGE = '0d6'
    PER_SLOT_DAMAGE = '0d6'
    BASE_LEVEL = 2
    SHAPE = 'line'
    SAVE = 'strength'


class MinorIllusionSpell(UtilityWizardSpell):
    TARGET_TYPES = ['point']
