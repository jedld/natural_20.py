"""Equipping and unequipping a weapon as part of an attack.

SRD 5.2.1 p. 177 (Attack action): "You can either equip or unequip one
weapon when you make an attack as part of this action. You do so either
before or after the attack." SRD 5.2.1 p. 90 (Thrown): "you can draw that
weapon as part of the attack." SRD 5.1 p. 91: one free object interaction
per turn, e.g. "draw your weapon as part of the same action you use to
attack." See natural20/utils/weapon_swap.py.
"""

import random
from unittest import mock

import pytest

from natural20.actions.attack_action import AttackAction
from natural20.battle import Battle
from natural20.die_roll import DieRoll
from natural20.event_manager import EventManager
from natural20.generic_controller import GenericController
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.ruleset.ruleset_2014 import Ruleset2014
from natural20.ruleset.ruleset_2024 import Ruleset2024
from natural20.session import Session

RULESETS = {'2014': Ruleset2014, '2024': Ruleset2024}


class Arena:
    """A paladin next to an ogre; the paladin's turn has started."""

    def __init__(self, ruleset, equipped, inventory, extra_attack=False):
        random.seed(17)
        self.session = Session(root_path='tests/fixtures', event_manager=EventManager())
        self.session.ruleset = RULESETS[ruleset]()
        self.map = Map(self.session, 'battle_sim')
        self.battle = Battle(self.session, self.map)
        self.pc = PlayerCharacter.load(self.session, 'goliath_paladin.yml', {
            'equipped': list(equipped),
            'inventory': [{'type': k, 'qty': q} for k, q in inventory.items()],
        })
        if extra_attack:
            original = self.pc.class_feature
            self.pc.class_feature = lambda f: f == 'extra_attack' or original(f)
        self.ogre = self.session.npc('ogre')
        self.battle.add(self.pc, 'a', position='spawn_point_1', token='P')
        self.battle.add(self.ogre, 'b', position='spawn_point_2', token='O')
        self.battle.start()
        self.map.move_to(self.pc, 0, 0, self.battle)
        self.map.move_to(self.ogre, 1, 0, self.battle)
        self.pc.reset_turn(self.battle)

    def attacks(self):
        return self.pc._player_character_attack_actions(self.session, self.battle)

    def attack(self, using, thrown=False, stow_after=None, natural=15):
        action = AttackAction(self.session, self.pc, 'attack')
        action.using = using
        action.thrown = thrown or None
        action.stow_after = stow_after
        action.target = self.ogre
        action.attack_roll = DieRoll([natural], 5, 20)
        return action

    def issues(self, action):
        action.validate(self.map, target=self.ogre, battle=self.battle)
        return list(action.errors)

    def run(self, action):
        assert self.issues(action) == []
        self.battle.action(action)
        self.battle.commit(action)
        return action

    def held(self):
        return list(self.pc.properties['equipped'])

    def carried(self, weapon):
        return self.pc.item_count(weapon)


SWORD_AND_SHIELD = ['longsword', 'shield', 'chain_mail']


@pytest.mark.parametrize('ruleset', ['2014', '2024'])
def test_sword_and_shield_has_no_hand_for_a_javelin(ruleset):
    arena = Arena(ruleset, SWORD_AND_SHIELD, {'javelin': 6})
    attacks = arena.attacks()
    assert not [a for a in attacks if a.using == 'javelin']
    assert arena.issues(arena.attack('javelin', thrown=True)) == ['validation.attack.hands_full']
    # Stowing the sword after an attack frees the hand.
    stow = [a for a in attacks if a.using == 'longsword' and a.stow_after == 'longsword']
    assert stow and all(a.target is arena.ogre for a in stow)


