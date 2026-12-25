import asyncio
import heapq


class _Entry:
    __slots__ = (
        "coro_fn", "key", "priority", "timeout", "retries", "arrival",
        "state", "waiters", "task",
    )

    def __init__(self, coro_fn, key, priority, timeout, retries, arrival):
        self.coro_fn = coro_fn
        self.key = key
        self.priority = priority
        self.timeout = timeout
        self.retries = retries
        self.arrival = arrival
        self.state = "waiting"
        self.waiters = set()
        self.task = None


class Pool:
    def __init__(self, limit: int):
        if limit < 1:
            raise ValueError("limit must be positive")
        self.limit = limit
        self._heap = []
        self._waiting = set()
        self._running = set()
        self._tasks = set()
        self._keyed = {}
        self._closed = False
        self._arrival = 0

    @property
    def running(self):
        return len(self._running)

    async def run(self, coro_fn, *, key=None, priority=0, timeout=None, retries=0):
        if self._closed:
            raise RuntimeError("pool is closed")

        entry = None
        if key is not None:
            entry = self._keyed.get(key)
            if entry is not None and entry.state not in ("waiting", "running"):
                entry = None

        is_new = entry is None
        if is_new:
            entry = _Entry(
                coro_fn, key, priority, timeout, retries, self._arrival
            )
            self._arrival += 1
            if key is not None:
                self._keyed[key] = entry
            self._waiting.add(entry)
            heapq.heappush(
                self._heap, (-priority, entry.arrival, entry)
            )

        waiter = asyncio.get_running_loop().create_future()
        entry.waiters.add(waiter)

        if is_new:
            self._start_pending()

        try:
            return await waiter
        except asyncio.CancelledError:
            self._caller_cancelled(entry, waiter)
            raise

    async def close(self):
        if not self._closed:
            self._closed = True
            for entry in list(self._waiting):
                self._fail_waiting(entry)

        current = asyncio.current_task()
        tasks = [
            task for task in list(self._tasks)
            if task is not current and not task.done()
        ]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _start_pending(self):
        if self._closed:
            return

        while len(self._running) < self.limit:
            while self._heap and self._heap[0][2].state != "waiting":
                heapq.heappop(self._heap)
            if not self._heap:
                return

            _, _, entry = heapq.heappop(self._heap)
            if entry.state != "waiting":
                continue

            self._waiting.discard(entry)
            entry.state = "running"
            self._running.add(entry)

            task = asyncio.get_running_loop().create_task(self._execute(entry))
            entry.task = task
            self._tasks.add(task)
            task.add_done_callback(
                lambda task, entry=entry: self._execution_done(task, entry)
            )

    def _execution_done(self, task, entry):
        self._tasks.discard(task)
        self._release(entry)

    async def _execute(self, entry):
        try:
            remaining = entry.retries
            while True:
                try:
                    coro = entry.coro_fn()
                    if entry.timeout is None:
                        result = await coro
                    else:
                        result = await asyncio.wait_for(coro, entry.timeout)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    if remaining > 0:
                        remaining -= 1
                        continue
                    raise
                else:
                    self._deliver_result(entry, result)
                    return
        except asyncio.CancelledError:
            self._deliver_cancelled(entry)
        except BaseException as exc:
            self._deliver_exception(entry, exc)
        finally:
            self._release(entry)

    def _caller_cancelled(self, entry, waiter):
        entry.waiters.discard(waiter)
        if not entry.waiters:
            self._cancel_entry(entry)

    def _cancel_entry(self, entry):
        if entry.state == "waiting":
            entry.state = "done"
            self._waiting.discard(entry)
            self._remove_key(entry)
            self._deliver_cancelled(entry)
        elif entry.state == "running":
            if entry.task is not None:
                entry.task.cancel()
            self._release(entry)

    def _fail_waiting(self, entry):
        if entry.state != "waiting":
            return
        entry.state = "done"
        self._waiting.discard(entry)
        self._remove_key(entry)
        self._deliver_exception(entry, RuntimeError("pool is closed"))

    def _release(self, entry):
        if entry.state != "running":
            return

        entry.state = "done"
        self._running.discard(entry)
        self._remove_key(entry)
        self._deliver_cancelled(entry)
        self._start_pending()

    def _remove_key(self, entry):
        if entry.key is not None and self._keyed.get(entry.key) is entry:
            del self._keyed[entry.key]

    def _deliver_result(self, entry, result):
        waiters = tuple(entry.waiters)
        entry.waiters.clear()
        for waiter in waiters:
            if not waiter.done():
                waiter.set_result(result)

    def _deliver_exception(self, entry, exc):
        waiters = tuple(entry.waiters)
        entry.waiters.clear()
        for waiter in waiters:
            if not waiter.done():
                waiter.set_exception(exc)
                waiter.exception()

    def _deliver_cancelled(self, entry):
        waiters = tuple(entry.waiters)
        entry.waiters.clear()
        for waiter in waiters:
            if not waiter.done():
                waiter.cancel()
