import yaml
import os
from pathlib import Path
from collections import deque
from natural20.yaml_loader import (
    campaign_import_roots,
    expansion_pack_roots,
    load_campaign_resource_path,
    load_campaign_yaml,
    load_yaml,
    templates_root,
)
from natural20.npc import Npc
from natural20.event_manager import EventManager
from natural20.player_character import PlayerCharacter
from natural20.map import Map
from natural20.map_stack import MapStackRegistry
from natural20.map_set import ROOT_MAP_SET_ID, MapSetRegistry
from natural20.entity_registry import EntityRegistry
import i18n
from copy import deepcopy
import pdb

def represent_map(dumper, data):
    return dumper.represent_mapping('!map', data.to_dict())

def represent_battle(dumper, data):
    return dumper.represent_mapping('!battle', data.to_dict())



# typed: true
class Session:
    def __init__(self, root_path=None, event_manager=None, conversation_handlers=None):
        if not event_manager:
            event_manager = EventManager()
        self.root_path = root_path or '.'
        self.session_state = {}
        self.weapons = {}
        self.equipment = {}
        self.objects = {}
        self.thing = {}
        self.magic_items = {}  # magic_items.yml cache
        self.char_classes = {}
        self.spells = {}
        self.settings = {
            'manual_dice_roll': False
        }
        self.game_time = 0
        self.render_for_text = True
        self.event_log = deque(maxlen=100)
        self.default_locale = 'en'
        self.event_manager = event_manager
        self.conversation_handlers = conversation_handlers or {}
        self.message_spell_links = {}
        # Centralized entity registry for UID-based lookup/serialization
        self.entity_registry = EntityRegistry()
        locale_path = os.path.join(self.root_path, 'locales')
        from natural20.utils.localization import ensure_default_locale_paths
        ensure_default_locale_paths(locale_path)
        game_file = os.path.join(self.root_path, 'game.yml')
        if os.path.exists(game_file):
            self.game_properties = load_yaml(game_file, campaign_root=self.root_path)
        else:
            raise Exception(f'Missing game {game_file} file')
        self._init_ruleset()
        self._load_all_maps(self.game_properties)
        self._register_progression_listeners()
        # Takeback journal (natural20.undo): campaign knob
        # ``undo: {enabled, limit}`` in game.yml; a fresh session = fresh journal.
        from natural20 import undo as _undo
        _undo.configure_from_session(self)
        # Deterministic dice base seed: campaign ``dice_seed`` in game.yml
        # (an integer, or ``auto`` for a random-but-fixed-per-boot base).
        # When unset the engine does not reseed at turn boundaries, keeping
        # the global RNG stream continuous (legacy / test behaviour). The
        # webapp enables it by default for real play. Battle starts combine
        # this seed with round/turn numbers to reseed the RNG at turn start.
        try:
            raw_seed = (self.game_properties or {}).get('dice_seed')
        except (AttributeError, TypeError):
            raw_seed = None
        if raw_seed is None:
            self.dice_seed = None
        elif raw_seed is False or str(raw_seed).strip().lower() in (
                'none', 'off', 'no', 'false', ''):
            self.dice_seed = None
        elif raw_seed is True or str(raw_seed).strip().lower() in (
                'auto', 'random', 'yes', 'on'):
            import os as _os
            self.dice_seed = int.from_bytes(_os.urandom(4), 'little')
        else:
            try:
                self.dice_seed = int(raw_seed)
            except (TypeError, ValueError):
                self.dice_seed = None

    def _init_ruleset(self):
        """Load campaign-scoped ruleset from ``game.yml`` (default ``5e-2014``)."""
        from natural20.ruleset.factory import get_ruleset

        ruleset_id = None
        overrides = None
        if isinstance(self.game_properties, dict):
            ruleset_id = self.game_properties.get('ruleset')
            raw_overrides = self.game_properties.get('ruleset_overrides')
            if isinstance(raw_overrides, dict):
                overrides = raw_overrides
        self.ruleset = get_ruleset(ruleset_id, overrides=overrides)

    def _register_progression_listeners(self):
        from natural20.progression import register_progression_event_listeners

        register_progression_event_listeners(self)

    def register_conversation_handler(self, type, handler):
        print(f'Registering conversation handler {type} {handler}')
        self.conversation_handlers[type] = handler

    def conversation_controller(self, entity, handler, prompt):
        if handler not in self.conversation_handlers:
            raise Exception(f'Unknown conversation handler: {handler}')
        return self.conversation_handlers[handler](entity, prompt)

    def reset(self):
        self.game_time = 0
        self.session_state = {}
        self.event_log = deque(maxlen=100)

    def map_for(self, entity):
        return self.map_for_entity(entity)

    def map_set_for(self, map_name):
        registry = getattr(self, 'map_sets', None)
        if registry is None:
            return ROOT_MAP_SET_ID
        return registry.set_for_map(map_name)

    def maps_in_set(self, set_id=None):
        set_id = set_id or getattr(self, 'active_map_set', None) or ROOT_MAP_SET_ID
        registry = getattr(self, 'map_sets', None)
        if registry is None:
            return list((self.maps or {}).keys())
        return registry.maps_in_set(set_id)

    def same_map_set(self, a, b):
        registry = getattr(self, 'map_sets', None)
        if registry is None:
            return True
        return registry.same_map_set(a, b)

    def _maps_for_lookup(self, map_set=None):
        maps = getattr(self, 'maps', None) or {}
        if not maps:
            return []
        preferred = map_set if map_set is not None else getattr(self, 'active_map_set', None)
        if not preferred:
            return list(maps.values())
        in_set = []
        rest = []
        for name, map_obj in maps.items():
            if self.map_set_for(name) == preferred:
                in_set.append(map_obj)
            else:
                rest.append(map_obj)
        return in_set + rest

    def map_for_entity(self, entity, map_set=None):
        search = self._maps_for_lookup(map_set)
        if map_set is not None or getattr(self, 'active_map_set', None):
            preferred = map_set if map_set is not None else self.active_map_set
            search = [m for m in search if self.map_set_for(getattr(m, 'name', None)) == preferred]
        for map_obj in search:
            if isinstance(entity, str):
                _entity = map_obj.entity_by_uid(entity) or self.entity_registry.get(entity)
            else:
                _entity = entity

            if _entity in map_obj.entities:
                return map_obj

            if _entity in map_obj.interactable_objects.keys():
                return map_obj
        return None

    def maps_for_entity(self, entity):
        found = []
        for map_obj in (self.maps or {}).values():
            if isinstance(entity, str):
                _entity = map_obj.entity_by_uid(entity) or self.entity_registry.get(entity)
            else:
                _entity = entity
            if _entity in getattr(map_obj, 'entities', {}) or _entity in getattr(map_obj, 'interactable_objects', {}):
                found.append(map_obj)
        return found

    def stack_for_map(self, map_name):
        if not hasattr(self, 'map_stacks'):
            return None
        return self.map_stacks.stack_for_map(map_name)

    def stack_for_entity(self, entity):
        m = self.map_for_entity(entity)
        if m is None:
            return None
        return self.stack_for_map(m.name)

    def entity_by_uid(self, entity_uid):
        # Prefer centralized registry for O(1) lookup
        ent = self.entity_registry.get(entity_uid)
        if ent is not None:
            return ent
        # Fallback: scan maps (helps with legacy states during migration)
        for _, map_obj in self.maps.items():
            entity = map_obj.entity_by_uid(entity_uid)
            if entity:
                return entity
        return None

    # Convenience helpers for registry usage
    def register_entity(self, entity):
        # Choke point every runtime entity passes through: make its mutable
        # state journal-aware for the takeback system (natural20.undo).
        from natural20 import undo as _undo
        _undo.instrument_entity(entity)
        return self.entity_registry.register(entity)

    def uid_for(self, entity):
        return self.entity_registry.get_uid(entity)

    def rebuild_entity_registry(self, maps=None, battle=None):
        """Rebuild the central entity registry by scanning maps and (optionally) battle.

        Args:
            maps: Iterable of maps to scan; defaults to self.maps.values() if None.
            battle: Optional Battle to include for entity registration.
        """
    # Do not clear here to preserve entities already registered by deserializers
        def _pin_reg(entity):
            # register_entity (undo-instrumented) plus a strong registry ref so
            # deserialized entities/objects survive a full gc.collect() (the
            # registry otherwise keeps only weak refs). See Map.from_dict._pin.
            try:
                self.register_entity(entity)
            except Exception:
                pass
            try:
                self.entity_registry.pin(entity)
            except Exception:
                pass

        # Collect maps to scan
        to_scan = []
        if maps is None:
            if hasattr(self, 'maps') and isinstance(self.maps, dict):
                to_scan = list(self.maps.values())
        else:
            to_scan = list(maps)

        for m in to_scan:
            # Entities and their positions
            try:
                for ent in list(m.entities.keys()):
                    _pin_reg(ent)
            except Exception:
                pass
            # Interactable objects
            try:
                for obj in list(m.interactable_objects.keys()):
                    _pin_reg(obj)
            except Exception:
                pass
            # Grid objects
            try:
                for x in range(m.size[0]):
                    for y in range(m.size[1]):
                        # objects grid
                        try:
                            for obj in m.objects[x][y]:
                                _pin_reg(obj)
                        except Exception:
                            pass
                        # tokens grid
                        try:
                            cell = m.tokens[x][y]
                            # Access via proxy API to avoid sequence-style membership checks
                            ent = None
                            try:
                                ent = cell['entity']
                            except Exception:
                                ent = None
                            if ent is not None:
                                _pin_reg(ent)
                        except Exception:
                            pass
            except Exception:
                pass

        if battle is not None:
            try:
                for ent in list(getattr(battle, 'entities', {}).keys()):
                    _pin_reg(ent)
                for ent in getattr(battle, 'combat_order', []) :
                    _pin_reg(ent)
            except Exception:
                pass

        try:
            from natural20.utils.portable_creature import rehydrate_carried_creatures_in
            seen = set()
            for m in to_scan:
                for ent in list(getattr(m, 'entities', {}).keys()):
                    if id(ent) in seen:
                        continue
                    seen.add(id(ent))
                    rehydrate_carried_creatures_in(self, ent)
                for obj in list(getattr(m, 'interactable_objects', {}).keys()):
                    if id(obj) in seen:
                        continue
                    seen.add(id(obj))
                    rehydrate_carried_creatures_in(self, obj)
        except Exception:
            pass

    def _load_all_maps(self, game_file):
        self.maps = {}

        if 'maps' not in game_file:
            self.maps['index'] = Map(self, game_file.get('starting_map'), name = 'index')
            self.map_sets = MapSetRegistry.from_game_config(game_file, self.maps)
            self._link_maps_within_sets()
            self.map_stacks = MapStackRegistry()
            self.active_map_set = self._initial_active_map_set(game_file)
            return self.maps

        map_with_key = game_file.get('maps', {})
        for name, map_file in map_with_key.items():
            try:
                self.maps[name] = Map(self, map_file, name=name)
            except Exception as exc:
                raise RuntimeError(
                    f"Failed to load map {name!r} from {map_file!r}:\n{exc}"
                ) from exc

        self.map_sets = MapSetRegistry.from_game_config(game_file, self.maps)
        self._link_maps_within_sets()
        self.map_stacks = MapStackRegistry.from_game_config(game_file, self.maps)
        self.active_map_set = self._initial_active_map_set(game_file)

        return self.maps

    def default_map_key(self, map_location=None):
        """Registry key for the campaign starting map (not the legacy ``index`` alias).

        Prefers ``starting_map`` / ``map_location`` when that file is listed in
        ``game.yml`` ``maps:``. ``index`` is only used when it is the starting
        map, or when no starting map is configured (older campaigns).
        """
        maps = self.maps or {}
        props = self.game_properties or {}
        starting = map_location or props.get('starting_map') or ''
        if starting:
            key = os.path.splitext(os.path.basename(str(starting)))[0]
            if key in maps:
                return key
            for map_key, map_path in (props.get('maps') or {}).items():
                if map_key not in maps:
                    continue
                path = str(map_path)
                if (
                    path.endswith(key)
                    or path.endswith(f'{key}.yml')
                    or str(starting).endswith(f'{map_key}.yml')
                    or path == str(starting)
                    or path == str(starting).removesuffix('.yml')
                ):
                    return map_key
        if 'index' in maps:
            return 'index'
        if maps:
            return next(iter(maps))
        return None

    def _initial_active_map_set(self, game_file):
        explicit = (game_file or {}).get('starting_map_set')
        if explicit and self.map_sets.get(explicit):
            return explicit
        start_key = self.default_map_key()
        if start_key:
            return self.map_set_for(start_key)
        return ROOT_MAP_SET_ID

    def _link_maps_within_sets(self):
        for map_obj in (self.maps or {}).values():
            map_obj.linked_maps = {}
            set_id = self.map_set_for(map_obj.name)
            for name in self.maps_in_set(set_id):
                linked = (self.maps or {}).get(name)
                if linked is not None and linked is not map_obj:
                    map_obj.add_linked_map(name, linked)

    def register_map(self, name, map_or_map_file, map_set=None):
        if isinstance(map_or_map_file, str):
            self.maps[name] = Map(self, map_or_map_file, name=name)
        else:
            self.maps[name] = map_or_map_file
        set_id = map_set or getattr(self, 'active_map_set', None) or ROOT_MAP_SET_ID
        if getattr(self, 'map_sets', None) is None:
            self.map_sets = MapSetRegistry.from_game_config(self.game_properties, self.maps)
        self.map_sets.assign_map(name, set_id)
        self._link_maps_within_sets()
        return self.maps[name]

    def unregister_map(self, name):
        """Remove a dynamically created map (e.g. an ephemeral pocket
        dimension) from the registry and its map set. The map object itself
        is not modified; entities on it keep their registry entries."""
        battle_map = (self.maps or {}).pop(name, None)
        if battle_map is not None:
            if getattr(self, 'map_sets', None) is not None:
                self.map_sets.remove_map(name)
            self._link_maps_within_sets()
        return battle_map

    def groups(self):
        return self.game_properties.get('groups', {})

    def opposing(self, group1, group2):

        group1_info = self.groups()[group1]
        group2_info = self.groups()[group2]

        if group2 in group1_info.get('enemies', []):
            return True
        if group1 in group2_info.get('enemies', []):
            return True
        return False


    @staticmethod
    def new_session(root_path=None):
        session = Session(root_path)
        return session

    @staticmethod
    def current_session():
        return Session.session

    @staticmethod
    def set_session(session):
        Session.session = session

    def clear_event_log(self):
        self.event_log.clear()

    def log_event(self, event):
        self.event_log.append(event)

    def update_settings(self, settings):
        valid_settings = ['manual_dice_roll']
        for k in settings.keys():
            if k not in valid_settings:
                raise Exception('Invalid settings')
        self.settings.update(settings)

    def setting(self, k):
        valid_settings = ['manual_dice_roll']
        if k not in valid_settings:
            raise Exception('Invalid settings')
        return self.settings[k]

    def increment_game_time(self, seconds=6):
        from natural20 import undo as _undo
        _undo.save_attrs(self, 'game_time')
        self.game_time += seconds
        from natural20.utils.monster_traits import tick_session_misty_escapes
        tick_session_misty_escapes(self)
        from natural20.utils.item_mechanics import tick_item_regeneration
        tick_item_regeneration(self)
        from natural20.utils.attunement import tick_attunement
        tick_attunement(self)

    def load_characters(self):
        return [character for _path, character in self.load_characters_with_paths()]

    def load_characters_with_paths(self):
        """Return ``(sheet_path, PlayerCharacter)`` pairs for every character sheet."""
        characters = []
        for char_path in self._iter_category_files('characters'):
            char_content = load_yaml(
                char_path,
                campaign_root=str(char_path.parent.parent),
            )
            characters.append((char_path, PlayerCharacter(self, char_content)))
        return characters

    def _category_roots(self, category, include_templates=False):
        roots = [Path(self.root_path).resolve()]
        roots.extend(campaign_import_roots(self.root_path))
        # Expansion packs are added as separate roots so their category
        # subdirectories (e.g. races/, npcs/) appear after campaign-local
        # files but before templates.
        for expansion_root in expansion_pack_roots(self.root_path):
            roots.append(expansion_root)
        if include_templates:
            from natural20.yaml_loader import ruleset_overlay_root

            overlay = ruleset_overlay_root(
                getattr(getattr(self, "ruleset", None), "name", None)
            )
            if overlay is not None:
                roots.append(overlay)
            roots.append(templates_root())

        folders = []
        seen = set()
        for root in roots:
            folder = (root / category).resolve()
            if folder in seen:
                continue
            seen.add(folder)
            if folder.is_dir():
                folders.append(folder)
        return folders

    def _iter_category_files(self, category, include_templates=False):
        seen = set()
        for folder in self._category_roots(category, include_templates=include_templates):
            for path in sorted(folder.glob('*.yml')):
                key = path.stem.lower()
                if key in seen:
                    continue
                seen.add(key)
                yield path

    def save_state(self, state_type, value=None):
        if value is None:
            value = {}
        self.session_state.setdefault(state_type, {})
        self.session_state[state_type].update(value)

    def load_state(self, state_type):
        return self.session_state.get(state_type, {})

    def has_save_game(self):
        return os.path.exists(os.path.join(self.root_path, 'savegame.yml'))

    def save_game(self, battle, maps, filename=None):
        from natural20.battle import Battle

        if maps and not isinstance(maps, list):
            maps = [maps]
        state = {'session': self, 'maps': battle.maps if battle else maps, 'battle': battle}
        yaml_str = yaml.safe_dump(state)
        if filename:
            with open(os.path.join(self.root_path, filename), 'w') as f:
                f.write(yaml_str)
        return yaml_str

    def save_character(self, name, data):
        with open(os.path.join(self.root_path, 'characters', f'{name}.yml'), 'w') as f:
            yaml.safe_dump(data, f)

    def load_save(self, yaml=None, filename=None):
        save_file = os.path.join(self.root_path, filename)
        if yaml:
            return yaml.safe_load(yaml)
        elif os.path.exists(save_file):
            with open(save_file, 'r') as f:
                return yaml.safe_load(f)
        return None

    def _canonical_npc_type(self, npc_type: str) -> str:
        """Resolve npc YAML stem case-insensitively (e.g. Wolf -> wolf)."""
        raw = npc_type.strip()
        if not raw:
            return npc_type

        def _index_yml_stems(folder: str) -> dict:
            if not os.path.isdir(folder):
                return {}
            idx = {}
            for fn in os.listdir(folder):
                if fn.endswith('.yml'):
                    stem = os.path.splitext(fn)[0]
                    idx[stem.lower()] = stem
            return idx

        keys = (raw.lower(), raw.lower().replace(' ', '_'))

        for folder in self._category_roots('npcs', include_templates=True):
            idx = _index_yml_stems(str(folder))
            for k in keys:
                if k in idx:
                    return idx[k]

        return raw

    def npc(self, npc_type, options=None):
        if options is None:
            options = {}
        if isinstance(npc_type, str):
            npc_type = self._canonical_npc_type(npc_type)
        return Npc(self, npc_type, options)

    @staticmethod
    def _is_spawnable_npc_sheet(details) -> bool:
        """True when a YAML document is a combat/stat NPC sheet, not an asset manifest."""
        if not isinstance(details, dict) or not details:
            return False
        return "ability" in details and "actions" in details

    def load_npcs(self):
        npcs = []
        for path in self._iter_category_files('npcs', include_templates=True):
            npc_name = path.stem
            npc_details = load_yaml(path, campaign_root=str(path.parent.parent))
            if not self._is_spawnable_npc_sheet(npc_details):
                continue
            npcs.append(Npc(self, npc_name, { 'rand_life': True }))
        return npcs
    

    def npc_info(self, familiar=False):
        npc_info = {}
        for path in self._iter_category_files('npcs', include_templates=True):
            npc_name = path.stem
            npc_details = load_yaml(path, campaign_root=str(path.parent.parent))
            if not self._is_spawnable_npc_sheet(npc_details):
                continue
            if familiar and not npc_details.get('familiar', False):
                continue

            npc_info[npc_name] = {
                **npc_details,
                'id': npc_name,
                'label': npc_details.get('label', npc_name),
            }
        return npc_info

    def load_races(self):
        races = {}
        for path in self._iter_category_files('races', include_templates=True):
            race_name = path.stem
            races[race_name] = load_yaml(path, campaign_root=self.root_path)
        return races

    def load_classes(self):
        classes = {}
        for path in self._iter_category_files('char_classes', include_templates=True):
            class_name = path.stem
            classes[class_name] = load_yaml(path, campaign_root=self.root_path)
        return classes

    def load_spell(self, spell):
        if spell not in self.spells:
            self._ensure_spells_loaded()
            spell_details = self.spells.get(spell)
            if not spell_details:
                raise Exception(f'Spell {spell} not found')
        return self.spells[spell]

    def _ensure_spells_loaded(self):
        if getattr(self, '_spells_catalog_loaded', False):
            return
        for spell_id, spell_details in self.load_yaml_file('items', 'spells').items():
            if spell_id in self.spells:
                continue
            self.spells[spell_id] = spell_details
            self.spells[spell_id]['id'] = spell_id
        self._spells_catalog_loaded = True
    
    def load_all_spells(self):
        self._ensure_spells_loaded()
        return dict(self.spells)

    def load_class(self, klass):
        if klass not in self.char_classes:
            self.char_classes[klass] = self.load_yaml_file('char_classes', klass)
        return self.char_classes[klass]

    def load_magic_item(self, item):
        """Load a single magic item from items/magic_items.yml."""
        if item not in self.magic_items:
            try:
                magic = self.load_yaml_file('items', 'magic_items')
            except FileNotFoundError:
                magic = {}
            self.magic_items[item] = magic.get(item)
            if self.magic_items[item] is not None:
                # Magic weapons and armor are equippable
                if self.magic_items[item].get('type') in ['shield', 'armor'] or \
                   self.magic_items[item].get('subtype') == 'weapon':
                    self.magic_items[item]['equippable'] = True
                self.magic_items[item].setdefault('id', item)
        return self.magic_items[item]

    def load_all_magic_items(self):
        """Load all magic items from items/magic_items.yml."""
        try:
            return self.load_yaml_file('items', 'magic_items')
        except FileNotFoundError:
            return {}

    def load_weapon(self, weapon):
        # Check magic items first (magic weapons live in magic_items.yml)
        magic = self.load_magic_item(weapon)
        if magic is not None and magic.get('subtype') == 'weapon':
            if weapon not in self.weapons:
                self.weapons[weapon] = magic
                self.weapons[weapon]['equippable'] = True
                self.weapons[weapon].setdefault('id', weapon)
            return self.weapons[weapon]
        if weapon not in self.weapons:
            weapons = self.load_yaml_file('items', 'weapons')
            self.weapons[weapon] = weapons.get(weapon)
            if self.weapons[weapon] is not None:
                self.weapons[weapon]['equippable'] = True
                # Preserve the YAML id alongside (display) name so consumers
                # (e.g. Monk weapon detection) can look up by id.
                self.weapons[weapon].setdefault('id', weapon)
        return self.weapons[weapon]

    def load_weapons(self):
        return self.load_yaml_file('items', 'weapons')

    def load_thing(self, item):
        if item not in self.thing:
            # Magic items have highest priority
            self.thing[item] = self.load_magic_item(item) or self.load_weapon(item) or self.load_equipment(item) or self.load_object(item)
        return self.thing[item]

    def load_equipment(self, item):
        # Check magic items first (magic armor/shields/accessories)
        magic = self.load_magic_item(item)
        if magic is not None and magic.get('type') in ['shield', 'armor', 'accessory']:
            if item not in self.equipment:
                self.equipment[item] = magic
                self.equipment[item]['equippable'] = True
            return self.equipment[item]
        if item not in self.equipment:
            equipment = self.load_yaml_file('items', 'equipment')
            self.equipment[item] = equipment.get(item)
            if self.equipment[item] and 'equippable' not in self.equipment[item]:
                if self.equipment[item].get('type') in ['shield', 'armor']:
                    self.equipment[item]['equippable'] = True
                else:
                    self.equipment[item]['equippable'] = False
        return self.equipment[item]

    def load_all_equipments(self):
        return self.load_yaml_file('items', 'equipment')

    def load_equipment_packs(self):
        """Load equipment packs from items/equipment_packs.yml"""
        try:
            return self.load_yaml_file('items', 'equipment_packs')
        except FileNotFoundError:
            return {}

    def load_backgrounds(self):
        """Load backgrounds from campaign, imported campaigns, and templates."""
        backgrounds = {}
        for path in self._iter_category_files('backgrounds', include_templates=True):
            background_name = path.stem
            backgrounds[background_name] = load_yaml(
                path,
                campaign_root=self.root_path,
            )
        return backgrounds

    def _ensure_objects_catalog(self):
        """Load items/objects.yml once. Missing names must not retrigger YAML I/O."""
        if getattr(self, "_objects_catalog_loaded", False):
            return
        objects = self.load_yaml_file('items', 'objects') or {}
        if isinstance(objects, dict):
            self.objects.update(objects)
        self._objects_catalog_loaded = True

    def load_object(self, object_name):
        if object_name not in self.objects:
            self._ensure_objects_catalog()
        found = self.objects.get(object_name)
        assert found, f'Object {object_name} not found'
        return deepcopy(found)

    def get_object_prototype(self, object_name):
        """Return the shared, canonical object definition without deepcopy.
        Useful for copy-on-write patterns where instances should not mutate
        the prototype. Callers must treat the returned dict as read-only.
        """
        if object_name not in self.objects:
            self._ensure_objects_catalog()
        found = self.objects.get(object_name)
        assert found, f'Object {object_name} not found'
        return found

    def t(self, token, options=None):
        if options is None:
            options = {}
        return i18n.t(token, **options)

    def load_yaml_file(self, category, resource):
        return load_campaign_yaml(self.root_path, category, resource)

    def update_state(self, state):
        self.session_state.update(state)

    def to_dict(self):
        return {
            'game_time': self.game_time,
            'root_path': self.root_path,
            'session_state': self.session_state,
            'event_log': list(self.event_log),
            'settings': self.settings,
            'render_for_text': self.render_for_text,
            'active_map_set': getattr(self, 'active_map_set', ROOT_MAP_SET_ID),
        }

    def from_dict(data):
        session = Session(data['root_path'])
        session.game_time = data['game_time']
        session.session_state = data['session_state']
        session.event_log = deque(data['event_log'])
        session.settings = data['settings']
        session.render_for_text = data['render_for_text']
        active = data.get('active_map_set')
        if active and getattr(session, 'map_sets', None) and session.map_sets.get(active):
            session.active_map_set = active
        return session