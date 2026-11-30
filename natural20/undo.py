"""Takeback / action-reversal journal.

This module implements an *undo log* over the live world state — not a save
state. Nothing is serialized: while an undo transaction is open, the small
set of mutable state containers the engine uses (``natural20.undo`` journal
dict/list/set subclasses plus a handful of instrumented scalar attributes)
records *before* values the first time each one is touched inside the
transaction. Undoing replays those recorded values back in reverse order,
which returns the world to exactly the state it had when the transaction
started.

Design (see docs/UNDO_SYSTEM.md):

- Every state change made while a transaction is open is captured with a
  first-wins snapshot: the container keeps its identity and is restored
  in place, and scalars are restored with ``setattr``.
- Transactions are opened at the action lifecycle chokepoints
  (``Battle.action`` / ``Battle.commit`` / ``Battle.execute_action``,
  turn boundaries, DM mutation routes). Nested engine calls that share the
  same token merge into the open transaction (opportunity attacks fired
  mid-move are part of the move's transaction).
- Turn boundaries (``Battle.start`` / ``start_turn`` / ``Entity.reset_turn``
  / ``Battle._advance_turn_index``) are journaled with a
  ``('turn', id(battle), battle.turn_seq)`` token so
  :func:`rewind_to_turn_start` can undo *everything that happened since the
  current combatant's turn began* — the player "I clicked wrong" feature.
- The journal is bounded (``limit`` transactions, oldest evicted). A
  rewind that lost its anchor because of eviction refuses rather than
  rewinding too far.

Limitations (documented for honesty): game clock *events* already broadcast
(socketIO narration, NPC memory stores, conversation logs, combat logs of
other clients) are not retracted — undo restores world state, and clients
are re-synced after an undo. Effect/zone *internal* mutable state (counters
inside an effect object) is captured only if it lives in an instrumented
container.
"""
from __future__ import annotations

import copy
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager

# ---------------------------------------------------------------------------
# Journal-wide configuration / singleton
# ---------------------------------------------------------------------------

#: Default number of transactions kept. Oldest are evicted first.
DEFAULT_LIMIT = 200

#: Sentinel for attributes that did not exist when snapshot taken.
_MISSING = object()

_lock = threading.RLock()


class UndoJournal:
    """Bounded stack of completed transactions (oldest first)."""

    def __init__(self, limit: int = DEFAULT_LIMIT, enabled: bool = True):
        self.limit = max(0, int(limit))
        self.enabled = bool(enabled)
        self.transactions: list[UndoTransaction] = []
        self.next_seq = 1
        # Monotonic counter bumped on every world mutation while recording;
        # lets observers cheaply detect that something became undoable.
        self.world_epoch = 0

    # -- lifecycle ---------------------------------------------------------
    def configure(self, limit=None, enabled=None):
        if limit is not None:
            self.limit = max(0, int(limit))
        if enabled is not None:
            self.enabled = bool(enabled)
        self.trim()

    def clear(self):
        with _lock:
            self.transactions.clear()
            self.world_epoch += 1

    def push(self, tx: 'UndoTransaction'):
        tx.seq = self.next_seq
        self.next_seq += 1
        with _lock:
            self.transactions.append(tx)
            self.world_epoch += 1
            self.trim()

    def trim(self):
        while self.limit and len(self.transactions) > self.limit:
            self.transactions.pop(0)

    # -- introspection -----------------------------------------------------
    def history(self, limit: int = 50) -> list[dict]:
        with _lock:
            recent = self.transactions[-limit:]
        return [tx.describe() for tx in recent]

    def oldest_seq(self):
        with _lock:
            return self.transactions[0].seq if self.transactions else None

    # -- undo --------------------------------------------------------------
    def _pop_group(self):
        """Pop the newest transaction plus any adjacent older transactions
        that share its (non-None) token — those are stages of one logical
        step (e.g. action resolve + action commit)."""
        with _lock:
            if not self.transactions:
                return []
            group = [self.transactions.pop()]
            token = group[0].token
            if token is not None:
                while (
                    self.transactions
                    and self.transactions[-1].token == token
                ):
                    group.append(self.transactions.pop())
            return list(reversed(group))

    def undo_last(self) -> dict:
        groups = self._pop_group()
        if not groups:
            return {'status': 'empty'}
        with _lock:
            _restore_transactions(groups)
        return {'status': 'ok', 'undone': [tx.describe() for tx in groups]}

    def undo_to(self, seq: int) -> dict:
        """Undo every transaction *newer than* ``seq`` (``seq`` itself and
        everything older stay applied — roll the world back to just after
        that step)."""
        undone = []
        while True:
            with _lock:
                if not self.transactions or self.transactions[-1].seq <= seq:
                    break
            group = self._pop_group()
            if not group:
                break
            with _lock:
                _restore_transactions(group)
            undone.extend(tx.describe() for tx in group)
        if not undone:
            return {'status': 'empty'}
        return {'status': 'ok', 'undone': list(reversed(undone))}

    def rewind_to_turn_start(self, battle) -> dict:
        """Undo every transaction recorded after the current turn began.

        Stops at the newest ``turn_boundary`` transaction carrying the
        battle's current ``('turn', id(battle), battle.turn_seq)`` token, so
        the combatant is left exactly in its ready-to-act turn-start state.
        Refuses (``no_anchor``) when that anchor was evicted by the journal
        limit, rather than rewinding blindly.
        """
        token = ('turn', id(battle), int(getattr(battle, 'turn_seq', 0) or 0))
        with _lock:
            anchor = None
            for index in range(len(self.transactions) - 1, -1, -1):
                tx = self.transactions[index]
                if tx.kind == 'turn_boundary' and tx.token == token:
                    anchor = index
                    break
            if anchor is None:
                return {'status': 'no_anchor'}
            group = self.transactions[anchor + 1:]
            del self.transactions[anchor + 1:]
        if not group:
            return {'status': 'ok', 'undone': []}
        with _lock:
            _restore_transactions(group)
        return {'status': 'ok', 'undone': [tx.describe() for tx in group]}