def test_2024_extra_attack_stow_sword_then_throw_javelin():
    arena = Arena('2024', SWORD_AND_SHIELD, {'javelin': 6}, extra_attack=True)
    arena.run(arena.attack('longsword', stow_after='longsword'))
    assert 'longsword' not in arena.held()
    assert arena.carried('longsword') == 1

    throws = [a for a in arena.attacks() if a.using == 'javelin' and a.thrown]
    assert throws and not throws[0].stow_after
    arena.run(throws[0])
    assert arena.carried('javelin') + arena.held().count('javelin') == 5
    state = arena.battle.entity_state_for(arena.pc)
    assert arena.pc.total_actions(arena.battle) == 0
    assert int(state.get('extra_attacks_remaining') or 0) == 0
    # The 2024 draws do not touch the free object interaction.
    assert arena.pc.free_object_interaction(arena.battle)


def test_2024_one_attack_per_turn_takes_two_turns():
    arena = Arena('2024', SWORD_AND_SHIELD, {'javelin': 6})
    arena.run(arena.attack('longsword', stow_after='longsword'))
    assert not AttackAction.can(arena.pc, arena.battle)
    arena.pc.reset_turn(arena.battle)
    throws = [a for a in arena.attacks() if a.using == 'javelin' and a.thrown]
    assert throws
    arena.run(throws[0])


@pytest.mark.parametrize('ruleset', ['2014', '2024'])
def test_one_equip_or_unequip_per_attack(ruleset):
    arena = Arena(ruleset, ['longsword', 'chain_mail'], {'shortsword': 1, 'javelin': 2})
    draw_and_stow = arena.attack('shortsword', stow_after='longsword')
    assert arena.issues(draw_and_stow) == ['validation.attack.one_weapon_swap']
    assert arena.ogre not in arena.battle.valid_targets_for(arena.pc, draw_and_stow)
    # Thrown (2024): drawing the javelin is part of the throw, so the
    # attack's one unequip is still free. 2014 has one interaction only.
    throw_and_stow = arena.attack('javelin', thrown=True, stow_after='longsword')
    expected = [] if ruleset == '2024' else ['validation.attack.one_weapon_swap']
    assert arena.issues(throw_and_stow) == expected


def test_draw_equips_before_the_attack():
    arena = Arena('2024', ['shield', 'chain_mail'], {'longsword': 1})
    draws = [a for a in arena.attacks() if a.using == 'longsword']
    assert draws and not draws[0].thrown
    arena.run(draws[0])
    assert 'longsword' in arena.held()
    assert arena.carried('longsword') == 0
    assert any(item.get('type') in ('damage', 'miss') for item in draws[0].result)


def test_2014_free_object_interaction_once_per_turn():
    arena = Arena('2014', SWORD_AND_SHIELD, {'javelin': 6}, extra_attack=True)
    arena.run(arena.attack('longsword', stow_after='longsword'))
    assert not arena.pc.free_object_interaction(arena.battle)
    # The hand is free, but the turn's interaction is spent.
    assert arena.issues(arena.attack('javelin', thrown=True)) == \
        ['validation.attack.no_object_interaction']
    assert not [a for a in arena.attacks() if a.using == 'javelin']
    arena.pc.reset_turn(arena.battle)
    throws = [a for a in arena.attacks() if a.using == 'javelin' and a.thrown]
    assert throws
    arena.run(throws[0])
    assert not arena.pc.free_object_interaction(arena.battle)


def test_only_attack_action_attacks_swap():
    arena = Arena('2024', ['longsword', 'chain_mail'], {'javelin': 2})
    reaction = arena.attack('longsword', stow_after='longsword')
    reaction.as_reaction = True
    assert arena.issues(reaction) == ['validation.attack.weapon_swap']
    not_held = arena.attack('longsword', stow_after='shortsword')
    assert arena.issues(not_held) == ['validation.attack.weapon_swap']
    # Opportunity attacks never list draws or stows.
    opportunity = arena.pc._player_character_attack_actions(
        arena.session, arena.battle, opportunity_attack=True)
    assert all(a.using != 'javelin' and not a.stow_after for a in opportunity)


