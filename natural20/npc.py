import uuid
import os
import random
import re
from natural20.yaml_loader import load_campaign_resource_path, load_yaml
from natural20.die_roll import DieRoll
from natural20.entity import Entity
from natural20.actions.dodge_action import DodgeAction
from natural20.actions.move_action import MoveAction
from natural20.actions.dash import DashAction, DashBonusAction
from natural20.actions.disengage_action import DisengageAction, DisengageBonusAction
from natural20.actions.stand_action import StandAction
from natural20.actions.mount_action import MountAction, DismountAction, MountCommandAction
from natural20.actions.attack_action import AttackAction
from natural20.actions.hide_action import HideAction, HideBonusAction
from natural20.actions.help_action import HelpAction, HelpBonusAction
from natural20.actions.second_wind_action import SecondWindAction
from natural20.actions.grapple_action import GrappleAction, DropGrappleAction
from natural20.actions.summon_creatures_action import SummonCreaturesAction, DismissSummonsAction
from natural20.actions.npc_area_action import NpcAreaAction
from natural20.actions.post_attack_teleport_action import PostAttackTeleportAction
from natural20.actions.escape_grapple_action import EscapeGrappleAction
from natural20.actions.extinguish_flames_action import ExtinguishFlamesAction
from natural20.actions.break_free_action import BreakFreeAction
from natural20.actions.maze_escape_action import MazeEscapeAction
from natural20.actions.attack_surge_action import AttackSurgeAction
from natural20.actions.use_item_action import UseItemAction
from natural20.actions.interact_action import InteractAction
from natural20.actions.ground_interact_action import GroundInteractAction
from natural20.actions.multiattack_action import MultiattackAction
from natural20.actions.first_aid_action import FirstAidAction
from natural20.actions.look_action import LookAction
from natural20.actions.spell_action import SpellAction
from natural20.actions.witch_bolt_sustain_action import WitchBoltSustainAction
from natural20.actions.call_lightning_bolt_action import CallLightningBoltAction
from natural20.actions.aura_of_vitality_heal_action import AuraOfVitalityHealAction
from natural20.actions.flaming_sphere_action import FlamingSphereAction
from natural20.actions.dancing_weapon_action import DancingWeaponAction
from natural20.actions.speak_action import SpeakAction
from natural20.utils.action_builder import autobuild
from natural20.actions.shove_action import ShoveAction, PushAction
from natural20.actions.pickpocket_action import PickpocketAction
from natural20.utils.multiattack import Multiattack
from natural20.utils.npc_random_name_generator import generate_goblinoid_name, generate_ogre_name
from natural20.concern.lootable import Lootable
from natural20.concern.inventory import Inventory
from natural20.concern.event_loader import EventLoader
from natural20.entity_class.mimic import Mimic, _ensure_mimic_properties
import pdb


import copy


_SPAWN_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def is_spawn_uuid(value) -> bool:
    """True when ``value`` looks like a spawn-time UUID rather than an authored id."""
    if value is None:
        return True
    text = str(value).strip()
    return not text or bool(_SPAWN_UUID_RE.fullmatch(text))


def authored_unique_entity_uid(properties, extra=None):
    """Return a stable unique ``entity_uid`` from an NPC sheet, or ``None``.

    Unique NPCs are those with an authored ``entity_uid`` (not a spawn-time UUID)
    or ``unique: true`` plus a non-UUID ``entity_uid`` / ``uid``. Catalog ``uid``
    alone does not make a sheet unique — generic monsters may have a catalog id.
    """
    props = dict(properties or {})
    if extra:
        props.update(extra)
    if props.get("unique") is False:
        return None
    uid = props.get("entity_uid")
    if uid and not is_spawn_uuid(uid):
        return str(uid)
    if props.get("unique") is True:
        fallback = props.get("uid")
        if fallback and not is_spawn_uuid(fallback):
            return str(fallback)
    return None


def is_unique_npc_properties(properties, extra=None) -> bool:
    """True when an NPC YAML sheet describes a unique (named) creature."""
    props = dict(properties or {})
    if extra:
        props.update(extra)
    if props.get("unique") is True:
        return True
    if props.get("unique") is False:
        return False
    return authored_unique_entity_uid(props) is not None


