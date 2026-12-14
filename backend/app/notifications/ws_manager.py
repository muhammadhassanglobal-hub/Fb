from __future__ import annotations

import asyncio
import logging
from collections import deque
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger("fb_marketplace.ws")


class WebSocketLogManager:
    """Thread-safe + Async WebSocket broadcaster streaming live Playwright & Cron telemetry."""

    def __init__(self, history_limit: int = 250) -> None:
        self.active_connections: set[WebSocket] = set()
        self.log_history: deque[dict[str, Any]] = deque(maxlen=history_limit)
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.active_connections.add(websocket)
        # Replay recent history so newly opened dashboard tabs see context immediately
        for entry in list(self.log_history):
            try:
                await websocket.send_json(entry)
            except Exception:
                self.active_connections.discard(websocket)
                return

    def disconnect(self, websocket: WebSocket) -> None:
        self.active_connections.discard(websocket)

    async def broadcast_async(
        self,
        level: str,
        module: str,
        message: str,
        meta: dict[str, Any] | None = None,
    ) -> None:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": level.upper(),
            "module": module,
            "message": message,
            "meta": meta or {},
        }
        self.log_history.append(payload)
        logger.info("[%s][%s] %s", payload["level"], module, message)

        stale: list[WebSocket] = []
        for connection in list(self.active_connections):
            try:
                await connection.send_json(payload)
            except Exception:
                stale.append(connection)
        for ws in stale:
            self.active_connections.discard(ws)

    def emit(
        self,
        level: str,
        module: str,
        message: str,
        meta: dict[str, Any] | None = None,
    ) -> None:
        """Safe synchronous emitter usable from background threads, Playwright callbacks, or async tasks."""
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": level.upper(),
            "module": module,
            "message": message,
            "meta": meta or {},
        }
        self.log_history.append(payload)
        logger.info("[%s][%s] %s", payload["level"], module, message)

        try:
            running_loop = asyncio.get_running_loop()
            running_loop.create_task(self._fanout(payload))
        except RuntimeError:
            if self._loop and self._loop.is_running():
                asyncio.run_coroutine_threadsafe(self._fanout(payload), self._loop)

    async def _fanout(self, payload: dict[str, Any]) -> None:
        stale: list[WebSocket] = []
        for connection in list(self.active_connections):
            try:
                await connection.send_json(payload)
            except Exception:
                stale.append(connection)
        for ws in stale:
            self.active_connections.discard(ws)


ws_manager = WebSocketLogManager()
