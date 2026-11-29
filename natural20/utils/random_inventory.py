"""``random_inventory:`` — random loot rolled once when an object spawns.

Object/chest YAML rows::

    random_inventory:
      - pick: 1                     # how many entries to draw (default 1)
        from: [item_key_a, item_key_b, item_key_c]
      - pick: 1
        qty: 2                      # quantity per drawn item (default 1)
        from: [healing_potion]

Each row draws without replacement from ``from`` (use ``pick: all`` to take
the whole pool) and the result is merged into the object's normal
``inventory:``. The roll happens at instantiation (map load / spawn), so the
contents are stable afterwards: chests persist their materialized inventory
through save/load (``Chest.to_dict``).
"""

from __future__ import annotations

import random
from typing import List


def roll_random_inventory(rows, rng=None) -> List[dict]:
    """Return ``[{type, qty}]`` draws for the authored ``random_inventory`` rows."""
    rng = rng or random
    out: List[dict] = []
    if isinstance(rows, dict):
        rows = [rows]
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        pool = [str(key) for key in (row.get('from') or []) if key]
        if not pool:
            continue
        pick = row.get('pick', 1)
        if pick in ('all', '*', None):
            chosen = list(pool)
        else:
            try:
                count = max(1, int(pick))
            except (TypeError, ValueError):
                count = 1
            chosen = rng.sample(pool, min(count, len(pool)))
        try:
            qty = max(1, int(row.get('qty', 1) or 1))
        except (TypeError, ValueError):
            qty = 1
        out.extend({'type': key, 'qty': qty} for key in chosen)
    return out
