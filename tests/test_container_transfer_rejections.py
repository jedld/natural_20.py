"""Chest/loot transfer feedback: rejected moves report *why* (issue: looting
an arena chest silently failed when the PC was over carrying capacity).

``Container.transfer`` returns the list of rejections, and the chest/object
loot path turns them into ``type: message`` toasts so the VTT can show them
instead of the items silently not appearing.
"""

from __future__ import annotations

import os
import random

from natural20.concern.container import Container
from natural20.event_manager import EventManager
from natural20.item_library.chest import Chest
from natural20.map import Map
from natural20.player_character import PlayerCharacter
from natural20.session import Session


class _Mover(Container):
    """Container is a mixin; this is the minimal concrete host for tests."""


class _Bag:
    """Minimal inventory holder with a label() like entities/objects."""

    def __init__(self, inventory=None, accept=None):
        self.inventory = inventory or {}
        self._accept = accept  # optional (item_name, qty) -> (bool, reason)

    def label(self):
        return 'Bag'

    def deduct_item(self, item_name, qty=1):
        entry = self.inventory.get(item_name)
        if not entry or entry['qty'] < qty:
            return None
        entry['qty'] -= qty
        if entry['qty'] <= 0:
            self.inventory.pop(item_name)
        return {'type': item_name, 'qty': qty}

    def add_item(self, item_name, qty=1, source_item=None):
        entry = self.inventory.setdefault(item_name, {'type': item_name, 'qty': 0})
        entry['qty'] += qty

    def can_accept_item(self, item_name, qty=1, source_item=None, session=None):
        if self._accept:
            return self._accept(item_name, qty)
        return True, None


def _items_from(names, qtys=None):
    qtys = qtys or ['1'] * len(names)
    return {'from': {'items': names, 'qty': qtys}, 'to': {'items': [], 'qty': []}}


def test_transfer_reports_capacity_rejection():
    actor = _Bag(accept=lambda name, qty: (
        False, 'Exceeds carrying capacity (0.0 lb remaining of 165 lb)'))
    container = _Bag(inventory={'dagger': {'type': 'dagger', 'qty': 1}})
    rejections = _Mover().transfer(None, actor, container, _items_from(['dagger']))
    assert len(rejections) == 1
    assert rejections[0]['item'] == 'dagger'
    assert 'carrying capacity' in rejections[0]['reason']
    # Nothing moved: the item stays where it was.
    assert 'dagger' in container.inventory
    assert 'dagger' not in actor.inventory


def test_transfer_success_returns_no_rejections():
    actor = _Bag()
    container = _Bag(inventory={'dagger': {'type': 'dagger', 'qty': 2}})
    rejections = _Mover().transfer(None, actor, container, _items_from(['dagger'], ['2']))
    assert rejections == []
    assert container.inventory == {}
    assert actor.inventory['dagger']['qty'] == 2


def test_rejection_emits_message_event():
    seen = []
    em = EventManager()
    em.register_event_listener('message', lambda e: seen.append(e))
    session = Session(root_path='templates', event_manager=em)
    actor = _Bag(accept=lambda name, qty: (False, 'No room'))
    actor.session = session
    container = _Bag(inventory={'rope': {'type': 'rope', 'qty': 1}})
    container.session = session
    _Mover().transfer(None, actor, container, _items_from(['rope']))
    assert any('No room' in (e.get('message') or '') for e in seen)


def test_overloaded_looter_gets_toast_not_silence():
    """The dnd_pvp chest repro: an over-capacity PC looting must surface a
    toast (``type: message`` result) rather than silently keep the items."""
    event_manager = EventManager()
    random.seed(1234)
    session = Session(root_path='tests/fixtures', event_manager=event_manager)
    fighter = PlayerCharacter.load(session, os.path.join("high_elf_fighter.yml"))
    battle_map = Map(session, "battle_sim_objects")
    battle_map.place((0, 5), fighter, "G")

    chest = Chest(session, battle_map, {
        'name': 'Arena Cache', 'type': 'chest', 'state': 'opened',
        'inventory': [{'type': 'dagger', 'qty': 1}],
    })
    battle_map.place_object(chest, 2, 5, object_meta={'token': 'C'})

    # Overload the fighter well past carrying capacity.
    fighter.add_item('chain_mail', 30)
    status = fighter.carry_weight_status(session)
    assert status['over_capacity']

    result = chest.use(fighter, {
        'action': 'loot', 'source': fighter, 'target': chest,
        'items': _items_from(['dagger']), 'battle': None,
    })
    assert isinstance(result, list) and result, 'expected toast results'
    toasts = [item for item in result if item.get('type') == 'message']
    assert toasts and 'carrying capacity' in toasts[0]['message']
    assert 'Dagger' in toasts[0]['message']
    # The dagger stayed in the chest (nothing was half-moved).
    assert 'dagger' in chest.inventory
    assert 'dagger' not in fighter.inventory


def test_loot_within_capacity_moves_items():
    event_manager = EventManager()
    random.seed(1234)
    session = Session(root_path='tests/fixtures', event_manager=event_manager)
    fighter = PlayerCharacter.load(session, os.path.join("high_elf_fighter.yml"))
    battle_map = Map(session, "battle_sim_objects")
    battle_map.place((0, 5), fighter, "G")

    chest = Chest(session, battle_map, {
        'name': 'Arena Cache', 'type': 'chest', 'state': 'opened',
        'inventory': [{'type': 'dagger', 'qty': 1}, {'type': 'torch', 'qty': 2}],
    })
    battle_map.place_object(chest, 2, 5, object_meta={'token': 'C'})

    result = chest.use(fighter, {
        'action': 'loot', 'source': fighter, 'target': chest,
        'items': _items_from(['dagger', 'torch'], ['1', '2']), 'battle': None,
    })
    assert result is True
    assert chest.inventory == {}
    assert fighter.inventory['dagger']['qty'] == 1
    assert fighter.inventory['torch']['qty'] == 2
