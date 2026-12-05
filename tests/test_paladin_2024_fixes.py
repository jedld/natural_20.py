"""Issue #16/#17 5e-2024 paladin fixes:

- Spellcasting at level 1 (SRD 5.2.1 Paladin Features table): two 1st-level
  slots at L1 (2014 keeps zero).
- Paladin's Smite at level 2: Divine Smite always prepared + one slot-less
  cast per Long Rest (paid by the ``paladins_smite`` pool).
- Lay On Hands is a Bonus Action (2014: an Action).
- Spell catalogue metadata overlays: Divine Favor (no Concentration,
  Transmutation), Lesser Restoration (Bonus Action), Protection from Evil
  and Good (Touch, consumed holy water — both editions), Bless (holy symbol
  material component — both editions).
"""

import shutil
import yaml
from pathlib import Path

from natural20.actions.lay_on_hands_action import LayOnHandsAction
from natural20.battle import Battle
from natural20.entity_class.paladin import DivineSmiteEffect
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.npc import Npc
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.utils.class_mechanics import free_cast_pool_for
from natural20.yaml_loader import load_campaign_yaml

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _campaign(tmp_path, ruleset):
    """Fixture campaign switched to ``ruleset`` with the local char-class and
    spell shadows removed so the bundled SRD catalogues (and the 5e-2024
    overlays) load exactly as a real campaign would."""
    dest = tmp_path / f"campaign-{ruleset}"
    shutil.copytree(FIXTURES, dest,
                    ignore=shutil.ignore_patterns("tmp", "__pycache__", "*.pyc"))
    game_path = dest / "game.yml"
    with game_path.open("r", encoding="utf-8") as fh:
        game = yaml.safe_load(fh) or {}
    game["ruleset"] = ruleset
    with game_path.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(game, fh)
    for shadow in (dest / "items" / "spells.yml", dest / "char_classes" / "paladin.yml"):
        if shadow.is_file():
            shadow.unlink()
    return dest


def _session(tmp_path, ruleset):
    return Session(str(_campaign(tmp_path, ruleset)), event_manager=EventManager())


def _paladin(session, level):
    """Load goliath_paladin.yml re-levelled to ``level`` (a fresh load, so
    the class initializers run exactly once)."""
    root = Path(session.root_path)
    src = (root / "characters" / "goliath_paladin.yml")
    if not src.is_file():
        src = root / "goliath_paladin.yml"
    with src.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    data["classes"] = {"paladin": level}
    data["level"] = level
    dest = root / f"goliath_paladin_l{level}.yml"
    with dest.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh)
    return PlayerCharacter.load(session, dest.name)


# ---------- spell slot table ----------

def test_level1_2024_paladin_has_two_slots(tmp_path):
    paladin = _paladin(_session(tmp_path, "5e-2024"), 1)
    slots = paladin.reset_paladin_spell_slots()
    assert slots.get(1) == 2
    assert paladin.max_slots_for_paladin(1) == 2
    assert paladin.max_slots_for_paladin(2) == 0


def test_level1_2014_paladin_has_no_slots(tmp_path):
    paladin = _paladin(_session(tmp_path, "5e-2014"), 1)
    slots = paladin.reset_paladin_spell_slots()
    assert slots.get(1) == 0
    # and both editions still agree from level 2 up
    paladin.paladin_level = 3
    assert paladin.max_slots_for_paladin(1) == 3


# ---------- Paladin's Smite (L2) ----------

def test_paladins_smite_feature_pool_and_always_prepared(tmp_path):
    session = _session(tmp_path, "5e-2024")
    paladin = _paladin(session, 2)
    assert paladin.class_feature("paladins_smite")
    pool = paladin.get_resource("paladins_smite")
    assert pool is not None and pool.current == 1
    assert "divine_smite" in paladin.prepared_spells()
    assert free_cast_pool_for(paladin, "divine_smite") == "paladins_smite"


def test_level1_2024_paladin_has_no_paladins_smite(tmp_path):
    paladin = _paladin(_session(tmp_path, "5e-2024"), 1)
    assert not paladin.class_feature("paladins_smite")
    assert paladin.get_resource("paladins_smite") is None


