from natural20.entity import Entity
from natural20.die_roll import DieRoll
from natural20.entity_class.fighter import Fighter
from natural20.entity_class.rogue import Rogue
from natural20.entity_class.wizard import Wizard
from natural20.entity_class.cleric import Cleric
from natural20.entity_class.paladin import Paladin
from natural20.entity_class.warlock import Warlock
from natural20.entity_class.sorcerer import Sorcerer
from natural20.entity_class.ranger import Ranger
from natural20.entity_class.monk import Monk
from natural20.entity_class.bard import Bard
from natural20.entity_class.druid import Druid
from natural20.entity_class.barbarian import Barbarian
from natural20.entity_class.data_driven import DataDrivenClass
# Imported so the class-YAML crafting action registers with the class-feature registry.
from natural20.actions import craft_item_action  # noqa: F401
from natural20.actions import class_feature_action  # noqa: F401
from natural20.actions.extinguish_flames_action import ExtinguishFlamesAction
from natural20.actions.action_surge_action import ActionSurgeAction
from natural20.actions.create_spell_slot_action import CreateSpellSlotAction
from natural20.actions.rage_action import RageAction, RecklessAttackAction, EndRageAction
from natural20.actions.flurry_of_blows_action import FlurryOfBlowsAction
from natural20.actions.patient_defense_action import PatientDefenseAction
from natural20.actions.step_of_the_wind_action import StepOfTheWindAction
from natural20.actions.martial_arts_bonus_attack_action import MartialArtsBonusAttackAction
from natural20.actions.hew_attack_action import HewAttackAction
from natural20.actions.feline_agility_action import FelineAgilityAction
from natural20.actions.bardic_inspiration_action import BardicInspirationAction
from natural20.actions.wild_shape_action import WildShapeAction, RevertWildShapeAction, WildShapeAttackAction
from natural20.entity_class import wild_shape as _wild_shape
from natural20.actions.attack_action import AttackAction, TwoWeaponAttackAction
from natural20.actions.look_action import LookAction
from natural20.actions.move_action import MoveAction
from natural20.actions.mount_action import MountAction, DismountAction, MountCommandAction
from natural20.actions.dodge_action import DodgeAction
from natural20.actions.ready_action import ReadyAction
from natural20.actions.first_aid_action import FirstAidAction
from natural20.actions.hide_action import HideAction, HideBonusAction
from natural20.actions.disengage_action import DisengageAction, DisengageBonusAction
from natural20.actions.dash import DashAction, DashBonusAction
from natural20.actions.second_wind_action import SecondWindAction
from natural20.actions.lay_on_hands_action import LayOnHandsAction
from natural20.actions.grapple_action import GrappleAction, DropGrappleAction
from natural20.actions.escape_grapple_action import EscapeGrappleAction
from natural20.actions.stand_action import StandAction
from natural20.actions.prone_action import ProneAction
from natural20.actions.shove_action import ShoveAction, PushAction
from natural20.actions.shell_defense_action import ShellDefenseAction, EmergenceAction
from natural20.actions.help_action import HelpAction, HelpBonusAction
from natural20.actions.use_item_action import UseItemAction
from natural20.actions.ground_interact_action import GroundInteractAction
from natural20.actions.spell_action import SpellAction
from natural20.actions.use_item_action import UseItemAction
from natural20.actions.interact_action import InteractAction
from natural20.actions.find_familiar_action import FindFamiliarAction
from natural20.actions.summon_familiar_action import SummonFamiliarAction
from natural20.actions.mage_hand_action import MageHandAction
from natural20.actions.witch_bolt_sustain_action import WitchBoltSustainAction
from natural20.actions.call_lightning_bolt_action import CallLightningBoltAction
from natural20.actions.aura_of_vitality_heal_action import AuraOfVitalityHealAction
from natural20.actions.pickpocket_action import PickpocketAction, PickpocketBonusAction
from natural20.actions.speak_action import SpeakAction
from natural20.actions.disarming_attack_action import DisarmingAttackAction
from natural20.actions.clouds_jaunt_action import CloudsJauntAction
from natural20.actions import taunt_action  # noqa: F401  (registers Taunt)
from natural20.actions.large_form_action import LargeFormAction
from natural20.utils.giant_ancestry import initialize_racial_traits
from natural20.utils.action_builder import autobuild
from natural20.concern.container import Container
from natural20.utils.movement import compute_actual_moves, pass_through_creature_run
from natural20.concern.lootable import Lootable
from natural20.concern.inventory import Inventory
from natural20.progression import (
  PROGRESSION_MODE_XP,
  XP_THRESHOLDS_BY_LEVEL,
  hit_die_average,
  is_event_gated_mode,
  level_for_xp,
  normalize_progression_settings,
  proficiency_bonus_for_level,
  xp_to_next_level,
)
import yaml
import os
from natural20.yaml_loader import load_campaign_resource_path, load_yaml
import copy
import uuid
from datetime import datetime, timezone
import pdb


