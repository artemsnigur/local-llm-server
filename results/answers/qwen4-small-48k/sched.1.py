"""
asyncio.Pool
============

A small, dependency-free bounded-concurrency executor for asyncio.

``Pool.run(coro_fn, *, key=None, priority=0, timeout=None, retries=0)``
schedules ``coro_fn()`` (a zero-argument callable returning an awaitable) such
that at most ``limit`` of them execute at once.

Scheduling
----------
Waiting calls are started highest ``priority`` first; calls with equal priority
are started in arrival order.

Single flight
-------------
Calls carrying the same non-``None`` ``key`` that arrive while a job with that
key is still queued or running share that single execution: they all receive its
result or its exception.  The first caller's options (``priority``, ``timeout``,
``retries``) are the ones that govern the shared execution.

Timeouts and retries
--------------------
``timeout`` covers every single attempt and raises ``asyncio.TimeoutError`` when
exceeded.  ``retries=n`` allows up to ``n`` extra attempts after *any*
``Exception`` (``asyncio.TimeoutError`` included); the pool slot is never given
up between attempts.  ``asyncio.CancelledError`` is never retried.

Cancellation
------------
Cancelling a caller only removes that caller: other callers sharing the key keep
waiting for (and receive the result of) the shared execution.  If the cancelled
caller was the only one, the execution is cancelled (or the queued job dropped)
and the slot is freed.

Closing
-------
``await pool.close()`` stops accepting new calls, makes every call still queued
fail with ``RuntimeError`` and lets the executions that already started finish.
"""

from __future__ import annotations

import asyncio
import functools
import heapq
import operator

__all__ = ["Pool"]

# ---------------------------------------------------------------- job states
_WAITING = 0   # queued, waiting for a free slot
_RUNNING = 1   # its execution task exists
_DONE = 2      # finished: result delivered, cancelled, or failed by close()


def _get_loop() -> asyncio.AbstractEventLoop:
    """Best effort access to the loop the caller is running on."""
    try:
        return asyncio.get_running_loop()
    except RuntimeError:                      # pragma: no cover - exotic use
        return asyncio.get_event_loop()


class _Job:
    """A single unit of work.

    Either one caller's call (``key is None``) or a group of callers that share
    a key.  It owns at most one execution task and a list of futures, one per
    caller currently bound to it.
    """

    __slots__ = (
        "coro_fn",
        "key",
        "priority",
        "timeout",
        "retries",
        "seq",
        "state",
        "task",
        "waiters",
    )

    def __init__(self, coro_fn, key, priority, timeout, retries, seq):
        self.coro_fn = coro_fn
        self.key = key
        self.priority = priority
        self.timeout = timeout
        self.retries = retries
        self.seq = seq
        self.state = _WAITING
        self.task = None
        self.waiters = []

    def __repr__(self):                       # pragma: no cover - debugging aid
        return (
            f"<_Job key={self.key!r} priority={self.priority!r} "
            f"state={self.state} waiters={len(self.waiters)}>"
        )


