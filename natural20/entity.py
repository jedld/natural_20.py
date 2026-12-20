from natural20.die_roll import DieRoll
from natural20.exceptions import GameLoopControl
from natural20 import undo as _undo
import math
import pdb
import re
from natural20.event_manager import EventManager
from natural20.evaluator.entity_state_evaluator import EntityStateEvaluator
from typing import List, Tuple
from natural20.concern.notable import Notable
from natural20.concern.generic_event_handler import GenericEventHandler
from natural20.spell.effects.protection_effect import ProtectionEffect
import uuid
from contextlib import nullcontext
from natural20.utils.conversation import delivered_conversations
from natural20.utils.gibberish import gibberish
from natural20.utils.language_comprehension import understands_language, understands_language_for_languages
from natural20.utils.contextual_sound import build_contextual_sound
import i18n
import logging

logger = logging.getLogger(__name__)

# Consequences of a blow, dispatched after the damage event that caused them.
DAMAGE_FOLLOWUP_EVENTS = ('unconscious', 'died', 'death_fail', 'relentless_endurance',
                          'concentration_check', 'concentration_end', 'legendary_resistance')

class Entity(EntityStateEvaluator, Notable):

    ATTRIBUTE_TYPES = ['strength', 'dexterity', 'constitution', 'intelligence', 'wisdom', 'charisma']
    ATTRIBUTE_TYPES_ABBV = ['str', 'dex', 'con', 'int', 'wis', 'cha']

    ALL_SKILLS = ['acrobatics', 'animal_handling', 'arcana', 'athletics', 'deception', 'history',
                  'insight', 'intimidation', 'investigation', 'medicine', 'nature', 'perception',
                  'performance', 'persuasion', 'religion', 'sleight_of_hand', 'stealth', 'survival']

    SKILL_AND_ABILITY_MAP = {
        'dex': ['acrobatics', 'sleight_of_hand', 'stealth'],
        'wis': ['animal_handling', 'insight', 'medicine', 'perception', 'survival'],
        'int': ['arcana', 'history', 'investigation', 'nature', 'religion'],
        'con': [],
        'str': ['athletics'],
        'cha': ['deception', 'intimidation', 'performance', 'persuasion']
    }

    def __init__(self, name, description, attributes = None, event_manager = None):
        if attributes is None:
            attributes = {}
        if event_manager is None:
            event_manager = EventManager()
        self.name = name
        self._description = description
        self.attributes = attributes
        self.statuses = []
        self.ability_scores = {}
        self.entity_event_hooks = {}
        self.effects = {}
        self.grapples = []
        self.grappling = []
        # flying / altitude_ft are properties that snapshot themselves into
        # the open undo transaction (see the properties defined below); the
        # backing values are stored in _flying / _altitude_ft.
        self._flying = False
        self._altitude_ft = 0.0
        self.casted_effects = []
        self.death_fails = 0
        self.death_saves = 0
        self.hidden_stealth = None
        self._temp_hp = 0
        self._temp_hp_source = None
        self.event_handlers = {}
        self.event_manager = event_manager
        self.concentration = None
        self.is_concealed = False
        self.is_secret = False
        self.is_admin = False
        self.perception_results = {}
        self.buttons = {}
        self.entity_uid = uuid.uuid4()
        self.is_passive = False
        self.group = None
        self.activated = False
        self.dialogue = []
        self.condition_immunities = []
        self.damage_vulnerabilities = []
        self.damage_resistances = []
        self.damage_immunities = []
        self.inspiration = False
        self.pocket_dimension = []
        self.equipped_effects = {}
        self.help_actions = {}
        self.conversation_buffer = []
        self.memory_buffer = []
        self.battle_music = None
        self.helping_with = set()
        self.check_results = {}
        self.owner = None
        self.targettable = True
        self.conversation_controller = None
        self.dialog = False
        # Phase 3 modifier registry. Each entry is a dict with keys:
        # ``kind``, ``source``, ``value``, ``advantage``, ``disadvantage``,
        # ``condition``. ``value`` may be an int, a dice string, or a
        # callable ``(entity, context) -> int | str | None``.
        self._modifiers = []
        # Phase 4: opt-in resource pools keyed by name. Existing
        # per-attribute counters (second_wind_count, wild_shape_count,
        # rage_count, …) keep working untouched; this dict is purely
        # additive.
        self.resources = {}
        # Attach methods dynamically
        for ability, skills in self.SKILL_AND_ABILITY_MAP.items():
            for skill in skills:
                setattr(self, f"{skill}_mod", self.make_skill_mod_function(skill, ability))
                setattr(self, f"{skill}_check", self.make_skill_check_function(skill))
        # Journal-aware containers for the takeback system (natural20.undo).
        _undo.instrument_entity(self)

    def backstory(self):
        return self.properties.get('backstory', '')

    _SHEET_HIDDEN_CONDITIONS = frozenset({'squeezed'})

    _AURA_WARDED_CONDITIONS = frozenset({'charmed', 'frightened'})

    def immune_to_condition(self, condition, source=None):
        if condition in self.condition_immunities:
            return True
        if condition in self.equipped_item_list('condition_immunities'):
            return True
        from natural20.utils.class_mechanics import class_condition_immunities
        if condition in class_condition_immunities(self):
            return True
        if self.has_effect('condition_immunity') and \
                condition in (self.eval_effect('condition_immunity', {
                    'stacked': True, 'value': [], 'source': source,
                }) or []):
            return True
        if condition in self._AURA_WARDED_CONDITIONS:
            from natural20.utils.auras import aura_condition_immunity
            return aura_condition_immunity(self, condition)
        return False

    def has_inspiration(self) -> bool:
        """True when the creature has Inspiration (2014) or Heroic Inspiration (2024)."""
        props = getattr(self, 'properties', None)
        if isinstance(props, dict):
            if props.get('inspiration') or props.get('heroic_inspiration'):
                return True
            if 'inspiration' in props:
                return False
        return bool(getattr(self, 'inspiration', False))

    def set_inspiration(self, value: bool) -> bool:
        """Grant or clear the Inspiration / Heroic Inspiration token."""
        _undo.save_attrs(self, 'inspiration')
        flag = bool(value)
        had = self.has_inspiration()
        self.inspiration = flag
        props = getattr(self, 'properties', None)
        if isinstance(props, dict):
            props['inspiration'] = flag
            if 'heroic_inspiration' in props:
                props['heroic_inspiration'] = flag
        if flag != had:
            event_manager = getattr(self, 'event_manager', None)
            if event_manager is not None:
                try:
                    event_manager.received_event({
                        'source': self,
                        'event': 'inspiration_granted' if flag else 'inspiration_used',
                        'label': self.inspiration_label(),
                    })
                except Exception:
                    pass
        return flag

    def grant_inspiration(self) -> bool:
        return self.set_inspiration(True)

    def consume_inspiration(self) -> bool:
        if not self.has_inspiration():
            return False
        self.set_inspiration(False)
        return True

    def inspiration_label(self) -> str:
        """Sheet label: Heroic Inspiration on 2024, Inspiration on 2014."""
        session = getattr(self, 'session', None)
        ruleset = getattr(session, 'ruleset', None) if session is not None else None
        enabled = getattr(ruleset, 'heroic_inspiration_enabled', None)
        if callable(enabled) and enabled():
            return 'Heroic Inspiration'
        return 'Inspiration'

    def sheet_defenses(self) -> dict:
        """Resistances, immunities, vulnerabilities, and condition immunities for the sheet."""
        resistances = []
        try:
            resistances = list(self.effective_resistances() or [])
        except Exception:
            resistances = list(
                getattr(self, 'resistances', None)
                or getattr(self, 'damage_resistances', None)
                or []
            )
        immunities = []
        try:
            immunities = list(self.effective_immunities() or [])
        except Exception:
            immunities = list(getattr(self, 'damage_immunities', None) or [])
        return {
            'resistances': [str(item) for item in resistances if item],
            'immunities': [str(item) for item in immunities if item],
            'vulnerabilities': [
                str(item) for item in (getattr(self, 'damage_vulnerabilities', None) or []) if item
            ],
            'condition_immunities': [
                str(item) for item in (getattr(self, 'condition_immunities', None) or []) if item
            ],
        }

    def sheet_conditions(self) -> list:
        """Active conditions shown on the character sheet (hides internal map flags)."""
        labels = []
        seen = set()
        for status in getattr(self, 'statuses', None) or []:
            key = str(status or '').strip().lower()
            if not key or key in self._SHEET_HIDDEN_CONDITIONS or key in seen:
                continue
            seen.add(key)
            labels.append(key.replace('_', ' ').title())
        return labels

    def needs_to_breathe(self):
        attrs = []
        props = getattr(self, 'properties', None) or {}
        if isinstance(props.get('attributes'), list):
            attrs.extend(props['attributes'])
        if props.get('does_not_breathe') or props.get('no_breath'):
            return False
        for flag in ('does_not_breathe', 'no_breath', 'construct', 'undead', 'oozing'):
            if flag in attrs:
                return False
        creature_type = str(props.get('creature_type') or '').lower()
        if creature_type in ('construct', 'undead', 'ooze', 'elemental'):
            return False
        return True

    # -- self-journaling flight state (takeback system) -------------------

    @property
    def flying(self):
        return self.__dict__.get('_flying', False)

    @flying.setter
    def flying(self, value):
        _undo.save_attrs(self, '_flying')
        self._flying = value

    @property
    def altitude_ft(self):
        return self.__dict__.get('_altitude_ft', 0.0)

    @altitude_ft.setter
    def altitude_ft(self, value):
        _undo.save_attrs(self, '_altitude_ft')
        self._altitude_ft = value

    def profile_image(self):
        return self.properties.get('profile_image') or self.token_image()

    def sheet_images(self):
        """Labeled portrait/gallery images for the character sheet UI."""
        gallery = self.image_gallery()
        return [
            {
                'label': entry['label'],
                'image': entry['image'],
                'description': entry.get('description') or '',
            }
            for entry in gallery
        ]

    def image_gallery(self):
        """NPC/PC image gallery entries with id, label, image path, and description metadata."""
        raw = self.properties.get('image_gallery')
        if isinstance(raw, list) and raw:
            normalized: list[dict[str, str]] = []
            for index, entry in enumerate(raw):
                if not isinstance(entry, dict):
                    continue
                image = str(entry.get('image') or '').strip()
                if not image:
                    continue
                entry_id = str(entry.get('id') or entry.get('key') or f'image_{index}').strip()
                label = str(entry.get('label') or entry_id).strip() or entry_id
                description = str(entry.get('description') or '').strip()
                normalized.append({
                    'id': entry_id,
                    'label': label,
                    'image': image,
                    'description': description,
                })
            if normalized:
                return normalized

        images: list[dict[str, str]] = []
        profile = self.properties.get('profile_image')
        if profile:
            images.append({
                'id': 'portrait',
                'label': 'Portrait',
                'image': str(profile),
                'description': 'Default head-and-shoulders portrait.',
            })
        extra = self.properties.get('sheet_images') or []
        if isinstance(extra, list):
            for index, entry in enumerate(extra):
                if not isinstance(entry, dict):
                    continue
                image = str(entry.get('image') or '').strip()
                if not image:
                    continue
                entry_id = str(entry.get('id') or entry.get('label') or f'image_{index}').strip()
                label = str(entry.get('label') or entry_id).strip() or entry_id
                description = str(entry.get('description') or '').strip()
                images.append({
                    'id': entry_id,
                    'label': label,
                    'image': image,
                    'description': description,
                })
        if not images:
            token = self.token_image()
            if token:
                images.append({
                    'id': 'token',
                    'label': 'Token',
                    'image': str(token),
                    'description': 'Map token image.',
                })
        return images

    def gallery_entry(self, gallery_id: str | None):
        if not gallery_id:
            return None
        target = str(gallery_id).strip().lower()
        for entry in self.image_gallery():
            if str(entry.get('id') or '').strip().lower() == target:
                return entry
        return None

    def resolve_gallery_image(self, gallery_id: str | None = None):
        entry = self.gallery_entry(gallery_id)
        if entry:
            return entry['image']
        return self.profile_image()

    def passive(self):
        return self.is_passive

    def description(self):
        return self.properties.get('description', self._description)

    def alignment(self) -> str:
        return self.properties.get('alignment', 'neutral')

    def items_label(self):
      return self.t(f"entity.#{self.__class__}.item_label", default=f"{self.name} Items")

    def concentration_on(self, effect):
        if effect is None:
            raise ValueError("effect cannot be None")

        _undo.save_attrs(self, 'concentration')
        if self.concentration:
            self.dismiss_effect(self.concentration)
        self.concentration = effect

    def concealed(self):
        return self.is_concealed

    def conceal_perception_dc(self) -> int:
        return None

    def current_concentration(self):
        return self.concentration
    
    # --- Phase 3 modifier registry --------------------------------------

    def add_modifier(self, kind, source, value=0, *,
                     advantage=False, disadvantage=False, condition=None):
        """Register an attack/save/damage/check modifier on this entity.

        ``kind`` is a string like ``'attack_roll'``, ``'save_roll'``,
        ``'damage_roll'``, ``'ac'``, ``'spell_attack'``. ``value`` may be
        an int, dice string (e.g. ``'1d4'``), or callable
        ``(entity, context) -> int | str | None``. ``condition`` may be a
        callable ``(entity, context) -> bool`` that gates inclusion.
        """
        if not hasattr(self, '_modifiers') or self._modifiers is None:
            self._modifiers = []
        self._modifiers.append({
            'kind': str(kind),
            'source': source,
            'value': value,
            'advantage': bool(advantage),
            'disadvantage': bool(disadvantage),
            'condition': condition,
        })

    def remove_modifier(self, source):
        """Remove every modifier registered under ``source`` (==)."""
        if not getattr(self, '_modifiers', None):
            return
        self._modifiers = [m for m in self._modifiers if m.get('source') is not source]

    def collect_modifiers(self, kind, context=None):
        """Return all matching modifier entries for ``kind``.

        Each returned dict carries ``value`` resolved to int|str (callable
        results are evaluated), plus ``advantage`` / ``disadvantage`` flags
        and the original ``source`` for stacking checks.
        """
        out = []
        mods = getattr(self, '_modifiers', None) or []
        for m in mods:
            if m.get('kind') != kind:
                continue
            cond = m.get('condition')
            if cond is not None:
                try:
                    if not cond(self, context or {}):
                        continue
                except Exception:
                    continue
            raw = m.get('value', 0)
            if callable(raw):
                try:
                    raw = raw(self, context or {})
                except Exception:
                    raw = None
            if raw is None:
                continue
            out.append({
                'source': m.get('source'),
                'value': raw,
                'advantage': bool(m.get('advantage')),
                'disadvantage': bool(m.get('disadvantage')),
            })
        return out

    # --- Phase 4 resource pool helpers ---------------------------------

    def _resources_dict(self):
        if not hasattr(self, 'resources') or self.resources is None:
            self.resources = {}
        return self.resources

    def register_resource(self, name, max_value, *, restore_on='long_rest', current=None):
        """Create or update a named ResourcePool on this entity."""
        from natural20.resource_pool import ResourcePool
        pools = self._resources_dict()
        existing = pools.get(name)
        if existing is not None:
            existing.max_value = int(max_value)
            existing.restore_on = restore_on
            if current is not None:
                existing.current = int(current)
            else:
                existing.current = min(existing.current, existing.max_value)
            return existing
        pool = ResourcePool(name, max_value, restore_on=restore_on, current=current)
        pools[name] = pool
        return pool

    def get_resource(self, name):
        return self._resources_dict().get(name)

    def resource_value(self, name, default=0):
        pool = self._resources_dict().get(name)
        return pool.current if pool is not None else default

    def has_resource(self, name, n=1):
        pool = self._resources_dict().get(name)
        return pool is not None and pool.available(n)

    def consume_resource(self, name, n=1):
        pool = self._resources_dict().get(name)
        if pool is None:
            return False
        return pool.consume(n)

    def restore_resource(self, name, n=None):
        pool = self._resources_dict().get(name)
        if pool is None:
            return None
        return pool.restore(n)

    def restore_resources(self, rest_kind):
        """Refill every pool whose ``restore_on`` matches ``rest_kind``."""
        for pool in self._resources_dict().values():
            pool.restore_for(rest_kind)

    @staticmethod
    def item_charge_resource_name(item_name):
        return f"{item_name}_charges"

    def is_item_charge_resource(self, resource_name):
        if not isinstance(resource_name, str) or not resource_name.endswith('_charges'):
            return False
        item_name = resource_name[: -len('_charges')]
        return item_name in (self.inventory or {})

    def item_charge_summary(self, item_name):
        pool = self.get_resource(self.item_charge_resource_name(item_name))
        if pool is None:
            return None
        return {'current': pool.current, 'max': pool.max_value}

    def character_resource_pools(self):
        """Named resource pools that are not magic-item charge counters."""
        return {
            name: pool
            for name, pool in self._resources_dict().items()
            if not self.is_item_charge_resource(name)
        }

    def kind_of_door(self):
        """
        Returns True if this entity is a kind of door, False otherwise.
        This is used to determine if the entity can be interacted with as a door.
        """
        return self.properties.get('kind_of_door', False)

    def class_descriptor(self):
        return self.name.lower()

    def class_feature(self, feature):
        return False

    def makes_death_saves(self):
        """True when 0 HP should knock this entity unconscious instead of killing it."""
        if self.object():
            return False
        if not self.npc():
            return True
        session = getattr(self, 'session', None)
        if session is None:
            return False
        try:
            from natural20.sidekick import is_in_party_sidekick
            return is_in_party_sidekick(session, self)
        except Exception:
            return False

    def class_and_level(self):
        return []

    def conversable(self):
        return False

    @staticmethod
    def _entity_matches(candidate, entity) -> bool:
        if candidate is None or entity is None:
            return False
        if candidate is entity:
            return True
        candidate_uid = getattr(candidate, 'entity_uid', candidate)
        entity_uid = getattr(entity, 'entity_uid', entity)
        return bool(candidate_uid) and candidate_uid == entity_uid

    @classmethod
    def _entity_in_collection(cls, entity, collection) -> bool:
        if entity is None or not collection:
            return False
        for item in collection:
            if cls._entity_matches(item, entity):
                return True
        return False

    def _conversation_entry_targets_entity(self, message, entity) -> bool:
        if self._entity_matches(message.get('target'), entity):
            return True
        return self._entity_in_collection(entity, message.get('directed_to'))

    def conversation_history(self, listener):
        history = []

        def _narrative_entries(entry):
            narrative = entry.get('narrative') or []
            if isinstance(narrative, str):
                narrative = [narrative]
            if not isinstance(narrative, list):
                return []
            return [str(item).strip() for item in narrative if str(item).strip()]

        def _segment_entries(entry):
            segments = entry.get('segments') or []
            if not isinstance(segments, list):
                return []
            return Entity._normalize_conversation_segments(segments)

        def _action_entries(entry):
            actions = entry.get('actions') or []
            if isinstance(actions, str):
                actions = [actions]
            if not isinstance(actions, list):
                return []
            return [str(item).strip() for item in actions if str(item).strip()]

        def _speaker_message_type():
            try:
                from natural20.player_character import PlayerCharacter
                if isinstance(self, PlayerCharacter):
                    return 'player'
            except Exception:
                pass
            return 'entity'

        def _source_message_type(source):
            try:
                from natural20.player_character import PlayerCharacter
                if isinstance(source, PlayerCharacter):
                    return 'player'
            except Exception:
                pass
            return 'entity'
        
        for message in self.conversation_buffer:
            directed_to = message.get('directed_to') or []
            if message['source'] == self and self._entity_in_collection(listener, directed_to):
                language = message.get('language', 'common')
                rendered_message = message['message']
                if understands_language(listener, language, session=getattr(listener, 'session', None)):
                    history.append({
                        'source': self.label(),
                        'target': listener.label(),
                        'message': rendered_message,
                        'language': language,
                        'type': _speaker_message_type(),
                        'narrative': _narrative_entries(message),
                        'segments': _segment_entries(message),
                        'gallery_image_id': message.get('gallery_image_id'),
                    })
                else:
                    history.append({
                        'source': self.label(),
                        'target': listener.label(),
                        'message': gibberish(rendered_message, language=language),
                        'language': language,
                        'type': _speaker_message_type(),
                        'narrative': _narrative_entries(message),
                        'segments': _segment_entries(message),
                        'gallery_image_id': message.get('gallery_image_id'),
                    })
            elif (
                message.get('source') is not self
                and self._entity_matches(message.get('source'), listener)
                and self._entity_in_collection(self, directed_to)
            ):
                language = message.get('language', 'common')
                history.append({
                    'source': message['source'].label(),
                    'message': message['message'],
                    'target': self.label(),
                    'language': language,
                    'type': _source_message_type(message.get('source')),
                    'narrative': _narrative_entries(message),
                    'segments': _segment_entries(message),
                    'actions': _action_entries(message),
                    'gallery_image_id': message.get('gallery_image_id'),
                })
        return history
    
    def conversation_keywords(self):
        """
        Returns a list of keywords that this entity can respond to in conversations.
        This is used to trigger specific actions or responses based on the conversation context.
        """
        return self.properties.get('conversation_keywords') or self.properties.get('converstation_keywords', [])
 
    def conversation(self, outgoing=True, listener_languages=None):
        if listener_languages is None:
            listener_languages = ["common"]

        if not isinstance(listener_languages, list):
            listener_languages = [listener_languages]

        if outgoing:
            outgoing_messages = []
            for message in self.conversation_buffer:
                if message['source'] == self:
                    language = message.get('language', 'common')
                    if understands_language_for_languages(listener_languages, language):
                        outgoing_messages.append(message['message'])
                    else:
                        outgoing_messages.append(gibberish(message['message'], language=language))
            return outgoing_messages
        else:
            incoming_messages = []
            for message in self.conversation_buffer:
                if message['target'] == self:
                    language = message.get('language', 'common')
                    if understands_language_for_languages(listener_languages, language):
                        incoming_messages.append(message['message'])
                    else:
                        incoming_messages.append(gibberish(message['message'], language=language))
            return incoming_messages

    def receive_conversation(self, source, message, language=None, directed_to=None, narrative=None, actions=None, segments=None, gallery_image_id=None):
        if language is None:
            language = "common"
        if directed_to is None:
            directed_to = []
        narrative_entries = []
        if isinstance(narrative, str) and narrative.strip():
            narrative_entries = [narrative.strip()]
        elif isinstance(narrative, list):
            narrative_entries = [str(item).strip() for item in narrative if str(item).strip()]
        action_entries = []
        if isinstance(actions, str) and actions.strip():
            action_entries = [actions.strip()]
        elif isinstance(actions, list):
            action_entries = [str(item).strip() for item in actions if str(item).strip()]
        segment_entries = self._normalize_conversation_segments(segments)
        entry = {
            'source': source,
            'directed_to': directed_to,
            'message': message,
            'target': self,
            'language': language,
            'time': self.session.game_time,
            'narrative': narrative_entries,
            'segments': segment_entries,
            'actions': action_entries,
        }
        if gallery_image_id:
            entry['gallery_image_id'] = gallery_image_id
        self.conversation_buffer.append(entry)
        self.memory_buffer.append(dict(entry))
        self.resolve_trigger('conversation', { 'source': source, 'message': message, 'memory_buffer': self.memory_buffer,
                                              'target': self, 'language': language })
        if self.conversation_controller:
            self.conversation_controller.process_message(self, source, message, language, self.memory_buffer, directed_to)

    @staticmethod
    def _is_dead_listener(target):
        dead = getattr(target, 'dead', None)
        try:
            return bool(callable(dead) and dead())
        except Exception:
            return False

    def send_conversation(self, message, distance_ft=30, targets=None, language=None, volume=None, narrative=None, actions=None, segments=None, gallery_image_id=None, callout=None) -> List[Tuple['Entity', str, List['Entity']]]:
        if language is None:
            language = "common"
        language = language.lower()
        if isinstance(targets, (list, tuple, set)) and targets:
            targets = [t for t in targets if not self._is_dead_listener(t)]
        narrative_entries = []
        if isinstance(narrative, str) and narrative.strip():
            narrative_entries = [narrative.strip()]
        elif isinstance(narrative, list):
            narrative_entries = [str(item).strip() for item in narrative if str(item).strip()]
        action_entries = []
        if isinstance(actions, str) and actions.strip():
            action_entries = [actions.strip()]
        elif isinstance(actions, list):
            action_entries = [str(item).strip() for item in actions if str(item).strip()]
        segment_entries = self._normalize_conversation_segments(segments)
        buffer_entry = {
            'source': self,
            'message': message,
            'directed_to': targets,
            'targets': targets,
            'language': language,
            'distance_ft': distance_ft,
            'volume': volume,
            'narrative': narrative_entries,
            'segments': segment_entries,
            'actions': action_entries,
        }
        if gallery_image_id:
            buffer_entry['gallery_image_id'] = gallery_image_id
        self.conversation_buffer.append(buffer_entry)
        self.memory_buffer.append(dict(buffer_entry))
        self.session.event_manager.received_event({"source": self,
                                                   "event" : 'conversation',
                                                   "message" : message,
                                                   "language" : language,
                                                   "targets" : targets,
                                                   "distance_ft": distance_ft,
                                                   "volume": volume})
        entity_map = self.session.map_for_entity(self)
        nearby = []
        delivered_entities = set()

        deliveries = delivered_conversations(self, message, entity_map, distance_ft=distance_ft, mode=volume, targets=targets, language=language)
        try:
            from natural20.utils.combat_comms import record_speech
            record_speech(self, message, language, deliveries, callout=callout)
        except Exception:
            logger.debug("combat comms recording failed", exc_info=True)

        for delivery in deliveries:
            other_entity = delivery['entity']
            rendered_message = delivery['message']
            nearby.append([other_entity, rendered_message, targets])
            other_entity.receive_conversation(
                self,
                rendered_message,
                language=language,
                directed_to=targets,
                narrative=narrative_entries,
                actions=action_entries,
                segments=segment_entries,
                gallery_image_id=gallery_image_id,
            )
            delivered_entities.add(other_entity)

        if action_entries and targets and entity_map is not None:
            for target in targets or []:
                if target is None or target == self or target in delivered_entities:
                    continue
                try:
                    if self.session.map_for_entity(target) is entity_map:
                        target.receive_conversation(
                            self,
                            message or '',
                            language=language,
                            directed_to=targets,
                            narrative=narrative_entries,
                            actions=action_entries,
                            segments=segment_entries,
                            gallery_image_id=gallery_image_id,
                        )
                        nearby.append([target, message or '', targets])
                        delivered_entities.add(target)
                except Exception:
                    continue

        # Dialog NPCs explicitly targeted in talk mode should always receive the
        # line even when acoustics (walls, volume) would block overhearing.
        for target in targets or []:
            if target is None or target == self or target in delivered_entities:
                continue
            try:
                if not callable(getattr(target, 'is_npc', None)) or not target.is_npc():
                    continue
                if not getattr(target, 'dialog', False):
                    continue
            except Exception:
                continue
            target.receive_conversation(
                self,
                message or '',
                language=language,
                directed_to=targets,
                narrative=narrative_entries,
                actions=action_entries,
                segments=segment_entries,
            )
            nearby.append([target, message or '', targets])
            delivered_entities.add(target)

        return nearby


    @staticmethod
    def _normalize_conversation_segments(segments):
        normalized = []
        for segment in segments or []:
            if not isinstance(segment, dict):
                continue
            kind = str(segment.get('type') or '').strip().lower()
            text = str(segment.get('text') or '').strip()
            if not text:
                continue
            if kind in ('aside', 'narrative', 'stage_direction'):
                normalized.append({'type': 'aside', 'text': text})
            else:
                normalized.append({'type': 'speech', 'text': text})
        return normalized

    def clear_conversation_buffer(self):
        self.conversation_buffer = []

    def armor_class(self):
        return 0

    def equipped_ac(self):
        return self.armor_class()

    def any_class_feature(self, features):
        return False

    def is_npc(self):
        return False

    def object(self):
        return False
    
    def secret(self) -> bool:
        return self.is_secret
    
    def secret_perception_dc(self) -> int:
        return self.properties.get('secret_perception_dc', self.properties.get('secret_dc', None))

    def expertise(self, prof):
        if prof in self.properties.get('expertise', []):
            return True
        # Tool Expertise: double proficiency with every tool the creature is proficient with.
        return prof in (self.properties.get('tool_proficiencies') or []) and self.class_feature('tool_expertise')

    def is_two_handed_weapon(self, weapon):
        weapon_properties = weapon.get('properties', [])
        if not weapon_properties:
            return False
        return 'versatile' in weapon_properties and self.used_hand_slots() <= 1.0

    # Returns the proficiency bonus of this entity
    # @return [Integer]
    def proficiency_bonus(self):
        from natural20.utils.item_mechanics import item_proficiency_bonus
        return self.properties.get('proficiency_bonus', 2) + item_proficiency_bonus(self)

    def make_skill_mod_function(self, skill, ability):
        def skill_mod():
            if self.is_npc() and skill in self.properties.get('skills', {}):
                return self.properties['skills'][skill]

            modifiers = getattr(self, f"{ability}_mod")()
            if self.proficient(skill):
                bonus = self.proficiency_bonus() * 2 if self.expertise(skill) else self.proficiency_bonus()
            else:
                bonus = 0
                # Bard - Jack of All Trades: add half proficiency (rounded
                # down) to ability checks the entity is not proficient in.
                if self.any_class_feature(['jack_of_all_trades']):
                    bonus = self.proficiency_bonus() // 2
            return modifiers + bonus
        return skill_mod

    def make_skill_check_function(self, skill):
        def skill_check(battle=None, **opts):
            advantage_modifiers = []
            disavantage_modifiers = []
            if self.is_npc() and self.properties.get('skills', {}).get(skill):
                modifiers = self.properties['skills'][skill]
            else:
                modifiers = getattr(self, f"{skill}_mod")()

            modifiers = int(modifiers) + self.d20_test_modifier()
            if self.has_effect('skill_check_bonus'):
                # e.g. Pass without Trace: +10 to Stealth checks
                modifiers += int(self.eval_effect('skill_check_bonus', {
                    'stacked': True, 'value': 0, 'skill': skill, 'battle': battle}) or 0)

            description = opts.get('description', f"dice roll for {skill}")

            if self.poisoned():
                disavantage_modifiers.append('poisoned')

            _help_skills = getattr(self, '_help_action_skills', {})
            for _h, v in list(self.help_actions.items()):
                _req_skill = _help_skills.get(_h)
                if _req_skill is None or _req_skill == skill:
                    v.helping_with.discard(self)
                    self.help_actions.pop(_h, None)
                    _help_skills.pop(_h, None)
                    advantage_modifiers.append('helped')

            gear_adv, gear_dis = self.equipped_skill_modifiers(skill)
            advantage_modifiers.extend(gear_adv)
            disavantage_modifiers.extend(gear_dis)
            if self.attributes.get('frightened_by'):
                from natural20.utils.fear import fear_disadvantage
                disavantage_modifiers.extend(fear_disadvantage(self, battle))

            from natural20.utils.giant_ancestry import racial_check_advantage
            check_ability = next(
                (ab for ab, skills in self.SKILL_AND_ABILITY_MAP.items() if skill in skills), None)
            advantage_modifiers.extend(
                racial_check_advantage(self, check_ability, opts.get('purpose')))

            # Barbarian - Rage (5e SRD): advantage on Strength ability checks
            # (rage benefits require not wearing heavy armor).
            if check_ability == 'str' and getattr(self, 'is_raging', None) and self.is_raging() \
                    and not self.wearing_heavy_armor():
                advantage_modifiers.append('rage')

            if self.has_effect('ability_check_advantage_modifier'):
                ability = None
                for ab, skills in self.SKILL_AND_ABILITY_MAP.items():
                    if skill in skills:
                        ability = ab
                        break
                check_adv, check_dis = self.eval_effect(
                    'ability_check_advantage_modifier', {
                        'value': [[], []],
                        'skill': skill,
                        'ability': ability,
                    },
                )
                advantage_modifiers.extend(check_adv or [])
                disavantage_modifiers.extend(check_dis or [])

            advantage = len(advantage_modifiers) > 0
            disadvantage = len(disavantage_modifiers) > 0

            # If both advantage and disadvantage are active, they cancel out
            if advantage and disadvantage:
                advantage = disadvantage = False

            roll = DieRoll.roll_with_lucky(self, DieRoll.d20(modifiers),
                                           description=description,
                                           advantage=advantage,
                                           disadvantage=disadvantage,
                                           battle=battle)
            if opts.get('dc') is not None and battle is not None:
                from natural20.utils.luck_points import luck_on_own_roll
                roll = luck_on_own_roll(self, roll, opts['dc'], battle=battle,
                                        roll_kind=f"{skill}_check")
            if (
                self.class_feature('reliable_talent')
                and self.proficient(skill)
                and roll.die_sides == 20
            ):
                selected = roll.rolls[0] if roll.rolls else 0
                if isinstance(selected, (tuple, list)):
                    selected = min(selected) if roll.disadvantage else max(selected)
                if selected < 10:
                    roll += DieRoll.roll(f"+{10 - selected}",
                                         description="reliable_talent",
                                         entity=self,
                                         battle=battle)
            from natural20.sidekick import consume_inspiring_help
            roll = consume_inspiring_help(self, roll, battle=battle)
            if not hasattr(roll, 'metadata'):
                roll.metadata = {}
            roll.metadata['skill'] = skill
            roll.metadata['is_ability_check'] = True
            roll.metadata['roll_kind'] = 'ability_check'
            hook_results = self.resolve_trigger(
                'ability_check_resolved',
                {'roll': roll, 'skill': skill, 'battle': battle},
            )
            if hook_results:
                for hook_event in hook_results:
                    if hook_event.get('type') == 'dismiss_effect':
                        self.dismiss_effect(hook_event['effect'])
            return roll
        return skill_check

    ABILITY_SHORT_NAMES = {
        'strength': 'str', 'dexterity': 'dex', 'constitution': 'con',
        'intelligence': 'int', 'wisdom': 'wis', 'charisma': 'cha',
    }

    def ability_check(self, ability, battle=None, **opts):
        """Plain ability check with no skill (e.g. a DC 22 Strength check)."""
        short = self.ABILITY_SHORT_NAMES.get(ability, ability)
        modifier = int(self.ability_mod(next(
            (long for long, s in self.ABILITY_SHORT_NAMES.items() if s == short), short)) or 0)
        modifier += self.d20_test_modifier()
        from natural20.utils.item_mechanics import item_ability_check_bonus
        modifier += item_ability_check_bonus(self)
        advantage_modifiers, disadvantage_modifiers = [], []
        if self.poisoned():
            disadvantage_modifiers.append('poisoned')
        if self.attributes.get('frightened_by'):
            from natural20.utils.fear import fear_disadvantage
            disadvantage_modifiers.extend(fear_disadvantage(self, battle))
        if self.has_effect('ability_check_advantage_modifier'):
            check_adv, check_dis = self.eval_effect(
                'ability_check_advantage_modifier',
                {'value': [[], []], 'skill': None, 'ability': short},
            )
            advantage_modifiers.extend(check_adv or [])
            disadvantage_modifiers.extend(check_dis or [])
        advantage = bool(advantage_modifiers)
        disadvantage = bool(disadvantage_modifiers)
        if advantage and disadvantage:
            advantage = disadvantage = False
        roll = DieRoll.roll_with_lucky(self, DieRoll.d20(modifier),
                                       description=opts.get('description', f"dice roll for {short} check"),
                                       advantage=advantage, disadvantage=disadvantage, battle=battle)
        if not hasattr(roll, 'metadata'):
            roll.metadata = {}
        roll.metadata['ability'] = short
        roll.metadata['is_ability_check'] = True
        roll.metadata['roll_kind'] = 'ability_check'
        return roll

    def __str__(self):
        return f"{self.name}"

    def __repr__(self):
        return f"{self.name}"
    
    def effects_str(self):
        # One multi-effect spell (Gaseous Form, Wind Walk) registers the same
        # effect object under several effect types; show its icon once.
        return list(dict.fromkeys(
            str(effect['effect']) for effect in self.current_effects()))

    def name(self):
        return self.name

    def hit_points(self):
        return self.hp()

    def hp(self):
        return self.attributes["hp"]

    def max_hp(self):
        from natural20.utils.monster_traits import max_hp_reduction
        base = self.attributes.get('max_hp', self.properties.get('max_hp', 0))
        base = max(0, base - max_hp_reduction(self))
        # Stacked maximum-HP bonuses (Aid, natural20/spell/aid_spell.py).
        if self.has_effect('max_hp_bonus'):
            bonus = self.eval_effect('max_hp_bonus', {'stacked': True, 'value': 0}) or 0
            base = max(0, base + int(bonus))
        return base

    def set_hp(self, hp, override_max=False):
        if override_max:
            self.attributes["hp"] = hp
            self.attributes["max_hp"] = hp
        else:
            self.attributes["hp"] = min(hp, self.max_hp())

    def temp_hp(self):
        return self._temp_hp

    def temp_hp_source(self):
        return self._temp_hp_source

    def grant_temp_hp(self, amount, source=None, effect=None):
        _undo.save_attrs(self, '_temp_hp', '_temp_hp_source')
        if self.class_feature('swarm'):
            return self._temp_hp

        if amount is None:
            return self._temp_hp

        amount = int(amount)
        if amount <= 0:
            if effect and self._temp_hp_source == effect:
                self.clear_temp_hp(effect=effect)
            return self._temp_hp

        previous = self._temp_hp
        replace = False

        if effect and self._temp_hp_source == effect:
            replace = True
        elif amount > previous:
            replace = True

        if not replace:
            return self._temp_hp

        self._temp_hp = amount
        self._temp_hp_source = effect
        return self._temp_hp

    def clear_temp_hp(self, effect=None):
        _undo.save_attrs(self, '_temp_hp', '_temp_hp_source')
        if effect is not None and self._temp_hp_source is not None and self._temp_hp_source != effect:
            return

        self._temp_hp = 0
        self._temp_hp_source = None

    # Returns the character hit die
    # @return [dict]
    def hit_die(self):
        return self._current_hit_die

    def darkvision(self, distance):
        if not self.properties.get('darkvision'):
            return False
        adjusted_darkvision_distance = self.properties.get('darkvision')
        if adjusted_darkvision_distance < distance:
            return False
        return True

    def blinded(self):
        _result = self.eval_effect('blinded_override', opts={'value': self.statuses})
        if _result:
            return True
        else:
            return 'blinded' in self.statuses

    BLIND_FIGHTING_RANGE = 10

    def blindsight_range(self):
        """Blindsight in feet: YAML ``blindsight`` or 10 ft from Blind Fighting."""
        try:
            base = int(self.properties.get('blindsight') or 0)
        except (TypeError, ValueError):
            base = 0
        if base < self.BLIND_FIGHTING_RANGE and any(
                'blind_fighting' in (self.properties.get(key) or [])
                for key in ('feats', 'class_features', 'fighting_styles', 'attributes')):
            return self.BLIND_FIGHTING_RANGE
        return base

    def blindsight(self, distance):
        reach = self.blindsight_range()
        return bool(reach) and reach >= distance

    def has_blindsight(self):
        return self.blindsight_range() or None


    def label(self):
        if self.properties.get('label'):
            return self.properties.get('label')
        if self.name is None:
            return self.__class__.__name__
        return i18n.t(self.name)

    def contextual_sound(self, message, position=None, *, duration_ms=4000, label=None, sound_id=None, anchor=None):
        """Return a short-lived on-map sound toast payload anchored near *anchor* (defaults to self)."""
        return build_contextual_sound(
            self,
            message,
            position,
            duration_ms=duration_ms,
            label=label,
            sound_id=sound_id,
            anchor=anchor or self,
        )

    def token_image(self):
        if self.properties.get('token_image'):
            return self.properties['token_image']
        base = self.properties.get('kind') or self.properties.get('sub_type') or self.properties.get('name') or ''
        slug = re.sub(r'[^a-z0-9]+', '_', str(base).lower()).strip('_')
        return f"token_{slug}.png"

    def token_size(self):
        square_size = self.size()

        if square_size == 'tiny':
            return 1
        elif square_size == 'small':
            return 1
        elif square_size == 'medium':
            return 1
        elif square_size == 'large':
            return 2
        elif square_size == 'huge':
            return 3
        else:
            raise ValueError(f"invalid size {square_size}")

    def size_identifier(self):
        square_size = self.size()
        if square_size == 'tiny':
            return 0
        elif square_size == 'small':
            return 1
        elif square_size == 'medium':
            return 2
        elif square_size == 'large':
            return 3
        elif square_size == 'huge':
            return 4
        elif square_size == 'gargantuan':
            return 5
        else:
            raise ValueError(f"invalid size {square_size}")

    def languages(self):
        languages = self.properties.get('languages', [])
        # Ensure we always return a list, never None
        if languages is None:
            languages = []

        # Speak With Animals (modified) grants temporary beast comprehension.
        try:
            from natural20.utils.animal_communication import has_animal_communication
            if has_animal_communication(self.session, entity=self):
                return sorted(set(list(languages) + ['beast']))
        except Exception:
            pass

        return languages

    def languages_understood(self):
        understood = self.properties.get('languages_understood')
        if understood is None:
            return self.languages()

        if understood is None:
            understood = []

        try:
            from natural20.utils.animal_communication import has_animal_communication
            if has_animal_communication(self.session, entity=self):
                return sorted(set(list(understood) + ['beast']))
        except Exception:
            pass

        return understood

    def long_jump_distance(self):
        if not self.ability_scores.get('str'):
            return 0
        return self.strength()

    def passive_perception(self):
        stored = self.properties.get('passive_perception')
        if stored is not None:
            return stored
        wis = self.wis_mod()
        if wis is None:
            return None
        return 10 + wis

    def passive_insight(self):
        stored = self.properties.get('passive_insight')
        if stored is not None:
            return stored
        wis = self.wis_mod()
        if wis is None:
            return None
        return 10 + wis

    def passive_investigation(self):
        stored = self.properties.get('passive_investigation')
        if stored is not None:
            return stored
        intelligence = self.int_mod()
        if intelligence is None:
            return None
        return 10 + intelligence

    # def perception_check(self, battle, advantage=False, disadvantage=False):
    #     entity_state = battle.entity_state_for(self)
    #     if not entity_state:
    #         return 0
    #     self.make_skill_check('perception', battle, advantage, disadvantage)
    #     return DieRoll.roll(f"1d20+{self.wis_mod()}", description="perception check", entity=self, battle=battle, advantage=advantage)

    def drop_grapple(self):
        for target in list(self.grappling):
            self.ungrapple(target)

    def dead(self):
        return 'dead' in self.statuses

    def undead(self):
        return 'undead' in self.properties.get('race', [])

    def humanoid(self):
        return 'humanoid' in self.properties.get('race', [])

    def construct(self):
        race = self.properties.get('race', [])
        if isinstance(race, str):
            race = [race]
        return 'construct' in [str(r).lower() for r in race]

    def plant(self):
        race = self.properties.get('race', [])
        if isinstance(race, str):
            race = [race]
        return 'plant' in [str(r).lower() for r in race]

    def paralyzed(self):
        return 'paralyzed' in self.statuses

    def race(self):
        race = self.properties.get('race', [])
        if isinstance(race, str):
            return race
        return " ".join(str(part) for part in race or [])

    def add_casted_effect(self, effect):
        if effect not in self.casted_effects:
            self.casted_effects.append(effect)

    def has_casted_effect(self, effect: str):
        for entry in self.casted_effects:
            entry_effect = entry.get('effect')
            effect_id = entry_effect if isinstance(entry_effect, str) else getattr(entry_effect, 'id', None)
            if effect_id == effect:
                return True
        return False

    def has_spell_effect(self, spell):
        active_effects = [effect for effects in self.effects.values() for effect in effects if not effect.get('expiration') or effect.get('expiration') > self.session.game_time]
        return any(effect['effect'].id == spell for effect in active_effects)


    def register_effect(self, effect_type, handler, method_name=None, effect=None, source=None, duration=None):
        if effect and isinstance(effect, dict):
            raise Exception(f"Effect {effect} is a dict")
        if effect_type not in self.effects:
            self.effects[effect_type] = []
        effect_descriptor = {
            'handler': handler,
            'method': method_name if method_name is not None else effect_type,
            'effect': effect,
            'source': source
        }
        if duration is not None:
            effect_descriptor['expiration'] = self.session.game_time + int(duration)
        self.effects[effect_type].append(effect_descriptor)

    def register_event_hook(self, event_type, handler, method_name=None, source=None, effect=None, duration=None):
        if event_type not in self.entity_event_hooks:
            self.entity_event_hooks[event_type] = []
        event_hook_descriptor = {
            'handler': handler,
            'method': method_name if method_name is not None else event_type,
            'effect': effect,
            'source': source
        }
        if duration is not None:
            event_hook_descriptor['expiration'] = self.session.game_time + int(duration)
        self.entity_event_hooks[event_type].append(event_hook_descriptor)

    def ability_mod(self, type):
        mod_type = {
            'wisdom': 'wis',
            'dexterity': 'dex',
            'constitution': 'con',
            'intelligence': 'int',
            'charisma': 'cha',
            'strength': 'str'
        }.get(type, None)
        if mod_type:
            return self.modifier_table(self.ability_scores.get(mod_type))
        else:
            return None

    def do_help(self, battle, target, skill=None):
        if not target:
            raise ValueError("Target is required")

        # drop other help actions previously granted by this helper
        for other_targets in list(self.helping_with):
            other_targets.help_actions.pop(self, None)
            if hasattr(other_targets, '_help_action_skills'):
                other_targets._help_action_skills.pop(self, None)
        self.helping_with.clear()

        target.help_actions[self] = self
        if not hasattr(target, '_help_action_skills'):
            target._help_action_skills = {}
        target._help_action_skills[self] = skill
        self.helping_with.add(target)

    # Checks if an item is equipped
    # @param item_name [String,Symbol]
    # @return [Boolean]
    def equipped(self, item_name):
        return item_name in [item['name'] for item in self.equipped_items()]

    # Equips an item
    # @param item_name [String,Symbol]
    def equip(self, item_name, ignore_inventory=False):
        equipped = self.properties.setdefault('equipped', [])
        item_name_str = str(item_name)
        if ignore_inventory:
            equipped.append(item_name_str)
            self.resolve_trigger('equip')
            return
        item = self.deduct_item(item_name)
        if item:
            equipped.append(item_name_str)
            self.resolve_trigger('equip')
            loaded_item = self.session.load_equipment(item_name)
            if loaded_item and loaded_item.get('effect'):
                for effect in loaded_item['effect']:
                    self.add_equiped_effect(item_name, effect)
        else:
            # Fallback: try to load from session (magic items not in inventory)
            loaded_item = self.session.load_thing(item_name)
            if loaded_item:
                equipped.append(item_name_str)
                self.resolve_trigger('equip')
                if loaded_item.get('effect'):
                    for effect in loaded_item['effect']:
                        self.add_equiped_effect(item_name, effect)

    def add_equiped_effect(self, item_name, effect):
        loaded_item = self.session.load_equipment(item_name)
        if loaded_item.get('effect'):
            for effect in loaded_item['effect']:
                if effect == 'protection':
                    self.equipped_effects[item_name] = ProtectionEffect(self)

    def make_dead(self, battle=None, cause=None):
        if not self.dead():
            _undo.save_attrs(self, 'death_fails', 'death_saves', 'flying',
                             'altitude_ft', '_granted_flight', 'concentration')
            # If this entity is configured for a phase transition (e.g. a
            # multi-form boss), attempt the morph instead of dying outright.
            if self._maybe_phase_transition(battle=battle):
                return

            from natural20.utils.death_info import build_death_info
            death_info = build_death_info(self, cause)
            game_time = getattr(self.session, 'game_time', None)
            if isinstance(game_time, (int, float)):
                death_info['game_time'] = game_time
            self.attributes['death_info'] = death_info
            self.session.event_manager.received_event({
                'source': self, 'event': 'died', 'death_info': death_info,
            })
            # print(f"{self.name} died. :(")
            self.drop_grapple()
            from natural20.utils.grappling import release
            for grappler in list(self.grapples):
                release(grappler, self, battle, reason='target died')
            if 'dead' not in self.statuses:
                self.statuses.append('dead')
            from natural20.utils.corpses import restore_animated_remains
            restore_animated_remains(self, battle)
            from natural20.utils.summons import on_summoner_death
            on_summoner_death(self, battle)
            from natural20.utils.attunement import end_all as end_all_attunements
            end_all_attunements(self, reason='died')
            from natural20.utils.monster_traits import death_burst_config, trigger_death_burst
            if death_burst_config(self):
                try:
                    trigger_death_burst(self, battle)
                except Exception:
                    logger.exception('death burst failed for %s', getattr(self, 'name', self))
            from natural20.utils.summons import vanish_on_death
            vanish_on_death(self, battle)
            # A flying creature that dies in mid-air: its body comes down
            # (no falling damage for the dead, it just lands).
            if self.flying and self.is_airborne():
                try:
                    from natural20.utils.elevation_falls import drop_from_above
                    drop_from_above(self, battle=battle, session=self.session,
                                    cause='dies in mid-air and drops')
                except Exception:
                    pass
            self.do_prone(battle=battle)

            if 'stable' in self.statuses:
                self.statuses.remove('stable')
            if 'unconscious' in self.statuses:
                self.statuses.remove('unconscious')

            # Dying only breaks concentration; non-concentration effects the
            # creature cast (Aid, Bless, ...) persist. Effects whose duration
            # runs through the dead creature's turn hooks expire on their own.
            if self.concentration:
                self.dismiss_effect(self.concentration)

            # Fire YAML-registered 'died' event hooks (e.g. spawn, set_session).
            try:
                self.resolve_trigger('died', { 'battle': battle })
            except Exception:
                logger.exception('died event hook failed for %s', getattr(self, 'name', self))

            self.after_death()

    def _maybe_phase_transition(self, battle=None):
        """If self.properties['phase_transition'] is configured, swap this
        entity for a fresh NPC of the configured form, preserving position,
        group, controller, and initiative slot. Returns True if the
        transition fired (and the caller should skip the normal death path),
        False otherwise.

        YAML schema (on the npc that will transition):
            phase_transition:
              npc: walter_graveborn       # required: target npc sub_type
              label: "Walter, the Graveborn"  # optional override label
              keep_uid: true              # optional, default true
              narration: "..."            # optional read-aloud text
              overrides: { ... }          # optional npc property overrides
        """
        cfg = self.properties.get('phase_transition') if hasattr(self, 'properties') else None
        if not cfg:
            return False
        # Guard against re-entry / repeat transitions.
        if self.properties.get('_phase_transitioned'):
            return False
        self.properties['_phase_transitioned'] = True

        if isinstance(cfg, str):
            cfg = { 'npc': cfg }
        target_npc = cfg.get('npc')
        if not target_npc:
            return False

        # Resolve the map this entity currently occupies.
        target_map = None
        try:
            target_map = self.session.map_for(self)
        except Exception:
            target_map = None
        if target_map is None:
            # Cannot transition without a map; allow normal death.
            self.properties.pop('_phase_transitioned', None)
            return False
        try:
            position = target_map.position_of(self)
        except Exception:
            position = None
        if position is None:
            self.properties.pop('_phase_transitioned', None)
            return False

        # Build the next-phase NPC.
        from natural20.npc import Npc
        overrides = dict(cfg.get('overrides') or {})
        if cfg.get('label') and 'label' not in overrides:
            overrides['label'] = cfg['label']
        keep_uid = cfg.get('keep_uid', True)
        if keep_uid:
            overrides['entity_uid'] = self.entity_uid
        try:
            new_entity = Npc(self.session, target_npc, {
                'name': cfg.get('name', self.name),
                'overrides': overrides,
                'rand_life': False,
            })
        except Exception:
            self.properties.pop('_phase_transitioned', None)
            return False

        # Capture group/controller/initiative from current battle (if any).
        prior_group = None
        prior_controller = None
        prior_initiative = None
        if battle is not None and self in getattr(battle, 'entities', {}):
            state = battle.entities[self]
            prior_group = state.get('group')
            prior_controller = state.get('controller')
            prior_initiative = state.get('initiative')

        # Release engulfed / grappled targets and casted effects on old form.
        for effect in list(self.casted_effects):
            self.dismiss_effect(effect['effect'])
        self.drop_grapple()

        # Remove the old entity from the map (silent: not flagged as dead).
        try:
            target_map.remove(self, battle=battle)
        except Exception:
            pass

        # Add the new entity at the same square.
        try:
            target_map.add(new_entity, position[0], position[1], group=prior_group or 'b')
        except Exception:
            pass

        # Splice into the active battle preserving the initiative slot.
        if battle is not None:
            try:
                if self in battle.entities:
                    del battle.entities[self]
                if self in battle.combat_order:
                    idx = battle.combat_order.index(self)
                    battle.combat_order[idx] = new_entity
                state = {
                    'group': prior_group or 'b',
                    'action': 0,
                    'bonus_action': 0,
                    'reaction': 0,
                    'reaction_spell': 0,
                    'movement': 0,
                    'stealth': 0,
                    'statuses': set(),
                    'active_perception': 0,
                    'active_perception_disadvantage': 0,
                    'free_object_interaction': 0,
                    'legendary_actions': 0,
                    'target_effect': {},
                    'two_weapon': None,
                    'positions_entered': {},
                    'controller': prior_controller,
                    'help_with': {},
                }
                if prior_initiative is not None:
                    state['initiative'] = prior_initiative
                else:
                    state['initiative'] = new_entity.initiative(battle)
                battle.entities[new_entity] = state
                battle.groups.setdefault(prior_group or 'b', set()).add(new_entity)
                self.session.register_entity(new_entity)
            except Exception:
                pass

        # Emit a structured event for UI / logs.
        try:
            self.session.event_manager.received_event({
                'source': self,
                'event': 'phase_transition',
                'next_form': new_entity,
                'narration': cfg.get('narration'),
            })
        except Exception:
            pass

        return True

    def observe(self, entity_map, range_ft=30):
        map_entities = entity_map.entities_in_range(self, range_ft)
        nearby = []

        for other_entity in map_entities:
            if other_entity == self:
                continue
            if not other_entity.conversable():
                continue

            line_of_sight = entity_map.can_see(self, other_entity)
            if not line_of_sight:
                continue

            nearby.append([other_entity,  entity_map.distance(self, other_entity) * entity_map.feet_per_grid])
        return nearby
    
    def after_death(self):
        pass

    def can_hide(self):
        return self.properties.get("can_hide", False)

    def cover_ac(self):
        return self.properties.get("cover_ac", 0)

    def make_unconscious(self):
        if not self.unconscious() and not self.dead():
            _undo.save_attrs(self, 'flying', 'altitude_ft', 'concentration')
            self.drop_grapple()
            self.event_manager.received_event({ 'source': self, 'event': 'unconscious' })
            # print(f"{self.name} is unconscious.")

            self.do_prone(force_mount_fall=True)
            self.statuses.append('unconscious')
            self.incapacitated()
            # PHB flying movement: an unconscious flyer is deprived of the
            # ability to move and falls, unless it hovers or magic holds it up.
            try:
                self.check_airborne()
            except Exception:
                pass
            # Dropping again starts a new dying state.
            while 'stable' in self.statuses:
                self.statuses.remove('stable')

            # Going unconscious only breaks concentration; every other effect
            # the creature cast (Aid, Bless, Sanctuary, ...) persists.
            if self.concentration:
                self.dismiss_effect(self.concentration)

            # Barbarian - Rage (SRD): "It ends early if you are knocked
            # unconscious." Duck-typed: only creatures with a rage feature
            # implement end_rage.
            if getattr(self, 'is_raging', None) and self.is_raging():
                self.end_rage(reason='unconscious')

            # SRD Dodge: "The benefit ... ends early if you are
            # incapacitated". Clear the marker the moment the creature
            # drops, so healing it back up before its next turn does not
            # restore the Dodge (Nov-23 report item 3).
            self.end_dodge()

    def _apply_knock_unconscious(self):
        """5e knockout: 0 HP, unconscious, and stable instead of dying."""
        self.attributes['hp'] = 0
        self.make_unconscious()
        self.make_stable()


    def lockpick(self, battle=None):
        proficiency_mod = self.dex_mod()
        if self.proficient("thieves_tools"):
            bonus = self.proficiency_bonus() * 2 if self.expertise("thieves_tools") else self.proficiency_bonus()
        else:
            bonus = 0
        proficiency_mod += bonus
        return DieRoll.roll_with_lucky(self, DieRoll.d20(proficiency_mod),
                            description=self.t('dice_roll.thieves_tools'),
                            battle=battle)

    def saving_throw_mod(self, save_type):
        modifier = self.ability_mod(save_type)
        if modifier is None:
            return 0
        modifier += self.proficiency_bonus() if self.proficient(f"{save_type}_save") else 0
        return modifier

    # Default radius (feet) used when scanning for hostile creatures that
    # would prevent a rest from occurring.
    REST_HOSTILE_RADIUS_FT = 60

    def _resolve_rest_map(self, battle_map):
        """Return a Map for rest-precondition checks, or None if unavailable."""
        if battle_map is not None:
            return battle_map
        session = getattr(self, 'session', None)
        if session is None:
            return None
        resolver = getattr(session, 'map_for_entity', None)
        if not callable(resolver):
            return None
        try:
            return resolver(self)
        except Exception:
            return None

    def _nearby_hostiles(self, battle, battle_map, radius_ft=None):
        """Return alive, conscious, opposing entities within ``radius_ft``."""
        if battle_map is None:
            return []
        if radius_ft is None:
            radius_ft = self.REST_HOSTILE_RADIUS_FT
        session = getattr(self, 'session', None)
        try:
            candidates = battle_map.entities_in_range(self, radius_ft)
        except Exception:
            return []

        my_group = getattr(self, 'group', None)
        if battle is not None:
            state = None
            try:
                state = battle.entity_state_for(self)
            except Exception:
                state = None
            if state and state.get('group'):
                my_group = state['group']

        hostiles = []
        for other in candidates:
            if other is self:
                continue
            try:
                if other.dead() or other.unconscious():
                    continue
            except Exception:
                continue

            if battle is not None:
                try:
                    if battle.opposing(self, other):
                        hostiles.append(other)
                        continue
                except Exception:
                    pass

            other_group = getattr(other, 'group', None)
            if battle is not None:
                try:
                    other_state = battle.entity_state_for(other)
                    if other_state and other_state.get('group'):
                        other_group = other_state['group']
                except Exception:
                    pass

            # When either side has no group we cannot determine hostility, so
            # treat the creature as non-hostile.  Campaigns that want a more
            # restrictive policy should assign group labels.
            if not my_group or not other_group:
                continue
            if session is not None:
                try:
                    if not session.opposing(my_group, other_group):
                        continue
                except Exception:
                    continue
            hostiles.append(other)
        return hostiles

    def _check_rest_preconditions(self, battle, battle_map, kind):
        """Validate shared rest preconditions for short and long rests."""
        if battle is not None and getattr(battle, 'started', False):
            raise ValueError(f"cannot take a {kind} rest while combat is in progress")
        hostiles = self._nearby_hostiles(battle, battle_map)
        if hostiles:
            names = ", ".join(
                getattr(h, 'name', None) or getattr(h, 'label', lambda: 'unknown')()
                for h in hostiles[:3]
            )
            raise ValueError(
                f"cannot take a {kind} rest while hostile creatures are nearby: {names}"
            )

    def _check_long_rest_location(self, battle_map):
        """Honor map/campaign opt-outs (``allow_long_rest: false``)."""
        if battle_map is not None:
            map_props = getattr(battle_map, 'properties', None) or {}
            if map_props.get('allow_long_rest') is False:
                reason = map_props.get('long_rest_denied_message') \
                    or "long rests are not permitted in this location"
                raise ValueError(reason)
        session = getattr(self, 'session', None)
        if session is not None:
            game_props = getattr(session, 'game_properties', None) or {}
            if game_props.get('allow_long_rest') is False:
                reason = game_props.get('long_rest_denied_message') \
                    or "long rests are not permitted in this campaign"
                raise ValueError(reason)

    def _consume_long_rest_rations(self):
        """Consume one ration from the entity's inventory; raise if absent.

        Only entities with an ``inventory`` mapping (player characters and
        NPCs that track gear) participate; entities without an inventory are
        treated as creatures that do not need to eat for long-rest purposes.
        """
        inventory = getattr(self, 'inventory', None)
        if inventory is None:
            return
        if self.item_count('rations') < 1:
            raise ValueError("a long rest requires at least 1 ration to consume")
        self.deduct_item('rations', 1)

    def rest_status(self, battle=None, battle_map=None, require_rations=False):
        """Return a structured availability report for short/long rests.

        Does not raise; returns a dict like::

            {
                'short': {'allowed': bool, 'reasons': [str, ...],
                          'force_overrides': bool},
                'long':  {'allowed': bool, 'reasons': [str, ...],
                          'force_overrides': bool, 'requires_rations': bool,
                          'rations_available': int},
            }

        ``force_overrides`` is True when ``force=True`` would bypass every
        listed reason (currently the case for combat/hostile/location guards;
        missing rations cannot be force-bypassed).
        """
        battle_map = self._resolve_rest_map(battle_map)
        in_combat = bool(battle is not None and getattr(battle, 'started', False))

        short_reasons = []
        if in_combat:
            short_reasons.append("Combat is in progress")
        hostiles = self._nearby_hostiles(battle, battle_map)
        if hostiles:
            names = ", ".join(
                getattr(h, 'name', None) or getattr(h, 'label', lambda: 'unknown')()
                for h in hostiles[:3]
            )
            short_reasons.append(f"Hostile creatures nearby: {names}")

        long_reasons = list(short_reasons)
        # Map / campaign opt-out
        if battle_map is not None:
            map_props = getattr(battle_map, 'properties', None) or {}
            if map_props.get('allow_long_rest') is False:
                long_reasons.append(
                    map_props.get('long_rest_denied_message')
                    or "Long rests are not permitted in this location"
                )
        session = getattr(self, 'session', None)
        if session is not None:
            game_props = getattr(session, 'game_properties', None) or {}
            if game_props.get('allow_long_rest') is False:
                long_reasons.append(
                    game_props.get('long_rest_denied_message')
                    or "Long rests are not permitted in this campaign"
                )

        rations_available = 0
        rations_blocking = False
        if getattr(self, 'inventory', None) is not None:
            try:
                rations_available = int(self.item_count('rations') or 0)
            except Exception:
                rations_available = 0
            if require_rations and rations_available < 1:
                long_reasons.append("No rations available to consume")
                rations_blocking = True

        return {
            'short': {
                'allowed': not short_reasons,
                'reasons': short_reasons,
                'force_overrides': bool(short_reasons),
            },
            'long': {
                'allowed': not long_reasons,
                'reasons': long_reasons,
                # Force can bypass everything *except* missing rations.
                'force_overrides': bool(long_reasons) and not rations_blocking,
                'requires_rations': bool(require_rations),
                'rations_available': rations_available,
            },
        }

    def short_rest(self, battle, prompt=False, force=False, battle_map=None):
        """Take a short rest (D&D 5e SRD).

        Spends hit dice (interactively if the controller exposes
        ``prompt_hit_die_roll``, otherwise greedily up to max HP), revives a
        stable but unconscious creature to 1 HP, dispatches per-class
        ``short_rest_for_<klass>`` hooks (Second Wind, Arcane Recovery,
        warlock pact slots, etc.), and fires a ``short_rest`` event/trigger
        so registered effects can react.

        Restrictions (waived when ``force=True``):

        * A short rest may not begin while a battle is in progress.
        * No hostile creature (opposing group, alive and conscious) may be
          within :pyattr:`REST_HOSTILE_RADIUS_FT` of the resting entity.

        ``battle_map`` is used to scan for nearby hostiles; when omitted the
        current map is resolved from ``self.session.map_for_entity(self)``.
        """
        if not force:
            self._check_rest_preconditions(battle, self._resolve_rest_map(battle_map), 'short')

        controller = battle.controller_for(self) if battle is not None else None

        # hit die management
        if prompt and controller and hasattr(controller, 'prompt_hit_die_roll'):
            while sum(self._current_hit_die.values()) > 0:
                ans = controller.prompt_hit_die_roll(self, [k for k, v in self._current_hit_die.items() if v > 0])

                if ans == 'skip':
                    break
                else:
                    self.use_hit_die(ans, battle=battle)
        else:
            while self.hp() < self.max_hp():
                available_die = [die for die, num in self._current_hit_die.items() if num > 0]
                available_die.sort()

                if not available_die:
                    break

                old_hp = self.hp()

                self.use_hit_die(available_die[0], battle=battle)

                if self.hp() == old_hp:
                    break

        if self.unconscious() and self.stable():
            self.heal(1)

        # Per-class short-rest hooks (Second Wind reset, pact slots, Arcane
        # Recovery, channel divinity, ki, etc.)  Each is optional.
        for klass in self._iter_class_names():
            hook = getattr(self, f"short_rest_for_{klass}", None)
            if callable(hook):
                hook(battle)

        # Reset breath weapon usage on short rest (Dragonborn racial trait)
        if hasattr(self, 'breath_weapon_used'):
            self.breath_weapon_used = False

        from natural20.utils.class_mechanics import apply_rest_effects
        apply_rest_effects(self, 'short_rest')
        from natural20.utils.attunement import complete_pending
        complete_pending(self, 'short_rest')

        self.restore_resources('short_rest')
        self.resolve_trigger('short_rest')
        self.event_manager.received_event({'source': self, 'event': 'short_rest'})

    def _iter_class_names(self):
        """Yield class names for dispatching per-class rest hooks.

        Player characters expose ``c_class()`` returning a ``{klass: level}``
        dict; NPCs and other entities have no class hooks.
        """
        c_class = getattr(self, 'c_class', None)
        if callable(c_class):
            try:
                classes = c_class()
            except Exception:
                classes = None
            if isinstance(classes, dict):
                for klass in classes.keys():
                    yield klass

    def use_hit_die(self, die_type, battle=None):
        if die_type in self._current_hit_die and self._current_hit_die[die_type] > 0:
            self._current_hit_die[die_type] -= 1
            hit_die_roll = DieRoll.roll(f"d{die_type}", battle=battle, entity=self, description="hit die")
            self.event_manager.received_event({'source': self, 'event': 'hit_die', 'roll': hit_die_roll})
            self.heal(hit_die_roll.result())

    def grappled(self):
        return 'grappled' in self.statuses

    def do_grapple(self, target):
        if not target.immune_to_condition('grappled'):
            self.grappling.append(target)

    def is_grappling(self):
        return len(self.grappling) > 0

    def grappling_targets(self):
        return self.grappling

    # @param target [Natural20::Entity]
    def ungrapple(self, target):
        if target in self.grappling:
            self.grappling.remove(target)
        if self in target.grapples:
            target.grapples.remove(self)
        escape_dcs = target.attributes.get('grapple_escape_dcs') if isinstance(getattr(target, 'attributes', None), dict) else None
        if isinstance(escape_dcs, dict):
            escape_dcs.pop(getattr(self, 'entity_uid', None), None)
            if not escape_dcs:
                target.attributes.pop('grapple_escape_dcs', None)
        if len(target.grapples)==0 and 'grappled' in target.statuses:
            target.statuses.remove('grappled')


    def unconscious(self):
        return not self.dead() and 'unconscious' in self.statuses

    def conscious(self):
        return not self.dead() and not self.unconscious()

    def poisoned(self):
        if 'poisoned' not in self.statuses and not self.has_effect('poisoned'):
            return False
        if self.immune_to_condition('poisoned'):
            return False
        if self.eval_effect('poisoned', opts={'value': self.statuses}):
            return True
        return 'poisoned' in self.statuses

    def invisible(self):
        if 'invisible' not in self.statuses:
            return False
        return not self.has_effect('invisibility_suppressed')
    
    def opaque(self, _origin):
        return False
    
    def damage_threshold(self):
        return 0
    
    def passable(self, _origin):
        return True
    
    def token_image_transform(self):
        return None

    def stand(self):
        self.statuses.remove('prone')
        # An innate flyer that was dropped out of the sky takes to the air
        # again once it is back on its feet (docs/ELEVATION.md).
        self.retake_flight_if_possible()

    def retake_flight_if_possible(self):
        """Restore the flying flag for a creature with a flying speed it can
        still use. The flag only means "has a flying speed it can use"; a
        grounded innate flyer (after a fall) gets it back, while a
        magic-granted flight that ended does not."""
        if self.flying or getattr(self, '_granted_flight', False):
            return
        if (self.fly_speed() or 0) <= 0 or self.incapacitated() or self.prone():
            return
        self.fly()

    def standing_jump_distance(self):
        if not self.ability_scores.get('str'):
            return 0
        return int(self.strength() / 2)

    def resistant_to(self, damage_type, source=None, weapon=None):
        """Check if entity resists the given damage type.

        ``source`` is the attacking entity (used to check for magical
        weapons/equipment). ``weapon`` is the weapon dict (optional —
        inferred from ``source`` when omitted).

        Creatures with "non-magical bludgeoning/piercing/slashing"
        resistances ignore the resistance when the attacker wields a
        magical weapon (``magical: true`` in the weapon definition).
        """
        for res in self.effective_resistances():
            if isinstance(weapon, dict) and weapon.get('ignores_resistance') == damage_type:
                return False
            # Handle "non-magical <type>" resistances
            if res.startswith('non-magical '):
                base_type = res[len('non-magical '):]
                if base_type == damage_type and not self._is_attack_magical(source, weapon):
                    return True
            elif res == damage_type:
                return True
        return False

    def _is_attack_magical(self, source=None, weapon=None):
        """Return True when the attack originates from a magical source.

        Magical weapons (``magical: true``) and spells count as magical.
        """
        from natural20.utils.item_mechanics import magic_active
        if weapon is not None:
            if weapon.get('magical', False) and magic_active(source, weapon):
                return True
        if source is not None:
            # Check equipped weapons for magical property
            if hasattr(source, 'equipped_weapons') and hasattr(source, 'session'):
                for wkey in source.equipped_weapons(source.session):
                    w = source.session.load_weapon(wkey)
                    if w and w.get('magical', False) and magic_active(source, w, wkey):
                        return True
            # Spells are inherently magical
            if hasattr(source, 'current_spell') and source.current_spell:
                return True
        return False

    def immune_to(self, damage_type, source=None, weapon=None):
        return damage_type in self.effective_immunities()

    def effective_immunities(self):
        base = list(self.damage_immunities or [])
        for damage_type in self.equipped_item_list('damage_immunities'):
            if damage_type not in base:
                base.append(damage_type)
        if self.has_effect('immunity_override'):
            return self.eval_effect('immunity_override', { "stacked": True, "value" : base})
        return base

    def equipped_skill_modifiers(self, skill):
        """Advantage/disadvantage sources from equipped gear for ``skill``.

        Items list skills in ``skill_advantage``; armor's ``stealth_disadvantage``
        (or ``disadvantage: [stealth]``) imposes disadvantage on Stealth.
        """
        advantages, disadvantages = [], []
        try:
            equipped = self.equipped_items() or []
        except Exception:
            return advantages, disadvantages
        for item in equipped:
            if skill in (item.get('skill_advantage') or []) and item.get('magic_active', True):
                advantages.append(f"item:{item['name']}")
            if skill == 'stealth' and item.get('stealth_disadvantage'):
                disadvantages.append(f"item:{item['name']}")
        return advantages, disadvantages

    def equipped_item_resistances(self):
        """Damage types resisted by equipped gear (item YAML ``resistances``)."""
        return self.equipped_item_list('resistances')

    def equipped_item_list(self, key):
        """Union of a list-valued item YAML key (``resistances``,
        ``damage_immunities``, ``condition_immunities``) over equipped gear
        whose magic is active (attuned when required)."""
        found = []
        try:
            equipped = self.equipped_items() or []
        except Exception:
            return found
        for item in equipped:
            if not item.get('magic_active', True):
                continue
            for value in item.get(key) or []:
                if value and value not in found:
                    found.append(value)
        return found

    def _base_resistances(self):
        base = list(self.resistances or [])
        for damage_type in self.equipped_item_resistances():
            if damage_type not in base:
                base.append(damage_type)
        return base

    def effective_resistances(self):
        base = self._base_resistances()
        if self.has_effect('resistance_override'):
            return self.eval_effect('resistance_override', { "stacked": True, "value" : base})
        # Barbarian - Rage (5e SRD): while raging, gain resistance to
        # bludgeoning, piercing, and slashing damage (heavy armor voids
        # the rage benefits).
        if getattr(self, 'is_raging', None) and self.is_raging() and not self.wearing_heavy_armor():
            for dt in ['bludgeoning', 'piercing', 'slashing']:
                if dt not in base:
                    base.append(dt)
        return base

    def disengage(self, battle):
        entity_state = battle.entity_state_for(self)
        if entity_state and 'disengage' in entity_state.get('statuses', []):
            return True
        return False
    
    def do_disengage(self, battle):
        entity_state = battle.entity_state_for(self)
        entity_state['statuses'].add('disengage')

    def has_reaction(self, battle):
        if not battle:
            return True

        if getattr(self, '_in_shell', False):
            return False

        if self.has_effect('slow') or 'slowed' in getattr(self, 'statuses', []):
            return False

        # SRD 5.2.1 p. 184 (Incapacitated): "You can't take any action, Bonus
        # Action, or Reaction." This covers Unconscious, Paralyzed, Stunned,
        # Petrified and Sleep too, whenever the condition starts. The unspent
        # Reaction itself stays: it is used up only when taken (p. 10).
        if self.incapacitated():
            return False

        # Turn Undead (SRD 5.1 "The turned creature can't take reactions";
        # 2024 Incapacitated): fear-table turn rider blocks all reactions.
        from natural20.utils.fear import blocked_from_reactions
        if blocked_from_reactions(self):
            return False

        return battle.entity_state_for(self).get('reaction', 0) > 0

    def has_action(self, battle):
        if not battle:
            return True

        return battle.entity_state_for(self).get('action', 0) > 0

    def has_bonus_action(self, battle):
        if not battle:
            return True

        return battle.entity_state_for(self).get('bonus_action', 0) > 0

    def hidden(self):
        return 'hidden' in self.statuses
    
    def do_squeeze(self):
        if 'squeezed' not in self.statuses:
            self.statuses.append('squeezed')

    def unsqueeze(self):
        if 'squeezed' in self.statuses:
            self.statuses.remove('squeezed')

    def preception_check(self, battle):
        entity_state = battle.entity_state_for(self)
        if not entity_state:
            return 0

        return entity_state.get('active_perception', 0)
    
    def grapple(self, target):
        if not hasattr(self, 'grappling'):
            self.grappling = []
        self.grappling.append(target)

    def is_flying(self):
        if self.flying and getattr(self, '_granted_flight', False) and not self.fly_speed():
            # A temporary fly speed (elixir, spell) ran out: come back down.
            # PHB flying movement: losing the speed means the creature falls
            # (docs/ELEVATION.md), so the drop is resolved, not swallowed.
            self._granted_flight = False
            self.fall_if_airborne(cause='loses the flight that held them up')
        return bool(self.flying)

    def fly(self):
        if self.fly_speed():
            _undo.save_attrs(self, 'flying', 'altitude_ft', '_granted_flight')
            self.flying = True

    def can_hover(self) -> bool:
        """YAML ``hover: true`` (SRD "fly 60 ft. (hover)"): the creature does
        not drop out of the air when knocked prone or incapacitated."""
        from natural20.utils.elevation_falls import can_hover
        return can_hover(self)

    def is_airborne(self) -> bool:
        """True while the creature hovers above its square (altitude > 0)."""
        return float(getattr(self, 'altitude_ft', 0.0) or 0.0) > 0.0

    def fall_if_airborne(self, battle=None, session=None, source=None,
                         cause: str = 'falls'):
        """Drop this creature from its hover altitude and resolve the fall.

        Used when the creature can no longer stay up: its granted flight ran
        out, the Fly / Gaseous Form / Wind Walk spell ended, a polymorph form
        with wings reverted. Returns feet fallen.
        """
        from natural20.utils.elevation_falls import flight_lost_fall
        return flight_lost_fall(self, battle=battle,
                                session=session or self.session,
                                source=source, cause=cause)

    def check_airborne(self, battle=None, source=None):
        """PHB flying movement: a flying creature that is knocked prone, has
        its speed reduced to 0 or is otherwise deprived of the ability to move
        falls, unless it can hover or is held aloft by magic.

        Checked at the top of the creature's turn (and by the prone /
        unconscious paths) so sleep, stun, paralysis, a zero flying speed or a
        reverted beast form drop a flyer in the same round they hit it.
        Returns feet fallen.
        """
        if not self.flying or not self.is_airborne():
            return 0.0
        from natural20.utils.elevation_falls import (flight_lost_fall,
                                                     incapacitated_fall)
        if (self.fly_speed() or 0) <= 0:
            return flight_lost_fall(self, battle=battle, session=self.session,
                                    source=source, cause='can no longer fly and falls')
        if self.incapacitated() or self.prone() or (self.speed() or 0) <= 0:
            # PHB: knocked prone, speed reduced to 0 (restrained), or otherwise
            # deprived of the ability to move.
            return incapacitated_fall(
                self, battle=battle, session=self.session, source=source,
                cause='is taken out of the fight in mid-air and falls')
        return 0.0

    def fly_speed(self):
        """Flying speed: YAML ``speed_fly`` raised by ``fly_speed`` effects (elixirs, spells)."""
        base = self.properties.get('speed_fly') or 0
        if self.has_effect('fly_speed'):
            base = self.eval_effect('fly_speed', {'stacked': True, 'value': base}) or base
        return base

    def climb_speed(self):
        """Climbing speed: YAML ``speed_climb`` (PHB: climbing normally costs
        1 extra foot per foot climbed; a climb speed uses that speed
        instead). Raised by ``climb_speed`` effects."""
        base = self.properties.get('speed_climb') or 0
        if self.has_effect('climb_speed'):
            base = self.eval_effect('climb_speed', {'stacked': True, 'value': base}) or base
        return base

    def land(self):
        _undo.save_attrs(self, 'flying', 'altitude_ft')
        self.flying = False
        self.altitude_ft = 0.0
    
    def floor_elevation_ft(self, battle_map=None):
        m = battle_map
        if m is None and hasattr(self, 'session') and self.session is not None:
            m = self.session.map_for_entity(self)
        if m is None:
            return 0.0
        floor = getattr(m, 'stack_floor', None)
        if floor is not None:
            return float(floor.elevation_ft)
        # Per-square terrain elevation on a plain (non-stack) map.
        if getattr(m, 'has_elevation', lambda: False)():
            try:
                pos = m.entity_or_object_pos(self)
            except Exception:
                pos = None
            if pos is not None:
                return m.elevation_ft_at(pos[0], pos[1])
        return 0.0

    def elevation_ft(self, battle_map=None):
        return self.floor_elevation_ft(battle_map) + float(getattr(self, 'altitude_ft', 0.0) or 0.0)

    def standing_height_ft(self):
        from natural20.utils.entity_height import standing_height_ft as _standing_height_ft
        return _standing_height_ft(self)

    def eye_height_ft(self):
        from natural20.utils.entity_height import eye_height_ft as _eye_height_ft
        return _eye_height_ft(self)

    def sight_elevation_ft(self, battle_map=None):
        """Floor elevation + flying altitude + standing eye height for 3D LOS."""
        return self.elevation_ft(battle_map) + self.eye_height_ft()

    def sight_world_position(self, battle_map=None):
        wp = self.world_position(battle_map)
        if wp is None:
            return None
        from natural20.map_stack import WorldCoord
        return WorldCoord(wp.x, wp.y, wp.elevation_ft + self.eye_height_ft())

    def world_position(self, battle_map=None):
        m = battle_map
        if m is None and hasattr(self, 'session') and self.session is not None:
            m = self.session.map_for_entity(self)
        if m is None:
            return None
        pos = m.entity_or_object_pos(self)
        if pos is None:
            return None
        stack = getattr(m, 'map_stack', None)
        if stack is None:
            from natural20.map_stack import WorldCoord
            return WorldCoord(pos[0], pos[1], self.elevation_ft(m))
        wx, wy, elev = stack.local_to_world(m.name, pos[0], pos[1])
        from natural20.map_stack import WorldCoord
        return WorldCoord(wx, wy, elev + float(getattr(self, 'altitude_ft', 0.0) or 0.0))

    def can_fly(self):
        return self.fly_speed() or None
    
    def entered_melee(self, map, entity, pos_x, pos_y):
        """Whether ``entity`` at ``(pos_x, pos_y)`` is inside this creature's melee reach.

        Grid range is the Chebyshev square count (SRD 5.2.1 "Playing on a Grid"):
        a diagonal neighbour is 5 feet, and two squares away on a diagonal is
        10 feet. Reach weapons threaten that second square.
        """
        entity_1_sq = map.entity_squares(self)
        entity_2_sq = map.entity_squares_at_pos(entity, pos_x, pos_y)
        reach = self.melee_distance()
        feet = getattr(map, 'feet_per_grid', 5) or 5
        elev = getattr(map, '_elevation_distance_grids', None)

        for entity_1_pos in entity_1_sq:
            for entity_2_pos in entity_2_sq:
                cur_x, cur_y = entity_1_pos
                sx, sy = entity_2_pos
                squares = max(abs(cur_x - sx), abs(cur_y - sy))
                if callable(elev):
                    squares = max(squares, elev((cur_x, cur_y), (sx, sy)))
                if squares * feet <= reach:
                    return True

        return False
    
    def hand_slots_required(self, item):
        if item['type'] == 'armor':
            return 0.0
        elif item['two_handed']:
            if item.get('one_handed_when_mounted') and self.properties.get('mount_uid'):
                return 1.0
            return 2.0
        else:
            return 1.0

    def used_hand_slots(self, weapon_only=False):
        equipped_items = [item for item in self.equipped_items() if item['subtype'] == 'weapon' or (not weapon_only and item['type'] == 'shield')]
        hand_slots = sum(self.hand_slots_required(item) for item in equipped_items)

        # A Light weapon still takes a hand (SRD 5.2.1 p. 89). A
        # grapple also occupies one (p. 182), but is not another weapon
        # for features such as Dueling. Being grappled uses no hands.
        if not weapon_only:
            hand_slots += len(self.grappling_targets())
        return hand_slots
    
    def make_prone(self):
        self.do_prone()

    def make_standing(self):
        self.stand()

    def use(self, entity, result, session=None):
        raise NotImplementedError("Entity.use must be implemented by subclasses")
    
    def vulnerable_to(self, damage_type):
        return damage_type in self.damage_vulnerabilities

    def exhaustion_level(self) -> int:
        """Current Exhaustion levels (0–6). Separate from damage-type tags."""
        level = getattr(self, "_exhaustion_level", None)
        if level is None and isinstance(getattr(self, "properties", None), dict):
            level = self.properties.get("exhaustion_level", 0)
        try:
            return max(0, min(6, int(level or 0)))
        except (TypeError, ValueError):
            return 0

    def set_exhaustion_level(self, level: int) -> None:
        self._exhaustion_level = max(0, min(6, int(level)))
        if isinstance(getattr(self, "properties", None), dict):
            self.properties["exhaustion_level"] = self._exhaustion_level

    def d20_test_modifier(self) -> int:
        """Campaign-ruleset modifier applied to attacks, checks, saves, initiative."""
        session = getattr(self, "session", None)
        ruleset = getattr(session, "ruleset", None) if session is not None else None
        if ruleset is None:
            return 0
        return int(ruleset.d20_test_exhaustion_penalty(self.exhaustion_level()))

    def surprised(self) -> bool:
        from natural20.utils.item_mechanics import cannot_be_surprised
        if cannot_be_surprised(self):
            return False
        return bool(getattr(self, "_surprised", False) or (
            isinstance(getattr(self, "properties", None), dict)
            and self.properties.get("surprised")
        ))

    def set_surprised(self, value: bool = True) -> None:
        self._surprised = bool(value)

    def initiative_bonus(self):
        bonus = self.dex_mod()
        if self.class_feature('rakish_audacity'):
            bonus += self.cha_mod()
        if self.class_feature('alert'):
            session = getattr(self, "session", None)
            ruleset = getattr(session, "ruleset", None) if session is not None else None
            if ruleset is not None and ruleset.alert_feat_model() == "proficiency_bonus_and_swap":
                bonus += self.proficiency_bonus()
            else:
                bonus += 5
        from natural20.utils.class_mechanics import class_initiative_bonus
        bonus += class_initiative_bonus(self)
        bonus += self.d20_test_modifier()
        return bonus

    def initiative(self, battle=None):
        advantage = False
        disadvantage = False
        if self.invisible():
            advantage = True
        if self.class_feature('battle_readiness'):
            advantage = True
        session = getattr(self, "session", None)
        ruleset = getattr(session, "ruleset", None) if session is not None else None
        if self.surprised() and ruleset is not None:
            if ruleset.surprise_model() == "initiative_disadvantage":
                disadvantage = True
        roll = DieRoll.roll_with_lucky(self, DieRoll.d20(self.initiative_bonus()), description="initiative",
                                       advantage=advantage,
                                       disadvantage=disadvantage,
                                       battle=battle)
        value = float(roll.result()) + self.ability_scores.get('dex') / 100.0
        # Generic ``initiative_dice`` effects (Gift of Alacrity): extra dice
        # added to the initiative result.
        try:
            extra_dice = self.eval_effect('initiative_dice', {'stacked': True, 'value': []})
        except Exception:
            extra_dice = []
        for die in (extra_dice or []):
            try:
                value += int(DieRoll.roll(str(die), description="initiative_bonus",
                                          entity=self, battle=battle).result())
            except Exception:
                continue
        if battle:
            battle.event_manager.received_event({ "source": self,
                                     "event": "initiative",
                                     "roll": roll,
                                     "value" : value})
        else:
            self.event_manager.received_event({ "source": self,
                                        "event": "initiative",
                                        "roll": roll,
                                        "value" : value})
        return value

    @property
    def ability_scores(self):
        base = self.__dict__.get('_base_ability_scores')
        properties = self.__dict__.get('properties')
        if not isinstance(properties, dict) or not properties.get('equipped'):
            return base
        from natural20.utils.item_mechanics import adjusted_ability_scores
        return adjusted_ability_scores(self, base)

    @ability_scores.setter
    def ability_scores(self, value):
        self.__dict__['_base_ability_scores'] = value

    def strength(self):
        _str = self.ability_scores.get('str')
        if self.has_effect('strength_override'):
          _str = self.eval_effect('strength_override', { "strength" : _str})
        return _str

    def str_mod(self):
        return self.modifier_table(self.strength())

    def con_mod(self):
        return self.modifier_table(self.ability_scores.get('con'))

    def wis_mod(self):
        return self.modifier_table(self.ability_scores.get('wis'))

    def cha_mod(self):
        return self.modifier_table(self.ability_scores.get('cha'))

    def int_mod(self):
        return self.modifier_table(self.ability_scores.get('int'))

    def dex_mod(self):
        return self.modifier_table(self.ability_scores.get('dex'))
    
    def ability_score_dex(self):
        return self.ability_scores.get('dex')
    
    def ability_score_str(self):
        return self.strength()

    def ability_score_con(self):
        return self.ability_scores.get('con')

    def ability_score_int(self):
        return self.ability_scores.get('int')

    def ability_score_wis(self):
        return self.ability_scores.get('wis')

    def ability_score_cha(self):
        return self.ability_scores.get('cha')
    
    def casted_leveled_spells(self, battle=None):
        if battle:
            return len(battle.entity_state_for(self).get('casted_level_spells', [])) > 0
        return False

    def modifier_table(self, value):
        mod_table = [[0, 1, -5],
                     [1, 1, -5],
                     [2, 3, -4],
                     [4, 5, -3],
                     [6, 7, -2],
                     [8, 9, -1],
                     [10, 11, 0],
                     [12, 13, 1],
                     [14, 15, 2],
                     [16, 17, 3],
                     [18, 19, 4],
                     [20, 21, 5],
                     [22, 23, 6],
                     [24, 25, 7],
                     [26, 27, 8],
                     [28, 29, 9],
                     [30, 30, 10]]

        for low, high, mod in mod_table:
            if value is None:
                return None
            if low <= value <= high:
                return mod
        return None
    
    def drop_concentration(self):
        if self.concentration:
            _undo.save_attrs(self, 'concentration')
            self.session.event_manager.received_event({
                    'source': self, 'event': 'concentration_end',
                    'effect': self.concentration})
            self.concentration = None

    def dismiss_effect(self, effect, opts={}):
        if opts is None:
            opts = {}
        
        if self.concentration == effect:
            self.drop_concentration()

        dismiss_count = 0
        if hasattr(effect, 'action') and effect.action and \
            hasattr(effect.action, 'target') and effect.action.target:
            # Multi-target spells carry a sequence (list from the web UI,
            # tuple from the auto-targeting builder) of target entities.
            if isinstance(effect.action.target, (list, tuple, set)):
                for target in effect.action.target:
                    if hasattr(target, 'remove_effect'):
                        dismiss_count += target.remove_effect(effect, opts)
            else:
                dismiss_count = effect.action.target.remove_effect(effect, opts)

        # Once the target-side pass removed this cast, this entity's own
        # entries for it (its casted_effects bookkeeping) are gone too. Match
        # the object by identity only from here on: a name-matching fallback
        # would tear down other casters' casts of the same spell instead.
        own_opts = dict(opts)
        if dismiss_count:
            own_opts['_allow_id_fallback'] = False
        dismiss_count += self.remove_effect(effect, own_opts)
        return dismiss_count

    def remove_effect(self, effect, opts={}):
        def resolve_effect(effect_id):
            for f in self.casted_effects:
                entry_effect = f.get('effect')
                if isinstance(entry_effect, str) and entry_effect == effect_id:
                    return entry_effect
                if getattr(entry_effect, 'id', None) == effect_id:
                    return entry_effect
            return None

        if isinstance(effect, str):
            resolved = resolve_effect(effect)
            if not resolved:
                return 0
            if isinstance(resolved, str):
                before = len(self.casted_effects)
                self.casted_effects = [
                    f for f in self.casted_effects if f.get('effect') != resolved
                ]
                return before - len(self.casted_effects)
            effect = resolved

        def entry_id(f):
            return getattr(f.get('effect'), 'id', None)

        effect_id = getattr(effect, 'id', None)
        has_source = effect_id is not None and getattr(effect, 'source', None) is not None

        # Match the *exact cast*: entries that only share the spell's YAML
        # id belong to other casters/casts (two clerics both Bless the same
        # ally) and must survive when one cast is dismissed. Identity is
        # used whenever the exact object is registered somewhere; otherwise
        # fall back to id matching (covers effect instances re-created by
        # save/load).
        all_entries = list(effect.source.casted_effects) if has_source else []
        for value in self.effects.values():
            all_entries += value
        for value in self.entity_event_hooks.values():
            all_entries += value
        allow_id_fallback = opts.get('_allow_id_fallback', True)
        by_identity = (any(f.get('effect') is effect for f in all_entries)
                       or not allow_id_fallback)

        def matches(f):
            if by_identity:
                return f.get('effect') is effect
            return effect_id is not None and entry_id(f) == effect_id

        removed_effects = []

        if has_source:
            for f in effect.source.casted_effects:
                if matches(f):
                    removed_effects.append(f)

            kept_casts = [
                f for f in effect.source.casted_effects if not matches(f)
            ]
            _undo.replace_contents(effect.source.casted_effects, kept_casts)

        dismiss_count = 0

        new_effects = {}
        for key, value in self.effects.items():
            kept = []
            for f in value:
                if matches(f):
                    removed_effects.append(f)
                    dismiss_count += 1
                else:
                    kept.append(f)
            new_effects[key] = kept
        _undo.replace_contents(self.effects, new_effects)

        new_entity_event_hooks = {}
        for key, value in self.entity_event_hooks.items():
            delete_hooks = [f for f in value if matches(f)]
            dismiss_count += len(delete_hooks)
            new_entity_event_hooks[key] = [f for f in value if f not in delete_hooks]
        _undo.replace_contents(self.entity_event_hooks, new_entity_event_hooks)

        # call the dismiss hooks (once per distinct entry)
        seen = []
        for f in removed_effects:
            if any(f is s for s in seen):
                continue
            seen.append(f)
            if f.get('effect') and hasattr(f['effect'], 'dismiss'):
                f['effect'].dismiss(self, f, opts)

        return dismiss_count

    def wearing_armor(self):
        return any(item['type'] in ['armor', 'shield'] for item in self.equipped_items())

    def wearing_heavy_armor(self):
        """True when an equipped armor has the heavy subtype (SRD Rage,
        Unarmored Defense and similar "if you aren't wearing heavy armor"
        features consult this)."""
        try:
            equipped = self.equipped_items() or []
        except Exception:
            return False
        for item in equipped:
            if item.get('type') == 'armor' and item.get('subtype') == 'heavy':
                return True
        return False

    def has_multiattack(self):
        return self.properties.get('multiattack', None) is not None

    def _turn_start_position(self, battle):
        try:
            pos = battle.map_for(self).position_of(self)
            return [int(pos[0]), int(pos[1])] if pos else None
        except Exception:
            return None

    def reset_turn(self, battle):
        # Turn boundary half #2 (resource refresh): journaled with the
        # start-turn anchor token so rewind_to_turn_start stops here and
        # the combatant is left ready-to-act (see natural20.undo).
        token = ('turn', id(battle), int(getattr(battle, 'turn_seq', 0) or 0))
        with _undo.transaction(kind='turn_boundary', label='reset_turn',
                               actor=self, token=token, battle=battle,
                               force=True):
            return self._reset_turn_inner(battle)

    def _reset_turn_inner(self, battle):
        entity_state = battle.entity_state_for(self)
        if not entity_state:
            raise ValueError("entity has not been added to the battle yet")
        # Out-of-battle Savage Attacker bookkeeping does not survive a turn.
        self._savage_attacker_used = False

        from natural20.utils.legendary_actions import legendary_pool_size
        total_legendary_actions = legendary_pool_size(self)

        # Expire Help granted by this helper at the start of the helper's next turn (SRD 5.2.1 pp. 182-183)
        for _helped in list(self.helping_with):
            _helped.help_actions.pop(self, None)
            if hasattr(_helped, '_help_action_skills'):
                _helped._help_action_skills.pop(self, None)
        self.helping_with.clear()

        entity_state.update({
            'action': 1,
            'bonus_action': 1,
            'reaction': 1,
            'reaction_spell': 1,
            'movement': self.speed(),
            'free_object_interaction': 1,
            'active_perception': 0,
            'active_perception_disadvantage': 0,
            'two_weapon': None,
            'martial_arts_pending': False,
            'hew_pending': None,
            'granted_attack': None,
            'post_attack_teleport': 0,
            'fancy_footwork_targets': set(),
            'savage_attacker_used': False,
            'action_surge': None,
            'multiattack_started': False,
            'casted_level_spells': [],
            'casted_spells': [],
            'positions_entered': {},
            'turn_start_position': self._turn_start_position(battle),
            # Feet actually moved this turn (Charge trait checks).
            'movement_used_ft': 0,
            'legendary_actions': total_legendary_actions,
            # Attacks resolved this turn (Reckless Attack must be declared
            # on/before the first one).
            'attacks_this_turn': 0,
        })

        # Reaction step window (Mantle of Inspiration and friends,
        # natural20/utils/reaction_steps.py): the window closes when the
        # creature's next turn begins — until then the step may be taken at
        # any point (out-of-turn moves through the /action route convert to
        # it automatically).
        from natural20.utils import reaction_steps
        reaction_steps.clear_step_window(battle, self)

        self._reset_spiritual_weapon(battle)

        # Help expires at the start of the helper's next turn (handled above), not the recipient's.

        # Reaction step windows (Mantle of Inspiration, see
        # natural20/utils/reaction_steps.py) do not survive to your own
        # next turn: the reaction refreshed, the moment passed.
        if entity_state.pop('reaction_step', None) is not None:
            try:
                battle.event_manager.received_event({
                    'event': 'reaction_step_end', 'source': self,
                })
            except Exception:
                pass

        try:
            from natural20.weapon_mastery import expire_mastery_start_of_turn
            expire_mastery_start_of_turn(self, battle)
        except Exception:
            pass

        battle.dismiss_distract(self)

        if 'dodge' in entity_state['statuses']:
            entity_state['statuses'].remove('dodge')

        if 'disengage' in entity_state['statuses']:
            entity_state['statuses'].remove('disengage')

        battle.event_manager.received_event({'source': self, 'event': 'start_of_turn', 'battle': battle})
        self.resolve_trigger('start_of_turn', {'battle': battle})
        try:
            from natural20.combat_script import process_combat_script
            process_combat_script(self, battle)
        except Exception:
            pass
        self._cleanup_effects()
        # An innate flyer that was knocked out of the sky is airborne again on
        # its own feet; then check whether it can still stay up.
        self.retake_flight_if_possible()
        # PHB flying movement: a flyer whose Fly spell expired, whose beast
        # form ended, or that is asleep / stunned / paralyzed falls at the top
        # of its turn (docs/ELEVATION.md), before the turn status is logged.
        try:
            self.check_airborne(battle=battle)
        except Exception:
            pass
        battle.event_manager.received_event({'source': self, 'event': 'turn_status', 'battle': battle})

        if self.properties.get('mount_controlled'):
            from natural20.utils.mounted_combat import begin_controlled_turn
            begin_controlled_turn(self, battle)

        if not self.has_multiattack():
            return entity_state

        self.initialize_multiattack(battle)
        return entity_state

    def initialize_multiattack(self, battle):
        entity_state = battle.entity_state_for(self)
        multiattack_groups = {}
        for a in self.properties.get("actions", []):
            if a.get("multiattack_group"):
                group = a["multiattack_group"]
                multiattack_groups.setdefault(group, []).append(a["name"])

        from natural20.utils.multiattack import multiattack_combos, narrow_multiattack_groups
        entity_state["multiattack_combos"] = multiattack_combos(self)
        entity_state["multiattack"] = multiattack_groups
        narrow_multiattack_groups(entity_state)
        entity_state["multiattack_hits"] = {}
        for a in self.properties.get("actions", []):
            if a.get("multiattack_group"):
                group = a["multiattack_group"]
                entity_state["multiattack_hits"][group] = {}

        return entity_state

    def _reset_spiritual_weapon(self, battle):
        if self.has_casted_effect('spiritual_weapon'):
          weapon_effect = None
          for effect in self.casted_effects:
            if effect.get('effect').id == 'spiritual_weapon':
              spiritual_weapon = effect['effect'].spiritual_weapon
              weapon_effect = effect
              break

          assert spiritual_weapon, "spiritual_weapon not found"
          assert isinstance(spiritual_weapon, Entity), "spiritual_weapon is not an Entity"

          if weapon_effect.get('expiration') and weapon_effect['expiration'] > self.session.game_time:
            spiritual_weapon.reset_turn(battle)

    def restrained(self):
        c_restrained = self.eval_effect('restrained_override', { "stacked": True, "value" : False})
        if c_restrained:
            return c_restrained
        return 'restrained' in self.statuses

    def cantrip_level(self):
        """Level that drives cantrip damage scaling (5th/11th/17th)."""
        return self.level()

    def resolve_trigger(self, event_type, opts=None) -> list:
        results = []
        if opts is None:
            opts = {}
        if event_type in self.entity_event_hooks:
            available_hooks = [effect for effect in self.entity_event_hooks[event_type] if not effect.get('expiration') or effect['expiration'] > self.session.game_time]
            if len(available_hooks) == 0:
                return []

            for active_hook in available_hooks:
                try:
                    _temp_results = getattr(active_hook['handler'], active_hook['method'])(
                        self,
                        {
                            **opts,
                            'effect': active_hook['effect'],
                            'source': active_hook.get('source') or opts.get('source'),
                        },
                    )
                except GameLoopControl:
                    # Control-flow exceptions (AsyncReactionHandler,
                    # BardicInspirationPrompt, ManualControl, ...) must
                    # propagate to the coordinating layer.
                    raise
                except Exception:
                    # A broken event hook (e.g. on_attack_hit) must not break
                    # the game loop; log it and skip its contribution.
                    logger.exception(
                        "Event hook %s.%s failed on %s",
                        type(active_hook['handler']).__name__,
                        active_hook['method'],
                        self,
                    )
                    _temp_results = []
                if _temp_results:
                    results.extend(_temp_results)
        return results

    def update_state(self, state):
        if state == 'active':
            self.is_passive = False
        elif state == 'passive':
            self.is_passive = True
        elif state == 'prone':
            self.do_prone()
        elif state == 'unconscious':
            self.make_unconscious()
        elif state == 'conscious':
            self.make_conscious()
        elif state == 'dead':
            self.make_dead()
        elif state == 'untargettable':
            self.targettable = False


    def do_grappled_by(self, grappler):
        if not self.immune_to_condition('grappled'):
            if 'grappled' not in self.statuses:
                self.statuses.append('grappled')
            if grappler not in self.grapples:
                self.grapples.append(grappler)
            return grappler.do_grapple(self)

    def grappled_by(self, grappler) -> bool:
        return grappler in self.grapples

    def escape_grapple_from(self, grappler):
        if grappler in self.grapples:
            self.grapples.remove(grappler)
        escape_dcs = self.attributes.get('grapple_escape_dcs')
        if isinstance(escape_dcs, dict):
            escape_dcs.pop(getattr(grappler, 'entity_uid', None), None)
            if not escape_dcs:
                self.attributes.pop('grapple_escape_dcs', None)
        if len(self.grapples) == 0 and 'grappled' in self.statuses:
            self.statuses.remove('grappled')
        grappler.ungrapple(self)
        self.resolve_trigger('escape_grapple_from', {'grappler': grappler})

    def _cleanup_effects(self):
        self._maybe_expire_swarm_centipede_venom()
        expired = []
        seen = set()
        for value in list(self.effects.values()):
            for f in value:
                if not (f.get('expiration') and f['expiration'] <= self.session.game_time):
                    continue
                entry_effect = f.get('effect')
                if entry_effect is None or id(entry_effect) in seen:
                    continue
                seen.add(id(entry_effect))
                expired.append(entry_effect)
        for entry_effect in expired:
            if isinstance(entry_effect, str):
                _undo.replace_contents(self.effects, {
                    k: [f for f in v if f.get('effect') != entry_effect]
                    for k, v in self.effects.items()
                })
            else:
                self.dismiss_effect(entry_effect)

        _undo.replace_contents(self.entity_event_hooks, {k: [f for f in value if not f.get('expiration') or f['expiration'] > self.session.game_time] for k, value in self.entity_event_hooks.items()})

        delete_casted_effects = [f for f in self.casted_effects if f.get('expiration') and f['expiration'] <= self.session.game_time]
        for effect in delete_casted_effects:
            entry_effect = effect.get('effect')
            if isinstance(entry_effect, str):
                self.casted_effects = [f for f in self.casted_effects if f is not effect]
            else:
                self.dismiss_effect(entry_effect)


    # Checks if an entity still has an action available
    # @param battle [Natural20::Battle]
    def action(self, battle=None):
        if battle is None:
            return True

        entity_state = battle.entity_state_for(self)
        if entity_state is None:
            return True

        return (entity_state.get('action', 0) > 0)

    def total_actions(self, battle):
        if battle:
            entity_state = battle.entity_state_for(self)
            if not entity_state:
                return 1

            return entity_state.get('action')
        else:
            return 1

    def total_reactions(self, battle):
        if battle:
            entity_state = battle.entity_state_for(self)
            if not entity_state:
                return 1
            return entity_state.get('reaction')
        else:
            return 1

    def total_legendary_actions(self, battle):
        if battle:
            entity_state = battle.entity_state_for(self)
            if not entity_state:
                return 0
            return entity_state.get('legendary_actions')
        else:
            return 0

    def free_object_interaction(self, battle):
        if battle is None:
            return True

        entity_state = battle.entity_state_for(self)
        if entity_state is None:
            return True

        return (entity_state.get('free_object_interaction', 0) > 0)

    def total_bonus_actions(self, battle):
        if battle is None:
            return 1

        entity_state = battle.entity_state_for(self)
        if entity_state is None:
            return 1

        return entity_state.get('bonus_action')

    def available_movement(self, battle):
        if battle is None:
            return self.speed()

        if self.grappled() or self.unconscious():
            return 0

        if getattr(battle, 'legendary_phase', None) and battle.legendary_phase == self.entity_uid:
            move_options = getattr(self, 'legendary_move_options', None)
            return self.speed() if callable(move_options) and move_options(battle) else 0

        entity_state = battle.entity_state_for(self)
        if entity_state:
            remaining = entity_state.get('movement')
            if remaining is None:
                return self.speed()
            # A 0 current speed (restrained, shell defense, ...) leaves no
            # movement even if the turn's budget was granted earlier. (A
            # plain speed drop mid-turn does not claw back Dash's extra
            # movement, so this only fails closed at 0.)
            if self.speed() <= 0:
                return 0
            return remaining
        else:
            return self.speed()

    def available_spells(self, battle, touch=False):
        return []

    def castable_spells_by_level(self, battle):
        """Spells the entity can cast right now, grouped by spell level."""
        from natural20.actions.spell_action import SpellAction

        spells_by_level = {}
        for spell_name, details in self.spell_list(battle).items():
            if details.get('disabled'):
                continue
            if not SpellAction.can_cast(self, battle, spell_name):
                continue
            level = details['level']
            spells_by_level.setdefault(level, []).append(spell_name)
        for level in spells_by_level:
            spells_by_level[level].sort()
        return spells_by_level

    def familiar(self):
      return self.properties.get('familiar', False)

    def speed(self):
        if self.restrained():
            return 0

        # SRD 5.2.1: Paralyzed, Petrified and Unconscious each say "Speed 0.
        # Your Speed is 0 and can't increase." (the 2014 SRD says the same
        # creatures "can't move"); the engine's ``sleep`` status is the Sleep
        # spell's Unconscious equivalent. Stunned carries no Speed clause in
        # 2024 (issue #34 Q5) — a stunned creature keeps its Speed — but 2014
        # Stunned says "can't move", so the ruleset decides.
        statuses = getattr(self, 'statuses', ())
        if ('paralyzed' in statuses or 'unconscious' in statuses
                or 'petrified' in statuses or 'sleep' in statuses
                or 'dead' in statuses):
            return 0
        if 'stunned' in statuses:
            ruleset = getattr(getattr(self, 'session', None), 'ruleset', None)
            if ruleset is None or ruleset.stunned_sets_speed_zero():
                return 0

        c_speed = self.fly_speed() if self.is_flying() else self.properties['speed']

        if self.has_effect('speed_override'):
            c_speed = self.eval_effect('speed_override', { "stacked": True, "value" : c_speed})

        from natural20.weapon_mastery import apply_speed_reduction
        return apply_speed_reduction(self, c_speed)
    
    def swim_speed(self):
        return self.properties.get('speed_swim', 0)
    
    def stable(self):
        return 'stable' in self.statuses
    
    def prone(self):
        return 'prone' in self.statuses

    def use_reckless_attack(self):
        self.reckless_attack_active = True

    def is_reckless(self):
        if bool(getattr(self, 'reckless_attack_active', False)):
            return True
        if self.properties.get('reckless'):
            return True
        return 'reckless' in getattr(self, 'statuses', [])
    
    def do_prone(self, battle=None, force_mount_fall=False, check_mount=True):
        if not self.immune_to_condition('prone'):
            if 'prone' not in self.statuses:
                self.statuses.append('prone')
                if check_mount and (self.properties.get('mount_uid') or self.properties.get('rider_uid')):
                    from natural20.utils.mounted_combat import prone_mount_or_rider
                    prone_mount_or_rider(self, battle, force_fall=force_mount_fall)
            # PHB flying movement: a flyer knocked prone in mid-air falls
            # unless it can hover or is held aloft by magic (docs/ELEVATION.md).
            if self.flying and self.is_airborne():
                if battle is None:
                    try:
                        from natural20.utils.combat_comms import battle_for
                        battle = battle_for(self)
                    except Exception:
                        battle = None
                from natural20.utils.elevation_falls import incapacitated_fall
                incapacitated_fall(self, battle=battle, session=self.session,
                                   cause='is knocked prone in mid-air and falls')

    # Hides the entity in battle with a specified stealth value
    # @param battle [Natural20::Battle]
    # @param stealth [Integer]
    def do_hide(self, stealth):
        if stealth is None:
            raise ValueError("stealth cannot be None")
        if 'hidden' not in self.statuses:
            self.statuses.append('hidden')
        self.hidden_stealth = stealth

    def squeezed(self):
        return 'squeezed' in self.statuses
    
    def do_dodge(self, battle):
        entity_state = battle.entity_state_for(self)
        entity_state['statuses'].add('dodge')

    def incapacitated(self, battle=None):
        incapacitated = 'incapacitated' in self.statuses or 'unconscious' in self.statuses or \
            'sleep' in self.statuses or 'dead' in self.statuses or \
            'paralyzed' in self.statuses or 'stunned' in self.statuses or \
            'petrified' in self.statuses
        if incapacitated and self.concentration is not None and not getattr(self, '_concentration_breaking', False):
            # SRD 5.2.1 "Incapacitated" / "Concentration": your Concentration
            # ends immediately if you have the Incapacitated condition.
            self._concentration_breaking = True
            try:
                self.dismiss_effect(self.concentration)
            finally:
                self._concentration_breaking = False
        state = getattr(self, '_wild_shape_state', None) or {}
        if incapacitated and state.get('keep_hp_and_type') and not getattr(self, '_wild_shape_reverting', False):
            from natural20.entity_class import wild_shape
            self._wild_shape_reverting = True
            try:
                wild_shape.revert(self, battle=battle)
            finally:
                self._wild_shape_reverting = False
        return incapacitated

    def end_dodge(self, battle=None):
        """Drop the Dodge marker: SRD Dodge says "The benefit of this
        action ends early if you are incapacitated or if you lose your
        speed" (Nov-23 report item 3: a dodger knocked out and healed
        before its next turn must not still be dodging)."""
        battles = []
        if battle is not None:
            battles.append(battle)
        else:
            try:
                from natural20.utils.combat_comms import battle_for
                found = battle_for(self)
                if found is not None:
                    battles.append(found)
            except Exception:
                pass
        for battle in battles:
            try:
                entity_state = battle.entity_state_for(self)
            except Exception:
                entity_state = None
            if entity_state is not None and 'dodge' in entity_state.get('statuses', ()):
                entity_state['statuses'].remove('dodge')

    def dodge(self, battle):
        if not battle:
            return False

        entity_state = battle.entity_state_for(self)
        if not entity_state:
            return False

        if 'dodge' in entity_state.get('statuses', []) and (
                self.incapacitated() or self.grappled() or self.speed() <= 0):
            # Dodge ended the moment the dodger became incapacitated or lost
            # its speed (SRD 5.2.1: "ends early if you are incapacitated or
            # if you lose your speed"). Grapple/restraint set the speed to 0
            # — the engine models the grappled 0 through the movement budget,
            # `restrained`/0-speed overrides through speed() — so a dodging
            # creature that gets grabbed no longer imposes Disadvantage. The
            # eager clear (make_unconscious) plus this read-side guard make
            # the rule hold even if the creature is healed before its next
            # turn would have cleared it.
            self.end_dodge(battle)
            return False

        return 'dodge' in entity_state.get('statuses', [])
    
    def break_stealth(self):
        if 'hidden' in self.statuses:
            self.statuses.remove('hidden')
        self.hidden_stealth = None

    # @param map [Natural20::BattleMap]
    def _push_step_ok(self, map, from_sq, to_sq):
        """A push step needs an open square.

        Elevation edges: a creature can be shoved / blown **off** a ledge (the
        fall is resolved by ``elevation_falls.forced_move_fall`` where the push
        ends), but it cannot be forced **up** a wall it could not climb, so
        only upward-blocked edges stop the push. See docs/ELEVATION.md.
        """
        if not map.placeable(self, to_sq[0], to_sq[1]):
            return False
        if getattr(map, 'has_elevation', lambda: False)():
            try:
                if map.elevation_blocks_edge(from_sq, to_sq, self):
                    from natural20.utils import elevation as elevation_rules
                    return not elevation_rules.forced_move_edge_blocks(
                        map, from_sq, to_sq, self)
            except Exception:
                pass
        return True

    def push_from(self, map, pos_x, pos_y, distance=5):
        x, y = map.entity_or_object_pos(self)
        effective_token_size = self.token_size() - 1
        ofs_x, ofs_y = 0, 0

        if pos_x in range(x, x + effective_token_size + 1) and pos_y not in range(y, y + effective_token_size + 1):
            ofs_y = distance if pos_y < y else -distance
        elif pos_y in range(y, y + effective_token_size + 1) and pos_x not in range(x, x + effective_token_size + 1):
            ofs_x = distance if pos_x < x else -distance
        elif [pos_x, pos_y] == [x - 1, y - 1]:
            ofs_x = distance
            ofs_y = distance
        elif [pos_x, pos_y] == [x + effective_token_size + 1, y - 1]:
            ofs_x = -distance
            ofs_y = distance
        elif [pos_x, pos_y] == [x - 1, y + effective_token_size + 1]:
            ofs_x = distance
            ofs_y = -distance
        elif [pos_x, pos_y] == [x + effective_token_size + 1, y + effective_token_size + 1]:
            ofs_x = -distance
            ofs_y = -distance
        else:
            # Source isn't strictly adjacent (e.g. caller is reach-attacking
            # from 2 squares away, or token sizes/effects pushed the source
            # one square off the bounding ring). Fall back to a directional
            # push along the sign of the delta from the bounding box so the
            # turn doesn't crash with a 500.
            if pos_x < x:
                ofs_x = distance
            elif pos_x > x + effective_token_size:
                ofs_x = -distance
            if pos_y < y:
                ofs_y = distance
            elif pos_y > y + effective_token_size:
                ofs_y = -distance
            if ofs_x == 0 and ofs_y == 0:
                # Source overlaps target; nothing to push from.
                return x, y

        # convert to squares
        ofs_x //= map.feet_per_grid
        ofs_y //= map.feet_per_grid

        # If no movement is needed, return current position
        if ofs_x == 0 and ofs_y == 0:
            return x, y
        
        # Find the furthest valid position by stepping along the push direction
        furthest_x, furthest_y = x, y
        
        # Calculate step direction
        step_x = 1 if ofs_x > 0 else (-1 if ofs_x < 0 else 0)
        step_y = 1 if ofs_y > 0 else (-1 if ofs_y < 0 else 0)
        
        # For straight-line movement (horizontal or vertical), step one square at a time
        if ofs_x == 0:  # Pure vertical movement
            for step in range(1, abs(ofs_y) + 1):
                next_x = x
                next_y = y + step * step_y
                if self._push_step_ok(map, (furthest_x, furthest_y), (next_x, next_y)):
                    furthest_x, furthest_y = next_x, next_y
                else:
                    break
        elif ofs_y == 0:  # Pure horizontal movement
            for step in range(1, abs(ofs_x) + 1):
                next_x = x + step * step_x
                next_y = y
                if self._push_step_ok(map, (furthest_x, furthest_y), (next_x, next_y)):
                    furthest_x, furthest_y = next_x, next_y
                else:
                    break
        else:  # Diagonal movement - step along the longer axis and interpolate the shorter
            max_steps = max(abs(ofs_x), abs(ofs_y))
            for step in range(1, max_steps + 1):
                # Calculate interpolated position
                progress = step / max_steps
                next_x = x + int(ofs_x * progress)
                next_y = y + int(ofs_y * progress)

                if self._push_step_ok(map, (furthest_x, furthest_y), (next_x, next_y)):
                    furthest_x, furthest_y = next_x, next_y
                else:
                    break
        
        # If we couldn't move at all from the starting position, return current position
        # This maintains backward compatibility while allowing entities to "not move" rather than fail completely
        return furthest_x, furthest_y

    def trigger_event(self, event_name, battle, session, map, event):
        if event_name in self.event_handlers:
            callback = self.event_handlers[event_name]
            event['trigger'] = event_name
            return callback(battle, session, self, map, event)

    def npc(self):
        return False

    def has_effect(self, effect_type):
        # Hot path: called from Map.passable / size / token_size during every
        # A* neighbor test and every rendered tile's LOS check. Scan the raw
        # equipped item definitions instead of equipped_items(), which builds
        # a full 40-key display dict (_to_item) per item on every call.
        # Same semantics: item effects only count while attuned/magic-active.
        from natural20.utils.item_mechanics import is_attuned
        for k in self.properties.get('equipped', []):
            item = self.session.load_thing(k)
            if not item:
                raise Exception(f"unknown item {k}")
            if not is_attuned(self, k, item):
                continue
            effects = item.get('effect', [])
            if isinstance(effects, str):
                effects = [effects]
            for effect in effects:
                if effect == 'protection' or (
                    effect == 'cloak_of_protection'
                    and effect_type == 'saving_throw_override'
                ):
                    effect_obj = ProtectionEffect(self)
                    if hasattr(effect_obj, effect_type):
                        return True

        if effect_type not in self.effects:
            return False

        if not self.effects[effect_type]:
            return False

        active_effects = [effect for effect in self.effects[effect_type] if not effect.get('expiration') or effect['expiration'] > self.session.game_time]

        return bool(active_effects)

    # @param map [Natural20::BattleMap]
    # @param target_position [Array<Integer,Integer>]
    # @param adjacent_only [Boolean] If false uses melee distance otherwise uses fixed 1 square away
    def melee_squares(self, map, target_position=None, adjacent_only=False, squeeze=None) -> List[Tuple[int, int]]:
        """Squares this creature threatens with melee from its current body.

        Reach is a Chebyshev ring around the creature's BODY squares: every
        square within ``melee_distance`` of ANY body square, minus the body
        itself (issue #6 item 4: the old anchor-offset math collapsed a 2x2
        creature's ring to 8 wrong cells and, with ``adjacent_only``, leaked
        the body's own cells because tuples were tested against lists). For
        a Medium creature this is the classic 8-cell ring; a Large 2x2
        creature with 5 ft reach threatens the 12 cells directly around it.
        While squeezed the body is the reduced footprint, matching the
        squares the token actually occupies on the map.
        """
        if squeeze is None:
            squeeze = self.squeezed()
        cur_x, cur_y = target_position or map.entity_or_object_pos(self)
        body = set(tuple(sq) for sq in map.entity_squares_at_pos(self, cur_x, cur_y, squeeze))

        if adjacent_only:
            step = 1
        else:
            melee_fn = getattr(self, 'melee_distance', None)
            melee_distance = melee_fn() if callable(melee_fn) else None
            if melee_distance is None or melee_distance <= 0:
                # Entities with no melee attack still interact with adjacent squares.
                melee_distance = 5
            feet_per_grid = map.feet_per_grid if map.feet_per_grid and map.feet_per_grid > 0 else 5
            step = max(1, int(melee_distance // feet_per_grid))

        result: List[Tuple[int, int]] = []
        seen = set()
        for (bx, by) in sorted(body):
            for x_off in range(-step, step + 1):
                for y_off in range(-step, step + 1):
                    if x_off == 0 and y_off == 0:
                        continue
                    position = (bx + x_off, by + y_off)
                    if position in body or position in seen:
                        continue
                    if (position[0] < 0) or (position[0] >= map.size[0]) or (position[1] < 0) or (position[1] >= map.size[1]):
                        continue
                    seen.add(position)
                    result.append(position)
        return result

    # Retrieves the item count of an item in the entity's inventory
    # @param inventory_type [str]
    # @return [int]
    def item_count(self, inventory_type):
        if self.inventory is None:
            return 0

        total = 0
        if inventory_type in self.inventory:
            try:
                total += int(self.inventory[inventory_type].get('qty', 0) or 0)
            except (TypeError, ValueError):
                pass
        if hasattr(self, 'iter_nested_inventory'):
            for _container, content in self.iter_nested_inventory():
                content_type = content.get('type') or content.get('item')
                if content_type != inventory_type:
                    continue
                try:
                    total += int(content.get('qty', 0) or 0)
                except (TypeError, ValueError):
                    continue
        return total
    
    def attack_roll_mod(self, weapon):
        modifier = self.attack_ability_mod(weapon)

        if self.proficient_with_weapon(weapon):
            modifier += self.proficiency_bonus()

        # Archery fighting style: attack rolls only, not damage.
        if weapon.get('type') == 'ranged_attack' and self.class_feature('archery'):
            modifier += 2

        from natural20.utils.item_mechanics import effective_item_meta
        weapon = effective_item_meta(self, weapon)
        # Magic weapon bonus to attack rolls
        magic_bonus = weapon.get('magic_bonus', 0)
        if magic_bonus:
            modifier += magic_bonus
        from natural20.utils.class_mechanics import enhancement_bonus
        modifier += enhancement_bonus(self, weapon)

        modifier += self.d20_test_modifier()
        return modifier


    def attack_ability_mod(self, weapon):
        override = getattr(self, '_spellcasting_attack_ability_override', None)
        if override:
            short = {
                'strength': 'str', 'dexterity': 'dex', 'constitution': 'con',
                'intelligence': 'int', 'wisdom': 'wis', 'charisma': 'cha',
                'str': 'str', 'dex': 'dex', 'con': 'con',
                'int': 'int', 'wis': 'wis', 'cha': 'cha',
            }.get(str(override).lower())
            if short:
                return getattr(self, f'{short}_mod')()
            return self.ability_mod(override) or 0

        modifier = 0

        if weapon['type'] == 'melee_attack':
            weapon_properties = weapon.get('properties', [])
            if weapon_properties is None:
                weapon_properties = []
            # Monk - Martial Arts: may use DEX in place of STR for monk
            # weapons and unarmed strikes (5e SRD).
            if (
                getattr(self, 'class_feature', None)
                and self.class_feature('martial_arts')
                and getattr(self, 'is_monk_weapon', None)
                and self.is_monk_weapon(weapon)
            ):
                modifier = max(self.str_mod(), self.dex_mod())
            elif 'finesse' in weapon_properties:
                modifier = max(self.str_mod(), self.dex_mod())
            else:
                modifier = self.str_mod()
        elif weapon['type'] == 'ranged_attack':
            modifier = self.dex_mod()

        return modifier

    def proficient_with_weapon(self, weapon):
        if isinstance(weapon, str):
            weapon = self.session.load_thing(weapon)

        if weapon['name'] == 'Unarmed Attack':
            return True

        proficiency_types = self.properties.get('weapon_proficiencies', [])
        for prof in proficiency_types:
            if weapon['proficiency_type'] and (prof in weapon['proficiency_type'] or prof == weapon['name'].replace(" ", "_")):
                return True

        return False

    def equipped_weapons(self, session, valid_weapon_types=['ranged_attack', 'melee_attack']):
        weapon_attacks = []
        for item in self.properties.get('equipped', []):
            weapon_detail = session.load_weapon(item)
            if weapon_detail is None:
                continue
            if weapon_detail['type'] not in valid_weapon_types:
                continue
            if 'ammo' in weapon_detail and not self.item_count(weapon_detail['ammo']) > 0:
                continue
            weapon_attacks.append(item)

        return weapon_attacks

    def equipped_items(self):
        equipped_arr = self.properties.get('equipped', [])
        equipped_list = []
        for k in equipped_arr:
            item = self.session.load_thing(k)
            if not item:
                raise Exception(f"unknown item {k}")
            equipped_list.append(self._to_item(k, item))

        return equipped_list
    
    def unequipped_items(self):
        inventory = self.inventory
        unequipped_list = []
        for k in inventory.keys():
            item = self.session.load_thing(k)
            if not item.get('equippable', False):
                continue

            if not item:
                raise Exception(f"unknown item {k}")
            item_info = self._to_item(k, item)
            item_info['qty'] = inventory[k]['qty']
            unequipped_list.append(item_info)

        return unequipped_list
    
    def equipped_armor(self):
        return [item for item in self.equipped_items() if item['type'] in ['armor', 'shield']]
    
    def equipped_metallic_armor(self):
        return [item for item in self.equipped_items() if item['type'] == 'armor' and item['metallic']]
    
    def is_familiar(self):
        return self.properties.get('familiar')

    def proficient_with_equipped_armor(self):
        shields_and_armor = self.equipped_armor()
        if len(shields_and_armor) == 0:
            return True

        for item in shields_and_armor:
            if not self.proficient_with_armor(item['name']):
                return False

        return True

    def save_throw(self, save_type, battle=None, opts=None):
        """
        Perform a saving throw for the entity.

        Pass ``opts['dc']`` when the save resolves against a DC so traits that
        react to a failed save (Legendary Resistance) can apply. Probability
        estimates must not pass it.
        """
        if opts is None:
            opts = {}
        save_roll = self._roll_save_throw(save_type, battle, opts)
        if opts.get('dc') is not None and battle is not None:
            from natural20.utils.luck_points import luck_on_own_roll
            save_roll = luck_on_own_roll(self, save_roll, opts['dc'], battle=battle,
                                         roll_kind=f"{save_type}_saving_throw")
            from natural20.utils.class_mechanics import try_save_assist
            save_roll = try_save_assist(self, save_roll, opts['dc'], save_type, battle=battle)
        if opts.get('dc') is not None:
            from natural20.utils.save_auto_success import try_save_auto_success
            save_roll = try_save_auto_success(self, save_roll, opts['dc'], save_type, opts, battle=battle)
            from natural20.utils.monster_traits import try_legendary_resistance
            save_roll = try_legendary_resistance(self, save_roll, opts['dc'], save_type, battle=battle,
                                                 concentration=opts.get('concentration'))
        return save_roll

    def _roll_save_throw(self, save_type, battle, opts):
        # AI hit-chance estimates set opts['estimated']: the d20 (and Bless
        # dice) are parsed, not rolled, so scoring never consumes the game
        # RNG and never shifts later dice in the fight.
        estimated = bool(opts.get('estimated'))
        auto_fail = next((s for s in ('paralyzed', 'stunned') if s in self.statuses), None)
        if save_type in ('strength', 'dexterity') and auto_fail:
            return DieRoll.roll(
                "1", battle=battle, entity=self,
                description=f"dice_roll.{save_type}_saving_throw ({auto_fail}, auto-fail)",
                estimated=estimated,
            )

        modifier = self.ability_mod(save_type)
        if modifier is None:
            raise ValueError(f"invalid ability {save_type}")

        modifier += self.proficiency_bonus() if self.proficient(f"{save_type}_save") else 0
        modifier += self.d20_test_modifier()
        from natural20.utils.item_mechanics import item_save_bonus
        modifier += item_save_bonus(self)
        op = '+' if modifier >= 0 else ''

        advantages = []
        disadvantages = []

        if save_type in ['dexterity', 'strength'] and not self.proficient_with_equipped_armor():
            disadvantages.append('armor_proficiency_missing')

        if self.restrained() and save_type == 'dexterity':
            disadvantages.append('restrained')

        if opts.get('is_magical', False):
            if save_type in ['intelligence', 'wisdom', 'charisma'] and self.class_feature('gnome_cunning'):
                advantages.append('gnome_cunning')
            if self.class_feature('spell_resistance'):
                advantages.append('spell_resistance')
            elif self.class_feature('magic_resistance') or (self.properties or {}).get('magic_resistance'):
                advantages.append('magic_resistance')

        race_save_advantage = (getattr(self, 'race_properties', None) or {}).get('save_advantage') or {}
        if save_type in (race_save_advantage.get('abilities') or []):
            advantages.append(race_save_advantage.get('source') or 'racial_trait')

        # Holy Ward (Holy Nimbus, natural20/utils/holy_nimbus.py): advantage
        # on saves forced by a Fiend or Undead, when the caller passed
        # opts['source'].
        from natural20.utils.holy_nimbus import holy_ward_save_advantage
        if holy_ward_save_advantage(self, opts.get('source')):
            advantages.append('holy_ward')

        save_tags = opts.get('save_tags') or []
        if isinstance(save_tags, str):
            save_tags = [save_tags]
        if save_tags:
            try:
                equipped = self.equipped_items() or []
            except Exception:
                equipped = []
            for item in equipped:
                if not item.get('magic_active', True):
                    continue
                if set(save_tags) & set(item.get('save_advantage_against') or []):
                    advantages.append(f"item:{item['name']}")

        frightened_check = False
        if opts.get('condition') == 'frightened' or opts.get('saving_throw_type') == 'frightened':
            frightened_check = True
        conditions = opts.get('conditions')
        if isinstance(conditions, (list, tuple)) and 'frightened' in conditions:
            frightened_check = True
        if frightened_check and self.class_feature('fearless'):
            advantages.append('fearless')

        save_conditions = [opts.get('condition'), opts.get('saving_throw_type')]
        if isinstance(conditions, (list, tuple)):
            save_conditions.extend(conditions)
        if any(save_conditions):
            from natural20.utils.auras import aura_condition_save_advantage
            aura_name = aura_condition_save_advantage(self, save_conditions, battle)
            if aura_name:
                advantages.append(aura_name)

        if save_type == 'constitution' and opts.get('concentration') is not None:
            from natural20.utils.feat_mechanics import has_benefit
            if has_benefit(self, 'concentration_advantage'):
                advantages.append('concentration_advantage')

        if getattr(self, '_in_shell', False):
            if save_type in ('strength', 'constitution'):
                advantages.append('shell_defense')
            elif save_type == 'dexterity':
                disadvantages.append('shell_defense')

        # Barbarian - Rage (5e SRD): advantage on Strength saving throws
        # (rage benefits require not wearing heavy armor).
        if save_type == 'strength' and getattr(self, 'is_raging', None) and self.is_raging() \
                and not self.wearing_heavy_armor():
            advantages.append('rage')

        extra_dis = opts.get('disadvantage') or opts.get('disadvantages')
        if extra_dis:
            if isinstance(extra_dis, str):
                extra_dis = [extra_dis]
            disadvantages.extend(extra_dis)
        extra_adv = opts.get('advantage') or opts.get('advantages')
        if extra_adv:
            if isinstance(extra_adv, str):
                extra_adv = [extra_adv]
            advantages.extend(extra_adv)

        if self.has_effect('save_advantage_modifier'):
            save_adv, save_dis = self.eval_effect(
                'save_advantage_modifier', {
                    'value': [[], []],
                    'ability': save_type,
                    'save_type': save_type,
                    'battle': battle,
                },
            )
            advantages.extend(save_adv or [])
            disadvantages.extend(save_dis or [])

        has_advantage = len(advantages) > 0
        has_disadvantage = len(disadvantages) > 0
        # 5e: if modifier and feature both apply to the same roll, they cancel
        # out and the die is rolled normally.
        if has_advantage and has_disadvantage:
            has_advantage = has_disadvantage = False
        advantage_str = ",".join(advantages) if len(advantages) > 0 else ""
        disadvantage_str = ",".join(disadvantages) if len(disadvantages) > 0 else ""
        save_roll = DieRoll.roll(f"d20{op}{modifier}", advantage=has_advantage, disadvantage=has_disadvantage, battle=battle, entity=self,
                            description=f"dice_roll.{save_type}_saving_throw", advantage_str=advantage_str, disadvantage_str=disadvantage_str,
                            estimated=estimated)
        if not hasattr(save_roll, 'metadata'):
            save_roll.metadata = {}
        save_roll.metadata['is_saving_throw'] = True
        save_roll.metadata['roll_kind'] = 'saving_throw'
        save_roll.metadata['save_type'] = save_type

        if self.has_effect('saving_throw_override'):
            save_roll = self.eval_effect('saving_throw_override', { 'save_roll' : save_roll })

        if self.has_effect('bless'):
            save_roll += DieRoll.roll("1d4", description="bless", entity=self, battle=battle,
                                      estimated=estimated)

        if self.has_effect('bane'):
            bane_pen = DieRoll.roll("1d4", description="bane", entity=self, battle=battle,
                                    estimated=estimated)
            save_roll += DieRoll.roll("-" + str(bane_pen.result()), entity=self, battle=battle,
                                      estimated=estimated)

        if save_type == 'constitution' and opts.get('concentration') is not None:
            from natural20.utils.attack_penalties import penalty_dice, subtract_dice
            save_roll = subtract_dice(save_roll, penalty_dice(self, 'concentration_save_penalty',
                                                              {'battle': battle}),
                                      roller=self, battle=battle)

        # Generic, additive modifier hook for new effects (Bardic Inspiration,
        # Bless variants, paladin auras, etc.). Effects register against
        # 'save_modifier' and may return either a numeric bonus or a
        # ``DieRoll`` to add to the roll. The hook is consulted last so it
        # composes with the legacy bless/bane handling above without
        # changing behavior for entities that have no such effect.
        if self.has_effect('save_modifier'):
            mod = self.eval_effect('save_modifier', {
                'stacked': True, 'value': 0,
                'ability': save_type, 'battle': battle,
            })
            if mod:
                if hasattr(mod, 'result'):
                    save_roll += mod
                else:
                    sign = '+' if int(mod) >= 0 else ''
                    save_roll += DieRoll.roll(f"{sign}{int(mod)}",
                                              description="save_modifier",
                                              entity=self, battle=battle)

        # Phase 3 modifier registry: any effect that registered a
        # ``save_roll`` modifier (Bardic Inspiration, paladin auras, etc.)
        # contributes here. ``value`` may be an int or a dice string.
        registry_mods = self.collect_modifiers('save_roll', {
            'ability': save_type, 'battle': battle,
        })
        for entry in registry_mods:
            v = entry['value']
            if isinstance(v, str) and v:
                save_roll += DieRoll.roll(v, description=f"save_modifier:{entry.get('source')}",
                                          entity=self, battle=battle)
            else:
                try:
                    iv = int(v)
                except Exception:
                    continue
                if iv == 0:
                    continue
                sign = '+' if iv >= 0 else ''
                save_roll += DieRoll.roll(f"{sign}{iv}",
                                          description=f"save_modifier:{entry.get('source')}",
                                          entity=self, battle=battle)

        from natural20.utils.auras import aura_save_bonus
        aura_bonus, aura_name = aura_save_bonus(self, battle)
        if aura_bonus:
            save_roll += DieRoll.roll(f"+{aura_bonus}", description=f"save_modifier:{aura_name}",
                                      entity=self, battle=battle)

        from natural20.sidekick import consume_inspiring_help
        save_roll = consume_inspiring_help(self, save_roll, battle=battle)

        hook_results = self.resolve_trigger(
            'save_resolved',
            {'save_roll': save_roll, 'save_type': save_type, 'battle': battle},
        )
        if hook_results:
            for hook_event in hook_results:
                if hook_event.get('type') == 'dismiss_effect':
                    self.dismiss_effect(hook_event['effect'])

        return save_roll

    def skills(self):
        return self.properties.get('skills', [])

    ARMOR_PROFICIENCY_KEYS = frozenset({
        'light_armor', 'medium_armor', 'heavy_armor', 'shields', 'shield',
    })
    _ARMOR_PROFICIENCY_ORDER = (
        'light_armor', 'medium_armor', 'heavy_armor', 'shields', 'shield',
    )

    def _proficiency_list(self, *values):
        items = []
        seen = set()
        for value in values:
            if not value:
                continue
            if isinstance(value, str):
                value = [value]
            for raw in value:
                key = str(raw or '').strip()
                if not key:
                    continue
                lowered = key.lower()
                if lowered in seen:
                    continue
                seen.add(lowered)
                items.append(key)
        return items

    def weapon_proficiencies(self):
        return self._proficiency_list(self.properties.get('weapon_proficiencies'))

    def tool_proficiencies(self):
        return self._proficiency_list(
            self.properties.get('tool_proficiencies'),
            self.properties.get('tools'),
        )

    def other_proficiencies(self):
        """Split armor / weapon / tool proficiencies for character sheet display."""
        armor = []
        weapons = []
        seen_armor = set()
        for raw in self.weapon_proficiencies() or []:
            key = str(raw or '').strip()
            if not key:
                continue
            lowered = key.lower()
            if lowered in self.ARMOR_PROFICIENCY_KEYS or lowered.endswith('_armor'):
                if lowered not in seen_armor:
                    seen_armor.add(lowered)
                    armor.append(key)
            else:
                weapons.append(key)
        ordered_armor = []
        for canonical in self._ARMOR_PROFICIENCY_ORDER:
            for item in armor:
                if item.lower() == canonical:
                    ordered_armor.append(item)
        for item in armor:
            if item.lower() not in set(self._ARMOR_PROFICIENCY_ORDER):
                ordered_armor.append(item)
        return {
            'armor': ordered_armor,
            'weapons': weapons,
            'tools': self.tool_proficiencies(),
        }

    def proficient(self, prof):
        return (prof in self.properties.get('skills', []) or
                prof in self.properties.get('tools', []) or
                prof in self.properties.get('weapon_proficiencies', []) or
                prof in [f"{p}_save" for p in self.properties.get('saving_throw_proficiencies', [])])

    def proficient_with_armor(self, item):
        armor = self.session.load_thing(item)
        if not armor:
            raise Exception(f"unknown item {item}")
        if armor['type'] not in ['armor', 'shield']:
            raise Exception(f"not armor {item}")

        if armor['type'] == 'armor':
            return self.proficient(f"{armor['subtype']}_armor")
        
        elif armor['type'] == 'shield':
            return self.proficient('shields')

        return False

    def _to_item(self, k, item):
        from natural20.utils.item_mechanics import is_attuned
        disadvantage = item.get('disadvantage') or []
        if isinstance(disadvantage, str):
            disadvantage = [disadvantage]
        stealth_disadvantage = bool(item.get('stealth_disadvantage')) or (
            'stealth' in [str(entry).lower() for entry in disadvantage]
        )
        return {
            'name': k,
            'ac' : item.get('ac', None),
            'description': item.get('description', None),
            'flavor': item.get('flavor_text') or item.get('flavor') or item.get('lore'),
            'bonus_ac' : item.get('bonus_ac', None),
            'damage' : item.get('damage', None),
            'damage_2' : item.get('damage_2', None),
            'damage_type' : item.get('damage_type', None),
            'range' : item.get('range', None),
            'range_max' : item.get('range_max', None),
            'label': item.get('label', str(item.get('name')).capitalize()),
            'image': item.get('image', k),
            'icon': item.get('icon') or f"/assets/items/{item.get('image', k)}.png",
            'type': item.get('type'),
            'subtype': item.get('subtype'),
            'light': item.get('properties') and 'light' in item.get('properties', []),
            'two_handed': item.get('properties') and 'two_handed' in item.get('properties', []),
            'one_handed_when_mounted': bool(item.get('one_handed_when_mounted')),
            'light_properties': item.get('light'),
            'proficiency_type': item.get('proficiency_type'),
            'metallic': bool(item.get('metallic')),
            'properties': item.get('properties'),
            'effect': item.get('effect', []),
            'qty': 1,
            'equipped': True,
            'weight': item.get('weight'),
            'cost': item.get('cost'),
            'rarity': item.get('rarity'),
            'magical': bool(item.get('magical') or (item.get('magic_bonus') or 0)),
            'magic_bonus': item.get('magic_bonus') or 0,
            'requires_attunement': bool(item.get('requires_attunement')),
            'magic_active': is_attuned(self, k, item),
            'stealth_disadvantage': stealth_disadvantage,
            'resistances': list(item.get('resistances') or []),
            'damage_immunities': list(item.get('damage_immunities') or []),
            'condition_immunities': list(item.get('condition_immunities') or []),
            'spell_attack_bonus': item.get('spell_attack_bonus') or 0,
            'spell_attack_ignore_cover': list(item.get('spell_attack_ignore_cover') or []),
            'skill_advantage': list(item.get('skill_advantage') or []),
            'save_advantage_against': list(item.get('save_advantage_against') or []),
            'thrown': item.get('thrown'),
            'ammo': item.get('ammo'),
            'hp_regained': item.get('hp_regained'),
            'weapon_mastery': item.get('weapon_mastery') or item.get('mastery'),
            'usable': bool(item.get('usable')),
            'consumable': bool(item.get('consumable')),
            'equippable': bool(item.get('equippable')),
        }

    def item_card(self, item_name, container_name=None):
        """Return a display dict for the character-sheet item card modal."""
        from natural20.utils.item_card import build_item_card
        return build_item_card(self, item_name, container_name=container_name)

    def attunement_status(self, force=False):
        """Attunement panel model for the character sheet (see ``natural20/utils/attunement.py``)."""
        from natural20.utils.attunement import attunement_status
        return attunement_status(self, force=force)
    # Removes Item from inventory
    # @param ammo_type [str]
    # @param amount [int]
    # @return [dict]
    def deduct_item(self, ammo_type, amount=1, container_name=None):
        from natural20.concern.inventory import item_unit_uses, snapshot_inventory_entry

        if container_name:
            if not hasattr(self, 'remove_from_container'):
                return None
            removed = self.remove_from_container(container_name, ammo_type, amount)
            return removed or None

        if ammo_type in (self.inventory or {}):
            entry = self.inventory[ammo_type]
            removed = snapshot_inventory_entry(entry, amount)
            if not removed:
                return None

            try:
                qty = int(entry.get('qty', 0) or 0)
            except (TypeError, ValueError):
                qty = 0
            try:
                remove_qty = int(removed.get('qty', 0) or 0)
            except (TypeError, ValueError):
                remove_qty = 0

            if remove_qty <= 0 or (qty > 0 and remove_qty > qty):
                return None

            entry['qty'] = qty - remove_qty
            uses = item_unit_uses(entry, qty)
            if uses is not None:
                entry['uses_remaining'] = uses[remove_qty:]
            if entry['qty'] <= 0:
                self.inventory.pop(ammo_type, None)
            return removed

        if hasattr(self, 'iter_nested_inventory') and hasattr(self, 'remove_from_container'):
            try:
                need = max(1, int(amount))
            except (TypeError, ValueError):
                need = 1
            for nested_container, content in self.iter_nested_inventory():
                content_type = content.get('type') or content.get('item')
                if content_type != ammo_type:
                    continue
                try:
                    nested_qty = int(content.get('qty', 0) or 0)
                except (TypeError, ValueError):
                    nested_qty = 0
                if nested_qty < need:
                    continue
                removed = self.remove_from_container(nested_container, ammo_type, need)
                return removed or None
        return None
    
    # Removes an item from the inventory
    # @param ammo_type [Symbol,String]
    # @param amount [Integer]
    # @return [Hash]
    def remove_item(self, ammo_type, amount=1):
        return self.deduct_item(ammo_type, amount)


    # Adds an item to your inventory
    # @param ammo_type [Symbol,String]
    # @param amount [Integer]
    # @param source_item [Object]
    def add_item(self, ammo_type, amount=1, source_item=None):
        from natural20.concern.inventory import merge_inventory_entry, snapshot_inventory_entry

        try:
            add_qty = max(1, int(amount))
        except (TypeError, ValueError):
            add_qty = 1

        received = source_item
        if received is not None and not isinstance(received, dict):
            received = snapshot_inventory_entry({'type': ammo_type, 'qty': add_qty})
        elif received is not None:
            received = snapshot_inventory_entry(received, add_qty)

        if ammo_type not in self.inventory:
            payload = received or {'type': ammo_type, 'qty': 0}
            self.inventory[ammo_type] = {
                'type': payload.get('type') or ammo_type,
                'qty': 0,
            }
            merge_inventory_entry(self.inventory[ammo_type], payload, add_qty)
            return

        merge_inventory_entry(self.inventory[ammo_type], received, add_qty)

    def spell_list_classes_for(self, spell):
        """Lower-cased class keys whose slots/modifiers can cast *spell*:
        the spell's own ``spell_list_classes`` plus classes that borrow
        another class's list (e.g. an Eldritch Knight casting wizard spells
        from ``fighter`` slots)."""
        keys = [str(c).lower() for c in (spell or {}).get('spell_list_classes', []) or []]
        borrowed = getattr(self, 'borrowed_spell_list_classes', None)
        mapping = borrowed() if callable(borrowed) else {}
        for source_list, caster_class in (mapping or {}).items():
            if source_list in keys and caster_class not in keys:
                keys.append(caster_class)
        return keys

    def spell_source_ability(self, spell):
        """Casting ability for a spell granted outside a class (race, feat), from
        the sheet's ``spell_abilities: {spell_slug: ability}`` map."""
        spell_id = (spell or {}).get('id') if isinstance(spell, dict) else spell
        abilities = (self.properties or {}).get('spell_abilities') or {}
        ability = abilities.get(spell_id) if spell_id else None
        if not ability:
            return None
        from natural20.entity_class.data_driven import normalize_ability
        return normalize_ability(ability)

    def spell_attack_modifier_for(self, spell):
        spell_classes = self.spell_list_classes_for(spell)
        class_types = spell_classes if spell_classes else ['wizard']
        attack_modifers = [self.spell_attack_modifier(class_type=class_type.lower()) for class_type in class_types]
        ability = self.spell_source_ability(spell)
        if ability:
            attack_modifers.append(self.proficiency_bonus() + self.ability_mod(ability))
        return max(attack_modifers) + self.item_spell_attack_bonus()

    def item_spell_attack_bonus(self):
        """Sum of item YAML ``spell_attack_bonus`` over equipped, active gear
        (Wand of the War Mage, Rod of the Pact Keeper)."""
        total = 0
        try:
            equipped = self.equipped_items() or []
        except Exception:
            return 0
        for item in equipped:
            if not item.get('magic_active', True):
                continue
            try:
                total += int(item.get('spell_attack_bonus') or 0)
            except (TypeError, ValueError):
                continue
        return total

    def ranged_spell_attack(self, battle, spell, advantage=False, disadvantage=False):
        return DieRoll.roll(DieRoll.d20(self.spell_attack_modifier_for(spell)), description=f"Ranged Spell Attack: {spell['name']}", entity=self, battle=battle, advantage=advantage, disadvantage=disadvantage)

    def melee_spell_attack(self, battle, spell, advantage=False, disadvantage=False):
        return DieRoll.roll(DieRoll.d20(self.spell_attack_modifier_for(spell)), description=f"Melee Spell Attack: {spell['name']}", entity=self, battle=battle, advantage=advantage, disadvantage=disadvantage)

    def multiattack(self, battle, npc_action):
        if not npc_action:
            return False
        if not self.has_multiattack():
            return False

        entity_state = battle.entity_state_for(self)

        if not entity_state.get("multiattack", False):
            return False

        if not npc_action.get("multiattack_group", False):
            return False

        for _, attacks in entity_state["multiattack"].items():
            if npc_action["name"] in attacks:
                return True

        return False

    # Unequips a weapon
    # @param item_name [String,Symbol]
    # @param transfer_inventory [Boolean] Add this item to the inventory?
    def unequip(self, item_name, transfer_inventory=True):
        if item_name in self.properties['equipped']:
            self.properties['equipped'].remove(item_name)
            if transfer_inventory:
                self.add_item(item_name)

    def spell_save_dc(self, ability_type='intelligence'):
        return 8 + self.proficiency_bonus() + self.ability_mod(ability_type)

    def spell_attack_modifier(self, class_type='wizard'):
        method_name = f"{class_type.lower()}_spell_attack_modifier"
        if hasattr(self, method_name):
            return getattr(self, method_name)()
        is_data_class = getattr(self, 'is_data_driven_class', None)
        if callable(is_data_class) and is_data_class(class_type.lower()):
            return self.data_class_spell_attack_modifier(class_type.lower())

        return 0
    
    def health_percent(self):
        return int((self.hp() / self.properties['max_hp']) * 100)

    # Returns the available spells for the current user
    # @param battle [Natural20::Battle]
    # @return [Dict]
    def spell_list(self, battle, touch=False):
        prepared_spells = self.prepared_spells()
        spell_list = {}
        for spell in prepared_spells:
            details = self.session.load_spell(spell)
            if not details:
                continue

            if touch:
                if not details.get('range', None) == 5:
                    continue

            qty, resource = details['casting_time'].split(':')

            disable_reason = []
            from natural20.utils.spell_loader import load_spell_class, resolve_spell_class_key
            try:
                load_spell_class(resolve_spell_class_key(spell, details))
            except Exception:
                disable_reason.append('not_implemented')
            from natural20.utils.spell_requirements import environment_issue, missing_materials
            if missing_materials(self.owner if self.familiar() else self, details):
                disable_reason.append('missing_materials')
            if environment_issue(self, details, battle):
                disable_reason.append('environment')
            if resource == 'action' and battle and battle.ongoing() and self.total_actions(battle) == 0:
                disable_reason.append('no_action')
            if resource == 'reaction':
                disable_reason.append('reaction_only')

            if resource == 'bonus_action' and battle and battle.ongoing() and self.total_bonus_actions(battle) == 0:
                disable_reason.append('no_bonus_action')
            elif resource not in ('action', 'bonus_action', 'reaction') and battle and battle.ongoing():
                disable_reason.append('in_battle')
            if details['level'] > 0:
                slot_available = False
                for class_key in self.spell_list_classes_for(details):
                    if hasattr(self, 'next_spell_slot_level'):
                        next_slot = self.next_spell_slot_level(class_key, details['level'])
                        if next_slot is not None:
                            slot_available = True
                            break
                    else:
                        if self.spell_slots_count(details['level'], class_key) > 0:
                            slot_available = True
                            break

                if not slot_available:
                    from natural20.utils.class_mechanics import free_cast_pool_for
                    slot_available = free_cast_pool_for(self, spell) is not None

                if not slot_available:
                    disable_reason.append('no_spell_slot')

            spell_list[spell] = details.copy()
            spell_list[spell]['disabled'] = disable_reason

        return spell_list
    
    def allow_targeting(self):
        if (self.attributes or {}).get('off_plane'):
            return False
        return self.targettable and not self.properties.get('spiritual', False)
    
    def allow_talk(self):
        return len(self.languages()) > 0

    def equipped_npc_weapons(self, session=None):
        return [item['name'] for item in self.equipped_items() if item["subtype"] == 'weapon']

    def take_damage(self, dmg: int, battle=None, damage_type='piercing', \
                    session=None, item=None,
                    critical=False, roll_info=None, sneak_attack=None):
        if item is not None:
            item['_damage_dealt'] = 0
        if session is None:
            if battle and battle.session:
                session = battle.session
            else:
                session = self.session

        if self.class_feature("lightning_absorption") and damage_type == 'lightning':
            self.session.event_manager.received_event({
                'source': self, 'event': 'damage_absorption',
                'damage': dmg,
                'damage_type': damage_type})
            self.heal(dmg)
            return

        # Barbarian - Rage bookkeeping: damage taken since the creature's
        # last turn keeps the rage going (the mixin's end_of_turn hook
        # otherwise ends it). Duck-typed so NPCs without rage are unaffected.
        if dmg and getattr(self, 'is_raging', None) and self.is_raging():
            self._rage_damaged_since = True

        if self.immune_to(damage_type):
            self.session.event_manager.received_event({
                'source': self, 'event': 'damage_immunity',
                'damage_type': damage_type})
            return

        # Extract source and weapon from item context for magical attack checks
        _source = item.get('source') if item else None
        _weapon = item.get('weapon') if item else None
        resistant = self.resistant_to(damage_type, source=_source, weapon=_weapon)
        if item and item.get('type') == 'spell_damage' and self.class_feature('spell_resistance'):
            resistant = True
        vulnerable = self.vulnerable_to(damage_type)

        # D&D 5e (2014): resistance and vulnerability cancel out.
        if resistant and vulnerable:
            total_damage = dmg
        elif resistant:
            total_damage = int(dmg // 2)
        elif vulnerable:
            total_damage = dmg * 2
        else:
            total_damage = dmg
        damage_threshold_active = False
        temp_hp_before = self._temp_hp
        temp_hp_source = self._temp_hp_source

        if total_damage < self.damage_threshold():
            total_damage = 0
            damage_threshold_active = True

        effective_damage = total_damage
        attacker = item.get('source') if item else None

        if effective_damage > 0 and hasattr(self, 'absorb_with_arcane_ward'):
            absorbed = self.absorb_with_arcane_ward(effective_damage, battle=battle, source=attacker)
            total_damage = max(0, total_damage - absorbed)
            effective_damage = max(0, effective_damage - absorbed)

        if effective_damage > 0 and battle is not None:
            try:
                battle_map = battle.map_for(self)
                for entity in list(getattr(battle, 'entities', []) or []):
                    if entity is self or not hasattr(entity, 'absorb_with_arcane_ward'):
                        continue
                    if not entity.class_feature('projected_ward') or not entity.has_reaction(battle):
                        continue
                    ward = entity.get_resource('arcane_ward') if hasattr(entity, 'get_resource') else None
                    if ward is None or ward.current <= 0:
                        continue
                    if battle_map and battle_map.distance(entity, self) * battle_map.feet_per_grid > 30:
                        continue
                    absorbed = entity.absorb_with_arcane_ward(effective_damage, battle=battle, source=self, projected=True)
                    if absorbed:
                        battle.consume(entity, 'reaction')
                        total_damage = max(0, total_damage - absorbed)
                        effective_damage = max(0, effective_damage - absorbed)
                        break
            except Exception:
                pass

        # Reactions that shrink the damage before it is applied (Stone's Endurance).
        if effective_damage > 0 and battle is not None:
            try:
                from natural20.utils.giant_ancestry import stones_endurance_reduction
                reduced = stones_endurance_reduction(battle, self, effective_damage,
                                                     damage_type=damage_type, attacker=attacker, item=item)
                if reduced:
                    total_damage = max(0, total_damage - reduced)
                    effective_damage = max(0, effective_damage - reduced)
            except Exception:
                pass

        should_trigger_damage = dmg > 0 and (effective_damage > 0 or temp_hp_before > 0)

        if should_trigger_damage:
            damage_opts = {
                'dmg': effective_damage,
                'damage_type': damage_type,
                'raw_damage': dmg,
                'battle': battle,
                'item': item,
                'attacker': attacker,
                'temp_hp_before': temp_hp_before
            }
            self.resolve_trigger('damage', damage_opts)

        temp_hp_absorbed = 0
        if effective_damage > 0 and temp_hp_before > 0:
            temp_hp_absorbed = min(effective_damage, temp_hp_before)
            total_damage = max(0, total_damage - temp_hp_absorbed)
            self._temp_hp = max(0, self._temp_hp - temp_hp_absorbed)
            if self._temp_hp == 0 and temp_hp_before > 0:
                depletion_opts = {
                    'battle': battle,
                    'item': item,
                    'attacker': attacker,
                    'effect': temp_hp_source
                }
                self.resolve_trigger('temp_hp_depleted', depletion_opts)
                self.clear_temp_hp(effect=temp_hp_source)

        if item is not None:
            item['_damage_dealt'] = total_damage + temp_hp_absorbed
            hit_state = item.get('_hit_state')
            if isinstance(hit_state, dict):
                hit_state['mastery_damage_dealt'] = (
                    int(hit_state.get('mastery_damage_dealt', 0) or 0) + item['_damage_dealt'])

        if dmg > 0:
            from natural20.utils.monster_traits import note_damage_for_regeneration
            note_damage_for_regeneration(self, damage_type, item)
        if total_damage > 0:
            from natural20.utils.death_info import record_damage
            record_damage(self, item, damage=total_damage, damage_type=damage_type,
                          critical=critical, battle=battle)

        self.attributes["hp"] -= total_damage
        instant_death = False
        already_down = bool(self.unconscious() or self.dead())
        # Beast forms (Polymorph, Wild Shape) revert at 0 HP; excess damage
        # carries over to the normal form below instead of downing the beast.
        from natural20.utils.polymorph import has_assumed_form
        form_overflow = max(0, -self.hp())
        form_drop = (self.hp() <= 0 and total_damage > 0 and not already_down
                     and has_assumed_form(self)
                     and not (getattr(self, '_wild_shape_state', None) or {}).get('keep_hp_and_type'))
        # One attack's damage (e.g. a weapon hit plus its necrotic rider) is a
        # single instance: one death-save failure, one massive-damage check.
        hit_state = item.get('_hit_state') if isinstance(item, dict) else None
        if not isinstance(hit_state, dict):
            hit_state = None
        overflow = max(0, -self.hp())
        if form_drop:
            overflow = 0
            if hit_state is not None:
                hit_state['overflow'] = 0
        if hit_state is not None and overflow > 0:
            overflow += int(hit_state.get('overflow', 0) or 0)
            hit_state['overflow'] = overflow
        knock_out = (
            not already_down
            and not self.object()
            and bool(item and item.get('knock_unconscious'))
        )

        defer = getattr(session.event_manager, 'deferring', None)
        with (defer(DAMAGE_FOLLOWUP_EVENTS) if callable(defer) else nullcontext()):
            # Half-Orc Relentless Endurance: when reduced to 0 HP but not killed
            # outright, drop to 1 HP instead. Once per long rest.
            if (self.hp() <= 0
                    and total_damage > 0
                    and not form_drop
                    and not self.unconscious()
                    and not (self.hp() < 0 and abs(self.hp()) >= self.max_hp())
                    and self.class_feature('relentless_endurance')
                    and not getattr(self, 'relentless_endurance_used', False)):
                self.attributes['hp'] = 1
                self.relentless_endurance_used = True
                session.event_manager.received_event({
                    'source': self,
                    'event': 'relentless_endurance',
                })

            if (self.hp() <= 0
                    and total_damage > 0
                    and not form_drop
                    and not already_down):
                from natural20.utils.monster_traits import try_undead_fortitude
                if try_undead_fortitude(self, total_damage, damage_type=damage_type,
                                        critical=critical, battle=battle):
                    overflow = 0
                    if hit_state is not None:
                        hit_state['overflow'] = 0

            death_fail_counted = bool(hit_state and hit_state.get('death_fail_counted'))
            if hit_state is not None and total_damage > 0:
                hit_state['death_fail_counted'] = True

            if self.unconscious() and not death_fail_counted:
                if 'stable' in self.statuses:
                    self.statuses.remove('stable')
                self.death_fails += 2 if critical else 1

                complete = self.death_fails >= 3
                if battle:
                    session.event_manager.received_event({'source': self, 'event': 'death_fail', 'saves': self.death_saves,
                                                        'fails': min(self.death_fails, 3), 'complete': complete})
                if complete:
                    self.make_dead(battle=battle, cause='damage_while_dying')
                    self.death_saves = 0
                    self.death_fails = 0

            from natural20.utils.monster_traits import in_mist_form, misty_escape_config
            misty_escape = bool(
                self.hp() <= 0 and total_damage > 0 and not already_down and not knock_out
                and not form_drop and misty_escape_config(self) and not in_mist_form(self)
            )

            if misty_escape or form_drop:
                self.attributes["hp"] = 0
            elif self.dead():
                pass
            elif self.hp() < 0 and overflow >= self.max_hp():
                if knock_out:
                    instant_death = False
                    self._apply_knock_unconscious()
                else:
                    instant_death = True
                    self.make_dead(battle=battle, cause='massive_damage')

            elif self.hp() <= 0:
                if already_down:
                    pass
                elif knock_out:
                    self._apply_knock_unconscious()
                elif self.object() or (self.npc() and not self.makes_death_saves()):
                    self.make_dead(battle=battle, cause='killed')
                else:
                    from natural20.utils.death_info import note_downed
                    note_downed(self)
                    self.make_unconscious()
                # drop concentration spells
                if self.concentration:
                    if not self.class_feature('focused_casting'):
                        self.dismiss_effect(self.concentration)
                if (not self.npc()
                        and attacker is not None
                        and getattr(attacker, 'class_feature', lambda _f: False)('swarm_centipede_venom')):
                    self._apply_swarm_centipede_venom()

            elif self.hp() > 0:
                if self.concentration and not self.class_feature('focused_casting'):
                    # make a concentration check
                    # Concentration DC is based on damage actually taken.
                    if hit_state is not None:
                        # One attack that splits damage across several items
                        # (weapon hit + ``additional_damage`` rider, multiple
                        # riders) is a SINGLE damage instance for
                        # concentration: pool the totals through the shared
                        # _hit_state and roll one save when the attack
                        # finishes committing (issue #6 item 57).
                        hit_state['concentration_damage'] = (
                            int(hit_state.get('concentration_damage', 0) or 0)
                            + total_damage)
                        pending = getattr(battle, '_pending_concentration_checks', None)
                        if pending is None:
                            pending = battle._pending_concentration_checks = []
                        if not any(state is hit_state for (state, _e) in pending):
                            pending.append((hit_state, self))
                    else:
                        self._concentration_damage_check(total_damage, battle, session)

            if self.hp() <= 0:
                self.attributes["hp"] = 0

            if item is not None:
                item['_applied_damage'] = total_damage

            session.event_manager.received_event({'source': self, 'event': 'damage', 'total_damage': total_damage, 'damage_threshold_active': damage_threshold_active, 'value': dmg, 'damage_type': damage_type, 'roll_info': roll_info, 'instant_death': instant_death, 'sneak_attack': sneak_attack, 'temp_hp_absorbed': temp_hp_absorbed})

        # Damage-triggered reaction spells (e.g. Hellish Rebuke, Absorb
        # Elements). SRD 5.2.1: "a Reaction takes place immediately after its
        # trigger" — so the window opens after this hit has fully resolved
        # (HP applied, 0 HP already Unconscious): a Warlock knocked out by the
        # triggering blow is Incapacitated and gets no Rebuke (issue #34 Q1).
        # The gate mirrors ``should_trigger_damage``: temporary HP absorbing
        # the whole hit still counts as being dealt damage, as for a
        # Concentration save (issue #34 Q2).
        # Under 5e-2024 a Rebuke's damage opens the window too (SRD 5.2.1
        # p. 140; see after_take_damage_hook).
        from natural20.utils.attack_util import reaction_spell_damage_gated
        if (battle is not None
                and should_trigger_damage
                and self.conscious()
                and attacker is not None
                and attacker is not self
                and not reaction_spell_damage_gated((item or {}).get('source_spell'), session)):
            try:
                from natural20.utils.attack_util import after_take_damage_hook
                hook_context = dict(item or {})
                hook_context['damage_type'] = damage_type
                hook_context['applied_damage'] = total_damage
                hook_context['raw_damage'] = dmg
                reaction_events = after_take_damage_hook(battle, self, attacker, hook_context)
                for reaction_event in reaction_events or []:
                    if reaction_event.get('type') == 'absorb_elements':
                        mitigated = int(reaction_event.get('heal_amount') or 0)
                        if mitigated > 0:
                            # Absorb Elements' resistance retroactively halves
                            # the triggering hit: heal the mitigated portion
                            # back onto the target.
                            self.attributes['hp'] += mitigated
                            total_damage = max(0, total_damage - mitigated)
                            if hit_state is not None:
                                hit_state['concentration_damage'] = max(
                                    0, int(hit_state.get('concentration_damage', 0) or 0) - mitigated)
            except Exception:
                # Reaction-trigger failures must never break the main damage flow.
                pass

        if total_damage > 0 and item and self.attributes.get('charmed_by'):
            from natural20.utils.monster_traits import on_harmed_while_charmed
            on_harmed_while_charmed(self, item.get('source'), battle)

        if total_damage > 0 and self.attributes.get('frightened_by'):
            from natural20.utils.fear import on_damaged_while_frightened
            on_damaged_while_frightened(self)

        if misty_escape:
            from natural20.utils.monster_traits import try_misty_escape
            try_misty_escape(self, battle=battle, session=session)
            return

        if form_drop:
            from natural20.utils.polymorph import end_assumed_form
            end_assumed_form(self, battle=battle)
            if form_overflow > 0:
                self.take_damage(form_overflow, battle=battle, damage_type=damage_type,
                                 session=session, item=item, critical=critical)
            return

        if battle and item and total_damage > 0:
            self.on_take_damage(battle, item)

    def on_take_damage(self, battle, _damage_params):
        controller = battle.controller_for(self)
        if controller and hasattr(controller, 'attack_listener'):
            controller.attack_listener(battle, self)

    def _concentration_damage_check(self, total_damage, battle, session=None):
        """One Constitution save against maintaining concentration after
        taking ``total_damage``. Shared by the per-damage path and the
        deferred grouped-hit path (issue #6 item 57)."""
        if session is None:
            session = self.session
        if total_damage <= 0:
            return
        # Concentration DC is based on damage actually taken.
        diffculty_class = max([10, total_damage // 2])
        concentration_check = self.save_throw('constitution', battle, {
            'dc': diffculty_class, 'concentration': self.concentration})
        if concentration_check.result() < diffculty_class:
            session.event_manager.received_event({'source': self,
                                               'event': 'concentration_check',
                                               'result': 'failure',
                                               'effect' : self.concentration,
                                               'roll': concentration_check,
                                               'dc': diffculty_class
                                                })
            self.dismiss_effect(self.concentration)
        else:
            session.event_manager.received_event({'source': self,
                                               'event': 'concentration_check',
                                               'result': 'success',
                                               'effect' : self.concentration,
                                               'roll': concentration_check,
                                               'dc': diffculty_class
                                                })

    def current_effects(self):
        active_effects = []
        for _, value in self.effects.items():
            for effect in value:
                if not effect.get('expiration') or effect['expiration'] > self.session.game_time:
                    active_effects.append(effect)
        return active_effects

    def eval_effect(self, effect_type, opts=None):
        if not opts:
            opts = {}

        if not self.has_effect(effect_type):
            return None

        if effect_type in self.effects:
            active_effects = [effect for effect in self.effects[effect_type] if not effect.get('expiration') or effect['expiration'] > self.session.game_time]
        else:
            active_effects = []

        if not opts.get('stacked'):
            active_effects = [active_effects[-1]] if active_effects else []

        result = None
        if active_effects:
            result = opts.get('value')
            for active_effect in active_effects:
                opts.update( { "effect": active_effect['effect'], "value" : result })
                result = getattr(active_effect['handler'], active_effect['method'])(self, opts)

        for item in self.equipped_items():
            if not item.get('magic_active', True):
                continue
            effects = item.get('effect', [])
            if isinstance(effects, str):
                effects = [effects]
            for effect in effects:
                effect_obj = None
                if effect == 'protection' or (
                    effect == 'cloak_of_protection'
                    and effect_type == 'saving_throw_override'
                ):
                    effect_obj = ProtectionEffect(self)
                if effect_obj is not None and hasattr(effect_obj, effect_type):
                    result = getattr(effect_obj, effect_type)(self, opts)

        return result
    
    def _apply_swarm_centipede_venom(self, duration_seconds=3600):
        """Centipede swarm venom: stable at 0 HP, poisoned 1 hour, paralyzed while poisoned."""
        if self.dead() or self.npc():
            return
        if self.unconscious() and not self.stable():
            self.make_stable()
        if 'poisoned' not in self.statuses:
            self.statuses.append('poisoned')
        if 'paralyzed' not in self.statuses:
            self.statuses.append('paralyzed')
        self._swarm_centipede_venom_until = self.session.game_time + int(duration_seconds)

    def _maybe_expire_swarm_centipede_venom(self):
        expires = getattr(self, '_swarm_centipede_venom_until', None)
        if expires is None or self.session.game_time < expires:
            return
        self._swarm_centipede_venom_until = None
        for status in ('poisoned', 'paralyzed'):
            if status in self.statuses:
                self.statuses.remove(status)

    def make_stable(self):
        _undo.save_attrs(self, 'death_fails', 'death_saves')
        if 'stable' not in self.statuses:
            self.statuses.append("stable")
        self.death_fails = 0
        self.death_saves = 0

    def make_conscious(self):
        from natural20.utils.death_info import clear_downed
        _undo.save_attrs(self, 'concentration')
        clear_downed(self)
        if 'unconscious' in self.statuses:
            self.statuses.remove("unconscious")
        while 'stable' in self.statuses:
            self.statuses.remove("stable")

    def revive(self, hp=1, battle=None, source=None):
        """Return a dead creature to life with ``hp`` hit points (Revivify and similar)."""
        if not self.dead():
            return False
        for status in ('dead', 'unconscious', 'stable'):
            while status in self.statuses:
                self.statuses.remove(status)
        self.death_saves = 0
        self.death_fails = 0
        self.attributes['hp'] = max(1, min(int(hp), self.max_hp()))
        info = self.attributes.pop('death_info', None)
        if info is not None:
            self.attributes['last_death_info'] = info
        from natural20.utils.death_info import clear_downed
        clear_downed(self)
        self.event_manager.received_event({
            'source': source or self, 'target': self, 'event': 'revived', 'hp': self.hp(),
        })
        return True

    def can_gain_hit_points(self, amt=1):
        """False when a heal of ``amt`` would restore nothing (Chill Touch /
        ``NoHealingEffect`` heal overrides; swarms can't regain HP)."""
        if self.class_feature('swarm'):
            return False
        if self.has_effect("heal_override"):
            try:
                result = self.eval_effect("heal_override", {"heal": amt})
            except Exception:
                return True
            try:
                if int(result or 0) <= 0:
                    return False
            except (TypeError, ValueError):
                pass
        return True

    def heal(self, original_amt):
        if self.dead():
            return

        _undo.save_attrs(self, 'death_saves', 'death_fails')
        if self.class_feature('swarm'):
            return

        amt = original_amt
        if self.has_effect("heal_override"):
            amt = self.eval_effect("heal_override", {"heal": original_amt})

        if (amt < original_amt):
            self.event_manager.received_event({'source': self, 'event': 'negative_heal', 'previous': original_amt, 'new': amt, 'value': amt})
        prev_hp = self.hp()

        self.attributes["hp"] = min(self.max_hp(), self.hp() + amt)

        if self.hp() > 0 and amt > 0:
            self.death_saves = 0
            self.death_fails = 0
            if self.unconscious():
                print(f"{self.name} is now conscious because of healing and has {self.hp()} hp")
                self.make_conscious()
            self.event_manager.received_event({'source': self, 'event': 'heal', 'previous': prev_hp, 'new': self.hp, 'value': amt})


    def light_properties(self):
        bright = [0]
        dim = [0]

        for item in (self.equipped_items() or []):
            if not item.get('light_properties'):
                continue

            bright.append(item['light_properties'].get('bright', 0))
            dim.append(item['light_properties'].get('dim', 0))

        bright = max(bright)
        dim = max(dim)

        # check for light overrides
        light_override = self.eval_effect('light_override', {
            'bright': bright,
            'dim': dim
        })

        if light_override:
            bright = light_override.get('bright', bright)
            dim = light_override.get('dim', dim)

        if dim <= 0 and bright <= 0:
            return None

        return {'dim': dim, 'bright': bright}

    def dark_properties(self):
        """Magical darkness carried by this entity (Darkness spell held
        mode). Mirrors ``light_properties()``: returns a dict with a
        ``radius`` in feet, or None. The static light builder scans this
        on every occupant, so the sphere travels with the entity."""
        dark = self.eval_effect('dark_override', {})
        if not dark:
            return None
        try:
            radius = float(dark.get('radius', 0) or 0)
        except (TypeError, ValueError):
            return None
        if radius <= 0:
            return None
        return dark

    def death_saving_throw(self, battle=None):
        _undo.save_attrs(self, 'death_saves', 'death_fails', 'concentration')
        advantages, disadvantages = [], []
        if self.has_effect('death_save_advantage_modifier'):
            adv_mod, dis_mod = self.eval_effect('death_save_advantage_modifier', {
                'value': [[], []], 'battle': battle,
            }) or ([], [])
            advantages.extend(adv_mod or [])
            disadvantages.extend(dis_mod or [])
        roll = DieRoll.roll_with_lucky(
            self, '1d20', description='dice_roll.death_saving_throw', battle=battle,
            advantage=bool(advantages) and not disadvantages,
            disadvantage=bool(disadvantages) and not advantages,
        )
        # Bless/Bane apply to any saving throw, death saving throws included
        # (SRD p.183/195). The d4 joins the d20 in a DieRolls sum, so
        # nat_20()/nat_1() below still read the d20 face only.
        if self.has_effect('bless'):
            roll += DieRoll.roll("1d4", description="bless", entity=self, battle=battle)
        if self.has_effect('bane'):
            bane_pen = DieRoll.roll("1d4", description="bane", entity=self, battle=battle)
            roll += DieRoll.roll("-" + str(bane_pen.result()), entity=self, battle=battle)
        if battle is not None:
            from natural20.utils.luck_points import luck_on_own_roll
            roll = luck_on_own_roll(self, roll, 10, battle=battle, roll_kind='death_saving_throw')
        if roll.nat_20() and self.can_gain_hit_points(1):
            self.make_conscious()
            self.heal(1)
            # print(f"{self.name} rolled a natural 20 on a death saving throw and is now conscious with 1 hp")
            self.event_manager.received_event({'source': self, 'event': 'death_save', 'roll': roll, 'saves': self.death_saves,
                                                    'fails': self.death_fails, 'complete': True, 'stable': True, 'success': True})
        elif roll.nat_20():
            # "On a 20, you regain 1 hit point." A creature that can't regain
            # hit points (Chill Touch and similar) regains none, so the nat 20
            # just counts as an ordinary success and it stays down.
            self.death_saves += 1
            complete = False
            if self.death_saves >= 3:
                complete = True
                self.death_saves = 0
                self.death_fails = 0
                self.make_stable()
            self.event_manager.received_event({'source': self, 'event': 'death_save', 'roll': roll, 'saves': self.death_saves,
                                                    'fails': self.death_fails, 'complete': complete, 'stable': complete,
                                                    'no_healing': True})
        elif roll.result() >= 10:
            self.death_saves += 1
            complete = False
            # print(f"{self.name} succeeded a death saving throw ({self.death_saves}/3)")
            if self.death_saves >= 3:
                complete = True
                self.death_saves = 0
                self.death_fails = 0
                self.make_stable()
                # print(f"{self.name} is now stable")
            self.event_manager.received_event({'source': self, 'event': 'death_save', 'roll': roll, 'saves': self.death_saves,
                                                    'fails': self.death_fails, 'complete': complete, 'stable': complete})
        else:
            if roll.nat_1():
                # print(f"{self.name} rolled a natural 1 on a death saving throw :(")
                self.death_fails += 2 
            else:
                self.death_fails += 1

            complete = self.death_fails >= 3
            self.event_manager.received_event({'source': self, 'event': 'death_fail', 'roll': roll, 'saves': self.death_saves,
                                                   'fails': min(self.death_fails, 3), 'complete': complete})
            if complete:
                self.make_dead(battle=battle, cause='failed_death_saves')
                self.death_saves = 0
                self.death_fails = 0


    def attach_handler(self, event_name, callback):
        self.event_handlers[event_name] = callback

    def usable_items(self):
        usable_by_name = {}

        def add_usable(item_name, qty, inventory_entry=None, container=None, container_label=None):
            item_details = self.session.load_equipment(item_name)
            if not item_details or not item_details.get('usable', False):
                return
            from natural20.utils.item_mechanics import is_attuned
            if not is_attuned(self, item_name, item_details):
                return
            try:
                qty = int(qty or 0)
            except (TypeError, ValueError):
                qty = 0
            if item_details.get('consumable') and qty <= 0:
                return
            if qty <= 0:
                return
            existing = usable_by_name.get(item_name)
            if existing:
                existing['qty'] = int(existing.get('qty', 0) or 0) + qty
                if not container or (
                    existing.get('container') and existing.get('container') != container
                ):
                    existing.pop('container', None)
                    existing.pop('container_label', None)
                return
            item_props = dict(item_details)
            item_props['name'] = str(item_name)
            inventory_entry = inventory_entry or {}
            for meta_key in ('room_label', 'room_landmark', 'notify_npc', 'source_entity_uid'):
                if inventory_entry.get(meta_key) is not None:
                    item_props[meta_key] = inventory_entry.get(meta_key)
            entry = {
                'name': str(item_name),
                'label': item_props.get('label', str(item_name)),
                'image': item_props.get('image', item_name),
                'item': item_props,
                'qty': qty,
                'consumable': item_props.get('consumable', item_details.get('consumable')),
            }
            if container:
                entry['container'] = container
                entry['container_label'] = container_label
            usable_by_name[item_name] = entry

        for k, v in (self.inventory or {}).items():
            add_usable(k, v.get('qty', 0), inventory_entry=v)
            if not hasattr(self, 'is_container') or not self.is_container(k, self.session):
                continue
            container_def = self.session.load_thing(k) or {}
            container_label = v.get('label') or container_def.get('label') or container_def.get('name') or k
            for content in v.get('contents') or []:
                content_type = content.get('type') or content.get('item')
                if not content_type or content.get('is_creature'):
                    continue
                add_usable(
                    content_type,
                    content.get('qty', 1),
                    inventory_entry=content,
                    container=k,
                    container_label=container_label,
                )
        return list(usable_by_name.values())

    def other_items(self):
        other = []
        for k, v in (self.inventory or {}).items():
            item_details = self.session.load_equipment(k)
            if not item_details or item_details.get('usable', False):
                continue
            if item_details.get('equippable', False):
                continue
            other.append({
                'name': str(k),
                'label': item_details.get('label', item_details.get('name', k)),
                'item': item_details,
                'image': item_details.get('image', k),
                'type': item_details.get('type', 'other'),
                'qty': v['qty'],
                'weight': item_details.get('weight'),
            })
        return other

    def _carried_gear_row(self, item_name, item, qty, *, nested=False, container=None, container_label=None):
        from natural20.utils.merchant import parse_item_cost

        entry = self._to_item(item_name, item)
        entry['qty'] = qty
        entry['equipped'] = False
        entry['nested'] = nested
        entry['container'] = container
        entry['container_label'] = container_label
        cost = item.get('cost')
        if cost in (None, ''):
            entry['cost_gp'] = None
        else:
            try:
                entry['cost_gp'] = parse_item_cost(cost)
            except (TypeError, ValueError):
                entry['cost_gp'] = None
        return entry

    def carried_gear_items(self):
        """Unequipped inventory entries for the equipment tab, including container contents."""
        equipped_names = {item['name'] for item in self.equipped_items()}
        gear = []
        for k, v in (self.inventory or {}).items():
            if k in equipped_names:
                continue
            try:
                qty = int(v.get('qty', 0) or 0)
            except (TypeError, ValueError):
                qty = 0
            if qty <= 0:
                continue
            item = self.session.load_thing(k)
            if not item:
                continue
            entry = self._carried_gear_row(k, item, qty)
            gear.append(entry)
            if not hasattr(self, 'is_container') or not self.is_container(k, self.session):
                continue
            container_label = entry.get('label') or k
            for content in v.get('contents') or []:
                content_type = content.get('type') or content.get('item')
                if not content_type or content.get('is_creature'):
                    continue
                try:
                    nested_qty = int(content.get('qty', 0) or 0)
                except (TypeError, ValueError):
                    nested_qty = 0
                if nested_qty <= 0:
                    continue
                nested_item = self.session.load_thing(content_type)
                if not nested_item:
                    continue
                gear.append(self._carried_gear_row(
                    content_type,
                    nested_item,
                    nested_qty,
                    nested=True,
                    container=k,
                    container_label=container_label,
                ))
        gear.sort(key=lambda row: (
            1 if row.get('nested') else 0,
            (row.get('container_label') or '').lower(),
            (row.get('label') or row.get('name') or '').lower(),
        ))
        return gear

    def read_item(self, item_name):
        item = self.session.load_thing(item_name)
        if not item:
            return None
        if item.get('events'):
            for event in item['events']:
                if event['event'] == 'read':
                    generic_handler = GenericEventHandler(self.session, None, event)
                    generic_handler.handle(self)
        return item, item.get('content', None)

    def has_spells(self):
        if not self.properties.get('prepared_spells', None):
            return False
        return len(self.properties['prepared_spells']) > 0

    def has_item(self, item_name):
        if self.item_count(item_name) > 0:
            return True
        try:
            equipped_names = {item.get('name') for item in (self.equipped_items() or [])}
        except Exception:
            equipped_names = set()
        return item_name in equipped_names

    # Returns items in the "backpack" of the entity
    # @return [List]
    def inventory_items(self, session):
        from natural20.utils.portable_creature import is_portable_creature_entry, portable_creature_item_row

        items = []
        for k, v in (self.inventory or {}).items():
            if is_portable_creature_entry(v, k):
                items.append(portable_creature_item_row(v, k))
                continue
            try:
                item = session.load_thing(k)
            except AssertionError:
                logger.warning(
                    "Skipping inventory item '%s' for entity '%s' because it cannot be loaded",
                    k,
                    getattr(self, 'name', '<unknown>'),
                )
                continue
            if item is None:
                logger.warning(
                    "Skipping unknown inventory item '%s' for entity '%s'",
                    k,
                    getattr(self, 'name', '<unknown>'),
                )
                continue
            if v['qty'] > 0:
                items.append({
                    'name': k,
                    'type': k,
                    'label': (
                        v.get('label')
                        or item.get('label')
                        or item.get('name')
                        or str(k)
                    ),
                    'qty': v['qty'],
                    'image': item.get('image', k),
                    'equipped': False,
                    'weight': v.get('weight', item.get('weight', None)),
                    'size': v.get('size') or item.get('size'),
                })
        return items
    
    # Returns the weight of all items in the inventory in lbs
    # @return [float] weight in lbs
    def inventory_weight(self, session):
        total_weight = 0.0
        for item in self.inventory_items(session) + self.equipped_items():
            weight = float(item['weight']) if item.get('weight', None) else 0.0
            total_weight += weight * item['qty']
        nested_weight = 0.0
        if hasattr(self, 'nested_inventory_weight'):
            try:
                nested_weight = float(self.nested_inventory_weight(session))
            except Exception:
                nested_weight = 0.0
        return total_weight + nested_weight
    
    def dexterity_check(self, bonus=0, battle=None, description=None):
        disadvantage = not self.proficient_with_equipped_armor() if battle is None else False
        if self.poisoned():
            disadvantage = True
        roll = DieRoll.roll_with_lucky(
            self,
            DieRoll.d20(self.dex_mod() + bonus),
            disadvantage=disadvantage,
            description=description or 'dice_roll.dexterity',
            battle=battle
        )
        roll.metadata['ability'] = 'dexterity'
        roll.metadata['is_ability_check'] = True
        return roll

    def perception_proficient(self):
        return self.proficient('perception')

    def investigation_proficient(self):
        return self.proficient('investigation')

    def insight_proficient(self):
        return self.proficient('insight')

    def stealth_proficient(self):
        return self.proficient('stealth')

    def acrobatics_proficient(self):
        return self.proficient('acrobatics')

    def athletics_proficient(self):
        return self.proficient('athletics')

    def sleight_of_hand_proficient(self):
        return self.proficient('sleight_of_hand')

    def sleight_of_hand_check(self, battle=None, description=None):
        """Perform a Sleight of Hand check (DEX-based skill).
        
        Used for pickpocket attempts. Resists are passive Insight.
        """
        disadvantage = not self.proficient_with_equipped_armor() if battle is None else False
        if self.poisoned():
            disadvantage = True
        bonus = self.proficiency_bonus() if self.sleight_of_hand_proficient() else 0
        roll = DieRoll.roll_with_lucky(
            self,
            DieRoll.d20(self.dex_mod() + bonus),
            disadvantage=disadvantage,
            description=description or 'dice_roll.sleight_of_hand',
            battle=battle
        )
        roll.metadata['ability'] = 'dexterity'
        roll.metadata['is_skill_check'] = True
        roll.metadata['skill'] = 'sleight_of_hand'
        return roll

    def medicine_proficient(self):
        return self.proficient('medicine')
    
    # removes all equipped. Used for tests
    def unequip_all(self):
        self.properties['equipped'].clear()

    # Checks if item can be equipped
    # @param item_name [String,Symbol]
    # @return [str]
    def check_equip(self, item_name):
        weapon = self.session.load_thing(item_name)
        if not weapon:
            return 'unequippable'
        if weapon.get('subtype') == 'weapon' or weapon.get('type') in ['shield', 'armor'] or weapon.get('equippable', False):
            hand_slots = self.used_hand_slots() + self.hand_slots_required(self._to_item(item_name, weapon))
            armor_slots = len([item for item in self.equipped_items() if item.get('type') == 'armor'])
            if hand_slots > 2.0:
                return 'hands_full'
            elif armor_slots >= 1 and weapon.get('type') == 'armor':
                return 'armor_equipped'
            else:
                return 'ok'
        else:
            return 'unequippable'
  
    # Returns the carrying capacity of an entity in lbs
    # @return [float] carrying capacity in lbs
    def carry_capacity(self):
        capacity = self.ability_scores.get('str', 1) * 15.0
        # Powerful Build: carry as if one size larger (Large doubles capacity).
        if self.class_feature('powerful_build'):
            capacity *= 2
        return capacity

    def _is_ground_tile(self):
        return type(self).__name__ == 'Ground'

    def stored_max_item_size(self):
        """Largest size this entity's own inventory will accept, or None for no size cap."""
        from natural20.utils.item_size import normalize_size

        props = getattr(self, 'properties', None) or {}
        raw = props.get('max_item_size', props.get('capacity_size'))
        if raw:
            return normalize_size(raw, default='small')
        if self._is_ground_tile():
            return None
        if self.object() and getattr(self, 'inventory', None) is not None:
            return 'medium'
        return None

    def stored_weight_capacity_lbs(self):
        props = getattr(self, 'properties', None) or {}
        raw = props.get('capacity_lbs', props.get('capacity_weight_lbs'))
        if raw is None:
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    def can_accept_item(self, item_name, qty=1, source_item=None, session=None):
        """Whether this inventory (character or map container) can take an item."""
        from natural20.utils.item_size import resolve_item_size, size_allows

        session = session or getattr(self, 'session', None)
        try:
            amount = max(1, int(qty))
        except (TypeError, ValueError):
            amount = 1

        definition = {}
        if session is not None:
            try:
                definition = session.load_thing(item_name) or {}
            except Exception:
                definition = {}

        item_size = resolve_item_size(item_name, session, source_item, definition)
        max_size = self.stored_max_item_size()
        if max_size and not size_allows(item_size, max_size):
            label = self.label() if callable(getattr(self, 'label', None)) else getattr(self, 'name', 'container')
            return False, f'{label} cannot hold {item_size} items (max {max_size})'

        added_weight = 0.0
        if isinstance(source_item, dict) and source_item.get('weight') is not None:
            try:
                added_weight = float(source_item.get('weight') or 0) * amount
            except (TypeError, ValueError):
                added_weight = 0.0
        elif definition:
            try:
                added_weight = float(definition.get('weight') or 0) * amount
            except (TypeError, ValueError):
                added_weight = 0.0

        object_capacity = self.stored_weight_capacity_lbs()
        if object_capacity is not None:
            current = 0.0
            weight_fn = getattr(self, 'inventory_weight', None)
            if callable(weight_fn):
                try:
                    current = float(weight_fn(session) or 0)
                except Exception:
                    current = 0.0
            if current + added_weight > object_capacity + 1e-6:
                remaining = max(0.0, object_capacity - current)
                return False, (
                    f'Not enough room in {self.label() if callable(getattr(self, "label", None)) else self} '
                    f'({remaining:.1f} lb remaining of {object_capacity:.0f} lb capacity)'
                )

        if self._is_ground_tile() or self.object():
            return True, None

        if hasattr(self, 'carry_capacity'):
            current = 0.0
            if hasattr(self, 'carry_weight_status'):
                try:
                    current = float((self.carry_weight_status(session) or {}).get('weight_lbs') or 0)
                except Exception:
                    current = 0.0
            else:
                try:
                    current = float(self.inventory_weight(session) or 0)
                except Exception:
                    current = 0.0
            try:
                capacity = float(self.carry_capacity())
            except Exception:
                capacity = None
            if capacity is not None and current + added_weight > capacity + 1e-6:
                remaining = max(0.0, capacity - current)
                return False, (
                    f'Exceeds carrying capacity '
                    f'({remaining:.1f} lb remaining of {capacity:.0f} lb)'
                )

        return True, None

    @staticmethod
    def _dump_effect_descriptor(descriptor):
        # Store entity references inside effect descriptors as uid strings
        # (resolved back by natural20.utils.serialization.relink_spell_entities
        # and Map.from_dict). Live objects here would make an entity that is
        # linked to itself (e.g. a self-targeted Mirror Image) serialize as a
        # node referencing itself, which PyYAML cannot construct on load.
        if not isinstance(descriptor, dict):
            return descriptor
        dumped = dict(descriptor)
        for key in ('source', 'target'):
            value = dumped.get(key)
            if isinstance(value, (list, tuple, set)):
                dumped[key] = [
                    str(uid) if (uid := getattr(item, 'entity_uid', None)) is not None else item
                    for item in value
                ]
            else:
                uid = getattr(value, 'entity_uid', None)
                if uid is not None:
                    dumped[key] = str(uid)
        return dumped

    def _dump_effects(self):
        return {
            status: [self._dump_effect_descriptor(d) for d in (descriptors or [])]
            for status, descriptors in (self.effects or {}).items()
        }

    def _dump_casted_effects(self):
        return [self._dump_effect_descriptor(d) for d in (self.casted_effects or [])]

    def to_dict(self):
        from natural20.weapon_mastery import mastery_state_to_dict
        return {
            'name': self.name,
            'properties': self.properties,
            'attributes': self.attributes,
            'inventory': self.inventory,
            'effects': self._dump_effects(),
            'status': self.statuses,
            'death_saves': self.death_saves,
            'death_fails': self.death_fails,
            'concentration': self.concentration,
            'casted_effects': self._dump_casted_effects(),
            'grapples': self.grapples,
            'temp_hp' : self._temp_hp,
            'group' : self.group,
            'activated' : self.activated,
            'help_actions': self.help_actions,
            'helping_with': list(self.helping_with),
            # Hover state for flyers (docs/ELEVATION.md): the flying flag
            # plus altitude in feet above the current square's floor.
            'flying': bool(self.flying),
            'altitude_ft': float(getattr(self, 'altitude_ft', 0.0) or 0.0),
            'resources': {name: pool.to_dict() for name, pool in (getattr(self, 'resources', None) or {}).items()},
            **mastery_state_to_dict(self),
        }

    def long_rest(self, battle=None, battle_map=None, force=False, require_rations=False):
        """Take a long rest.

        Restrictions (waived when ``force=True``):

        * Combat must not be in progress.
        * No hostile creature may be within :pyattr:`REST_HOSTILE_RADIUS_FT`.
        * The current map and/or campaign must not opt out of long rests via
          ``allow_long_rest: false`` on the map properties or game.yml.
        * When ``require_rations=True`` the entity must have at least one
          ``rations`` item in its inventory; the ration is consumed.

        ``require_rations`` defaults to ``False`` so that legacy programmatic
        callers (and unit tests that do not stage rations) are unaffected;
        the web layer opts in.
        """
        resolved_map = self._resolve_rest_map(battle_map)
        if not force:
            self._check_rest_preconditions(battle, resolved_map, 'long')
            self._check_long_rest_location(resolved_map)
            if require_rations:
                self._consume_long_rest_rations()
        self.attributes['hp'] = self.properties['max_hp']
        self.death_saves = 0
        self.death_fails = 0
        self.statuses.clear()
        self.casted_effects.clear()
        self.grapples.clear()
        self.drop_concentration()
        self._temp_hp = 0
        from natural20.utils.monster_traits import clear_max_hp_reduction, reset_legendary_resistance
        reset_legendary_resistance(self)
        clear_max_hp_reduction(self)
        from natural20.utils.summons import dismiss_summons, reset_summon_uses
        dismiss_summons(self, reason='expired', include_pending=True)
        reset_summon_uses(self)
        # Half-Orc Relentless Endurance recharges on a long rest.
        if hasattr(self, 'relentless_endurance_used'):
            self.relentless_endurance_used = False
        # Tabaxi Feline Agility recharges on a long rest as a fallback.
        if hasattr(self, 'feline_agility_used'):
            self.feline_agility_used = False
        # Reset breath weapon usage on long rest (Dragonborn racial trait)
        if hasattr(self, 'breath_weapon_used'):
            self.breath_weapon_used = False
        # Prayer of Healing becomes available again after a long rest.
        from natural20.spell.prayer_of_healing_spell import clear_prayer_gate
        clear_prayer_gate(self)

        # Recover spent hit dice: floor(level/2), minimum 1, capped at max
        # per die type.  PCs track per-class hit-die maxima; NPCs use a
        # single npc_type bucket (max stored on _max_hit_die).
        max_hit_die = getattr(self, 'max_hit_die', None) or getattr(self, '_max_hit_die', None) or {}
        total_max = sum(max_hit_die.values()) if max_hit_die else 0
        if total_max > 0:
            recover = max(1, total_max // 2)
            for die_type in sorted(self._current_hit_die.keys()):
                if recover <= 0:
                    break
                # Compute the per-die-type max.  PCs key max_hit_die by class
                # name and we don't have a class->die mapping here, so cap at
                # total_max which is always >= per-die-type count.
                current = self._current_hit_die.get(die_type, 0)
                room = total_max - current
                if room <= 0:
                    continue
                grant = min(recover, room)
                self._current_hit_die[die_type] = current + grant
                recover -= grant

        # Per-class long-rest hooks (paladin lay on hands pool, etc.).
        for klass in self._iter_class_names():
            hook = getattr(self, f"long_rest_for_{klass}", None)
            if callable(hook):
                hook(None)
            elif callable(getattr(self, 'is_data_driven_class', None)) and self.is_data_driven_class(klass):
                self.long_rest_for_data_class(klass)

        from natural20.utils.class_mechanics import apply_rest_effects
        apply_rest_effects(self, 'long_rest')
        from natural20.utils.attunement import complete_pending
        complete_pending(self, 'long_rest')
        if (getattr(self, 'race_properties', None) or {}).get('inspiration_on_long_rest'):
            self.grant_inspiration()

        self.restore_resources('long_rest')
        self.resolve_trigger('long_rest')
        try:
            from natural20.weapon_mastery import clear_mastery_state
            clear_mastery_state(self)
        except Exception:
            pass
        self.event_manager.received_event({'source': self, 'event': 'long_rest'})

    def t(self, key, **kwargs):
        return self.session.t(key, kwargs)

    def has_help(self):
        """Check if the entity has any help actions available"""
        return len(self.help_actions) > 0