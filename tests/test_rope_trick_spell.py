"""Rope Trick: the spell raises a map rope; the party climbs into the generated
pocket-dimension map manually (verb or walking onto the rope square); nothing
outside can reach them; the rope can be pulled up/lowered; dispel/expiry/
dismiss spills everyone back out next to the rope."""
from natural20.actions.spell_action import SpellAction
from natural20.spell.rope_trick_spell import RopeTrickSpell
from natural20.utils.action_restrictions import is_restricted
from natural20.utils.dispel import end_spell_zone, zone_for_target, zones_at
from natural20.utils.pocket_dimension import find_pocket_zone, iter_pocket_zones
from tests.ranger_spell_helpers import Arena


def _cast(tmp_path):
    arena = Arena(tmp_path, caster='wizard', with_battle=False, spells=['rope_trick'])
    arena.cast('rope_trick', 2)
    zone = next(iter_pocket_zones(session=arena.session))
    effect = zone.spell
    return arena, effect, zone


def test_yaml_definition(tmp_path):
    arena = Arena(tmp_path, caster='wizard', with_battle=False, spells=['rope_trick'])
    details = arena.spell('rope_trick')
    assert details['spell_class'] == 'Natural20::RopeTrick'
    assert 'out_of_combat' in details['requires']
    assert details['max_creatures'] == 8
    assert details['pocket_size_ft'] == 30


def test_cannot_cast_during_combat(tmp_path):
    arena = Arena(tmp_path, caster='wizard', spells=['rope_trick'])
    assert not SpellAction.can_cast(arena.caster, arena.battle, 'rope_trick')


def test_can_cast_out_of_combat(tmp_path):
    arena = Arena(tmp_path, caster='wizard', with_battle=False, spells=['rope_trick'])
    assert SpellAction.can_cast(arena.caster, None, 'rope_trick')


def test_cast_creates_pocket_map_but_moves_nobody(tmp_path):
    arena, effect, zone = _cast(tmp_path)
    pocket = zone.pocket_map()
    assert pocket is not None and pocket.name in arena.session.maps
    # same map set as the entry map so POV/lookup keep working
    assert arena.session.map_set_for(pocket.name) == arena.session.map_set_for('field')
    # nobody is transported by the cast: caster, ally and goblin stay outside
    assert arena.session.map_for(arena.caster) is arena.map
    assert arena.session.map_for(arena.ally) is arena.map
    assert arena.goblin in arena.map.entities
    assert zone.member_uid_list() == []
    # the spell remembers its zone
    assert effect.zone_id == zone.id and effect.pocket_map_name == pocket.name
    # and the generated space gets the bundled pocket-dimension backdrop
    assert pocket.background_image() == 'pocket_dimension.png'
    assert pocket.background_stretch() is True


def test_rope_entrance_object_on_outer_map(tmp_path):
    arena, _effect, zone = _cast(tmp_path)
    entrance = zone.entrance()
    assert entrance is not None
    assert arena.map.position_of(entrance) == [2, 2]
    assert entrance.token_image() == 'objects/rope_trick.png'
    assert not entrance.allow_targeting()  # the rope itself is not an attack target
    assert entrance.available_interactions(arena.goblin)['climb_in']  # outsider sees the verb
    assert entrance.available_interactions(arena.goblin)['pull_rope']  # from the ground too


def test_climb_in_marks_the_climber_only(tmp_path):
    """Entering is manual and the hidden/restricted state belongs to whoever
    is actually inside."""
    arena, _effect, zone = _cast(tmp_path)
    assert arena.caster.allow_targeting()
    assert not is_restricted(arena.caster, 'attack')
    entrance = zone.entrance()
    entrance.use(arena.caster, {'action': 'climb_in', 'battle': None}, arena.session)
    assert arena.session.map_for(arena.caster) is zone.pocket_map()
    assert not arena.caster.allow_targeting()
    assert is_restricted(arena.caster, 'attack') and is_restricted(arena.caster, 'spell')
    # the ally never entered and is untouched
    assert arena.session.map_for(arena.ally) is arena.map
    assert arena.ally.allow_targeting()
    assert not arena.ally.has_effect('rope_trick')
    assert not is_restricted(arena.ally, 'spell')
    assert zone.member_uid_list() == [arena.caster.entity_uid]


def test_climb_out_clears_the_state(tmp_path):
    arena, _effect, zone = _cast(tmp_path)
    entrance = zone.entrance()
    entrance.use(arena.caster, {'action': 'climb_in', 'battle': None}, arena.session)
    inner = zone.inner_entrance()
    inner.use(arena.caster, {'action': 'climb_out', 'battle': None}, arena.session)
    assert arena.session.map_for(arena.caster) is arena.map
    assert arena.caster.allow_targeting()
    assert not arena.caster.has_effect('rope_trick')
    assert not is_restricted(arena.caster, 'attack')
    assert zone.member_uid_list() == []


