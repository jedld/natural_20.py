import os
import random
import uuid


def _os_urandom_seed():
    """Random seed drawn from the OS, without consuming the module-level
    ``random`` stream (callers/tests seed that independently)."""
    return int.from_bytes(os.urandom(4), 'little')


from natural20.generic_controller import GenericController
from natural20.action import Action
from natural20.actions.attack_action import AttackAction, TwoWeaponAttackAction, LinkedAttackAction
from natural20.weapons import compute_max_weapon_range
from natural20.utils.ac_utils import cover_calculation
from natural20.map import Map
from natural20.session import Session
from natural20.entity import Entity
from natural20.die_roll import DieRoll, Rollable
from natural20.spell.effects.stench_effect import StenchEffect
from natural20 import undo
import pdb
from natural20.uid_containers import EntitiesUIDMap
from natural20.utils.legendary_actions import legendary_pool_size


def build_opposing_groups(session):
    """Derive battle faction hostility from campaign ``game.yml`` groups.

    Resolution order:
    1. If ANY group explicitly lists enemies, honour those and auto-mirror
       missing reverse edges (so 'a' → ['b'] also adds 'b' → ['a']).
    2. If no enemies are defined anywhere, fall back to default factions
       ``{'a': ['b'], 'b': ['a'], 'c': ['c']}`` so that standard group
       names 'a' vs 'b' automatically oppose each other.
    """
    opposing = {}
    for group_name, info in (session.groups() or {}).items():
        if isinstance(info, dict):
            opposing[group_name] = list(info.get('enemies', []))

    if not opposing:
        # No groups defined at all → use defaults
        opposing = {
            'a': ['b'],
            'b': ['a'],
            'c': ['c'],
        }
    else:
        # If at least one enemy list was populated, mirror reverse edges
        # so opposition is bidirectional even when only one side declares it.
        all_group_names = set(opposing.keys())
        for group_name, enemies in list(opposing.items()):
            for enemy in enemies:
                if enemy not in opposing:
                    opposing[enemy] = []
                if group_name not in opposing[enemy]:
                    opposing[enemy].append(group_name)

        # If no enemies were explicitly declared anywhere (all empty),
        # fall back to sensible defaults for common group names.
        has_any_enemies = any(opposing.get(g, []) for g in opposing)
        if not has_any_enemies:
            # Check which group names are actually present
            present_groups = list(all_group_names)
            if 'a' in present_groups or 'b' in present_groups:
                # Default: 'a' vs 'b' are opposing
                if 'a' not in opposing:
                    opposing['a'] = []
                if 'b' not in opposing:
                    opposing['b'] = []
                if 'b' not in opposing.get('a', []):
                    opposing['a'].append('b')
                if 'a' not in opposing.get('b', []):
                    opposing['b'].append('a')
            elif len(present_groups) >= 2:
                # Two or more arbitrary groups: make the first two oppose each other
                g1, g2 = present_groups[0], present_groups[1]
                if g1 not in opposing:
                    opposing[g1] = []
                if g2 not in opposing:
                    opposing[g2] = []
                if g2 not in opposing[g1]:
                    opposing[g1].append(g2)
                if g1 not in opposing[g2]:
                    opposing[g2].append(g1)
            # Single group stays neutral (c-type)

    return opposing


def _animation_uid(value):
    """Normalize ids in animator payloads (SocketIO JSON cannot encode uuid.UUID)."""
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_animation_uid(v) for v in value]
    if hasattr(value, 'entity_uid'):
        return _animation_uid(value.entity_uid)
    return value


def _attack_animation_missed(action):
    """True when the resolved attack result includes a miss (no damage dealt)."""
    for item in getattr(action, 'result', None) or []:
        if isinstance(item, dict) and item.get('type') in ('miss', 'blind_miss'):
            return True
    return False


def _entity_grid_pos(battle, entity_or_uid):
    """Grid [x, y] for an entity at commit time (authoritative for client VFX)."""
    if battle is None or entity_or_uid is None:
        return None
    entity = entity_or_uid
    if not isinstance(entity, Entity):
        try:
            entity = battle.entity_by_uid(entity_or_uid)
        except Exception:
            entity = None
    if entity is None:
        return None
    pos = battle.entity_or_object_pos(entity)
    if pos is None:
        return None
    return [int(pos[0]), int(pos[1])]


def _target_grid_positions(battle, target):
    """Return (primary_target_pos, all_target_positions) for animation payloads."""
    if target is None:
        return None, None
    if isinstance(target, (list, tuple)):
        if (
            len(target) == 2
            and all(isinstance(v, (int, float)) for v in target)
        ):
            pos = [int(target[0]), int(target[1])]
            return pos, [pos]
        positions = []
        for t in target:
            p = _entity_grid_pos(battle, t)
            if p is not None:
                positions.append(p)
        return (positions[0] if positions else None), (positions or None)
    primary = _entity_grid_pos(battle, target)
    return primary, ([primary] if primary else None)


def _look_perception_roll_payload(action):
    """Extract perception roll totals from a resolved LookAction for UI feedback."""
    perception_roll = None
    perception_roll_label = None
    try:
        for item in (getattr(action, 'result', None) or []):
            if item.get('type') != 'look':
                continue
            die_roll = item.get('die_roll')
            if die_roll is None:
                break
            result_attr = getattr(die_roll, 'result', None)
            perception_roll = result_attr() if callable(result_attr) else result_attr
            try:
                perception_roll_label = str(die_roll)
            except Exception:
                perception_roll_label = f"Perception {perception_roll}"
            break
    except Exception:
        pass
    return perception_roll, perception_roll_label


def _resolve_result_damage_amount(item):
    """Return HP actually applied when available, else pre-mitigation roll total."""
    applied = item.get('_applied_damage')
    if applied is not None:
        return max(0, int(applied))
    damage = item.get('damage')
    if damage is None:
        return 0
    amount = damage.result() if isinstance(damage, Rollable) else int(damage)
    sneak = item.get('sneak_attack')
    if sneak is not None:
        amount += sneak.result() if isinstance(sneak, Rollable) else int(sneak)
    return max(0, amount)


def _damage_events_from_action(action, battle=None):
    """Build client-facing damage number payloads from resolved action results."""
    events = []
    for item in getattr(action, 'result', None) or []:
        if not isinstance(item, dict):
            continue
        if item.get('type') not in ('damage', 'spell_damage'):
            continue
        target = item.get('target')
        if target is None:
            continue
        amount = _resolve_result_damage_amount(item)
        if amount <= 0:
            continue
        source = item.get('source') or getattr(action, 'source', None)
        attack_roll = item.get('attack_roll')
        critical = False
        attack_roll_total = None
        if attack_roll is not None:
            if hasattr(attack_roll, 'nat_20'):
                try:
                    critical = bool(attack_roll.nat_20())
                except Exception:
                    critical = False
            if hasattr(attack_roll, 'result'):
                try:
                    attack_roll_total = attack_roll.result()
                except Exception:
                    attack_roll_total = None
        save_failed = item.get('save_failed') if item.get('type') == 'spell_damage' else None
        half = bool(
            item.get('type') == 'spell_damage'
            and save_failed is False
            and item.get('spell_save') is not None
        )
        events.append({
            'target': _animation_uid(getattr(target, 'entity_uid', None)),
            'source': _animation_uid(getattr(source, 'entity_uid', None) if source is not None else None),
            'position': _entity_grid_pos(battle, target),
            'amount': amount,
            'damage_type': item.get('damage_type') or 'damage',
            'critical': critical,
            'save_failed': save_failed,
            'half': half,
            'attack_roll_total': attack_roll_total,
        })
    return events


def _npc_special_effect(action):
    """Client VFX key declared on an NPC's YAML ``actions`` entry.

    NPC attacks (``AttackAction.npc_action``) and breath weapons
    (``NpcAreaAction`` area_save configs) may carry a ``special_effect`` key
    naming a pre-baked renderer in the webapp's ``SpellEffects`` registry
    (``webapp/static/spell_effects.js``). Returns ``None`` when unset or when
    the action has no NPC action config (player actions).
    """
    try:
        npc_action = getattr(action, 'npc_action', None)
        if not isinstance(npc_action, dict):
            config = getattr(action, '_config', None)
            if callable(config):
                config = config()
            npc_action = config
        if not isinstance(npc_action, dict):
            return None
        effect = npc_action.get('special_effect')
        if effect:
            return str(effect).strip()
    except Exception:
        return None
    return None


def action_animator(action, battle=None):
    def target_id(action):
        if hasattr(action, 'target') and action.target:
            if isinstance(action.target, (list, tuple)):
                return [
                    _animation_uid(t.entity_uid if isinstance(t, Entity) else t)
                    for t in action.target
                ]
            if isinstance(action.target, Entity):
                return _animation_uid(action.target.entity_uid)
            return _animation_uid(action.target)
        return None

    if action and action.action_type == 'attack':
        target_pos, target_positions = _target_grid_positions(battle, getattr(action, 'target', None))
        blind_square = getattr(action, 'target_square', None)
        if target_pos is None and blind_square is not None:
            target_pos = [int(blind_square[0]), int(blind_square[1])]
            target_positions = [target_pos]
        message = {
            'target': target_id(action),
            'source': _animation_uid(action.source.entity_uid),
            'ranged': action.ranged_attack(),
            'type': 'attack',
            'label': action.label(),
            'miss': _attack_animation_missed(action),
            'source_pos': _entity_grid_pos(battle, action.source),
            'target_pos': target_pos,
            'target_positions': target_positions,
        }
        damage_events = _damage_events_from_action(action, battle)
        if damage_events:
            message['damage_events'] = damage_events
        special_effect = _npc_special_effect(action)
        if special_effect:
            message['special_effect'] = special_effect
        return {'type': 'attack', 'message': message}
    elif action and action.action_type == 'move':
        return {
            'type': 'move',
            'token_image': action.source.token_image(),
            'token_size': action.source.token_size(),
            'transform': action.source.token_image_transform(),
        }
    elif action and action.action_type == 'spell':
        # Try to include the spell short name (e.g., 'bless') for client-side visuals
        try:
            spell_name = None
            if getattr(action, 'spell_action', None):
                props = getattr(action.spell_action, 'properties', None) or {}
                spell_name = props.get('id') or action.spell_action.short_name()
            elif getattr(action, 'spell_class', None):
                spell_name = getattr(action.spell_class, '__name__', None)
                if spell_name and spell_name.endswith('Spell'):
                    spell_name = spell_name[:-5]
            if isinstance(spell_name, str):
                spell_name = spell_name.lower().replace(' ', '_')
        except Exception:
            spell_name = None

        extra_message = {}
        if spell_name in ('misty_step', 'dimension_door'):
            origin = getattr(action, 'misty_step_from', None)
            if origin is not None:
                extra_message['from'] = list(origin)

        target_pos, target_positions = _target_grid_positions(battle, getattr(action, 'target', None))

        message = {
            'target': target_id(action),
            'target_pos': target_pos,
            'target_positions': target_positions,
            'source': _animation_uid(action.source.entity_uid),
            'source_pos': _entity_grid_pos(battle, action.source),
            'type': 'spell',
            'label': action.label(),
            'spell': spell_name,
            **extra_message
        }
        damage_events = _damage_events_from_action(action, battle)
        if damage_events:
            message['damage_events'] = damage_events
        # Generic per-action renderer extras (area spells ship their
        # footprint squares and lingering VFX config here).
        extra = getattr(action, 'animation_extra', None)
        if callable(extra):
            try:
                extra = extra()
            except Exception:
                extra = None
            if isinstance(extra, dict):
                message.update(extra)
        return {'type': 'spell', 'message': message}
    elif action and action.action_type == 'look':
        perception_roll, perception_roll_label = _look_perception_roll_payload(action)
        message = {
            'target': target_id(action),
            'source': _animation_uid(action.source.entity_uid),
            'type': 'look',
            'label': action.label(),
            'spell': 'look',
        }
        if perception_roll is not None:
            message['perception_roll'] = perception_roll
        if perception_roll_label:
            message['perception_roll_label'] = perception_roll_label
        return {'type': 'spell', 'message': message}
    else:
        message = {
            'target': target_id(action),
            'source': _animation_uid(action.source.entity_uid),
            'source_pos': _entity_grid_pos(battle, action.source),
            'type': action.action_type,
            'label': action.label(),
            'spell': action.action_type
        }
        target_pos, target_positions = _target_grid_positions(battle, getattr(action, 'target', None))
        if target_pos is not None:
            message['target_pos'] = target_pos
            message['target_positions'] = target_positions
        damage_events = _damage_events_from_action(action, battle)
        if damage_events:
            message['damage_events'] = damage_events
        special_effect = _npc_special_effect(action)
        if special_effect:
            message['special_effect'] = special_effect
        # Generic per-action renderer extras (e.g. Line of Flame ships its
        # footprint squares and a spell_effects.js VFX key).
        extra = getattr(action, 'animation_extra', None)
        if callable(extra):
            try:
                extra = extra()
            except Exception:
                extra = None
            if isinstance(extra, dict):
                message.update(extra)
        return {'type': 'spell', 'message': message}

