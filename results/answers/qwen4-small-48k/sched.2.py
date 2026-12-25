"""A small, dependency-free asyncio execution pool.

Features
--------
* ``Pool(limit)`` executes at most ``limit`` calls at a time.
* Calls that are still waiting are started in order of decreasing
  ``priority``; equal priorities are served in arrival order (FIFO).
* Calls that share the same non-``None`` ``key`` share a single execution
  (the first caller's options are the ones used) and all of them observe the
  same result or exception.
* ``timeout`` applies to every single attempt and raises
  ``asyncio.TimeoutError``.  ``retries=n`` performs up to ``n`` extra attempts
  after *any* ``Exception`` (including the timeout) without giving up the
  pool slot in between.  ``asyncio.CancelledError`` is never retried.
* Cancelling a caller only tears the execution down when it was the last
  caller sharing it; the slot is released immediately in that case.
* ``await pool.close()`` fails everything still queued with ``RuntimeError``,
  lets already started work finish and makes later ``run()`` calls raise
  ``RuntimeError``.

Example
-------

    pool = Pool(3)
    result = await pool.run(lambda: fetch("https://example.com"),
                            key="page", priority=5, timeout=10, retries=2)
    await pool.close()
"""

from __future__ import annotations

import asyncio
import functools
import heapq
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

__all__ = ["Pool"]

# Sentinel meaning "no value".
_MISSING = object()


def _current_loop() -> asyncio.AbstractEventLoop:
    """Best-effort access to the event loop that drives the pool."""
    try:
        return asyncio.get_running_loop()
    except RuntimeError:  # pragma: no cover - only outside a running loop
        return asyncio.get_event_loop()


class _Call:
    """One execution of ``coro_fn``; possibly shared by several callers."""

    __slots__ = (
        "coro_fn",
        "key",
        "priority",
        "order",
        "timeout",
        "retries",
        "waiters",
        "task",
        "started",
        "finished",
    )

    def __init__(
        self,
        coro_fn: Callable[[], Any],
        key: Any,
        priority: float,
        order: int,
        timeout: Optional[float],
        retries: int,
    ) -> None:
        self.coro_fn = coro_fn
        self.key = key
        self.priority = priority
        self.order = order
        self.timeout = timeout
        self.retries = retries
        self.waiters: List[asyncio.Future] = []
        self.task: Optional[asyncio.Task] = None
        self.started = False
        self.finished = False

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return (
            f"<_Call key={self.key!r} priority={self.priority} "
            f"order={self.order} started={self.started} "
            f"finished={self.finished}>"
        )


