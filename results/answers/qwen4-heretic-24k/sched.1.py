"""An asyncio work pool with priority scheduling and key-based call sharing.

Example::

    pool = Pool(3)
    result = await pool.run(worker, priority=5, timeout=2.0, retries=1)
    await pool.close()
"""

import asyncio
import heapq
import itertools

__all__ = ["Pool"]


class _Entry:
    """A single execution unit that zero or more callers may share."""

    __slots__ = (
        "fn", "key", "priority", "seq", "timeout", "retries",
        "futures", "task", "started", "cancelled",
    )

    def __init__(self, fn, key, priority, seq, timeout, retries):
        self.fn = fn
        self.key = key
        self.priority = priority
        self.seq = seq
        self.timeout = timeout
        self.retries = retries
        self.futures = []      # per-caller futures awaiting this execution
        self.task = None       # the asyncio.Task running it (once started)
        self.started = False
        self.cancelled = False


class Pool:
    """Run zero-argument coroutines with a bounded concurrency.

    * At most ``limit`` executions run at the same time.
    * Waiting executions are started in order of higher ``priority`` first,
      then in arrival order.
    * Callers passing the same non-``None`` ``key`` while that key is queued
      or running share one execution and get the same result/exception
      (the first caller's ``timeout``/``retries`` are used).
    * ``timeout`` applies to each attempt; ``retries=n`` allows up to ``n``
      further attempts after any ``Exception`` (including the timeout),
      without releasing the slot in between.  ``CancelledError`` is never
      retried.
    * Cancelling one caller only cancels the shared work if it has no other
      callers left.
    """

    def __init__(self, limit: int):
        limit = int(limit)
        if limit < 1:
            raise ValueError("limit must be >= 1")
        self._limit = limit
        self._queue = []              # heap of (-priority, seq, _Entry)
        self._running = set()         # tasks currently executing
        self._by_key = {}             # key -> _Entry (queued or running)
        self._closed = False
        self._seq = itertools.count()

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def running(self) -> int:
        """Number of executions currently in progress."""
        return len(self._running)

    async def run(self, coro_fn, *, key=None, priority=0, timeout=None, retries=0):
        """Run ``coro_fn()`` and return its result."""
        if self._closed:
            raise RuntimeError("Pool is closed")

        entry = self._by_key.get(key) if key is not None else None
        if entry is None:
            entry = _Entry(
                coro_fn, key, priority, next(self._seq), timeout, retries,
            )
            if key is not None:
                self._by_key[key] = entry
            heapq.heappush(self._queue, (-entry.priority, entry.seq, entry))

        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        entry.futures.append(fut)
        self._pump()

        try:
            return await fut
        except asyncio.CancelledError:
            self._drop_caller(entry, fut)
            raise

    async def close(self):
        """Let started work finish; queued calls fail with RuntimeError."""
        self._closed = True
        err = RuntimeError("Pool is closed")
        while self._queue:
            _negp, _seq, entry = heapq.heappop(self._queue)
            if entry.started or entry.cancelled:
                continue
            for fut in entry.futures:
                if not fut.done():
                    fut.set_exception(err)
            entry.futures.clear()
            self._forget(entry)
        self._queue.clear()

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    def _pump(self):
        while len(self._running) < self._limit:
            entry = self._pop()
            if entry is None:
                return
            entry.started = True
            loop = asyncio.get_running_loop()
            task = loop.create_task(self._execute(entry))
            entry.task = task
            self._running.add(task)
            task.add_done_callback(lambda t, e=entry: self._finish(e, t))

    def _pop(self):
        while self._queue:
            _negp, _seq, entry = heapq.heappop(self._queue)
            if entry.cancelled or entry.started or not entry.futures:
                continue
            return entry
        return None

    async def _execute(self, entry):
        attempts = 0
        while True:
            try:
                if entry.timeout is None:
                    return await entry.fn()
                return await asyncio.wait_for(entry.fn(), entry.timeout)
            except asyncio.CancelledError:
                raise
            except Exception:
                attempts += 1
                if attempts > entry.retries:
                    raise

    def _finish(self, entry, task):
        self._running.discard(task)
        self._forget(entry)

        if task.cancelled():
            for fut in entry.futures:
                if not fut.done():
                    fut.set_exception(asyncio.CancelledError())
        else:
            exc = task.exception()
            result = None if exc is not None else task.result()
            for fut in entry.futures:
                if fut.done():
                    continue
                if exc is None:
                    fut.set_result(result)
                else:
                    fut.set_exception(exc)
        entry.futures.clear()
        self._pump()

    def _drop_caller(self, entry, fut):
        try:
            entry.futures.remove(fut)
        except ValueError:
            return
        if entry.futures:
            # other callers still share the execution
            return
        if entry.started:
            if entry.task is not None and not entry.task.done():
                entry.task.cancel()
        else:
            entry.cancelled = True
            self._forget(entry)

    def _forget(self, entry):
        if entry.key is not None and self._by_key.get(entry.key) is entry:
            del self._by_key[entry.key]
