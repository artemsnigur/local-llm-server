"""A small priority-aware asyncio execution pool with per-key request coalescing.

Typical use::

    pool = Pool(4)
    value = await pool.run(fetch, key="user:1", priority=5, timeout=10, retries=2)
    await pool.close()
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
from typing import Any, Callable, Optional

__all__ = ["Pool"]


class _Entry:
    """One unit of execution (possibly shared by several callers via ``key``)."""

    QUEUED = "queued"
    RUNNING = "running"
    DROPPED = "dropped"

    __slots__ = (
        "pool", "key", "fn", "timeout", "retries", "priority", "seq",
        "futures", "state", "settled", "task",
    )

    def __init__(self, pool: "Pool", key: Any, fn: Callable[[], Any],
                 timeout: Optional[float], retries: int,
                 priority: int, seq: int) -> None:
        self.pool = pool
        self.key = key
        self.fn = fn
        self.timeout = timeout
        self.retries = retries
        self.priority = priority
        self.seq = seq
        self.futures: list = []
        self.state = _Entry.QUEUED
        self.settled = False
        self.task: Optional[asyncio.Future] = None

    # -- resolution ------------------------------------------------------
    def settle(self, result: Any = None, exc: Optional[BaseException] = None) -> None:
        if self.settled:
            return
        self.settled = True
        for fut in self.futures:
            if fut.done():
                continue
            if exc is None:
                fut.set_result(result)
            else:
                fut.set_exception(exc)
        self.futures.clear()
        pool = self.pool
        if self.key is not None and pool._keys.get(self.key) is self:
            del pool._keys[self.key]


class Pool:
    """Run async callables with a concurrency limit.

    * At most ``limit`` executions run at the same time.
    * Waiting executions are started highest ``priority`` first, ties broken by
      arrival order.
    * Callers passing the same non-``None`` ``key`` while an execution for that
      key is queued or running share that single execution (and its result or
      exception); the first caller's options win.
    * ``timeout`` bounds each attempt; ``retries=n`` gives up to ``n`` extra
      attempts after any exception (timeouts included) without releasing the
      slot.  ``CancelledError`` is never retried.
    """

    def __init__(self, limit: int) -> None:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        self._limit = limit
        self._queue: list = []              # heap of (-priority, seq, entry)
        self._keys: dict = {}              # key -> live entry
        self._running: dict = {}           # leader task -> entry
        self._closed = False
        self._seq = itertools.count()

    # -- introspection ---------------------------------------------------
    @property
    def limit(self) -> int:
        return self._limit

    @property
    def running(self) -> int:
        """Number of executions currently in progress."""
        return len(self._running)

    @property
    def queued(self) -> int:
        return len(self._queue)

    @property
    def closed(self) -> bool:
        return self._closed

    # -- public API ------------------------------------------------------
    async def run(self, coro_fn: Callable[[], Any], *, key: Any = None,
                  priority: int = 0, timeout: Optional[float] = None,
                  retries: int = 0) -> Any:
        if self._closed:
            raise RuntimeError("Pool is closed")

        loop = asyncio.get_running_loop()
        fut = loop.create_future()

        entry = self._keys.get(key) if key is not None else None
        if entry is not None and not entry.settled and entry.state == _Entry.QUEUED:
            # Share the in-flight / already-queued execution.
            entry.futures.append(fut)
        else:
            entry = _Entry(self, key, coro_fn, timeout, retries, priority,
                           next(self._seq))
            entry.futures.append(fut)
            if key is not None:
                self._keys[key] = entry
            heapq.heappush(self._queue, (-priority, entry.seq, entry))
            self._schedule()

        try:
            return await fut
        except BaseException:
            self._detach(entry, fut)
            raise

    async def close(self) -> None:
        """Let running work finish, fail queued calls, refuse new ones."""
        if self._closed:
            return
        self._closed = True

        tasks = list(self._running)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        while self._queue:
            _prio, _seq, entry = heapq.heappop(self._queue)
            if entry.state != _Entry.QUEUED or entry.settled:
                continue
            entry.state = _Entry.DROPPED
            entry.settle(exc=RuntimeError("Pool is closed"))
        self._queue.clear()
        self._keys.clear()

    # -- scheduling ------------------------------------------------------
    def _schedule(self) -> None:
        if self._closed:
            return
        while len(self._running) < self._limit and self._queue:
            _prio, _seq, entry = heapq.heappop(self._queue)
            if entry.state != _Entry.QUEUED or entry.settled:
                continue
            self._start(entry)

    def _start(self, entry: _Entry) -> None:
        entry.state = _Entry.RUNNING
        task = asyncio.ensure_future(self._execute(entry))
        entry.task = task
        self._running[task] = entry
        task.add_done_callback(self._finish)

    def _finish(self, task: asyncio.Future) -> None:
        entry = self._running.pop(task, None)
        if entry is not None and not entry.settled:
            if task.cancelled():
                entry.settle(exc=asyncio.CancelledError())
            else:
                entry.settle(exc=task.exception() or RuntimeError("task failed"))
        self._schedule()

    async def _execute(self, entry: _Entry) -> None:
        attempt = 0
        while True:
            try:
                result = await asyncio.wait_for(entry.fn(), entry.timeout)
            except asyncio.CancelledError:
                entry.settle(exc=asyncio.CancelledError())
                raise
            except Exception as exc:            # includes asyncio.TimeoutError
                attempt += 1
                if attempt > entry.retries:
                    entry.settle(exc=exc)
                    return
                # Keep the slot: try again immediately.
            else:
                entry.settle(result=result)
                return

    # -- caller bookkeeping ---------------------------------------------
    def _detach(self, entry: _Entry, fut: asyncio.Future) -> None:
        """A caller went away (cancellation).  Drop it; drop the work if last."""
        try:
            entry.futures.remove(fut)
        except ValueError:
            pass

        if entry.settled:
            return

        if entry.futures:
            return  # other sharers remain, leave execution alone

        if entry.state == _Entry.QUEUED:
            entry.state = _Entry.DROPPED
            pool = self
            if entry.key is not None and pool._keys.get(entry.key) is entry:
                del pool._keys[entry.key]
        elif entry.state == _Entry.RUNNING:
            task = entry.task
            if task is not None and not task.done():
                task.cancel()   # frees the slot via _finish -> _schedule

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (f"<Pool limit={self._limit} running={self.running} "
                f"queued={self.queued} closed={self._closed}>")