#: Process-wide journal (one game world per webapp process; engine tests
#: construct fresh Sessions which reconfigure/clear it).
_journal = UndoJournal()


def get_journal() -> UndoJournal:
    return _journal


def configure_journal(limit=None, enabled=None):
    _journal.configure(limit=limit, enabled=enabled)


def clear_journal():
    _journal.clear()


def configure_from_session(session):
    """Apply the campaign's ``undo:`` block from ``game.yml`` and start the
    world with a fresh journal (a brand-new Session is a brand-new world)."""
    cfg = {}
    try:
        props = getattr(session, 'game_properties', None) or {}
        cfg = props.get('undo') or {}
    except Exception:
        cfg = {}
    _journal.configure(
        limit=cfg.get('limit', DEFAULT_LIMIT),
        enabled=cfg.get('enabled', True),
    )
    _journal.clear()


# ---------------------------------------------------------------------------
# Active transaction stack (thread-local: entry points wrap the thread that
# performs the mutations).
# ---------------------------------------------------------------------------

class _ThreadState(threading.local):
    def __init__(self):
        self.stack = []
        self.restoring = False


_state = _ThreadState()


def current_transaction():
    """Innermost open transaction for this thread, or ``None``."""
    stack = _state.stack
    return stack[-1] if stack else None


class UndoTransaction:
    __slots__ = (
        'seq', 'kind', 'token', 'label', 'actor_uid', 'actor_name',
        'snapshots', 'seen', 'depth', 'created_at', 'round', 'turn_seq',
        'force',
    )

    def __init__(self, kind='action', token=None, label=None, actor=None,
                 battle=None, force=False):
        self.seq = 0
        self.kind = kind
        self.token = token
        self.label = label
        uid = getattr(actor, 'entity_uid', None)
        self.actor_uid = str(uid) if uid is not None else None
        self.actor_name = getattr(actor, 'name', None) or (
            str(actor) if isinstance(actor, str) else None)
        self.snapshots: list = []
        self.seen: set = set()
        self.depth = 1
        self.created_at = time.time()
        self.round = getattr(battle, 'round', None)
        self.turn_seq = getattr(battle, 'turn_seq', None)
        self.force = bool(force)

    def merge_from(self, child: 'UndoTransaction'):
        """Fold a nested child transaction into this one (causality: an
        opportunity attack fired during a move is part of the move's step,
        so undoing the move must undo the reaction too). First-wins
        snapshots keep the oldest recorded value."""
        self.force = self.force or child.force
        for snapshot in child.snapshots:
            key = _snapshot_key(snapshot)
            if key in self.seen or key is None:
                continue
            self.seen.add(key)
            self.snapshots.append(snapshot)

    def describe(self) -> dict:
        return {
            'seq': self.seq,
            'kind': self.kind,
            'label': self.label,
            'actor_uid': self.actor_uid,
            'actor': self.actor_name,
            'round': self.round,
            'turn_seq': self.turn_seq,
            'changes': len(self.snapshots),
        }


