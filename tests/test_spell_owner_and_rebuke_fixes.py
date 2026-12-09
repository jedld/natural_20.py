"""Three spell fixes (SRD 5.2.1 pp. 10, 140, 147).

* Magic Weapon (p. 147): "The spell ends early if you cast it again." The
  recast ends the caster's earlier casting, wherever it went, and leaves the
  target's own castings alone.
* Sleep: when the caster's casted-effects entry for Sleep goes (the minute
  runs out), the caster keeps its own conditions; a caster at 0 HP stays
  Unconscious.
* Hellish Rebuke (p. 140): "Reaction, which you take in response to taking
  damage from a creature that you can see within 60 feet of yourself". Under
  5e-2024 the damage of a Rebuke can be answered with a Rebuke; one Reaction
  per round (p. 10) ends the chain. 5e-2014 keeps the old gate, and so does
  Absorb Elements' damage.
"""
import random
from types import SimpleNamespace
from unittest.mock import patch

from natural20.actions.spell_action import SpellAction
from natural20.battle import Battle
from natural20.controller import Controller
from natural20.die_roll import DieRoll
from natural20.event_manager import EventManager
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.ruleset.factory import get_ruleset
from natural20.session import Session
from tests.ranger_spell_helpers import Arena


# --- Magic Weapon -----------------------------------------------------------

def _bow_mod(entity):
    return entity.attack_roll_mod(entity.session.load_weapon('longbow'))


def test_magic_weapon_recast_on_an_ally_ends_the_casters_first_casting(tmp_path):
    arena = Arena(tmp_path, ruleset='5e-2024', spells=['magic_weapon'])
    caster_before, ally_before = _bow_mod(arena.caster), _bow_mod(arena.ally)

    arena.cast('magic_weapon', 2, arena.caster)
    assert _bow_mod(arena.caster) == caster_before + 1

    arena.cast('magic_weapon', 2, arena.ally)  # cast again, on the ally's bow
    assert _bow_mod(arena.ally) == ally_before + 1
    assert _bow_mod(arena.caster) == caster_before  # the first casting ended


def test_magic_weapon_cast_on_an_ally_leaves_the_allys_own_casting(tmp_path):
    arena = Arena(tmp_path, ruleset='5e-2024', spells=['magic_weapon'])
    arena.ally.properties['prepared_spells'] = ['magic_weapon']
    arena.ally.spell_slots.setdefault('ranger', {})[2] = 3
    caster_before, ally_before = _bow_mod(arena.caster), _bow_mod(arena.ally)

    arena.cast('magic_weapon', 2, arena.caster, caster=arena.ally)  # the ally's casting
    arena.cast('magic_weapon', 2, arena.ally)                        # the caster's casting

    assert _bow_mod(arena.caster) == caster_before + 1
    assert _bow_mod(arena.ally) == ally_before + 1


# --- Sleep --------------------------------------------------------------------

def test_sleep_expiry_does_not_wake_its_downed_caster():
    random.seed(7200)
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    bmap = Map(session, 'battle_sim')
    battle = Battle(session, bmap)
    caster = PlayerCharacter.load(session, 'high_elf_mage.yml')
    goblin = session.npc('goblin', {'name': 'Goblin'})
    goblin.attributes['hp'] = 4
    bmap.add(caster, 2, 2)
    bmap.add(goblin, 4, 2)
    battle.add(caster, 'a', add_to_initiative=True)
    battle.add(goblin, 'b', add_to_initiative=True)
    battle.start(combat_order=[caster, goblin])
    caster.reset_turn(battle)
    with patch.object(DieRoll, 'roll', return_value=DieRoll([2, 2, 2, 2, 2], 0, 8)):
        action = SpellAction.build(session, caster)['next'](['sleep', 1])['next']([4, 2])
        action.at_level = 1
        action.spellcasting_class = 'wizard'
        action.resolve(session, bmap, {'battle': battle})
        battle.commit(action)
    assert 'sleep' in goblin.statuses

    # The caster drops to 0 HP before the minute is up.
    caster.attributes['hp'] = 0
    caster.statuses.append('unconscious')
    session.game_time += 61
    caster._cleanup_effects()
    assert 'unconscious' in caster.statuses

    goblin._cleanup_effects()  # the sleeper's side of the casting ends as before
    assert 'sleep' not in goblin.statuses


# --- Hellish Rebuke -------------------------------------------------------------

class _Accept(Controller):
    def __init__(self, session):
        self.state = {}
        self.session = session
        self.battle_data = {}
        self.user = None

    def select_reaction(self, entity, battle, map, valid_actions, event):
        return valid_actions[0] if valid_actions else None


def _two_warlocks(ruleset):
    random.seed(7000)
    session = Session(root_path='tests/fixtures', event_manager=EventManager())
    session.ruleset = get_ruleset(ruleset)
    bmap = Map(session, 'battle_sim_objects')
    battle = Battle(session, bmap)
    first = PlayerCharacter.load(session, 'tiefling_warlock.yml', {'name': 'First'})
    second = PlayerCharacter.load(session, 'tiefling_warlock.yml', {'name': 'Second'})
    battle.add(first, 'a', position=[0, 5])
    battle.add(second, 'b', position=[0, 6])
    battle.start(combat_order=[first, second])
    for warlock in (first, second):
        warlock.reset_turn(battle)
        warlock.attributes['hp'] = 100  # nobody drops: every window stays open
        battle.set_controller_for(warlock, _Accept(session))
    return session, battle, first, second


def _first_hits_second(session, battle, first, second):
    second.take_damage(5, battle=battle, damage_type='slashing', session=session,
                       item={'source': first, 'attack_name': 'unarmed_attack'})


def test_2024_a_rebuke_can_be_answered_with_a_rebuke():
    session, battle, first, second = _two_warlocks('5e-2024')
    _first_hits_second(session, battle, first, second)

    # Second rebuked First, and First rebuked Second back.
    assert battle.entity_state_for(second)['reaction'] == 0
    assert battle.entity_state_for(first)['reaction'] == 0
    assert first.hp() < 100
    assert second.hp() < 100 - 5


def test_2014_keeps_the_rebuke_gate():
    session, battle, first, second = _two_warlocks('5e-2014')
    _first_hits_second(session, battle, first, second)

    assert battle.entity_state_for(second)['reaction'] == 0
    assert battle.entity_state_for(first)['reaction'] == 1
    assert first.hp() < 100
    assert second.hp() == 100 - 5


def test_only_a_2024_rebuke_opens_the_gate():
    from natural20.utils.attack_util import reaction_spell_damage_gated
    modern = SimpleNamespace(ruleset=get_ruleset('5e-2024'))
    legacy = SimpleNamespace(ruleset=get_ruleset('5e-2014'))
    assert not reaction_spell_damage_gated('hellish_rebuke', modern)
    assert reaction_spell_damage_gated('hellish_rebuke', legacy)
    # Absorb Elements' rider damage keeps the gate in both editions.
    assert reaction_spell_damage_gated('absorb_elements', modern)
    assert reaction_spell_damage_gated('absorb_elements', legacy)
    assert not reaction_spell_damage_gated(None, modern)
