"""Fan-out of live updates to console connections (SSE). Reconnect slow listeners after overflow."""

from __future__ import annotations

import asyncio
from typing import Any

Item = tuple[str, dict[str, Any]]

RESYNC = "resync"  # the listener missed updates: reconnect for a new snapshot
CLOSED = "closed"  # last item a console stream gets: nest is stopping


class Broadcaster:
    def __init__(self, queue_size: int = 256) -> None:
        self._queue_size = queue_size
        self._subscribers: set[asyncio.Queue[Item]] = set()

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def subscribe(self) -> asyncio.Queue[Item]:
        queue: asyncio.Queue[Item] = asyncio.Queue(self._queue_size)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[Item]) -> None:
        self._subscribers.discard(queue)

    def publish(self, kind: str, data: dict[str, Any]) -> None:
        for queue in tuple(self._subscribers):
            if not queue.full():
                queue.put_nowait((kind, data))
                continue
            # A log burst can displace a chat update. End only this stream; later
            # publishes must not displace the terminal item, even with capacity one.
            self.unsubscribe(queue)
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait((CLOSED if kind == CLOSED else RESYNC, {}))

    def close(self) -> None:
        """End every console stream. An open stream would otherwise hold the server's shutdown open."""
        self.publish(CLOSED, {})