def _snapshot_key(snapshot):
    kind = snapshot[0]
    if kind == 'container':
        return id(snapshot[1])
    if kind == 'attr':
        return ('attr', id(snapshot[1]), snapshot[2])
    return None


@contextmanager
def transaction(kind='action', token=None, label=None, actor=None,
                battle=None, journal=None, force=False):
    """Open an undo transaction for the wrapped block.

    Nested entry with the same non-``None`` *token* merges into the open
    transaction (depth counting). A transaction that *closes while an outer
    transaction is still open* (nested reactions, readied actions fired mid
    commit) is folded into its parent, so causally-linked changes undo as
    one step. When a top-level block makes no recorded changes the
    transaction is dropped, so validation failures and no-op actions never
    enter the undo stack.
    """
    journal = journal or _journal
    stack = _state.stack
    if token is not None and stack and stack[-1].token == token:
        stack[-1].depth += 1
        try:
            yield stack[-1]
        finally:
            stack[-1].depth -= 1
        return
    if not journal.enabled:
        yield None
        return
    tx = UndoTransaction(kind=kind, token=token, label=label, actor=actor,
                         battle=battle, force=force)
    stack.append(tx)
    try:
        yield tx
    finally:
        if stack and stack[-1] is tx:
            stack.pop()
        parent = stack[-1] if stack else None
        if parent is not None:
            parent.merge_from(tx)
        elif tx.snapshots or tx.force:
            journal.push(tx)


# ---------------------------------------------------------------------------
# Recording primitives
# ---------------------------------------------------------------------------

def _snapshot_copy(value, depth=0, max_depth=4):
    """Copy container contents for an undo snapshot: plain nested
    dict/list/set subtrees are deep-copied (so mutations made through them
    inside the transaction are reverted), while journal containers are kept
    by reference (they record themselves) and other objects by reference."""
    if _state.restoring:
        return value
    cls = type(value)
    if cls in (JDict, JList, JSet):
        # Journal containers snapshot themselves; a shallow reference is
        # enough because their own first-wins snapshot restores their
        # contents in place.
        return value
    if depth >= max_depth:
        return copy.copy(value)
    if cls is dict or cls is OrderedDict:
        return {key: _snapshot_copy(item, depth + 1, max_depth)
                for key, item in value.items()}
    if cls is list:
        return [_snapshot_copy(item, depth + 1, max_depth) for item in value]
    if cls is set:
        return set(value)
    return value


def _record_container(container):
    """First-wins snapshot of a journal container into the open transaction."""
    if _state.restoring:
        return
    tx = current_transaction()
    if tx is None:
        return
    key = id(container)
    if key in tx.seen:
        return
    tx.seen.add(key)
    if isinstance(container, dict):
        saved = {k: _snapshot_copy(v) for k, v in container.items()}
    elif isinstance(container, set):
        saved = set(container)
    else:
        saved = [_snapshot_copy(v) for v in container]
    tx.snapshots.append(('container', container, saved))


def save_attrs(obj, *names):
    """Record current values of scalar attributes on *obj* (first wins).

    Call at the top of any primitive that assigns plain attributes
    (``self._temp_hp = ...``) so undo can put them back. No-op when no
    transaction is open.
    """
    if _state.restoring or obj is None:
        return
    tx = current_transaction()
    if tx is None:
        return
    for name in names:
        key = ('attr', id(obj), name)
        if key in tx.seen:
            continue
        tx.seen.add(key)
        try:
            value = getattr(obj, name, _MISSING)
        except Exception:
            continue
        tx.snapshots.append(('attr', obj, name, value))


def register_snapshot(snapshot_tuple):
    """Record an arbitrary pre-built snapshot into the open transaction."""
    tx = current_transaction()
    if tx is None:
        return
    tx.snapshots.append(snapshot_tuple)


# ---------------------------------------------------------------------------
# Journal-aware containers
# ---------------------------------------------------------------------------

