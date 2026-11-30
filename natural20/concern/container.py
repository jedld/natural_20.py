import logging

from natural20.utils.steal_detection import evaluate_steal_detection

logger = logging.getLogger(__name__)


class Container:
    def store(self, battle, source, target, items):
        # Backwards-compat: legacy callers passed a list of (item, qty) tuples
        # representing a one-way deposit from source -> target. The web UI now
        # sends the same bidirectional ``{'from': ..., 'to': ...}`` dict used
        # by ``transfer`` so the loot modal can both take and deposit in a
        # single exchange. Detect the dict shape and delegate.
        if isinstance(items, dict) and ('from' in items or 'to' in items):
            return self.transfer(battle, source, target, items)
        for item_with_count in items or []:
            item, qty = item_with_count
            if item not in source.inventory:
                continue

            if qty == 0:
                continue

            if qty > source.inventory[item]['qty']:
                qty = source.inventory[item]['qty']

            source_item = source.deduct_item(item.name, qty)
            target.add_item(item.name, qty, source_item)
            battle.trigger_event("object_received", target, { "item_type" : item.name, "qty" : qty })

    def transfer(self, battle, source, target, items):
        # {'from': {'items': ['healing_potion', 'arrows'], 'qty': ['1', '20']}, 'to': {'items': ['dagger', 'arrows', 'thieves_tools', 'healing_potion'], 'qty': ['0', '0', '0', '0']}}
        # If no items were specified (e.g., automated interactions without UI selection), do nothing safely
        if not items or not isinstance(items, dict):
            return []
        # Rejections ("why could this not move?") for the caller to surface.
        rejections: list = []

        for direction, (src, dst) in [('from', (target, source)), ('to', (source, target))]:
            dir_payload = items.get(direction) or {}
            dir_items = dir_payload.get('items', []) or []
            dir_qtys = dir_payload.get('qty', []) or []
            # Track items taken FROM the container (potential theft)
            # 'from' direction: src=target(container), dst=source(PC)
            items_from_container: list = []
            for item, qty in zip(dir_items, dir_qtys):
                try:
                    qty = int(qty)
                except (TypeError, ValueError):
                    # Skip invalid quantities
                    continue
                logger.debug("transferring %s -> %s %s times", item, dst.label(), qty)
                if item in getattr(src, 'inventory', {}):
                    if qty == 0:
                        continue

                    if qty > src.inventory[item]['qty']:
                        qty = src.inventory[item]['qty']

                    source_entry = src.inventory.get(item)
                    if not self._transfer_destination_accepts(dst, item, qty, source_entry, src, battle, rejections):
                        continue

                    removed_item = src.deduct_item(item, qty)
                    if not removed_item:
                        continue
                    if self._place_creature_on_ground(dst, removed_item, battle, src, rejections):
                        logger.debug("placed creature %s onto the ground", item)
                    elif self._place_object_on_ground(dst, item, removed_item, src, rejections):
                        logger.debug("placed object %s onto the ground", item)
                    else:
                        dst.add_item(item, qty, source_item=removed_item)
                    logger.debug("transferred %s -> %s %s times", item, dst.label(), qty)
                    # Track items taken from container for steal detection
                    if direction == 'from':
                        items_from_container.append({'item': item, 'qty': qty})
                    # Triggers on the source object if supported
                    if hasattr(src, 'resolve_trigger'):
                        src.resolve_trigger(f"{item}_taken", { "target": target })
                        src.resolve_trigger("items_taken", { "target": target })
                    if battle:
                        battle.trigger_event("object_received", dst, { "item_type" :item, "qty" : qty })

        # After all transfers, check if any NPCs noticed the theft
        if items_from_container and hasattr(source, 'is_npc') and not source.is_npc():
            # Source is a PC (not an NPC) - check for steal detection
            try:
                session = getattr(target, 'session', None) or getattr(source, 'session', None)
                if session:
                    detections = evaluate_steal_detection(
                        session,
                        source,
                        target,
                        items_from_container,
                        battle=battle,
                    )
                    # Store detection results for the webapp to consume
                    if not hasattr(source, '_steal_detections'):
                        source._steal_detections = []
                    source._steal_detections.extend(detections)
            except Exception:
                pass

        return rejections

    def _transfer_destination_accepts(self, dst, item_name, qty, source_entry, src, battle, rejections=None):
        from natural20.utils.portable_creature import is_portable_creature_entry, find_drop_position, restore_portable_creature

        if type(dst).__name__ == 'Ground' and is_portable_creature_entry(source_entry, item_name):
            session = getattr(dst, 'session', None) or getattr(src, 'session', None)
            map_obj = getattr(dst, 'map', None)
            if map_obj is None and session is not None:
                map_obj = session.map_for(dst) or session.map_for(src)
            creature = restore_portable_creature(session, source_entry)
            origin = None
            if map_obj is not None:
                try:
                    origin = map_obj.position_of(dst)
                except Exception:
                    origin = map_obj.position_of(src)
            if creature is None or find_drop_position(map_obj, creature, origin) is None:
                self._transfer_reject(src, dst, 'No space to place the body', item_name, rejections)
                return False
            return True

        accept = getattr(dst, 'can_accept_item', None)
        if not callable(accept):
            return True
        ok, reason = accept(item_name, qty, source_item=source_entry)
        if not ok:
            self._transfer_reject(src, dst, reason, item_name, rejections)
            return False
        return True

    def _place_creature_on_ground(self, dst, removed_item, battle, src, rejections=None):
        from natural20.utils.portable_creature import is_portable_creature_entry, place_creature_from_item

        if type(dst).__name__ != 'Ground' or not is_portable_creature_entry(removed_item):
            return False
        session = getattr(dst, 'session', None) or getattr(src, 'session', None)
        map_obj = getattr(dst, 'map', None)
        if map_obj is None and session is not None:
            map_obj = session.map_for(dst) or session.map_for(src)
        origin = None
        if map_obj is not None:
            try:
                origin = map_obj.position_of(dst)
            except Exception:
                try:
                    origin = map_obj.position_of(src)
                except Exception:
                    origin = None
        creature, reason = place_creature_from_item(session, removed_item, map_obj, origin, battle=battle)
        if creature is None:
            self._transfer_reject(src, dst, reason or 'Could not place the body',
                                  removed_item.get('type'), rejections)
            if hasattr(src, 'add_item'):
                src.add_item(removed_item.get('type'), removed_item.get('qty', 1), source_item=removed_item)
            return True
        return True

    def _ground_map_and_origin(self, dst, src):
        session = getattr(dst, 'session', None) or getattr(src, 'session', None)
        map_obj = getattr(dst, 'map', None)
        if map_obj is None and session is not None:
            map_obj = session.map_for(dst) or session.map_for(src)
        origin = None
        if map_obj is not None:
            for anchor in (dst, src):
                try:
                    origin = map_obj.position_of(anchor)
                except Exception:
                    origin = None
                if origin is not None:
                    break
        return session, map_obj, origin

    def _place_object_on_ground(self, dst, item_name, removed_item, src, rejections=None):
        """Set down items with ``placeable_object`` (e.g. a chest) as a map object."""
        from natural20.utils.portable_object import placeable_object_type, place_object_from_item

        if type(dst).__name__ != 'Ground':
            return False
        session = getattr(dst, 'session', None) or getattr(src, 'session', None)
        if not placeable_object_type(session, item_name):
            return False
        qty = int((removed_item or {}).get('qty', 1) or 1)
        session, map_obj, origin = self._ground_map_and_origin(dst, src)
        placed_any = False
        for index in range(qty):
            entry = removed_item if index == 0 else {'type': item_name, 'qty': 1}
            obj, reason = place_object_from_item(session, item_name, entry, map_obj, origin, source=src)
            if obj is None:
                self._transfer_reject(src, dst, reason or 'Could not set that down')
                if hasattr(src, 'add_item'):
                    src.add_item(item_name, qty - index, source_item=entry)
                return True
            placed_any = True
        return placed_any

    def _transfer_reject(self, src, dst, reason, item_name=None, rejections=None):
        if rejections is not None:
            rejections.append({'item': item_name, 'reason': reason,
                               'source': src, 'destination': dst})
        session = getattr(src, 'session', None) or getattr(dst, 'session', None)
        if session is None or not getattr(session, 'event_manager', None):
            return
        session.event_manager.received_event({
            'event': 'message',
            'source': src,
            'target': dst,
            'message': reason,
        })