def _normalize_damage_traits(value):
    """Normalize damage trait input to a lowercase list of strings."""
    if value is None:
        return []
    if isinstance(value, str):
        # Allow shorthand like "fire, cold" on custom sheets.
        items = [part.strip() for part in value.split(',')]
    elif isinstance(value, (list, tuple, set)):
        items = list(value)
    else:
        return []

    normalized = []
    for item in items:
        if item is None:
            continue
        cleaned = str(item).strip().lower()
        if cleaned and cleaned not in normalized:
            normalized.append(cleaned)
    return normalized

class Npc(Entity, Multiattack, Lootable, Inventory, EventLoader, Mimic):
    ACTION_LIST = [
        AttackAction, DashAction, DashBonusAction, DisengageAction,
        DisengageBonusAction, HideAction, HideBonusAction,
        DodgeAction, LookAction, MoveAction,
        StandAction, MountAction, DismountAction, MountCommandAction, ShoveAction, HelpAction, HelpBonusAction, UseItemAction, GroundInteractAction,
        SpellAction, InteractAction, SpeakAction, WitchBoltSustainAction, CallLightningBoltAction, AuraOfVitalityHealAction,
        PickpocketAction, SecondWindAction, ExtinguishFlamesAction, BreakFreeAction,
        MazeEscapeAction,
    ]

    def __init__(self, session, type, opt=None):
        super().__init__(type, "npc", {}, event_manager=getattr(session, 'event_manager', None))
        if opt is None:
            opt = {}
        self.properties = copy.deepcopy(
            load_campaign_resource_path(session.root_path, f"npcs/{type}.yml")
        )

        self.properties.update(opt.get("overrides", {}))

        # Ensure mimic-specific properties are set before initialization.
        self.properties = _ensure_mimic_properties(self.properties)

        self.ability_scores = self.properties.get("ability") or self.properties.get("ability_scores") or {}
        self.color = self.properties.get("color", "#64748b")
        self.session = session
        self.npc_type = type
        self.group = opt.get("group", "b")
        self.inventory = {}
        self.battle_music = self.properties.get("battle_music", None)

        default_inventory = self.properties.get("default_inventory", [])
        for inventory in default_inventory:
            self.inventory[inventory["type"]] =  { "qty": inventory["qty"] }

        for inventory in self.properties.get("inventory", []):
            self.inventory[inventory["type"]] = { "qty": inventory["qty"]}

        self._ensure_container_flags(self.session)

        self.npc_actions = self.properties.get("actions", [])
        self.legendary_actions = self.properties.get("legendary_actions", [])
        self.battle_defaults = self.properties.get("battle_defaults", None)
        self.hidden_stealth = self.properties.get("hidden_stealth", None)
        self.opt = opt
        self.resistances = _normalize_damage_traits(
            self.properties.get("resistances", self.properties.get("damage_resistances", []))
        )
        self.linked_hp = self.properties.get("linked_hp", None)
        self.statuses = []
        _conversation_buffer = self.properties.get("conversation_buffer", [])
        for _conversion in _conversation_buffer:
            self.conversation_buffer.append({ 'source': self, 'message': _conversion['message'], 'language': _conversion.get('language', 'common'), 'target': _conversion.get('target','all') })
        self.is_passive = self.properties.get("passive", False)
        self.is_concealed = self.properties.get("concealed", False)
        self.dialogue = self.properties.get("dialogue", [])
        self.condition_immunities = self.properties.get("condition_immunities", [])
        self.damage_vulnerabilities = _normalize_damage_traits(
            self.properties.get("damage_vulnerabilities", self.properties.get("vulnerabilities", []))
        )
        self.damage_immunities = _normalize_damage_traits(
            self.properties.get("damage_immunities", self.properties.get("immunities", []))
        )
        self.dialog = self.properties.get("dialog", False)

        if self.properties.get("speed_fly"):
            self.flying = True

        for stat in self.properties.get("statuses", []):
            self.statuses.append(stat)

        # if self.properties.get('conversation_handler'):
        #     self.conversation_controller = self.session.conversation_controller(self, self.properties.get('conversation_handler'), self.properties.get('conversation_prompt'))
        # else:
        #     self.conversation_controller = None

        auto_name = ""
        if 'goblinoid' in self.properties.get('race',[]):
            auto_name = generate_goblinoid_name()
        elif type == "ogre":
            auto_name = generate_ogre_name()
        else:
            auto_name = type.replace("_", " ").title()

        self.name = auto_name if opt.get("name") == "_auto_" else opt.get("name", auto_name)

        self.entity_uid = self.properties.get('entity_uid', opt.get('entity_uid', str(uuid.uuid4())))
        self._ensure_max_spell_slots_snapshot()
        self.setup_attributes()
        from natural20.utils.innate_spellcasting import ensure_innate_pools
        ensure_innate_pools(self)

        from natural20.utils.giant_ancestry import initialize_racial_traits
        initialize_racial_traits(self)

        if self.properties.get('buttons'):
            for button in self.properties['buttons']:
                self.buttons[button['action']] = button

        self.events = self.register_event_handlers(session, map, self.properties)

    def is_unique(self) -> bool:
        return is_unique_npc_properties(self.properties)

    @staticmethod
    def load(session, path, override=None):
        if override is None:
            override = {}

        if not path.endswith(".yml"):
            path = f"{path}.yml"

        properties = load_campaign_resource_path(session.root_path, path)

        properties.update(override)

        return Npc(session, properties["kind"].lower(), properties)
    
    def conversable(self):
        languages_known = self.properties.get('languages') or []
        if len(languages_known) > 0:
            return True
        return False
    
    def link_hp(self, entity):
        self.linked_hp = entity

    def class_and_level(self):
        return [(self.npc_type, None)]
    
    def spell_slots_count(self, level, character_class=None):
        if self.familiar():
            return self.owner.spell_slots_count(level, character_class)
        slots = self.properties.get('spell_slots') or {}
        key = str(level)
        return int(slots.get(key, slots.get(level, 0)))

    def consume_spell_slot(self, level, character_class=None, qty=1):
        if self.familiar():
            return self.owner.consume_spell_slot(level, character_class=character_class, qty=qty)
        slots = self.properties.setdefault('spell_slots', {})
        key = str(level)
        current = int(slots.get(key, slots.get(level, 0)))
        if current < qty:
            return False
        slots[key] = current - qty
        return True
        
    def hp(self):
        if self.linked_hp:
            return self.linked_hp.hp()
        else:
            return super().hp()

    def max_hp(self):
        if self.linked_hp:
            return self.linked_hp.max_hp()
        else:
            from natural20.utils.monster_traits import max_hp_reduction
            return max(0, self._max_hp - max_hp_reduction(self))
        
    def set_hp(self, hp, override_max=False):
        if self.linked_hp:
            self.linked_hp.set_hp(hp, override_max)
        else:
            super().set_hp(hp, override_max)

    def temp_hp(self):
        if self.linked_hp:
            return self.linked_hp.temp_hp()
        else:
            return super().temp_hp()
        
    def take_damage(self, dmg: int, battle=None, damage_type='piercing', \
                    session=None, item=None,
                    critical=False, roll_info=None, sneak_attack=None):
        # Trigger mimic attack when damaged while camouflaged.
        if self.properties.get("mimic_door") and not self.camouflage_revealed:
            self.on_mimic_takes_damage(dmg, battle)
        if self.linked_hp:
            self.linked_hp.take_damage(dmg, battle, damage_type, session, item, critical, roll_info, sneak_attack)
        else:
            super().take_damage(dmg, battle, damage_type, session, item, critical, roll_info, sneak_attack)

    def heal(self, amt):
        if self.linked_hp:
            self.linked_hp.heal(amt)
        else:
            super().heal(amt)

    def make_unconscious(self):
        if self.linked_hp:
            self.linked_hp.make_unconscious()
            self.make_unconscious()
        else:
            super().make_unconscious()

    def make_dead(self, battle=None, cause=None):
        if self.linked_hp:
            self.linked_hp.make_dead(battle=battle, cause=cause)
            super().make_dead(battle=battle, cause=cause)
        else:
            super().make_dead(battle=battle, cause=cause)

    def max_spell_slots(self, level, character_class=None):
        if self.familiar():
            return self.owner.max_spell_slots(level, character_class)
        slots = self.properties.get('max_spell_slots') or {}
        key = str(level)
        return int(slots.get(key, slots.get(level, 0)))

    def _ensure_max_spell_slots_snapshot(self):
        """Preserve original slot totals so UI/AI can show current/max after casting."""
        if self.properties.get('max_spell_slots'):
            return
        current = self.properties.get('spell_slots')
        if current:
            self.properties['max_spell_slots'] = copy.deepcopy(current)

    def spell_attack_modifier(self, class_type='wizard'):
        ability_by_class = {
            'wizard': 'intelligence',
            'sorcerer': 'charisma',
            'warlock': 'charisma',
            'cleric': 'wisdom',
            'druid': 'wisdom',
            'bard': 'charisma',
            'ranger': 'wisdom',
            'paladin': 'charisma',
            'fighter': 'intelligence',
        }
        ability = ability_by_class.get(class_type.lower(), 'intelligence')
        return self.proficiency_bonus() + self.ability_mod(ability)

    def cleric_spell_casting_modifier(self):
        """Wisdom modifier for NPC heals (Cure Wounds, Healing Word)."""
        ability = (
            self.properties.get('spell_ability')
            or self.properties.get('spellcasting_ability')
            or 'wisdom'
        )
        if str(ability).lower() in ('wis', 'wisdom'):
            return self.wis_mod()
        return self.ability_mod(ability) or 0

    def level(self):
        sk = (self.properties or {}).get('sidekick_level')
        if sk is not None:
            try:
                return int(sk)
            except (TypeError, ValueError):
                pass
        return self.properties.get("cr", 1)

    def cantrip_level(self):
        """Level used for cantrip damage scaling: a monster's spellcaster
        level (``spellcaster_level`` / ``caster_level`` in YAML), not its CR."""
        props = self.properties or {}
        for key in ('spellcaster_level', 'caster_level'):
            raw = props.get(key)
            if raw in (None, ''):
                continue
            try:
                return int(raw)
            except (TypeError, ValueError):
                continue
        return self.level()


    def c_class(self):
        return self.properties.get("kind")

    def kind(self):
        return self.properties["kind"]

    def size(self):
        if self.has_effect('size_override'):
            return self.eval_effect('size_override')
        return self.properties["size"]

    def token(self):
        return self.properties["token"]

    def name(self):
        return self._name

    def set_name(self, value):
        self._name = value

    def npc(self):
        return True

    def armor_class(self):
        current_ac = self.properties["default_ac"]
        # Mage Armor and similar AC-recompute effects (ac_override) also
        # apply to NPCs; the handler receives the creature's base AC and
        # answers with the better computation.
        if self.has_effect('ac_override'):
            current_ac = self.eval_effect('ac_override', {"armor_class": current_ac})
        if self.has_effect('ac_bonus'):
            current_ac += self.eval_effect('ac_bonus', {'stacked': True}) or 0
        if self.class_feature('improved_defense'):
            current_ac += 1
        return current_ac

    def set_dialogue(self, dialogue, addressed_to=None):
        self.dialogue.append([addressed_to, dialogue])

    def available_actions(self, session, battle, opportunity_attack=False, legendary_actions=False, map=None, auto_target=True, **opts):
        if opts is None:
            opts = {}

        interact_only = opts.get('interact_only', False)
        except_interact = opts.get('except_interact', False)

        if self.unconscious():
            return ["end"]

        actions = []

        if legendary_actions:
            actions.extend([s for s in self.generate_npc_attack_actions(battle, legendary_actions=True, auto_target=auto_target)])
            return actions

        if battle and not opportunity_attack:
            from natural20.utils.mounted_combat import controlled_rider
            rider = controlled_rider(self, battle)
            if rider is not None:
                if battle.current_turn() is not rider or interact_only:
                    return []
                if MoveAction.can(self, battle):
                    if auto_target:
                        actions.extend(autobuild(session, MoveAction, self, battle, map=map))
                    else:
                        actions.append(MoveAction(session, self, 'move'))
                for action_class, action_type in ((DashAction, 'dash'),
                                                  (DisengageAction, 'disengage'),
                                                  (DodgeAction, 'dodge')):
                    if action_class.can(self, battle):
                        actions.append(action_class(session, self, action_type))
                return actions

        if battle and getattr(battle, 'legendary_phase', None) == self.entity_uid and not opportunity_attack:
            if interact_only:
                return []
            from natural20.utils.legendary_actions import legendary_action_cost, mark_legendary_move
            actions.extend(self.generate_npc_attack_actions(battle, legendary_actions=True, auto_target=auto_target))
            move_options = self.legendary_move_options(battle)
            if move_options:
                move = mark_legendary_move(MoveAction(session, self, "move"), min(move_options, key=legendary_action_cost))
                actions.append(move)
            return actions

        if battle and battle.current_turn() != self and not opportunity_attack and not legendary_actions:
            if not self.familiar():
                return []
            elif battle and battle.current_turn() == self.owner:
                actions.append(SpellAction(session, self, "spell"))
                return actions

        elif opportunity_attack and not self.familiar():
            actions = [s for s in self.generate_npc_attack_actions(battle, opportunity_attack=True, auto_target=auto_target) if s.action_type == "attack" and s.npc_action["type"] == "melee_attack"]
        else:
            if not interact_only and not self.familiar():
                actions.extend(self.generate_npc_attack_actions(battle, auto_target=auto_target))
            for action_class in self.ACTION_LIST:
                if interact_only and action_class != InteractAction:
                    continue
                if except_interact and action_class == InteractAction:
                    continue

                if action_class.can(self, battle):
                    if action_class == MoveAction:
                        if auto_target:
                            actions = actions + autobuild(session, MoveAction, self, battle, map=map)
                        else:
                            actions.append(MoveAction(session, self, "move"))
                    elif action_class == DodgeAction:
                        actions.append(DodgeAction(session, self, "dodge"))
                    elif action_class == DisengageAction:
                        actions.append(DisengageAction(session, self, "disengage"))
                    elif action_class == StandAction:
                        actions.append(StandAction(session, self, "stand"))
                    elif action_class in (MountAction, DismountAction, MountCommandAction):
                        if not auto_target:
                            actions.append(action_class(session, self))
                    elif action_class == HelpAction:
                        actions.append(HelpAction(session, self, "help"))
                    elif action_class == HelpBonusAction:
                        actions.append(HelpBonusAction(session, self, "help_bonus"))
                    elif action_class == HideAction:
                        actions.append(HideAction(session, self, "hide"))
                    elif action_class == DisengageBonusAction:
                        actions.append(DisengageBonusAction(session, self, "disengage_bonus"))
                    elif action_class == DashAction:
                        actions.append(DashAction(session, self, "dash"))
                    elif action_class == DashBonusAction:
                        actions.append(DashBonusAction(session, self, "dash_bonus"))
                    elif action_class == HideBonusAction:
                        actions.append(HideBonusAction(session, self, "hide_bonus"))
                    elif action_class == ShoveAction:
                        if not self.familiar():
                            actions.append(ShoveAction(session, self, "shove"))
                            actions.append(PushAction(session, self, "push"))
                    elif action_class == LookAction:
                        actions.append(LookAction(session, self, "look"))
                    elif action_class == SpeakAction:
                        actions.append(SpeakAction(session, self, "speak"))
                    elif action_class == WitchBoltSustainAction:
                        actions.append(WitchBoltSustainAction(session, self, 'witch_bolt_sustain'))
                    elif action_class == CallLightningBoltAction:
                        if auto_target:
                            actions.extend(autobuild(session, CallLightningBoltAction, self, battle, map=map))
                        else:
                            actions.append(CallLightningBoltAction(session, self, 'call_lightning_bolt'))
                    elif action_class == AuraOfVitalityHealAction:
                        if auto_target:
                            actions.extend(autobuild(session, AuraOfVitalityHealAction, self, battle, map=map))
                        else:
                            actions.append(AuraOfVitalityHealAction(session, self, 'aura_of_vitality_heal'))
                    elif action_class == PickpocketAction:
                        actions.append(PickpocketAction(session, self, 'pickpocket'))
                    elif action_class == SpellAction:
                        if auto_target:
                            built_spells = autobuild(session, SpellAction, self, battle, map=map)
                            if built_spells:
                                actions.extend(built_spells)
                            else:
                                actions.append(SpellAction(session, self, 'spell'))
                        else:
                            actions.append(SpellAction(session, self, 'spell'))
                    elif action_class == SecondWindAction:
                        actions.append(SecondWindAction(session, self, 'second_wind'))
                    elif action_class == ExtinguishFlamesAction:
                        if auto_target:
                            actions.extend(ExtinguishFlamesAction.options_for(session, self, battle))
                        else:
                            actions.append(ExtinguishFlamesAction(session, self))
                    elif action_class == BreakFreeAction:
                        actions.extend(BreakFreeAction.options_for(session, self, battle))
                    elif action_class == MazeEscapeAction:
                        actions.extend(MazeEscapeAction.options_for(session, self, battle))
                    elif action_class == InteractAction:
                        if map:
                            for objects in map.objects_near(self, battle):
                                for interaction, details in objects.available_interactions(self, battle, admin=self.is_admin).items():
                                    action = InteractAction(session, self, 'interact', { "target": objects,
                                                                                                "object_action": interaction })
                                    if details.get('disabled'):
                                        action.disabled = True
                                        action.disabled_reason = self.t(details['disabled_text'])
                                    else:
                                        actions.append(action)

            if not interact_only and not self.familiar():
                if PostAttackTeleportAction.can(self, battle):
                    actions.extend(PostAttackTeleportAction.options_for(session, self, battle, map=map,
                                                                        auto_target=auto_target))
                if NpcAreaAction.can(self, battle):
                    actions.extend(NpcAreaAction.options_for(session, self, battle, map=map,
                                                             auto_target=auto_target))
                actions.extend(SummonCreaturesAction.options_for(session, self, battle))
                if DismissSummonsAction.can(self, battle):
                    actions.append(DismissSummonsAction(session, self, 'dismiss_summons'))

            if not interact_only:
                if FlamingSphereAction.can(self, battle):
                    if auto_target:
                        actions.extend(autobuild(session, FlamingSphereAction, self, battle, map=map))
                    else:
                        actions.append(FlamingSphereAction(session, self, 'flaming_sphere_move'))
                if DancingWeaponAction.can(self, battle):
                    if auto_target:
                        actions.extend(DancingWeaponAction.auto_build(session, self, battle, map=map))
                    else:
                        actions.extend(a for a in DancingWeaponAction.options_for(session, self, battle)
                                       if a.available(battle))
                if AttackSurgeAction.can(self, battle):
                    actions.extend(AttackSurgeAction.build_all(session, self, battle=battle))

            if not interact_only and battle is not None and self.is_grappling():
                for held in list(self.grappling_targets()):
                    drop = DropGrappleAction(session, self, 'drop_grapple')
                    drop.target = held
                    actions.append(drop)

        from natural20.utils.polymorph import filter_actions
        return filter_actions(self, actions)

    def placeable(self):
        if not self.dead():
            return False
        return True

    def melee_distance(self):
        actions = self.properties.get("actions", [])
        melee_attacks = [a["range"] for a in actions if a.get("type") == "melee_attack"]
        return max(melee_attacks) if melee_attacks else None
    
    def second_wind_die(self):
        level = 1
        try:
            level = int((self.properties or {}).get('sidekick_level') or 1)
        except (TypeError, ValueError):
            level = 1
        return f"1d10+{level}"

    def second_wind(self, amt):
        count = int(getattr(self, 'second_wind_count', 0) or 0)
        self.second_wind_count = max(0, count - 1)
        self.heal(amt)

    def class_feature(self, feature):
        if feature in self.properties.get("attributes", []):
            return True
        if feature in self.properties.get("class_features", []):
            return True
        return False
    
    def class_descriptor(self):
        return self.properties.get("kind")

    def any_class_feature(self, features):
        return any(self.class_feature(f) for f in features)

    def proficient_with_equipped_armor(self):
        return True

    def prepared_spells(self):
        prepared = list(self.properties.get("prepared_spells", []) or [])
        from natural20.utils.innate_spellcasting import innate_spells
        for spell in innate_spells(self):
            if spell not in prepared:
                prepared.append(spell)
        return prepared

    def spell_save_dc(self, ability_type='intelligence'):
        from natural20.utils.innate_spellcasting import innate_save_dc
        dc = innate_save_dc(self)
        if dc is not None:
            return dc
        return super().spell_save_dc(ability_type)

    def spell_attack_modifier_for(self, spell):
        from natural20.utils.innate_spellcasting import innate_attack_bonus
        bonus = innate_attack_bonus(self)
        if bonus is not None:
            return bonus + self.item_spell_attack_bonus()
        return super().spell_attack_modifier_for(spell)

    def available_spells(self, battle, touch=False):
        if self.familiar():
            return self.owner.available_spells(battle, touch=True)
        else:
            spell_list = self.spell_list(battle)
            return [k for k, v in spell_list.items() if not v['disabled']]

    def after_death(self):
        # for npcs send them to the object layer when dead
        # entity_map = self.session.map_for(self)
        pass
        # if entity_map:
        #     move_to_object_layer = not self.familiar()
        #     entity_map.remove(self, move_to_object_layer=move_to_object_layer)

    def token_image_transform(self):
        if self.dead():
            return "transform: rotate(180deg) scale(0.5); filter: brightness(50%) sepia(100%) hue-rotate(180deg); opacity: 0.5; "
        return None

    def available_spells_per_level(self, battle):
        if self.familiar():
            return self.owner.available_spells_per_level(battle)

        spell_list = self.spell_list(battle)
        spell_per_level = [[],[],[],[],[],[],[],[],[]]
        for spell, details in spell_list.items():
            spell_per_level[details['level']].append((spell, details))

        return enumerate(spell_per_level)

    def attack_options(self, battle, opportunity_attack=False, legendary_actions=False):
        actions = []
        if legendary_actions:
            from natural20.utils.legendary_actions import is_legendary_move
            available_actions = [a for a in (self.legendary_actions or []) if not is_legendary_move(a)]
        else:
            available_actions = self.npc_actions

        for npc_action in available_actions:
            if npc_action.get("type") == "area_save":
                continue
            if npc_action.get("ammo") and self.item_count(npc_action["ammo"]) <= 0:
                continue
            if npc_action.get("if") and not self.eval_if(npc_action["if"]):
                continue
            if not AttackAction.can(self, battle, { "npc_action" : npc_action, "opportunity_attack" : opportunity_attack, "legendary_action" : legendary_actions }):
                continue
            actions.append(npc_action)
        return actions


    def use(self, entity, result, session=None):
        # --- Mimic door interaction trigger ---
        if self.properties.get("mimic_door") and not self.camouflage_revealed:
            return self._mimic_door_use(entity, result, session)
        # ---------------------------------------
        if result['action'] == 'give':
            self.transfer(result['battle'], result['target'], result['source'], result['items'])
        elif result['action'] == 'loot':
            self.transfer(result.get('battle'), result.get('source'), result.get('target'), result.get('items'))
            return True
        elif result['action'] == 'carry':
            from natural20.utils.portable_creature import apply_carry_interaction
            return apply_carry_interaction(
                result.get('source') or entity, self, battle=result.get('battle'), session=session,
            )
        else:
            raise NotImplementedError(f"unknown action {result['action']}")

    def _mimic_door_use(self, entity, result, session=None):
        """Handle interaction with a disguised mimic door.

        When a creature attempts to open or interact with the disguised door,
        the mimic reveals itself and attacks.
        """
        action = result.get('action', 'interact')
        # Only trigger on open/close/interact actions (not give/loot).
        if action not in ('open', 'close', 'interact', 'unlock', 'lock',
                          'lockpick_success', 'lockpick_fail'):
            return []

        # Resolve the battle_map via session.
        battle_map = None
        if session is not None:
            battle_map = getattr(session, 'map_for_entity', None)
            if battle_map is not None:
                battle_map = battle_map(self)
            else:
                battle_map = None
        if battle_map is None:
            # Fallback: try self.map if available (some entity types carry it).
            battle_map = getattr(self, 'map', None)

        # Try to find the current battle if one exists.
        battle = None
        if session is not None:
            battle = getattr(session, 'battle', None)
            if battle is None:
                battle = getattr(session, 'current_battle', None)

        # Trigger the mimic attack.
        self.on_mimic_interaction(
            entity.entity_uid,
            session or self.session,
            battle_map,
            battle,
        )

        # Return a narration result so the UI shows the reveal message.
        return [{
            'type': 'narration',
            'message': f"The '{self.label()}' IS NOT A DOOR! It is a mimic and attacks!",
            'source': self,
        }]

    def legendary_move_options(self, battle):
        """``type: move`` legendary options the creature can currently afford."""
        from natural20.utils.legendary_actions import is_legendary_move, legendary_action_cost
        pool = self.total_legendary_actions(battle) or 0
        return [
            option for option in (self.legendary_actions or [])
            if is_legendary_move(option) and pool >= legendary_action_cost(option)
            and (not option.get('if') or self.eval_if(option['if']))
        ]

    def generate_npc_attack_actions(self, battle, opportunity_attack=False, auto_target=True, legendary_actions=False):
        if self.familiar():
            return []
        actions = []

        npc_actions = self.attack_options(battle, opportunity_attack=opportunity_attack, legendary_actions=legendary_actions)
        for npc_action in npc_actions:
            action = AttackAction(self.session, self, "attack")
            action.npc_action = npc_action
            action.legendary_action = legendary_actions
            actions.append(action)
            if npc_action.get('grapple_instead') and not opportunity_attack:
                grapple_variant = AttackAction(self.session, self, "attack")
                grapple_variant.npc_action = npc_action
                grapple_variant.legendary_action = legendary_actions
                grapple_variant.grapple_instead = True
                actions.append(grapple_variant)

        # assign possible attack targets
        if battle and auto_target:
            final_attack_list = []
            for action in actions:
                valid_targets = battle.valid_targets_for(self, action, target_types=["enemies"])
                for target in valid_targets:
                    if action.grapple_instead and (
                        self in (getattr(target, 'grapples', None) or [])
                        or target.immune_to_condition('grappled')
                    ):
                        continue
                    targeted_action = copy.copy(action)
                    targeted_action.target = target
                    final_attack_list.append(targeted_action)
            if not opportunity_attack:
                from natural20.utils.unseen_targets import blind_attack_variants
                final_attack_list += blind_attack_variants(
                    battle, self, [a for a in actions if not a.grapple_instead],
                )
            return final_attack_list
        else:
            return actions
        

    def setup_attributes(self):
        hp_die_roll = DieRoll.roll(self.properties.get("hp_die", "1d6"))
        if self.opt.get("rand_life"):
            self._max_hp = hp_die_roll.result()
            print(f"Setting up attributes for {self.name} with max hp: {hp_die_roll}={self._max_hp}")
        else:
            self._max_hp = self.properties.get("max_hp", 0)

        self.attributes["hp"] = copy.deepcopy(min(self.properties.get("override_hp", self._max_hp), self._max_hp))
        hp_details = DieRoll.parse(self.properties.get("hp_die", "1d6"))
        self._max_hit_die = {self.npc_type: hp_details.die_count}
        self._current_hit_die = {int(hp_details.die_type): hp_details.die_count}

        # Initialize mimic-specific state (camouflage, adhesive).
        self.initialize_mimic()
        if self.properties.get('second_wind_count') is not None:
            self.second_wind_count = int(self.properties.get('second_wind_count') or 0)
        if self.properties.get('indomitable_uses') is not None:
            self.indomitable_uses = int(self.properties.get('indomitable_uses') or 0)

    def is_npc(self):
        return True

    def to_dict(self):
        base_dict = super().to_dict()
        base_dict['type'] = 'npc'
        base_dict["npc_type"] = self.npc_type
        base_dict["_max_hp"] = self.max_hp()
        base_dict["properties"] = self.properties
        base_dict["attributes"] = self.attributes
        base_dict["inventory"] = self.inventory
        base_dict["statuses"] = self.statuses
        base_dict["entity_uid"] = self.entity_uid
        base_dict["name"] = self.name
        base_dict["session"] = self.session
        base_dict["group"] = self.group
        base_dict["_current_hit_die"] = dict(self._current_hit_die)
        base_dict["_max_hit_die"] = dict(self._max_hit_die)
        base_dict["resources"] = {
            name: pool.to_dict() for name, pool in (getattr(self, 'resources', None) or {}).items()
        }
        from natural20.weapon_mastery import mastery_state_to_dict
        base_dict.update(mastery_state_to_dict(self))
        return base_dict
    
    def interactable(self):
        if 'ability_check' in self.properties:
            if len(self.properties['ability_check'].items()) > 0:
                return True
        return False

    def from_dict(data):
        npc = Npc(data["session"], data["npc_type"], data)
        npc.properties = data["properties"]
        npc._ensure_max_spell_slots_snapshot()
        npc._max_hp = data["_max_hp"]
        npc.attributes = data["attributes"]
        npc.inventory = data["inventory"]
        npc.statuses = data["statuses"]
        npc.entity_uid = data["entity_uid"]
        npc.name = data["name"]
        npc.group = data.get("group", "b")
        if "_current_hit_die" in data:
            npc._current_hit_die = {int(k): v for k, v in data["_current_hit_die"].items()}
        if "_max_hit_die" in data:
            npc._max_hit_die = dict(data["_max_hit_die"])
        if data.get("effects"):
            npc.effects = data["effects"]
        if data.get("casted_effects"):
            npc.casted_effects = data["casted_effects"]
        if data.get("concentration") is not None:
            npc.concentration = data["concentration"]
        if data.get("temp_hp"):
            npc._temp_hp = data["temp_hp"]
        if data.get("resources"):
            from natural20.resource_pool import ResourcePool
            npc.resources = {
                name: ResourcePool.from_dict(pdata) for name, pdata in data["resources"].items()
            }
        from natural20.weapon_mastery import mastery_state_from_dict
        mastery_state_from_dict(npc, data)
        # Hover state for flyers: keep the flag only when the creature can
        # still fly (speed_fly or a restored fly_speed effect); otherwise the
        # persisted altitude is meaningless and we land it.
        npc.altitude_ft = float(data.get('altitude_ft') or 0.0)
        if data.get('flying') and npc.fly_speed():
            npc.flying = True
        else:
            npc.flying = bool(npc.fly_speed())
            npc.altitude_ft = 0.0
        from natural20.utils.polymorph import reapply_after_load
        reapply_after_load(npc)
        return npc