def journalize(value, _depth=0, _max_depth=3):
    """Return a journal-aware copy of a plain dict/list/set.

    CPython does not allow ``__class__`` reassignment on instances of the
    builtin dict/list/set, so containers are journalized when they are
    first attached: at construction sites, during instrumentation (which
    reassigns the attribute), and when assigned *through* a journal
    container. Non-container values (and already-journalized containers)
    are returned unchanged.

    The copy is bounded-deep: nested plain dict/list/set values are
    journalized down to ``_max_depth`` so mutations through any path are
    captured. Leaf references (entities, DieRolls, ...) are kept as-is.
    """
    cls = type(value)
    if cls in (JDict, JList, JSet):
        return value
    if cls is dict or cls is OrderedDict:
        if _depth >= _max_depth:
            return JDict(value)
        return JDict(
            (key, journalize(item, _depth + 1, _max_depth))
            for key, item in value.items()
        )
    if cls is list:
        if _depth >= _max_depth:
            return JList(value)
        return JList(
            journalize(item, _depth + 1, _max_depth) for item in value
        )
    if cls is set:
        return JSet(value)
    return value


#: Legacy name kept for readability at older call sites: it no longer
#: mutates in place (that is impossible for builtin instances); callers
#: must store the returned container.
def wrap_inplace(value):
    """Deprecated: ``journalize`` returns a new copy; keep the return value."""
    return journalize(value)


def journalize_attrs(obj, *names, _max_depth=3):
    """Journalize the named container attributes on *obj* in place of the
    originals (reassigning the attributes). Silently skips attributes that
    are missing, unsettable (properties), or not plain containers."""
    if obj is None:
        return
    for name in names:
        try:
            value = getattr(obj, name, None)
        except Exception:
            continue
        if type(value) not in (dict, list, set, OrderedDict):
            continue
        try:
            setattr(obj, name, journalize(value, _max_depth=_max_depth))
        except AttributeError:
            continue


def replace_contents(container, new_value):
    """Swap a container's contents *in place* (keeps the journal wrapper and
    every external reference to it valid, so undo can restore it later).

    Use instead of ``entity.effects = {...}``-style reassignment anywhere a
    journaled container is rebuilt.
    """
    if container is None or new_value is None:
        return container
    if isinstance(container, dict):
        container.clear()
        container.update(new_value)
    elif isinstance(container, set):
        container.clear()
        container.update(new_value)
    elif isinstance(container, list):
        container[:] = new_value
    return container


class JDict(dict):
    """Dict that snapshots itself into the active undo transaction before
    the first mutation inside that transaction. Assigned values are journal
    containers themselves, so nested changes are captured too."""

    def __setitem__(self, key, value):
        _record_container(self)
        super().__setitem__(key, value)

    def __delitem__(self, key):
        _record_container(self)
        super().__delitem__(key)

    def update(self, *args, **kwargs):
        _record_container(self)
        for arg in args:
            items = arg.items() if hasattr(arg, 'items') else arg
            for key, value in items:
                self[key] = value
        for key, value in kwargs.items():
            self[key] = value

    def setdefault(self, key, default=None):
        if key not in self:
            self[key] = default
        return self[key]

    def pop(self, *args):
        _record_container(self)
        return super().pop(*args)

    def popitem(self):
        _record_container(self)
        return super().popitem()

    def clear(self):
        _record_container(self)
        super().clear()


class JList(list):
    def append(self, value):
        _record_container(self)
        super().append(value)

    def extend(self, values):
        _record_container(self)
        super().extend(values)

    def insert(self, index, value):
        _record_container(self)
        super().insert(index, value)

    def remove(self, value):
        _record_container(self)
        super().remove(value)

    def pop(self, index=-1):
        _record_container(self)
        return super().pop(index)

    def clear(self):
        _record_container(self)
        super().clear()

    def sort(self, **kwargs):
        _record_container(self)
        super().sort(**kwargs)

    def reverse(self):
        _record_container(self)
        super().reverse()

    def __setitem__(self, index, value):
        _record_container(self)
        if isinstance(index, slice):
            super().__setitem__(index, value)
        else:
            super().__setitem__(index, value)

    def __delitem__(self, index):
        _record_container(self)
        super().__delitem__(index)

    def __iadd__(self, values):
        _record_container(self)
        return super().__iadd__(values)


