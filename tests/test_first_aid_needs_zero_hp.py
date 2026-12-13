"""First Aid stabilizes a creature at 0 Hit Points only.

SRD 5.2.1 p. 18 (Stabilizing a Character): "You can take the Help action to
try to stabilize a creature with 0 Hit Points, which requires a successful
DC 10 Wisdom (Medicine) check." The Healer's Kit (p. 97) likewise stabilizes
"an Unconscious creature that has 0 Hit Points". A creature asleep from Sleep
is Unconscious with its Hit Points left: it is not dying, so First Aid has
nothing to stabilize there.
"""
import random
from unittest.mock import patch

from natural20.actions.first_aid_action import FirstAidAction
from natural20.actions.spell_action import SpellAction
from natural20.battle import Battle
from natural20.die_roll import DieRoll
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.session import Session
from natural20.utils.action_builder import autobuild


def _sleeper_and_medic():
    """A goblin asleep from Sleep at (1, 6); the medic stands next to it."""
    random.seed(7200)
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    bmap = Map(session, 'battle_sim')
    battle = Battle(session, bmap)
    caster = PlayerCharacter.load(session, 'high_elf_mage.yml')
    sleeper = session.npc('goblin', {'name': 'Sleeper'})
    sleeper.attributes['hp'] = 4
    bmap.add(caster, 0, 6)
    bmap.add(sleeper, 1, 6)
    battle.add(caster, 'a', add_to_initiative=True)
    battle.add(sleeper, 'b', add_to_initiative=True)
    battle.start(combat_order=[caster, sleeper])
    caster.reset_turn(battle)
    # A 5 HP pool: the 4 HP goblin sleeps, the 6 HP caster does not.
    with patch.object(DieRoll, 'roll', return_value=DieRoll([1, 1, 1, 1, 1], 0, 8)):
        action = SpellAction.build(session, caster)['next'](['sleep', 1])['next']([1, 6])
        action.at_level = 1
        action.spellcasting_class = 'wizard'
        action.resolve(session, bmap, {'battle': battle})
        battle.commit(action)
    medic = PlayerCharacter.load(session, 'high_elf_fighter.yml')
    bmap.add(medic, 2, 6)
    battle.add(medic, 'a', add_to_initiative=False)
    medic.reset_turn(battle)
    return session, bmap, battle, sleeper, medic


def test_a_sleeper_with_hit_points_is_no_first_aid_target():
    _session, _bmap, battle, sleeper, medic = _sleeper_and_medic()
    assert sleeper.unconscious() and sleeper.hp() > 0

    assert FirstAidAction.unconscious_targets(medic, battle) == []
    assert not FirstAidAction.can(medic, battle)


def test_first_aid_offers_only_the_creature_at_zero_hp():
    session, bmap, battle, sleeper, medic = _sleeper_and_medic()
    downed = session.npc('goblin', {'name': 'Downed'})
    bmap.add(downed, 3, 6)
    battle.add(downed, 'b', add_to_initiative=False)
    downed.attributes['hp'] = 0
    downed.make_unconscious()

    assert FirstAidAction.unconscious_targets(medic, battle) == [downed]
    targets = [a.target for a in autobuild(session, FirstAidAction, medic, battle, map=bmap)]
    assert targets == [downed]
