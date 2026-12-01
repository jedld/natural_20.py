import copy

# Extra fields copied on inventory snapshots / YAML rows (containers, corpses, etc.).
INVENTORY_METADATA_KEYS = (
    'room_label',
    'room_landmark',
    'notify_npc',
    'source_entity_uid',
    'is_creature',
    'entity_uid',
    'creature_kind',
    'size',
    'weight',
    'label',
    'payload',
    'image',
    'crafted_by',
    'uses_remaining',
)


def item_unit_uses(entry, qty=None):
    if not isinstance(entry, dict) or (entry.get('type') or entry.get('item')) != 'healers_kit':
        return None
    count = int(entry.get('qty', 0) if qty is None else qty)
    uses = entry.get('uses_remaining')
    if isinstance(uses, list):
        return (list(uses) + [10] * count)[:count]
    if uses is not None and count:
        return [int(uses)] + [10] * (count - 1)
    return [10] * count


def _copy_inventory_metadata(source, dest):
    if not isinstance(source, dict) or dest is None:
        return dest
    for key in INVENTORY_METADATA_KEYS:
        if source.get(key) is not None and dest.get(key) is None:
            dest[key] = copy.deepcopy(source.get(key))
    return dest


def snapshot_inventory_entry(entry, amount=None):
    """Build a detached inventory stack snapshot for transfers."""
    if not entry or not isinstance(entry, dict):
        return None

    try:
        stack_qty = int(entry.get('qty', 0) or 0)
    except (TypeError, ValueError):
        stack_qty = 0

    if amount is None:
        removed_qty = stack_qty
    else:
        try:
            removed_qty = max(0, int(amount))
        except (TypeError, ValueError):
            removed_qty = stack_qty
    if stack_qty > 0:
        removed_qty = min(removed_qty, stack_qty)

    item_type = entry.get('type') or entry.get('item')
    snapshot = {
        'type': item_type,
        'qty': removed_qty,
    }

    # Container contents move with the last unit removed from this stack.
    if stack_qty > 0 and removed_qty >= stack_qty:
        if entry.get('contents') is not None:
            snapshot['contents'] = copy.deepcopy(entry.get('contents', []))
        if entry.get('is_container'):
            snapshot['is_container'] = True

    _copy_inventory_metadata(entry, snapshot)
    uses = item_unit_uses(entry, stack_qty)
    if uses is not None:
        snapshot['uses_remaining'] = uses[:removed_qty]
    return snapshot


def _pool_contents(existing, received):
    """Combine two container content lists so stacking containers never drops items."""
    pooled = [dict(row) for row in (existing or []) if isinstance(row, dict)]
    for row in received or []:
        if not isinstance(row, dict):
            continue
        row_type = row.get('type') or row.get('item')
        match = None
        if not row.get('is_creature'):
            for current in pooled:
                if not current.get('is_creature') and (current.get('type') or current.get('item')) == row_type:
                    match = current
                    break
        if match is None:
            pooled.append(copy.deepcopy(row))
        else:
            merge_inventory_entry(match, row, int(row.get('qty', 1) or 1))
    return pooled


def merge_inventory_entry(existing_entry, received_entry, amount=1):
    """Merge a received stack snapshot into an existing inventory entry."""
    try:
        add_qty = max(0, int(amount))
    except (TypeError, ValueError):
        add_qty = 0
    existing_qty = int(existing_entry.get('qty', 0) or 0)
    existing_uses = item_unit_uses(existing_entry, existing_qty)
    received_uses = item_unit_uses(received_entry, add_qty)
    existing_entry['qty'] = existing_qty + add_qty
    if existing_uses is not None:
        existing_entry['uses_remaining'] = existing_uses + (received_uses if received_uses is not None else [10] * add_qty)

    if not received_entry or not isinstance(received_entry, dict):
        return existing_entry

    received_contents = received_entry.get('contents')
    if received_contents is not None and not existing_entry.get('contents'):
        existing_entry['contents'] = copy.deepcopy(received_contents)
    elif received_contents:
        existing_entry['contents'] = _pool_contents(existing_entry.get('contents'), received_contents)
    if received_entry.get('is_container'):
        existing_entry['is_container'] = True
    _copy_inventory_metadata(received_entry, existing_entry)
    return existing_entry


