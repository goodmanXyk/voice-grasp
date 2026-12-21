"""WebSocket 连接管理（单组织全局广播）。"""

import json
from typing import Any

from fastapi import WebSocket

from app.core.logger import logger


class ConnectionManager:
    """管理所有 WebSocket 连接。"""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.add(ws)
        logger.info("WebSocket 连接建立 | total={}", len(self._connections))

    def disconnect(self, ws: WebSocket) -> None:
        self._connections.discard(ws)
        logger.info("WebSocket 连接断开 | total={}", len(self._connections))

    async def broadcast(self, message: dict[str, Any]) -> None:
        """向所有连接广播 JSON 消息。"""
        if not self._connections:
            return
        text = json.dumps(message, ensure_ascii=False, default=str)
        failed: list[WebSocket] = []
        for ws in self._connections.copy():
            try:
                await ws.send_text(text)
            except Exception as e:
                logger.debug("广播发送失败 (将移除) | error={}", e)
                failed.append(ws)
        for ws in failed:
            self._connections.discard(ws)

    def get_connection_count(self) -> int:
        return len(self._connections)


manager = ConnectionManager()

__all__ = ["manager", "ConnectionManager"]