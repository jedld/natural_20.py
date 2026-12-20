"""Ice Knife. SRD 5.2.1 pp. 16, 141."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from natural20.die_roll import DieRoll
from natural20.spell.ice_knife_spell import IceKnifeSpell
from tests.ranger_spell_helpers import Arena, forced_save


@pytest.fixture
def combat(tmp_path):
    a = Arena(tmp_path, ruleset='5e-2024', caster='wizard', spells=['ice_knife'])
    a.ice = IceKnifeSpell(a.session, a.caster, 'ice_knife', a.session.load_spell('ice_knife'))
    a.ice.action = SimpleNamespace(target=a.goblin, at_level=1, spellcasting_class='wizard')
    return a


def resolve(a, natural):
    attack = (natural != 1, DieRoll([natural], 7, 20), 0, 0, ([], []), [])
    with patch('natural20.spell.ice_knife_spell.evaluate_spell_attack', return_value=attack):
        return a.ice.resolve(a.caster, a.battle, a.ice.action, a.map)


@pytest.mark.parametrize('natural, dice', [(13, 1), (20, 2)])
def test_ice_knife_critical_only_doubles_piercing(combat, natural, dice):
    direct, burst = resolve(combat, natural)
    assert direct['type'] == 'spell_damage'
    assert len(direct['damage'].rolls) == dice
    assert burst['type'] == 'ice_knife'


@pytest.mark.parametrize('natural', [1, 13, 20])
def test_burst_after_hit_or_miss_is_one_noncritical_roll(combat, natural):
    a = combat
    burst = resolve(a, natural)[-1]
    with forced_save(a.goblin, 1), forced_save(a.goblin2, 1), \
            patch.object(a.goblin, 'take_damage') as first, patch.object(a.goblin2, 'take_damage') as second:
        IceKnifeSpell.apply(a.battle, burst, a.session)
    first.assert_called_once()
    second.assert_called_once()
    for hit in (first, second):
        assert hit.call_args.kwargs['damage_type'] == 'cold'
        assert not hit.call_args.kwargs.get('critical')
    roll = first.call_args.kwargs['roll_info']
    assert len(roll.rolls) == 2
    assert second.call_args.kwargs['roll_info'] is roll


def test_burst_uses_the_casting_class_and_slot(combat):
    a = combat
    a.ice.action.spellcasting_class = 'druid'
    a.ice.action.at_level = 3
    with patch.object(a.caster, 'spell_save_dc', side_effect=lambda ability='intelligence':
                      17 if ability == 'wisdom' else 12), \
            forced_save(a.goblin, 15), forced_save(a.goblin2, 20), \
            patch.object(a.goblin, 'take_damage') as first, patch.object(a.goblin2, 'take_damage') as second:
        burst = resolve(a, 1)[-1]
        IceKnifeSpell.apply(a.battle, burst, a.session)
    first.assert_called_once()
    assert len(first.call_args.kwargs['roll_info'].rolls) == 4
    second.assert_not_called()


def test_dead_neighbor_does_not_save_or_take_damage(combat):
    a = combat
    burst = resolve(a, 1)[-1]
    a.goblin2.statuses.append('dead')
    assert a.goblin2 not in a.map.entities_in_range(a.goblin, 5)
    with forced_save(a.goblin, 20), patch.object(a.goblin2, 'save_throw') as save:
        IceKnifeSpell.apply(a.battle, burst, a.session)
    save.assert_not_called()


def test_killing_target_with_shard_does_not_cancel_burst(combat):
    a = combat
    burst = resolve(a, 13)[-1]
    a.goblin.statuses.append('dead')
    assert a.goblin2 in a.map.entities_in_range(a.goblin, 5)
    with patch.object(a.goblin, 'save_throw') as save, forced_save(a.goblin2, 1), \
            patch.object(a.goblin2, 'take_damage') as neighbor:
        IceKnifeSpell.apply(a.battle, burst, a.session)
    save.assert_not_called()
    neighbor.assert_called_once()
