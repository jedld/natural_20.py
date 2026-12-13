from natural20.action import Action
from natural20.utils.target_validation import clear_validation, has_validation_failures

# Unarmed / natural reach. Weapon Reach does not extend shove (Sage Advice).
SHOVE_REACH_FT = 5


def _skill_mod(entity, skill):
    getter = getattr(entity, f"{skill}_mod", None)
    if callable(getter):
        return int(getter() or 0)
    return 0


def _shove_reach_ft(entity):
    props = getattr(entity, "properties", None) or {}
    for key in ("natural_reach", "shove_reach"):
        value = props.get(key)
        if value is not None:
            try:
                return max(5, int(value))
            except (TypeError, ValueError):
                pass
    return SHOVE_REACH_FT


def _target_contest_check(target, battle):
    """Target chooses Athletics or Acrobatics; pick the better modifier (optimal RAW)."""
    if _skill_mod(target, "athletics") >= _skill_mod(target, "acrobatics"):
        return target.athletics_check(battle, description="die_roll.contest")
    return target.acrobatics_check(battle, description="die_roll.contest")


def _target_save(target, battle):
    """2024: target chooses Strength or Dexterity save; pick the better modifier."""
    str_mod = target.saving_throw_mod("strength")
    dex_mod = target.saving_throw_mod("dexterity")
    save_type = "strength" if str_mod >= dex_mod else "dexterity"
    return target.save_throw(save_type, battle)


def _grapple_shove_resolution(session):
    ruleset = getattr(session, "ruleset", None) if session else None
    if ruleset is None:
        return "contested_check"
    return ruleset.grapple_shove_resolution()


def _unarmed_save_dc(source):
    return 8 + int(source.str_mod()) + int(source.proficiency_bonus())

AUTO_FAIL_STR_DEX_CONDITIONS = ("paralyzed", "petrified", "stunned", "unconscious")


def _is_2024_ruleset(session) -> bool:
    ruleset = getattr(session, "ruleset", None) if session else None
    return bool(ruleset and getattr(ruleset, "name", "") == "5e-2024")


def auto_fails_str_dex_save(target, session=None) -> bool:
    """SRD 5.2.1 pp. 184, 190: only Paralyzed, Petrified, Stunned, and Unconscious
    auto-fail STR/DEX saves under 5e-2024; Incapacitated alone does not.
    Under 5e-2014, keep legacy target.incapacitated()."""
    if _is_2024_ruleset(session or getattr(target, "session", None)):
        statuses = set(getattr(target, "statuses", None) or ())
        if statuses.intersection(AUTO_FAIL_STR_DEX_CONDITIONS):
            return True
        for cond in AUTO_FAIL_STR_DEX_CONDITIONS:
            fn = getattr(target, cond, None)
            if callable(fn):
                try:
                    if fn():
                        return True
                except Exception:
                    pass
        return False
    return bool(target.incapacitated())


def has_free_hand(entity) -> bool:
    """SRD 5.2.1 p. 182: Grapple requires at least one free hand."""
    if entity is None:
        return False
    fn = getattr(entity, "used_hand_slots", None)
    if callable(fn):
        try:
            # Creatures with 2 hands have a free hand when used_hand_slots <= 1.0
            # (grappling occupies one hand in addition to held weapons/shield).
            # SRD 5.2.1 p. 182 "One Grapple per Hand": count the creatures this
            # entity is grappling (``grappling_targets``), not ``grapples``,
            # which lists the creatures grappling it.
            used = float(fn() or 0.0)
            targets_fn = getattr(entity, "grappling_targets", None)
            grappling_count = len(targets_fn() or []) if callable(targets_fn) else 0
            return (used + grappling_count) <= 1.0
        except Exception:
            pass
    return not entity.is_grappling()


def _consume_unarmed_attack_slot(battle, source, as_reaction=False):
    """Spend Reaction (for OA), or an Extra Attack slot if active, or the Attack Action
    (opening remaining Extra Attack slots for level 5+ martial heroes)."""
    if battle is None:
        return
    if as_reaction:
        battle.consume(source, "reaction")
        return
    state = battle.entity_state_for(source)
    if state is not None:
        try:
            extra_left = int(state.get("extra_attacks_remaining") or 0)
        except (TypeError, ValueError):
            extra_left = 0
        if extra_left > 0:
            state["extra_attacks_remaining"] = extra_left - 1
            return
    battle.consume(source, "action")
    if state is not None and _is_2024_ruleset(getattr(battle, "session", None)):
        try:
            from natural20.sidekick import extra_attack_count
            attacks_per_action = int(extra_attack_count(source) or 1)
        except Exception:
            attacks_per_action = 1
        if attacks_per_action > 1:
            state["extra_attacks_remaining"] = max(
                int(state.get("extra_attacks_remaining") or 0),
                attacks_per_action - 1,
            )


