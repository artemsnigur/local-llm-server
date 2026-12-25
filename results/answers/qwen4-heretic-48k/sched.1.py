"""asyncio execution pool.

Features
--------
* bounded concurrency (``limit`` simultaneous executions)
* waiting callers are started highest-priority-first, FIFO within a priority
* callers sharing a non-``None`` ``key`` coalesce onto one execution
* per-attempt timeout (``asyncio.TimeoutError``) and retries after any exception
* per-caller cancellation (shared callers are untouched, a lone caller cancels
  the work / removes it from the queue and frees the slot)
* graceful ``close()``
"""

import asyncio
import heapq
import itertools

__all__ = ["Pool"]

_NO_RESULT = object()


class _Job:
    """One execution (plus everything that is waiting for it)."""

    QUEUED = 0
    RUNNING = 1
    DONE = 2
    DEAD = 3

    __slots__ = (
        "key", "priority", "seq", "coro_fn", "timeout", "retries",
        "state", "task", "waiters",
    )

    def __init__(self, key, priority, seq, coro_fn, timeout, retries):
        self.key = key
        self.priority = priority
        self.seq = seq
        self.coro_fn = coro_fn
        self.timeout = timeout
        self.retries = retries
        self.state = _Job.QUEUED
        self.task = None
        self.waiters = []          # list of asyncio.Future, one per caller

    # -- result delivery -------------------------------------------------
    def resolve(self, result=_NO_RESULT, exc=None):
        self.state = _Job.DONE
        waiters = self.waiters
        self.waiters = []
        for fut in waiters:
            if fut.done():
                continue
            if exc is not None:
                fut.set_exception(exc)
            elif result is _NO_RESULT:
                fut.set_result(None)
            else:
                fut.set_result(result)

    def cancel_waiters(self):
        self.state = _Job.DONE
        waiters = self.waiters
        self.waiters = []
        for fut in waiters:
            if not fut.done():
                fut.cancel()


class Pool:
    """Run zero-argument coroutine functions with bounded concurrency."""

    def __init__(self, limit: int):
        limit = int(limit)
        if limit < 1:
            raise ValueError("limit must be >= 1")
        self._limit = limit
        self._n_running = 0
        self._heap = []                       # (-priority, seq, job)
        self._seq = itertools.count()
        self._by_key = {}                     # key -> live job
        self._running_tasks = set()
        self._closed = False

    # -- public API ------------------------------------------------------
    @property
    def limit(self) -> int:
        return self._limit

    @property
    def running(self) -> int:
        """Number of executions currently in progress."""
        return self._n_running

    async def run(self, coro_fn, *, key=None, priority=0, timeout=None, retries=0):
        if self._closed:
            raise RuntimeError("pool is closed")
        retries = int(retries)
        if retries < 0:
            raise ValueError("retries must be >= 0")

        loop = asyncio.get_running_loop()
        fut = loop.create_future()

        job = None
        if key is not None:
            job = self._by_key.get(key)
            if job is not None and job.state in (_Job.QUEUED, _Job.RUNNING):
                # share the existing execution; first caller's options apply
                job.waiters.append(fut)
                self._pump()
                return await self._await(fut, job)
            job = _Job(key, priority, next(self._seq), coro_fn, timeout, retries)
            self._by_key[key] = job
        else:
            job = _Job(key, priority, next(self._seq), coro_fn, timeout, retries)

        job.waiters.append(fut)
        heapq.heappush(self._heap, (-job.priority, job.seq, job))
        self._pump()
        return await self._await(fut, job)

    async def close(self):
        """Let running work finish, fail everything still queued, refuse new work."""
        self._closed = True

        heap, self._heap = self._heap, []
        for _neg_priority, _seq, job in heap:
            if job.state == _Job.QUEUED:
                job.state = _Job.DEAD
                waiters, job.waiters = job.waiters, []
                for fut in waiters:
                    if not fut.done():
                        fut.set_exception(RuntimeError("pool is closed"))
            elif job.state == _Job.RUNNING:
                job.state = _Job.DONE

        self._by_key.clear()

        tasks = list(self._running_tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()
        return False

    # -- scheduling ------------------------------------------------------
    def _pump(self):
        while self._n_running < self._limit:
            job = self._next_job()
            if job is None:
                break
            self._start(job)

    def _next_job(self):
        while self._heap:
            _neg_priority, _seq, job = heapq.heappop(self._heap)
            if job.state == _Job.QUEUED and job.waiters:
                return job
        return None

    def _start(self, job):
        job.state = _Job.RUNNING
        self._n_running += 1
        task = asyncio.ensure_future(self._execute(job))
        job.task = task
        self._running_tasks.add(task)
        task.add_done_callback(self._running_tasks.discard)

    async def _execute(self, job):
        try:
            attempt = 0
            while True:
                try:
                    result = await asyncio.wait_for(job.coro_fn(), job.timeout)
                except asyncio.CancelledError:
                    job.cancel_waiters()
                    raise
                except Exception as exc:               # includes TimeoutError
                    if attempt < job.retries:
                        attempt += 1
                        continue                      # keep the slot
                    job.resolve(exc=exc)
                    return
                else:
                    job.resolve(result=result)
                    return
        finally:
            if job.key is not None and self._by_key.get(job.key) is job:
                del self._by_key[job.key]
            job.state = _Job.DONE
            self._n_running -= 1
            self._pump()

    # -- caller cancellation --------------------------------------------
    async def _await(self, fut, job):
        try:
            return await fut
        except asyncio.CancelledError:
            self._detach(job, fut)
            raise

    def _detach(self, job, fut):
        try:
            job.waiters.remove(fut)
        except ValueError:
            return                                    # already settled/removed
        if job.waiters:
            return                                    # others still share it

        if job.state == _Job.QUEUED:
            job.state = _Job.DEAD                     # never started -> freed
            if job.key is not None and self._by_key.get(job.key) is job:
                del self._by_key[job.key]
        elif job.state == _Job.RUNNING and job.task is not None:
            if not job.task.done():
                job.task.cancel()                     # cancel work + free slot

    # -- misc ------------------------------------------------------------
    def __repr__(self):
        return ("<Pool limit={0} running={1} queued={2} closed={3}>"
                .format(self._limit, self._n_running, len(self._heap), self._closed))
