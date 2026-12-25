import asyncio
import heapq
import itertools


class _Entry:
    __slots__ = (
        "coro_fn", "key", "priority", "timeout", "retries", "seq",
        "waiters", "state", "task",
    )

    def __init__(self, coro_fn, key, priority, timeout, retries, seq):
        self.coro_fn = coro_fn
        self.key = key
        self.priority = priority
        self.timeout = timeout
        self.retries = retries
        self.seq = seq
        self.waiters = set()
        self.state = "queued"
        self.task = None


class Pool:
    def __init__(self, limit: int):
        if limit <= 0:
            raise ValueError("limit must be positive")
        self._limit = limit
        self._queue = []
        self._keys = {}
        self._active = set()
        self._closed = False
        self._seq = itertools.count()

    @property
    def running(self):
        return len(self._active)

    async def run(self, coro_fn, *, key=None, priority=0, timeout=None, retries=0):
        if self._closed:
            raise RuntimeError("pool is closed")

        entry = self._keys.get(key) if key is not None else None
        if entry is None:
            entry = _Entry(
                coro_fn, key, priority, timeout, retries, next(self._seq)
            )
            if key is not None:
                self._keys[key] = entry
            heapq.heappush(self._queue, (-priority, entry.seq, entry))

        future = asyncio.get_running_loop().create_future()
        entry.waiters.add(future)
        self._schedule()

        try:
            return await future
        finally:
            if not future.done():
                future.cancel()
            if future.cancelled():
                self._remove_waiter(entry, future)

    async def close(self):
        if not self._closed:
            self._closed = True
            self._fail_queued()

        tasks = [
            entry.task for entry in list(self._active)
            if entry.task is not None
        ]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _schedule(self):
        if self._closed:
            return

        while len(self._active) < self._limit:
            while self._queue and self._queue[0][2].state != "queued":
                heapq.heappop(self._queue)
            if not self._queue:
                return

            entry = heapq.heappop(self._queue)[2]
            if entry.state != "queued":
                continue

            entry.state = "running"
            self._active.add(entry)
            entry.task = asyncio.create_task(self._execute(entry))
            entry.task.add_done_callback(
                lambda task, entry=entry: self._task_done(entry, task)
            )

    async def _execute(self, entry):
        retries_left = entry.retries
        while True:
            try:
                if entry.timeout is None:
                    return await entry.coro_fn()
                return await asyncio.wait_for(
                    entry.coro_fn(), entry.timeout
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                if retries_left <= 0:
                    raise
                retries_left -= 1

    def _task_done(self, entry, task):
        # Retrieving the result also retrieves any unhandled task exception.
        try:
            result = task.result()
        except BaseException as exc:
            if entry.state == "running":
                self._finish(entry, error=exc)
        else:
            if entry.state == "running":
                self._finish(entry, result=result)

    def _finish(self, entry, *, result=None, error=None):
        if entry.state != "running":
            return

        entry.state = "done"
        self._discard_key(entry)
        self._active.discard(entry)

        waiters = list(entry.waiters)
        entry.waiters.clear()
        for future in waiters:
            if future.done():
                continue
            if error is None:
                future.set_result(result)
            else:
                future.set_exception(error)

        self._schedule()

    def _remove_waiter(self, entry, future):
        if future not in entry.waiters:
            return
        entry.waiters.remove(future)
        if entry.waiters:
            return

        if entry.state == "queued":
            entry.state = "cancelled"
            self._discard_key(entry)
        elif entry.state == "running":
            # The execution has no remaining callers.  Detach it immediately;
            # its done callback will still retrieve the cancelled task's result.
            entry.state = "cancelled"
            self._discard_key(entry)
            self._active.discard(entry)
            if entry.task is not None:
                entry.task.cancel()
            self._schedule()

    def _discard_key(self, entry):
        if entry.key is not None and self._keys.get(entry.key) is entry:
            del self._keys[entry.key]

    def _fail_queued(self):
        entries = [
            item[2] for item in self._queue
            if item[2].state == "queued"
        ]
        self._queue.clear()

        for entry in entries:
            entry.state = "done"
            self._discard_key(entry)
            waiters = list(entry.waiters)
            entry.waiters.clear()
            for future in waiters:
                if not future.done():
                    future.set_exception(RuntimeError("pool is closed"))