def yaml_inventory_source_item(entry: dict) -> dict | None:
    """Build an ``add_item`` source snapshot from a map/YAML inventory row."""
    if not isinstance(entry, dict):
        return None
    item_type = entry.get('type') or entry.get('item')
    if not item_type:
        return None
    try:
        qty = max(1, int(entry.get('qty', 1)))
    except (TypeError, ValueError):
        qty = 1
    source = {
        'type': str(item_type),
        'qty': qty,
    }
    if entry.get('contents') is not None:
        source['contents'] = copy.deepcopy(entry.get('contents') or [])
        source['is_container'] = True
    elif entry.get('is_container'):
        source['contents'] = []
        source['is_container'] = True
    _copy_inventory_metadata(entry, source)
    return source


def serialize_inventory_for_yaml(inventory: dict | None) -> list[dict] | None:
    """Serialize a runtime inventory dict back to YAML-style rows (with contents)."""
    if not inventory:
        return None
    rows = []
    for item_type, entry in inventory.items():
        if not isinstance(entry, dict):
            continue
        try:
            qty = int(entry.get('qty', 0) or 0)
        except (TypeError, ValueError):
            qty = 0
        if qty <= 0:
            continue
        row = {
            'type': entry.get('type') or entry.get('item') or item_type,
            'qty': qty,
        }
        if entry.get('contents') is not None:
            row['contents'] = copy.deepcopy(entry.get('contents') or [])
        if entry.get('is_container'):
            row['is_container'] = True
        _copy_inventory_metadata(entry, row)
        rows.append(row)
    return rows


