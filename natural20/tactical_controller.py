"""
Deterministic, fog-of-war-honest Tactical AI controller for Natural20.

Offered as an optional second controller alongside :class:`GenericController`
(which is left untouched). ``TacticalController`` subclasses
``GenericController`` so it inherits Natural20's action building, reactions,
legendary actions, escape plans, morale, and Command/Turn Undead enforcement,
while replacing action & movement scoring with a 3-pass tactical evaluator.

Key properties
--------------
- **Fog-of-war honest:** Never inspects unseen Stealth-hidden enemies'
  positions, HP, AC, traits, or AoE counts. Audible invisible enemies remain
  tracked via Natural20's hearing / investigation leads.
- **Tactical scoring:** Focus-fire with overkill capping, kill-probability
  weighting, concentration-break value, soft-CC preservation (avoids waking
  turned/hypnotized/asleep foes while active foes remain), downed-ally revive
  urgency, friendly-fire-aware AoE evaluation, opportunity-attack risk,
  multiattack combo preference, last-weapon retention, and walkable BFS
  positioning (melee approach, ranged kiting, post-action cover).
- **Profiles:**
  - ``"story"`` — softer, seeded near-tie sampling for easier difficulty.
  - ``"standard"`` — deterministic tactical policy with destination attack preview.
  - ``"tactical_preview"`` (default) — full tactical policy.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import re
from typing import Any, List, Optional, Sequence, Tuple

from natural20.actions.attack_action import AttackAction
from natural20.actions.first_aid_action import FirstAidAction
from natural20.actions.grapple_action import GrappleAction
from natural20.actions.help_action import HelpAction
from natural20.actions.lay_on_hands_action import LayOnHandsAction
from natural20.actions.move_action import MoveAction
from natural20.actions.second_wind_action import SecondWindAction
from natural20.actions.shove_action import ShoveAction
from natural20.actions.spell_action import SpellAction
from natural20.actions.use_item_action import UseItemAction
from natural20.entity import Entity
from natural20.generic_controller import GenericController, _choice_summary
from natural20.item_library.door_object import DoorObject
from natural20.item_library.trap_door import TrapDoor
from natural20.utils.movement import retrieve_opportunity_attacks


# ---------------------------------------------------------------------------
# Frozen tactical weights & profiles
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TacticalWeights:
    kill_mult: float = 1.75
    conc_break_mult: float = 0.90
    focus_primary: float = 0.48
    focus_secondary: float = 0.16
    revive_mult: float = 2.10
    friendly_fire_mult: float = 1.85
    oa_risk_mult: float = 1.75
    slot_cost_l1: float = 2.0
    slot_cost_l2: float = 4.2
    slot_cost_l3: float = 6.5
    cover_half_val: float = 2.2
    cover_three_quarters_val: float = 3.8
    kite_step_val: float = 1.05
    melee_engage_val: float = 2.6
    approach_step_val: float = 1.45


PROFILES = ("story", "standard", "tactical_preview")

_DICE_RE = re.compile(r"^\s*(\d+)\s*d\s*(\d+)\s*([+-]\s*\d+)?\s*$", re.IGNORECASE)
_FIXED_RE = re.compile(r"^\s*(\d+)\s*(?:([+-])\s*(\d+))?\s*$")

_CONCENTRATION_SPELLS = frozenset({
    "bless", "shield_of_faith", "protection_from_evil_and_good",
    "spiritual_weapon", "dragons_breath", "blur", "invisibility",
    "entangle", "faerie_fire", "hypnotic_pattern", "beacon_of_hope",
    "protection_from_energy", "hold_person", "call_lightning", "sleep",
    "fog_cloud", "heroism", "shining_smite", "hex", "hunters_mark",
    "ensnaring_strike", "spike_growth", "silence",
})

_COMBAT_CANTRIPS = frozenset({
    "firebolt", "eldritch_blast", "ray_of_frost", "sorcerous_burst",
    "starry_wisp", "sacred_flame", "vicious_mockery", "acid_splash",
    "poison_spray", "produce_flame", "shocking_grasp", "toll_the_dead",
})

_AOE_SPELLS = frozenset({
    "fireball", "shatter", "burning_hands", "thunderwave",
    "hypnotic_pattern", "entangle", "sleep", "lightning_bolt",
    "call_lightning", "faerie_fire", "spike_growth",
})

_COMBAT_LEVELED_SPELLS = frozenset({
    "guiding_bolt", "chromatic_orb", "magic_missile", "scorching_ray",
    "fireball", "shatter", "burning_hands", "thunderwave",
    "lightning_bolt", "ice_knife", "ray_of_sickness", "hypnotic_pattern",
    "hold_person", "command", "entangle", "faerie_fire", "sleep",
    "call_lightning", "spike_growth", "healing_word", "mass_healing_word",
    "bless",
})

_PRE_ACTION_SETUP_KINDS = frozenset({
    "rage", "reckless_attack", "innate_sorcery", "steady_aim",
    "action_surge", "second_wind", "stand", "drop_grapple",
    "hex_transfer", "move_hunters_mark", "bardic_inspiration",
})

_PRE_ACTION_SETUP_SPELLS = frozenset({
    "hex", "hunters_mark", "divine_favor", "shillelagh",
})

_DEFERRED_META_KINDS = frozenset({
    "move", "move_steed", "dash", "dash_bonus", "adrenaline_rush",
    "step_of_the_wind_dash", "disengage", "disengage_bonus",
    "patient_defense_disengage", "step_of_the_wind_disengage_dash",
    "dodge", "dodge_bonus", "patient_defense_dodge", "ready",
    "npc_vanish", "end_turn",
})

_ABILITY_SHORT = {
    "strength": "str", "str": "str",
    "dexterity": "dex", "dex": "dex",
    "constitution": "con", "con": "con",
    "intelligence": "int", "int": "int",
    "wisdom": "wis", "wis": "wis",
    "charisma": "cha", "cha": "cha",
}


# ---------------------------------------------------------------------------
# Deterministic PRNG & math utilities
# ---------------------------------------------------------------------------

def splitmix64(x: int) -> int:
    x = (x + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    return (x ^ (x >> 31)) & 0xFFFFFFFFFFFFFFFF


def parse_dice(expr: Any) -> Tuple[int, int, int]:
    """Return ``(count, sides, modifier)`` from a dice string, number, or tuple."""
    if expr is None:
        return (0, 0, 0)
    if isinstance(expr, (int, float)):
        return (int(expr), 0, 0)
    if isinstance(expr, tuple) and len(expr) == 3:
        return (int(expr[0]), int(expr[1]), int(expr[2]))
    s = str(expr).strip()
    if not s:
        return (0, 0, 0)
    m = _DICE_RE.match(s)
    if m:
        c = int(m.group(1))
        d = int(m.group(2))
        mod = int(m.group(3).replace(" ", "")) if m.group(3) else 0
        return (c, d, mod)
    m2 = _FIXED_RE.match(s)
    if m2:
        base = int(m2.group(1))
        if m2.group(2) and m2.group(3):
            mod = int(m2.group(3)) * (-1 if m2.group(2) == "-" else 1)
            return (base, 0, mod)
        return (base, 0, 0)
    return (0, 0, 0)


def dice_only_mean(dice: Tuple[int, int, int]) -> float:
    count, sides, _ = dice
    if count <= 0:
        return 0.0
    if sides <= 0:
        return float(count)
    return count * (sides + 1.0) * 0.5


def dice_mean(dice: Tuple[int, int, int]) -> float:
    return max(0.0, dice_only_mean(dice) + float(dice[2]))


def dice_max(dice: Tuple[int, int, int]) -> float:
    count, sides, mod = dice
    if count <= 0:
        base = 0
    elif sides <= 0:
        base = count
    else:
        base = count * sides
    return float(max(0, base + mod))


def attack_probs(to_hit: int, ac: int, mode: str = "normal", crit_thresh: int = 20) -> Tuple[float, float]:
    """Return ``(p_hit, p_crit)`` for a d20 attack roll."""
    need = max(2, min(20, ac - to_hit))
    p_norm = max(0.05, min(0.95, (21 - need) / 20.0))
    p_crit_norm = max(0.05, min(0.15, (21 - max(18, min(20, crit_thresh))) / 20.0))
    if mode == "advantage":
        ph = 1.0 - (1.0 - p_norm) ** 2
        pc = 1.0 - (1.0 - p_crit_norm) ** 2
    elif mode == "disadvantage":
        ph = p_norm * p_norm
        pc = p_crit_norm * p_crit_norm
    else:
        ph, pc = p_norm, p_crit_norm
    return (ph, min(pc, ph))


def save_fail_prob(save_mod: int, dc: int, adv: bool = False, dis: bool = False) -> float:
    """Return probability that ``1d20 + save_mod < dc``."""
    need = dc - save_mod
    if need <= 1:
        p_fail = 0.0
    elif need > 20:
        p_fail = 1.0
    else:
        p_fail = (need - 1) / 20.0
    if adv and not dis:
        return p_fail * p_fail
    if dis and not adv:
        return 1.0 - (1.0 - p_fail) ** 2
    return p_fail


def cantrip_tier(level: int) -> int:
    if level >= 17:
        return 4
    if level >= 11:
        return 3
    if level >= 5:
        return 2
    return 1


def chebyshev(a: Tuple[int, int], b: Tuple[int, int]) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


# ---------------------------------------------------------------------------
# Natural20 entity & map inspection helpers
# ---------------------------------------------------------------------------

def _call(obj: Any, attr: str, default: Any = None, *args: Any, **kwargs: Any) -> Any:
    v = getattr(obj, attr, None)
    if v is None:
        return default
    if callable(v):
        try:
            return v(*args, **kwargs)
        except Exception:
            return default
    return v


def _entity_pos(entity: Any, bmap: Any) -> Optional[Tuple[int, int]]:
    if bmap is not None and hasattr(bmap, "position_of"):
        try:
            pos = bmap.position_of(entity)
            if pos is not None:
                return (int(pos[0]), int(pos[1]))
        except Exception:
            pass
    pos = getattr(entity, "pos", None)
    if pos is not None:
        return (int(pos[0]), int(pos[1]))
    return None


def _entity_hp(entity: Any) -> int:
    return int(_call(entity, "hp", 0) or 0)


def _entity_max_hp(entity: Any) -> int:
    return max(1, int(_call(entity, "max_hp", _entity_hp(entity)) or 1))


def _entity_temp_hp(entity: Any) -> int:
    return int(_call(entity, "temp_hp", 0) or 0)


def _entity_ac(entity: Any) -> int:
    return int(_call(entity, "armor_class", 12) or 12)


def _entity_dead(entity: Any) -> bool:
    return bool(_call(entity, "dead", False))


def _entity_conscious(entity: Any) -> bool:
    if _entity_dead(entity):
        return False
    if hasattr(entity, "conscious"):
        return bool(_call(entity, "conscious", True))
    return _entity_hp(entity) > 0 and not _entity_has_status(entity, "unconscious")


def _entity_has_status(entity: Any, status: str) -> bool:
    fn = getattr(entity, status, None)
    if callable(fn):
        try:
            return bool(fn())
        except TypeError:
            pass
    if hasattr(entity, "has_effect"):
        try:
            if entity.has_effect(status):
                return True
        except Exception:
            pass
    statuses = getattr(entity, "statuses", None)
    if statuses is not None:
        return status in statuses
    return False


def _entity_incapacitated(entity: Any) -> bool:
    if hasattr(entity, "incapacitated"):
        return bool(_call(entity, "incapacitated", False))
    return any(_entity_has_status(entity, s) for s in ("incapacitated", "paralyzed", "stunned", "unconscious", "petrified"))


def _entity_hidden(entity: Any) -> bool:
    return _entity_has_status(entity, "hidden") or _entity_has_status(entity, "hiding")


def _entity_invisible(entity: Any) -> bool:
    return _entity_has_status(entity, "invisible")


def _entity_prone(entity: Any) -> bool:
    return _entity_has_status(entity, "prone")


def _entity_poisoned(entity: Any) -> bool:
    return _entity_has_status(entity, "poisoned")


def _entity_concentration(entity: Any) -> Any:
    c = _call(entity, "current_concentration", None)
    if c is not None:
        return c
    return getattr(entity, "concentration", None) or getattr(entity, "concentrating_spell", None)


def _entity_level(entity: Any) -> int:
    lvl = _call(entity, "level", 1)
    try:
        return max(1, int(float(lvl)))
    except Exception:
        return 1


def _entity_speed(entity: Any) -> int:
    return int(_call(entity, "speed", 30) or 30)


def _entity_available_movement(entity: Any, battle: Any) -> int:
    if battle is not None and hasattr(battle, "entity_state_for"):
        st = battle.entity_state_for(entity) or {}
        if "movement" in st:
            return int(st["movement"])
    return int(_call(entity, "available_movement", _entity_speed(entity), battle) or 0)


def _entity_action_count(entity: Any, battle: Any) -> int:
    if battle is not None and hasattr(battle, "entity_state_for"):
        st = battle.entity_state_for(entity) or {}
        if "action" in st:
            return int(st["action"])
    return int(_call(entity, "total_actions", 1, battle) or 0)


def _entity_has_reaction(entity: Any, battle: Any) -> bool:
    if battle is not None and hasattr(battle, "entity_state_for"):
        st = battle.entity_state_for(entity) or {}
        if "reaction" in st:
            return int(st["reaction"]) > 0
    return bool(_call(entity, "has_reaction", True))


def _entity_save_mod(entity: Any, ability: str) -> int:
    short = _ABILITY_SHORT.get(ability.lower(), ability.lower()[:3])
    # Natural20 Entity uses `<short>_mod()` plus optional save proficiency / save_mod.
    fn = getattr(entity, "save_mod", None)
    if callable(fn):
        try:
            v = fn(ability)
            if v is not None:
                return int(v)
        except Exception:
            pass
    fn2 = getattr(entity, f"{short}_mod", None)
    if callable(fn2):
        try:
            return int(fn2())
        except Exception:
            pass
    scores = getattr(entity, "ability_scores", None) or {}
    if ability in scores:
        return (int(scores[ability]) - 10) // 2
    return 0


def _entity_damage_mult(entity: Any, dmg_type: str) -> float:
    if not dmg_type:
        return 1.0
    dt = dmg_type.lower()
    if dt == "lightning" and bool(getattr(entity, "lightning_absorption", False)):
        return -1.2
    if hasattr(entity, "immune_to") and _call(entity, "immune_to", False, dt):
        return 0.0
    if hasattr(entity, "resistant_to") and _call(entity, "resistant_to", False, dt):
        return 0.5
    if hasattr(entity, "vulnerable_to") and _call(entity, "vulnerable_to", False, dt):
        return 2.0
    imms = _call(entity, "damage_immunities", ()) or ()
    res = _call(entity, "damage_resistances", ()) or ()
    vuln = _call(entity, "damage_vulnerabilities", ()) or ()
    if dt in imms:
        return 0.0
    if dt in res:
        return 0.5
    if dt in vuln:
        return 2.0
    return 1.0


def _is_soft_cc(entity: Any) -> bool:
    return bool(
        _entity_has_status(entity, "turned")
        or _entity_has_status(entity, "hypnotic_pattern")
        or _entity_has_status(entity, "asleep")
        or _entity_has_status(entity, "sleep")
        or getattr(entity, "lured_by", None) is not None
        or getattr(entity, "turned_by", None) is not None
    )


def _entity_multiattack_combos(entity: Any) -> List[List[str]]:
    raw = getattr(entity, "multiattack", None)
    if isinstance(raw, (list, tuple)):
        return [list(c) for c in raw if isinstance(c, (list, tuple))]
    try:
        from natural20.utils.multiattack import multiattack_combos
        combos = multiattack_combos(entity)
        if combos:
            return [list(c) for c in combos]
    except Exception:
        pass
    props = getattr(entity, "properties", None)
    if isinstance(props, dict) and isinstance(props.get("multiattack"), (list, tuple)):
        return [list(c) for c in props["multiattack"] if isinstance(c, (list, tuple))]
    return []


def _entity_extra_attacks(entity: Any) -> int:
    val = getattr(entity, "extra_attacks", None)
    if callable(val):
        try:
            val = val()
        except Exception:
            val = None
    if isinstance(val, (int, float)):
        return max(1, int(val))
    return 1


def _entity_attacks(entity: Any) -> List[dict]:
    """Return a normalized list of attack dicts from NPC actions or custom attack lists."""
    raw = getattr(entity, "attacks", None) or getattr(entity, "npc_actions", None)
    if callable(raw):
        raw = raw()
    out: List[dict] = []
    if not raw:
        return out
    for a in raw:
        if not isinstance(a, dict):
            continue
        atype = str(a.get("type", "melee_attack")).lower()
        if atype not in ("melee_attack", "ranged_attack", "attack") and "damage_die" not in a and "damage" not in a:
            continue
        ranged = bool(a.get("ranged", atype == "ranged_attack"))
        rng = int(a.get("range") or (30 if ranged else 5))
        rmax = int(a.get("range_max") or rng)
        raw_die = a.get("damage_die") if a.get("damage_die") is not None else a.get("damage")
        d_c, d_s, d_m = parse_dice(raw_die or "1d6+2")
        if a.get("damage_mod") is not None and d_m == 0:
            d_m = int(a["damage_mod"])
        out.append({
            "name": str(a.get("name", "")),
            "ranged": ranged,
            "thrown": bool(a.get("thrown", False)),
            "range": rng,
            "range_max": rmax,
            "to_hit": int(a.get("to_hit") if a.get("to_hit") is not None else (a.get("attack") if a.get("attack") is not None else (a.get("attack_bonus") or 4))),
            "damage": (d_c, d_s, d_m),
            "damage_type": str(a.get("damage_type", "bludgeoning")).lower(),
            "additional": [(parse_dice(ad[0]), str(ad[1]).lower()) for ad in (a.get("additional") or ())],
            "on_hit": list(a.get("on_hit") or ()),
            "save_attack": a.get("save_attack"),
            "no_damage": bool(a.get("no_damage", False)),
            "bonus_action": bool(a.get("bonus_action", False)),
            "drop_to_zero_hp_lte": a.get("drop_to_zero_hp_lte"),
            "npc_item_left": a.get("npc_item_left"),
            "available": bool(a.get("available", True)),
        })
    return out


def _entity_spells(entity: Any, battle: Any) -> List[str]:
    if hasattr(entity, "available_spells"):
        sp = _call(entity, "available_spells", None, battle)
        if sp:
            return [str(s).lower() for s in sp]
    if hasattr(entity, "spell_list"):
        sp = _call(entity, "spell_list", None, battle)
        if isinstance(sp, dict):
            return [str(k).lower() for k in sp.keys()]
        if sp:
            return [str(s).lower() for s in sp]
    sp = getattr(entity, "spells", None) or getattr(entity, "prepared_spells", None) or getattr(entity, "known_spells", None)
    if callable(sp):
        sp = sp()
    if not sp:
        return []
    return [str(s).lower() for s in sp]


def _entity_has_slots(entity: Any) -> bool:
    slots = getattr(entity, "spell_slots", None) or getattr(entity, "slots", None)
    if callable(slots):
        try:
            slots = slots()
        except Exception:
            return False
    if isinstance(slots, dict):
        for k, v in slots.items():
            if isinstance(v, dict):
                # Natural20 PlayerCharacter stores {'cleric': {0: 3, 1: 4, 2: 2}}
                if any(int(cnt) > 0 for lvl, cnt in v.items() if int(lvl) >= 1):
                    return True
            else:
                try:
                    if int(k) >= 1 and int(v) > 0:
                        return True
                except Exception:
                    pass
    elif isinstance(slots, (list, tuple)):
        return any(int(v) > 0 for v in slots[1:])
    return False


def _unit_can_heal(entity: Any, battle: Any) -> bool:
    if int(getattr(entity, "lay_on_hands_remaining", 0) or 0) > 0:
        return True
    if bool(getattr(entity, "divine_spark", False)) or bool(getattr(entity, "preserve_life", False)):
        return True
    spells = _entity_spells(entity, battle)
    if _entity_has_slots(entity) and any(s in spells for s in ("healing_word", "cure_wounds", "mass_healing_word", "aid")):
        return True
    return False


def _unit_can_touch_revive(entity: Any, battle: Any) -> bool:
    if int(getattr(entity, "lay_on_hands_remaining", 0) or 0) > 0:
        return True
    if int(getattr(entity, "healers_kit_uses", 0) or 0) > 0:
        return True
    return _entity_has_slots(entity) and "cure_wounds" in _entity_spells(entity, battle)


def _entity_is_undead(entity: Any) -> bool:
    if bool(getattr(entity, "undead", False)):
        return True
    if hasattr(entity, "is_undead"):
        return bool(_call(entity, "is_undead", False))
    races = getattr(entity, "races", None) or (getattr(entity, "properties", {}) or {}).get("races") or ()
    return "undead" in [str(r).lower() for r in races]


def _can_see(bmap: Any, battle: Any, observer: Any, target: Any) -> bool:
    if bmap is not None and hasattr(bmap, "can_see"):
        try:
            return bool(bmap.can_see(observer, target))
        except Exception:
            pass
    if battle is not None and hasattr(battle, "can_see"):
        try:
            return bool(battle.can_see(observer, target))
        except Exception:
            pass
    return not _entity_hidden(target)


def _line_of_effect(bmap: Any, p1: Tuple[int, int], p2: Tuple[int, int]) -> bool:
    if p1 == p2:
        return True
    if bmap is not None:
        if hasattr(bmap, "has_total_cover_between"):
            try:
                return not bool(bmap.has_total_cover_between(p1, p2))
            except Exception:
                pass
        for fn_name in ("line_of_effect", "line_of_sight"):
            fn = getattr(bmap, fn_name, None)
            if callable(fn):
                try:
                    return bool(fn(p1[0], p1[1], p2[0], p2[1]))
                except TypeError:
                    try:
                        return bool(fn(p1, p2))
                    except Exception:
                        pass
                except Exception:
                    pass
    return True


def _is_wall(bmap: Any, x: int, y: int) -> bool:
    if bmap is None:
        return False
    size = getattr(bmap, "size", None)
    if size is not None:
        w, h = int(size[0]), int(size[1])
        if x < 0 or y < 0 or x >= w or y >= h:
            return True
    for fn_name in ("wall", "is_wall", "opaque_wall"):
        fn = getattr(bmap, fn_name, None)
        if callable(fn):
            try:
                return bool(fn(x, y))
            except Exception:
                pass
    passable_tile = getattr(bmap, "passable_tile", None)
    if callable(passable_tile):
        try:
            return not bool(passable_tile(x, y))
        except Exception:
            pass
    return False


def _bfs_walk_dist(bmap: Any, seeds: Sequence[Tuple[int, int]]) -> dict[Tuple[int, int], int]:
    """Fog-of-war-honest multi-source BFS over static terrain walls only."""
    dist: dict[Tuple[int, int], int] = {}
    if bmap is None or not seeds:
        return dist
    size = getattr(bmap, "size", None)
    if size is None:
        return dist
    w, h = int(size[0]), int(size[1])
    q: deque[Tuple[int, int]] = deque()
    for sx, sy in seeds:
        if 0 <= sx < w and 0 <= sy < h and (sx, sy) not in dist:
            dist[(sx, sy)] = 0
            q.append((sx, sy))
    while q:
        cx, cy = q.popleft()
        nd = dist[(cx, cy)] + 1
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                nx, ny = cx + dx, cy + dy
                if not (0 <= nx < w and 0 <= ny < h):
                    continue
                if (nx, ny) in dist or _is_wall(bmap, nx, ny):
                    continue
                if dx != 0 and dy != 0 and _is_wall(bmap, cx + dx, cy) and _is_wall(bmap, cx, cy + dy):
                    continue
                dist[(nx, ny)] = nd
                q.append((nx, ny))
    return dist


def _action_targets(action: Any) -> List[Any]:
    targets = getattr(action, "targets", None)
    if targets is not None:
        return [t for t in targets if t is not None and not isinstance(t, (int, float, tuple, list))]
    target = getattr(action, "target", None)
    if target is None:
        return []
    if isinstance(target, (list, tuple)):
        if len(target) == 2 and all(isinstance(v, (int, float)) for v in target):
            return []
        return [t for t in target if t is not None and not isinstance(t, (int, float, tuple, list))]
    return [target]


def _spell_short_name(action: Any) -> str:
    sa = getattr(action, "spell_action", None)
    if sa is not None:
        if hasattr(sa, "short_name") and callable(sa.short_name):
            try:
                return str(sa.short_name()).lower()
            except Exception:
                pass
        if getattr(sa, "spell_id", None):
            return str(sa.spell_id).lower()
    if getattr(action, "spell_id", None):
        return str(action.spell_id).lower()
    return ""


# ---------------------------------------------------------------------------
# Fog-of-war-honest battlefield snapshot & tactical scorer
# ---------------------------------------------------------------------------

class TacticalView:
    """Strictly fog-of-war-honest tactical snapshot of the battlefield for ``actor``."""

    def __init__(
        self,
        actor: Any,
        all_units: Sequence[Any],
        battle: Any,
        bmap: Any,
        weights: TacticalWeights = TacticalWeights(),
        round_num: int = 0,
        investigate_locations: Optional[Sequence[Tuple[int, int]]] = None,
        recent_destinations: Sequence[Tuple[int, int]] = (),
        visited_locations: Optional[dict] = None,
    ) -> None:
        self.actor = actor
        self.battle = battle
        self.bmap = bmap
        self.w = weights
        self.round_num = int(round_num)
        self.feet_per_grid = int(getattr(bmap, "feet_per_grid", 5) or 5) if bmap is not None else 5
        self.recent_destinations = list(recent_destinations)
        self.visited_locations = visited_locations or {}
        self.pos_of: dict[int, Tuple[int, int]] = {}

        actor_pos = _entity_pos(actor, bmap) or (0, 0)
        self.pos_of[id(actor)] = actor_pos
        self.actor_pos = actor_pos

        # Partition units into allies and enemies; STRICTLY mask unseen Stealth-hidden enemies.
        self.allies: List[Any] = []
        self.downed_allies: List[Any] = []
        self.known_enemies: List[Any] = []
        self.visible_enemies: List[Any] = []
        self.masked_ids: set[int] = set()

        for u in all_units:
            if _entity_dead(u):
                continue
            if bmap is not None and battle is not None and hasattr(battle, "map_for"):
                if battle.map_for(u) != bmap:
                    continue
            if self._is_ally(u):
                pos = _entity_pos(u, bmap)
                if pos is None:
                    continue
                self.allies.append(u)
                self.pos_of[id(u)] = pos
                if _entity_hp(u) <= 0 or _entity_has_status(u, "unconscious"):
                    self.downed_allies.append(u)

        if actor not in self.allies:
            self.allies.append(actor)

        for u in all_units:
            if _entity_dead(u) or self._is_ally(u):
                continue
            if not self._is_enemy(u):
                continue
            if bmap is not None and battle is not None and hasattr(battle, "map_for"):
                if battle.map_for(u) != bmap:
                    continue
            pos = _entity_pos(u, bmap)
            if pos is None:
                continue
            # Strictly mask unseen Stealth-hidden enemies (audible invisible enemies stay known).
            if _entity_hidden(u):
                seen_by_team = any(
                    _entity_conscious(ally) and _can_see(bmap, battle, ally, u)
                    for ally in self.allies
                )
                if not seen_by_team:
                    self.masked_ids.add(id(u))
                    continue
            self.known_enemies.append(u)
            self.pos_of[id(u)] = pos
            if _can_see(bmap, battle, actor, u):
                self.visible_enemies.append(u)

        self.threat: dict[int, float] = {}
        for u in self.allies:
            self.threat[id(u)] = self._estimate_unit_threat(u)
        for u in self.known_enemies:
            self.threat[id(u)] = self._estimate_unit_threat(u)

        self.active_enemy_count = 0
        self.enemy_has_aoe_caster = False
        enemy_hp_sum = 0.0
        enemy_threat_sum = 0.0
        actor_is_undead = _entity_is_undead(actor)
        for e in self.known_enemies:
            hp = _entity_hp(e)
            if hp > 0:
                enemy_hp_sum += hp + _entity_temp_hp(e)
                if not _is_soft_cc(e) and _entity_conscious(e):
                    self.active_enemy_count += 1
                    enemy_threat_sum += self.threat[id(e)]
                    if _entity_has_slots(e) and any(s in _AOE_SPELLS for s in _entity_spells(e, battle)):
                        self.enemy_has_aoe_caster = True
                    if actor_is_undead and bool(getattr(e, "turn_undead", False)):
                        self.enemy_has_aoe_caster = True
        self.all_enemies_cc = bool(self.known_enemies) and self.active_enemy_count == 0

        self.standing_allies = 0
        ally_hp_sum = 0.0
        for a in self.allies:
            if _entity_hp(a) > 0 and _entity_conscious(a):
                self.standing_allies += 1
                ally_hp_sum += _entity_hp(a) + _entity_temp_hp(a)

        self.cleanup_mode = (
            self.active_enemy_count <= 1
            and not self.downed_allies
            and self.standing_allies >= 2
            and enemy_hp_sum <= 16.0
            and ally_hp_sum > enemy_hp_sum * 2.5
            and enemy_threat_sum < 14.0
        )

        # AC-adjusted deterministic team-consistent focus-fire ranking over known enemies only.
        ranked: List[Tuple[float, str, Any]] = []
        for idx, e in enumerate(self.known_enemies):
            if _entity_hp(e) > 0 and not _is_soft_cc(e):
                ehp = max(1, _entity_hp(e) + _entity_temp_hp(e))
                ac_factor = 1.0 + max(-3, min(9, _entity_ac(e) - 13)) * 0.11
                conc_boost = 1.40 if _entity_concentration(e) is not None else 1.0
                heal_boost = 1.40 if _unit_can_heal(e, battle) else 1.0
                sc = (self.threat[id(e)] * conc_boost * heal_boost) / ((ehp + 6.0) * ac_factor)
                ranked.append((sc, str(getattr(e, "entity_uid", getattr(e, "id", getattr(e, "name", idx)))), e))
        ranked.sort(key=lambda x: (-x[0], x[1]))

        self.focus_bonus: dict[int, float] = {}
        primary_focus = ranked[0][2] if ranked else None
        if len(ranked) >= 1:
            self.focus_bonus[id(ranked[0][2])] = weights.focus_primary
        if len(ranked) >= 2:
            self.focus_bonus[id(ranked[1][2])] = weights.focus_secondary

        self.role, self.preferred_range_ft = self._classify_role(actor)

        self.threatened_by_oa = any(
            _entity_conscious(e)
            and not _entity_incapacitated(e)
            and _entity_has_reaction(e, battle)
            and not _is_soft_cc(e)
            and chebyshev(self.actor_pos, self.pos_of[id(e)]) * self.feet_per_grid <= self._melee_reach_ft(e)
            for e in self.visible_enemies
            if self._melee_reach_ft(e) > 0
        )

        # Build walkable BFS seeds: active enemies, then all known enemies, then investigation leads.
        active_seeds = [
            self.pos_of[id(e)]
            for e in self.known_enemies
            if _entity_hp(e) > 0 and (self.all_enemies_cc or not _is_soft_cc(e))
        ]
        fallback_seeds = active_seeds or [self.pos_of[id(e)] for e in self.known_enemies]
        if not fallback_seeds and investigate_locations:
            fallback_seeds = [tuple(p) for p in investigate_locations]
        self.has_search_targets = bool(fallback_seeds)
        self.walk_dist_any = _bfs_walk_dist(bmap, fallback_seeds)
        focus_seeds = [self.pos_of[id(primary_focus)]] if primary_focus is not None else fallback_seeds
        self.walk_dist_focus = _bfs_walk_dist(bmap, focus_seeds)

        self.best_now_offense = self.best_free_attack_or_cantrip_from(self.actor_pos)
        self.best_now_action = self.best_now_offense
        self.reachable_offense_exists = False

    def _is_ally(self, other: Any) -> bool:
        if other is self.actor:
            return True
        if self.battle is not None and hasattr(self.battle, "allies"):
            try:
                return bool(self.battle.allies(self.actor, other))
            except Exception:
                pass
        return getattr(other, "team", None) is not None and getattr(other, "team", None) == getattr(self.actor, "team", None)

    def _is_enemy(self, other: Any) -> bool:
        if other is self.actor:
            return False
        if self.battle is not None and hasattr(self.battle, "opposing"):
            try:
                return bool(self.battle.opposing(self.actor, other))
            except Exception:
                pass
        return not self._is_ally(other)

    def is_masked(self, entity: Any) -> bool:
        return id(entity) in self.masked_ids

    def _melee_reach_ft(self, entity: Any) -> int:
        atks = [a for a in _entity_attacks(entity) if not a["ranged"] and a["available"]]
        if atks:
            return max(a["range_max"] for a in atks)
        if hasattr(entity, "melee_distance"):
            try:
                return max(5, int(entity.melee_distance() or 5))
            except Exception:
                pass
        return 5 if getattr(entity, "has_melee", True) else 0

    def _estimate_unit_threat(self, entity: Any) -> float:
        if _entity_dead(entity):
            return 0.0
        atks = _entity_attacks(entity)
        best_atk = max(
            (dice_mean(a["damage"]) + sum(dice_mean(d) for d, _ in a["additional"]) for a in atks),
            default=6.0 + _entity_level(entity) * 1.1,
        )
        multi = _entity_multiattack_combos(entity)
        extra = _entity_extra_attacks(entity)
        mult_count = float(max(extra, max((len(c) for c in multi), default=1), 1))
        dpr = best_atk * mult_count * 0.62
        dpr += float(getattr(entity, "sneak_attack_dice", 0) or 0) * 2.4
        if _entity_has_slots(entity):
            dc = int(_call(entity, "spell_save_dc", 13) or 13)
            dpr = max(dpr, 8.5 + max(0, dc - 12) * 0.8)
        t = max(4.5, dpr)
        if _entity_concentration(entity) is not None:
            t *= 1.35
        if getattr(entity, "luring_song", None) is not None:
            t += 5.0
        if any(any(str(o.get("id", "")) == "save_condition" for o in a["on_hit"] if isinstance(o, dict)) for a in atks):
            t += 3.5
        if _unit_can_heal(entity, self.battle):
            t = t * 1.25 + 3.5
        return t

    def _classify_role(self, entity: Any) -> Tuple[str, int]:
        ac = _entity_ac(entity)
        atks = [a for a in _entity_attacks(entity) if a["available"] and not a["no_damage"]]
        melee_best = max(((dice_mean(a["damage"]), a["range_max"]) for a in atks if not a["ranged"]), default=None)
        ranged_best = max(
            (
                (dice_mean(a["damage"]), a["range"])
                for a in atks
                if a["ranged"] and not (a["thrown"] and a["npc_item_left"] is not None and a["npc_item_left"] <= 1)
            ),
            default=None,
        )
        spells = _entity_spells(entity, self.battle)
        has_dmg_cantrip = any(s in _COMBAT_CANTRIPS for s in spells)
        combat_leveled = sum(1 for s in spells if s in _COMBAT_LEVELED_SPELLS)
        has_combat_spells = has_dmg_cantrip or (_entity_has_slots(entity) and combat_leveled >= 2)
        is_raging_cls = int(getattr(entity, "rage_uses", 0) or 0) > 0
        extra = _entity_extra_attacks(entity)
        loh = int(getattr(entity, "lay_on_hands_max", 0) or 0)

        if has_combat_spells and not is_raging_cls and extra <= 1 and loh == 0:
            if ac >= 17:
                return ("caster", 30)
            if melee_best is None or melee_best[0] < 9.5:
                return ("caster", 55)
        if ranged_best is not None:
            m_dmg = melee_best[0] if melee_best else 0.0
            if ranged_best[0] >= 3.0 and ranged_best[0] >= m_dmg * 0.85 and ac <= 17:
                return ("ranged", max(30, min(60, ranged_best[1])))
        if melee_best is not None and melee_best[1] >= 10:
            return ("reach_melee", 10)
        return ("melee", 5)

    def walk_dist_any_at(self, pos: Tuple[int, int]) -> int:
        if pos in self.walk_dist_any:
            return self.walk_dist_any[pos]
        return self.min_enemy_dist(pos)

    def walk_dist_focus_at(self, pos: Tuple[int, int]) -> int:
        if pos in self.walk_dist_focus:
            return self.walk_dist_focus[pos]
        return self.min_enemy_dist(pos)

    def min_enemy_dist(self, pos: Tuple[int, int]) -> int:
        dists = [
            chebyshev(pos, self.pos_of[id(e)])
            for e in self.known_enemies
            if _entity_hp(e) > 0 and _entity_conscious(e)
        ]
        return min(dists) if dists else 99

    def slot_cost(self, level: int) -> float:
        if level <= 0:
            return 0.0
        base = self.w.slot_cost_l1 if level == 1 else (self.w.slot_cost_l2 if level == 2 else self.w.slot_cost_l3)
        if self.cleanup_mode:
            return base * 3.0
        if self.round_num == 0:
            return base * 0.75
        return base

    def current_concentration_value(self) -> float:
        conc = _entity_concentration(self.actor)
        if not conc:
            return 0.0
        sp = str(getattr(conc, "spell_id", getattr(conc, "name", conc))).lower()
        if "bless" in sp:
            return self.standing_allies * 5.5
        if "hypnotic" in sp or "hold_person" in sp:
            return 14.0
        if any(k in sp for k in ("entangle", "spike_growth", "call_lightning")):
            return 11.0
        if any(k in sp for k in ("shield_of_faith", "blur", "protection_from_evil", "heroism")):
            return 7.5
        if any(k in sp for k in ("hex", "hunters_mark", "divine_favor")):
            return 6.0
        return 5.0

    def action_attack_multiplier(self, atk_name: str, no_damage_save: bool = False) -> float:
        if _entity_action_count(self.actor, self.battle) <= 0:
            return 1.0
        multi = _entity_multiattack_combos(self.actor)
        if multi:
            best_scale = 1.0
            for combo in multi:
                if atk_name in combo:
                    scale = 1.0
                    skipped_self = False
                    for entry in combo:
                        if not skipped_self and entry == atk_name:
                            skipped_self = True
                            continue
                        scale += 0.90 if entry == atk_name else 0.70
                    if scale > best_scale:
                        best_scale = scale
            return best_scale
        if no_damage_save:
            return 1.0
        extra = _entity_extra_attacks(self.actor)
        return 1.0 + max(0, extra - 1) * 0.90

    def score_damage_to_enemy(
        self, target: Any, p_hit: float, exp_dmg: float, max_dmg: float, is_radiant_or_crit: bool = False
    ) -> float:
        if self.is_masked(target) or _entity_dead(target):
            return -20.0
        hp = _entity_hp(target)
        tid = id(target)
        threat = self.threat.get(tid, 5.0)
        if hp <= 0:
            healer_alive = any(
                e is not target and _entity_hp(e) > 0 and _entity_conscious(e) and _unit_can_heal(e, self.battle)
                for e in self.known_enemies
            )
            death_fails = int(getattr(target, "death_fails", getattr(target, "death_save_failures", 0)) or 0)
            if healer_alive:
                base = (threat * 1.5 + 10.0) if death_fails >= 1 else (threat * 0.65 + 5.5)
            elif self.active_enemy_count == 0:
                base = 10.0
            else:
                base = 1.5
            return p_hit * base

        soft_cc = _is_soft_cc(target)
        undead_fort = 7.0 if (getattr(target, "undead_fortitude", None) and not is_radiant_or_crit) else 0.0
        eff_hp = float(max(1, hp + _entity_temp_hp(target))) + undead_fort
        useful_dmg = min(exp_dmg, eff_hp * 1.12)
        cond_dmg = exp_dmg / p_hit if p_hit > 1e-6 else 0.0
        if cond_dmg <= 0.0:
            p_kill_given = 0.0
        elif cond_dmg >= eff_hp * 1.45:
            p_kill_given = 0.96
        elif max_dmg < eff_hp:
            p_kill_given = 0.0
        else:
            p_kill_given = max(0.05, min(0.92, (cond_dmg / eff_hp) ** 1.8))
        p_kill = p_hit * p_kill_given

        val = useful_dmg + p_kill * threat * self.w.kill_mult
        if _entity_concentration(target) is not None and p_hit > 0.0:
            dc = max(10, int(math.floor(cond_dmg * 0.5)))
            p_break = save_fail_prob(_entity_save_mod(target, "con"), dc)
            val += p_hit * p_break * threat * self.w.conc_break_mult

        val *= 1.0 + self.focus_bonus.get(tid, 0.0)
        if soft_cc and not self.all_enemies_cc:
            if p_kill >= 0.72:
                val *= 0.65
            else:
                val = val * 0.12 - threat * 0.65
        return val

    def score_damage_to_ally(self, ally: Any, p_hit: float, exp_dmg: float) -> float:
        if _entity_dead(ally):
            return 0.0
        threat = self.threat.get(id(ally), 5.0)
        if _entity_hp(ally) <= 0:
            return -p_hit * (threat * 2.2 + 12.0)
        eff_hp = float(max(1, _entity_hp(ally) + _entity_temp_hp(ally)))
        drop_risk = threat * 1.4 if exp_dmg >= eff_hp * 0.75 else 0.0
        conc_risk = (
            p_hit * save_fail_prob(_entity_save_mod(ally, "con"), 10) * threat * 0.9
            if _entity_concentration(ally) is not None
            else 0.0
        )
        return -(exp_dmg * self.w.friendly_fire_mult + drop_risk + conc_risk)

    def score_heal_ally(self, ally: Any, exp_heal: float) -> float:
        if _entity_dead(ally) or bool(getattr(ally, "cursed", False)) or exp_heal <= 0.0:
            return -5.0
        max_hp = float(_entity_max_hp(ally))
        threat = self.threat.get(id(ally), 6.0)
        if _entity_hp(ally) <= 0 or _entity_has_status(ally, "unconscious"):
            return threat * self.w.revive_mult + min(exp_heal, max_hp) * 0.85 + 10.0
        missing = max(0.0, max_hp - float(_entity_hp(ally)))
        if missing <= 0.5:
            return -8.0
        hp_frac = _entity_hp(ally) / max_hp
        urgency = 1.30 if hp_frac < 0.30 else (0.95 if hp_frac < 0.50 else (0.55 if hp_frac < 0.72 else 0.18))
        conc_bonus = 3.0 if (_entity_concentration(ally) is not None and hp_frac < 0.55) else 0.0
        return min(exp_heal, missing) * urgency + conc_bonus

    def score_attack_dict_from(self, atk: dict, target: Any, origin: Tuple[int, int]) -> float:
        if self.is_masked(target) or _entity_dead(target) or id(target) not in self.pos_of:
            return -30.0
        tpos = self.pos_of[id(target)]
        dist_ft = chebyshev(origin, tpos) * self.feet_per_grid
        if dist_ft > atk["range_max"]:
            return -20.0
        if not _line_of_effect(self.bmap, origin, tpos):
            return -20.0

        sa = atk.get("save_attack")
        if sa:
            ab = str(sa.get("save", "wis")).lower() if isinstance(sa, dict) else str(sa[0]).lower()
            dc = int(sa.get("dc", 12)) if isinstance(sa, dict) else int(sa[1])
            p_fail = save_fail_prob(_entity_save_mod(target, ab), dc)
            val = 0.0
            thresh = atk.get("drop_to_zero_hp_lte")
            if thresh is not None and 0 < _entity_hp(target) <= int(thresh):
                val = p_fail * (_entity_hp(target) + self.threat.get(id(target), 6.0) * self.w.kill_mult)
                return val * (1.0 + self.focus_bonus.get(id(target), 0.0)) + (5.0 if atk["bonus_action"] else 0.0)
            if not atk["no_damage"]:
                m = _entity_damage_mult(target, atk["damage_type"])
                val += self.score_damage_to_enemy(
                    target, p_fail, p_fail * dice_mean(atk["damage"]) * m, dice_max(atk["damage"]) * m,
                    atk["damage_type"] == "radiant",
                )
            val += self._score_on_hit_riders(target, atk["on_hit"], p_fail)
            return val + (5.0 if atk["bonus_action"] else 0.0)

        adv = bool(getattr(self.actor, "reckless", False) and not atk["ranged"])
        adv = adv or _entity_hidden(self.actor) or _entity_invisible(self.actor)
        adv = adv or _entity_has_status(target, "paralyzed") or _entity_has_status(target, "stunned") or _entity_has_status(target, "restrained") or _entity_has_status(target, "unconscious")
        dis = _entity_poisoned(self.actor) or _entity_prone(self.actor) or _entity_has_status(target, "dodge") or _entity_invisible(target)
        if _entity_prone(target):
            if dist_ft <= 5:
                adv = True
            else:
                dis = True
        if atk["ranged"]:
            if dist_ft > atk["range"]:
                dis = True
            if any(_entity_conscious(e) and not _entity_incapacitated(e) and chebyshev(origin, self.pos_of[id(e)]) <= 1 for e in self.visible_enemies):
                dis = True
        mode = "normal" if (adv and dis) else ("advantage" if adv else ("disadvantage" if dis else "normal"))

        p_hit, p_crit = attack_probs(atk["to_hit"], _entity_ac(target), mode)
        if dist_ft <= 5 and (_entity_has_status(target, "unconscious") or _entity_has_status(target, "paralyzed")):
            p_crit = p_hit

        m = _entity_damage_mult(target, atk["damage_type"])
        base_hit = dice_mean(atk["damage"])
        crit_extra = dice_only_mean(atk["damage"]) if atk["damage"][1] > 0 else 0.0
        exp_dmg = (p_hit * base_hit + p_crit * crit_extra) * m
        max_dmg = dice_max(atk["damage"]) * m
        for ad_die, ad_dt in atk["additional"]:
            am = _entity_damage_mult(target, ad_dt)
            exp_dmg += (p_hit * dice_mean(ad_die) + p_crit * dice_only_mean(ad_die)) * am
            max_dmg += dice_max(ad_die) * am

        val = self.score_damage_to_enemy(target, p_hit, exp_dmg, max_dmg, atk["damage_type"] == "radiant" or p_crit > 0.5)
        val += self._score_on_hit_riders(target, atk["on_hit"], p_hit)
        if atk["bonus_action"]:
            val += 5.0
        # Never throw away your last weapon unless it likely kills the target.
        if atk["thrown"] and atk["npc_item_left"] is not None and atk["npc_item_left"] <= 1:
            if float(_entity_hp(target)) > exp_dmg * 1.15:
                val -= 14.0
        return val

    def _score_on_hit_riders(self, target: Any, riders: Sequence[Any], p_hit: float) -> float:
        if _entity_hp(target) <= 0:
            return 0.0
        bonus = 0.0
        threat = self.threat.get(id(target), 6.0)
        for oh in riders:
            if not isinstance(oh, dict):
                continue
            oid = str(oh.get("id", "")).lower()
            if oid == "save_condition":
                if _entity_has_status(target, "paralyzed"):
                    continue
                ab = str(oh.get("ability", "con")).lower()
                dc = int(oh.get("dc", 10))
                pf = save_fail_prob(_entity_save_mod(target, ab), dc)
                bonus += p_hit * pf * (threat * 1.45 + 6.0)
            elif oid == "frighten":
                bonus += p_hit * (threat * 0.55 + 2.5)
            elif oid == "prone" and not _entity_prone(target):
                bonus += p_hit * 3.8
            elif oid == "grapple":
                bonus += p_hit * 3.2
            elif oid == "curse":
                bonus += p_hit * 5.0
            elif oid == "strength_drain":
                strength = int(_call(target, "strength", 10) or 10)
                dv = (threat * 1.4 + 12.0) if strength <= 4 else (8.5 if strength <= 9 else (5.5 if strength <= 13 else 3.8))
                bonus += p_hit * dv
            elif oid == "life_drain":
                bonus += p_hit * 4.5
            elif oid == "charm":
                bonus += p_hit * max(4.0, float(oh.get("ai_value", 5.0)))
            elif oid == "push":
                bonus += p_hit * 1.2
        return bonus

    def best_free_attack_or_cantrip_from(self, origin: Tuple[int, int]) -> float:
        best = 0.0
        if _entity_action_count(self.actor, self.battle) > 0:
            for atk in _entity_attacks(self.actor):
                if not atk["available"]:
                    continue
                scale = self.action_attack_multiplier(atk["name"], bool(atk.get("save_attack") and atk["no_damage"]))
                for e in self.known_enemies:
                    if _entity_dead(e):
                        continue
                    v = self.score_attack_dict_from(atk, e, origin) * scale
                    if v > best:
                        best = v
            tier = cantrip_tier(_entity_level(self.actor))
            spell_atk = int(_call(self.actor, "spell_attack_bonus", 5) or 5)
            dc = int(_call(self.actor, "spell_save_dc", 13) or 13)
            for sp in _entity_spells(self.actor, self.battle):
                spec = {
                    "firebolt": (120, 5.5 * tier, "fire", None),
                    "eldritch_blast": (120, 5.5 * tier, "force", None),
                    "ray_of_frost": (60, 4.5 * tier, "cold", None),
                    "sorcerous_burst": (120, 4.8 * tier, "fire", None),
                    "starry_wisp": (60, 4.5 * tier, "radiant", None),
                    "sacred_flame": (60, 4.5 * tier, "radiant", "dex"),
                    "vicious_mockery": (60, 2.5 * tier, "psychic", "wis"),
                    "poison_spray": (30, 6.5 * tier, "poison", None),
                    "shocking_grasp": (5, 4.5 * tier, "lightning", None),
                }.get(sp)
                if spec is None:
                    continue
                rng_ft, mean_d, dt, save_ab = spec
                for e in self.known_enemies:
                    if _entity_dead(e):
                        continue
                    tpos = self.pos_of[id(e)]
                    if chebyshev(origin, tpos) * self.feet_per_grid > rng_ft or not _line_of_effect(self.bmap, origin, tpos):
                        continue
                    m = _entity_damage_mult(e, dt)
                    if save_ab:
                        p = save_fail_prob(_entity_save_mod(e, save_ab), dc)
                        exp = p * mean_d * m
                    else:
                        ph, pc = attack_probs(spell_atk, _entity_ac(e), "normal")
                        p, exp = ph, (ph + pc) * mean_d * m
                    v = self.score_damage_to_enemy(e, p, exp, mean_d * 1.8 * m, dt == "radiant")
                    if v > best:
                        best = v
        return best

    def path_oa_risk(self, path: Sequence[Tuple[int, int]]) -> float:
        if len(path) < 2 or _entity_has_status(self.actor, "disengage") or bool(getattr(self.actor, "flyby", False)):
            return 0.0
        # Use Natural20's exact opportunity-attack detector when available on a live Battle,
        # filtering to visible enemies only (fog-of-war honesty).
        provokers: List[Any] = []
        if self.battle is not None and self.bmap is not None and isinstance(self.actor, Entity):
            try:
                oa_list = retrieve_opportunity_attacks(self.actor, [list(p) for p in path], self.battle)
                for entry in oa_list:
                    opp = entry[0] if isinstance(entry, (list, tuple)) else getattr(entry, "source", entry)
                    if opp in self.visible_enemies and opp not in provokers:
                        provokers.append(opp)
            except Exception:
                provokers = []
        if not provokers:
            for e in self.visible_enemies:
                if not _entity_conscious(e) or _entity_incapacitated(e) or not _entity_has_reaction(e, self.battle) or _is_soft_cc(e):
                    continue
                reach_ft = self._melee_reach_ft(e)
                if reach_ft <= 0:
                    continue
                epos = self.pos_of[id(e)]
                if any(
                    chebyshev(path[i], epos) * self.feet_per_grid <= reach_ft < chebyshev(path[i + 1], epos) * self.feet_per_grid
                    for i in range(len(path) - 1)
                ):
                    provokers.append(e)

        risk = 0.0
        my_hp = float(max(1, _entity_hp(self.actor) + _entity_temp_hp(self.actor)))
        for e in provokers:
            melee = [a for a in _entity_attacks(e) if not a["ranged"] and not a["no_damage"]]
            oa = max(
                (attack_probs(a["to_hit"], _entity_ac(self.actor))[0] * dice_mean(a["damage"]) for a in melee),
                default=5.5,
            )
            if any(any(str(o.get("id", "")) == "save_condition" for o in a["on_hit"] if isinstance(o, dict)) for a in melee):
                oa += 8.0
            if any(any(str(o.get("id", "")) in ("strength_drain", "life_drain") for o in a["on_hit"] if isinstance(o, dict)) for a in melee):
                oa += 4.5
            if _entity_concentration(self.actor) is not None:
                oa += self.current_concentration_value() * 0.35
            risk += oa
        if risk > 0.0 and risk >= my_hp * 0.65:
            risk *= 1.6
        return risk

    def position_quality(self, pos: Tuple[int, int]) -> float:
        can_act = _entity_action_count(self.actor, self.battle) > 0
        q = 0.0

        any_loe = False
        has_standing_known = False
        has_loe_from_start = False
        full_blocked_ranged = 0
        ranged_threats = 0
        for e in self.known_enemies:
            if _entity_hp(e) > 0 and _entity_conscious(e) and (self.all_enemies_cc or not _is_soft_cc(e)):
                has_standing_known = True
                epos = self.pos_of[id(e)]
                loe = _line_of_effect(self.bmap, pos, epos)
                if loe:
                    any_loe = True
                if _line_of_effect(self.bmap, self.actor_pos, epos):
                    has_loe_from_start = True
                if any(a["ranged"] for a in _entity_attacks(e)) or _entity_has_slots(e):
                    ranged_threats += 1
                    if not loe:
                        full_blocked_ranged += 1

        if ranged_threats > 0 and not can_act and has_loe_from_start and full_blocked_ranged == ranged_threats:
            q += self.w.cover_three_quarters_val

        min_d = self.min_enemy_dist(pos)
        w_any = self.walk_dist_any_at(pos)
        w_focus = self.walk_dist_focus_at(pos)

        if not self.known_enemies:
            # Out-of-combat / blind search: progress smoothly toward investigation leads.
            if self.has_search_targets:
                q -= min(30, w_any) * self.w.approach_step_val
            if pos not in self.visited_locations:
                q += 0.25
        elif self.role in ("caster", "ranged"):
            if (can_act or not has_loe_from_start) and not any_loe and has_standing_known:
                q -= 7.0 + min(28, w_any) * self.w.approach_step_val
            else:
                if min_d <= 1:
                    q -= 4.2
                elif min_d == 2:
                    q -= 0.8
                elif 3 <= min_d and min_d * self.feet_per_grid <= self.preferred_range_ft:
                    q += min(4, min_d - 2) * self.w.kite_step_val
                elif min_d * self.feet_per_grid > self.preferred_range_ft:
                    q -= min(24, w_any) * 1.15
                if _entity_concentration(self.actor) is not None and min_d <= 1:
                    q -= 2.2
        elif self.role == "reach_melee":
            if min_d == 2 and any_loe:
                q += self.w.melee_engage_val * 1.35
            elif min_d == 1:
                q += self.w.melee_engage_val * 0.90
            else:
                q -= min(30, w_any) * self.w.approach_step_val
        else:
            if w_focus <= 1:
                q += self.w.melee_engage_val * 1.35
            elif w_any <= 1:
                q += self.w.melee_engage_val
            else:
                q -= (min(30, w_focus) * 0.70 + min(30, w_any) * 0.30) * self.w.approach_step_val

        if self.enemy_has_aoe_caster and self.standing_allies >= 3:
            adj_allies = sum(
                1 for a in self.allies
                if a is not self.actor and _entity_hp(a) > 0 and _entity_conscious(a)
                and chebyshev(self.pos_of[id(a)], pos) <= 1
            )
            if adj_allies >= 2:
                q -= (adj_allies - 1) * 1.15

        if self.downed_allies and _unit_can_touch_revive(self.actor, self.battle):
            d_down = min(chebyshev(pos, self.pos_of[id(a)]) for a in self.downed_allies)
            q += 12.0 if d_down <= 1 else -(d_down * 1.8)

        return q

    def score_move_path(self, path: Sequence[Tuple[int, int]], include_offense_preview: bool = True) -> float:
        if len(path) < 2:
            return -10.0
        dest = (int(path[-1][0]), int(path[-1][1]))
        if dest == self.actor_pos:
            return -10.0
        oa_pen = self.path_oa_risk(path) * self.w.oa_risk_mult
        pos_delta = self.position_quality(dest) - self.position_quality(self.actor_pos)
        step_tie = (len(path) - 1) * 0.04
        revisit_pen = 0.0
        if dest in self.recent_destinations:
            recency = len(self.recent_destinations) - self.recent_destinations.index(dest)
            revisit_pen = 1.5 + 0.4 * recency
        elif dest in self.visited_locations and not self.known_enemies:
            revisit_pen = 0.25

        can_act = _entity_action_count(self.actor, self.battle) > 0
        if can_act:
            v_now = self.best_now_action
            v_dest = self.best_free_attack_or_cantrip_from(dest) if include_offense_preview else 0.0
            if v_dest > v_now + 0.15 and v_dest >= 0.20:
                return v_dest * 0.97 + pos_delta * 0.45 - oa_pen - step_tie - revisit_pen
            if v_now >= 0.20:
                return (pos_delta - oa_pen) - v_now * 0.65 - 2.0 - revisit_pen
            return pos_delta - oa_pen - step_tie - revisit_pen

        if self.role == "melee" and self.min_enemy_dist(self.actor_pos) <= 1 and pos_delta < 2.2:
            return -4.0
        net = pos_delta - oa_pen - step_tie - revisit_pen
        return -2.0 if net < 0.35 else net

    def _score_attack_action(self, action: Any) -> float:
        target = getattr(action, "target", None)
        if target is None or self.is_masked(target) or _entity_dead(target):
            return -20.0
        if self._is_ally(target):
            return -25.0

        atk_name = str(getattr(action, "using", getattr(action, "attack_name", "")))
        atks = _entity_attacks(self.actor)
        atk = next((a for a in atks if a["name"] == atk_name), None)
        if atk is None and isinstance(getattr(action, "npc_action", None), dict):
            # Normalize single npc_action attached directly to the AttackAction.
            na = action.npc_action
            raw_die = na.get("damage_die") if na.get("damage_die") is not None else na.get("damage")
            d_c, d_s, d_m = parse_dice(raw_die or "1d6+2")
            if na.get("damage_mod") is not None and d_m == 0:
                d_m = int(na["damage_mod"])
            atk = {
                "name": str(na.get("name", atk_name)),
                "ranged": str(na.get("type", "")).lower() == "ranged_attack",
                "thrown": bool(na.get("thrown", False)),
                "range": int(na.get("range") or 5),
                "range_max": int(na.get("range_max") or na.get("range") or 5),
                "to_hit": int(na.get("attack") if na.get("attack") is not None else 4),
                "damage": (d_c, d_s, d_m),
                "damage_type": str(na.get("damage_type", "bludgeoning")).lower(),
                "additional": [],
                "on_hit": list(na.get("on_hit") or ()),
                "save_attack": na.get("save_attack"),
                "no_damage": bool(na.get("no_damage", False)),
                "bonus_action": bool(na.get("bonus_action", False)),
                "drop_to_zero_hp_lte": na.get("drop_to_zero_hp_lte"),
                "npc_item_left": na.get("npc_item_left"),
                "available": True,
            }

        if atk is not None:
            single = self.score_attack_dict_from(atk, target, self.actor_pos)
            if single <= 0.0:
                return single
            return single * self.action_attack_multiplier(atk["name"], bool(atk.get("save_attack") and atk["no_damage"]))

        # Live Natural20 PlayerCharacter AttackAction: compute exact tactical value from
        # Natural20's hit probability and average damage while preserving focus-fire,
        # overkill cap, kill bonus, concentration break, and soft-CC protection.
        if self.battle is not None and hasattr(action, "compute_hit_probability") and hasattr(action, "avg_damage"):
            try:
                p_hit = float(action.compute_hit_probability(self.battle))
                avg_d = float(action.avg_damage(self.battle))
                exp_dmg = max(0.0, p_hit * avg_d)
                max_dmg = max(avg_d * 1.75, 1.0)
                val = self.score_damage_to_enemy(target, p_hit, exp_dmg, max_dmg, False)
                return val * self.action_attack_multiplier(atk_name, False)
            except Exception:
                pass
        return 1.0

    def score_action(self, action: Any) -> float:
        kind = str(getattr(action, "action_type", getattr(action, "kind", ""))).lower()
        if kind in ("end_turn", "speak", "dismiss_summons"):
            return -10.0 if kind != "end_turn" else 0.0
        if kind == "stand":
            return 25.0
        if kind == "drop_grapple":
            return -5.0
        if isinstance(action, MoveAction) or kind in ("move", "move_steed"):
            raw_path = getattr(action, "move_path", None) or getattr(action, "path", None) or ()
            path = [(int(p[0]), int(p[1])) for p in raw_path]
            return self.score_move_path(path, True)
        if isinstance(action, AttackAction) or kind == "attack":
            return self._score_attack_action(action)
        if isinstance(action, SpellAction) or kind == "spell":
            return self._score_spell_action(action)

        if kind == "rage":
            return 130.0 if (not _entity_has_status(self.actor, "raging") and self.active_enemy_count > 0 and not self.cleanup_mode) else -10.0
        if kind == "innate_sorcery":
            return 128.0 if (not self.cleanup_mode and self.active_enemy_count > 0 and _entity_action_count(self.actor, self.battle) > 0) else -10.0
        if kind == "reckless_attack":
            melee_t = [e for e in self.visible_enemies if _entity_hp(e) > 0 and chebyshev(self.actor_pos, self.pos_of[id(e)]) <= 2]
            return 126.0 if melee_t and _entity_hp(self.actor) * 3 >= _entity_max_hp(self.actor) else -5.0
        if kind == "steady_aim":
            return 124.0 if (self.best_now_offense > 4.0 and not self.threatened_by_oa) else -4.0
        if kind == "action_surge":
            if _entity_action_count(self.actor, self.battle) > 0 or self.cleanup_mode or self.active_enemy_count == 0:
                return -10.0
            avail_sq = _entity_available_movement(self.actor, self.battle) // self.feet_per_grid
            rng_sq = max(1, self.preferred_range_ft // self.feet_per_grid)
            return 38.0 if self.walk_dist_any_at(self.actor_pos) <= avail_sq + rng_sq + 1 else -4.0
        if isinstance(action, SecondWindAction) or kind == "second_wind":
            fighter_lvl = int(getattr(self.actor, "fighter_level", _entity_level(self.actor)) or 1)
            mean = 5.5 + fighter_lvl
            missing = max(0.0, float(_entity_max_hp(self.actor) - _entity_hp(self.actor)))
            return (self.score_heal_ally(self.actor, mean) + 4.0) if (missing >= mean * 0.88 or _entity_hp(self.actor) * 2 <= _entity_max_hp(self.actor)) else -6.0
        if isinstance(action, UseItemAction) or kind == "use_item":
            item = getattr(action, "target_item", None)
            if getattr(item, "name", None) == "healing_potion":
                targets = _action_targets(action) or [self.actor]
                return max(self.score_heal_ally(t, 7.0) for t in targets) - 1.5
            return 0.0
        if isinstance(action, FirstAidAction) or kind in ("first_aid", "first_aid_bonus"):
            targets = _action_targets(action)
            if not targets:
                return -10.0
            tgt = targets[0]
            if not self._is_ally(tgt):
                return -15.0
            if (_entity_hp(tgt) <= 0 or _entity_has_status(tgt, "unconscious")) and not _entity_dead(tgt) and not _entity_has_status(tgt, "stable"):
                return 22.0 if kind == "first_aid_bonus" else 14.0
            return -10.0
        if isinstance(action, LayOnHandsAction) or kind == "lay_on_hands":
            tgt = getattr(action, "target", None)
            if tgt is None or not self._is_ally(tgt):
                return -10.0
            if getattr(action, "mode", None) == "cure":
                return 8.0 if getattr(action, "cure_targets", None) else -5.0
            amt = float(getattr(action, "heal_amt", getattr(action, "heal", getattr(action, "amount", 5))) or 5)
            return self.score_heal_ally(tgt, amt) + (22.0 if _entity_hp(tgt) <= 0 else -0.5)
        if kind == "turn_undead":
            dc = int(_call(self.actor, "spell_save_dc", 13) or 13)
            tot = sum(
                save_fail_prob(_entity_save_mod(e, "wis"), dc) * (self.threat.get(id(e), 6.0) * 1.4 + 4.0)
                for e in self.known_enemies
                if _entity_hp(e) > 0 and _entity_is_undead(e) and not _is_soft_cc(e)
                and chebyshev(self.actor_pos, self.pos_of[id(e)]) <= 6
            )
            return tot if tot > 10.0 else -6.0
        if isinstance(action, HelpAction) or kind == "help":
            targets = _action_targets(action)
            if not targets or not _entity_conscious(targets[0]):
                return -4.0
            return 2.5 if self._is_ally(targets[0]) else (1.8 if self.standing_allies >= 2 else -2.0)
        if isinstance(action, (ShoveAction, GrappleAction)) or kind in ("shove", "grapple"):
            tgt = getattr(action, "target", None)
            if tgt is None or not self._is_enemy(tgt) or self.is_masked(tgt):
                return -10.0
            if isinstance(action, ShoveAction) or kind == "shove":
                return 3.5 if (getattr(action, "knock_prone", False) and not _entity_prone(tgt)) else 1.5
            return 3.0 if not _entity_has_status(tgt, "grappled") else -2.0
        if kind == "interact":
            tgt = getattr(action, "target", None)
            if isinstance(tgt, (DoorObject, TrapDoor)):
                act_name = _call(action, "object_action_name", None)
                if act_name in ("open", "unlock", "lockpick"):
                    return 6.0 if not self.known_enemies else 0.5
            return -2.0 if self.known_enemies else 0.2
        if kind == "look":
            return 1.5 if not self.known_enemies else -1.0
        if kind in ("summon_creatures", "npc_area_ability"):
            if hasattr(action, "ai_value"):
                try:
                    return float(action.ai_value(self.battle, len(self.known_enemies))) * 2.5
                except Exception:
                    pass
            return 8.0 if self.active_enemy_count > 0 else -4.0
        if kind in ("post_attack_teleport", "break_free"):
            if hasattr(action, "ai_value"):
                try:
                    return float(action.ai_value(self.battle)) * 2.5
                except Exception:
                    pass
            return 5.0
        if kind in ("dash", "dash_bonus", "adrenaline_rush"):
            w_any = self.walk_dist_any_at(self.actor_pos)
            avail_sq = _entity_available_movement(self.actor, self.battle) // self.feet_per_grid
            rng_sq = max(1, self.preferred_range_ft // self.feet_per_grid)
            any_loe = any(
                _entity_hp(e) > 0 and _entity_conscious(e) and _line_of_effect(self.bmap, self.actor_pos, self.pos_of[id(e)])
                for e in self.known_enemies
            )
            no_act = self.best_now_action < 2.0 and not self.reachable_offense_exists
            if no_act and self.known_enemies and (w_any > avail_sq + rng_sq or not any_loe):
                return 18.0 if kind != "dash" else 13.5
            return -4.0
        if kind in ("disengage", "disengage_bonus"):
            if kind == "disengage_bonus":
                return 13.5 if (self.threatened_by_oa and _entity_available_movement(self.actor, self.battle) >= 10 and self.role in ("caster", "ranged")) else -4.0
            squishy = self.role in ("caster", "ranged") and _entity_ac(self.actor) <= 16
            if self.standing_allies >= 2 and self.threatened_by_oa and _entity_available_movement(self.actor, self.battle) >= 10 and squishy and self.best_now_action < 4.0:
                return 4.5
            return -8.0
        if kind in ("dodge", "dodge_bonus"):
            if self.active_enemy_count > 0 and self.min_enemy_dist(self.actor_pos) <= 4:
                if _entity_concentration(self.actor) is not None and self.standing_allies >= 2 and self.current_concentration_value() >= 8.0 and _entity_hp(self.actor) * 5 < _entity_max_hp(self.actor) * 2 and self.best_now_action < 2.0:
                    return 2.8
                if self.best_now_action <= 0.05 and not self.reachable_offense_exists:
                    return 0.45
                return -3.0
            return -4.0
        if kind in ("hide", "hide_bonus"):
            if not _entity_hidden(self.actor) and self.active_enemy_count > 0:
                # Respect Natural20's hide legality check so we don't waste actions in plain sight.
                if self.bmap is not None and self.battle is not None and hasattr(self.bmap, "can_hide"):
                    try:
                        ruleset = getattr(getattr(self.actor, "session", None), "ruleset", None)
                        if ruleset is not None and getattr(ruleset, "name", "") == "5e-2024":
                            can_h, _ = self.bmap.can_hide(self.actor, None, self.battle)
                            if not can_h:
                                return -6.0
                        else:
                            if any(_can_see(self.bmap, self.battle, e, self.actor) for e in self.visible_enemies if _entity_conscious(e)):
                                return -6.0
                    except Exception:
                        pass
                return 8.5 if kind == "hide_bonus" else 3.5
            return -10.0
        return 0.5

    def _score_spell_action(self, action: Any) -> float:
        sp = _spell_short_name(action)
        lvl = int(getattr(action, "at_level", getattr(action, "level", 1)) or 0)
        free = bool(getattr(action, "free", False))
        targets = _action_targets(action)
        slot_pen = 0.0 if (free or lvl == 0) else self.slot_cost(lvl)
        conc_pen = self.current_concentration_value() if sp in _CONCENTRATION_SPELLS else 0.0
        dc = int(_call(self.actor, "spell_save_dc", 13) or 13)
        spell_atk = int(_call(self.actor, "spell_attack_bonus", 5) or 5)
        tier = cantrip_tier(_entity_level(self.actor))

        raw: Optional[float] = None
        if sp == "revivify":
            return 45.0
        elif sp in ("healing_word", "cure_wounds", "mass_healing_word"):
            if not targets:
                return -20.0
            mean = (max(1, lvl) * (5.0 if "healing_word" in sp else 9.0)) + 3.0
            if sp == "mass_healing_word":
                raw = sum(
                    self.score_heal_ally(t, mean) + (25.0 if _entity_hp(t) <= 0 else 0.0)
                    for t in targets if self._is_ally(t)
                )
            else:
                tgt = targets[0]
                if not self._is_ally(tgt):
                    return -25.0
                if sp == "healing_word":
                    raw = self.score_heal_ally(tgt, mean) + (25.0 if _entity_hp(tgt) <= 0 else 0.0)
                else:
                    if _entity_hp(tgt) > 0 and _entity_hp(tgt) * 5 >= _entity_max_hp(tgt) * 2 and self.known_enemies:
                        raw = self.score_heal_ally(tgt, mean) * 0.45 - 2.0
                    else:
                        raw = self.score_heal_ally(tgt, mean)
        elif sp == "bless":
            good = sum(
                1 for t in targets
                if self._is_ally(t) and _entity_hp(t) > 0 and _entity_conscious(t) and not _entity_has_status(t, "bless")
            )
            raw = -10.0 if (good == 0 or self.cleanup_mode) else (good * 7.8 * (1.40 if self.round_num <= 1 else 0.85))
        elif sp == "protection_from_evil_and_good":
            pfeg = sum(1 for e in self.known_enemies if _entity_hp(e) > 0 and not _is_soft_cc(e) and (_entity_is_undead(e) or bool(getattr(e, "fey", False))))
            raw = 15.5 if pfeg >= 2 else (10.5 if pfeg == 1 else -10.0)
        elif sp == "invisibility":
            tgt = targets[0] if targets else self.actor
            if _entity_invisible(tgt) or self.cleanup_mode or self.active_enemy_count == 0:
                raw = -25.0
            elif tgt is self.actor and self.best_now_offense < 3.5 and self.min_enemy_dist(self.actor_pos) >= 2:
                raw = 10.5
            else:
                raw = -8.0
        elif sp in ("hex", "hunters_mark"):
            if not targets or self.is_masked(targets[0]) or _entity_hp(targets[0]) <= 0 or self.cleanup_mode:
                return -15.0
            raw = 7.5 + self.focus_bonus.get(id(targets[0]), 0.0) * 10.0 + (115.0 if _entity_action_count(self.actor, self.battle) > 0 else 0.0)
        elif sp == "magic_missile":
            tot = 0.0
            for t in targets:
                if not self.is_masked(t) and not _entity_dead(t) and self._is_enemy(t):
                    m = _entity_damage_mult(t, "force")
                    tot += self.score_damage_to_enemy(t, 1.0, 3.5 * m, 5.0 * m, False)
            raw = tot
        elif sp in ("guiding_bolt", "chromatic_orb", "firebolt", "eldritch_blast", "ray_of_frost", "sacred_flame", "vicious_mockery"):
            if not targets or self.is_masked(targets[0]) or _entity_dead(targets[0]) or not self._is_enemy(targets[0]):
                return -20.0
            t = targets[0]
            dmg_map = {
                "guiding_bolt": ((3 + max(1, lvl)) * 3.5, "radiant", None, 3.2),
                "chromatic_orb": ((2 + max(1, lvl)) * 4.5, "thunder", None, 0.0),
                "firebolt": (5.5 * tier, "fire", None, 0.0),
                "eldritch_blast": (5.5 * tier, "force", None, 0.0),
                "ray_of_frost": (4.5 * tier, "cold", None, 1.4),
                "sacred_flame": (4.5 * tier, "radiant", "dex", 0.0),
                "vicious_mockery": (2.5 * tier, "psychic", "wis", 3.0),
            }
            mean_d, dt, save_ab, rider = dmg_map[sp]
            m = _entity_damage_mult(t, dt)
            if save_ab:
                p = save_fail_prob(_entity_save_mod(t, save_ab), dc)
                raw = self.score_damage_to_enemy(t, p, p * mean_d * m, mean_d * 1.8 * m, dt == "radiant") + p * rider
            else:
                ph, pc = attack_probs(spell_atk, _entity_ac(t))
                raw = self.score_damage_to_enemy(t, ph, (ph + pc) * mean_d * m, mean_d * 1.8 * m, dt == "radiant") + ph * rider
            if lvl >= 1 and not free and _entity_hp(t) > 0:
                ehp = float(_entity_hp(t) + _entity_temp_hp(t))
                if mean_d * m > ehp * 1.75 and ehp <= 8.0:
                    raw -= (mean_d * m - ehp) * 0.35
        elif sp in ("fireball", "shatter", "burning_hands", "thunderwave", "acid_splash"):
            pt = getattr(action, "point", getattr(action, "target_pos", None))
            if pt is None and isinstance(getattr(action, "target", None), (list, tuple)):
                t_raw = action.target
                if len(t_raw) == 2 and all(isinstance(v, (int, float)) for v in t_raw):
                    pt = t_raw
            if pt is None:
                return -20.0
            center = (int(pt[0]), int(pt[1]))
            rad = 4 if sp == "fireball" else (2 if sp == "shatter" else 1)
            mean_d = 28.0 if sp == "fireball" else (13.5 if sp == "shatter" else (10.5 if sp == "burning_hands" else 9.0))
            ab = "con" if sp in ("shatter", "thunderwave") else "dex"
            dt = "fire" if sp in ("fireball", "burning_hands") else ("thunder" if sp in ("shatter", "thunderwave") else "acid")
            half = sp != "acid_splash"
            tot, hits = 0.0, 0
            for e in self.known_enemies:
                if chebyshev(self.pos_of[id(e)], center) <= rad and _line_of_effect(self.bmap, center, self.pos_of[id(e)]):
                    pf = save_fail_prob(_entity_save_mod(e, ab), dc)
                    m = _entity_damage_mult(e, dt)
                    exp = ((pf + (1.0 - pf) * 0.5) if half else pf) * mean_d * m
                    tot += self.score_damage_to_enemy(e, 1.0 if half else pf, exp, mean_d * 1.8 * m, False)
                    hits += 1
            if hits == 0:
                return -20.0
            for a in self.allies:
                if chebyshev(self.pos_of[id(a)], center) <= rad and _line_of_effect(self.bmap, center, self.pos_of[id(a)]):
                    pf = save_fail_prob(_entity_save_mod(a, ab), dc)
                    m = _entity_damage_mult(a, dt)
                    exp = ((pf + (1.0 - pf) * 0.5) if half else pf) * mean_d * m
                    tot += self.score_damage_to_ally(a, 1.0 if half else pf, exp)
            raw = tot
        elif sp in ("hold_person", "command"):
            tot = 0.0
            for t in targets:
                if not self.is_masked(t) and _entity_hp(t) > 0 and self._is_enemy(t) and not _is_soft_cc(t):
                    pf = save_fail_prob(_entity_save_mod(t, "wis"), dc)
                    mult = 2.1 if sp == "hold_person" else 1.15
                    tot += pf * (self.threat.get(id(t), 6.0) * mult + (7.0 if sp == "hold_person" else 3.5))
            raw = tot
        elif sp in ("hypnotic_pattern", "sleep", "entangle", "faerie_fire"):
            pt = getattr(action, "point", getattr(action, "target_pos", None))
            if pt is None:
                return -20.0
            center = (int(pt[0]), int(pt[1]))
            rad = 3 if sp == "hypnotic_pattern" else (1 if sp == "sleep" else 2)
            ab = "str" if sp == "entangle" else ("dex" if sp == "faerie_fire" else "wis")
            tot = 0.0
            for e in self.known_enemies:
                if _entity_hp(e) > 0 and not _is_soft_cc(e) and chebyshev(self.pos_of[id(e)], center) <= rad:
                    pf = save_fail_prob(_entity_save_mod(e, ab), dc)
                    tot += pf * (self.threat.get(id(e), 6.0) * 1.45 + 4.5)
            for a in self.allies:
                if _entity_hp(a) > 0 and chebyshev(self.pos_of[id(a)], center) <= rad:
                    pf = save_fail_prob(_entity_save_mod(a, ab), dc)
                    tot -= pf * (self.threat.get(id(a), 6.0) * 1.8 + 4.0)
            raw = tot
        elif sp == "mage_armor":
            tot = 0.0
            for t in targets:
                if not self._is_ally(t):
                    continue
                if _call(t, "wearing_armor", False) or _call(t, "has_spell_effect", False, "mage_armor"):
                    continue
                gain = (13 + _entity_save_mod(t, "dex")) - _entity_ac(t)
                if gain > 0:
                    tot += 1.5 * gain
            raw = tot if tot > 0 else -10.0

        # Fallback for any other Natural20 SpellAction using its built-in damage/heal estimate.
        if raw is None and self.battle is not None and hasattr(action, "avg_damage"):
            try:
                avg_d = float(action.avg_damage(self.battle))
                if avg_d < 0 and targets:
                    per_t = -avg_d / len(targets)
                    raw = sum(self.score_heal_ally(t, per_t) for t in targets if self._is_ally(t))
                elif avg_d > 0 and targets:
                    p_hit = float(action.compute_hit_probability(self.battle)) if hasattr(action, "compute_hit_probability") else 0.65
                    raw = sum(
                        self.score_damage_to_enemy(t, p_hit, p_hit * avg_d, avg_d * 1.75, False)
                        for t in targets if self._is_enemy(t) and not self.is_masked(t)
                    )
                else:
                    raw = 1.0
            except Exception:
                raw = 1.0

        return (raw if raw is not None else 1.0) - slot_pen - conc_pen


def choose_tactical_action(
    actor: Any,
    all_units: Sequence[Any],
    candidates: Sequence[Any],
    battle: Any = None,
    bmap: Any = None,
    profile: str = "tactical_preview",
    policy_seed: int = 0x544143544943414C,
    weights: TacticalWeights = TacticalWeights(),
    round_num: int = 0,
    investigate_locations: Optional[Sequence[Tuple[int, int]]] = None,
    recent_destinations: Sequence[Tuple[int, int]] = (),
    visited_locations: Optional[dict] = None,
) -> Tuple[int, List[float]]:
    """Run 3-pass tactical evaluation over ``candidates`` and return ``(best_idx, scores)``."""
    if not candidates:
        return (0, [])
    view = TacticalView(
        actor,
        all_units,
        battle,
        bmap,
        weights=weights,
        round_num=round_num,
        investigate_locations=investigate_locations,
        recent_destinations=recent_destinations,
        visited_locations=visited_locations,
    )
    scores = [0.0] * len(candidates)

    def _kind(a: Any) -> str:
        return str(getattr(a, "action_type", getattr(a, "kind", ""))).lower()

    def _is_setup_only(a: Any) -> bool:
        k = _kind(a)
        if k in _PRE_ACTION_SETUP_KINDS:
            return True
        if k == "spell":
            return _spell_short_name(a) in _PRE_ACTION_SETUP_SPELLS
        return False

    # Pass 1: immediate combat/utility actions establish `best_now_action`.
    best_now = view.best_now_offense
    for i, a in enumerate(candidates):
        if _kind(a) not in _DEFERRED_META_KINDS:
            s = view.score_action(a)
            s = s if math.isfinite(s) else -1e6
            scores[i] = s
            if not _is_setup_only(a) and s > best_now:
                best_now = s
    view.best_now_action = best_now

    # Pass 2: moves + reachable offense detection.
    can_act = _entity_action_count(actor, battle) > 0
    reachable_offense = False
    for i, a in enumerate(candidates):
        k = _kind(a)
        if isinstance(a, MoveAction) or k in ("move", "move_steed"):
            raw_path = getattr(a, "move_path", None) or getattr(a, "path", None) or ()
            path = [(int(p[0]), int(p[1])) for p in raw_path]
            if can_act and not reachable_offense and len(path) >= 2 and path[-1] != view.actor_pos:
                if view.best_free_attack_or_cantrip_from(path[-1]) >= 0.20:
                    reachable_offense = True
            s = view.score_move_path(path, True)
            scores[i] = s if math.isfinite(s) else -1e6
    view.reachable_offense_exists = reachable_offense

    # Pass 3: deferred mobility/defensive actions with exact `best_now_action` & `reachable_offense_exists`.
    for i, a in enumerate(candidates):
        k = _kind(a)
        if k in _DEFERRED_META_KINDS and not isinstance(a, MoveAction) and k not in ("move", "move_steed"):
            s = view.score_action(a)
            scores[i] = s if math.isfinite(s) else -1e6

    # Story profile: seeded near-tie softening.
    if profile == "story":
        max_s = max(scores)
        temp = 1.6
        wts = [math.exp((s - max_s) / temp) if s >= max_s - 2.5 else 0.0 for s in scores]
        total_w = sum(wts)
        if total_w > 0.0:
            r = splitmix64(policy_seed ^ (round_num << 32) ^ len(candidates))
            u = ((r >> 11) / float(1 << 53)) * total_w
            acc = 0.0
            for i, wt in enumerate(wts):
                acc += wt
                if wt > 0.0 and u < acc:
                    return (i, scores)

    # Deterministic argmax with seeded tie-breaking.
    best_idx = 0
    best_s = scores[0]
    for i in range(1, len(scores)):
        s = scores[i]
        if s > best_s + 1e-9:
            best_s = s
            best_idx = i
        elif abs(s - best_s) <= 1e-9:
            h_new = splitmix64(policy_seed ^ ((i * 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF))
            h_old = splitmix64(policy_seed ^ ((best_idx * 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF))
            if h_new > h_old:
                best_idx = i
    return (best_idx, scores)


# ---------------------------------------------------------------------------
# Drop-in Natural20 `TacticalController`
# ---------------------------------------------------------------------------

class TacticalController(GenericController):
    """Optional tactical AI controller for Natural20.

    Drop-in replacement for :class:`GenericController` with three difficulty
    profiles: ``"story"``, ``"standard"``, and ``"tactical_preview"`` (default).
    """

    POLICY_ID = "tactical@1"

    def __init__(
        self,
        session,
        valid_move_types=None,
        profile: str = "tactical_preview",
        weights: TacticalWeights = TacticalWeights(),
        policy_seed: int = 0x544143544943414C,
    ) -> None:
        if profile not in PROFILES:
            raise ValueError(f"Unknown profile {profile!r}; expected one of {PROFILES}")
        super().__init__(session, valid_move_types=valid_move_types)
        self.profile = profile
        self.weights = weights
        self.policy_seed = int(policy_seed)

    def to_dict(self):
        data = super().to_dict()
        data["profile"] = self.profile
        data["policy_seed"] = self.policy_seed
        return data

    @staticmethod
    def from_dict(data):
        controller = TacticalController(
            data["session"],
            profile=data.get("profile", "tactical_preview"),
            policy_seed=data.get("policy_seed", 0x544143544943414C),
        )
        controller.state = data.get("state") or {}
        return controller

    def _sort_actions_with_scores(self, entity: Entity, battle, available_actions):
        if not available_actions:
            return []

        bmap = battle.map_for(entity) if hasattr(battle, "map_for") else None
        # Refresh Natural20 observation/investigation memory (including heard enemies).
        self._get_enemy_positions(battle, entity)
        battle_data = self._battle_data(battle, entity)
        investigate_location = battle_data.get("investigate_location", {})
        recent_destinations = battle_data.get("recent_destinations", [])
        visited_location = battle_data.get("visited_location", {})

        entities_obj = getattr(battle, "entities", ())
        all_units = list(entities_obj.keys()) if hasattr(entities_obj, "keys") else list(entities_obj)
        round_num = int(getattr(battle, "round", 0) or 0)
        seed = self.policy_seed ^ (round_num << 32) ^ (len(available_actions) << 8)

        best_idx, scores = choose_tactical_action(
            entity,
            all_units,
            available_actions,
            battle=battle,
            bmap=bmap,
            profile=self.profile,
            policy_seed=seed,
            weights=self.weights,
            round_num=round_num,
            investigate_locations=list(investigate_location.keys()),
            recent_destinations=recent_destinations,
            visited_locations=visited_location,
        )

        # Keep the chosen action first (important for the stochastic "story" profile),
        # with the remaining actions sorted by descending tactical score.
        order = [best_idx] + sorted(
            (i for i in range(len(available_actions)) if i != best_idx),
            key=lambda i: scores[i],
            reverse=True,
        )
        sorted_actions = [(available_actions[i], scores[i]) for i in order]

        if self.explain:
            self.last_explanation = [
                _choice_summary(action, score) for action, score in sorted_actions[:3]
            ]
        for k in list(investigate_location.keys()):
            investigate_location[k]["age"] = investigate_location[k].get("age", 0) + 1
        return sorted_actions
