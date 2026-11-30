"""Pushes committed changes to connected browsers over WebSockets.

Database code (often running in worker threads) queues events with `db.emit(...)`; after the
transaction commits they arrive here and are fanned out to every socket on the event loop.
Clients use them only as "something changed" hints and refetch what they show.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import WebSocket

from .db import on_commit_events


class Hub:
    def __init__(self) -> None:
        self.sockets: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.sockets.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.sockets.discard(ws)

    def publish(self, events: list[dict[str, Any]]) -> None:
        """Thread-safe: may be called from any thread."""
        if not self.loop or not self.sockets or self.loop.is_closed():
            return
        msg = json.dumps({"events": events}, default=str)
        try:
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._broadcast(msg)))
        except RuntimeError:
            pass  # loop shutting down

    async def _broadcast(self, msg: str) -> None:
        dead = []
        for ws in list(self.sockets):
            try:
                await ws.send_text(msg)
            except Exception:  # noqa: BLE001 - a dropped client must not affect others
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


hub = Hub()
on_commit_events(hub.publish)