@pytest.mark.parametrize('ruleset', ['2014', '2024'])
def test_can_put_away_two_weapons_over_separate_attacks(ruleset):
    arena = Arena(ruleset, ['longsword', 'rapier'], {'greataxe': 1}, extra_attack=True)
    # Both stows are individually legal. The menu must allow the first step
    # even though it takes both to free enough hands for the greataxe.
    assert not arena.issues(arena.attack('longsword', stow_after='longsword'))
    choices = {a.stow_after: a for a in arena.attacks() if a.stow_after}
    assert set(choices) == {'longsword', 'rapier'}
    arena.run(choices['longsword'])
    assert arena.held() == ['rapier']
    assert not [a for a in arena.attacks() if a.using == 'greataxe']
    if ruleset == '2014':
        assert not [a for a in arena.attacks() if a.stow_after]
        arena.pc.reset_turn(arena.battle)
    second = next(a for a in arena.attacks() if a.stow_after == 'rapier')
    arena.run(second)
    assert arena.held() == []
    arena.pc.reset_turn(arena.battle)
    draw = next(a for a in arena.attacks() if a.using == 'greataxe')
    arena.run(draw)
    assert arena.held() == ['greataxe']
    assert arena.carried('longsword') == arena.carried('rapier') == 1


def test_a_shield_still_prevents_switching_to_a_two_handed_weapon():
    arena = Arena('2024', SWORD_AND_SHIELD, {'greataxe': 1})
    assert not [a for a in arena.attacks() if a.stow_after or a.using == 'greataxe']


def test_can_stow_each_copy_of_a_pair_of_identical_weapons():
    arena = Arena('2024', ['longsword', 'longsword'], {'greataxe': 1})
    stows = [a for a in arena.attacks() if a.stow_after]
    assert len(stows) == 1
    arena.run(stows[0])
    assert arena.held() == ['longsword']
    assert arena.carried('longsword') == 1
    arena.pc.reset_turn(arena.battle)
    assert any(a.stow_after == 'longsword' for a in arena.attacks())


@pytest.mark.parametrize('ruleset', ['2014', '2024'])
def test_empty_bow_can_be_stowed_after_an_unarmed_strike(ruleset):
    arena = Arena(ruleset, ['longbow'], {'shortsword': 1})
    assert not arena.issues(arena.attack('unarmed_attack', stow_after='longbow'))
    attacks = arena.attacks()
    assert not [a for a in attacks if a.using in ('longbow', 'shortsword')]
    stow = [a for a in attacks if a.using == 'unarmed_attack' and a.stow_after == 'longbow']
    assert len(stow) == 1
    arena.run(stow[0])
    assert arena.held() == [] and arena.carried('longbow') == 1
    arena.pc.reset_turn(arena.battle)
    strike = next(a for a in arena.attacks() if a.using == 'shortsword')
    arena.run(strike)
    assert arena.held() == ['shortsword']


def test_loaded_bow_uses_its_own_stow_attack():
    arena = Arena('2024', ['longbow'], {'arrows': 1, 'shortsword': 1})
    stow = [a for a in arena.attacks() if a.stow_after]
    assert len(stow) == 1 and stow[0].using == 'longbow'
    arena.run(stow[0])
    assert arena.held() == []
    assert arena.carried('arrows') == 0


def test_round_trip_keeps_stow_after():
    arena = Arena('2024', SWORD_AND_SHIELD, {'javelin': 6})
    action = arena.attack('longsword', stow_after='longsword')
    assert AttackAction.from_dict(action.to_dict()).stow_after == 'longsword'
    assert action.clone().stow_after == 'longsword'
    assert action.to_h()['stow_after'] == 'longsword'


