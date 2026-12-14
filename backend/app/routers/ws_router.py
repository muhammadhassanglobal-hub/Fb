from __future__ import annotations

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.app.notifications.ws_manager import ws_manager

router = APIRouter(tags=["Live WebSocket Telemetry"])


@router.websocket("/ws/logs")
async def websocket_live_logs(websocket: WebSocket) -> None:
    await ws_manager.connect(websocket)
    try:
        while True:
            msg = await websocket.receive_text()
            if msg.strip().lower() == "ping":
                await websocket.send_json({"level": "PING", "module": "WS", "message": "pong"})
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
    except Exception:
        ws_manager.disconnect(websocket)