def test_walk_onto_entrance_crosses_both_ways(tmp_path):
    """Moving onto the entrance square walks through the doorway (both sides)."""
    arena, _effect, zone = _cast(tmp_path)
    # ally at (3,2) steps onto the rope at (2,2) -> climbs in
    arena.map.move_to(arena.ally, 2, 2)
    assert arena.session.map_for(arena.ally) is zone.pocket_map()
    # stepping back onto the inner entrance square climbs down again
    inner = zone.inner_entrance()
    pocket = zone.pocket_map()
    ix, iy = pocket.position_of(inner)
    arena.map  # outer map untouched
    pocket.move_to(arena.ally, ix, iy)
    assert arena.session.map_for(arena.ally) is arena.map
    assert zone.member_uid_list() == []


def test_members_hidden_and_restricted_while_inside(tmp_path):
    arena, _effect, zone = _cast(tmp_path)
    entrance = zone.entrance()
    for member in (arena.caster, arena.ally):
        entrance.use(member, {'action': 'climb_in', 'battle': None}, arena.session)
    for member in (arena.caster, arena.ally):
        assert not member.allow_targeting()
        assert is_restricted(member, 'attack') and is_restricted(member, 'spell')
    assert arena.goblin.allow_targeting()
    assert not arena.goblin.has_effect('rope_trick')


def test_outside_cannot_target_members(tmp_path):
    """Members are on a different map: AoE gathering and thing_at never see them."""
    arena, _effect, zone = _cast(tmp_path)
    entrance = zone.entrance()
    entrance.use(arena.caster, {'action': 'climb_in', 'battle': None}, arena.session)
    assert any(getattr(o, 'zone', None) is zone for o in arena.map.objects_at(2, 2))
    for square in arena.map.squares_in_radius((2, 2), 15, require_los=False):
        assert arena.map.entity_at(*square) is not arena.caster
    assert arena.map.entity_at(2, 2) is None


def test_member_cap(tmp_path):
    arena, _effect, zone = _cast(tmp_path)
    zone.capacity = 1
    entrance = zone.entrance()
    assert entrance.use(arena.caster, {'action': 'climb_in', 'battle': None}, arena.session)
    details = entrance.available_interactions(arena.ally)['climb_in']
    assert details.get('disabled')
    assert entrance.use(arena.ally, {'action': 'climb_in', 'battle': None}, arena.session) is False
    assert arena.session.map_for(arena.ally) is arena.map


def test_climb_out_and_back_in(tmp_path):
    arena, _effect, zone = _cast(tmp_path)
    entrance = zone.entrance()
    entrance.use(arena.ally, {'action': 'climb_in', 'battle': None}, arena.session)
    inner = zone.inner_entrance()
    assert 'climb_out' in inner.available_interactions(arena.ally)
    inner.use(arena.ally, {'action': 'climb_out', 'battle': None}, arena.session)
    assert arena.session.map_for(arena.ally) is arena.map
    assert arena.ally.entity_uid not in zone.member_uid_list()
    # standing next to the rope, the ally can climb back in
    assert 'climb_in' in entrance.available_interactions(arena.ally)
    entrance.use(arena.ally, {'action': 'climb_in', 'battle': None}, arena.session)
    assert arena.session.map_for(arena.ally) is zone.pocket_map()


def test_climb_in_refused_when_too_far(tmp_path):
    arena, _effect, zone = _cast(tmp_path)
    entrance = zone.entrance()
    # goblin is far away: the use path refuses
    assert entrance.use(arena.goblin, {'action': 'climb_in', 'battle': None}, arena.session) is False
    assert arena.session.map_for(arena.goblin) is arena.map


def test_full_space_blocks_newcomers(tmp_path):
    arena, _effect, zone = _cast(tmp_path)
    entrance = zone.entrance()
    entrance.use(arena.caster, {'action': 'climb_in', 'battle': None}, arena.session)
    entrance.use(arena.ally, {'action': 'climb_in', 'battle': None}, arena.session)
    zone.capacity = 2  # caster + ally already inside
    details = entrance.available_interactions(arena.goblin)['climb_in']
    assert details.get('disabled')
    assert entrance.use(arena.goblin, {'action': 'climb_in', 'battle': None}, arena.session) is False


def test_pull_rope_up_hides_entrance(tmp_path):
    arena, _effect, zone = _cast(tmp_path)
    zone.entrance().use(arena.ally, {'action': 'climb_in', 'battle': None}, arena.session)
    inner = zone.inner_entrance()
    inner.use(arena.ally, {'action': 'pull_rope'}, arena.session)
    assert zone.rope_stowed
    assert zone.entrance().token_image() is None
    assert zone.entrance().concealed()
    # while stowed the doorway gives nothing away to whoever stands there
    assert zone.entrance().available_interactions(arena.goblin) == {}
    # ...and nobody can climb down until the rope is let back down
    assert 'climb_out' not in inner.available_interactions(arena.ally)
    assert 'drop_rope' in inner.available_interactions(arena.ally)
    assert inner.use(arena.ally, {'action': 'climb_out'}, arena.session) is False
    assert arena.session.map_for(arena.ally) is zone.pocket_map()
    # walking onto the inner entrance does not spill out either
    pocket = zone.pocket_map()
    ix, iy = pocket.position_of(inner)
    pocket.move_to(arena.ally, ix - 1, iy)
    pocket.move_to(arena.ally, ix, iy)
    assert arena.session.map_for(arena.ally) is pocket
    inner.use(arena.ally, {'action': 'drop_rope'}, arena.session)
    assert not zone.rope_stowed
    assert zone.entrance().token_image() == 'objects/rope_trick.png'