class Pool:
    """A pool running at most ``limit`` async calls concurrently."""

    def __init__(self, limit: int) -> None:
        try:
            limit = operator.index(limit)
        except TypeError:
            raise TypeError("limit must be an integer") from None
        if limit < 1:
            raise ValueError("limit must be >= 1")

        self._limit = limit
        self._closed = False
        self._queue = []                       # heap of (-priority, seq, job)
        self._jobs = {}                         # key -> job (single flight)
        self._running_jobs = set()              # jobs with a live task
        self._seq = 0

    # ------------------------------------------------------------------ info
    @property
    def limit(self) -> int:
        """Maximum number of concurrent executions."""
        return self._limit

    @property
    def running(self) -> int:
        """Number of executions in progress."""
        return len(self._running_jobs)

    @property
    def pending(self) -> int:
        """Number of queued jobs waiting for a free slot."""
        return sum(1 for entry in self._queue if entry[2].state == _WAITING)

    @property
    def closed(self) -> bool:
        """True once :meth:`close` has been called."""
        return self._closed

    def __repr__(self):                         # pragma: no cover - debugging
        return (
            f"<Pool limit={self._limit} running={self.running} "
            f"pending={self.pending} closed={self._closed}>"
        )

    async def __aenter__(self) -> "Pool":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    # ---------------------------------------------------------------- public
    async def run(
        self,
        coro_fn,
        *,
        key=None,
        priority=0,
        timeout=None,
        retries=0,
    ):
        """Run ``coro_fn()`` through the pool and return its result.

        Raises ``RuntimeError`` if the pool is closed.
        """
        if self._closed:
            raise RuntimeError("pool is closed")
        if not callable(coro_fn):
            raise TypeError("coro_fn must be a callable returning an awaitable")
        if retries is None:
            retries = 0
        if retries < 0:
            raise ValueError("retries must be >= 0")
        if timeout is not None:
            timeout = float(timeout)
        _neg = -priority                        # validates that priority is numeric

        job = self._acquire_job(coro_fn, key, priority, timeout, retries, _neg)

        waiter = _get_loop().create_future()
        job.waiters.append(waiter)
        self._dispatch()

        try:
            return await waiter
        except asyncio.CancelledError:
            # Only *this* caller is removed; the job survives while others wait.
            if not waiter.done():
                self._detach(job, waiter)
            raise

    async def close(self) -> None:
        """Close the pool, waiting for the executions that already started."""
        self._closed = True
        self._fail_queued()

        # Let started work finish; nothing new can be started any more.
        while True:
            tasks = [job.task for job in list(self._running_jobs) if job.task is not None]
            if not tasks:
                return
            await asyncio.gather(*tasks, return_exceptions=True)

    # -------------------------------------------------------------- internals
    def _acquire_job(self, coro_fn, key, priority, timeout, retries, neg_priority):
        if key is not None:
            job = self._jobs.get(key)
            if job is not None:
                return job                       # single flight: share the job
            try:
                hash(key)
            except TypeError:
                raise TypeError("key must be hashable") from None
            job = self._new_job(coro_fn, key, priority, timeout, retries, neg_priority)
            self._jobs[key] = job
            return job
        return self._new_job(coro_fn, None, priority, timeout, retries, neg_priority)

    def _new_job(self, coro_fn, key, priority, timeout, retries, neg_priority):
        self._seq += 1
        job = _Job(coro_fn, key, priority, timeout, retries, self._seq)
        heapq.heappush(self._queue, (neg_priority, job.seq, job))
        return job

    def _dispatch(self) -> None:
        """Start as many queued jobs as there are free slots."""
        while len(self._running_jobs) < self._limit:
            job = self._pop_ready_job()
            if job is None:
                return
            self._start(job)

    def _pop_ready_job(self):
        """Highest priority first, arrival order within the same priority."""
        while self._queue:
            entry = heapq.heappop(self._queue)
            job = entry[2]
            if job.state == _WAITING:
                return job
            # stale entry (cancelled by its caller, or failed by close())
        return None

    def _start(self, job) -> None:
        job.state = _RUNNING
        self._running_jobs.add(job)
        task = asyncio.ensure_future(self._execute(job))
        job.task = task
        task.add_done_callback(functools.partial(self._job_finished, job))

    async def _execute(self, job):
        """Run the job's coroutine, honouring timeout and retries."""
        attempts = 0
        while True:
            try:
                if job.timeout is None:
                    return await job.coro_fn()
                return await asyncio.wait_for(job.coro_fn(), job.timeout)
            except asyncio.CancelledError:
                raise                            # never retried
            except Exception:
                if attempts >= job.retries:
                    raise
                attempts += 1
                # keep the slot: retry immediately, no yielding of the slot

    def _job_finished(self, job, task) -> None:
        self._running_jobs.discard(job)
        waiters, job.waiters = job.waiters, []
        job.task = None

        if job.key is not None and self._jobs.get(job.key) is job:
            del self._jobs[job.key]

        was_running = job.state == _RUNNING
        job.state = _DONE

        if was_running and not task.cancelled():
            exc = task.exception()
            result = None if exc is not None else task.result()
            for fut in waiters:
                if not fut.done():
                    if exc is None:
                        fut.set_result(result)
                    else:
                        fut.set_exception(exc)
        else:
            # The job was abandoned (its last caller went away) or the task was
            # cancelled: propagate CancelledError to whoever is still waiting.
            for fut in waiters:
                if not fut.done():
                    fut.cancel()

        self._dispatch()

    def _detach(self, job, waiter) -> None:
        """Remove a cancelled caller from ``job``; cancel the job if alone."""
        try:
            job.waiters.remove(waiter)
        except ValueError:
            return

        if job.waiters:
            return                               # others still need the result

        if job.key is not None and self._jobs.get(job.key) is job:
            del self._jobs[job.key]

        if job.state == _RUNNING:
            job.state = _DONE
            task = job.task
            if task is not None:
                task.cancel()                     # frees the slot
        elif job.state == _WAITING:
            job.state = _DONE                     # dropped from the queue

    def _fail_queued(self) -> None:
        """Fail every job that is still waiting for a slot."""
        queue, self._queue = self._queue, []
        for entry in queue:
            job = entry[2]
            if job.state != _WAITING:
                continue
            job.state = _DONE
            if job.key is not None and self._jobs.get(job.key) is job:
                del self._jobs[job.key]
            for fut in job.waiters:
                if not fut.done():
                    fut.set_exception(RuntimeError("pool is closed while waiting"))
            job.waiters = []


if __name__ == "__main__":                        # pragma: no cover - smoke test
    async def _demo() -> None:
        pool = Pool(2)

        def make(tag, delay):
            async def fn():
                print(f"  start {tag}")
                await asyncio.sleep(delay)
                print(f"  finish {tag}")
                return tag
            return fn

        tasks = [
            asyncio.create_task(pool.run(make("low", 0.30), priority=-1)),
            asyncio.create_task(pool.run(make("shared", 0.20), key="one")),
            asyncio.create_task(pool.run(make("shared?", 0.20), key="one")),
            asyncio.create_task(pool.run(make("high", 0.10), priority=5)),
        ]
        await pool.close()
        print("results:", await asyncio.gather(*tasks))

    asyncio.run(_demo())
