"""Shield's trigger is any hit (SRD 5.2.1 p. 161): "Reaction, which you take
when you are hit by an attack roll ... Until the start of your next turn, you
have a +5 bonus to AC, including against the triggering attack".

A human caster is offered Shield on every hit, also on a natural 20 or a hit
the +5 cannot turn into a miss: the bonus still guards against the attacks
that follow. The ``blocks_attack`` preview tells the player which case it
is. The AI keeps its near-miss window.
"""
import random
from types import SimpleNamespace

from natural20.battle import Battle
from natural20.die_roll import DieRoll
from natural20.event_manager import EventManager
from natural20.generic_controller import GenericController
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.spell.shield_spell import ShieldSpell


class HumanController:
    """A player's client: answers the reaction prompt, records the offers."""

    def __init__(self, take=True):
        self.user = None
        self.take = take
        self.offers = []

    def select_reaction(self, entity, battle, map, valid_actions, event):
        self.offers.append(event)
        return valid_actions[0] if self.take else None

    def select_action(self, battle, entity, valid_actions):
        return valid_actions[0] if self.take else None

    def move_for(self, entity, battle):
        return None


class AlwaysShieldAI(GenericController):
    def select_reaction(self, entity, battle, map, valid_actions, event):
        return valid_actions[0]

    def select_action(self, battle, entity, valid_actions):
        return valid_actions[0]


def _setup(controller_factory):
    random.seed(11)
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    bmap = Map(session, "battle_sim_objects")
    battle = Battle(session, bmap)
    mage = PlayerCharacter.load(session, "high_elf_mage.yml")
    bmap.add(mage, 5, 5)
    battle.add(mage, "a", add_to_initiative=True)
    skeleton = session.npc("skeleton")
    battle.add(skeleton, "b", add_to_initiative=True)
    battle.start(combat_order=[skeleton, mage])
    mage.reset_turn(battle)
    controller = controller_factory(session)
    battle.set_controller_for(mage, controller)
    return battle, mage, skeleton, controller


def _react(battle, mage, skeleton, roll):
    """The Shield window of one attack roll; a cast lands as the commit would."""
    prompt = SimpleNamespace(has_async_reaction_for_source=lambda entity, kind: False)
    items, force_miss = ShieldSpell.after_attack_roll(
        battle, mage, skeleton, roll, mage.armor_class(), opts={"original_action": prompt})
    for item in items:
        ShieldSpell.apply(battle, item, battle.session)
    return [items, force_miss]


def test_human_is_offered_shield_on_a_natural_20():
    battle, mage, skeleton, human = _setup(lambda s: HumanController())
    ac = mage.armor_class()
    slots = mage.spell_slots_count(1, "wizard")

    items, force_miss = _react(battle, mage, skeleton, DieRoll([20], ac - 20))

    assert len(human.offers) == 1 and human.offers[0]["blocks_attack"] is False
    assert items and force_miss is False  # the natural 20 still hits ...
    assert mage.spell_slots_count(1, "wizard") == slots - 1
    assert ShieldSpell.is_active_on(mage)
    assert mage.armor_class() == ac + 5  # ... and the +5 guards the next attacks


def test_human_is_offered_shield_on_a_hit_beyond_the_window():
    battle, mage, skeleton, human = _setup(lambda s: HumanController())
    ac = mage.armor_class()

    items, force_miss = _react(battle, mage, skeleton, DieRoll([15], ac - 15 + 7))  # AC + 7

    assert len(human.offers) == 1 and human.offers[0]["blocks_attack"] is False
    assert items and force_miss is False
    assert ShieldSpell.is_active_on(mage)


def test_human_may_decline_and_keeps_the_slot():
    battle, mage, skeleton, human = _setup(lambda s: HumanController(take=False))
    slots = mage.spell_slots_count(1, "wizard")
    ac = mage.armor_class()

    items, force_miss = _react(battle, mage, skeleton, DieRoll([15], ac - 15 + 7))

    assert len(human.offers) == 1
    assert items == [] and force_miss is False
    assert mage.spell_slots_count(1, "wizard") == slots
    assert not ShieldSpell.is_active_on(mage)


def test_a_near_miss_preview_says_shield_blocks_it():
    battle, mage, skeleton, human = _setup(lambda s: HumanController())
    ac = mage.armor_class()

    items, force_miss = _react(battle, mage, skeleton, DieRoll([10], ac - 10 + 2))  # AC + 2

    assert human.offers[0]["blocks_attack"] is True
    assert force_miss == "force_miss"


def test_no_offer_on_a_miss():
    battle, mage, skeleton, human = _setup(lambda s: HumanController())
    ac = mage.armor_class()

    assert _react(battle, mage, skeleton, DieRoll([1], ac - 1)) == [[], False]  # natural 1
    assert _react(battle, mage, skeleton, DieRoll([5], ac - 5 - 1)) == [[], False]  # AC - 1
    assert human.offers == []


def test_the_ai_keeps_its_near_miss_window():
    battle, mage, skeleton, _ = _setup(AlwaysShieldAI)
    ac = mage.armor_class()
    slots = mage.spell_slots_count(1, "wizard")

    assert _react(battle, mage, skeleton, DieRoll([20], ac - 20)) == [[], False]
    assert _react(battle, mage, skeleton, DieRoll([15], ac - 15 + 7)) == [[], False]
    assert mage.spell_slots_count(1, "wizard") == slots
