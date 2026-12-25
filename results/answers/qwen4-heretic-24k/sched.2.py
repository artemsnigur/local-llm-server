"""Asyncio task pool with priority scheduling, keyed de-duplication,
per-attempt timeouts and retries.  Standard library only.

    pool = Pool(4)
    result = await pool.run(some_coro_fn, key="user:42", priority=5,
                            timeout=2.0, retries=2)
    await pool.close()
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple

__all__ = ["Pool"]


class _Execution:
    """One logical execution of ``coro_fn``.

    All callers registered under the same (non-None) key attach their own
    future to a single _Execution, so they share its result/exception.
    """

    __slots__ = (
        "coro_fn", "key", "timeout", "retries",
        "waiters", "task", "started", "finished", "result",
    )

    def __init__(self, coro_fn: Callable[[], Awaitable[Any]],
                 key: Any,
                 timeout: Optional[float],
                 retries: int) -> None:
        self.coro_fn = coro_fn
        self.key = key
        self.timeout = timeout
        self.retries = retries
        self.waiters: List[asyncio.Future] = []
        self.task: Optional[asyncio.Task] = None
        self.started = False
        self.finished = False
        self.result: Any = None


class Pool:
    """Runs zero-argument async callables with bounded concurrency."""

    def __init__(self, limit: int) -> None:
        limit = int(limit)
        if limit < 1:
            raise ValueError("limit must be at least 1")
        self._limit = limit
        self._running = 0
        # heap entries: (-priority, arrival_sequence, execution)
        self._heap: List[Tuple[int, int, _Execution]] = []
        self._seq = itertools.count()
        self._by_key: Dict[Any, _Execution] = {}
        self._active: Set[asyncio.Task] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._closed = False

    # ------------------------------------------------------------------ #
    # introspection
    # ------------------------------------------------------------------ #
    @property
    def limit(self) -> int:
        return self._limit

    @property
    def running(self) -> int:
        """Number of executions currently in progress."""
        return self._running

    @property
    def queued(self) -> int:
        return len(self._heap)

    @property
    def closed(self) -> bool:
        return self._closed

    # ------------------------------------------------------------------ #
    # public API
    # ------------------------------------------------------------------ #
    async def run(self, coro_fn: Callable[[], Awaitable[Any]], *,
                  key: Any = None,
                  priority: int = 0,
                  timeout: Optional[float] = None,
                  retries: int = 0) -> Any:
        """Run ``coro_fn()`` (no arguments) and return its result."""
        if self._closed:
            raise RuntimeError("Pool is closed")

        loop = asyncio.get_running_loop()
        self._loop = loop

        if retries < 0:
            retries = 0

        execution = None
        if key is not None:
            execution = self._by_key.get(key)
            if execution is not None and execution.finished:
                execution = None

        if execution is None:
            execution = _Execution(coro_fn, key, timeout, retries)
            heapq.heappush(self._heap, (-int(priority), next(self._seq), execution))
            if key is not None:
                self._by_key[key] = execution

        future: asyncio.Future = loop.create_future()
        execution.waiters.append(future)
        self._dispatch()

        try:
            return await future
        except asyncio.CancelledError:
            self._caller_cancelled(execution, future)
            raise

    async def close(self) -> None:
        """Let started work finish; queued calls fail with RuntimeError."""
        self._closed = True

        while self._heap:
            _, _, execution = heapq.heappop(self._heap)
            if execution.finished:
                continue
            execution.finished = True
            self._forget_key(execution)
            waiters, execution.waiters = execution.waiters, []
            for waiter in waiters:
                if not waiter.done():
                    waiter.set_exception(
                        RuntimeError("Pool is closed while the call was queued"))

        self._heap.clear()

        while self._active:
            # asyncio.wait() does not cancel the children if close() itself
            # is cancelled, so the started work always gets to finish.
            await asyncio.wait(list(self._active))

    async def __aenter__(self) -> "Pool":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    # ------------------------------------------------------------------ #
    # internals
    # ------------------------------------------------------------------ #
    def _dispatch(self) -> None:
        """Start as many queued executions as the limit allows."""
        if self._closed or self._loop is None:
            return
        while self._heap and self._running < self._limit:
            _, _, execution = heapq.heappop(self._heap)
            if execution.finished:
                continue
            execution.started = True
            self._running += 1
            task = self._loop.create_task(self._execute(execution))
            execution.task = task
            self._active.add(task)
            task.add_done_callback(lambda _t, ex=execution: self._on_done(ex))

    async def _execute(self, execution: _Execution) -> Any:
        """Single slot holder: performs the attempt(s) without releasing it."""
        attempts = execution.retries + 1
        last_error: Optional[BaseException] = None
        for _ in range(attempts):
            try:
                if execution.timeout is None:
                    result = await execution.coro_fn()
                else:
                    result = await asyncio.wait_for(
                        execution.coro_fn(), execution.timeout)
            except asyncio.CancelledError:
                raise                      # never retried, never swallowed
            except Exception as exc:       # includes asyncio.TimeoutError
                last_error = exc
                continue
            execution.result = result
            return result
        assert last_error is not None
        raise last_error

    def _on_done(self, execution: _Execution) -> None:
        self._running -= 1
        task = execution.task
        if task is not None:
            self._active.discard(task)

        if not execution.finished:
            execution.finished = True
            self._forget_key(execution)
            waiters, execution.waiters = execution.waiters, []
            if task is not None and task.cancelled():
                for waiter in waiters:
                    if not waiter.done():
                        waiter.cancel()
            else:
                exc = task.exception() if task is not None else None
                for waiter in waiters:
                    if waiter.done():
                        continue
                    if exc is None:
                        waiter.set_result(execution.result)
                    else:
                        waiter.set_exception(exc)
        else:
            execution.waiters.clear()

        self._dispatch()

    def _caller_cancelled(self, execution: _Execution,
                          future: asyncio.Future) -> None:
        """A caller was cancelled: detach it, cancel the work if it is alone."""
        try:
            execution.waiters.remove(future)
        except ValueError:
            pass

        if execution.finished or execution.waiters:
            return

        execution.finished = True
        self._forget_key(execution)
        if execution.started and execution.task is not None:
            execution.task.cancel()
        # otherwise: it is still queued and _dispatch() will skip finished ones
        self._dispatch()

    def _forget_key(self, execution: _Execution) -> None:
        key = execution.key
        if key is None:
            return
        if self._by_key.get(key) is execution:
            del self._by_key[key]