def _can_spend_unarmed_slot(entity, battle, as_reaction=False) -> bool:
    if battle is None:
        return True
    if as_reaction:
        return bool(entity.has_reaction(battle))
    if entity.total_actions(battle) > 0:
        return True
    state = battle.entity_state_for(entity)
    if state is not None:
        try:
            return int(state.get("extra_attacks_remaining") or 0) > 0
        except (TypeError, ValueError):
            return False
    return False


def choose_defender_save(target, source, battle, save_dc, kind="shove", action=None):
    """Zero-cost defender choice under 5e-2024 (SRD pp. 182, 190):
    returns one of 'strength', 'dexterity', or 'fail'.
    Does NOT require reaction > 0. Interactive controllers may answer via
    select_reaction with type 'grapple_shove_save' (supporting AsyncReactionHandler)."""
    if battle is not None and not battle.opposing(source, target):
        # Willing ally defaults to voluntarily failing unless interactive controller overrides.
        default_choice = "fail"
    else:
        str_mod = target.saving_throw_mod("strength")
        dex_mod = target.saving_throw_mod("dexterity")
        default_choice = "strength" if str_mod >= dex_mod else "dexterity"

    if battle is None:
        return default_choice

    controller = battle.controller_for(target)
    if controller is None or not hasattr(controller, "select_reaction"):
        return default_choice

    # Only prompt interactive / explicit defender-choice controllers; GenericController uses optimal default.
    from natural20.generic_controller import GenericController
    if isinstance(controller, GenericController) and not getattr(controller, "prompt_defender_save", False):
        return default_choice

    event = {
        "type": "grapple_shove_save",
        "kind": kind,
        "source": source,
        "target": target,
        "save_dc": save_dc,
        "zero_cost": True,
        "options": ["strength", "dexterity", "fail"],
    }
    valid_actions = ["strength", "dexterity", "fail"]
    stored = action.has_async_reaction_for_source(target, "grapple_shove_save") if action else False
    if stored is not False:
        choice = stored
    else:
        choice = controller.select_reaction(target, battle, battle.map_for(target), valid_actions, event)
        if hasattr(choice, "send"):
            from natural20.exceptions import AsyncReactionHandler
            raise AsyncReactionHandler(target, choice, action, "grapple_shove_save")
    if choice in ("strength", "dexterity", "fail"):
        return choice
    return default_choice


def _distance_ft(battle_map, source, target):
    if battle_map is None or source is None or target is None:
        return 0
    try:
        squares = battle_map.distance(source, target)
    except Exception:
        return 0
    feet_per_grid = getattr(battle_map, "feet_per_grid", 5) or 5
    return squares * feet_per_grid


