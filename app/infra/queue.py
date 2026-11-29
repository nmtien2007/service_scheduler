import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable

log = logging.getLogger(__name__)

BookingHandler = Callable[[dict], Awaitable[None]]


class BookingQueue(ABC):
    """Port for the booking-request message queue.

    Contract every adapter must honour:
      * messages for one dealership are handled strictly one at a time, in publish order
        (RabbitMQ: routing key = dealership_id, one consumer, prefetch=1);
      * a message is acked only after the handler returns, and a handler error must not
        stop the consumer;
      * ``join`` returns once everything published so far has been handled;
      * ``close`` stops the consumers.
    """

    @abstractmethod
    def publish(self, dealership_id: str, message: dict) -> None: ...

    @abstractmethod
    async def join(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...


class InMemoryBookingQueue(BookingQueue):
    """One asyncio.Queue and exactly one consumer task per dealership (prefetch=1)."""

    def __init__(self, handler: BookingHandler):
        self._handler = handler
        self._queues: dict[str, asyncio.Queue] = {}
        self._tasks: list[asyncio.Task] = []

    def publish(self, dealership_id: str, message: dict) -> None:
        q = self._queues.get(dealership_id)
        if q is None:
            q = self._queues[dealership_id] = asyncio.Queue()
            self._tasks.append(asyncio.create_task(self._consume(q)))
        q.put_nowait(message)

    async def _consume(self, q: asyncio.Queue) -> None:
        while True:
            msg = await q.get()
            try:
                await self._handler(msg)  # "ack" = task_done once the handler returns
            except Exception:
                log.exception("booking handler crashed for %s", msg)
            finally:
                q.task_done()

    async def join(self) -> None:
        await asyncio.gather(*(q.join() for q in self._queues.values()))

    async def close(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
