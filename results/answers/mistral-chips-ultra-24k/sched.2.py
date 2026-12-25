import asyncio
import heapq


class _Call:
    __slots__ = (
        "coro_fn", "key", "timeout", "retries", "waiters", "state",
        "task", "slot",
    )

    def __init__(self, coro_fn, key, timeout, retries):
        self.coro_fn = coro_fn
        self.key = key
        self.timeout = timeout
        self.retries = retries
        self.waiters = set()
        self.state = "queued"       # queued, running, cancelled, or done
        self.task = None
        self.slot = False           # whether this call owns a running slot


class Pool:
    def __init__(self, limit: int):
        self.limit = limit
        self._queue = []            # (-priority, arrival_sequence, _Call)
        self._sequence = 0
        self._keys = {}
        self._running = 0
        self._tasks = set()
        self._closed = False

    @property
    def running(self):
        """Number of distinct executions currently occupying slots."""
        return self._running

    async def run(self, coro_fn, *, key=None, priority=0, timeout=None,
                  retries=0):
        if self._closed:
            raise RuntimeError("pool is closed")

        # Each caller gets its own future.  Thus cancelling one caller does
        # not cancel a future shared by other callers.
        waiter = asyncio.get_running_loop().create_future()
        call = None

        if key is not None:
            call = self._keys.get(key)
            if call is not None and call.state not in ("queued", "running"):
                call = None

        if call is None:
            call = _Call(coro_fn, key, timeout, retries)
            call.waiters.add(waiter)
            if key is not None:
                self._keys[key] = call

            sequence = self._sequence
            self._sequence += 1
            heapq.heappush(self._queue, (-priority, sequence, call))
            self._pump()
        else:
            # The first caller's coro_fn, timeout, retries, and priority are
            # retained in call; this caller merely joins it.
            call.waiters.add(waiter)

        try:
            return await waiter
        finally:
            self._remove_waiter(call, waiter)

    def _remove_waiter(self, call, waiter):
        try:
            call.waiters.remove(waiter)
        except KeyError:
            # Completion (or close) already removed all waiters.
            return

        if call.waiters:
            return

        self._forget_key(call)

        if call.state == "queued":
            # No slot is owned by a queued call.
            call.state = "cancelled"
            self._pump()
        elif call.state == "running" and call.task is not None:
            # Leave the slot accounted for until the task's done callback;
            # this prevents a new execution from overlapping the old one.
            call.task.cancel()

    def _forget_key(self, call):
        if call.key is None:
            return
        # A newer call with the same key may already have replaced this one.
        if self._keys.get(call.key) is call:
            del self._keys[call.key]

    def _pump(self):
        if self._closed:
            return

        while self._running < self.limit and self._queue:
            _, _, call = heapq.heappop(self._queue)
            if call.state != "queued" or not call.waiters:
                if call.state == "queued":
                    call.state = "cancelled"
                    self._forget_key(call)
                continue

            call.state = "running"
            call.slot = True
            self._running += 1

            task = asyncio.get_running_loop().create_task(self._execute(call))
            call.task = task
            self._tasks.add(task)
            task.add_done_callback(
                lambda completed, c=call: self._task_done(c, completed)
            )

    async def _execute(self, call):
        retries_left = call.retries

        while True:
            try:
                # Call the function for every attempt, so retries get a fresh
                # coroutine.  The call remains in its slot throughout retries.
                coroutine = call.coro_fn()
                if call.timeout is None:
                    return await coroutine
                return await asyncio.wait_for(coroutine, call.timeout)
            except asyncio.CancelledError:
                # In particular, do not retry a cancelled attempt.
                raise
            except Exception:
                if retries_left <= 0:
                    raise
                retries_left -= 1

    def _task_done(self, call, task):
        self._tasks.discard(task)

        try:
            if task.cancelled():
                self._finish_call(call, cancelled=True)
            else:
                try:
                    exception = task.exception()
                except BaseException as exc:
                    exception = exc

                if exception is None:
                    self._finish_call(call, result=task.result())
                else:
                    self._finish_call(call, exception=exception)
        finally:
            if call.slot:
                call.slot = False
                self._running -= 1
            self._pump()

    def _finish_call(self, call, result=None, exception=None,
                     cancelled=False):
        if call.state == "done":
            return

        call.state = "done"
        self._forget_key(call)
        waiters = list(call.waiters)
        call.waiters.clear()

        if cancelled or isinstance(exception, asyncio.CancelledError):
            for waiter in waiters:
                if not waiter.done():
                    waiter.cancel()
        elif exception is not None:
            for waiter in waiters:
                if not waiter.done():
                    waiter.set_exception(exception)
        else:
            for waiter in waiters:
                if not waiter.done():
                    waiter.set_result(result)

    def _fail_queued(self, call):
        if call.state != "queued":
            return

        call.state = "done"
        self._forget_key(call)
        waiters = list(call.waiters)
        call.waiters.clear()

        for waiter in waiters:
            if not waiter.done():
                waiter.set_exception(RuntimeError("pool is closed"))

    async def close(self):
        if not self._closed:
            self._closed = True

            # Discard cancelled heap entries as well as live queued calls.
            while self._queue:
                _, _, call = heapq.heappop(self._queue)
                if call.state == "queued":
                    self._fail_queued(call)

        # Graceful shutdown: running executions are allowed to finish, while
        # no queued execution can start after close.
        while self._running:
            tasks = list(self._tasks)
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            # Done callbacks release slots and update _running.  Yield once
            # so those callbacks get a chance to run.
            await asyncio.sleep(0)
