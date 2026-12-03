"""Async handlers wait for edit_lock in a thread, so the event loop keeps running (tunnel acknowledgements)."""
import asyncio
import queue
import threading

from knxplain.web.app import lock_off_loop

GUARD_S = 5  # only so that a broken implementation fails instead of hanging; no test waits for it when it works


def test_waiting_for_a_held_lock_keeps_the_loop_running():
    lock = threading.Lock()
    lock.acquire()
    safety = threading.Timer(GUARD_S, lambda: lock.locked() and lock.release())
    safety.start()

    async def scenario():
        ticks = []

        async def ticker():
            # The lock is only released by the loop itself, after five turns: the waiter ends only if the loop ran
            for _ in range(5):
                await asyncio.sleep(0)
                ticks.append(1)
            lock.release()

        task = asyncio.create_task(ticker())
        async with lock_off_loop(lock):
            held = lock.locked()
        await task
        return held, len(ticks)

    held, ticks = asyncio.run(scenario())
    safety.cancel()
    assert held and ticks == 5 and not lock.locked()


class ObservedLock:
    """A lock held by the test. Tells when a thread starts waiting for it and counts every release."""

    def __init__(self):
        self.inner = threading.Lock()
        self.inner.acquire()
        self.waiting = threading.Event()
        self.releases = queue.Queue()

    def acquire(self, *args):
        self.waiting.set()
        return self.inner.acquire(*args)

    def release(self):
        self.inner.release()
        self.releases.put(1)


def test_a_cancelled_waiter_hands_the_lock_back():
    lock = ObservedLock()

    async def scenario():
        waiter = asyncio.create_task(_enter(lock))
        await asyncio.to_thread(lock.waiting.wait, GUARD_S)
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        lock.release()  # the waiting thread now takes it and must give it back
        await asyncio.to_thread(lock.releases.get, True, GUARD_S)  # our release
        await asyncio.to_thread(lock.releases.get, True, GUARD_S)  # the hand-back of the cancelled waiter

    asyncio.run(scenario())
    assert lock.inner.acquire(timeout=1)


async def _enter(lock):
    async with lock_off_loop(lock):
        pass
