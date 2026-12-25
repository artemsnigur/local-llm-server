import asyncio
import heapq


class _Entry:
    __slots__ = (
        "coro_fn", "key", "priority", "order", "timeout", "retries",
        "callers", "state", "task",
    )

    def __init__(self, coro_fn, key, priority, order, timeout, retries):
        self.coro_fn = coro_fn
        self.key = key
        self.priority = priority
        self.order = order
        self.timeout = timeout
        self.retries = retries
        self.callers = set()
        self.state = "queued"
        self.task = None


class Pool:
    def __init__(self, limit: int):
        if limit <= 0:
            raise ValueError("limit must be positive")
        self._limit = limit
        self._queue = []
        self._key_entries = {}
        self._closed = False
        self._running = 0
        self._order = 0
        self._close_waiters = set()

    @property
    def running(self):
        return self._running

    async def run(self, coro_fn, *, key=None, priority=0, timeout=None, retries=0):
        if self._closed:
            raise RuntimeError("pool is closed")

        entry = None
        if key is not None:
            entry = self._key_entries.get(key)

        caller = asyncio.get_running_loop().create_future()
        if entry is None:
            entry = _Entry(coro_fn, key, priority, self._order, timeout, retries)
            self._order += 1
            if key is not None:
                self._key_entries[key] = entry
            entry.callers.add(caller)
            heapq.heappush(
                self._queue, (-priority, entry.order, entry)
            )
            self._schedule()
        else:
            # The first caller's options belong to the shared entry.
            entry.callers.add(caller)

        try:
            # Shielding keeps cancellation of one caller from cancelling the
            # future shared with other callers.
            return await asyncio.shield(caller)
        except asyncio.CancelledError:
            self._caller_cancelled(entry, caller)
            raise

    async def close(self):
        if not self._closed:
            self._closed = True
            self._fail_queued()

        if self._running == 0:
            return

        waiter = asyncio.get_running_loop().create_future()
        self._close_waiters.add(waiter)
        try:
            await waiter
        finally:
            self._close_waiters.discard(waiter)

    def _schedule(self):
        if self._closed:
            return

        while self._running < self._limit:
            entry = None
            while self._queue:
                _, _, candidate = heapq.heappop(self._queue)
                if candidate.state == "queued" and candidate.callers:
                    entry = candidate
                    break
            if entry is None:
                break

            entry.state = "running"
            self._running += 1
            entry.task = asyncio.create_task(self._execute(entry))

    async def _execute(self, entry):
        try:
            result = await self._run_attempts(entry)
        except asyncio.CancelledError as exc:
            self._finish_exception(entry, exc)
        except BaseException as exc:
            self._finish_exception(entry, exc)
        else:
            self._finish_result(entry, result)
        finally:
            # A task cancelled before its first step does not enter this
            # coroutine, so release an already-cancelled entry here too.
            if entry.state == "running":
                entry.state = "done"
                self._remove_key(entry)
                self._running -= 1
                entry.task = None
                self._schedule()
                self._notify_close_waiters()

    async def _run_attempts(self, entry):
        retries_left = entry.retries
        while True:
            try:
                coro = entry.coro_fn()
                if entry.timeout is None:
                    return await coro
                return await asyncio.wait_for(coro, entry.timeout)
            except asyncio.CancelledError:
                raise
            except Exception:
                if retries_left <= 0:
                    raise
                retries_left -= 1

    def _caller_cancelled(self, entry, caller):
        if caller not in entry.callers:
            return
        entry.callers.remove(caller)
        if not caller.done():
            caller.cancel()

        if entry.callers:
            return

        self._remove_key(entry)
        if entry.state == "queued":
            entry.state = "done"
        elif entry.state == "running" and entry.task is not None:
            entry.task.cancel()
            # Normally _execute's finally releases the slot.  If cancellation
            # happens before that task gets its first step, its finally block
            # is not entered, so release it now.
            if not entry.task.done():
                entry.task.add_done_callback(
                    lambda _task, e=entry: self._release_unstarted(e)
                )

    def _release_unstarted(self, entry):
        if entry.state != "running":
            return
        entry.state = "done"
        self._remove_key(entry)
        self._running -= 1
        entry.task = None
        self._schedule()
        self._notify_close_waiters()

    def _remove_key(self, entry):
        if entry.key is not None and self._key_entries.get(entry.key) is entry:
            del self._key_entries[entry.key]

    def _finish_result(self, entry, result):
        callers = tuple(entry.callers)
        entry.callers.clear()
        for caller in callers:
            if not caller.done():
                caller.set_result(result)

    def _finish_exception(self, entry, exc):
        callers = tuple(entry.callers)
        entry.callers.clear()
        for caller in callers:
            if not caller.done():
                caller.set_exception(exc)

    def _fail_queued(self):
        for _, _, entry in tuple(self._queue):
            if entry.state != "queued":
                continue
            entry.state = "done"
            self._remove_key(entry)
            self._finish_exception(entry, RuntimeError("pool is closed"))
        self._queue.clear()

    def _notify_close_waiters(self):
        if self._running != 0:
            return
        waiters = tuple(self._close_waiters)
        self._close_waiters.clear()
        for waiter in waiters:
            if not waiter.done():
                waiter.set_result(None)