def test_generic_controller_draws_and_throws():
    arena = Arena('2024', ['shield', 'chain_mail'], {'javelin': 3})
    controller = GenericController(arena.session)
    actions = arena.pc.available_actions(arena.session, arena.battle)
    chosen = controller.select_action(arena.battle, arena.pc, actions)
    assert isinstance(chosen, AttackAction) and chosen.using == 'javelin'
    arena.battle.action(chosen)
    arena.battle.commit(chosen)
    # Next to the ogre it stabs with the drawn javelin rather than throw it
    # at Disadvantage; either way the javelin was drawn for the attack.
    assert 'javelin' in arena.held()
    assert arena.carried('javelin') + arena.held().count('javelin') == (2 if chosen.thrown else 3)


@pytest.mark.parametrize('ruleset', ['2014', '2024'])
@pytest.mark.parametrize('held', [['dagger', 'dagger'], ['shortsword', 'dagger']])
def test_two_light_weapons_fill_both_hands(ruleset, held):
    from natural20.actions.shove_action import has_free_hand
    arena = Arena(ruleset, held, {'javelin': 1})
    assert not has_free_hand(arena.pc)
    assert arena.pc.used_hand_slots(weapon_only=True) == 2
    assert arena.pc.check_equip('shield') == 'hands_full'
    assert not [a for a in arena.attacks() if a.using == 'javelin']
    assert arena.issues(arena.attack('javelin', thrown=True)) == ['validation.attack.hands_full']
    assert any(a.stow_after == held[0] for a in arena.attacks())


@pytest.mark.parametrize('ruleset', ['2014', '2024'])
def test_one_light_weapon_allows_a_second(ruleset):
    from natural20.actions.shove_action import has_free_hand
    arena = Arena(ruleset, ['shortsword'], {'dagger': 1})
    assert has_free_hand(arena.pc)
    assert arena.pc.check_equip('dagger') == 'ok'
    assert any(a.using == 'dagger' and not a.thrown for a in arena.attacks())


@pytest.mark.parametrize('ruleset', ['2014', '2024'])
def test_grappling_fills_free_hand_for_equip_and_versatile(ruleset):
    from natural20.weapons import damage_modifier
    arena = Arena(ruleset, ['longsword'], {'javelin': 1})
    sword = arena.session.load_weapon('longsword')
    assert damage_modifier(arena.pc, sword).startswith('1d10')
    arena.ogre.do_grappled_by(arena.pc)
    assert damage_modifier(arena.pc, sword).startswith('1d8')
    assert arena.pc.used_hand_slots(weapon_only=True) == 1
    assert arena.pc.check_equip('dagger') == 'hands_full'
    assert not [a for a in arena.attacks() if a.using == 'javelin']
    assert arena.issues(arena.attack('javelin', thrown=True)) == ['validation.attack.hands_full']
    arena.pc.ungrapple(arena.ogre)
    assert arena.pc.check_equip('dagger') == 'ok'
    assert damage_modifier(arena.pc, sword).startswith('1d10')


def test_grappling_empty_handed_only_uses_one_hand():
    from natural20.actions.shove_action import has_free_hand
    arena = Arena('2024', [], {'javelin': 1})
    arena.ogre.do_grappled_by(arena.pc)
    assert has_free_hand(arena.pc)
    assert arena.pc.check_equip('javelin') == 'ok'
    assert arena.pc.check_equip('longbow') == 'hands_full'


def test_2014_dueling_excludes_a_second_light_weapon_but_allows_a_grapple():
    from natural20.weapons import damage_modifier
    for held in (['dagger', 'shortsword'], ['dagger']):
        arena = Arena('2014', held, {})
        if len(held) == 1:
            arena.ogre.do_grappled_by(arena.pc)
        dagger = arena.session.load_weapon('dagger')
        original = arena.pc.class_feature
        with mock.patch.object(arena.pc, 'class_feature', side_effect=lambda f: f == 'dueling' or original(f)):
            roll = damage_modifier(arena.pc, dagger)
        bonus = arena.pc.attack_ability_mod(dagger) + (2 if len(held) == 1 else 0)
        assert roll == f'1d4{bonus:+d}'