def test_pull_rope_from_outside(tmp_path):
    """The rope can also be pulled up (and lowered) from the original map."""
    arena, _effect, zone = _cast(tmp_path)
    entrance = zone.entrance()
    # the caster stands at the rope (2,2)
    assert 'pull_rope' in entrance.available_interactions(arena.caster)
    assert entrance.use(arena.caster, {'action': 'pull_rope'}, arena.session)
    assert zone.rope_stowed
    assert zone.entrance().token_image() is None
    # the caster can let it back down again
    assert entrance.use(arena.caster, {'action': 'drop_rope'}, arena.session)
    assert not zone.rope_stowed
    assert zone.entrance().token_image() == 'objects/rope_trick.png'


def test_rope_square_is_the_dispel_target(tmp_path):
    arena, _effect, zone = _cast(tmp_path)
    entrance = zone.entrance()
    entrance.use(arena.caster, {'action': 'climb_in', 'battle': None}, arena.session)
    entrance.use(arena.ally, {'action': 'climb_in', 'battle': None}, arena.session)
    # clicking the rope square finds the zone...
    covering = zones_at(None, arena.map, (2, 2))
    assert zone in covering
    # ...and so does the rope object itself
    assert zone_for_target(zone.entrance(), None, arena.map) is zone
    end_spell_zone(zone)
    assert zone._dismissed
    assert zone.pocket_map() is None
    assert zone.id not in (arena.session.session_state.get('pocket_dimensions') or {})
    for member in (arena.caster, arena.ally):
        assert arena.session.map_for(member) is arena.map
        assert member.allow_targeting()
        assert not is_restricted(member, 'attack')
        assert not member.has_effect('rope_trick')
    assert [o for o in arena.map.objects_at(2, 2) if getattr(o, 'zone', None)] == []


def test_dismiss_via_spell_ejects_everyone(tmp_path):
    arena, effect, zone = _cast(tmp_path)
    entrance = zone.entrance()
    entrance.use(arena.caster, {'action': 'climb_in', 'battle': None}, arena.session)
    entrance.use(arena.ally, {'action': 'climb_in', 'battle': None}, arena.session)
    arena.caster.dismiss_effect(effect)
    assert zone._dismissed
    assert zone.pocket_map() is None
    for member in (arena.caster, arena.ally):
        assert arena.session.map_for(member) is arena.map
        assert member.allow_targeting()
        assert not member.has_effect('rope_trick')


def test_expiry_drops_everyone_out(tmp_path):
    arena, _effect, zone = _cast(tmp_path)
    entrance = zone.entrance()
    entrance.use(arena.caster, {'action': 'climb_in', 'battle': None}, arena.session)
    entrance.use(arena.ally, {'action': 'climb_in', 'battle': None}, arena.session)
    from natural20.environment_zones import tick_environment_zones
    arena.session.increment_game_time(3605)
    tick_environment_zones(arena.session.maps, event_manager=arena.session.event_manager)
    assert zone._dismissed
    assert 'pocket' not in ' '.join(arena.session.maps.keys())
    for member in (arena.caster, arena.ally):
        assert arena.session.map_for(member) is arena.map
        assert member.allow_targeting()
        assert not is_restricted(member, 'spell')
        assert not member.has_effect('rope_trick')


def test_save_load_round_trip(tmp_path):
    arena, _effect, zone = _cast(tmp_path)
    entrance = zone.entrance()
    entrance.use(arena.caster, {'action': 'climb_in', 'battle': None}, arena.session)
    entrance.use(arena.ally, {'action': 'climb_in', 'battle': None}, arena.session)
    dump = arena.serialize_all()
    session2, _battle2, maps2 = arena.deserialize(dump)
    caster2 = session2.entity_by_uid(arena.caster.entity_uid)
    ally2 = session2.entity_by_uid(arena.ally.entity_uid)
    pocket2 = maps2[zone.pocket_map_name]
    assert session2.map_for(ally2) is pocket2
    assert not ally2.allow_targeting() and not caster2.allow_targeting()
    assert is_restricted(ally2, 'spell')
    zone2 = find_pocket_zone(session2, zone_id=zone.id, battle=None)
    assert zone2 is not None
    assert zone2.map is maps2['field']  # anchored on the outer map
    assert zone2.entrance() is not None and zone2.inner_entrance() is not None
    assert zone2.entrance().zone is zone2
    spell2 = caster2.effects['rope_trick'][0]['effect']
    assert spell2.zone() is zone2
    # climbing out still works after a save/load
    zone2.inner_entrance().use(ally2, {'action': 'climb_out'}, session2)
    assert session2.map_for(ally2) is maps2['field']
    assert ally2.allow_targeting()
    # and dismissing tears the space down again
    caster2.dismiss_effect(spell2)
    assert zone2._dismissed
    assert caster2.allow_targeting()
