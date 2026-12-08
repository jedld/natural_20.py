"""Run blocking work off the Socket.IO / eventlet request greenlet."""
from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, TypeVar, Optional

T = TypeVar("T")

_POOL_SIZE = int(os.environ.get("N20_BLOCKING_POOL_SIZE", "4"))
_executor = ThreadPoolExecutor(max_workers=_POOL_SIZE, thread_name_prefix="n20-blocking")
_eventlet_tpool = None
_eventlet_probe_lock = threading.Lock()
# Marks "this thread is already executing a run_blocking payload". A nested
# run_blocking from inside such a worker would queue a second task on the
# same bounded pool that can never start while the outer worker waits ->
# classic executor deadlock. Nested calls run inline instead.
_worker_local = threading.local()


def offload_blocking_enabled() -> bool:
    return os.environ.get("N20_OFFLOAD_BLOCKING", "true").lower() not in {
        "0",
        "false",
        "no",
        "off",
        "disabled",
    }


def _use_eventlet_tpool() -> bool:
    """True only when eventlet is this process's *active* async runtime.

    Merely importing ``eventlet`` is not enough. The dev server runs
    Socket.IO in ``threading`` mode (no monkey patching), so each request
    executes in a plain OS thread; ``tpool.execute`` from such a thread
    creates a nested hub whose waiter switch targets another thread's
    greenlet, raising ``greenlet.error: Cannot switch to a different
    thread`` and hanging the caller forever. Gate on monkey patching, which
    eventlet/gunicorn eventlet workers always perform.
    """
    global _eventlet_tpool
    if _eventlet_tpool is not None:
        return _eventlet_tpool
    with _eventlet_probe_lock:
        if _eventlet_tpool is not None:
            return _eventlet_tpool
        try:
            from eventlet import patcher

            _eventlet_tpool = bool(patcher.is_monkey_patched("socket"))
        except Exception:
            _eventlet_tpool = False
    return _eventlet_tpool


def _worker_body(func: Callable[..., T], args: tuple, kwargs: dict) -> T:
    _worker_local.busy = True
    try:
        return func(*args, **kwargs)
    finally:
        _worker_local.busy = False


def run_blocking(func: Callable[..., T], /, *args, **kwargs) -> T:
    """Execute ``func`` in a real OS thread pool (eventlet tpool or ThreadPoolExecutor).

    Falls back to running ``func`` inline when offloading is disabled or when
    this call is already nested inside a pool worker (prevents exhausting the
    bounded executor with a task that waits on another queued task).
    """
    if not offload_blocking_enabled() or getattr(_worker_local, "busy", False):
        return func(*args, **kwargs)

    if _use_eventlet_tpool():
        from eventlet import tpool

        return tpool.execute(func, *args, **kwargs)

    future = _executor.submit(_worker_body, func, args, kwargs)
    return future.result()


def shutdown_blocking_pool(wait: bool = False) -> None:
    _executor.shutdown(wait=wait)
