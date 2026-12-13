"""Eldritch Blast beams land one after another (issue #34 Q3).

SRD 5.2.1 p. 127: "Make a separate attack roll for each beam." Like
Scorching Ray's rays (issue #28), each beam's damage and Repelling Blast push
land before the next beam is rolled (docs/RULESETS.md, issue #34 Q3):

* a beam that pushes its target away takes the hostile out of 5 ft, so the
  next beam is rolled without the ranged-attack Disadvantage;
* a beam whose target the previous beam killed re-aims before it is rolled,
  and every beam's damage lands once.

No expansion pack is needed: the 5e-2024 warlock overlay carries the
Agonizing Blast and Repelling Blast riders.
"""
from unittest.mock import patch

from natural20.actions.spell_action import SpellAction
from natural20.battle import Battle
from natural20.die_roll import DieRoll
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from tests.ranger_spell_helpers import make_campaign


def _hit(self, battle=None, props=None, advantage=False, disadvantage=False):
    return DieRoll.roll('30')


def _setup(tmp_path, foes):
    """A level 11 warlock (three beams) at (2, 5) and goblins (name, x, hp) on row 5."""
    session = make_campaign(tmp_path, ruleset='5e-2024')
    battle_map = Map(session, 'maps/field')
    session.register_map('field', battle_map)
    battle = Battle(session, battle_map)
    warlock = PlayerCharacter(session, {
        'name': 'Warlock', 'entity_uid': 'warlock', 'race': 'human',
        'classes': {'warlock': 11}, 'level': 11,
        'max_hp': 70, 'hp': 70, 'hit_die': 'inherit',
        'ability': {'str': 8, 'dex': 14, 'con': 14, 'int': 10, 'wis': 10, 'cha': 20},
        'saving_throw_proficiencies': ['wis', 'cha'],
        'eldritch_invocations': ['agonizing_blast', 'repelling_blast'],
        'cantrips': ['eldritch_blast'],
        'token': ['W'], 'group': 'a',
    })
    session.register_entity(warlock)
    battle_map.add(warlock, 2, 5)
    battle.add(warlock, 'a', add_to_initiative=True)
    goblins = []
    for name, x, hp in foes:
        goblin = session.npc('goblin', {'name': name})
        goblin.attributes['hp'] = hp
        battle_map.add(goblin, x, 5)
        battle.add(goblin, 'b', add_to_initiative=True)
        goblins.append(goblin)
    battle.start(combat_order=[warlock] + goblins)
    for entity in [warlock] + goblins:
        entity.reset_turn(battle)
    return session, battle_map, battle, warlock, goblins


def _resolve(session, battle_map, battle, warlock, targets, push_ft):
    built = SpellAction.build(session, warlock)['next'](['eldritch_blast', 0])
    action = built['next'](push_ft)['next'](targets)
    with patch.object(PlayerCharacter, 'ranged_spell_attack', _hit):
        action.resolve(session, battle_map, {'battle': battle})
    return action


def test_a_push_lands_before_the_next_beam_is_rolled(tmp_path):
    session, battle_map, battle, warlock, (goblin,) = _setup(tmp_path, [('g', 3, 100)])

    action = _resolve(session, battle_map, battle, warlock, [goblin], 10)

    beams = [r for r in action.result if r.get('beam')]
    assert [b['type'] for b in beams] == ['spell_damage'] * 3
    # Beam 1 is fired with the goblin within 5 ft; it pushes the goblin
    # 10 ft away, so beams 2 and 3 are rolled without that Disadvantage.
    assert 'ranged_with_enemy_in_melee' in beams[0]['adv_info'][1]
    assert [b['advantage_mod'] for b in beams] == [-1, 0, 0]
    assert list(battle_map.position_of(goblin)) == [9, 5]

    battle.commit(action)
    # Each push lands once: 3 beams x 10 ft from (3, 5).
    assert len([r for r in action.result if r.get('type') == 'cantrip_push']) == 3
    assert list(battle_map.position_of(goblin)) == [9, 5]


def test_a_beam_whose_target_died_re_aims_before_it_is_rolled(tmp_path):
    session, battle_map, battle, warlock, (first, second) = _setup(
        tmp_path, [('first', 6, 1), ('second', 8, 100)])
    events = []
    original = session.event_manager.received_event
    session.event_manager.received_event = lambda event: (events.append(event), original(event))[1]

    action = _resolve(session, battle_map, battle, warlock, [first, first, second], 0)

    # Beam 1 killed the first goblin before beam 2 was rolled; beam 2 re-aimed.
    assert first.dead()
    beams = [r for r in action.result if r.get('beam')]
    assert [b['target'] for b in beams] == [first, second, second]
    retargets = [e for e in events if e.get('event') == 'spell_ray_retarget']
    assert len(retargets) == 1
    assert retargets[0]['from_target_name'] == 'first' and retargets[0]['target'] is second
    dealt = sum(b['damage'].result() for b in beams[1:])
    assert second.hp() == 100 - dealt

    battle.commit(action)
    # Commit neither re-aims again nor applies the damage a second time.
    assert second.hp() == 100 - dealt
    assert len([e for e in events if e.get('event') == 'spell_ray_retarget']) == 1
