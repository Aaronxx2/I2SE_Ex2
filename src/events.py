"""In-process async Server-Sent Events (SSE) EventBus."""

from __future__ import annotations

import asyncio
import json
from typing import AsyncGenerator


class EventBus:
    """Broadcasts state change notifications to connected SSE clients."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[str]] = set()

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def subscribe(self) -> asyncio.Queue[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=32)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[str]) -> None:
        self._subscribers.discard(queue)

    def publish(self, event_type: str = "update", payload: dict | None = None) -> None:
        message = json.dumps({"type": event_type, "payload": payload or {}})
        dead: list[asyncio.Queue[str]] = []
        for queue in list(self._subscribers):
            try:
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(message)
            except Exception:
                dead.append(queue)
        for q in dead:
            self._subscribers.discard(q)

    async def stream(self, heartbeat_seconds: float = 20.0) -> AsyncGenerator[str, None]:
        queue = self.subscribe()
        try:
            yield f"data: {json.dumps({'type': 'connected'})}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            self.unsubscribe(queue)