class Pool:
    """Run async callables with a bounded number of concurrent executions."""

    def __init__(self, limit: int) -> None:
        limit = int(limit)
        if limit < 1:
            raise ValueError(f"limit must be >= 1, got {limit!r}")
        self._limit = limit
        self._closed = False
        # heap of (-priority, arrival-order, _Call)
        self._waiting: List[Tuple[float, int, _Call]] = []
        self._by_key: Dict[Any, _Call] = {}
        self._running: Set[asyncio.Task] = set()
        self._counter = 0

    # ------------------------------------------------------------------ info

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return (
            f"<Pool limit={self._limit} running={self.running} "
            f"pending={self.pending} closed={self._closed}>"
        )

    @property
    def limit(self) -> int:
        """Maximum number of concurrent executions."""
        return self._limit

    @property
    def running(self) -> int:
        """Number of executions in progress (i.e. slots in use)."""
        return len(self._running)

    @property
    def pending(self) -> int:
        """Number of calls still waiting for a free slot."""
        return sum(1 for _call in self._waiting if not _call[2].finished)

    @property
    def closed(self) -> bool:
        return self._closed

    # ---------------------------------------------------------------- public

    async def run(
        self,
        coro_fn: Callable[[], Any],
        *,
        key: Any = None,
        priority: float = 0,
        timeout: Optional[float] = None,
        retries: int = 0,
    ) -> Any:
        """Run ``coro_fn()`` through the pool and return its result.

        ``key``     calls sharing a key share one execution
        ``priority`` higher priority starts earlier
        ``timeout``  seconds per attempt (raises ``asyncio.TimeoutError``)
        ``retries``  extra attempts after any ``Exception``
        """
        if self._closed:
            raise RuntimeError("pool is closed")
        if not callable(coro_fn):
            raise TypeError("coro_fn must be a zero-argument callable")
        retries = int(retries)
        if retries < 0:
            raise ValueError(f"retries must be >= 0, got {retries!r}")

        loop = _current_loop()

        # Share an execution that is already queued or running.
        if key is not None:
            existing = self._by_key.get(key)
            if existing is not None:
                return await self._await_waiter(existing)

        self._counter += 1
        call = _Call(coro_fn, key, priority, self._counter, timeout, retries)
        if key is not None:
            self._by_key[key] = call
        heapq.heappush(self._waiting, (-float(priority), self._counter, call))

        future = loop.create_future()
        call.waiters.append(future)
        self._dispatch()
        try:
            return await future
        finally:
            self._caller_left(call, future)

    async def close(self) -> None:
        """Close the pool.

        * calls still waiting in the queue fail with ``RuntimeError``
        * work that already started is allowed to finish (never cancelled)
        * later :meth:`run` calls raise ``RuntimeError``

        Closing is idempotent and never raises because of the work itself.
        """
        self._closed = True
        queued, self._waiting = self._waiting, []
        for _negpriority, _order, call in queued:
            self._settle(call, exc=RuntimeError("pool is closed"))
        # Give the executions that are in flight the chance to finish.
        while True:
            current = asyncio.current_task()
            tasks = [task for task in self._running if task is not current]
            if not tasks:
                return
            await asyncio.wait(tasks)

    # -------------------------------------------------------------- internals

    async def _await_waiter(self, call: _Call) -> Any:
        """Wait for somebody else's execution (key sharing)."""
        future = _current_loop().create_future()
        call.waiters.append(future)
        try:
            return await future
        finally:
            self._caller_left(call, future)

    def _caller_left(self, call: _Call, future: asyncio.Future) -> None:
        """A caller stopped waiting (got its result or was cancelled)."""
        try:
            call.waiters.remove(future)
        except ValueError:
            return  # already detached by _settle()
        if call.finished or call.waiters:
            return
        # Nobody is interested in this execution any more.
        if call.task is None:
            self._abandon(call)
            return
        self._running.discard(call.task)  # free the slot right away
        call.finished = True
        call.task.cancel()
        self._dispatch()

    def _abandon(self, call: _Call) -> None:
        """Drop a queued call that nobody waits for any more."""
        if call.finished:
            return
        call.finished = True
        if call.key is not None and self._by_key.get(call.key) is call:
            del self._by_key[call.key]
        try:
            self._waiting.remove(call)  # identity based tuple comparison
        except ValueError:
            pass

    def _dispatch(self) -> None:
        """Fill free slots with the most important waiting calls."""
        if self._closed:
            return
        loop = _current_loop()
        while self._waiting and len(self._running) < self._limit:
            _negpriority, _order, call = heapq.heappop(self._waiting)
            if call.finished:
                continue
            call.started = True
            task = loop.create_task(self._execute(call))
            call.task = task
            self._running.add(task)
            task.add_done_callback(functools.partial(self._task_done, call))

    async def _execute(self, call: _Call) -> Any:
        """Run one shared execution, honouring timeout and retries."""
        attempts = call.retries + 1
        timeout = call.timeout
        coro_fn = call.coro_fn
        for attempt in range(attempts):
            try:
                if timeout is None:
                    return await coro_fn()
                return await asyncio.wait_for(coro_fn(), timeout)
            except asyncio.CancelledError:
                raise  # cancellation is never retried
            except Exception:
                if attempt + 1 >= attempts:
                    raise
                # Keep the slot; simply try again.
        raise RuntimeError("unreachable")  # pragma: no cover

    def _task_done(self, call: _Call) -> None:
        """Done callback of an execution."""
        task = call.task
        if task is not None:
            self._running.discard(task)
        if call.finished:
            return  # torn down because its last caller was cancelled
        exc: Any = _MISSING
        result: Any = _MISSING
        if task is None or task.cancelled():
            exc = asyncio.CancelledError()
        else:
            try:
                result = task.result()
            except BaseException as err:  # propagate anything to the callers
                exc = err
        self._settle(call, exc=exc, result=result)
        self._dispatch()

    def _settle(
        self,
        call: _Call,
        exc: Any = _MISSING,
        result: Any = _MISSING,
    ) -> None:
        """Hand the outcome (or an error) to every caller of ``call``."""
        if call.finished:
            return
        call.finished = True
        if call.key is not None and self._by_key.get(call.key) is call:
            del self._by_key[call.key]
        waiters, call.waiters = call.waiters, []
        for future in waiters:
            if future.done():
                continue
            if exc is _MISSING:
                future.set_result(result)
            else:
                future.set_exception(exc)


if __name__ == "__main__":  # pragma: no cover - tiny demo
    async def _demo() -> None:
        pool = Pool(limit=2)

        async def work(tag: str, delay: float) -> str:
            await asyncio.sleep(delay)
            return tag.upper()

        shared = [
            pool.run(lambda: work("shared", 0.05), key="k", priority=1),
            pool.run(lambda: work("shared", 0.05), key="k"),
            pool.run(lambda: work("other", 0.01), timeout=5, retries=1),
        ]
        for value in await asyncio.gather(*shared):
            print(value)
        print("running:", pool.running, "pending:", pool.pending)
        await pool.close()

    asyncio.run(_demo())