class PlayerCharacter(Entity, Fighter, Rogue, Wizard, Cleric, Paladin, Warlock, Sorcerer, Ranger, Monk, Bard, Druid, Barbarian, DataDrivenClass, Lootable, Inventory):
  ACTION_LIST = [
    SpellAction,
    ExtinguishFlamesAction,
    DisarmingAttackAction,
    AttackAction,
    MartialArtsBonusAttackAction,
    HewAttackAction,
    FlurryOfBlowsAction,
    PatientDefenseAction,
    StepOfTheWindAction,
    FelineAgilityAction,
    BardicInspirationAction,
    WildShapeAction,
    RevertWildShapeAction,
    RageAction,
    EndRageAction,
    RecklessAttackAction,
    HideAction,
    HideBonusAction,
    DashAction,
    DashBonusAction,
    DisengageAction,
    DisengageBonusAction,
    DodgeAction,
    ReadyAction,
    MoveAction,
    MountAction,
    DismountAction,
    MountCommandAction,
    ProneAction,
    SecondWindAction,
    LayOnHandsAction,
    StandAction,
    TwoWeaponAttackAction,
    HelpAction,
    HelpBonusAction,
    GroundInteractAction,
    GrappleAction,
    DropGrappleAction,
    EscapeGrappleAction,
    ActionSurgeAction,
    CreateSpellSlotAction,
    ShoveAction,
    FirstAidAction,
    UseItemAction,
    InteractAction,
    LookAction,
    FindFamiliarAction,
    SummonFamiliarAction,
    MageHandAction,
    WitchBoltSustainAction,
    CallLightningBoltAction,
    AuraOfVitalityHealAction,
    SpeakAction,
    PickpocketAction,
    PickpocketBonusAction,
    ShellDefenseAction,
    EmergenceAction,
    CloudsJauntAction,
    LargeFormAction,
  ]

  def __init__(self, session, properties, name=None):
    super(PlayerCharacter, self).__init__(name, f"PC {name}", attributes={}, event_manager=session.event_manager)
    self.properties = properties

    if name is None:
      self.name = self.properties['name']

    self.display_name = self.properties.get('display_name', self.name)
    
    race_file = self.properties['race']
    self.session = session
    self.equipped = self.properties.get('equipped', [])

    self.group = self.properties.get('group', 'a')

    # Player characters have dialog capability by default
    self.dialog = True

    # use ordered dict to maintain order of spell slots
    self.spell_slots = {}
    self.race_properties = self._load_race_properties(race_file)

    # Merge subrace features with base race features
    if self.subrace() and self.race_properties.get('subrace', {}).get(self.subrace(), {}).get('race_features'):
      self.race_properties['race_features'] = self.race_properties.get('race_features', []) + self.race_properties['subrace'][self.subrace()]['race_features']
    # A subrace may drop base race traits it replaces (e.g. a 2024 goliath
    # ancestry chosen under the 2014 goliath template).
    _subrace_def = self._subrace_properties()
    _removed_features = set(_subrace_def.get('remove_race_features') or [])
    if _removed_features:
      _kept = set(_subrace_def.get('race_features') or [])
      self.race_properties['race_features'] = [
        f for f in self.race_properties.get('race_features', []) or []
        if f not in _removed_features or f in _kept
      ]

    # -- Background loading --------------------------------------------------
    from natural20.background import Background
    self.background: Background | None = None
    self.background_data: dict = {}
    bg_key = self.properties.get('background')
    if bg_key:
      backgrounds = session.load_backgrounds()
      bg_def = backgrounds.get(bg_key)
      if bg_def:
        self.background = Background(bg_def)
        self.background_data = bg_def
        # Merge background skill proficiencies into the skills list so the
        # existing proficiency checks pick them up automatically.
        for skill in self.background.skill_proficiencies:
          if skill not in self.properties.setdefault('skills', []):
            self.properties['skills'].append(skill)
        # Merge background tool proficiencies.
        for tool in self.background.tool_proficiencies:
          if tool not in self.properties.setdefault('tool_proficiencies', []):
            self.properties['tool_proficiencies'].append(tool)
        # Merge background languages (fixed ones).
        for lang in self.background.languages:
          if lang not in self.properties.setdefault('languages', []):
            self.properties['languages'].append(lang)

    self.ability_scores = self.properties.get('ability', {})
    self.load_inventory()
    self.class_properties = {}
    self._current_hit_die = {}
    self.max_hit_die = {}
    self.resistances = list(self.properties.get("resistances", []))
    # Merge race-level damage resistances (e.g. Tiefling Hellish Resistance).
    _removed_resistances = set(_subrace_def.get('remove_resistances') or [])
    for r in self.race_properties.get('resistances', []) or []:
      if r in _removed_resistances:
        continue
      if r not in self.resistances:
        self.resistances.append(r)
    if self.subrace():
      sub = self.race_properties.get('subrace', {}).get(self.subrace(), {}) or {}
      for r in sub.get('resistances', []) or []:
        if r not in self.resistances:
          self.resistances.append(r)
    self.damage_immunities = list(
      self.properties.get('damage_immunities', self.properties.get('immunities', [])) or []
    )
    self.damage_vulnerabilities = list(
      self.properties.get('damage_vulnerabilities', self.properties.get('vulnerabilities', [])) or []
    )
    self.condition_immunities = list(self.properties.get('condition_immunities', []) or [])
    for r in self.race_properties.get('condition_immunities', []) or []:
      if r not in self.condition_immunities:
        self.condition_immunities.append(r)
    self.inspiration = bool(
      self.properties.get('inspiration') or self.properties.get('heroic_inspiration')
    )
    
    # Draconic ancestry support (Dragonborn race feature)
    # Only load ancestry for Dragonborn (other races have subraces too)
    if race_file == 'dragonborn':
      self._draconic_ancestry = self.properties.get('ancestry') or self.subrace()
    else:
      self._draconic_ancestry = None
    # Wire damage resistance from draconic ancestry (5e 2014 Dragonborn)
    if self.class_feature('damage_resistance') and self.race_properties.get('draconic_ancestries'):
      ancestry_key = self._draconic_ancestry
      if ancestry_key and ancestry_key in self.race_properties.get('draconic_ancestries', {}):
        damage_type = self.race_properties['draconic_ancestries'][ancestry_key].get('damage_type')
        if damage_type and damage_type not in self.resistances:
          self.resistances.append(damage_type)
    
    # Breath weapon usage tracking (once per short/long rest)
    self.breath_weapon_used = False
    
    self.entity_uid =  self.properties.get('entity_uid', str(uuid.uuid4()))

    # Per-character journal: a chronological list of dict entries.
    # Each entry: {id, ts, kind, title, text, source, map_name, tags}.
    # Auto-populated when the player encounters narration; PCs may also
    # add manual entries via the character sheet UI or the local /talk
    # chat slash commands ("/journal add ..."). Survives save/load.
    self.journal = []

    self._initialize_class_state()

    self._initialize_item_resources()

    initialize_racial_traits(self)

    from natural20.actions.attack_option_action import install_attack_option_hooks
    install_attack_option_hooks(self)

    self.attributes["hp"] = self.properties.get('hp', copy.deepcopy(self.max_hp()))

  def _initialize_class_state(self):
    self.class_properties = {}
    self.max_hit_die = {}
    self._current_hit_die = {}
    for klass, level in self.properties.get('classes', {}).items():
      self._initialize_single_class(klass, level)

  def _initialize_single_class(self, klass, level):
    level = int(level)
    setattr(self, f"{klass}_level", level)
    initializer = getattr(self, f"initialize_{klass}", None)
    if initializer is None:
      character_class_properties = self._data_class_yaml(klass)
      if not character_class_properties:
        raise ValueError(f"Unsupported character class: {klass}")
      self.class_properties[klass] = character_class_properties
      self.initialize_data_driven_class(klass)
    else:
      character_class_properties = load_campaign_resource_path(
        self.session.root_path, f"char_classes/{klass}.yml"
      )
      self.class_properties[klass] = character_class_properties
      initializer()
      self._register_data_class_pools(klass)
    self.max_hit_die[klass] = level

    hit_die_details = DieRoll.parse(character_class_properties['hit_die'])
    die_type = int(hit_die_details.die_type)
    self._current_hit_die[die_type] = self._current_hit_die.get(die_type, 0) + level

  def _load_race_properties(self, race_file):
    """Race YAML; sheet ``race_edition`` (e.g. ``5e-2024``) prefers that edition's
    overlay race so a character built under other rules keeps its traits."""
    edition = self.properties.get('race_edition')
    if edition:
      from natural20.yaml_loader import ruleset_overlay_root
      root = ruleset_overlay_root(edition)
      path = root / 'races' / f"{race_file}.yml" if root is not None else None
      if path is not None and path.is_file():
        return load_yaml(path, campaign_root=self.session.root_path)
    return load_campaign_resource_path(self.session.root_path, f"races/{race_file}.yml")

  def _data_class_yaml(self, klass):
    """Class YAML for a class without a Python mixin (``None`` when missing)."""
    try:
      return load_campaign_resource_path(self.session.root_path, f"char_classes/{klass}.yml") or None
    except (FileNotFoundError, OSError):
      return None

  def _class_hit_die_sides(self, klass):
    properties = self.class_properties.get(klass)
    if properties is None:
      properties = load_campaign_resource_path(
        self.session.root_path, f"char_classes/{klass}.yml"
      )
    return int(DieRoll.parse(properties['hit_die']).die_type)

  def _class_features_at_level(self, klass, level):
    properties = self.class_properties.get(klass) or {}
    features = list((properties.get('progression', {}) or {}).get(f"level_{level}", {}).get('class_features', []) or [])
    subclass_feature_fields = {
      'rogue': ('roguish_archetype', 'roguish_archetype_features'),
      'wizard': ('arcane_tradition', 'arcane_tradition_features'),
    }
    subclass_field, feature_field = subclass_feature_fields.get(klass, (None, None))
    subclass = self.properties.get(subclass_field) if subclass_field else None
    if subclass:
      features.extend(((properties.get(feature_field, {}) or {}).get(subclass, {}) or {}).get(f"level_{level}", []) or [])
    if klass == 'cleric' and self.properties.get('divine_domain'):
      features.extend(
        ((properties.get('divine_domain_features', {}) or {}).get(self.properties.get('divine_domain'), {}) or {}).get(f"level_{level}", []) or []
      )
    return features

  def _reinitialize_after_level_change(self, old_spell_slots=None, old_max_spell_slots=None,
                                       old_current_hit_die=None, gained_hit_die=None):
    from natural20 import undo as _undo
    # These containers are reassigned wholesale below; capture the old ones
    # so a DM undo of a level-up can put them back, then re-journal the new.
    _undo.save_attrs(self, 'spell_slots', 'max_spell_slots', '_current_hit_die')
    old_spell_slots = old_spell_slots or {}
    old_max_spell_slots = old_max_spell_slots or {}
    old_current_hit_die = old_current_hit_die or {}
    self.spell_slots = {}
    self._initialize_class_state()
    initialize_racial_traits(self)

    # Preserve spent slots while granting any newly unlocked slot capacity.
    for klass, slots in self.spell_slots.items():
      previous_slots = old_spell_slots.get(klass, {})
      previous_max = old_max_spell_slots.get(klass, {})
      for level, max_slots in list(slots.items()):
        old_current = int(previous_slots.get(level, max_slots if level not in previous_slots else previous_slots.get(level, 0)))
        old_capacity = int(previous_max.get(level, old_current))
        slots[level] = min(max_slots, old_current + max(0, int(max_slots) - old_capacity))

    if old_current_hit_die:
      new_current_hit_die = {}
      for die_type, count in self._current_hit_die.items():
        die_key = int(die_type)
        gained = 1 if gained_hit_die and int(gained_hit_die) == die_key else 0
        new_current_hit_die[die_key] = min(count, int(old_current_hit_die.get(die_key, 0)) + gained)
      self._current_hit_die = new_current_hit_die
    _undo.instrument_entity(self)

  def description(self):
    return super().description()

  def _initialize_item_resources(self):
    for item_name in list((self.inventory or {}).keys()):
      try:
        item = self.session.load_equipment(item_name)
      except Exception:
        item = None
      if not item or not item.get('charges'):
        continue
      self.register_resource(f"{item_name}_charges", item.get('charges'),
                             restore_on=item.get('charges_restore_on', 'long_rest'))

  def class_descriptor(self):
    class_level = []
    for klass, level in self.properties.get('classes', {}).items():
      class_level.append(f"{klass}-{level}")
    return "_".join(class_level).lower()
  
  def class_and_level(self):
    class_level = []
    for klass, level in self.properties.get('classes', {}).items():
      class_level.append((klass, level))
    return class_level

  @staticmethod
  def load(session, path, override=None):
    if override is None:
      override = {}

    if not path.endswith('.yml'):
      path = f"{path}.yml"

    char_path = os.path.join(session.root_path, path)
    properties = load_yaml(char_path, campaign_root=session.root_path)
    properties.update(override)
    pc = PlayerCharacter(session, properties)
    pc.seed_initial_journal_from_properties()
    return pc
  
  def label(self):
    return self.display_name

  def level(self):
      return self.properties['level']

  def experience(self):
      return int(self.properties.get('xp', self.properties.get('experience', 0)) or 0)

  def xp_progress(self):
      current_level = self.level()
      next_level_xp = None if current_level >= 20 else XP_THRESHOLDS_BY_LEVEL[current_level + 1]
      eligible_level = self.eligible_level()
      return {
        'xp': self.experience(),
        'level': current_level,
        'eligible_level': eligible_level,
        'current_level_xp': XP_THRESHOLDS_BY_LEVEL.get(current_level, 0),
        'next_level_xp': next_level_xp,
        'xp_to_next_level': xp_to_next_level(self.experience(), current_level),
        'pending_level_ups': self.pending_level_ups(),
        'progression_mode': self.progression_mode(),
        'level_up_grants': list(self.properties.get('level_up_grants', []) or []),
      }

  def add_experience(self, amount, source='manual', reason=None):
      amount = int(amount or 0)
      if amount < 0:
        raise ValueError('XP amount cannot be negative')
      old_xp = self.experience()
      new_xp = old_xp + amount
      self.properties['xp'] = new_xp
      self.properties.setdefault('xp_log', []).append({
        'ts': datetime.now(timezone.utc).isoformat(),
        'source': source,
        'reason': reason,
        'amount': amount,
        'old_xp': old_xp,
        'new_xp': new_xp,
        'old_level': self.level(),
        'eligible_level': level_for_xp(new_xp),
      })
      return new_xp

  def pending_level_ups(self):
      return max(0, self.eligible_level() - self.level())

  def progression_settings(self):
      game_properties = getattr(self.session, 'game_properties', {}) or {}
      return normalize_progression_settings(game_properties.get('progression'))

  def progression_mode(self):
      return self.progression_settings().get('mode', PROGRESSION_MODE_XP)

  def eligible_level(self):
      current_level = self.level()
      if current_level >= 20:
        return 20
      mode = self.progression_mode()
      if mode == PROGRESSION_MODE_XP:
        return level_for_xp(self.experience())
      available_grants = [
        grant for grant in self.properties.get('level_up_grants', []) or []
        if not grant.get('consumed')
      ]
      return min(20, current_level + len(available_grants))

  def grant_level_up(self, source='dm', event=None, levels=1, reason=None, target_level=None):
      levels = max(1, int(levels or 1))
      grants = self.properties.setdefault('level_up_grants', [])
      created = []
      for _ in range(levels):
        if self.level() + len([g for g in grants if not g.get('consumed')]) >= 20:
          break
        grant = {
          'id': str(uuid.uuid4()),
          'ts': datetime.now(timezone.utc).isoformat(),
          'source': source,
          'event': event,
          'reason': reason,
          'target_level': target_level,
          'consumed': False,
        }
        grants.append(grant)
        created.append(grant)
      return created

  def grant_event_level_up(self, event, reason=None):
      settings = self.progression_settings()
      event_settings = (settings.get('events') or {}).get(event)
      if not is_event_gated_mode(self.progression_mode()):
        raise ValueError('Campaign progression mode is not milestone/event-gated')
      if event_settings is None:
        raise ValueError(f'Level-up event is not configured: {event}')
      levels = int(event_settings.get('levels', 1) or 1) if isinstance(event_settings, dict) else 1
      target_level = event_settings.get('target_level') if isinstance(event_settings, dict) else None
      pending = len([
        grant for grant in self.properties.get('level_up_grants', []) or []
        if not grant.get('consumed')
      ])
      if target_level is not None:
        levels = max(0, int(target_level) - self.level() - pending)
      if levels <= 0:
        return []
      return self.grant_level_up(
        source='event',
        event=event,
        levels=levels,
        reason=reason or (event_settings.get('label') if isinstance(event_settings, dict) else event),
        target_level=target_level,
      )

  def _consume_level_up_grant(self):
      if self.progression_mode() == PROGRESSION_MODE_XP:
        return None
      for grant in self.properties.get('level_up_grants', []) or []:
        if not grant.get('consumed'):
          grant['consumed'] = True
          grant['consumed_at'] = datetime.now(timezone.utc).isoformat()
          return grant
      return None

  def level_up_preview(self, class_name=None, hp_mode='average', hp_roll=None):
      if self.level() >= 20:
        raise ValueError('Characters cannot advance beyond level 20')
      if self.pending_level_ups() <= 0:
        raise ValueError('Character does not have enough XP to level up')

      class_map = self.properties.setdefault('classes', {})
      if class_name is None:
        if len(class_map) == 1:
          class_name = next(iter(class_map.keys()))
        else:
          raise ValueError('class_name is required for multiclass characters')
      if class_name not in class_map:
        if getattr(self, f"initialize_{class_name}", None) is None and not self._data_class_yaml(class_name):
          raise ValueError(f'Unsupported character class: {class_name}')
        added_class = True
        class_map[class_name] = 0
      else:
        added_class = False

      old_total_level = self.level()
      new_total_level = old_total_level + 1
      old_class_level = int(class_map.get(class_name, 0))
      new_class_level = old_class_level + 1
      hit_die_sides = self._class_hit_die_sides(class_name)
      con_bonus = self.con_mod()
      average_gain = max(1, hit_die_average(hit_die_sides) + con_bonus)
      manual_gain = max(1, int(hp_roll if hp_roll is not None else average_gain) + (0 if hp_mode == 'manual_total' else 0))
      hp_gain = manual_gain if hp_mode in ('roll', 'manual', 'manual_total') else average_gain

      old_slots = {level: self.max_spell_slots(level, class_name) for level in range(1, 10)}
      old_pb = self.proficiency_bonus()
      new_pb = proficiency_bonus_for_level(new_total_level)

      class_map[class_name] = new_class_level
      self.properties['level'] = new_total_level
      setattr(self, f"{class_name}_level", new_class_level)
      try:
        new_slots = {level: self.max_spell_slots(level, class_name) for level in range(1, 10)}
      finally:
        if added_class:
          class_map.pop(class_name, None)
        else:
          class_map[class_name] = old_class_level
        self.properties['level'] = old_total_level
        if old_class_level:
          setattr(self, f"{class_name}_level", old_class_level)
        elif hasattr(self, f"{class_name}_level"):
          delattr(self, f"{class_name}_level")

      slot_changes = {
        level: {'old': old_slots[level], 'new': new_slots[level]}
        for level in range(1, 10)
        if old_slots[level] != new_slots[level]
      }
      features = self._class_features_at_level(class_name, new_class_level)
      required_choices = []
      if new_class_level in (4, 8, 12, 16, 19):
        required_choices.append({'type': 'ability_score_improvement', 'level': new_class_level})
      if old_class_level == 0:
        required_choices.append({'type': 'multiclass_entry', 'class': class_name})

      return {
        'entity_uid': self.entity_uid,
        'name': self.label(),
        'class_name': class_name,
        'old_level': old_total_level,
        'new_level': new_total_level,
        'old_class_level': old_class_level,
        'new_class_level': new_class_level,
        'xp': self.experience(),
        'xp_to_next_level': xp_to_next_level(self.experience(), new_total_level),
        'hp': {
          'mode': hp_mode,
          'hit_die': f'1d{hit_die_sides}',
          'constitution_modifier': con_bonus,
          'gain': hp_gain,
          'old_max': self.max_hp(),
          'new_max': self.max_hp() + hp_gain,
        },
        'proficiency_bonus': {'old': old_pb, 'new': new_pb},
        'spell_slot_changes': slot_changes,
        'features': features,
        'required_choices': required_choices,
      }

  def apply_level_up(self, class_name=None, hp_mode='average', hp_roll=None,
                     choices=None, force=False):
      if self.pending_level_ups() <= 0 and not force:
        raise ValueError('Character does not have enough XP to level up')
      if self.pending_level_ups() <= 0 and force and self.progression_mode() != PROGRESSION_MODE_XP:
        self.grant_level_up(source='dm', reason='force')
      preview = self.level_up_preview(class_name=class_name, hp_mode=hp_mode, hp_roll=hp_roll)
      class_name = preview['class_name']
      class_map = self.properties.setdefault('classes', {})
      old_spell_slots = {klass: dict(slots) for klass, slots in self.spell_slots.items()}
      old_max_spell_slots = {
        klass: {level: self.max_spell_slots(level, klass) for level in range(1, 10)}
        for klass in class_map.keys()
      }
      old_current_hit_die = dict(self._current_hit_die)

      class_map[class_name] = preview['new_class_level']
      self.properties['level'] = preview['new_level']
      base_max_hp = int(self.properties.get('max_hp', self.max_hp()) or 0)
      self.properties['max_hp'] = base_max_hp + int(preview['hp']['gain'])
      self.attributes['hp'] = min(self.max_hp(), int(self.attributes.get('hp', 0)) + int(preview['hp']['gain']))
      gained_hit_die = self._class_hit_die_sides(class_name)
      self._reinitialize_after_level_change(
        old_spell_slots=old_spell_slots,
        old_max_spell_slots=old_max_spell_slots,
        old_current_hit_die=old_current_hit_die,
        gained_hit_die=gained_hit_die,
      )
      summary = {
        **preview,
        'choices': choices or {},
        'grant': self._consume_level_up_grant(),
        'applied_at': datetime.now(timezone.utc).isoformat(),
      }
      self.properties.setdefault('level_history', []).append(summary)
      return summary

  def humanoid(self):
      """Playable species are humanoid unless the race YAML sets another ``creature_type``."""
      race = self.properties.get('race')
      if isinstance(race, list):
        return super().humanoid()
      return str((self.race_properties or {}).get('creature_type') or 'humanoid').lower() == 'humanoid'

  def size(self):
      if self.has_effect('size_override'):
        return self.eval_effect('size_override')
      return self.properties.get("size") or self.race_properties.get('size')
  
  def token(self):
      return self.properties.get('token',['P'])
  
  def subrace(self):
      return self.properties.get('subrace')

  def _subrace_properties(self):
    if not self.subrace():
      return {}
    return (self.race_properties.get('subrace') or {}).get(self.subrace()) or {}

  def _race_feature_level_ok(self, feature):
    """Race YAML ``race_feature_min_level`` gates traits by character level."""
    min_level = (self._subrace_properties().get('race_feature_min_level') or {}).get(feature)
    if min_level is None:
      min_level = (self.race_properties.get('race_feature_min_level') or {}).get(feature)
    if min_level is None:
      return True
    try:
      return int(self.level()) >= int(min_level)
    except (TypeError, ValueError, KeyError):
      return True
  
  def speed(self):
    if self.restrained():
      # SRD: a restrained creature's speed is 0 (Entity.speed does the
      # same; this override must not skip it).
      return 0
    # Zero-speed statuses, mirroring Entity.speed (issue #34 Q5): Paralyzed,
    # Petrified, Unconscious and the engine's sleep/dead statuses each set
    # "Speed 0" (SRD 5.2.1); 2014 Stunned says "can't move" while 2024
    # Stunned keeps its Speed, so the ruleset decides for that one.
    statuses = getattr(self, 'statuses', ())
    if ('paralyzed' in statuses or 'unconscious' in statuses
            or 'petrified' in statuses or 'sleep' in statuses
            or 'dead' in statuses):
      return 0
    if 'stunned' in statuses:
      ruleset = getattr(getattr(self, 'session', None), 'ruleset', None)
      if ruleset is None or ruleset.stunned_sets_speed_zero():
        return 0
    if getattr(self, '_in_shell', False):
      return 0
    if _wild_shape.is_wild_shaped(self):
      beast = self._wild_shape_state.get('beast_props', {})
      beast_speed = beast.get('speed')
      if beast_speed is not None:
        return beast_speed
    effective_speed = self.race_properties.get('subrace', {}).get(self.subrace(), {}).get('base_speed') or self.race_properties.get('base_speed')
    if self.is_flying() and self.fly_speed():
      effective_speed = self.fly_speed()

    # Monk - Unarmored Movement (5e SRD): bonus speed while wearing no
    # armor and not wielding a shield.
    if self.class_feature('unarmored_movement') and getattr(self, 'monk_level', None):
      if not self._wearing_armor_or_shield():
        from natural20.entity_class.monk import UNARMORED_MOVEMENT_BONUS
        idx = max(1, min(self.monk_level, len(UNARMORED_MOVEMENT_BONUS))) - 1
        effective_speed = (effective_speed or 0) + UNARMORED_MOVEMENT_BONUS[idx]

    if effective_speed and not self.is_flying():
      from natural20.utils.class_mechanics import class_speed_bonus
      effective_speed += class_speed_bonus(self)

    if self.has_effect('speed_override'):
      effective_speed = self.eval_effect('speed_override', { "stacked": True, "value" : effective_speed})

    from natural20.weapon_mastery import apply_speed_reduction
    return apply_speed_reduction(self, effective_speed)

  def climb_speed(self):
    return self.race_properties.get('climb_speed')

  def reset_turn(self, battle):
    entity_state = battle.entity_state_for(self)
    # Tabaxi Feline Agility recharges when the creature moves 0 ft on a turn.
    if entity_state is not None and self.class_feature('feline_agility'):
      last_start = getattr(self, '_feline_movement_start', None)
      remaining = entity_state.get('movement', 0)
      # If no movement was consumed last turn, recharge Feline Agility.
      if last_start is not None and last_start > 0 and remaining >= last_start:
        self.feline_agility_used = False
    super().reset_turn(battle)
    if entity_state is not None:
      if not entity_state.get('first_turn_taken'):
        entity_state['first_turn_taken'] = True
        from natural20.utils.class_mechanics import first_turn_movement_bonus
        entity_state['movement'] = entity_state.get('movement', 0) + first_turn_movement_bonus(self)
      self._feline_movement_start = entity_state.get('movement', 0)

  def _wearing_armor_or_shield(self):
    equipped = self.properties.get('equipped', [])
    if not equipped:
      return False
    try:
      equipments = self.session.load_all_equipments()
    except FileNotFoundError:
      return False
    for item_id in equipped:
      meta = equipments.get(item_id)
      if not meta:
        continue
      if meta.get('type') in ('armor', 'shield'):
        return True
    return False

  def max_hp(self):
    _max_hp = 0
    if self.class_feature('dwarven_toughness'):
      _max_hp = self.properties['max_hp'] + self.level()
    else:
      _max_hp = self.properties['max_hp']
    from natural20.utils.monster_traits import max_hp_reduction
    _max_hp = max(0, _max_hp - max_hp_reduction(self))
    if self.has_effect('hit_point_max_override'):
      return self.eval_effect('hit_point_max_override', { "max_hp" : _max_hp})

    # Stacked maximum-HP bonuses (Aid, natural20/spell/aid_spell.py).
    if self.has_effect('max_hp_bonus'):
      bonus = self.eval_effect('max_hp_bonus', {'stacked': True, 'value': 0}) or 0
      _max_hp = max(0, _max_hp + int(bonus))

    return _max_hp

  def melee_distance(self):
    if not self.properties.get('equipped', None):
      return 5

    max_range = 5
    for item in self.properties['equipped']:
      weapon_detail = self.session.load_weapon(item)
      if weapon_detail is None:
        continue
      if weapon_detail['type'] == 'melee_attack':
        max_range = max(max_range, weapon_detail['range'])

    return max_range

  def conversable(self):
    return True

  def armor_class(self):
    if _wild_shape.is_wild_shaped(self):
      beast = self._wild_shape_state.get('beast_props', {})
      ac = beast.get('default_ac')
      if ac is not None:
        return ac
    current_ac = self.equipped_ac()
    if self.has_effect('ac_override'):
      current_ac = self.eval_effect('ac_override', { "armor_class" : self.equipped_ac() })
  
    if self.has_effect('ac_bonus'):
      current_ac += self.eval_effect('ac_bonus', {'stacked': True}) or 0

    return current_ac

  def c_class(self):
    return self.properties['classes']
  
  def available_actions(self, session, battle, opportunity_attack=False, auto_target=True, map=None, **opts):
    if opts is None:
      opts = {}

    interact_only = opts.get('interact_only', False)
    except_interact = opts.get('except_interact', False)

    if self.unconscious():
      return []
    
    if battle and battle.current_turn() != self and not opportunity_attack:
      return []

    if opportunity_attack:
      from natural20.utils.reactive_spell import reactive_spell_actions
      reactive_spells = reactive_spell_actions(self, battle)
      if AttackAction.can(self, battle, { 'opportunity_attack': True }):
        return self._player_character_attack_actions(session, battle, opportunity_attack=True) + reactive_spells
      return reactive_spells

    # MotM Shell Defense: while withdrawn, the only action is a bonus action to emerge.
    if getattr(self, '_in_shell', False):
      if interact_only:
        return []
      if EmergenceAction.can(self, battle):
        return [EmergenceAction(session, self, 'shell_emerge')]
      return []

    action_list = []
    if map is None and battle is not None:
      map = battle.map_for(self)

    for action_type in self.ACTION_LIST:
      if interact_only and action_type != InteractAction:
        continue

      if except_interact and action_type == InteractAction:
        continue

      if action_type == AttackAction and _wild_shape.is_wild_shaped(self):
        action_list.extend(self._wild_shape_attack_actions(session, battle, auto_target=auto_target))
        continue

      if action_type.can(self, battle):
        if action_type == LookAction:
          action_list.append(LookAction(session, self, 'look'))
        elif action_type == AttackAction:
          if _wild_shape.is_wild_shaped(self):
            action_list = action_list + self._wild_shape_attack_actions(session, battle, auto_target=auto_target)
          else:
            action_list = action_list + self._player_character_attack_actions(session, battle, auto_target=auto_target)
        elif action_type == TwoWeaponAttackAction:
          if _wild_shape.is_wild_shaped(self):
            continue
          action_list = action_list + self._player_character_attack_actions(session, battle, second_weapon=True, auto_target=auto_target)
        elif action_type == DodgeAction:
          action_list.append(DodgeAction(session, self, 'dodge'))
        elif action_type == ReadyAction:
          action_list.append(ReadyAction(session, self, 'ready'))
        elif action_type in (MountAction, DismountAction, MountCommandAction):
          if not auto_target:
            action_list.append(action_type(session, self))
        elif action_type == DisengageAction:
          action_list.append(DisengageAction(session, self, 'disengage'))
        elif action_type == SecondWindAction:
          action_list.append(SecondWindAction(session, self, 'second_wind'))
        elif action_type == ExtinguishFlamesAction:
          if auto_target:
            action_list.extend(ExtinguishFlamesAction.options_for(session, self, battle))
          else:
            action_list.append(ExtinguishFlamesAction(session, self))
        elif action_type == LayOnHandsAction:
          action_list.append(LayOnHandsAction(session, self, 'lay_on_hands'))
        elif action_type == FirstAidAction:
          action_list.append(FirstAidAction(session, self, 'first_aid'))
        elif action_type == ActionSurgeAction:
          action_list.append(ActionSurgeAction(session, self, 'action_surge'))
        elif action_type == MartialArtsBonusAttackAction:
          base_action = MartialArtsBonusAttackAction(session, self, 'attack')
          if not auto_target:
            action_list.append(base_action)
          else:
            for target in battle.valid_targets_for(self, base_action, target_types=['enemies']):
              targeted = base_action.clone()
              targeted.target = target
              action_list.append(targeted)
        elif action_type == HewAttackAction:
          base_action = HewAttackAction(session, self, 'attack')
          base_action.using = HewAttackAction.pending_weapon(self, battle)
          if not auto_target:
            action_list.append(base_action)
          else:
            for target in battle.valid_targets_for(self, base_action, target_types=['enemies']):
              targeted = base_action.clone()
              targeted.target = target
              action_list.append(targeted)
        elif action_type == FlurryOfBlowsAction:
          base_action = FlurryOfBlowsAction(session, self, 'flurry_of_blows')
          if not auto_target:
            action_list.append(base_action)
          else:
            for target in battle.valid_targets_for(self, base_action, target_types=['enemies']):
              targeted = FlurryOfBlowsAction(session, self, 'flurry_of_blows')
              targeted.target = target
              targeted.second_target = target
              action_list.append(targeted)
        elif action_type == PatientDefenseAction:
          action_list.append(PatientDefenseAction(session, self, 'patient_defense'))
        elif action_type == BardicInspirationAction:
          if auto_target:
            action_list = action_list + autobuild(self.session, BardicInspirationAction, self, battle)
          else:
            action_list.append(BardicInspirationAction(session, self, 'bardic_inspiration'))
        elif action_type == WildShapeAction:
          action_list.append(WildShapeAction(session, self, 'wild_shape'))
        elif action_type == RevertWildShapeAction:
          action_list.append(RevertWildShapeAction(session, self, 'revert_wild_shape'))
        elif action_type == RageAction:
          action = RageAction(session, self, 'rage')
          action.as_bonus_action = True
          action_list.append(action)
        elif action_type == EndRageAction:
          action = EndRageAction(session, self, 'end_rage')
          action.as_bonus_action = True
          action_list.append(action)
        elif action_type == RecklessAttackAction:
          action_list.append(RecklessAttackAction(session, self, 'reckless_attack'))
        elif action_type == CreateSpellSlotAction:
          action_list.append(CreateSpellSlotAction(session, self, 'create_spell_slot'))
        elif action_type == StepOfTheWindAction:
          action_list.append(StepOfTheWindAction(session, self, 'step_of_the_wind', { 'mode': 'disengage' }))
          action_list.append(StepOfTheWindAction(session, self, 'step_of_the_wind', { 'mode': 'dash' }))
        elif action_type == FelineAgilityAction:
          action_list.append(FelineAgilityAction(session, self, 'feline_agility'))
        elif action_type == HideAction:
          action_list.append(HideAction(session, self, 'hide'))
        elif action_type == HideBonusAction:
          action_list.append(HideBonusAction(session, self, 'hide_bonus'))
        elif action_type == DashBonusAction:
          action = DashBonusAction(session, self, 'dash_bonus')
          action.as_bonus_action = True
          action_list.append(action)
        elif action_type == DashAction:
          action = DashAction(session, self, 'dash')
          action_list.append(action)
        elif action_type == HelpAction:
          action_list.append(HelpAction(session, self, 'help'))
        elif action_type == HelpBonusAction:
          action_list.append(HelpBonusAction(session, self, 'help_bonus'))
        elif action_type == FindFamiliarAction:
          action_list.append(FindFamiliarAction(session, self, 'dismiss_familiar'))
        elif action_type == SummonFamiliarAction:
          action_list.append(SummonFamiliarAction(session, self, 'summon_familiar'))
        elif action_type == MoveAction:
          if not battle or not auto_target:
            action_list.append(MoveAction(session, self, 'move'))
            continue

          # no map? we skip, must be a theater of the mind mode
          if map is None:
            continue

          cur_x, cur_y = map.position_of(self)
          for x_pos in range(-1, 2):
            for y_pos in range(-1, 2):
              if x_pos == 0 and y_pos == 0:
                continue
              # Prevent corner cutting on diagonals: both adjacent
              # orthogonals must be open. "Open" means terrain and objects
              # (walls); creatures are NOT walls — the SRD lets you pass
              # through any creature's square, so an ally, a downed ally or
              # a body beside a diagonal must not remove the option (issue
              # #6 item 47).
              if abs(x_pos) == 1 and abs(y_pos) == 1:
                adj1_ok = map.bidirectionally_passable(self, cur_x + x_pos, cur_y, (cur_x, cur_y), battle, allow_squeeze=False) and \
                          map.placeable(self, cur_x + x_pos, cur_y, battle, squeeze=False, ignore_creature_occupants=True)
                adj2_ok = map.bidirectionally_passable(self, cur_x, cur_y + y_pos, (cur_x, cur_y), battle, allow_squeeze=False) and \
                          map.placeable(self, cur_x, cur_y + y_pos, battle, squeeze=False, ignore_creature_occupants=True)
                if not (adj1_ok and adj2_ok):
                  continue
              if map.bidirectionally_passable(self, cur_x + x_pos, cur_y + y_pos, (cur_x, cur_y), battle, allow_squeeze=False) and map.placeable(self, cur_x + x_pos, cur_y + y_pos, battle, squeeze=False):
                chosen_path = [[cur_x, cur_y], [cur_x + x_pos, cur_y + y_pos]]
                actual_movement = compute_actual_moves(self, chosen_path, map, battle, self.available_movement(battle) // 5)
                if len(actual_movement.movement) > 1 and actual_movement.impediment is None:
                  # print(f"Adding move action {actual_movement.movement}")
                  move_action = MoveAction(session, self, 'move')
                  move_action.move_path = actual_movement.movement
                  action_list.append(move_action)
              else:
                # Step blocked only by creatures standing in the way:
                # offer the path that passes THROUGH the whole run of
                # occupied squares (allies, downed allies, corpses) and
                # ends beyond it, in straight and diagonal lines (SRD
                # "Move Around Other Creatures", issue #6 items 47/50 and
                # the Nov-23 follow-up about runs of two or more).
                end_square = pass_through_creature_run(
                    self, map, battle, cur_x, cur_y, x_pos, y_pos,
                    max(2, self.available_movement(battle) // map.feet_per_grid))
                if end_square:
                  through_path = [[cur_x, cur_y]]
                  walk_x, walk_y = cur_x, cur_y
                  while (walk_x, walk_y) != tuple(end_square):
                    walk_x, walk_y = walk_x + x_pos, walk_y + y_pos
                    through_path.append([walk_x, walk_y])
                  actual_movement = compute_actual_moves(self, through_path, map, battle, self.available_movement(battle) // 5)
                  if (len(actual_movement.movement) > 1
                          and actual_movement.impediment is None
                          and len(actual_movement.movement) == len(through_path)):
                    move_action = MoveAction(session, self, 'move')
                    move_action.move_path = actual_movement.movement
                    action_list.append(move_action)
        elif action_type == ProneAction:
          action = ProneAction(session, self, 'prone')
          action_list.append(action)
        elif action_type == StandAction:
          action = StandAction(session, self, 'stand')
          action_list.append(action)
        elif action_type == ShellDefenseAction:
          action = ShellDefenseAction(session, self, 'shell_defense')
          action_list.append(action)
        elif action_type == EmergenceAction:
          action = EmergenceAction(session, self, 'shell_emerge')
          action_list.append(action)
        elif action_type == DisengageBonusAction:
          action = DisengageBonusAction(session, self, 'disengage_bonus')
          action_list.append(action)
        elif action_type == ShoveAction:
          action_list.append(ShoveAction(session, self, 'shove'))
          action_list.append(PushAction(session, self, 'push'))
        elif action_type == GrappleAction:
          action = GrappleAction(session, self, 'grapple')
          action_list.append(action)
        elif action_type == DropGrappleAction:
          action = DropGrappleAction(session, self, 'drop_grapple')
          action_list.append(action)
        elif action_type == EscapeGrappleAction:
          action = EscapeGrappleAction(session, self, 'escape_grapple')
          action_list.append(action)
        elif action_type == SpellAction:
          if _wild_shape.is_wild_shaped(self):
            continue
          if auto_target:
            action_list = action_list + autobuild(self.session, SpellAction, self, battle)
          else:
            action_list.append(SpellAction(session, self, 'spell'))
        elif action_type == UseItemAction:
          if auto_target:
            action_list = action_list +  autobuild(self.session, UseItemAction, self, battle)
          else:
            action_list.append(UseItemAction(session, self, 'use_item'))
        elif action_type == InteractAction:
          if map:
            for objects in map.objects_near(self, battle):
              for interaction, details in objects.available_interactions(self, battle, admin=self.is_admin).items():
                action = InteractAction(session, self, 'interact', { "target": objects,
                                                                              "object_action": [interaction, details] })
                if details.get('disabled'):
                  action.disabled = True
                  action.disabled_reason = self.t(details['disabled_text'])

                action_list.append(action)
        elif action_type == FindFamiliarAction:
          action_list.append(FindFamiliarAction(session, self, 'dismiss_familiar'))
        elif action_type == MageHandAction:
          action_list.append(MageHandAction(session, self, 'mage_hand_command'))
        elif action_type == WitchBoltSustainAction:
          action_list.append(WitchBoltSustainAction(session, self, 'witch_bolt_sustain'))
        elif action_type == CallLightningBoltAction:
          if auto_target:
            action_list.extend(autobuild(session, CallLightningBoltAction, self, battle, map=map))
          else:
            action_list.append(CallLightningBoltAction(session, self, 'call_lightning_bolt'))
        elif action_type == AuraOfVitalityHealAction:
          if auto_target:
            action_list.extend(autobuild(session, AuraOfVitalityHealAction, self, battle, map=map))
          else:
            action_list.append(AuraOfVitalityHealAction(session, self, 'aura_of_vitality_heal'))
        elif action_type == SpeakAction:
          action_list.append(SpeakAction(session, self, 'speak'))
        elif action_type == PickpocketAction:
          action_list.append(PickpocketAction(session, self, 'pickpocket'))
        elif action_type == PickpocketBonusAction:
          action = PickpocketAction(session, self, 'pickpocket')
          action.as_bonus_action = True
          action_list.append(action)
        elif action_type == CloudsJauntAction:
          if auto_target and battle:
            action_list.extend(CloudsJauntAction.ai_options(session, self, battle, map))
          else:
            action_list.append(CloudsJauntAction(session, self, 'clouds_jaunt'))
        elif action_type == LargeFormAction:
          action_list.append(LargeFormAction(session, self, 'large_form'))
    # Phase 4: also consult the class-feature registry. Existing branches
    # above keep working; this is an additive opt-in extension point.
    try:
      from natural20.utils.class_feature_registry import collect_class_feature_actions
      action_list.extend(collect_class_feature_actions(session, self, battle))
    except Exception:
      pass
    from natural20.utils.polymorph import filter_actions
    return filter_actions(self, action_list)



  def _player_character_attack_actions(self, session, battle, opportunity_attack=False, second_weapon=False, auto_target=True):
    # check all equipped and create attack for each
    valid_weapon_types = ['melee_attack'] if opportunity_attack else ['ranged_attack', 'melee_attack']

    weapon_attacks = []

    for item in self.properties.get('equipped', []):
      weapon_detail = session.load_weapon(item)
      if weapon_detail is None:
        continue
      if weapon_detail['type'] not in valid_weapon_types:
        continue
      if 'ammo' in weapon_detail and not self.item_count(weapon_detail['ammo']) > 0:
        continue

      attack_class = AttackAction
      attack_type = 'attack'

      if second_weapon:
        ruleset = getattr(session, 'ruleset', None)
        light_ranged_ok = ruleset is not None and ruleset.two_weapon_fighting_model() == 'attack_action_light'
        if ('light' in weapon_detail.get('properties', [])
            and (weapon_detail['type'] == 'melee_attack' or light_ranged_ok)
            and TwoWeaponAttackAction.can(self, battle, { 'weapon': item })):
          attack_class = TwoWeaponAttackAction
          attack_type = 'two_weapon_attack'
        else:
          continue

      action = attack_class(session, self, attack_type)
      action.using = item
      weapon_attacks.append(action)

      if not opportunity_attack and weapon_detail.get('properties') and 'thrown' in weapon_detail.get('properties', []):
        action = attack_class(session, self, attack_type)
        action.using = item
        action.thrown = True
        weapon_attacks.append(action)

      # Weapon YAML ``alternate_modes: [<weapon id>]``: the same item can attack
      # with another weapon profile (a hoopak doubling as a sling).
      if not opportunity_attack and not second_weapon:
        for mode in weapon_detail.get('alternate_modes') or []:
          mode_detail = session.load_weapon(mode)
          if not mode_detail or mode_detail.get('type') not in valid_weapon_types:
            continue
          if 'ammo' in mode_detail and not self.item_count(mode_detail['ammo']) > 0:
            continue
          action = AttackAction(session, self, 'attack')
          action.using = mode
          weapon_attacks.append(action)

    # Equipping and Unequipping Weapons: draw a carried weapon, or stow a
    # held one after the attack (natural20/utils/weapon_swap.py).
    if not opportunity_attack and not second_weapon:
      from natural20.utils.weapon_swap import swap_attack_variants
      weapon_attacks += swap_attack_variants(self, session, battle, weapon_attacks, valid_weapon_types)

    if not second_weapon:
      unarmed_attack = AttackAction(session, self, 'attack')
      unarmed_attack.using = 'unarmed_attack'
      weapon_attacks.append(unarmed_attack)

    # Include draws and untargeted menus in the free-hand check.
    from natural20.utils.weapon_loading import ammunition_issue
    weapon_attacks = [a for a in weapon_attacks if not ammunition_issue(a)]

    # assign possible attack targets
    if battle and auto_target:
      final_attack_list = []
      for action in weapon_attacks:
        valid_targets = battle.valid_targets_for(self, action, target_types=["enemies"])
        for target in valid_targets:
          targeted_action = copy.copy(action)
          targeted_action.target = target
          final_attack_list.append(targeted_action)
      if not opportunity_attack:
        from natural20.utils.unseen_targets import blind_attack_variants
        final_attack_list += blind_attack_variants(battle, self, weapon_attacks)
    else:
      final_attack_list = weapon_attacks
    return final_attack_list

  def unarmed_strike_info(self):
    """Return a summary of this character's unarmed strike for the UI.

    Includes attack bonus, damage formula, damage type, range, and the
    governing ability. Honors the Monk class' Martial Arts feature
    (DEX in place of STR; martial arts die in place of base damage).
    """
    from natural20.weapons import damage_modifier
    weapon = self.session.load_weapon('unarmed_attack')
    if not weapon:
      return None
    attack_mod = self.attack_ability_mod(weapon)
    if self.proficient_with_weapon(weapon):
      attack_mod += self.proficiency_bonus()
    damage_roll = damage_modifier(self, weapon)

    ability = 'STR'
    if (
      getattr(self, 'class_feature', None) and self.class_feature('martial_arts')
      and getattr(self, 'is_monk_weapon', None) and self.is_monk_weapon(weapon)
      and self.dex_mod() > self.str_mod()
    ):
      ability = 'DEX'

    properties = []
    if getattr(self, 'class_feature', None) and self.class_feature('martial_arts'):
      properties.append('Martial Arts')
    if getattr(self, 'class_feature', None) and self.class_feature('cats_claws'):
      properties.append("Cat's Claws")
    damage_type = weapon.get('damage_type', 'bludgeoning')
    if getattr(self, 'class_feature', None) and self.class_feature('cats_claws'):
      damage_type = 'slashing'
    name = weapon.get('name', 'Unarmed Strike')
    if getattr(self, 'class_feature', None) and self.class_feature('cats_claws'):
      name = "Cat's Claws"
    return {
      'name': name,
      'attack_bonus': attack_mod,
      'damage': damage_roll,
      'damage_type': damage_type,
      'range': weapon.get('range', 5),
      'ability': ability,
      'properties': properties,
    }

  def _wild_shape_attack_actions(self, session, battle, opportunity_attack=False, auto_target=True):
    """Build attack actions sourced from the active beast statblock."""
    actions = []
    for npc_action in (getattr(self, 'npc_actions', None) or []):
      if not AttackAction.can(self, battle, {
        'npc_action': npc_action,
        'opportunity_attack': opportunity_attack,
      }):
        continue
      attack = WildShapeAttackAction(session, self, 'attack')
      attack.npc_action = npc_action
      actions.append(attack)
    if battle and auto_target:
      final = []
      for action in actions:
        for target in battle.valid_targets_for(self, action, target_types=['enemies']):
          targeted = action.clone()
          targeted.target = target
          final.append(targeted)
      if not opportunity_attack:
        from natural20.utils.unseen_targets import blind_attack_variants
        final += blind_attack_variants(battle, self, actions)
      return final
    return actions

  def clear_multiattack(self, battle):
    from natural20.utils.multiattack import Multiattack
    Multiattack.clear_multiattack(self, battle)

  def is_wild_shaped(self):
    return _wild_shape.is_wild_shaped(self)

  def wild_shape_form(self):
    return _wild_shape.current_form(self)

  def after_death(self):
      pass

  def token_image_transform(self):
      if self.dead():
          return "transform: rotate(180deg) scale(0.5); filter: brightness(50%) sepia(100%) hue-rotate(180deg); opacity: 0.5; "
      return None

  def placeable(self):
    if not self.dead():
      return False
    return True
  
  def use(self, entity, result, session=None):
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

  def domain_spell_ids(self):
    """Cleric divine domain spells unlocked at the current cleric level."""
    domain = self.properties.get('divine_domain')
    cleric_props = self.class_properties.get('cleric') if hasattr(self, 'class_properties') else None
    if not domain or not cleric_props:
      return []
    domain_spells_by_level = (cleric_props.get('divine_domain_spell_list', {}) or {}).get(domain, {}) or {}
    cleric_level = self.properties.get('classes', {}).get('cleric', 0)
    unlocked = []
    for lvl_key, spells in domain_spells_by_level.items():
      try:
        required_level = int(str(lvl_key).split('_')[-1])
      except (ValueError, TypeError):
        continue
      # Domain spells become available at the cleric levels listed (1, 3, 5, 7, 9).
      if cleric_level < required_level:
        continue
      unlocked.extend(s for s in (spells or []) if s not in unlocked)
    return unlocked

  def spell_list_classes_for(self, spell):
    """Domain spells count as cleric spells even when the SRD lists them for other classes."""
    keys = super().spell_list_classes_for(spell)
    spell_id = (spell or {}).get('id')
    if spell_id and 'cleric' not in keys and spell_id in self.domain_spell_ids():
      keys.append('cleric')
    if spell_id:
      for klass in self.class_properties.keys():
        if klass not in keys and spell_id in self.data_class_spell_list(klass):
          keys.append(klass)
      # Sheet ``class_spells: {warlock: [...]}``: spells from other lists that
      # count as that class's spells (Pact of the Tome, Magical Secrets).
      for klass, spell_ids in (self.properties.get('class_spells') or {}).items():
        klass = str(klass).lower()
        if klass not in keys and klass in self.class_properties and spell_id in (spell_ids or []):
          keys.append(klass)
    return keys

  def prepared_spells(self):
    base = list(self.properties.get('cantrips', []) + self.properties.get('prepared_spells', []))
    for spell in self.domain_spell_ids():
      if spell in base:
        continue
      # Only merge spells the session knows about so non-comprehensive
      # spell catalogues (e.g. test fixtures) don't break spell listing.
      try:
        details = self.session.load_spell(spell) if hasattr(self, 'session') and self.session is not None else None
      except Exception:
        details = None
      if details is None:
        continue
      base.append(spell)

    from natural20.utils.class_mechanics import extra_prepared_spells
    for spell in extra_prepared_spells(self):
      if spell not in base:
        base.append(spell)

    # Auto-merge Eldritch Knight spells (Fighter martial archetype)
    martial_archetype = self.properties.get('martial_archetype')
    if martial_archetype == 'eldritch_knight':
      # Add cantrips from properties (Eldritch Knight cantrips)
      ek_cantrips = self.properties.get('cantrips', [])
      for spell in ek_cantrips:
        if spell not in base:
          base.append(spell)
      # Add known spells from properties
      ek_spells = self.properties.get('prepared_spells', [])
      for spell in ek_spells:
        if spell not in base:
          base.append(spell)
      # Also check spells_known and cantrips_known if set dynamically
      ek_dynamic_spells = getattr(self, 'spells_known', [])
      for spell in ek_dynamic_spells:
        if spell not in base:
          base.append(spell)
      ek_dynamic_cantrips = getattr(self, 'cantrips_known', [])
      for spell in ek_dynamic_cantrips:
        if spell not in base:
          base.append(spell)

    return base

  # Consumes a character's spell slot
  def consume_spell_slot(self, level, character_class=None, qty=1):
    if character_class is None:
      character_class = list(self.spell_slots.keys())[0]

    if level <= 0:
      return

    slots = self.spell_slots.get(character_class, {})
    if not slots:
      return

    target_level = level if slots.get(level, 0) >= qty else self.next_spell_slot_level(character_class, level)
    if target_level is None:
      return

    self.spell_slots[character_class][target_level] = max(self.spell_slots[character_class][target_level] - qty, 0)

  def class_feature(self, feature):
    form = getattr(self, '_wild_shape_state', None)
    if form and form.get('source') == 'polymorph':
      # Polymorph replaces all game statistics: only the beast's traits apply.
      return feature in (self.properties.get('attributes') or [])
    if feature in self.properties.get('class_features', []):
      return True
    if feature in self.properties.get('attributes', []):
      return True
    if feature in self.properties.get('feats', []):
      return True
    if self._race_feature_level_ok(feature):
      if feature in self.race_properties.get('race_features', []):
        return True
      if self.subrace() and feature in self.race_properties.get('subrace', {}).get(self.subrace(), {}).get('class_features', []):
        return True
      if self.subrace() and feature in self.race_properties.get('subrace', {}).get(self.subrace(), {}).get('race_features', []):
        return True

    if self.data_class_has_feature(feature):
      return True

    for klass, properties in self.class_properties.items():
      if feature in properties.get('class_features', []):
        return True

      # Class YAML ``feature_choices: [eldritch_invocations]``: the sheet list
      # under that key holds picked options that count as class features.
      for choice_key in properties.get('feature_choices') or []:
        if feature in (self.properties.get(choice_key) or []):
          return True

      progression = properties.get('progression') or {}
      class_level = self.properties.get('classes', {}).get(klass, self.level())
      for level in range(1, class_level + 1):
        h_features = (progression.get(f"level_{level}") or {"class_features": []}).get('class_features', [])
        if feature in  h_features:
          return True

      subclass_feature_fields = {
        'rogue': ('roguish_archetype', 'roguish_archetype_features'),
        'wizard': ('arcane_tradition', 'arcane_tradition_features'),
        'fighter': ('martial_archetype', 'martial_archetypes'),
        'paladin': ('sacred_oath', 'sacred_oaths'),
        'ranger': ('ranger_archetype', 'ranger_archetypes'),
      }
      subclass_field, feature_field = subclass_feature_fields.get(klass, (None, None))
      subclass = self.properties.get(subclass_field) if subclass_field else None
      if subclass:
        subclass_features = (properties.get(feature_field, {}) or {}).get(subclass, {}) or {}
        for level in range(1, class_level + 1):
          if feature in (subclass_features.get(f"level_{level}") or []):
            return True

    # Cleric divine domain features (gated by cleric level)
    domain = self.properties.get('divine_domain')
    cleric_props = self.class_properties.get('cleric') if hasattr(self, 'class_properties') else None
    if domain and cleric_props:
      domain_features = (cleric_props.get('divine_domain_features', {}) or {}).get(domain, {}) or {}
      cleric_level = self.properties.get('classes', {}).get('cleric', 0)
      for lvl_key, feats in domain_features.items():
        try:
          required_level = int(str(lvl_key).split('_')[-1])
        except (ValueError, TypeError):
          continue
        if cleric_level < required_level:
          continue
        if feature in (feats or []):
          return True

    return False

  def proficient_with_weapon(self, weapon):
    if isinstance(weapon, str):
      weapon = self.session.load_thing(weapon)

    all_weapon_proficiencies = self.weapon_proficiencies()

    if weapon['name'].lower() in all_weapon_proficiencies:
      return True

    proficiency_type = weapon.get('proficiency_type', [])

    # if weapon in DnD 5e does not list any required proficiency, then it is considered a simple weapon
    if len(proficiency_type) == 0:
      return True

    return any(prof in proficiency_type for prof in all_weapon_proficiencies)

  def weapon_proficiencies(self):
    class_profs = []
    for p in self.class_properties.values():
      if 'weapon_proficiencies' in p:
        class_profs += p['weapon_proficiencies']
    race_profs = list(self.race_properties.get('weapon_proficiencies', []) or [])
    subrace = self.subrace()
    if subrace:
      race_profs += list(
        (self.race_properties.get('subrace', {}) or {}).get(subrace, {}).get('weapon_proficiencies', []) or []
      )
    return self._proficiency_list(
      class_profs,
      self.properties.get('weapon_proficiencies'),
      race_profs,
    )

  def tool_proficiencies(self):
    class_tools = []
    for p in self.class_properties.values():
      class_tools += list(p.get('tool_proficiencies') or [])
    race_tools = list(self.race_properties.get('tool_proficiencies') or [])
    choice = int(self.race_properties.get('tool_proficiencies_choice') or 0)
    subrace = self.subrace()
    if subrace:
      sub = (self.race_properties.get('subrace', {}) or {}).get(subrace, {}) or {}
      race_tools += list(sub.get('tool_proficiencies') or [])
      choice = int(sub.get('tool_proficiencies_choice') or choice or 0)
    granted_race_tools = [] if choice else race_tools
    return self._proficiency_list(
      class_tools,
      self.properties.get('tool_proficiencies'),
      self.properties.get('tools'),
      granted_race_tools,
    )


  def _proficiency_bonus_table(self):
    return [2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 6, 6, 6, 6]
  

  def proficiency_bonus(self):
    from natural20.utils.item_mechanics import item_proficiency_bonus
    return self._proficiency_bonus_table()[self.level() - 1] + item_proficiency_bonus(self)
  
  def proficient(self, prof):
    if any(prof in c.get('proficiencies', []) for c in self.class_properties.values()):
      return True
    if any(prof in [f"{f}_save" for f in c.get('saving_throw_proficiencies', [])] for c in self.class_properties.values()):
      return True
    if self.race_properties.get('skills') and prof in self.race_properties['skills']:
      return True
    if prof in self.weapon_proficiencies():
      return True
    # Background tool proficiencies
    if self.background and prof in self.background.tool_proficiencies:
      return True
    if prof in self.properties.get('tool_proficiencies', []):
      return True

    return super().proficient(prof)

  def _equipped_item_meta(self, name):
    """Armor/shield/accessory definition for an equipped item (magic items win)."""
    try:
      magic = self.session.load_magic_item(name)
    except Exception:
      magic = None
    meta = magic
    if meta is None:
      try:
        meta = self.session.load_equipment(name)
      except Exception:
        meta = None
    if meta is None:
      return None
    from natural20.utils.class_mechanics import enhancement_bonus
    bonus = enhancement_bonus(self, dict(meta, _inventory_key=name))
    if bonus:
      meta = dict(meta)
      meta['magic_bonus'] = int(meta.get('magic_bonus', 0) or 0) + bonus
    return meta

  def equipped_ac(self):
    from natural20.utils.item_mechanics import effective_item_meta
    equipped = self.properties.get('equipped', [])
    all_items = {}
    for e in equipped:
      meta = self._equipped_item_meta(e)
      if meta is not None:
        all_items[e] = effective_item_meta(self, meta, e)
    equipped_meta = [all_items[e] for e in equipped if e in all_items]
    # Reverse to prefer last-equipped armor/shield (most recently equipped wins)
    armor = next((equipment for equipment in reversed(equipped_meta) if equipment['type'] == 'armor'), None)
    shield = next((equipment for equipment in reversed(equipped_meta) if equipment['type'] == 'shield'), None)

    # A shield's AC bonus. ``bonus_ac`` is the canonical item key (see the
    # bundled ``shield``); ``ac_bonus`` is accepted as an alias so a
    # campaign-authored magic shield can't break the AC math or the sheets.
    shield_ac = 0 if shield is None else (
        shield.get('bonus_ac', shield.get('ac_bonus', 0)) + shield.get('magic_bonus', 0))

    # Collect magic AC bonus from accessories (Ring of Protection, Cloak of Protection, etc.)
    from natural20.utils.item_mechanics import is_attuned
    accessory_ac_bonus = 0
    for e in equipped:
      item = all_items.get(e)
      if item and item.get('type') == 'accessory' and item.get('magic_bonus', 0) and is_attuned(self, e, item):
        accessory_ac_bonus += item.get('magic_bonus', 0)

    # Tortle - Natural Armor (5e SRD): base AC 17, DEX modifier doesn't
    # affect this number.  Tortles can't wear light, medium, or heavy armor,
    # but can apply a shield's bonus as normal.
    if self.class_feature('natural_armor'):
      shell_bonus = 4 if getattr(self, '_in_shell', False) else 0
      base_ac = 17 + shell_bonus
      return base_ac + shield_ac + accessory_ac_bonus

    # Monk - Unarmored Defense (5e SRD): while wearing no armor and no
    # shield, AC = 10 + DEX modifier + WIS modifier.
    if armor is None and shield is None and self.class_feature('unarmored_defense_monk'):
      return 10 + self.dex_mod() + self.wis_mod() + accessory_ac_bonus

    # Barbarian - Unarmored Defense (5e SRD): while wearing no armor,
    # AC = 10 + DEX modifier + CON modifier.  A shield is allowed and
    # adds its AC bonus on top.
    if armor is None and self.class_feature('unarmored_defense_barbarian'):
      return 10 + self.dex_mod() + self.con_mod() + shield_ac + accessory_ac_bonus

    if armor is None:
      armor_ac = 10 + self.dex_mod()
    else:
      dex_cap = armor.get('mod_cap')
      if dex_cap is None:
        dex_cap = {'heavy': 0, 'medium': 2}.get(armor.get('subtype'))
        if dex_cap == 2 and self.class_feature('medium_armor_master'):
          dex_cap = 3
      dex_bonus = self.dex_mod() if dex_cap is None else min(self.dex_mod(), dex_cap)
      armor_ac = armor['ac'] + armor.get('magic_bonus', 0) + dex_bonus + (1 if self.class_feature('defense') else 0)

    return armor_ac + shield_ac + accessory_ac_bonus

  def any_class_feature(self, features):
    return any(self.class_feature(f) for f in features)
  
  def darkvision(self, distance):
    if super().darkvision(distance):
      return True

    from natural20.utils.class_mechanics import class_darkvision
    range_ft = class_darkvision(self, self.race_properties.get('darkvision') or 0)
    return bool(range_ft and range_ft >= distance)

  def get_draconic_ancestry(self):
    """Return the draconic ancestry key for this character (Dragonborn only).
    
    Returns the ancestry key (e.g. 'red', 'blue', 'brass') or None.
    """
    return getattr(self, '_draconic_ancestry', None)

  def get_draconic_ancestry_info(self, ancestry_key=None):
    """Return the draconic ancestry config dict for the given key.
    
    Looks up the ancestry in race_properties['draconic_ancestries'].
    Returns None if not a dragonborn or ancestry not found.
    """
    if ancestry_key is None:
      ancestry_key = self.get_draconic_ancestry()
    if not ancestry_key:
      return None
    return self.race_properties.get('draconic_ancestries', {}).get(ancestry_key)

  def next_spell_slot_level(self, character_class, minimum_level):
    if minimum_level <= 0:
      return 0

    slots = self.spell_slots.get(character_class, {})
    if not slots:
      return None

    max_slot_level = max(slots.keys()) if slots else 0
    for slot_level in range(max(1, minimum_level), max_slot_level + 1):
      if slots.get(slot_level, 0) > 0:
        return slot_level

    return None

  def spell_slots_count(self, level=None, character_class=None):
    if character_class not in self.spell_slots:
      if character_class is None:
        character_class = list(self.spell_slots.keys())
      else:
        return 0

    if isinstance(character_class, str):
      slots = self.spell_slots[character_class]
      return slots.get(level, 0) if level else sum(slots.values())

    total = 0
    for klass in character_class:
      slots = self.spell_slots[klass]
      total += slots.get(level, 0) if level else sum(slots.values())
    return total


  # Returns the number of spell slots
  # @param level [Integer]
  # @return [Integer]
  def max_spell_slots(self, level, character_class=None):
    if character_class is None:
      character_class = list(self.spell_slots.keys())[0]

    if hasattr(self, f"max_slots_for_{character_class}"):
      return getattr(self, f"max_slots_for_{character_class}")(level)
    if self.is_data_driven_class(character_class):
      return self.max_slots_for_data_class(character_class, level)

    return 0
  
  def available_spells(self, battle, touch=False):
    spell_list = self.spell_list(battle, touch)
    return [k for k, v in spell_list.items() if not v['disabled']]
  
  def available_spells_per_level(self, battle):
    spell_list = self.spell_list(battle)
    spell_per_level = [[],[],[],[],[],[],[],[],[]]
    for spell, details in spell_list.items():
      spell_per_level[details['level']].append((spell, details))

    return enumerate(spell_per_level)

  def languages(self):
    class_languages = []
    for prop in self.class_properties.values():
      class_languages += prop.get('languages', [])

    racial_languages = self.race_properties.get('languages', [])

    return sorted(set(super().languages() + class_languages + racial_languages))

  def languages_understood(self):
    class_languages = []
    for prop in self.class_properties.values():
      class_languages += prop.get('languages', [])

    racial_languages = self.race_properties.get('languages', [])

    return sorted(set(super().languages_understood() + class_languages + racial_languages))
  
  def passive_investigation(self):
    return 10 + self.int_mod() + self.investigation_proficiency()

  def passive_insight(self):
    return 10 + self.wis_mod() + self.insight_proficiency()
  
  def passive_perception(self):
    # Same modifiers as a Perception check (expertise, Jack of All Trades).
    try:
      return 10 + self.perception_mod()
    except Exception:
      return 10 + self.wis_mod() + self.perception_proficiency()
  
  def investigation_proficiency(self):
    return self.proficiency_bonus() if self.investigation_proficient() else 0
  
  def insight_proficiency(self):
    return self.proficiency_bonus() if self.insight_proficient() else 0
  
  def perception_proficiency(self):
    return self.proficiency_bonus() if self.perception_proficient() else 0

  # ── Journal ────────────────────────────────────────────────────────────
  def add_journal_entry(self, text, kind='note', title=None, source=None,
                        map_name=None, tags=None, timestamp=None, read=None,
                        seed_id=None):
    """Append an entry to this character's journal.

    Returns the stored entry dict. ``kind`` is a free-form category such as
    ``'note'`` (player-authored), ``'narration'`` (auto-captured), or
    ``'dm'`` (added on behalf of the DM). Duplicate consecutive narration
    entries with identical ``(kind, text, source)`` are de-duplicated to
    keep the log readable when a narration fires for several PCs at once.
    """
    if not isinstance(text, str):
      text = str(text or '')
    text = text.strip()
    if not text:
      return None
    if not isinstance(self.journal, list):
      self.journal = []
    if kind == 'narration' and self.journal:
      last = self.journal[-1]
      if (last.get('kind') == 'narration'
          and last.get('text') == text
          and last.get('source') == source):
        return last
    if read is None:
      read = kind in ('note', 'chat') and source not in (
        None, 'character_yaml', 'npc_yaml', 'narration',
      )
    entry = {
      'id': str(uuid.uuid4()),
      'ts': timestamp or datetime.now(timezone.utc).isoformat(),
      'kind': kind,
      'title': title,
      'text': text,
      'source': source,
      'map_name': map_name,
      'tags': list(tags) if tags else [],
      'read': bool(read),
    }
    if seed_id:
      entry['seed_id'] = seed_id
    self.journal.append(entry)
    return entry

  @staticmethod
  def journal_entry_is_read(entry):
    if not isinstance(entry, dict):
      return True
    return entry.get('read', True)

  def unread_journal_count(self):
    return sum(
      1 for entry in (self.journal or [])
      if not self.journal_entry_is_read(entry)
    )

  def mark_journal_read(self, entry_ids=None):
    """Mark journal entries read. Returns the number newly marked."""
    if not isinstance(self.journal, list):
      return 0
    targets = set(entry_ids) if entry_ids else None
    marked = 0
    for entry in self.journal:
      if targets is not None and entry.get('id') not in targets:
        continue
      if not self.journal_entry_is_read(entry):
        entry['read'] = True
        marked += 1
    return marked

  def seed_initial_journal_from_properties(self):
    """Append YAML-defined journal entries once per seed id."""
    raw = self.properties.get('journal') or self.properties.get('initial_journal')
    if not raw:
      return []
    if not isinstance(raw, list):
      raw = [raw]
    existing_seeds = {
      entry.get('seed_id') for entry in (self.journal or []) if entry.get('seed_id')
    }
    added = []
    for idx, item in enumerate(raw):
      if isinstance(item, str):
        item = {'text': item, 'kind': 'quest'}
      if not isinstance(item, dict):
        continue
      text = str(item.get('text') or '').strip()
      if not text:
        continue
      seed_id = item.get('seed_id') or item.get('seed') or item.get('id') or f'yaml:{idx}'
      if seed_id in existing_seeds:
        continue
      tags = list(item.get('tags') or [])
      if 'hook' not in tags:
        tags.append('hook')
      entry = self.add_journal_entry(
        text,
        kind=item.get('kind') or 'quest',
        title=item.get('title'),
        source=item.get('source') or 'character_yaml',
        map_name=item.get('map_name'),
        tags=tags,
        timestamp=item.get('ts'),
        read=item.get('read', False),
        seed_id=seed_id,
      )
      if entry:
        added.append(entry)
        existing_seeds.add(seed_id)
    return added

  def search_journal(self, query=None, kind=None, limit=None):
    """Return journal entries matching ``query`` (case-insensitive
    substring across title/text/tags). When ``query`` is empty the full
    list is returned in chronological order. ``limit`` truncates the
    most-recent N entries when supplied.
    """
    entries = list(self.journal or [])
    if kind:
      entries = [e for e in entries if e.get('kind') == kind]
    if query:
      needle = query.strip().lower()
      if needle:
        def _matches(entry):
          for field in ('title', 'text'):
            value = entry.get(field) or ''
            if needle in value.lower():
              return True
          for tag in entry.get('tags') or []:
            if needle in str(tag).lower():
              return True
          return False
        entries = [e for e in entries if _matches(e)]
    if limit is not None and limit > 0:
      entries = entries[-int(limit):]
    return entries

  def remove_journal_entry(self, entry_id):
    """Delete the entry with the matching id. Returns ``True`` on success."""
    if not entry_id or not isinstance(self.journal, list):
      return False
    before = len(self.journal)
    self.journal = [e for e in self.journal if e.get('id') != entry_id]
    return len(self.journal) != before

  def to_dict(self):
    # Store entity refs in effect descriptors (both ``source`` and ``target``)
    # as uid strings via the Entity dump helpers. Live objects make a
    # self-linked entity (e.g. self-cast Mirror Image) serialize as a node
    # aliasing itself, which PyYAML cannot reconstruct on load.
    _serialized_casted_effects = self._dump_casted_effects()
    _serialized_effects = self._dump_effects()


    # Per-class mutable resources that should round-trip
    class_resources = {}
    for attr in (
      'arcane_recovery',
      'second_wind_count',
      'lay_on_hands_count',
      'lay_on_hands_max_pool',
      'divine_sense_count',
      'divine_sense_max_count',
      'channel_divinity_count',
      'channel_divinity_max',
      'ki_count',
      'max_ki',
      'bardic_inspiration_count',
      'bardic_inspiration_max',
      'wild_shape_count',
      'wild_shape_max',
      'rage_count',
      'rage_max',
      'raging',
      'rage_rounds_remaining',
      'reckless_attack_active',
      'relentless_endurance_used',
      'feline_agility_used',
      'breath_weapon_used',
    ):
      if hasattr(self, attr):
        class_resources[attr] = getattr(self, attr)

    # If wild-shaped, scrub the overlay from the persisted properties so
    # the humanoid form is what gets re-instantiated by from_dict.
    persisted_properties = _wild_shape.scrub_properties_for_serialization(
      self.properties, getattr(self, '_wild_shape_state', None))

    base_dict = {
      'session': self.session,
      'name': self.name,
      'classes': self.c_class(),
      'hp': self.attributes['hp'],
      'type': 'pc',
      'properties': persisted_properties,
      'inventory': self.inventory,
      'entity_uid': self.entity_uid,
      'group': self.group,
      'effects': _serialized_effects,
      'casted_effects': _serialized_casted_effects,
      'statuses': self.statuses,
      'perception_results': self.perception_results,
      # 'entity_event_hooks': self.entity_event_hooks,
      'concentration': self.concentration,
      'death_fails': self.death_fails,
      'death_saves': self.death_saves,
      'hidden_stealth': self.hidden_stealth,
      '_temp_hp': self._temp_hp,
      'spell_slots': {k: dict(v) for k, v in self.spell_slots.items()},
      '_current_hit_die': dict(self._current_hit_die),
      'class_resources': class_resources,
      'resources': {name: pool.to_dict() for name, pool in (getattr(self, 'resources', None) or {}).items()},
      '_wild_shape_state': copy.deepcopy(getattr(self, '_wild_shape_state', None)),
      'npc_actions': copy.deepcopy(getattr(self, 'npc_actions', None) or []),
      'journal': copy.deepcopy(getattr(self, 'journal', []) or []),
      '_in_shell': getattr(self, '_in_shell', False),
      # Hover state for flyers (docs/ELEVATION.md).
      'flying': bool(self.flying),
      'altitude_ft': float(getattr(self, 'altitude_ft', 0.0) or 0.0),
    }
    from natural20.weapon_mastery import mastery_state_to_dict
    base_dict.update(mastery_state_to_dict(self))
    return base_dict

  def from_dict(data):
    properties = data['properties']
    player_character = PlayerCharacter(data['session'], properties=properties, name=data['name'])
    player_character.entity_uid = data['entity_uid']
    player_character.attributes['hp'] = data['hp']
    player_character.inventory = data['inventory']
    player_character.effects = data['effects']
    player_character.casted_effects = data['casted_effects']
    player_character.statuses = data['statuses']
    player_character.perception_results = data['perception_results']
    player_character.group = properties.get('group', 'a')
    # player_character.entity_event_hooks = data['entity_event_hooks']
    player_character.death_fails = data.get('death_fails', 0)
    player_character.death_saves = data.get('death_saves', 0)
    player_character.concentration = data['concentration']
    player_character.hidden_stealth = data['hidden_stealth']
    player_character._temp_hp = data['_temp_hp']
    if 'spell_slots' in data:
      player_character.spell_slots = {k: dict(v) for k, v in data['spell_slots'].items()}
    if '_current_hit_die' in data:
      player_character._current_hit_die = dict(data['_current_hit_die'])
    for attr, value in (data.get('class_resources') or {}).items():
      setattr(player_character, attr, value)
    # Phase 4: rehydrate ResourcePool entries.
    if data.get('resources'):
      from natural20.resource_pool import ResourcePool
      player_character.resources = {
        name: ResourcePool.from_dict(pdata)
        for name, pdata in data['resources'].items()
      }
    if data.get('_wild_shape_state') is not None:
      player_character._wild_shape_state = data['_wild_shape_state']
      _wild_shape.reapply_after_load(player_character)
      # Re-set HP from persisted value (overlay set it to beast max).
      player_character.attributes['hp'] = data['hp']
    if data.get('npc_actions'):
      player_character.npc_actions = data['npc_actions']
    if data.get('journal') is not None:
      player_character.journal = list(data['journal'] or [])
    else:
      player_character.journal = []
    player_character.seed_initial_journal_from_properties()
    # Tortle shell state
    player_character._in_shell = data.get('_in_shell', False)
    # Hover state for flyers: only keep the flag if the creature can still
    # fly (an expired Fly spell's effect is gone; land instead of floating).
    player_character.altitude_ft = float(data.get('altitude_ft') or 0.0)
    if data.get('flying') and player_character.fly_speed():
        player_character.flying = True
    else:
        player_character.flying = False
        player_character.altitude_ft = 0.0
    from natural20.weapon_mastery import mastery_state_from_dict
    mastery_state_from_dict(player_character, data)
    return player_character