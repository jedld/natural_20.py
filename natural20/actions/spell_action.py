from dataclasses import dataclass
import inspect
from natural20.utils.attack_util import damage_event
from natural20.action import Action
from natural20.utils.spell_loader import load_spell_class
from natural20.utils.string_utils import classify
from natural20.spell.spell import Spell
from enum import Enum
import pdb

class SpellActionConstants(Enum):
    SPELL_DAMAGE = "spell_damage"
    SPELL_MISS = "spell_miss"


PEACEFUL_SPELL_RESULT_TYPES = frozenset({
    'message_spell',
    'message_spell_failed',
})


def spell_action_provokes_hostility(action) -> bool:
    """False for utility/contact spells (e.g. Message) that must not start fights."""
    if getattr(action, 'action_type', None) != 'spell':
        return True
    spell_action = getattr(action, 'spell_action', None)
    if spell_action is not None:
        props = getattr(spell_action, 'properties', None) or {}
        if props.get('provokes_hostility') is False:
            return False
    for item in getattr(action, 'result', []) or []:
        if item.get('type') in PEACEFUL_SPELL_RESULT_TYPES:
            return False
    return True

@dataclass
class SpellAction(Action):
    spell_class: str
    level: int
    casting_time: str

    def __init__(self, session, source, action_type, spell=None):
        super().__init__(session, source, 'spell')
        self.spell_class = spell
        self.level = 0  # base spell level
        self.at_level = 0 # cast at level
        self.casting_time = "action"
        self.spell_action = None
        self.target = None
        self.spellcasting_class = None
        # When True, ``resolve`` skips the slot/resource consumption step.
        # Used by readied spells: the slot was already consumed at ready
        # time (per RAW: "you cast it as normal but hold its energy"), so
        # releasing the held spell as a reaction must not deduct it again.
        self.skip_consume_at_resolve = False
        # Resource pool paying for this cast instead of a spell slot
        # (class YAML ``free_casts``).
        self.free_cast_pool = None
        # Player opt to pay a spell slot and save the free (feature) use.
        self.use_slot = False
        # Multi-step build choices carried from ``build_map``'s ``next``
        # handlers to ``resolve`` (e.g. Eldritch Blast's Repelling Blast
        # push distance; None = the feature's default).
        self.push_choice_ft = None

    def __str__(self):
        name = "SpellAction: unknown"
        if self.spell_action:
            name = f"SpellAction: {self.spell_action.short_name()}"
            opt = (self.opts or {}).get('cast_option')
            if isinstance(opt, dict) and opt.get('label'):
                name += f" ({opt['label']})"
            if self.at_level != self.level:
                name += f" upcasted at level {self.at_level}"
            if self.target:
                name += f" to {self.target}"
        return name

    def __repr__(self):
        return self.__str__()
    
    def to_dict(self):
        hash = {
            'session': self.session,
            'source': self.source.entity_uid,
            'action_type': self.action_type,
            'spell_class': self.spell_class,
            'level': self.level,
            'at_level': self.at_level,
            'casting_time': self.casting_time,
            'spellcasting_class': self.spellcasting_class,
            'free_cast_pool': self.free_cast_pool,
            'use_slot': self.use_slot,
        }
        if self.target:
            hash['target'] = SpellAction._serialize_target(self.target)
        if hasattr(self, 'using'):
            hash['using'] = self.using
        return hash


    @staticmethod
    def _serialize_target(target):
        """Entities become entity_uids; points (``[x, y]``) and other scalars pass through."""
        if isinstance(target, (list, tuple)):
            return [SpellAction._serialize_target(t) for t in target]
        uid = getattr(target, 'entity_uid', None)
        return uid if uid is not None else target

    @staticmethod
    def from_dict(data):
        action = SpellAction(data['session'], data['source'], data['action_type'])
        action.level = data['level']
        action.spell_class = data['spell_class']
        action.at_level = data['at_level']
        action.casting_time = data['casting_time']
        action.target = data['target']
        action.spellcasting_class = data.get('spellcasting_class')
        action.free_cast_pool = data.get('free_cast_pool')
        action.use_slot = bool(data.get('use_slot', False))
        if data.get('using'):
            action.using = data['using']
        return action

    def short_name(self):
        if self.spell_action:
            return self.spell_action.short_name()
        return "spell"

    def animation_extra(self):
        """Delegate to the spell class's ``animation_extra`` hook (area
        spells ship their footprint + renderer key + lingering VFX)."""
        extra = getattr(self.spell_action, 'animation_extra', None)
        if callable(extra):
            try:
                extra = extra()
            except Exception:
                extra = None
            if isinstance(extra, dict):
                return extra
        return None

    @staticmethod
    def can(entity, battle, opt = None):
        if not entity.has_spells() and not entity.familiar():
            return False

        if entity.familiar() and not entity.owner.has_spells():
            return False

        if battle is None or not battle.ongoing():
            return True

        if entity.familiar() and not entity.has_reaction(battle):
            return False

        if opt is None:
            opt = {}

        requested_spell = opt.get("spell", None)
        if requested_spell:
            return SpellAction.can_cast(entity, battle, requested_spell)

        # Only surface the generic "spell" action if at least one spell is
        # currently castable.
        for spell_name in entity.available_spells(battle):
            if SpellAction.can_cast(entity, battle, spell_name):
                return True
        return False

    @staticmethod
    def can_cast(entity, battle, spell, at_level=None, as_scroll=False):
        if not spell:
            return True

        spell_details = entity.session.load_spell(spell)
        amt, resource = spell_details['casting_time'].split(":")
        if at_level is None:
            at_level = spell_details['level']

        slot_owner = entity.owner if entity.familiar() else entity

        # Barbarian - Rage (5e SRD): "If you are able to cast spells, you
        # can't cast them or concentrate on them while raging."
        if getattr(slot_owner, 'is_raging', None) and slot_owner.is_raging():
            return False

        from natural20.utils.action_restrictions import is_restricted
        if is_restricted(entity, 'spell'):
            return False

        # Cast only through the post-hit offer (natural20/spell/extensions/weapon_hit_spell.py).
        from natural20.spell.extensions.weapon_hit_spell import weapon_hit_timing
        if weapon_hit_timing(spell_details) == 'after_hit':
            return False

        if not as_scroll:
            if spell_details['level'] > 0:
                has_slot = False
                for class_key in slot_owner.spell_list_classes_for(spell_details):
                    if hasattr(slot_owner, 'next_spell_slot_level'):
                        if slot_owner.next_spell_slot_level(class_key, at_level) is not None:
                            has_slot = True
                            break
                    elif slot_owner.spell_slots_count(at_level, class_key) > 0:
                        has_slot = True
                        break

                if not has_slot and at_level == spell_details['level']:
                    from natural20.utils.class_mechanics import free_cast_pool_for
                    has_slot = free_cast_pool_for(slot_owner, spell_details.get('id') or spell) is not None

                if not has_slot:
                    return False

        from natural20.utils.spell_requirements import environment_issue, missing_materials
        if not as_scroll and missing_materials(slot_owner, spell_details):
            return False
        if environment_issue(entity, spell_details, battle):
            return False

        # Spells with YAML ``requires_known_destination: true`` (Teleport) are
        # not castable while the caster's destination database is empty.
        if spell_details.get('requires_known_destination'):
            from natural20.utils.teleport_destinations import list_destinations
            if not list_destinations(slot_owner):
                return False

        if not battle:
            return True

        # Casting times of a minute or longer cannot be completed during combat.
        if resource not in ("action", "bonus_action", "reaction") and battle.ongoing():
            return False

        from natural20.utils.spell_requirements import spells_this_turn_issue
        # Does this cast actually expend a spell slot? Cantrips and scrolls
        # never do; at the spell's own level a free/feature pool (Magic
        # Initiate at-will, Mystic Arcanum, ...) is used before slots by the
        # default builder, so the cast pays nothing (the `use_slot` opt-in
        # reverses that, but the static gate keeps the free-cast-first
        # assumption; Nov-23 report item 2).
        pays_slot = True
        if as_scroll or int(at_level or 0) == 0:
            pays_slot = False
        elif int(at_level) == int(spell_details['level']):
            from natural20.utils.class_mechanics import free_cast_pool_for
            if free_cast_pool_for(
                    slot_owner, spell_details.get('id') or spell) is not None:
                pays_slot = False
        if spells_this_turn_issue(entity.owner if entity.familiar() else entity,
                                  battle, at_level, resource,
                                  pays_slot=pays_slot):
            return False

        if resource == "action" and entity.total_actions(battle) == 0:
            return False

        if resource == "bonus_action" and entity.total_bonus_actions(battle) == 0:
            return False

        if resource == "reaction" and not entity.has_reaction(battle):
            return False

        # One reaction spell per turn (both editions; the reaction itself is
        # usually the limit, but the engine tracks the spell budget
        # separately so features that grant extra reactions do not also
        # multiply reaction spells). ``battle`` may be None out of combat.
        if resource == "reaction" and battle is not None \
                and not battle.can_cast_reaction_spell(entity):
            return False

        return True

    def validate(self, battle_map, target=None, battle=None):
        if target is None:
            target = self.target

        self.clear_validation_errors()
        validate = self.spell_action.validate
        params = inspect.signature(validate).parameters
        if 'battle' in params:
            validate(battle_map, target, battle=battle)
        else:
            validate(battle_map, target)
        self.errors = list(self.spell_action.errors)
        self.validation_issues = list(getattr(self.spell_action, 'validation_issues', []))
        self._validate_force_dome(battle_map, target)
        self._validate_charm_target(target)

    def _validate_charm_target(self, target):
        """Charmed creatures can't aim harmful spells at their charmer."""
        try:
            from natural20.utils.friendly_fire import is_harmful
            from natural20.utils.monster_traits import charmed_by_target_issue
            from natural20.utils.target_validation import add_validation_issue
        except Exception:
            return
        if not is_harmful(self):
            return
        members = target if isinstance(target, (list, tuple, set)) else [target]
        for tgt in members:
            issue = charmed_by_target_issue(self.source, tgt)
            if not issue:
                continue
            add_validation_issue(self.spell_action, issue)
            add_validation_issue(self, issue)
            self.errors = list(dict.fromkeys(
                list(self.errors) + list(getattr(self.spell_action, 'errors', []) or [])
            ))
            self.validation_issues = list(getattr(self.spell_action, 'validation_issues', []))
            return

    def _validate_force_dome(self, battle_map, target):
        if battle_map is None or self.source not in battle_map.entities:
            return
        try:
            from natural20.spell.objects.tiny_hut import force_dome_blocks_spell
            from natural20.utils.target_validation import add_validation_issue
        except Exception:
            return

        caster_pos = tuple(battle_map.entities[self.source])
        targets = target if isinstance(target, list) else [target]
        for tgt in targets:
            if tgt is None:
                continue
            if isinstance(tgt, (tuple, list)) and len(tgt) == 2:
                tgt_pos = tuple(tgt)
            elif tgt in battle_map.entities:
                tgt_pos = tuple(battle_map.entities[tgt])
            else:
                continue
            if force_dome_blocks_spell(battle_map, caster_pos, tgt_pos):
                add_validation_issue(self.spell_action, 'spell.tiny_hut.blocks_spell_line')
                self.validation_issues = list(getattr(self.spell_action, 'validation_issues', []))
                return
            # SRD Wall of Force: nothing can physically pass through the
            # wall, so spells can't be aimed across it either.
            try:
                from natural20.spell.objects.wall_of_force import force_wall_blocks_line
            except Exception:
                force_wall_blocks_line = None
            if force_wall_blocks_line and force_wall_blocks_line(battle_map, caster_pos, tgt_pos):
                add_validation_issue(self.spell_action, 'spell.force_wall.blocks_spell_line')
                self.validation_issues = list(getattr(self.spell_action, 'validation_issues', []))
                return

    @staticmethod
    def build(session, source):
        action = SpellAction(session, source, "spell")
        return action.build_map()

    def build_map(self):
        def select_spell(spell_choice):
            action = self.clone()
            spell_slug, at_level = spell_choice
            spell = self.session.load_spell(spell_slug)
            if not spell:
                raise Exception(f"spell not found {spell_slug}")
            action.spell = spell
            action.level = spell.get("level", 0)
            # Some call sites pass 0 to mean "cast at base level".
            action.at_level = at_level if at_level else action.level
            spell_class_name = spell.get("spell_class")
            if spell_class_name:
                spell_class_key = spell_class_name.replace("Natural20::", "")
                if not spell_class_key.endswith("Spell"):
                    spell_class_key = spell_class_key + "Spell"
            else:
                spell_class_key = classify(spell_slug) + "Spell"
            spell_class = load_spell_class(spell_class_key)
            action.spell_class = spell_class
            action.spell_action = spell_class(self.session, self.source, spell_class_key, spell)
            action.spell_action.action = action
            slot_owner = action.source.owner if action.source.familiar() else action.source
            # A cast at the spell's own level uses a free cast (Steps of the Fey,
            # Mystic Arcanum, ...) before a slot, which for Pact Magic would
            # otherwise be bumped to the pact slot level. The player can opt to
            # save the free use and pay with a slot instead: set the
            # `use_slot` attribute on the SpellAction before building it (the
            # web layer passes it through once wired). The AI keeps the
            # free-cast-first default (issue #6 item 62).
            prefer_slot = bool(getattr(self, 'use_slot', False))
            if not prefer_slot and action.at_level == action.level and action.level > 0:
                from natural20.utils.class_mechanics import free_cast_pool_for
                action.free_cast_pool = free_cast_pool_for(slot_owner, spell_slug)
            if (not action.free_cast_pool and action.at_level > 0
                    and hasattr(slot_owner, 'next_spell_slot_level')):
                for class_key in slot_owner.spell_list_classes_for(spell):
                    slot_level = slot_owner.next_spell_slot_level(class_key, action.at_level)
                    if slot_level is not None:
                        action.at_level = slot_level
                        action.spellcasting_class = class_key
                        break
            return action.spell_action.build_map(action)

        return {
                "action": self,
                "param": [
                    {
                         "type": "select_spell"
                    }
                ],
                "next": select_spell
        }

    def clone(self):
        spell_action = SpellAction(self.session, self.source, self.action_type, self.spell_class)
        spell_action.level = self.level
        spell_action.at_level = self.at_level
        spell_action.target = self.target
        spell_action.spellcasting_class = self.spellcasting_class
        spell_action.free_cast_pool = getattr(self, 'free_cast_pool', None)
        spell_action.use_slot = getattr(self, 'use_slot', False)
        spell_action.skip_consume_at_resolve = getattr(self, 'skip_consume_at_resolve', False)
        spell_action.spell_rider = getattr(self, 'spell_rider', None)
        spell_action.summon_variant = getattr(self, 'summon_variant', None)
        spell_action.push_choice_ft = getattr(self, 'push_choice_ft', None)
        if hasattr(self, 'using'):
            spell_action.using = self.using
        if self.spell_action:
            spell_action.spell_action = self.spell_action.clone()
            spell_action.spell_action.action = spell_action
        return spell_action

    def resolve(self, session, map=None, opts=None):
        if opts is None:
            opts = {}
        battle = opts.get("battle", None)

        counter_events = []
        if battle is not None and not getattr(self, 'skip_consume_at_resolve', False):
            from natural20.utils.counterspell import run_counterspell_window
            countered, counter_events = run_counterspell_window(battle, self)
            if countered:
                self.result = counter_events
                # 2024: a countered spell's slot is not expended (action still is).
                keep_slot = self._counterspell_state.get('resolution') == 'caster_con_save'
                self.spell_action.consume(battle, as_scroll=keep_slot)
                return self

        if battle is not None:
            from natural20.utils.targeting_ward import filter_spell_targets
            lost, ward_items = filter_spell_targets(self, battle)
            counter_events = counter_events + ward_items
            if lost:
                self.result = counter_events
                if not getattr(self, 'skip_consume_at_resolve', False):
                    self.spell_action.consume(battle)
                return self

        prior_concentration = getattr(self.source, 'concentration', None)
        spell_result = list(self.spell_action.resolve(self.source, battle, self, map) or [])
        from natural20.utils.class_mechanics import apply_spell_roll_bonuses
        apply_spell_roll_bonuses(self.source, self.spell_action.properties, spell_result, battle)
        self._tag_mirror_image_misses(spell_result)
        self.result = counter_events + self._concentration_replaced_items(prior_concentration, spell_result) \
            + spell_result

        for r in self.result:
            if r.get('attack_roll',None) is not None:
                self.source.break_stealth()

        if (
            'verbal' in self.spell_action.properties.get('components', [])
            and spell_action_provokes_hostility(self)
        ):
            self.source.break_stealth()

        if not getattr(self, 'skip_consume_at_resolve', False):
            failed_only = (
                self.result
                and all(
                    r.get('type') in ('tiny_hut_failed', 'message_spell_failed')
                    for r in self.result
                )
            )
            if not failed_only:
                self.spell_action.consume(battle)

        self.source.resolve_trigger('spell_cast', {
            'spell': self.spell_action,
            'action': self,
            'battle': battle,
        })

        return self

    def _tag_mirror_image_misses(self, spell_result):
        """Mark spell attack misses caused by Mirror Image so the log names the duplicate."""
        if not getattr(self, 'mirror_image_checks', None):
            return
        from natural20.utils.spell_attack_util import mirror_image_outcome_for
        from natural20.spell.mirror_image_spell import MirrorImageSpell
        for item in spell_result:
            if item.get('type') != 'spell_miss' or item.get('attack_roll') is None:
                continue
            outcome = mirror_image_outcome_for(self, item['attack_roll'], item.get('target'))
            if outcome is not None:
                item['mirror_image'] = MirrorImageSpell.summary(outcome)

    def _concentration_replaced_items(self, prior, spell_result):
        """Casting a concentration spell ends the caster's current concentration
        even when every target saves (PHB "Concentration")."""
        if prior is None or not self.spell_action.properties.get('concentration'):
            return []
        if spell_result and all(
            r.get('type') in ('tiny_hut_failed', 'message_spell_failed') for r in spell_result
        ):
            return []
        return [{
            'type': 'concentration_replaced',
            'source': self.source,
            'effect': prior,
            'spell': self.spell_action,
        }]

    def compute_advantage_info(self, battle, opts=None):
        if self.spell_action is None:
            return None

        return self.spell_action.compute_advantage_info(battle, opts)

    def compute_hit_probability(self, battle, opts = None):
        if self.spell_action is None:
            return 0

        return self.spell_action.compute_hit_probability(battle, opts)

    def avg_damage(self, battle, opts=None):
        if self.spell_action is None:
            return 0

        return self.spell_action.avg_damage(battle, opts)

    def _all_spell_descendants():
        for klass in Spell.__subclasses__():
            if klass.__subclasses__():
                yield from klass.__subclasses__()
            else:
                yield klass

    @staticmethod
    def apply(battle, item, session=None):
        # Guard against double processing when other action types proxy to SpellAction.apply
        if item.get('_spell_action_applied'):
            return item.get('_spell_action_result')

        if battle and session is None:
            session = battle.session

        spell_apply_result = None
        effect = item.get('effect')
        if isinstance(effect, Spell):
            spell_apply_result = type(effect).apply(battle, item, session)
        else:
            for klass in SpellAction._all_spell_descendants():
                result = klass.apply(battle, item, session)
                if result is not None:
                    spell_apply_result = result

        item['_spell_action_applied'] = True
        item['_spell_action_result'] = spell_apply_result

        if item['type'] == 'concentration_replaced':
            caster = item['source']
            if getattr(caster, 'concentration', None) is item.get('effect'):
                caster.dismiss_effect(item['effect'])
        elif item['type'] == 'spell_damage':
            if item['target'].passive():
                item['target'].is_passive = False
            # Multi-attack spells (Scorching Ray) may already have landed a
            # ray at resolve time so the next ray sees the updated state
            # (issue #28); those items carry ``_damage_applied`` and must
            # not be damaged twice here.
            if not item.get('_damage_applied'):
                try:
                    from natural20.sidekick import extra_spell_damage_bonus
                    bonus = extra_spell_damage_bonus(item.get('source'), item.get('spell'))
                    if bonus:
                        dmg = item.get('damage')
                        if dmg is not None and hasattr(dmg, '__add__'):
                            from natural20.die_roll import DieRoll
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
                damage_event(item, battle)
                item['_damage_applied'] = True
        elif item['type'] == 'dismiss_effect':
            item['source'].dismiss_effect(item['effect'])
            session.event_manager.received_event({
                'event': 'dismiss_effect',
                'source': item['source'],
                'target': item.get('target'),
                'effect': item['effect']
            })
        elif item['type'] == 'spell_miss' and item.get('mirror_image'):
            if item['target'].passive():
                item['target'].is_passive = False
            from natural20.spell.mirror_image_spell import MirrorImageSpell
            MirrorImageSpell.emit_duplicate_event(battle, item, session)
        elif item['type'] == 'spell_miss':
            if item['target'].passive():
                item['target'].is_passive = False
            session.event_manager.received_event({
                'attack_roll': item.get('attack_roll', None),
                'attack_name': item['attack_name'],
                'advantage_mod': item.get('advantage_mod', None),
                'as_reaction': bool(item.get('as_reaction', False)),
                'adv_info': item.get('adv_info', None),
                'source': item['source'],
                'target': item['target'],
                'thrown': item.get('thrown', False),
                'spell_save': item.get('spell_save', None),
                'dc': item.get('dc', None),
                'message': item.get('message'),
                'spell_target': item.get('spell_target'),
                'event': 'miss'
            })

        return spell_apply_result

