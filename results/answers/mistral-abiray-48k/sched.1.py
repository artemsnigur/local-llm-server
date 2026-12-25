import asyncio
import heapq


class _Entry:
    def __init__(self, coro_fn, key, priority, timeout, retries, seq):
        self.coro_fn = coro_fn
        self.key = key
        self.priority = priority
        self.timeout = timeout
        self.retries = retries
        self.seq = seq
        self.waiters = set()
        self.state = "waiting"
        self.task = None


class Pool:
    def __init__(self, limit: int):
        if limit <= 0:
            raise ValueError("limit must be positive")
        self._limit = limit
        self._heap = []
        self._keys = {}
        self._running = set()
        self._closed = False
        self._seq = 0
        self._close_waiter = None

    @property
    def running(self):
        return len(self._running)

    async def run(self, coro_fn, *, key=None, priority=0, timeout=None, retries=0):
        if self._closed:
            raise RuntimeError("Pool is closed")

        waiter = asyncio.get_running_loop().create_future()
        entry = self._keys.get(key) if key is not None else None
        if entry is not None and entry.state not in ("waiting", "running"):
            entry = None

        if entry is None:
            entry = _Entry(coro_fn, key, priority, timeout, retries, self._seq)
            self._seq += 1
            if key is not None:
                self._keys[key] = entry
            heapq.heappush(self._heap, (-priority, entry.seq, entry))

        entry.waiters.add(waiter)
        self._schedule()

        try:
            return await waiter
        except asyncio.CancelledError:
            self._cancel_caller(entry, waiter)
            raise
        finally:
            entry.waiters.discard(waiter)

    async def close(self):
        if not self._closed:
            self._closed = True
            self._fail_waiting()

        if not self._running:
            return

        if self._close_waiter is None or self._close_waiter.done():
            self._close_waiter = asyncio.get_running_loop().create_future()
        await asyncio.shield(self._close_waiter)

    def _schedule(self):
        while (
            not self._closed
            and len(self._running) < self._limit
            and self._heap
        ):
            _, _, entry = heapq.heappop(self._heap)
            if entry.state != "waiting":
                continue

            entry.state = "running"
            self._running.add(entry)
            task = asyncio.create_task(self._execute(entry))
            entry.task = task
            task.add_done_callback(
                lambda done_task, e=entry: self._task_done(e, done_task)
            )

    async def _execute(self, entry):
        try:
            result = await self._perform(entry)
        except asyncio.CancelledError as exc:
            self._finish(entry, exception=exc)
        except Exception as exc:
            self._finish(entry, exception=exc)
        else:
            self._finish(entry, result=result)

    async def _perform(self, entry):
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
        # Also handles cancellation before the coroutine wrapper has started.
        if entry.state != "running":
            return
        try:
            result = task.result()
        except BaseException as exc:
            self._finish(entry, exception=exc)
        else:
            self._finish(entry, result=result)

    def _finish(self, entry, *, result=None, exception=None):
        if entry.state != "running":
            return

        entry.state = "done"
        self._running.remove(entry)
        self._remove_key(entry)

        for waiter in list(entry.waiters):
            if waiter.done():
                continue
            if exception is None:
                waiter.set_result(result)
            else:
                waiter.set_exception(exception)
        entry.waiters.clear()
        entry.task = None

        self._schedule()
        if (
            self._closed
            and not self._running
            and self._close_waiter is not None
            and not self._close_waiter.done()
        ):
            self._close_waiter.set_result(None)

    def _cancel_caller(self, entry, waiter):
        entry.waiters.discard(waiter)
        for other in list(entry.waiters):
            if other.done():
                entry.waiters.discard(other)

        if entry.waiters or entry.state not in ("waiting", "running"):
            return

        entry.waiters.clear()
        self._remove_key(entry)

        if entry.state == "waiting":
            entry.state = "cancelled"
            self._schedule()
            return

        task = entry.task
        if task is None:
            self._finish(entry, exception=asyncio.CancelledError())
        else:
            task.cancel()

    def _fail_waiting(self):
        for _, _, entry in self._heap:
            if entry.state != "waiting":
                continue
            entry.state = "closed"
            self._remove_key(entry)
            for waiter in list(entry.waiters):
                if not waiter.done():
                    waiter.set_exception(RuntimeError("Pool is closed"))
            entry.waiters.clear()

    def _remove_key(self, entry):
        if entry.key is not None and self._keys.get(entry.key) is entry:
            del self._keys[entry.key]