def test_free_smite_pays_the_pool_not_a_slot(tmp_path):
    session = _session(tmp_path, "5e-2024")
    paladin = _paladin(session, 2)
    battle_map = Map(session, "open_arena")
    battle = Battle(session, battle_map)
    foe = Npc.load(session, "npcs/skeleton.yml")
    battle.add(paladin, "a", position=(1, 1), token="P")
    battle.add(foe, "b", position=(2, 1), token="S")
    battle.start(combat_order=[paladin, foe])
    paladin.reset_turn(battle)

    effect = DivineSmiteEffect(paladin)
    hit = {"hit?": True, "battle": battle, "target": foe, "weapon": "longsword",
           "attack_roll": None}
    spell_details = session.load_spell("divine_smite")
    slots_before = paladin.spell_slots["paladin"][1]

    action = effect._build_action(paladin, foe, 0, spell_details, hit,
                                  as_bonus_action=True,
                                  free_cast_pool="paladins_smite")
    assert "Free" in action.label()
    action.resolve(session, battle_map, {"battle": battle})

    assert paladin.get_resource("paladins_smite").current == 0
    assert paladin.spell_slots["paladin"][1] == slots_before
    # Spent: the free option is gone until the next Long Rest.
    assert free_cast_pool_for(paladin, "divine_smite") is None


# ---------- Lay On Hands action cost ----------

def test_lay_on_hands_bonus_action_in_2024(tmp_path):
    session = _session(tmp_path, "5e-2024")
    paladin = _paladin(session, 2)
    battle_map = Map(session, "open_arena")
    battle = Battle(session, battle_map)
    ally = PlayerCharacter.load(session, "human_bard.yml")
    battle.add(paladin, "a", position=(1, 1), token="P")
    battle.add(ally, "a", position=(2, 1), token="A")
    battle.start(combat_order=[paladin, ally])
    paladin.reset_turn(battle)
    ally.take_damage(5, battle=battle)

    assert LayOnHandsAction.can(paladin, battle)
    action = LayOnHandsAction(session, paladin, "lay_on_hands")
    action.target = ally
    action.mode = "heal"
    action.heal_amt = 5
    action.resolve(session, battle_map, {"battle": battle})
    battle.commit(action)

    state = battle.entity_state_for(paladin)
    assert state["bonus_action"] == 0
    assert state["action"] == 1


def test_lay_on_hands_spends_the_action_in_2014(tmp_path):
    session = _session(tmp_path, "5e-2014")
    paladin = _paladin(session, 2)
    battle_map = Map(session, "open_arena")
    battle = Battle(session, battle_map)
    ally = PlayerCharacter.load(session, "human_bard.yml")
    battle.add(paladin, "a", position=(1, 1), token="P")
    battle.add(ally, "a", position=(2, 1), token="A")
    battle.start(combat_order=[paladin, ally])
    paladin.reset_turn(battle)
    ally.take_damage(5, battle=battle)

    action = LayOnHandsAction(session, paladin, "lay_on_hands")
    action.target = ally
    action.mode = "heal"
    action.heal_amt = 5
    action.resolve(session, battle_map, {"battle": battle})
    battle.commit(action)

    state = battle.entity_state_for(paladin)
    assert state["action"] == 0


# ---------- spell catalogue metadata (SRD overlays) ----------

def _spells(tmp_path, ruleset):
    root = _campaign(tmp_path, ruleset)
    return load_campaign_yaml(root, "items", "spells")


def test_divine_favor_2024_drops_concentration(tmp_path):
    spells_2024 = _spells(tmp_path, "5e-2024")
    favor = spells_2024["divine_favor"]
    assert favor.get("concentration") is False
    assert favor.get("school") == "transmutation"

    spells_2014 = _spells(tmp_path, "5e-2014")
    assert spells_2014["divine_favor"].get("concentration") is True


def test_lesser_restoration_bonus_action_only_in_2024(tmp_path):
    assert _spells(tmp_path, "5e-2024")["lesser_restoration"].get("casting_time") == "1:bonus_action"
    assert _spells(tmp_path, "5e-2014")["lesser_restoration"].get("casting_time") == "1:action"


def test_pfeg_touch_range_and_consumed_holy_water_both_editions(tmp_path):
    for ruleset in ("5e-2024", "5e-2014"):
        pfeg = _spells(tmp_path, ruleset)["protection_from_evil_and_good"]
        assert pfeg.get("range") == "touch"
        assert {"item": "holy_water", "qty": 1} in (pfeg.get("consumed_materials") or [])


def test_bless_lists_holy_symbol_material(tmp_path):
    for ruleset in ("5e-2024", "5e-2014"):
        bless = _spells(tmp_path, ruleset)["bless"]
        assert "material" in (bless.get("components") or [])