class Inventory:
    def _resolve_session(self, session=None):
        return session or getattr(self, 'session', None)

    def _item_definition(self, item_name, session=None):
        session = self._resolve_session(session)
        if session is None:
            return {}
        try:
            return session.load_thing(item_name) or {}
        except Exception:
            return {}

    def _item_weight_lbs(self, item_name, session=None, qty=1, entry=None):
        if isinstance(entry, dict) and entry.get('weight') is not None:
            try:
                weight = float(entry.get('weight') or 0)
            except (TypeError, ValueError):
                weight = 0.0
        else:
            definition = self._item_definition(item_name, session)
            try:
                weight = float(definition.get('weight') or 0)
            except (TypeError, ValueError):
                weight = 0.0
        try:
            amount = max(0, int(qty))
        except (TypeError, ValueError):
            amount = 1
        return weight * amount

    def _content_weight_lbs(self, content, session=None):
        content_type = (content or {}).get('type') or (content or {}).get('item')
        return self._item_weight_lbs(content_type, session, (content or {}).get('qty', 1), entry=content)

    def load_inventory(self):
        self.inventory = {}
        for inventory in self.properties.get('inventory', []):
            inventory_type = inventory.get('type') or inventory.get('item')
            inventory_qty = inventory.get('qty', 1)
            if inventory_type:
                if inventory_type not in self.inventory:
                    self.inventory[inventory_type] = {
                        'type': inventory_type,
                        'qty': 0,
                        'contents': [],
                    }
                existing_uses = item_unit_uses(self.inventory[inventory_type])
                new_uses = item_unit_uses(inventory, inventory_qty)
                self.inventory[inventory_type]['qty'] += inventory_qty
                if existing_uses is not None:
                    self.inventory[inventory_type]['uses_remaining'] = existing_uses + (new_uses or [])
                if 'contents' in inventory:
                    existing_contents = self.inventory[inventory_type].get('contents', [])
                    for content_item in inventory.get('contents', []):
                        content_type = content_item.get('type') or content_item.get('item')
                        content_qty = content_item.get('qty', 1)
                        found = False
                        for ec in existing_contents:
                            if (ec.get('type') or ec.get('item')) == content_type:
                                merge_inventory_entry(ec, content_item, content_qty)
                                found = True
                                break
                        if not found:
                            existing_contents.append(snapshot_inventory_entry(content_item, content_qty))
                    self.inventory[inventory_type]['contents'] = existing_contents
        self._ensure_container_flags(self._resolve_session())
        return self.inventory

    def _ensure_container_flags(self, session=None):
        if session is None:
            return
        for item_name, item_data in (self.inventory or {}).items():
            definition = self._item_definition(item_name, session)
            if definition.get('type') == 'container' or definition.get('container'):
                item_data.setdefault('contents', [])
                item_data['is_container'] = True

    def is_container(self, item_name, session=None):
        """Check if an item is a container (YAML type or stored contents)."""
        item_data = self.inventory.get(item_name)
        if not item_data:
            return False
        if item_data.get('contents') or item_data.get('is_container'):
            return True
        definition = self._item_definition(item_name, session)
        return definition.get('type') == 'container' or bool(definition.get('container'))

    def container_capacity_lbs(self, item_name, session=None):
        definition = self._item_definition(item_name, session)
        raw = definition.get('capacity_lbs', definition.get('capacity_weight_lbs'))
        if raw is None:
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    def container_capacity_cu_ft(self, item_name, session=None):
        definition = self._item_definition(item_name, session)
        raw = definition.get('capacity_cu_ft', definition.get('capacity_volume_cu_ft'))
        if raw is None:
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    def container_max_item_size(self, item_name, session=None):
        """Largest size category this container will accept (e.g. small)."""
        from natural20.utils.item_size import default_container_max_item_size

        definition = self._item_definition(item_name, session)
        return default_container_max_item_size(definition)

    def container_extradimensional(self, item_name, session=None):
        """True when container contents should not add to the carrier's encumbrance."""
        definition = self._item_definition(item_name, session)
        if definition.get('extradimensional') or definition.get('extradimensional_space'):
            return True
        if definition.get('contents_exclude_from_carry_weight'):
            return True
        return False

    def container_counts_toward_carry_weight(self, item_name, session=None):
        """Normal containers add their own weight plus contents; extradimensional do not."""
        return not self.container_extradimensional(item_name, session)

    def get_container_contents(self, item_name):
        item_data = self.inventory.get(item_name)
        if not item_data:
            return []
        return list(item_data.get('contents', []))

    def iter_nested_inventory(self):
        """Yield ``(container_name, content_entry)`` for items stored in containers."""
        for container_name, entry in (self.inventory or {}).items():
            if not isinstance(entry, dict):
                continue
            for content in entry.get('contents') or []:
                if isinstance(content, dict):
                    yield container_name, content

    def contents_weight(self, item_name, session=None):
        total = 0.0
        for content in self.get_container_contents(item_name):
            content_type = content.get('type') or content.get('item')
            if not content_type and not content.get('is_creature'):
                continue
            total += self._content_weight_lbs(content, session)
        return total

    def container_status(self, item_name, session=None):
        session = self._resolve_session(session)
        contents = self.get_container_contents(item_name)
        weight_used = self.contents_weight(item_name, session)
        capacity_lbs = self.container_capacity_lbs(item_name, session)
        capacity_cu_ft = self.container_capacity_cu_ft(item_name, session)
        enriched = []
        for content in contents:
            content_type = content.get('type') or content.get('item')
            definition = self._item_definition(content_type, session)
            can_equip = False
            if hasattr(self, 'check_equip') and content_type and not content.get('is_creature'):
                try:
                    can_equip = self.check_equip(content_type) == 'ok'
                except Exception:
                    can_equip = False
            enriched.append({
                'type': content_type,
                'name': content_type,
                'qty': content.get('qty', 1),
                'label': content.get('label') or definition.get('label') or definition.get('name') or content_type,
                'weight': content.get('weight', definition.get('weight')),
                'weight_total': self._content_weight_lbs(content, session),
                'size': content.get('size') or definition.get('size'),
                'is_creature': bool(content.get('is_creature')),
                'usable': bool(definition.get('usable')),
                'consumable': bool(definition.get('consumable')),
                'equippable': can_equip,
                'item_type': definition.get('type'),
                'image': definition.get('image', content_type),
                'icon': definition.get('icon') or (
                    f"/assets/items/{definition.get('image', content_type)}.png"
                    if content_type else None
                ),
            })
        return {
            'container': item_name,
            'label': self._item_definition(item_name, session).get('label')
            or self._item_definition(item_name, session).get('name')
            or item_name,
            'contents': enriched,
            'weight_used_lbs': round(weight_used, 2),
            'capacity_lbs': capacity_lbs,
            'capacity_cu_ft': capacity_cu_ft,
            'max_item_size': self.container_max_item_size(item_name, session),
            'weight_remaining_lbs': None if capacity_lbs is None else round(max(0.0, capacity_lbs - weight_used), 2),
            'extradimensional': self.container_extradimensional(item_name, session),
            'counts_toward_carry_weight': self.container_counts_toward_carry_weight(item_name, session),
        }

    def can_fit_in_container(self, item_name, content_item, content_qty=1, session=None, source_item=None):
        from natural20.utils.item_size import resolve_item_size, size_allows
        from natural20.utils.portable_creature import is_portable_creature_entry

        session = self._resolve_session(session)
        source_item = source_item or (self.inventory or {}).get(content_item)
        if not self.is_container(item_name, session):
            if item_name not in (self.inventory or {}):
                return False, 'Item is not a container'
            if session is not None:
                definition = self._item_definition(item_name, session)
                if definition.get('type') != 'container' and not definition.get('container'):
                    return False, 'Item is not a container'
        if content_item == item_name:
            return False, 'A container cannot hold itself'
        if self.is_container(content_item, session):
            return False, 'Nested containers are not supported'
        try:
            qty = max(1, int(content_qty))
        except (TypeError, ValueError):
            qty = 1

        definition = self._item_definition(content_item, session) if session is not None else {}
        is_creature = is_portable_creature_entry(source_item, content_item)
        if session is not None and not definition and not is_creature:
            return False, f'Unknown item: {content_item}'

        item_size = resolve_item_size(content_item, session, source_item, definition)
        max_size = self.container_max_item_size(item_name, session)
        if max_size and not size_allows(item_size, max_size):
            return False, (
                f'{item_name} cannot hold {item_size} items '
                f'(max {max_size})'
            )

        if session is None:
            return True, None

        added_weight = self._item_weight_lbs(content_item, session, qty, entry=source_item)
        capacity_lbs = self.container_capacity_lbs(item_name, session)
        if capacity_lbs is not None:
            projected = self.contents_weight(item_name, session) + added_weight
            if projected > capacity_lbs + 1e-6:
                remaining = max(0.0, capacity_lbs - self.contents_weight(item_name, session))
                return False, (
                    f'Not enough room in {item_name} '
                    f'({remaining:.1f} lb remaining of {capacity_lbs:.0f} lb capacity)'
                )

        capacity_cu_ft = self.container_capacity_cu_ft(item_name, session)
        item_bulk = (definition or {}).get('bulk_cu_ft', (definition or {}).get('volume_cu_ft'))
        if capacity_cu_ft is not None and item_bulk is not None:
            try:
                added_volume = float(item_bulk) * qty
            except (TypeError, ValueError):
                added_volume = 0.0
            used_volume = 0.0
            for content in self.get_container_contents(item_name):
                content_type = content.get('type') or content.get('item')
                content_def = self._item_definition(content_type, session)
                bulk = content_def.get('bulk_cu_ft', content_def.get('volume_cu_ft'))
                if bulk is None:
                    continue
                try:
                    used_volume += float(bulk) * int(content.get('qty', 1))
                except (TypeError, ValueError):
                    continue
            if used_volume + added_volume > capacity_cu_ft + 1e-6:
                return False, f'Not enough space in {item_name} ({capacity_cu_ft:.1f} cu ft capacity)'

        return True, None

    def add_to_container(self, item_name, content_item, content_qty=1, session=None, source_item=None):
        ok, _reason = self.add_to_container_checked(
            item_name, content_item, content_qty, session=session, source_item=source_item,
        )
        return ok

    def add_to_container_checked(self, item_name, content_item, content_qty=1, session=None, source_item=None):
        session = self._resolve_session(session)
        source_item = source_item or (self.inventory or {}).get(content_item)
        can_fit, reason = self.can_fit_in_container(
            item_name, content_item, content_qty, session=session, source_item=source_item,
        )
        if not can_fit:
            return False, reason

        if not self.is_container(item_name, session):
            if item_name in self.inventory:
                self.inventory[item_name]['contents'] = []
                self.inventory[item_name]['is_container'] = True
            else:
                return False, 'Container not found in inventory'

        try:
            qty = max(1, int(content_qty))
        except (TypeError, ValueError):
            qty = 1

        from natural20.utils.portable_creature import is_portable_creature_entry

        contents = self.inventory[item_name].get('contents', [])
        unique = is_portable_creature_entry(source_item, content_item)
        if not unique:
            for content in contents:
                if (content.get('type') or content.get('item')) == content_item:
                    merge_inventory_entry(content, source_item, qty)
                    self.inventory[item_name]['contents'] = contents
                    return True, None

        row = {'type': content_item, 'qty': qty}
        if isinstance(source_item, dict):
            _copy_inventory_metadata(source_item, row)
            uses = item_unit_uses(source_item, qty)
            if uses is not None:
                row['uses_remaining'] = uses
        contents.append(row)
        self.inventory[item_name]['contents'] = contents
        return True, None

    def remove_from_container(self, item_name, content_item, content_qty=1):
        contents = self.inventory.get(item_name, {}).get('contents', [])
        try:
            qty = max(1, int(content_qty))
        except (TypeError, ValueError):
            qty = 1

        for index, content in enumerate(contents):
            if (content.get('type') or content.get('item')) == content_item:
                removed = snapshot_inventory_entry(content, qty)
                current_qty = content.get('qty', 0)
                if current_qty <= qty:
                    contents.pop(index)
                else:
                    content['qty'] = current_qty - qty
                    uses = item_unit_uses(content, current_qty)
                    if uses is not None:
                        content['uses_remaining'] = uses[qty:]
                self.inventory[item_name]['contents'] = contents
                return removed
        return False

    def stowable_inventory_items(self, container_name, session=None):
        """Top-level inventory items that may be placed into a container."""
        session = self._resolve_session(session)
        stowable = []
        equipped_names = set()
        if hasattr(self, 'equipped_items'):
            try:
                equipped_names = {item.get('name') for item in self.equipped_items() if item.get('name')}
            except Exception:
                equipped_names = set()

        for item_name, item_data in (self.inventory or {}).items():
            if item_name == container_name:
                continue
            if item_name in equipped_names:
                continue
            if self.is_container(item_name, session):
                continue
            qty = int(item_data.get('qty', 0) or 0)
            if qty <= 0:
                continue
            definition = self._item_definition(item_name, session)
            stowable.append({
                'name': item_name,
                'label': item_data.get('label') or definition.get('label') or definition.get('name') or item_name,
                'qty': qty,
                'weight': item_data.get('weight', definition.get('weight')),
                'size': item_data.get('size') or definition.get('size'),
            })
        return stowable

    def stow_item(self, container_name, item_name, qty=1, session=None):
        session = self._resolve_session(session)
        try:
            amount = max(1, int(qty))
        except (TypeError, ValueError):
            amount = 1

        inventory_entry = self.inventory.get(item_name)
        if not inventory_entry or int(inventory_entry.get('qty', 0) or 0) < amount:
            return False, 'Not enough of that item in your inventory'

        source = snapshot_inventory_entry(inventory_entry, amount)
        ok, reason = self.add_to_container_checked(
            container_name, item_name, amount, session=session, source_item=source,
        )
        if not ok:
            return False, reason

        self.deduct_item(item_name, amount)
        return True, None

    def retrieve_item(self, container_name, item_name, qty=1, session=None):
        session = self._resolve_session(session)
        try:
            amount = max(1, int(qty))
        except (TypeError, ValueError):
            amount = 1

        removed = self.remove_from_container(container_name, item_name, amount)
        if not removed:
            return False, 'Item not found in container'

        self.add_item(item_name, amount, source_item=removed if isinstance(removed, dict) else None)
        return True, None

    def carry_weight_status(self, session=None):
        """Summarize carried weight for UI and encumbrance checks."""
        session = self._resolve_session(session)
        items_weight = 0.0
        equipped_weight = 0.0

        if hasattr(self, 'inventory_items'):
            for item in self.inventory_items(session):
                try:
                    weight = float(item.get('weight') or 0)
                    qty = int(item.get('qty', 1) or 1)
                except (TypeError, ValueError):
                    weight = 0.0
                    qty = 1
                items_weight += weight * qty
        else:
            for item_name, item_data in (self.inventory or {}).items():
                try:
                    qty = int(item_data.get('qty', 0) or 0)
                except (TypeError, ValueError):
                    qty = 0
                if qty <= 0:
                    continue
                items_weight += self._item_weight_lbs(item_name, session, qty)

        if hasattr(self, 'equipped_items'):
            for item in self.equipped_items():
                try:
                    equipped_weight += float(item.get('weight') or 0)
                except (TypeError, ValueError):
                    continue

        container_contents_weight = self.nested_inventory_weight(session)
        total_weight = items_weight + equipped_weight + container_contents_weight

        capacity = None
        if hasattr(self, 'carry_capacity'):
            try:
                capacity = float(self.carry_capacity())
            except Exception:
                capacity = None

        extradimensional = []
        for item_name in (self.inventory or {}):
            if not self.is_container(item_name, session):
                continue
            if not self.container_extradimensional(item_name, session):
                continue
            contents_weight = self.contents_weight(item_name, session)
            definition = self._item_definition(item_name, session)
            try:
                container_weight = float(definition.get('weight') or 0)
            except (TypeError, ValueError):
                container_weight = 0.0
            extradimensional.append({
                'name': item_name,
                'label': definition.get('label') or definition.get('name') or item_name,
                'contents_weight_lbs': round(contents_weight, 2),
                'carry_weight_lbs': round(container_weight, 2),
            })

        return {
            'weight_lbs': round(total_weight, 1),
            'items_weight_lbs': round(items_weight, 1),
            'equipped_weight_lbs': round(equipped_weight, 1),
            'container_contents_weight_lbs': round(container_contents_weight, 1),
            'carry_capacity_lbs': capacity,
            'remaining_lbs': None if capacity is None else round(max(0.0, capacity - total_weight), 1),
            'over_capacity': capacity is not None and total_weight > capacity + 1e-6,
            'encumbered': capacity is not None and total_weight > capacity + 1e-6,
            'heavily_encumbered': capacity is not None and total_weight > (capacity * 2.0) + 1e-6,
            'extradimensional_containers': extradimensional,
            'strength': (getattr(self, 'ability_scores', None) or {}).get('str'),
        }

    def nested_inventory_weight(self, session=None):
        session = self._resolve_session(session)
        total = 0.0
        for item_name in (self.inventory or {}):
            if not self.is_container(item_name, session):
                continue
            if self.container_extradimensional(item_name, session):
                continue
            total += self.contents_weight(item_name, session)
        return total
