"""Tests for Shield human any-hit offer with blocks_attack preview and OA provoking-square
sight + Charmed exclusion (SRD 5.2.1 pp. 162, 185, 190)."""
from natural20.session import Session
from natural20.event_manager import EventManager
from natural20.ruleset.factory import get_ruleset
from natural20.map import Map
from natural20.battle import Battle
from natural20.player_character import PlayerCharacter
from natural20.utils.movement import opportunity_attack_list


def test_oa_excludes_charmed_enemy_and_checks_provoking_square_sight():
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset("5e-2024")
    bmap = Map(session, "maps/empty_map")
    mover = PlayerCharacter.load(session, "halfling_rogue.yml")
    enemy = PlayerCharacter.load(session, "high_elf_fighter.yml")
    battle = Battle(session, bmap)
    battle.add(mover, "a", position=(2, 1), token="M")
    battle.add(enemy, "b", position=(1, 1), token="E")
    battle.start(combat_order=[mover, enemy])

    calls = []
    # Unseen at provoking square -> no OA
    bmap.can_see = lambda a, b, entity_2_pos=None: (calls.append(entity_2_pos) or False)
    assert opportunity_attack_list(mover, [(2, 1), (3, 1)], battle, bmap) == []
    assert (2, 1) in calls

    # Seen at provoking square -> OA offered
    calls.clear()
    bmap.can_see = lambda a, b, entity_2_pos=None: (calls.append(entity_2_pos) or True)
    oas = opportunity_attack_list(mover, [(2, 1), (3, 1)], battle, bmap)
    assert len(oas) == 1 and oas[0]["source"] is enemy
    assert (2, 1) in calls

    # Charmed by mover -> OA excluded. Real charm state: apply_charm stores
    # the charmer in enemy.attributes['charmed_by'] and syncs the 'charmed'
    # status; is_charmed_by(enemy, mover) reads that table back.
    from natural20.utils.monster_traits import apply_charm
    assert apply_charm(enemy, mover) is True
    assert opportunity_attack_list(mover, [(2, 1), (3, 1)], battle, bmap) == []