class Battle():
    def __init__(self, session: Session, maps: Map, standard_controller=None, animation_log_enabled=False):
        passed_all_maps = isinstance(maps, dict)
        if isinstance(maps, list):
            self.maps = maps
        elif isinstance(maps, dict):
            self.maps = list(maps.values())
        elif maps:
            self.maps = [maps]
        else:
            self.maps = None

        self.session = session
        if passed_all_maps and self.maps and session is not None:
            active = getattr(session, 'active_map_set', None)
            if active:
                in_set = [
                    m for m in self.maps
                    if session.map_set_for(getattr(m, 'name', None)) == active
                ]
                if in_set:
                    self.maps = in_set
        self._ensure_stack_maps()

        self.combat_order = []
        self.current_turn_index = 0
        self.battle_field_events = {}
        self.round = 0
        # Battle scripts (``natural20.scripting``) can end the fight via the
        # ``end_battle`` step; ``battle_ends()`` honors this flag.
        self.script_end_battle = False
        # Persistent area-of-effect zones (Spike Growth, Web, Spirit
        # Guardians, etc.). Spells append via ``register_zone`` and ticks
        # are driven by ``start_turn`` / ``end_turn`` and movement events.
        self.active_zones = []
        # Reaction trigger registry. Maps trigger name (e.g.
        # 'attack_hit', 'damage_taken') to a list of (handler, priority)
        # entries. Handlers are invoked by ``fire_reaction_window``.
        self.reaction_handlers = {}
        # Readied (Hold) actions: ``entity_uid`` -> ``ReadyActionState``.
        # Populated by ``ReadyAction.apply`` and consumed by
        # ``trigger_event`` when the readier's trigger fires.
        self.readied_actions = {}
        self._ready_action_resolver = None
        # Phase 4 summons registry: owner_uid (str) -> list[SummonedEntity].
        self.summons_by_owner = {}
        # Store entity states in a UID-backed map for robust serialization and lookups
        self.entities = EntitiesUIDMap(session)
        self.started = False
        self.groups = {}
        self.late_comers = []
        self.battle_log = []
        # (hit_state, entity) pairs whose grouped-hit concentration save is
        # deferred until the whole attack's damage items are applied
        # (issue #6 item 57); flushed at the end of Battle.commit.
        self._pending_concentration_checks = []
        # UID of the creature whose manual legendary action window is open,
        # plus UIDs still waiting for theirs after the current turn ended.
        self.legendary_phase = None
        self.pending_legendary_phases = []
        self.animation_log_enabled = animation_log_enabled
        self.animation_log = []
        # Takeback system (natural20.undo): monotonically increasing turn
        # counter used as the rewind anchor token, plus the per-battle dice
        # seed that makes every turn's RNG stream reproducible.
        self.turn_seq = 0
        self.dice_seed = None
        undo.instrument_battle(self)

        if not standard_controller:
            self.standard_controller = GenericController
        else:
            self.standard_controller = standard_controller
        self.event_manager = session.event_manager
        self.opposing_groups = build_opposing_groups(session)
        # Bridge ``event_manager``-level lifecycle events (``unconscious``,
        # ``died``) into a battle-level ``goes_down`` trigger so readied
        # actions like "use a healing potion if my ally drops" can fire.
        # Listeners are gated on this battle being alive and having any
        # readied actions waiting on ``goes_down`` to avoid touching stale
        # state from prior battles that share the same session event_manager.
        self._goes_down_listener_installed = False
        self._object_interaction_listener_installed = False
        self._install_goes_down_bridge()
        self._install_object_interaction_bridge()
        self._install_concentration_break_bridge()
        from natural20.utils.combat_comms import register_battle
        register_battle(self)

    def current_round(self):
        return self.round

    def map_for(self, entity):
        found = self._battle_map_for(entity)
        if found is not None:
            return found
        return self._session_map_for(entity)

    def _session_map_for(self, entity):
        """Resolve maps the battle does not track yet (e.g. a combatant that
        crossed into a map outside the battle's map set)."""
        session = self.session
        if session is None or not hasattr(session, 'maps_for_entity'):
            return None
        candidates = session.maps_for_entity(entity)
        if not candidates:
            return None
        found = candidates[0]
        ent = self.entity_by_uid(entity) if isinstance(entity, str) else entity
        if ent is not None and ent in self.entities:
            if self.maps is None:
                self.maps = []
            self.register_map(found)
        return found

    def _battle_map_for(self, entity):
        if not self.maps or len(self.maps) == 0:
            return None

        maps = list(self.maps)
        session = self.session
        active = getattr(session, 'active_map_set', None) if session is not None else None
        if active and session is not None:
            in_set = [m for m in maps if session.map_set_for(getattr(m, 'name', None)) == active]
            rest = [m for m in maps if m not in in_set]
            maps = in_set + rest

        if isinstance(entity, str):
            for map in maps:
                if map.entity_by_uid(entity):
                    return map
            return None
        else:
            for map in maps:
                if entity in map.entities:
                    return map
                if entity in map.objects:
                    return map
        return None

    def add(self, entity, group, controller=None,
            position=None,
            index = 0,
            token=None, custom_initiative=None, add_to_initiative=False):
        if entity in self.entities:
            return

        if entity is None:
            raise ValueError('entity cannot be nil')

        if entity.properties.get('spiritual'):
            return

        undo.save_attrs(self, 'current_turn_index')
        state = {
            'group': group,
            'action': 0,
            'bonus_action': 0,
            # SRD: every combatant can take a reaction before its first turn
            # (only a *surprised* creature can't, and surprise is not
            # modeled). Opportunity attacks, Shield, and NPC reactions all
            # work from combat start.
            'reaction': 1,
            # Reaction *spells* budget (Counterspell, Shield, Defensive Cast,
            # ...). Defaults to the ruleset's reaction_spell_per_turn (1).
            'reaction_spell': 1,
            'movement': 0,
            'stealth': 0,
            'statuses': set(),
            'active_perception': 0,
            'active_perception_disadvantage': 0,
            'free_object_interaction': 0,
            'legendary_actions': legendary_pool_size(entity),
            'target_effect': {},
            'two_weapon': None,
            'martial_arts_pending': False,
            'hew_pending': None,
            'granted_attack': None,
            'fancy_footwork_targets': set(),
            'positions_entered': {},
            'controller': controller,
            'help_with': {},
            'extra_attacks_remaining': 0,
        }
        # Journal-aware so every resource / status / initiative tweak made
        # during an action can be rewound (see natural20.undo). Rebind the
        # local: journalize returns a copy for plain dicts.
        state = undo.make_battle_state_journalized(state)
        self.entities[entity] = state
        # Ensure entity is registered for UID-based operations
        self.session.register_entity(entity)
        self.groups.setdefault(group, set()).add(entity)

        from natural20.spell.find_familiar_spell import FindFamiliarEffect
        for entry in getattr(entity, 'casted_effects', []) or []:
            effect = entry.get('effect') if isinstance(entry, dict) else None
            if not isinstance(effect, FindFamiliarEffect):
                continue
            familiar = effect.familiar
            if familiar is not None and not familiar.dead() and self.map_for(familiar) is not None:
                self.add(familiar, group, controller=controller, add_to_initiative=self.started)

        if add_to_initiative:
            if custom_initiative:
                state['initiative'] = custom_initiative(self, entity)
            else:
                state['initiative'] = entity.initiative(self)
            self.combat_order.append(entity)

            # get current entity in current turn
            current_entity = self.current_turn()
            undo.replace_contents(self.combat_order, sorted(
                self.combat_order,
                key=lambda a: self.entities[a]['initiative'], reverse=True))

            # retain current turn
            self.set_current_turn(current_entity)

        if position is None or self.maps is None:
            return

        if isinstance(position, (list, tuple)):
            self.maps[index].place(position, entity, token, self)
        else:
            self.maps[index].place_at_spawn_point(position, entity, token)

    # remove an entity from the battle and from the map
    def remove(self, entity, from_map=False):
        undo.save_attrs(self, 'current_turn_index')
        if entity in self.entities:
            del self.entities[entity]
        if entity in self.late_comers:
            self.late_comers.remove(entity)
        if entity in self.combat_order:
            removed_index = self.combat_order.index(entity)
            self.combat_order.remove(entity)
            if isinstance(self.current_turn_index, int):
                if removed_index < self.current_turn_index:
                    self.current_turn_index -= 1
                if self.current_turn_index >= len(self.combat_order):
                    self.current_turn_index = 0

        if from_map:
            self.map_for(entity).remove(entity, battle=self)

    # ------------------------------------------------------------------
    # Deterministic dice (turn reseed) — docs/UNDO_SYSTEM.md
    # ------------------------------------------------------------------

    def _turn_dice_seed(self):
        """Stable per-turn RNG seed: derived from the battle seed plus the
        round and turn sequence number (never from the hash randomization
        salt, so it reproduces across processes)."""
        import hashlib
        base = int(getattr(self, 'dice_seed', 0) or 0)
        key = f"n20-dice:{base}:{self.round}:{getattr(self, 'turn_seq', 0)}"
        return int.from_bytes(hashlib.sha256(key.encode('utf-8')).digest()[:8], 'little')

    def seed_turn_dice(self):
        """Reseed the game RNG at the start of every turn.

        A turn's whole RNG stream (attack rolls, saves, push shoves, flee
        decisions…) is then reproducible: rewinding to the turn start and
        replaying the same choices lands on identical dice. The battle seed
        comes from the campaign's ``dice_seed`` in ``game.yml`` (fixed
        campaign-wide determinism for tests/research) or a random base drawn
        once at battle start (reproducible within the battle)."""
        if getattr(self, 'dice_seed', None) is None:
            return None
        seed = self._turn_dice_seed()
        random.seed(seed)
        return seed

    def resync_turn_dice(self):
        """Re-seed after an undo/rewind so redoing the turn replays the
        same dice stream."""
        return self.seed_turn_dice()

    def start(self, combat_order=None, custom_initiative=None):
        """
        Starts the combat

        :param combat_order: the order of combat
        :param custom_initiative: a custom function to determine initiative
        """
        with undo.transaction(kind='battle_start', label='start_battle',
                              token=('battle', id(self)), battle=self,
                              force=True):
            undo.save_attrs(self, 'dice_seed', 'turn_seq', 'started',
                            'round', 'current_turn_index')
            if getattr(self, 'dice_seed', None) is None:
                # Only adopt a dice stream when the campaign opted in
                # (game.yml ``dice_seed:``); otherwise the global RNG keeps
                # its current stream (legacy behaviour).
                session_seed = getattr(self.session, 'dice_seed', None) \
                    if self.session is not None else None
                if session_seed is not None:
                    try:
                        self.dice_seed = int(session_seed)
                    except (TypeError, ValueError):
                        self.dice_seed = _os_urandom_seed()
            self._start_inner(combat_order, custom_initiative)
            from natural20.utils.mounted_combat import synchronize_controlled_mount
            for rider in list(self.entities):
                if rider.properties.get('mount_controlled'):
                    mount_entity = self.entity_by_uid(rider.properties.get('mount_uid'))
                    if mount_entity is not None:
                        synchronize_controlled_mount(rider, mount_entity, self, begin_turn=False)

    def _start_inner(self, combat_order=None, custom_initiative=None):
        self.started = True
        self.current_turn_index = 0
        try:
            from natural20.environment_zones import promote_environment_zones_to_battle
            promote_environment_zones_to_battle(self)
        except Exception:
            pass

        if combat_order:
            undo.replace_contents(self.combat_order, combat_order)
            return

        # roll for initiative
        if isinstance(custom_initiative, list):
            undo.replace_contents(self.combat_order, custom_initiative)
            return
        else:
            _combat_order = [[entity,v] for entity, v in self.entities.items() if not entity.dead()]
            for entity, v in _combat_order:
                if custom_initiative:
                    v['initiative'] = custom_initiative(self, entity)
                else:
                    v['initiative'] = entity.initiative(self)

            _order = sorted(
                (entity for entity, _ in _combat_order),
                key=lambda a: self.entities[a]['initiative'], reverse=True)
            undo.replace_contents(self.combat_order, _order)
        self.event_manager.received_event({"event": 'start_of_combat',
                                           "target" : self.current_turn,
                                           "combat_order" : [[e, self.entities[e]['initiative']] for e in self.combat_order],
                                           "players" : self.entities,
                                           "battle": self })

    def roll_for(self, entity, die_type, number_of_times, description, advantage=False, disadvantage=False, controller=None):
        return DieRoll.roll_for(die_type, number_of_times, advantage, disadvantage)

    def controller_for(self, entity):
        if entity not in self.entities:
            return None
        if 'controller' not in self.entities[entity]:
            return self.entities[entity.owner]['controller']
        base = self.entities[entity]['controller']
        overrides = self.entities[entity].get('_control_overrides') or []
        if not overrides or base in (None, 'manual'):
            return base
        # Lazily build (and cache) a stack wrapper so that callers see
        # one stable wrapper instance per (entity, override-set).
        cache = self.entities[entity].get('_wrapped_controller')
        cache_key = tuple(id(o) for o in overrides)
        if cache and cache[0] == cache_key:
            return cache[1]
        from natural20.controllers.control_override import (
            ControlOverride,
            ControlOverrideStack,
        )
        if len(overrides) == 1 and isinstance(overrides[0], ControlOverride):
            wrapped = overrides[0]
            wrapped.base = base
        else:
            wrapped = ControlOverrideStack(base, overrides)
        self.entities[entity]['_wrapped_controller'] = (cache_key, wrapped)
        return wrapped


    def set_controller_for(self, entity, controller):
        if entity not in self.entities:
            return False

        self.entities[entity]['controller'] = controller
        # Invalidate any cached override wrapper so the new base controller
        # takes effect on the next ``controller_for`` lookup.
        self.entities[entity].pop('_wrapped_controller', None)
        return True

    # ------------------------------------------------------------------
    # Loss-of-control: pluggable controller overrides
    # ------------------------------------------------------------------

    def push_control_override(self, entity, override):
        """Attach a :class:`ControlOverride` to ``entity``.

        Multiple overrides stack — see
        :class:`natural20.controllers.control_override.ControlOverrideStack`.
        Returns ``True`` if the override was added.
        """
        state = self.entity_state_for(entity)
        if state is None:
            return False
        stack = state.setdefault('_control_overrides', [])
        if override not in stack:
            stack.append(override)
            state.pop('_wrapped_controller', None)
            self.event_manager.received_event({
                'event': 'control_override_added',
                'source': override.source if hasattr(override, 'source') else None,
                'target': entity,
                'condition': getattr(override, 'condition_id', 'control_override'),
            })
        return True

    def pop_control_override(self, entity, override=None, condition_id=None):
        """Remove an override (by reference or by ``condition_id``).

        Returns the removed override, or ``None`` if nothing matched.
        """
        state = self.entity_state_for(entity)
        if state is None:
            return None
        stack = state.get('_control_overrides') or []
        removed = None
        for candidate in list(stack):
            if override is not None and candidate is not override:
                continue
            if condition_id is not None and getattr(candidate, 'condition_id', None) != condition_id:
                continue
            stack.remove(candidate)
            removed = candidate
            break
        if removed is not None:
            state.pop('_wrapped_controller', None)
            self.event_manager.received_event({
                'event': 'control_override_removed',
                'source': removed.source if hasattr(removed, 'source') else None,
                'target': entity,
                'condition': getattr(removed, 'condition_id', 'control_override'),
            })
        return removed

    def active_overrides_for(self, entity):
        """Return the (possibly empty) list of overrides on ``entity``."""
        state = self.entity_state_for(entity)
        if state is None:
            return []
        return list(state.get('_control_overrides') or [])

    def clear_control_overrides(self, entity):
        """Drop every override attached to ``entity``."""
        state = self.entity_state_for(entity)
        if state is None:
            return
        if state.get('_control_overrides'):
            state['_control_overrides'] = []
            state.pop('_wrapped_controller', None)

    def combat_ongoing(self):
        return True

    def current_turn(self) -> Entity:
        if len(self.combat_order) == 0:
            return None

        if self.current_turn_index >= len(self.combat_order):
            raise Exception(f'current_turn_index out of bounds {self.current_turn_index} >= {len(self.combat_order)}')
        return self.combat_order[self.current_turn_index]

    def set_current_turn(self, entity):
        if entity not in self.combat_order:
            raise Exception('entity not in combat order')

        undo.save_attrs(self, 'current_turn_index')
        self.current_turn_index = self.combat_order.index(entity)

    def reorder_initiative(self, entity_uids):
        """
        Reorder the combat initiative based on a list of entity UIDs.
        
        :param entity_uids: List of entity UIDs in the desired order
        """
        if not entity_uids:
            return False
        
        undo.save_attrs(self, 'current_turn_index')
        # Get current turn entity to preserve it
        current_entity = self.current_turn() if self.combat_order else None
        
        # Create a mapping of UIDs to entities
        uid_to_entity = {entity.entity_uid: entity for entity in self.combat_order}
        
        # Validate that all provided UIDs exist in combat order
        for uid in entity_uids:
            if uid not in uid_to_entity:
                raise ValueError(f"Entity UID {uid} not found in combat order")
        
        # Validate that all entities in combat order are represented
        if len(entity_uids) != len(self.combat_order):
            raise ValueError("Number of entities in new order doesn't match combat order")
        
        # Reorder the combat order
        new_combat_order = [uid_to_entity[uid] for uid in entity_uids]
        undo.replace_contents(self.combat_order, new_combat_order)
        
        # Restore the current turn index if there was a current entity
        if current_entity:
            try:
                self.current_turn_index = self.combat_order.index(current_entity)
            except ValueError:
                # If the current entity is no longer in the order, reset to 0
                self.current_turn_index = 0
        
        return True

    def check_combat(self):
        if not self.started and not self.battle_ends():
            self.start()

            # print(f"Combat starts with {self.combat_order[0].name}.")
            return True
        return False

    def entity_or_object_pos(self, entity):
        if not self.map_for(entity):
            return None
        return self.map_for(entity).entity_or_object_pos(entity)

    def start_turn(self):
        # Turn boundary: journaled as the rewind anchor for
        # ``rewind_to_turn_start`` (natural20.undo), and the point where the
        # turn's deterministic dice stream is (re)started.
        self.turn_seq = (getattr(self, 'turn_seq', 0) or 0) + 1
        token = ('turn', id(self), self.turn_seq)
        current = None
        try:
            current = self.current_turn()
        except Exception:
            pass
        with undo.transaction(kind='turn_boundary', label='start_turn',
                              actor=current, token=token, battle=self,
                              force=True):
            self.seed_turn_dice()
            return self._start_turn_inner()

    def _start_turn_inner(self):
        entity = self.current_turn()
        entity_pos = self.entity_or_object_pos(entity)

        # if self.animation_log_enabled:
        #     self.animation_log.append([entity.entity_uid, [entity_pos], None])

        if entity.unconscious() and not entity.stable():
            entity.death_saving_throw(self)
        # Per RAW the Ready action ends at the start of the readier's next
        # turn, regardless of whether the trigger fired.
        if self.readied_actions and entity is not None:
            self.clear_ready_action(entity)
        if entity.dead():
            # Died on this turn's death save: there is no turn to start.
            return
        from natural20.utils.taunt import expire_taunts_by
        expire_taunts_by(entity, self)
        from natural20.utils.until_next_turn import expire_until_next_turn
        expire_until_next_turn(entity, self)
        # Sap ("before the start of your next turn") and Slow ("until the
        # start of your next turn") expire at the start of the wielder's next
        # turn even when the wielder is down or incapacitated and therefore
        # never reaches Entity.reset_turn.
        try:
            from natural20.weapon_mastery import expire_mastery_start_of_turn
            expire_mastery_start_of_turn(entity, self)
        except Exception:
            pass
        # Dodge/Disengage also run "until the start of your next turn": they
        # must end even when that turn is skipped or the creature never
        # acts (unconscious, incapacitated, dead). Entity.reset_turn clears
        # them on a normal turn; do it here too so the flags never persist
        # past the start of the creature's next turn.
        start_state = self.entity_state_for(entity)
        if start_state is not None:
            for _status in ('dodge', 'disengage'):
                if _status in start_state.get('statuses', ()):
                    start_state['statuses'].remove(_status)
        self.trigger_event('start_of_turn', self, { "target" : entity })
        state = self.entity_state_for(entity)
        if state is not None:
            state['extra_attacks_remaining'] = 0
            # POV combat-log window: remember where the battle log stood when
            # this entity's previous turn began, so consumers (the JEV
            # planner state) can slice the entries witnessed "since last turn".
            prev = state.get('turn_log_len')
            state['last_turn_log_len'] = prev if isinstance(prev, int) else 0
            state['turn_log_len'] = len(self.battle_log)
        if hasattr(entity, '_coordinated_strike_uid'):
            entity._coordinated_strike_uid = None
        
        # check for the stench feature
        effects_list = [StenchEffect(self, entity)]
        for effect in effects_list:
            effect.start_of_turn(entity)

        from natural20.utils.monster_traits import apply_regeneration
        apply_regeneration(entity, self)

        from natural20.actions.npc_area_action import roll_recharges
        roll_recharges(entity, self)

        from natural20.utils.grappling import prune_invalid_grapples
        prune_invalid_grapples(entity, self)
        for grappler in list(getattr(entity, 'grapples', None) or []):
            prune_invalid_grapples(grappler, self)

        from natural20.utils.summons import process_pending_summons
        process_pending_summons(entity, self)

    def end_turn(self):
        # End-of-turn ticks (zone damage via the end_of_turn event, mastery
        # expiry, legendary windows) are journaled as part of the turn.
        token = ('turn', id(self), int(getattr(self, 'turn_seq', 0) or 0), 'end')
        with undo.transaction(kind='turn_boundary', label='end_turn',
                              token=token, battle=self):
            return self._end_turn_inner()

    def _end_turn_inner(self):
        current = self.current_turn()
        from natural20.utils.mounted_combat import controlled_mount
        mount_entity = controlled_mount(current, self)
        if mount_entity is not None:
            mount_entity.resolve_trigger('end_of_turn', {'battle': self})
            self.trigger_event('end_of_turn', self, {'target': mount_entity})
        try:
            from natural20.weapon_mastery import expire_mastery_end_of_turn
            expire_mastery_end_of_turn(current, self)
        except Exception:
            pass
        current.resolve_trigger('end_of_turn', {'battle': self})
        self.trigger_event('end_of_turn', self,  { "target" : current})
        self._end_of_turn_fired = (self.round, self.current_turn_index)

        # reset legendary actions
        self.eval_legendary_action()

    def eval_legendary_action(self):
        """Offer each legendary creature one legendary action at the end of
        another creature's turn (SRD: one option at a time).

        Controllers that need a human decision (``WebController``) call
        :meth:`queue_legendary_phase` instead of returning an action; the
        host then opens each window with :meth:`begin_legendary_phase`.
        """
        self.legendary_phase = None
        self.pending_legendary_phases = []
        for entity in list(self.combat_order):
            if entity == self.current_turn():
                continue

            if not entity.conscious() or entity.incapacitated():
                continue

            if entity.npc() and len(getattr(entity, 'legendary_actions', None) or []) > 0:
                controller = self.controller_for(entity)
                if controller:
                    action = controller.legendary_action_listener(self, self.session, entity, self.map_for(entity), { "target" : self.current_turn() })
                    if action:
                        self.execute_action(action)

    def queue_legendary_phase(self, entity):
        uid = getattr(entity, 'entity_uid', None)
        if uid and uid not in self.pending_legendary_phases and uid != self.legendary_phase:
            self.pending_legendary_phases.append(uid)

    def begin_legendary_phase(self):
        """Open the next queued legendary action window; returns the
        creature, or ``None`` when no creature can still act."""
        from natural20.utils.legendary_actions import has_legendary_choice
        self.legendary_phase = None
        while self.pending_legendary_phases:
            entity = self.entity_by_uid(self.pending_legendary_phases.pop(0))
            if entity is None or entity not in self.entities:
                continue
            if not entity.conscious() or entity.incapacitated():
                continue
            if not has_legendary_choice(entity, self):
                continue
            self.legendary_phase = entity.entity_uid
            return entity
        return None

    def end_legendary_phase(self):
        self.legendary_phase = None

    def legendary_phase_entity(self):
        if not self.legendary_phase:
            return None
        return self.entity_by_uid(self.legendary_phase)

    def in_legendary_phase(self, entity):
        return bool(self.legendary_phase) and getattr(entity, 'entity_uid', None) == self.legendary_phase

    def statistics(self):
        """JSON-safe battle statistics computed from ``battle_log``.

        See :mod:`natural20.utils.battle_statistics` for the schema: damage
        by source/target pair and type, hits/crits/misses, healing, saves,
        team aggregates and kill attribution.
        """
        from natural20.utils.battle_statistics import collect_statistics
        return collect_statistics(self)

    def battle_ends(self):
        """
        Returns true if the battle has ended
        """
        if getattr(self, 'script_end_battle', False):
            return True

        groups = set()

        for entity in self.combat_order:
            if entity.conscious():
                groups.add(self.entities[entity]['group'])

        # get all groups and make sure there are no opposing groups
        for group in groups:
            for group2 in groups:
                if group == group2:
                    continue
                if group2 in self.opposing_groups.get(group, []):
                    return False

        return True

    def winning_groups(self):
        """
        Returns the winning groups in the battle. If the battle is not over, returns an empty set.
        """
        if not self.battle_ends():
            return set()

        groups = set()
        for entity in self.combat_order:
            if entity.conscious():
                groups.add(self.entities[entity]['group'])
        return groups

    def _is_party_combatant(self, entity):
        party_groups = (getattr(self.session, 'game_properties', None) or {}).get('party_groups')
        if party_groups is not None:
            if isinstance(party_groups, str):
                party_groups = [party_groups]
            if self.entities[entity].get('group') not in party_groups:
                return False
        try:
            if not entity.npc():
                return True
        except Exception:
            return False
        try:
            from natural20.sidekick import is_in_party_sidekick
            return is_in_party_sidekick(self.session, entity)
        except Exception:
            return False

    def has_player_combatants(self):
        """Return True when at least one PC or in-party sidekick is in this battle."""
        for entity in self.combat_order:
            if self._is_party_combatant(entity):
                return True
        return False

    def player_groups(self):
        """Return the set of groups that contain PCs or in-party sidekicks."""
        groups = set()
        for entity in self.combat_order:
            if self._is_party_combatant(entity):
                groups.add(self.entities[entity]['group'])
        return groups

    def tpk(self):
        """
        Total Party Kill: the battle has ended, player characters took part,
        and no player-character group is among the winners. Returns ``False``
        if combat is still ongoing, no PCs were in the fight, or at least one
        PC group is still standing.
        """
        if not self.battle_ends():
            return False
        if not self.has_player_combatants():
            return False
        winners = self.winning_groups()
        pc_groups = self.player_groups()
        return not (pc_groups & winners)

    def compute_movement_inefficiency(self, entity):
        positions_entered = self.entities[entity]['positions_entered']
        if not positions_entered:
            return 0
        inefficiency = 0
        for _, count in positions_entered.items():
            if count > 1:
                inefficiency += 1
        return inefficiency

    def next_turn(self, max_rounds=None):
        token = ('turn', id(self), int(getattr(self, 'turn_seq', 0) or 0), 'advance')
        with undo.transaction(kind='turn_boundary', label='next_turn',
                              token=token, battle=self):
            return self._next_turn_inner(max_rounds)

    def _next_turn_inner(self, max_rounds=None):
        # ``end_turn`` already fired the end-of-turn event for this slot;
        # firing it again would tick persistent zones (Grease, Web) twice.
        if getattr(self, '_end_of_turn_fired', None) != (self.round, self.current_turn_index):
            self.trigger_event('end_of_turn', self, { "target" : self.current_turn()})
        self._end_of_turn_fired = None
        from natural20.utils.escape_plan import process_departures
        process_departures(self)
        if self.started and self.battle_ends():
            undo.save_attrs(self, 'started')
            self.session.event_manager.received_event({"source" : self, "event" : 'end_of_combat'})
            from natural20.utils.battle_statistics import emit_battle_statistics
            emit_battle_statistics(self)
            self.started = False
            # print('tpk')
            return 'tpk'

        return self._advance_turn_index(max_rounds)

    def skip_dead_turns(self, max_rounds=None):
        """Advance past dead combatants without start/end-of-turn processing.

        Dead creatures have no turn, so they neither open a legendary action
        window nor tick end-of-turn effects. Unconscious creatures still take
        their turn (death saving throws). Returns the new current combatant.

        ``max_rounds`` is forwarded to ``_advance_turn_index`` so the round cap
        is honored even when a run of dead combatants wraps the turn index
        (without it, battles with clustered dead combatants could run past
        ``max_rounds`` forever because only ``next_turn`` checked the cap).
        """
        for _ in range(len(self.combat_order)):
            current = self.current_turn()
            from natural20.utils.mounted_combat import controlled_rider
            if current is not None and controlled_rider(current, self) is not None:
                self._end_of_turn_fired = None
                self._advance_turn_index(max_rounds)
                continue
            if current is None or not current.dead():
                return current
            # The dead creature's next turn never starts, so tick its
            # until-the-start-of-my-next-turn markers here instead of
            # stranding them on the targets forever.
            try:
                from natural20.weapon_mastery import expire_mastery_start_of_turn
                expire_mastery_start_of_turn(current, self)
            except Exception:
                pass
            dead_state = self.entity_state_for(current)
            if dead_state is not None:
                for _status in ('dodge', 'disengage'):
                    if _status in dead_state.get('statuses', ()):
                        dead_state['statuses'].remove(_status)
            self._end_of_turn_fired = None
            self._advance_turn_index(max_rounds)
        return self.current_turn()

    def _advance_turn_index(self, max_rounds=None):
        # Turn advance is a journaled boundary: round ticks (hazard damage,
        # top-of-round triggers, clock) become rewound when a DM rolls a
        # battle back across the boundary. Its token is distinct from the
        # start-turn anchor so undo-last steps over exactly one boundary.
        token = ('turn', id(self), int(getattr(self, 'turn_seq', 0) or 0), 'advance')
        with undo.transaction(kind='turn_boundary', label='advance_turn',
                              token=token, battle=self):
            return self._advance_turn_index_inner(max_rounds)

    def _advance_turn_index_inner(self, max_rounds=None):
        undo.save_attrs(self, 'round', 'current_turn_index')
        self.current_turn_index += 1
        if self.current_turn_index >= len(self.combat_order):
            self.current_turn_index = 0
            self.round += 1
            self.session.increment_game_time()
            self.session.event_manager.received_event({ "source" : self,
                                          "event" : 'top_of_the_round',
                                          "round" : self.round,
                                          "target" : self.current_turn()})
            self._fire_top_of_round()

            if max_rounds is not None and self.round > max_rounds:
                return True
        return False

    def _fire_top_of_round(self):
        """Top-of-the-round hooks: zone round ticks (battle-script hazards,
        per-round environmental effects), then battlefield handlers and map
        ``triggers: top_of_round:`` entries."""
        if self.active_zones:
            for zone in list(self.active_zones):
                if zone.expired():
                    zone.dismiss()
                    continue
                hook = getattr(zone, 'on_round_start', None)
                if hook is None:
                    continue
                try:
                    hook(self)
                except Exception as exc:  # pragma: no cover - defensive
                    self.event_manager.received_event({
                        'source': zone, 'event': 'zone_error',
                        'phase': 'top_of_round', 'error': str(exc),
                    })
        current = None
        try:
            current = self.current_turn()
        except Exception:
            pass
        if current is not None:
            try:
                self.trigger_event('top_of_round', current, {'round': self.round})
            except Exception as exc:  # pragma: no cover - defensive
                self.session.event_manager.received_event({
                    'source': self, 'event': 'zone_error',
                    'phase': 'top_of_round', 'error': str(exc),
                })

    def while_active(self, max_rounds=None, callback=lambda x: x):
        while True:
            self.skip_dead_turns(max_rounds)
            if max_rounds is not None and self.round > max_rounds:
                # The round cap can be reached while skipping dead combatants
                # (skip_dead_turns wraps the index without going through
                # next_turn), so check it here as well.
                return True
            self.start_turn()
            if self.controller_for(self.current_turn()):
                self.controller_for(self.current_turn()).begin_turn(self.current_turn())
            current = self.current_turn()
            if current.conscious() and not current.incapacitated():
                current.reset_turn(self)
                if current.dead():
                    # Start-of-turn effects killed the creature: it never reaches
                    # the action phase and takes no end-of-turn processing.
                    self._end_of_turn_fired = (self.round, self.current_turn_index)
                    result = self.next_turn(max_rounds)
                    if result == 'tpk':
                        return 'tpk'
                    if result:
                        return result
                    continue
                if callback(current):
                    continue
            elif current.incapacitated() and not current.dead():
                # Stunned, paralyzed, sleep, petrified, or generic
                # ``incapacitated``: the entity uses up its turn slot. SRD
                # 5.2.1 Incapacitated: "You can't take any action, Bonus
                # Action, or Reaction" — but only Paralyzed / Petrified /
                # Unconscious / Restrained set "Speed 0" (issue #34 Q5), so
                # refresh the turn resources (reset_turn grants the movement
                # budget from the creature's Speed) and then zero the action
                # budgets the condition removes. Emit a hook so observers
                # (UI, logs, AI) can react. The callback still plays the turn
                # (mirroring the webapp's ai_loop call here): a 2024 stunned
                # creature keeps its Speed and walks, while the zero-speed
                # conditions come out of MoveAction with a 0 budget.
                # The Reaction is not zeroed: Entity.has_reaction refuses it
                # while the creature is Incapacitated (p. 184), and a
                # Reaction is spent only when taken (p. 10). A creature that
                # recovers before its next turn (a save at the end of this
                # turn, healing from 0 HP) can react again.
                current.reset_turn(self)
                _incap_state = self.entity_state_for(current)
                if _incap_state is not None:
                    _incap_state['action'] = 0
                    _incap_state['bonus_action'] = 0
                self.event_manager.received_event({
                    'event': 'turn_skipped',
                    'target': current,
                    'reason': 'incapacitated',
                    'statuses': list(current.statuses),
                })
                if callback(current):
                    continue

            current.resolve_trigger('end_of_turn', {'battle': self})
            self.eval_legendary_action()
            # print("Next turn")
            result = self.next_turn(max_rounds)
            # print(f"Result: {result}")
            if result == 'tpk':
                return 'tpk'
            if result:
                return result

    def entity_by_uid(self, entity_uid):
        # Prefer the session-level registry for O(1) lookup
        ent = self.session.entity_registry.get(entity_uid)
        if ent is not None:
            return ent
        # Fallback to checking maps for legacy states
        for map in self.maps:
            entity = map.entity_by_uid(entity_uid)
            if entity:
                return entity
        return None
    
    def register_map(self, map):
        if map not in self.maps:
            self.maps.append(map)

    def _ensure_stack_maps(self):
        if not self.maps or not self.session:
            return
        extra = []
        for m in list(self.maps):
            stack = getattr(m, 'map_stack', None)
            if not stack:
                continue
            for name in stack.maps_in_stack():
                sm = self.session.maps.get(name)
                if sm and sm not in self.maps:
                    extra.append(sm)
        for sm in extra:
            self.register_map(sm)

    def unregister_map(self, map):
        if map in self.maps:
            for entity in map.entities.keys():
                self.remove(entity, from_map=False)
            self.maps.remove(map)

    def entity_state_for(self, entity):
        entity_state = self.entities.get(entity, None)
        if entity_state is None:
            if entity is None or not hasattr(entity, 'entity_uid'):
                return None
            _entity = self.entity_by_uid(entity.entity_uid)
            return self.entities.get(_entity, None)
        return entity_state

    def has_controller_for(self, entity):
        if entity not in self.entities:
            raise Exception('unknown entity in battle')

        return self.entities[entity]['controller'] != 'manual'

    def move_for(self, entity):
        """
        Returns the move for the entity, calls AI or manual user control
        associated to the entity
        """
        if entity not in self.entities:
            raise Exception('unknown entity in battle')
        if not self.entities[entity]['controller']:
            raise Exception(f"no controller for entity {entity}")

        controller = self.controller_for(entity)
        return controller.move_for(entity, self)

    def do_distract(self, source, target):
        self.entities[target]['help_with'][source] = 'distract'

    # dismiss all distractions for a source
    def dismiss_distract(self, source):
        for _, entity_state in self.entities.items():
            if source in entity_state.get('help_with', {}):
                entity_state['help_with'].pop(source)

    def help_with(self, entity):
        if entity in self.entities:
            return self.entities[entity].get('help_with', {})
        return {}

    def dismiss_help_for(self, entity, attacker=None):
        if entity not in self.entities:
            return
        if attacker is None:
            self.entities[entity]['help_with'] = {}
            return
        help_map = self.entities[entity].get('help_with')
        if not help_map:
            return
        # SRD 5.2.1 pp. 182-183: Help (Assist an Attack Roll) grants Advantage to the
        # first qualifying ally attack roll and is consumed once; the helper's own
        # attack does NOT qualify and preserves the mark for an ally.
        for helper, help_type in list(help_map.items()):
            if help_type == 'distract' and helper is not attacker and helper.conscious() and self.allies(attacker, helper):
                help_map.pop(helper, None)
                break

    # Returns opponents of entity
    # @param entity [Natural20::Entity] target entity
    # @return [List<Natural20::Entity>]
    def opponents_of(self, entity):
        return [k for k in (list(self.entities.keys()) + self.late_comers) if not k.dead() and self.opposing(k, entity)]

    def allies_of(self, entity):
        return [k for k in (list(self.entities.keys()) + self.late_comers) if not k.dead() and self.allies(k, entity)]

    def enemy_in_melee_range(self, source, exclude=None, source_pos=None):
        map_for_source = self.map_for(source)
        objects_around_me = map_for_source.look(source)
        exclude = exclude or []
        for object in objects_around_me:
            if object in exclude:
                continue

            state = self.entity_state_for(object)
            if not state:
                continue
            if not object.conscious():
                continue

            melee_distance = object.melee_distance() if hasattr(object, 'melee_distance') else None
            if melee_distance is None or melee_distance <= 0 or map_for_source.feet_per_grid <= 0:
                continue

            if self.opposing(source, object) and (map_for_source.distance(source, object, entity_1_pos=source_pos) <= (melee_distance / map_for_source.feet_per_grid)):
                return True

        return False

    def action(self, action):
        opts = {
            'battle': self
        }
        # check if action is a generator due to a yield
        if hasattr(action, 'send'):
            return action
        from natural20.utils.mounted_combat import controlled_rider
        rider = controlled_rider(getattr(action, 'source', None), self) if getattr(action, 'source', None) is not None else None
        if rider is not None and not getattr(action, 'as_reaction', False):
            from natural20.actions.dash import DashAction
            from natural20.actions.disengage_action import DisengageAction
            from natural20.actions.dodge_action import DodgeAction
            from natural20.actions.move_action import MoveAction
            if self.current_turn() is not rider or type(action) not in (MoveAction, DashAction, DisengageAction, DodgeAction):
                raise ValueError('A controlled mount can only move, Dash, Disengage, or Dodge on its rider\'s turn')
            if not action.can(action.source, self):
                raise ValueError('Controlled mount cannot use that action now')
        token = ('action', str(getattr(action, 'uid', None) or id(action)))
        with undo.transaction(kind='action', label=str(action), token=token,
                              actor=getattr(action, 'source', None),
                              battle=self):
            return action.resolve(self.session, self.map_for(action.source), opts)
    
    def resolve_action(self, source, action_type, opts=None):
        if opts is None:
            opts = {}
        action = next((act for act in source.available_actions(self.session, self) if act.action_type == action_type), None)
        opts['battle'] = self
        return action.resolve(self.session, self.map_for(action.source), opts) if action else None

    def settle_airborne_combatants(self, source=None):
        """Drop any flying combatant that can no longer stay aloft.

        PHB flying movement: a flying creature knocked prone, reduced to speed
        0 or otherwise deprived of the ability to move falls, unless it hovers
        or is held aloft by magic. Conditions are usually applied on someone
        else's turn, so this runs after every committed action as well as at
        the top of each turn (``Entity.check_airborne``).
        """
        try:
            entities = list(self.entities)
        except Exception:
            return
        for entity in entities:
            try:
                if getattr(entity, 'flying', False) and entity.is_airborne():
                    entity.check_airborne(battle=self, source=source)
            except Exception:
                continue

    def commit(self, action):
        if action is None:
            print('action is None')
            return

        # if action is a generator, just return it
        if hasattr(action, 'send'):
            return action

        if action.committed:
            return

        token = ('action', str(getattr(action, 'uid', None) or id(action)))
        with undo.transaction(kind='action', label=str(action), token=token,
                              actor=getattr(action, 'source', None),
                              battle=self):
            return self._commit_inner(action)

    def _commit_inner(self, action):
        if action.committed:
            return

        action.committed = True
        # check_action_serialization(action)
        from natural20.utils.fear import snapshot_turn_resources, enforce_action_limit
        fear_snapshot = snapshot_turn_resources(self, getattr(action, 'source', None))
        other_results = []
        index = 0
        # Use cached subclass list to avoid repeated runtime introspection.
        from natural20.action import get_action_subclasses
        _action_subclasses = get_action_subclasses()
        while index < len(action.result):
            item = action.result[index]
            for klass in _action_subclasses:
                other_results = klass.apply(self, item, self.session)
                if isinstance(other_results, list):
                    for result in other_results:
                        if isinstance(result, dict) and result not in action.result:
                            action.result.append(result)
            if self.animation_log_enabled:
                if item.get('perception_targets'):
                    perception_targets = item['perception_targets']
                    self.animation_log.append({"type": "perception", "targets": [p.entity_uid for p in perception_targets]})
                if item["type"] == "message":
                    self.animation_log.append({"type": "message_toaster", "source": item["source"].entity_uid, "message": item["message"], "position": item["position"]})
                elif item["type"] == "contextual_sound":
                    source = item.get("source")
                    source_uid = getattr(source, "entity_uid", None) if source is not None else None
                    self.animation_log.append({
                        "type": "contextual_sound",
                        "source": source_uid,
                        "message": item.get("message"),
                        "position": item.get("position"),
                        "duration_ms": item.get("duration_ms"),
                        "label": item.get("label"),
                        "sound_id": item.get("sound_id"),
                    })
                elif item["type"] == "message_spell":
                    source = item.get("source")
                    target = item.get("target")
                    self.animation_log.append({
                        "type": "message_spell_link",
                        "source": getattr(source, "entity_uid", None) if source is not None else None,
                        "target_uid": getattr(target, "entity_uid", None) if target is not None else None,
                        "target_name": getattr(target, "name", None) if target is not None else None,
                        "caster_name": getattr(source, "name", None) if source is not None else None,
                        "link_id": item.get("link_id"),
                        "message": (
                            f"Message spell link — magical whisper only. Whisper to "
                            f"{getattr(target, 'name', 'the target')} in Local Chat "
                            "(not normal speech)."
                        ),
                    })
            index += 1
        for entity in self.entities:
            if (getattr(entity, '_wild_shape_state', None) or {}).get('keep_hp_and_type'):
                entity.incapacitated(battle=self)
        # Grouped-hit concentration saves deferred by Entity.take_damage:
        # one attack whose damage landed as several items (hit + riders)
        # gets ONE pooled Constitution save now that the whole hit is in
        # (issue #6 item 57).
        pending = getattr(self, '_pending_concentration_checks', None)
        if pending:
            self._pending_concentration_checks = []
            for hit_state, entity in pending:
                pooled = int(hit_state.get('concentration_damage', 0) or 0)
                if (pooled > 0 and entity.hp() > 0 and entity.concentration
                        and not entity.class_feature('focused_casting')):
                    entity._concentration_damage_check(pooled, self, self.session)
        enforce_action_limit(self, getattr(action, 'source', None), fear_snapshot)
        if action.action_type == 'move':
            self.trigger_event('movement', action.source, { 'move_path': action.move_path})
            if self.animation_log_enabled:
                # if len(self.animation_log) == 0:
                #     self.animation_log.append([action.source.entity_uid, [self.entity_or_object_pos(action.source)], None])
                self.animation_log.append([action.source.entity_uid, action.move_path, action_animator(action, self)])
        elif action.action_type == 'attack':
            if self.animation_log_enabled:
                self.animation_log.append(action_animator(action, self))
            from natural20.utils.unseen_targets import note_noise
            note_noise(self, action.source)
            # Fire the ``attacked`` event so any readied actions whose trigger
            # depends on the readier being attacked can react. Note this fires
            # after the attack resolves; the readied action is then executed
            # synchronously inside the trigger dispatch loop.
            try:
                target = getattr(action, 'target', None)
                # Some attacks have multi-target lists; emit one event per
                # target so triggers tied to a specific readier still fire.
                if isinstance(target, (list, tuple)):
                    targets = list(target)
                else:
                    targets = [target]
                for t in targets:
                    if t is None:
                        continue
                    self.trigger_event('attacked', action.source, {
                        'target': t,
                        'attack_name': getattr(action, 'using', None) or getattr(action, 'spell_class', None),
                        'as_reaction': bool(getattr(action, 'as_reaction', False)),
                    })
                    # Also fan out as ``ally_attacks`` so a readier with a
                    # "when my ally hits Y, I also attack Y" trigger fires.
                    # The readier-side filter (subject_filter='allies' + the
                    # owner-not-source guard in evaluate_trigger) keeps this
                    # from firing the attacker's own readied actions.
                    self.trigger_event('ally_attacks', action.source, {
                        'target': t,
                        'attack_name': getattr(action, 'using', None) or getattr(action, 'spell_class', None),
                        'as_reaction': bool(getattr(action, 'as_reaction', False)),
                    })
            except Exception:
                pass
        elif action.action_type == 'interact':
            self.trigger_event('interact', action)
        else:
            if self.animation_log_enabled:
                animation_payload = action_animator(action, self)
                self.animation_log.append(animation_payload)
            # Spells that target a creature also count as an "attack" for
            # readied-trigger purposes (e.g. holding a spell to fire when the
            # enemy casts at you).
            if action.action_type == 'spell':
                from natural20.actions.spell_action import spell_action_provokes_hostility
                from natural20.utils.unseen_targets import note_noise
                note_noise(self, action.source)
                if spell_action_provokes_hostility(action):
                    try:
                        target = getattr(action, 'target', None)
                        if isinstance(target, (list, tuple)):
                            targets = list(target)
                        else:
                            targets = [target]
                        for t in targets:
                            if t is None or not hasattr(t, 'entity_uid'):
                                continue
                            self.trigger_event('attacked', action.source, {
                                'target': t,
                                'attack_name': getattr(action, 'spell_class', None),
                                'as_reaction': bool(getattr(action, 'as_reaction', False)),
                            })
                            self.trigger_event('ally_attacks', action.source, {
                                'target': t,
                                'attack_name': getattr(action, 'spell_class', None),
                                'as_reaction': bool(getattr(action, 'as_reaction', False)),
                            })
                    except Exception:
                        pass

        # PHB flying movement: an action that leaves a flyer prone, asleep,
        # stunned, paralyzed or without a flying speed drops it out of the air
        # as part of the same action (docs/ELEVATION.md, "Falling").
        self.settle_airborne_combatants(getattr(action, 'source', None))

        self.battle_log.append(action)
        from natural20.utils.mounted_combat import process_mount_fall_reactions
        process_mount_fall_reactions(self)
        return None

    def get_animation_logs(self):
        return self.animation_log

    def clear_animation_logs(self):
        self.animation_log.clear()
        entity = self.current_turn()
        entity_pos = self.entity_or_object_pos(entity)
        # self.animation_log.append([entity.entity_uid, [entity_pos], None])

    def group_for(self, entity):
        return self.entity_group_for(entity)

    def entity_group_for(self, entity):
        if entity not in self.entities:
            if entity is None or not hasattr(entity, 'entity_uid'):
                return 'none'
            _entity = self.entity_by_uid(entity.entity_uid)
            if _entity:
                if _entity not in self.entities:
                    return 'none'
                return self.entities[_entity]['group']
            return 'none'

        return self.entities[entity]['group']

    def ongoing(self):
      return self.started

    def first_hand_weapon(self, entity):
        return self.entity_state_for(entity)['two_weapon']

    def two_weapon_attack(self, entity):
        return bool(self.entity_state_for(entity)['two_weapon'])
    
    def active_perception_for(self, entity):
        if entity not in self.entities:
            return 0

        return self.entities[entity].get('active_perception', 0)
    
    # Consumes an action resource
    # @param entity [Natural20::Entity]
    # @param resource [str]
    def consume(self, entity, resource, qty=1):
        valid_resources = ['action', 'reaction', 'bonus_action', 'movement', 'free_object_interaction', 'legendary_actions', 'reaction_spell']
        if resource not in valid_resources:
            raise Exception('invalid resource')

        if self.entity_state_for(entity):
            entity_state = self.entity_state_for(entity)
            entity_state[resource] = max(0, entity_state[resource] - qty)

    def can_cast_reaction_spell(self, entity):
        """Is a reaction spell (Counterspell, Shield, Defensive Cast, ...) still
        available this turn for ``entity``? Both editions allow at most one
        (``ruleset.reaction_spell_per_turn``)."""
        state = self.entity_state_for(entity)
        if state is None:
            return False
        return state.get('reaction_spell', 1) > 0

    def consume_reaction_spell(self, entity):
        """Spend one reaction-spell slot for ``entity`` (no-op outside battle)."""
        state = self.entity_state_for(entity)
        if state is not None:
            state['reaction_spell'] = max(0, state.get('reaction_spell', 1) - 1)

    def opposing(self, entity1, entity2):
        source_state1 = self.entity_state_for(entity1)
        source_state2 = self.entity_state_for(entity2)
        if source_state1 is None or source_state2 is None:
            return False

        source_group1 = source_state1['group']
        source_group2 = source_state2['group']

        if source_group1 == source_group2:
            return False

        return source_group2 in self.opposing_groups.get(source_group1, [])
    
    def allies(self, entity1, entity2):
        source_state1 = self.entity_state_for(entity1)
        source_state2 = self.entity_state_for(entity2)
        if source_state1 is None or source_state2 is None:
            return False

        source_group1 = source_state1['group']
        source_group2 = source_state2['group']

        return source_group1 == source_group2

    def _install_goes_down_bridge(self):
        """Register a listener that maps event_manager 'unconscious'/'died'
        events into a battle-level 'goes_down' trigger.

        Idempotent and defensive: if EventManager lacks
        ``register_event_listener`` (older session/test stubs) the bridge is
        silently skipped -- readied ``goes_down`` actions then simply will
        not auto-fire, but no other behaviour is affected.
        """
        if self._goes_down_listener_installed:
            return
        em = getattr(self, 'event_manager', None)
        if em is None or not hasattr(em, 'register_event_listener'):
            return
        battle_ref = self

        def _on_goes_down(event):
            try:
                if not getattr(battle_ref, 'started', False):
                    return
                if not getattr(battle_ref, 'readied_actions', None):
                    return
                ent = event.get('source') if isinstance(event, dict) else None
                if ent is None:
                    return
                battle_ref.trigger_event('goes_down', ent, {'target': ent})
            except Exception:
                # Never let a downstream readied-action error propagate out
                # of an event_manager broadcast loop.
                pass

        try:
            em.register_event_listener(['unconscious', 'died'], _on_goes_down)
            self._goes_down_listener_installed = True
        except Exception:
            pass

    def _install_object_interaction_bridge(self):
        """Bridge event_manager 'object_interaction' events (door opens,
        chest unlocks, etc.) into the battle-level trigger pipeline so a
        readied action like "shoot whoever opens that door" can fire.

        Idempotent and defensive (see ``_install_goes_down_bridge``).
        """
        if self._object_interaction_listener_installed:
            return
        em = getattr(self, 'event_manager', None)
        if em is None or not hasattr(em, 'register_event_listener'):
            return
        battle_ref = self

        def _on_object_interaction(event):
            try:
                if not getattr(battle_ref, 'started', False):
                    return
                if not getattr(battle_ref, 'readied_actions', None):
                    return
                if not isinstance(event, dict):
                    return
                actor = event.get('source')
                obj = event.get('target')
                if actor is None and obj is None:
                    return
                battle_ref.trigger_event(
                    'object_interaction',
                    actor if actor is not None else obj,
                    {
                        'target': obj,
                        'sub_type': event.get('sub_type'),
                        'result': event.get('result'),
                    },
                )
            except Exception:
                pass

        try:
            em.register_event_listener(['object_interaction'], _on_object_interaction)
            self._object_interaction_listener_installed = True
        except Exception:
            pass

    def _install_concentration_break_bridge(self):
        """Expire any readied spell whose held-spell concentration just
        ended (e.g. a damage-induced CON save failed).

        Per RAW: *holding onto the spell's magic requires concentration. If
        your concentration is broken, the spell dissipates without taking
        effect.* The slot is **not** refunded -- the spell was already cast
        at ready time. We only mark the readied state expired so it cannot
        fire later, and emit ``ready_action_dissipated`` for the log.
        """
        if getattr(self, '_concentration_break_listener_installed', False):
            return
        em = getattr(self, 'event_manager', None)
        if em is None or not hasattr(em, 'register_event_listener'):
            return
        battle_ref = self

        def _on_concentration_end(event):
            try:
                if not isinstance(event, dict):
                    return
                effect = event.get('effect')
                if effect is None or not getattr(effect, 'is_held_spell', False):
                    return
                owner = event.get('source')
                if owner is None:
                    return
                state = battle_ref.ready_action_for(owner)
                if state is None or state.expired:
                    return
                spec = state.action_spec or {}
                if (spec.get('kind') or '').lower() != 'spell':
                    return
                if spec.get('spell') != getattr(effect, 'spell_slug', None):
                    return
                state.expired = True
                try:
                    setattr(state, 'last_fizzle_reason',
                            'concentration broken; the held spell dissipated')
                except Exception:
                    pass
                battle_ref.clear_ready_action(owner)
                try:
                    em.received_event({
                        'source': owner,
                        'event': 'ready_action_dissipated',
                        'description': state.description,
                        'spell': spec.get('spell'),
                        'reason': 'concentration broken',
                    })
                except Exception:
                    pass
            except Exception:
                pass

        try:
            em.register_event_listener(['concentration_end'], _on_concentration_end)
            self._concentration_break_listener_installed = True
        except Exception:
            pass

    def trigger_event(self, event, source, opt=None):
        if opt is None:
            opt = {}
        if event in self.battle_field_events:
            for object, handler in self.battle_field_events[event].items():
                object.__getattribute__(handler)(self, source, {**opt, 'ui_controller': self.controller_for(source)})
        if self.maps and self.map_for(source):
            self.map_for(source).activate_map_triggers(event, source, {**opt, 'ui_controller': self.controller_for(source)})

        # Persistent AoE zones: tick on per-turn boundaries; movement
        # steps are dispatched via ``trigger_movement_step`` instead.
        if event in ('start_of_turn', 'end_of_turn') and self.active_zones:
            target = opt.get('target') if isinstance(opt, dict) else None
            for zone in list(self.active_zones):
                if zone.expired():
                    zone.dismiss()
                    continue
                if target is None:
                    continue
                pos = self.entity_or_object_pos(target)
                if pos is None or not zone.contains(tuple(pos)):
                    continue
                try:
                    if event == 'start_of_turn':
                        zone.on_turn_start(target)
                    else:
                        zone.on_turn_end(target)
                except Exception as exc:  # pragma: no cover - defensive
                    self.event_manager.received_event({
                        'source': zone, 'event': 'zone_error',
                        'phase': event, 'error': str(exc),
                    })

        # Readied actions: walk every readied entity and dispatch matching
        # triggers. We snapshot the dict so resolvers may mutate it.
        if self.readied_actions:
            self._dispatch_readied_actions(event, source, opt)

    # ------------------------------------------------------------------
    # Ready / Hold action support
    # ------------------------------------------------------------------
    def register_ready_action(self, entity, state):
        """Store ``state`` (a ``ReadyActionState``) for ``entity``."""
        if entity is None or state is None:
            return
        uid = str(getattr(entity, 'entity_uid', '') or '')
        if not uid:
            return
        self.readied_actions[uid] = state

    def clear_ready_action(self, entity):
        if entity is None:
            return
        uid = str(getattr(entity, 'entity_uid', '') or '')
        self.readied_actions.pop(uid, None)
        # SRD 5.2.1 p. 187: if a readied spell expires/clears without firing, drop its
        # HeldSpellEffect concentration cleanly so it never lingers on the caster.
        conc = getattr(entity, 'concentration', None)
        if conc is not None and getattr(conc, 'is_held_spell', False):
            try:
                entity.drop_concentration()
            except Exception:
                pass

    def ready_action_for(self, entity):
        if entity is None:
            return None
        uid = str(getattr(entity, 'entity_uid', '') or '')
        return self.readied_actions.get(uid)

    def set_ready_action_resolver(self, resolver):
        """Register an LLM-backed resolver. ``resolver(state, event_name,
        event_payload, battle, owner) -> Action | None`` -- returning ``None``
        means do nothing (the trigger fizzled). The state is left in place
        unless the resolver also calls ``clear_ready_action``."""
        self._ready_action_resolver = resolver

    def _dispatch_readied_actions(self, event, source, opt):
        from natural20.ready_action import (
            evaluate_trigger,
            default_resolver,
        )
        # Build a minimal payload describing who triggered this event.
        payload = {'source': source}
        if isinstance(opt, dict):
            for key in ('target', 'move_path', 'message', 'targets',
                        'volume', 'sub_type', 'result'):
                if key in opt and key not in payload:
                    payload[key] = opt[key]
        # ``becomes_visible`` is synthesised: when ``source`` finishes a move,
        # we ask each readier whether ``source`` was hidden at the start of
        # the path and is now visible. If so, we re-dispatch as
        # ``becomes_visible`` for that readier in addition to the normal
        # ``movement`` event.
        synth_visibility_uids = set()
        if event == 'movement' and source is not None and isinstance(opt, dict):
            move_path = opt.get('move_path') or []
            start_pos = move_path[0] if move_path else None
            if start_pos is not None:
                for uid, state in list(self.readied_actions.items()):
                    if state is None or state.expired:
                        continue
                    if (state.trigger or {}).get('event') != 'becomes_visible':
                        continue
                    owner = self.session.entity_registry.get(uid)
                    if owner is None or owner is source:
                        continue
                    try:
                        map_obj = self.map_for(owner) or self.map_for(source)
                    except Exception:
                        map_obj = None
                    if map_obj is None:
                        continue
                    try:
                        was_visible = map_obj.can_see(owner, source, entity_2_pos=start_pos)
                        is_visible = map_obj.can_see(owner, source)
                    except Exception:
                        was_visible = is_visible = False
                    if (not was_visible) and is_visible:
                        synth_visibility_uids.add(uid)
        # Order multiple readied reactors strictly by battle.entities registration order.
        ordered_uids = [
            str(getattr(e, 'entity_uid', '') or '')
            for e in self.entities.keys()
            if str(getattr(e, 'entity_uid', '') or '') in self.readied_actions
        ]
        for uid in list(self.readied_actions.keys()):
            if uid not in ordered_uids:
                ordered_uids.append(uid)

        from natural20.generic_controller import GenericController
        for uid in ordered_uids:
            state = self.readied_actions.get(uid)
            if state is None or state.expired:
                continue
            owner = self.session.entity_registry.get(uid)
            if owner is None:
                continue
            # Avoid dispatching on the readier's own actions.
            if source is owner:
                continue
            if not owner.conscious() or owner.incapacitated() or not owner.has_reaction(self):
                continue
            # Use the synthesised event name when this readier is waiting on a
            # visibility transition triggered by the current movement.
            effective_event = 'becomes_visible' if uid in synth_visibility_uids else event
            if not evaluate_trigger(state, effective_event, payload, self, owner):
                continue
            # Re-verify held-spell concentration is still intact before offering/firing.
            if (state.action_spec or {}).get('kind') == 'spell':
                conc = getattr(owner, 'concentration', None)
                if conc is None or not getattr(conc, 'is_held_spell', False):
                    state.expired = True
                    self.clear_ready_action(owner)
                    continue
            resolver = self._ready_action_resolver or default_resolver
            try:
                action = resolver(state, effective_event, payload, self, owner)
            except Exception as exc:  # pragma: no cover - defensive
                self.event_manager.received_event({
                    'source': owner, 'event': 'ready_action_error',
                    'error': str(exc), 'description': state.description,
                })
                action = None
            if action is None:
                state.fire_count += 1
                state.expired = True
                self.clear_ready_action(owner)
                self.event_manager.received_event({
                    'source': owner, 'event': 'ready_action_fizzled',
                    'description': state.description, 'trigger_event': effective_event,
                    'reason': getattr(state, 'last_fizzle_reason', None),
                })
                continue

            # Route Ready trigger release through select_reaction for interactive/human controllers
            # so the player can release or ignore the trigger (SRD 5.2.1 pp. 186-187).
            controller = self.controller_for(owner) if owner in self.entities else None
            if controller is not None and hasattr(controller, 'select_reaction') and (
                not isinstance(controller, GenericController)
                or getattr(controller, 'prompt_ready_trigger', False)
            ):
                trigger_event_dict = {
                    'type': 'ready_trigger',
                    'source': owner,
                    'trigger_source': source,
                    'trigger_event': effective_event,
                    'description': state.description,
                    'action_spec': dict(state.action_spec or {}),
                }
                choice = controller.select_reaction(
                    owner, self, self.map_for(owner), [action], trigger_event_dict
                )
                if hasattr(choice, 'send'):
                    from natural20.exceptions import AsyncReactionHandler
                    handler = AsyncReactionHandler(owner, choice, action, 'ready_trigger')
                    # Trigger context for the VTT prompt (reactions/
                    # ready_trigger.html): mirrors handler.step_window in
                    # reaction_steps.offer_step_window. The template reads
                    # the description, the triggering event and the action
                    # spec (kind == 'move' offers a destination picker).
                    handler.trigger_event = trigger_event_dict
                    raise handler
                if choice is None:
                    # Player ignored this trigger occurrence: spend no reaction, keep Ready active.
                    continue
                action = choice

            state.fire_count += 1
            state.expired = True
            self.clear_ready_action(owner)
            try:
                self.event_manager.received_event({
                    'source': owner, 'event': 'ready_action_fired',
                    'description': state.description,
                    'action_spec': dict(state.action_spec or {}),
                    'trigger_event': effective_event,
                })
                self.action(action)
                self.commit(action)
            except Exception as exc:  # pragma: no cover - defensive
                self.event_manager.received_event({
                    'source': owner, 'event': 'ready_action_error',
                    'error': str(exc), 'description': state.description,
                })

    def register_zone(self, zone, *, notify: bool = True):
        """Register a ``PersistentAoEZone`` so the battle ticks it.

        ``notify`` emits a ``zone_changed`` event through the shared session
        EventManager when the zone's tiles newly appear on a live map (UI
        seam for map refreshes). Pass ``notify=False`` when the tiles were
        already rendered -- promotion at battle start, or a save/load
        re-registration, where the whole map re-renders anyway.

        Returns ``zone`` so spells can chain ``self.battle.register_zone(...)``.
        """
        if zone is None:
            return None
        if zone not in self.active_zones:
            self.active_zones.append(zone)
            if notify:
                self._notify_zone_changed('created', zone)
        return zone

    def _notify_zone_changed(self, phase, zone):
        """Best-effort UI notification that a persistent zone changed state."""
        try:
            self.event_manager.received_event({
                'source': zone,
                'event': 'zone_changed',
                'phase': phase,
                'zone_id': getattr(zone, 'id', None),
                'zone_name': getattr(zone, 'name', None),
            })
        except Exception:
            pass

    def unregister_zone(self, zone):
        if zone in self.active_zones:
            self.active_zones.remove(zone)

    # --- Concentration tracker -------------------------------------------

    def start_concentration(self, entity, effect, *, save_dc=None, auto_break=True):
        """Begin concentration for ``entity`` on ``effect``.

        Wraps the legacy ``Entity.concentration_on``: stores ``save_dc`` on
        the effect, broadcasts a ``concentration_start`` event, and (per
        5e RAW) auto-drops any prior concentration. ``auto_break=False``
        disables damage-time concentration checks for unusual effects.
        """
        if entity is None or effect is None:
            return None
        if save_dc is not None:
            try:
                setattr(effect, 'concentration_save_dc', int(save_dc))
            except Exception:
                pass
        try:
            setattr(effect, 'concentration_auto_break', bool(auto_break))
        except Exception:
            pass
        entity.concentration_on(effect)
        try:
            self.event_manager.received_event({
                'source': entity, 'event': 'concentration_start',
                'effect': effect,
            })
        except Exception:
            pass
        return effect

    def end_concentration(self, entity):
        """End concentration for ``entity`` (no-op if none active)."""
        if entity is None:
            return
        if getattr(entity, 'concentration', None):
            entity.drop_concentration()

    def concentration_owner_for(self, effect):
        """Return the entity currently concentrating on ``effect`` or None."""
        if effect is None:
            return None
        for ent in list(self.entities.keys()):
            if getattr(ent, 'concentration', None) is effect:
                return ent
        return None

    # --- Reaction trigger registry ---------------------------------------

    def register_reaction_trigger(self, trigger_name, handler, *, priority=0):
        """Register ``handler(battle, context) -> list[event_dict] | None``.

        Higher ``priority`` runs first. Handlers are deduplicated by
        identity, so re-registering the same callable is a no-op.
        """
        if not trigger_name or handler is None:
            return
        bucket = self.reaction_handlers.setdefault(trigger_name, [])
        for existing, _ in bucket:
            if existing is handler:
                return
        bucket.append((handler, int(priority)))
        bucket.sort(key=lambda pair: -pair[1])

    def unregister_reaction_trigger(self, trigger_name, handler):
        bucket = self.reaction_handlers.get(trigger_name, [])
        self.reaction_handlers[trigger_name] = [(h, p) for (h, p) in bucket if h is not handler]

    def fire_reaction_window(self, trigger_name, context=None):
        """Invoke all registered handlers for ``trigger_name``.

        Returns the flat list of event dicts produced. Each handler may
        also mutate ``context`` (e.g. set ``context['force_miss'] = True``).
        Exceptions in handlers are logged via the event manager and do not
        abort the window.
        """
        events = []
        if context is None:
            context = {}
        bucket = self.reaction_handlers.get(trigger_name, ())
        for handler, _priority in list(bucket):
            try:
                result = handler(self, context)
            except Exception as exc:  # pragma: no cover - defensive
                try:
                    self.event_manager.received_event({
                        'source': handler, 'event': 'reaction_error',
                        'trigger': trigger_name, 'error': str(exc),
                    })
                except Exception:
                    pass
                continue
            if not result:
                continue
            if isinstance(result, dict):
                events.append(result)
            else:
                events.extend(result)
        return events

    # --- Phase 4 summon registry ---------------------------------------

    def register_summon(self, summon):
        """Register a SummonedEntity under its owner's UID."""
        owner_uid = getattr(summon, 'owner_uid', None)
        key = str(owner_uid) if owner_uid is not None else '__orphan__'
        bucket = self.summons_by_owner.setdefault(key, [])
        if summon not in bucket:
            bucket.append(summon)
        return summon

    def unregister_summon(self, summon):
        for key, bucket in list(self.summons_by_owner.items()):
            if summon in bucket:
                bucket.remove(summon)
                if not bucket:
                    self.summons_by_owner.pop(key, None)
                return True
        return False

    def summons_for(self, owner):
        owner_uid = getattr(owner, 'entity_uid', None)
        return list(self.summons_by_owner.get(str(owner_uid), ()))

    def all_summons(self):
        out = []
        for bucket in self.summons_by_owner.values():
            out.extend(bucket)
        return out

    def tick_summons(self):
        """Drop expired summons. Safe to call on every round/turn boundary."""
        for key, bucket in list(self.summons_by_owner.items()):
            keep = []
            for s in bucket:
                if s.is_expired(self):
                    s.dismiss()
                    try:
                        self.event_manager.received_event({
                            'source': s.entity, 'event': 'summon_expired',
                            'owner': s.owner, 'source_id': s.source_id,
                        })
                    except Exception:
                        pass
                else:
                    keep.append(s)
            if keep:
                self.summons_by_owner[key] = keep
            else:
                self.summons_by_owner.pop(key, None)

    def zones_at(self, pos):
        """Return active zones whose footprint contains ``pos``."""
        if not self.active_zones:
            return []
        target = tuple(pos)
        return [z for z in self.active_zones if not z.expired() and z.contains(target)]

    def trigger_movement_step(self, entity, from_pos, to_pos):
        """Dispatch a per-square movement event.

        Called by ``Map.move_to`` after the entity has actually moved one
        square. Persistent zones whose footprint contains the destination
        receive ``on_enter``. Future reaction-trigger work (Phase 3) will
        consume the same event for opportunity attacks and difficult
        terrain.
        """
        if not self.active_zones:
            return
        if to_pos is None:
            return
        target = tuple(to_pos)
        for zone in list(self.active_zones):
            if zone.expired():
                zone.dismiss()
                continue
            on_move = getattr(zone, 'on_movement_step', None)
            if callable(on_move):
                try:
                    on_move(entity, from_pos, to_pos)
                except Exception as exc:  # pragma: no cover - defensive
                    self.event_manager.received_event({
                        'source': zone, 'event': 'zone_error',
                        'phase': 'on_movement_step', 'error': str(exc),
                    })
            if not zone.contains(target):
                continue
            # Don't fire on_enter when the entity was already inside the
            # zone (e.g. caster centers a sphere on themselves).
            if from_pos is not None and zone.contains(tuple(from_pos)):
                continue
            try:
                zone.on_enter(entity)
            except Exception as exc:  # pragma: no cover - defensive
                self.event_manager.received_event({
                    'source': zone, 'event': 'zone_error',
                    'phase': 'on_enter', 'error': str(exc),
                })

    # Determines if an entity can see someone in battle
    # @param entity1 [Natural20::Entity] observer
    # @param entity2 [Natural20::Entity] entity being observed
    # @return [Boolean]
    def can_see(self, entity1, entity2, active_perception=0, entity_1_pos=None, entity_2_pos=None):
        map1 = self.map_for(entity1)
        map2 = self.map_for(entity2)
        if map1 is None or map2 is None:
            return False
        if entity1 == entity2:
            return True
        if map1 != map2:
            stack1 = getattr(map1, 'map_stack', None)
            stack2 = getattr(map2, 'map_stack', None)
            if stack1 and stack2 is stack1:
                from natural20.map_stack_los import stack_can_see
                return stack_can_see(stack1, entity1, entity2, map1, map2, battle=self)
            return False
        if not map1.can_see(entity1, entity2, entity_1_pos=entity_1_pos, entity_2_pos=entity_2_pos, active_perception=active_perception):
            return False

        return True

    def valid_targets_for(self, entity, action, target_types=None, range=None, active_perception=None, include_objects=False, filter=None):
        if target_types is None:
            if isinstance(action, AttackAction) or isinstance(action, TwoWeaponAttackAction):
                target_types = ['enemies']
            else:
                target_types = ['enemies', 'self', 'allies']
        if not isinstance(action, Action):
            raise Exception('not an action')

        active_perception = active_perception if active_perception is not None else self.active_perception_for(entity)
        target_types = [target_type.lower() for target_type in target_types] if target_types else ['enemies']

        if entity not in self.entities:
            entity = self.entity_by_uid(entity.entity_uid)

        entity_group = self.entities[entity]['group']
 
        attack_range = compute_max_weapon_range(self.session, action, range)
        if attack_range is None and getattr(action, "action_type", None) in ("grapple", "shove", "push", "flurry_of_blows"):
            attack_range = 5

        if attack_range is None:
            raise Exception('attack range cannot be None')

        targets = []
        for k, prop in self.entities.items():
            if not k.allow_targeting():
                continue
            if 'self' not in target_types and k == entity:
                continue
            if 'allies' not in target_types and prop['group'] == entity_group and k != entity:
                continue
            if 'enemies' not in target_types and self.opposing(entity, k):
                continue
            if k.dead():
                continue
            if k.hp() is None:
                continue
            if 'ignore_los' not in target_types and not entity==k and not self.can_see(entity, k, active_perception=active_perception):
                continue
            target_map = self.map_for(k)
            caster_map = self.map_for(entity)
            if target_map is None or caster_map is None:
                continue
            stack = getattr(caster_map, 'map_stack', None)
            if stack is not None and target_map is not caster_map:
                from natural20.map_stack_targeting import stack_entity_distance_ft
                distance_ft = stack_entity_distance_ft(
                    stack, entity, caster_map, k, target_map,
                    feet_per_grid=caster_map.feet_per_grid,
                )
            else:
                distance_ft = target_map.distance(k, entity) * target_map.feet_per_grid
            if distance_ft > attack_range:
                continue
            if filter and not k.eval_if(filter):
                continue

            action.validate(self.map_for(k), target=k, battle=self)

            if not action.errors:
                targets.append(k)

        if include_objects:
            _map = self.map_for(entity)
            for object, _position in _map.interactable_objects.items():
                if object.dead():
                    continue
                if 'ignore_los' not in target_types and not self.can_see(entity, object, active_perception=active_perception):
                    continue
                if _map.distance(object, entity) * _map.feet_per_grid > attack_range:
                    continue
                if filter and not k.eval_if(filter):
                    continue

                targets.append(object)

        return targets
    
        # @return [Boolean]
    def ally_within_enemy_melee_range(self, source, target, exclude=None, source_pos=None):
        """True when an ally of ``source`` stands within 5 feet of ``target``
        and is not incapacitated (SRD Pack Tactics).

        The rule is about the ally's position, not its reach or weapons: an
        adjacent ally that only carries a bow counts, and a reach ally 10
        feet away does not. The ally does not need to be visible to the
        target, and distance is measured to the ally itself.
        """
        _map = self.map_for(source)
        if _map is None or not _map.feet_per_grid:
            return False

        if exclude is None:
            exclude = []

        max_squares = 5.0 / _map.feet_per_grid
        for object, _ in list(getattr(_map, 'entities', {}).items()):
            if object is source or object is target or object in exclude:
                continue

            state = self.entity_state_for(object)

            if not state:
                continue

            if object.dead() or object.incapacitated():
                continue

            if not self.allies(source, object):
                continue

            try:
                adjacent = _map.distance(target, object) <= max_squares
            except Exception:
                continue
            if adjacent:
                return True

        return False

    def execute_action(self, action):
        self.action(action)
        self.commit(action)

    def trigger_opportunity_attack(self, entity, target, cur_x, cur_y, action=None):
        event = {
            'target': target,
            'position': [cur_x, cur_y]
        }
        if self.session.ruleset.mount_opportunity_attack_can_target_rider():
            rider_uid = target.properties.get('rider_uid')
            rider = self.entity_by_uid(rider_uid) if rider_uid else None
            if rider is not None and rider in self.entities:
                event['targets'] = [target, rider]
        if action is None:
            action = entity.trigger_event('opportunity_attack', self, self.session, self.map_for(entity), event)
            # check if action is a generator due to a yield
            if hasattr(action, 'send'):
                return action

        if action:
            self.execute_action(action)
        return None

    def to_dict(self):
        # Prefer UID-friendly serialization. Keep legacy keys for backward compatibility.
        try:
            entities_uid = self.entities.as_uid_dict()
        except Exception:
            entities_uid = {}

        def _uids_for_group_map(groups):
            out = {}
            for g, ents in (groups or {}).items():
                uids = []
                for e in list(ents):
                    uid = getattr(e, 'entity_uid', None) or self.session.uid_for(e)
                    if uid is not None:
                        uids.append(str(uid))
                out[g] = uids
            return out

        return {
            # New UID-first entries
            'combat_order_uid': [getattr(e, 'entity_uid', None) for e in self.combat_order],
            'entities_uid': entities_uid,
            'groups_uid': _uids_for_group_map(self.groups),
            'late_comers_uid': [getattr(e, 'entity_uid', None) for e in self.late_comers],
            # Legacy fields (object-bearing) kept for compatibility with older loaders
            'combat_order': self.combat_order,
            'current_turn_index': self.current_turn_index,
            'round': self.round,
            # Convert UID map to a normal dict for YAML
            'entities': {e: self.entities[e] for e in self.entities},
            'groups': self.groups,
            'late_comers': self.late_comers,
            'battle_log': self.battle_log,
            'animation_log': self.animation_log,
            'legendary_phase': self.legendary_phase,
            'pending_legendary_phases': list(self.pending_legendary_phases),
            'session': self.session,
            'maps': self.maps,
            # Battle-script hazards / tile-less zones anchor save/load here
            # (zones with ``!zone_tile`` markers are aliases of the same
            # objects); ``relink_persistent_zones`` re-attaches and
            # re-registers them on load.
            'active_zones': list(self.active_zones or []),
            'script_end_battle': bool(getattr(self, 'script_end_battle', False)),
            # Deterministic-dice base seed (see seed_turn_dice).
            'dice_seed': getattr(self, 'dice_seed', None),
            'readied_actions': {
                uid: state.to_dict() if hasattr(state, 'to_dict') else dict(state)
                for uid, state in (self.readied_actions or {}).items()
            },
        }

    def from_dict(data):
        battle = Battle(data['session'], data['maps'])
        # Restore combat order (prefer UID-based if present)
        combat_order_uid = data.get('combat_order_uid')
        if combat_order_uid:
            battle.combat_order = [battle.session.entity_registry.get(uid) for uid in combat_order_uid if battle.session.entity_registry.get(uid)]
        else:
            battle.combat_order = data.get('combat_order', [])

        battle.current_turn_index = data['current_turn_index']
        battle.round = data['round']

        # Restore entities state via UID map when available
        entities_uid = data.get('entities_uid')
        if entities_uid:
            # entities_uid is mapping of uid -> state
            for uid, state in entities_uid.items():
                ent = battle.session.entity_registry.get(uid)
                if ent is not None:
                    battle.entities[ent] = state
        else:
            # Legacy path: may be a plain dict keyed by live objects
            legacy_entities = data.get('entities', {})
            try:
                for ent, state in legacy_entities.items():
                    if ent is not None:
                        battle.session.register_entity(ent)
                        battle.entities[ent] = state
            except Exception:
                pass

        # Restore groups
        groups_uid = data.get('groups_uid')
        if groups_uid:
            restored = {}
            for g, uids in groups_uid.items():
                ents = set()
                for uid in (uids or []):
                    ent = battle.session.entity_registry.get(uid)
                    if ent is not None:
                        ents.add(ent)
                restored[g] = ents
            battle.groups = restored
        else:
            battle.groups = data.get('groups', {})

        # Late comers
        late_uids = data.get('late_comers_uid')
        if late_uids:
            battle.late_comers = [battle.session.entity_registry.get(uid) for uid in late_uids if battle.session.entity_registry.get(uid)]
        else:
            battle.late_comers = data.get('late_comers', [])

        battle.battle_log = data.get('battle_log', [])
        battle.animation_log = data.get('animation_log', [])
        battle.legendary_phase = data.get('legendary_phase')
        battle.pending_legendary_phases = list(data.get('pending_legendary_phases') or [])
        battle.dice_seed = data.get('dice_seed')
        undo.instrument_battle(battle)

        # Restore readied actions if present.
        readied = data.get('readied_actions') or {}
        if readied:
            from natural20.ready_action import ReadyActionState
            for uid, raw in readied.items():
                try:
                    state = (raw if isinstance(raw, ReadyActionState)
                             else ReadyActionState.from_dict(raw or {}))
                    battle.readied_actions[str(uid)] = state
                except Exception:
                    continue

        # Backfill entity registry for quick UID lookups
        try:
            for ent in list(battle.entities.keys()):
                battle.session.register_entity(ent)
            for ent in battle.combat_order:
                if ent is not None:
                    battle.session.register_entity(ent)
        except Exception:
            pass
        return battle
