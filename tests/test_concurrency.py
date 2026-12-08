import os
import threading

import pytest

from natural20.concurrency import (
    _use_eventlet_tpool,
    offload_blocking_enabled,
    run_blocking,
)


def test_run_blocking_executes_callable():
    assert run_blocking(lambda x: x + 1, 41) == 42


def test_run_blocking_respects_disable_env(monkeypatch):
    monkeypatch.setenv("N20_OFFLOAD_BLOCKING", "false")
    assert not offload_blocking_enabled()
    calls = []

    def fn():
        calls.append(1)
        return "ok"

    assert run_blocking(fn) == "ok"
    assert calls == [1]


def test_tpool_only_when_eventlet_is_the_active_runtime():
    """The dev server imports eventlet but runs Socket.IO in threading mode.

    Regression: ``tpool.execute`` from a plain OS thread (a request handler
    on the un-monkey-patched dev server) creates a nested hub whose greenlet
    switch lands on another thread, and the call hangs forever — this is
    what stalled every player-instruction step ("move to the nearest chest"
    stuck at "Starting..."). The tpool path must only be chosen when
    eventlet actually monkey patched the process.
    """
    pytest.importorskip("eventlet")
    from eventlet import patcher

    assert _use_eventlet_tpool() == bool(patcher.is_monkey_patched("socket"))


def test_run_blocking_from_plain_thread_does_not_hang():
    """A request thread (threading-mode server) must get its result back."""
    result = {}

    def worker():
        result['value'] = run_blocking(lambda x: x * 2, 21)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    t.join(timeout=10)
    assert not t.is_alive(), "run_blocking hung inside a plain OS thread"
    assert result.get('value') == 42


def test_nested_run_blocking_runs_inline():
    """Nested offloads must not queue behind themselves on the bounded pool."""

    def outer():
        return run_blocking(lambda: run_blocking(lambda: 'deep') + '!')

    # Saturate the pool: every worker is stuck in `outer`, so a nested
    # submit would deadlock a naive implementation.
    pool = run_blocking(outer)
    assert pool == 'deep!'