class ShoveAction(Action):
    def __init__(self, session, source, action_type):
        super().__init__(session, source, action_type, {})
        self.target = None
        # Default matches the action button: shove = knock prone, push = 5 ft away.
        self.knock_prone = action_type != "push"
        self.as_reaction = False

    @staticmethod
    def can(entity, battle, options=None):
        as_reaction = bool((options or {}).get("as_reaction") or (options or {}).get("opportunity_attack"))
        return _can_spend_unarmed_slot(entity, battle, as_reaction=as_reaction)

    def label(self):
        return self.t(f"action.{self.action_type}")

    def validate(self, battle_map, target=None, battle=None):
        clear_validation(self)
        if target is None:
            target = self.target

        if target is None:
            self.add_validation_issue("validation.targeting.required")
            return not has_validation_failures(self)
        if target is self.source:
            self.add_validation_issue("validation.targeting.self")
        if (target.size_identifier() - self.source.size_identifier()) > 1:
            self.add_validation_issue("validation.shove.invalid_target_size")
        reach_ft = _shove_reach_ft(self.source)
        distance_ft = _distance_ft(battle_map, self.source, target)
        if distance_ft > reach_ft:
            self.add_validation_issue(
                "validation.targeting.out_of_range",
                distance_ft=distance_ft,
                range_ft=reach_ft,
            )
        return not has_validation_failures(self)

    def __str__(self):
        return str(self.action_type).capitalize()

    def clone(self):
        action = type(self)(self.session, self.source, self.action_type)
        action.target = self.target
        action.knock_prone = self.knock_prone
        action.as_reaction = self.as_reaction
        return action

    def to_h(self):
        data = super().to_h()
        data["knock_prone"] = bool(self.knock_prone)
        if self.target is not None:
            data["target"] = getattr(self.target, "entity_uid", self.target)
        return data

    def build_map(self):
        def set_target(target):
            action = self.clone()
            action.target = target
            return action

        return {
            "action": self,
            "param": [
                {
                    "type": "select_target",
                    "range": _shove_reach_ft(self.source),
                    "target_types": ["enemies", "allies"],
                    "exclude_self": True,
                    "num": 1,
                }
            ],
            "next": set_target,
        }

    @staticmethod
    def build(session, source):
        action = ShoveAction(session, source, "shove")
        return action.build_map()

    def resolve(self, session, map, opts=None):
        if not opts:
            opts = {}

        target = opts.get("target") or self.target
        battle = opts.get("battle")
        if target is None:
            raise Exception("target is a required option for :attack")
        if (target.size_identifier() - self.source.size_identifier()) > 1:
            return

        reach_ft = _shove_reach_ft(self.source)
        if map is not None and _distance_ft(map, self.source, target) > reach_ft:
            return

        source_roll = None
        target_roll = None
        save_dc = None
        shove_success = False
        resolution = _grapple_shove_resolution(session)

        if auto_fails_str_dex_save(target, session):
            shove_success = True
            if resolution == "target_saving_throw":
                save_dc = _unarmed_save_dc(self.source)
        elif resolution == "target_saving_throw":
            save_dc = _unarmed_save_dc(self.source)
            choice = choose_defender_save(
                target, self.source, battle, save_dc,
                kind="shove_prone" if self.knock_prone else "shove_push",
                action=self,
            )
            if choice == "fail":
                shove_success = True
            else:
                target_roll = target.save_throw(choice, battle)
                shove_success = target_roll.result() < save_dc
        else:
            source_roll = self.source.athletics_check(battle)
            target_roll = _target_contest_check(target, battle)
            # Contests: a tie leaves the situation unchanged (defender wins).
            shove_success = source_roll.result() > target_roll.result()

        shove_loc = None
        additional_effects = []
        if shove_success and map is not None and not self.knock_prone:
            source_pos = map.entity_or_object_pos(self.source) if self.source else None
            target_pos = map.entity_or_object_pos(target) if target else None
            if source_pos is not None and target_pos is not None:
                try:
                    shove_loc = target.push_from(map, *source_pos)
                except (ValueError, TypeError):
                    shove_loc = None
                if shove_loc == tuple(target_pos) or shove_loc == list(target_pos):
                    shove_loc = None
            if shove_loc:
                trigger_results = map.area_trigger(target, shove_loc, False)
                additional_effects += trigger_results

        if shove_success:
            self.result = [{
                "source": self.source,
                "target": target,
                "type": "shove",
                "success": True,
                "battle": battle,
                "refresh_map": True,
                "map": map,
                "shove_loc": shove_loc,
                "knock_prone": self.knock_prone,
                "source_roll": source_roll,
                "target_roll": target_roll,
                "save_dc": save_dc,
                "as_reaction": bool(self.as_reaction),
            }] + additional_effects
        else:
            self.result = [{
                "source": self.source,
                "target": target,
                "type": "shove",
                "success": False,
                "battle": battle,
                "knock_prone": self.knock_prone,
                "source_roll": source_roll,
                "target_roll": target_roll,
                "save_dc": save_dc,
                "as_reaction": bool(self.as_reaction),
            }]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        event_manager = battle.event_manager if battle else session.event_manager
        if item["type"] != "shove":
            return

        if item["target"].passive():
            item["target"].make_active()

        if item["success"]:
            if item["knock_prone"]:
                item["target"].do_prone(battle=battle)
            elif item.get("shove_loc"):
                target_map = item.get("map")
                dest = item["shove_loc"]
                if target_map is not None and dest:
                    occupied = target_map.entity_at(*dest)
                    if occupied is None or occupied is item["target"]:
                        still_on_map = False
                        try:
                            still_on_map = target_map.entity_or_object_pos(item["target"]) is not None
                        except Exception:
                            still_on_map = False
                        if still_on_map:
                            target_map.forced_move_to(
                                item["target"], dest[0], dest[1], battle,
                                source=item.get("source"), cause='is shoved')
            event_manager.received_event(
                {
                    "event": "shove",
                    "success": True,
                    "target": item["target"],
                    "source": item["source"],
                    "shove_loc": item.get("shove_loc"),
                    "knock_prone": item.get("knock_prone"),
                    "source_roll": item.get("source_roll"),
                    "target_roll": item.get("target_roll"),
                    "save_dc": item.get("save_dc"),
                }
            )
        else:
            event_manager.received_event(
                {
                    "event": "shove",
                    "success": False,
                    "target": item["target"],
                    "source": item["source"],
                    "knock_prone": item.get("knock_prone"),
                    "source_roll": item.get("source_roll"),
                    "target_roll": item.get("target_roll"),
                    "save_dc": item.get("save_dc"),
                }
            )
        if battle:
            _consume_unarmed_attack_slot(battle, item["source"], as_reaction=bool(item.get("as_reaction")))


class PushAction(ShoveAction):
    def __init__(self, session, source, action_type="push"):
        super().__init__(session, source, action_type or "push")
        self.knock_prone = False

    @staticmethod
    def build(session, source):
        action = PushAction(session, source, "push")
        return action.build_map()
