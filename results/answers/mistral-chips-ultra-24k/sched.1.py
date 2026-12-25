import asyncio
import heapq
import itertools


class _Execution:
    def __init__(self, pool, coro_fn, key, priority, timeout, retries, seq):
        self.pool = pool
        self.coro_fn = coro_fn
        self.key = key
        self.priority = priority
        self.timeout = timeout
        self.retries = retries
        self.seq = seq

        self.future = asyncio.get_running_loop().create_future()
        self.task = None
        self.state = "queued"
        self.callers = 0
        self.released = False


class Pool:
    def __init__(self, limit: int):
        if limit < 1:
            raise ValueError("limit must be at least 1")
        self.limit = limit
        self._active = {}          # seq -> execution occupying a slot
        self._queued = {}          # seq -> execution waiting for a slot
        self._heap = []
        self._keys = {}            # non-None key -> waiting/running execution
        self._seq = itertools.count()
        self._closed = False

    @property
    def running(self):
        """The number of executions currently occupying pool slots."""
        return len(self._active)

    def _remove_key(self, execution):
        if execution.key is not None:
            if self._keys.get(execution.key) is execution:
                del self._keys[execution.key]

    @staticmethod
    def _set_result(execution, result):
        future = execution.future
        if not future.done():
            future.set_result(result)

    @staticmethod
    def _set_exception(execution, exception):
        future = execution.future
        if not future.done():
            future.set_exception(exception)
            # Mark the exception as retrieved; awaiting callers still receive it.
            try:
                future.exception()
            except (asyncio.CancelledError, Exception):
                pass

    def _release(self, execution):
        if execution.released:
            return
        execution.released = True
        execution.state = "done"

        if self._active.get(execution.seq) is execution:
            del self._active[execution.seq]
        self._queued.pop(execution.seq, None)
        self._remove_key(execution)

        if not execution.future.done():
            execution.future.cancel()

        self._schedule()

    def _start(self, execution):
        execution.state = "running"
        self._active[execution.seq] = execution

        try:
            execution.task = asyncio.create_task(self._execute(execution))
        except BaseException:
            self._release(execution)
            raise

        # This also covers cancellation before the coroutine gets its first step.
        execution.task.add_done_callback(
            lambda _task, execution=execution: self._release(execution)
        )

    def _schedule(self):
        while not self._closed and len(self._active) < self.limit:
            if not self._heap:
                return
            _priority, seq, execution = heapq.heappop(self._heap)
            if self._queued.get(seq) is not execution:
                continue
            if execution.state != "queued":
                continue

            del self._queued[seq]
            self._start(execution)

    def _submit(self, execution):
        # Always use the heap, so an existing waiter wins ties by arrival order.
        heapq.heappush(
            self._heap, (-execution.priority, execution.seq, execution)
        )
        self._queued[execution.seq] = execution
        self._schedule()

    def _new_execution(self, coro_fn, key, priority, timeout, retries):
        execution = _Execution(
            self, coro_fn, key, priority, timeout, retries, next(self._seq)
        )
        execution.callers = 1
        if key is not None:
            self._keys[key] = execution
        self._submit(execution)
        return execution

    @staticmethod
    def _cancel_execution(execution):
        pool = execution.pool
        if execution.state == "done" or execution.released:
            return

        if execution.state == "queued":
            pool._release(execution)
            return

        task = execution.task
        if task is not None:
            task.cancel()

        # Cancel the shared future and release the slot immediately.  The worker's
        # own cleanup is idempotent, so it cannot release the slot twice.
        pool._release(execution)

    async def _execute(self, execution):
        retries_left = execution.retries

        try:
            while True:
                try:
                    if execution.timeout is None:
                        result = await execution.coro_fn()
                    else:
                        result = await asyncio.wait_for(
                            execution.coro_fn(), execution.timeout
                        )
                    self._set_result(execution, result)
                    return
                except asyncio.CancelledError:
                    # In particular, do not retry CancelledError.
                    raise
                except Exception as exc:
                    if retries_left:
                        retries_left -= 1
                        # The execution retains its slot between attempts.
                        continue
                    self._set_exception(execution, exc)
                    return
        except asyncio.CancelledError:
            if not execution.future.done():
                execution.future.cancel()
        except BaseException as exc:
            # Ensure even unusual BaseException subclasses release the slot and
            # wake callers rather than leaving the future pending forever.
            self._set_exception(execution, exc)
        finally:
            self._release(execution)

    async def run(self, coro_fn, *, key=None, priority=0, timeout=None, retries=0):
        if self._closed:
            raise RuntimeError("pool is closed")

        execution = None
        if key is not None:
            execution = self._keys.get(key)
            if execution is not None and execution.state != "done":
                # The first caller's coro_fn and options are retained.
                execution.callers += 1
                execution = execution
            else:
                execution = None

        if execution is None:
            execution = self._new_execution(
                coro_fn, key, priority, timeout, retries
            )

        try:
            # Shield the shared future: cancelling one caller must not cancel it
            # underneath other callers.
            return await asyncio.shield(execution.future)
        finally:
            execution.callers -= 1
            if execution.callers <= 0:
                self._cancel_execution(execution)

    async def close(self):
        if not self._closed:
            self._closed = True

            # Queued executions fail; executions which already occupy slots are
            # left alone and are allowed to finish (including their retries).
            for execution in list(self._queued.values()):
                if execution.state != "queued":
                    continue
                self._queued.pop(execution.seq, None)
                execution.state = "done"
                self._remove_key(execution)
                self._set_exception(
                    execution, RuntimeError("pool is closed")
                )
            self._queued.clear()
            self._heap.clear()

        # No new execution can start after close.  Wait for all slot holders.
        while self._active:
            current = asyncio.current_task()
            tasks = [
                execution.task
                for execution in list(self._active.values())
                if execution.task is not None
                and execution.task is not current
                and not execution.task.done()
            ]
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            else:
                # Let done callbacks/release cleanup run.
                await asyncio.sleep(0)
