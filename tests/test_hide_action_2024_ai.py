"""Tests for 5e-2024 Hide AI scoring delegating to map.can_hide geometry (SRD 5.2.1 p. 183)."""
from natural20.session import Session
from natural20.event_manager import EventManager
from natural20.ruleset.factory import get_ruleset
from natural20.map import Map
from natural20.battle import Battle
from natural20.player_character import PlayerCharacter
from natural20.generic_controller import GenericController


class _StubMap:
    def __init__(self, can_hide_result):
        self._res = can_hide_result
        self.called = False

    def can_hide(self, entity, opts, battle):
        self.called = True
        return self._res, []

    def can_see(self, a, b):
        return False


def test_generic_controller_hide_2024_uses_map_can_hide():
    session = Session(root_path="tests/fixtures", event_manager=EventManager())
    session.ruleset = get_ruleset("5e-2024")
    bmap = Map(session, "maps/empty_map")
    rogue = PlayerCharacter.load(session, "halfling_rogue.yml")
    enemy = PlayerCharacter.load(session, "high_elf_fighter.yml")
    battle = Battle(session, bmap)
    battle.add(rogue, "a", position=(1, 1), token="R")
    battle.add(enemy, "b", position=(5, 1), token="E")
    battle.start(combat_order=[rogue, enemy])

    ctrl = GenericController(session)
    denied = _StubMap(False)
    assert ctrl._score_hide(rogue, battle, denied, [enemy]) == 0.0
    assert denied.called

    allowed = _StubMap(True)
    assert ctrl._score_hide(rogue, battle, allowed, [enemy]) > 0.0
    assert allowed.called