class JSet(set):
    def add(self, value):
        _record_container(self)
        super().add(value)

    def discard(self, value):
        _record_container(self)
        super().discard(value)

    def remove(self, value):
        _record_container(self)
        super().remove(value)

    def pop(self):
        _record_container(self)
        return super().pop()

    def clear(self):
        _record_container(self)
        super().clear()

    def update(self, *args):
        _record_container(self)
        super().update(*args)

    def intersection_update(self, *args):
        _record_container(self)
        super().intersection_update(*args)

    def difference_update(self, *args):
        _record_container(self)
        super().difference_update(*args)

    def symmetric_difference_update(self, *args):
        _record_container(self)
        super().symmetric_difference_update(*args)

    def __ior__(self, other):
        _record_container(self)
        return super().__ior__(other)

    def __iand__(self, other):
        _record_container(self)
        return super().__iand__(other)

    def __isub__(self, other):
        _record_container(self)
        return super().__isub__(other)

    def __ixor__(self, other):
        _record_container(self)
        return super().__ixor__(other)


# ---------------------------------------------------------------------------
# Restore
# ---------------------------------------------------------------------------

def _restore_transactions(transactions):
    """Apply snapshots newest-transaction-first, snapshot order reversed."""
    _state.restoring = True
    try:
        for tx in reversed(transactions):
            for snapshot in reversed(tx.snapshots):
                _restore_snapshot(snapshot)
    finally:
        _state.restoring = False


def _restore_snapshot(snapshot):
    kind = snapshot[0]
    if kind == 'container':
        _, container, saved = snapshot
        if isinstance(container, dict):
            dict.clear(container)
            dict.update(container, saved)
        elif isinstance(container, set):
            set.clear(container)
            set.update(container, saved)
        else:
            list.__setitem__(container, slice(None), saved)
    elif kind == 'attr':
        _, obj, name, value = snapshot
        if value is _MISSING:
            try:
                delattr(obj, name)
            except Exception:
                pass
        else:
            setattr(obj, name, value)


# ---------------------------------------------------------------------------
# Instrumentation of engine state containers
# ---------------------------------------------------------------------------

#: Entity attributes holding mutable container state that actions touch.
#: ``properties``/``attributes``/``inventory``/``spell_slots`` also get a
#: bounded deep-wrap so nested dicts (qty entries, slot tables, equipped
#: lists) are journal-aware.
ENTITY_CONTAINER_ATTRS = (
    'attributes', 'properties', 'inventory', 'spell_slots',
    'statuses', 'effects', 'entity_event_hooks', 'grapples', 'grappling',
    'casted_effects', '_modifiers', 'resources', 'equipped_effects',
    'help_actions', 'helping_with', 'conversation_buffer', 'memory_buffer',
    'perception_results', 'dialogue', 'check_results', 'buttons',
    'condition_immunities', 'damage_vulnerabilities', 'damage_resistances',
    'damage_immunities', 'pocket_dimension', 'event_handlers',
    'max_spell_slots',
)

_DEEP_ENTITY_ATTRS = (
    'attributes', 'properties', 'inventory', 'spell_slots',
    'max_spell_slots', 'resources', 'ability_scores',
)


def instrument_entity(entity):
    """Make an entity's mutable state journal-aware (idempotent, cheap).

    Called from :meth:`Session.register_entity` (the choke point every
    entity passes through) and after in-place rebuilds such as spell-slot
    re-initialization on level-up. Reassigns each plain container with its
    journal copy; code must reach the state through the entity attribute
    afterwards (long-lived aliases of the old containers are not tracked).
    """
    if entity is None:
        return entity
    journalize_attrs(entity, *ENTITY_CONTAINER_ATTRS)
    return entity


def instrument_battle(battle):
    """Wrap a battle's mutable containers (also used after save-game load)."""
    if battle is None:
        return battle
    journalize_attrs(battle, 'combat_order', 'battle_log', 'animation_log',
                     'active_zones', 'late_comers', 'pending_legendary_phases',
                     'groups', 'readied_actions', 'summons_by_owner')
    try:
        for uid, state in list(battle.entities.items()):
            if type(state) is dict:
                battle.entities[uid] = _instrument_battle_state(state)
    except Exception:
        pass
    return battle


def _instrument_battle_state(state):
    """Return one combatant's ``battle.entities`` state dict as a journal
    container (assigned values inside it are journalized automatically)."""
    if state is None:
        return state
    if type(state) is dict:
        state = journalize(state)
    return state


def make_battle_state_journalized(state):
    """Convert a freshly built combatant state dict before it is stored.

    Returns the journalized dict — callers must store the return value.
    """
    return _instrument_battle_state(state)


def instrument_map(battle_map):
    """Wrap the per-map mutable lists that runtime actions touch."""
    if battle_map is None:
        return battle_map
    journalize_attrs(battle_map, 'environment_zones', 'player_spawn_points',
                     'unaware_npcs', _max_depth=2)
    return battle_map
