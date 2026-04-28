import asyncio
from starlette.websockets import WebSocket
from app.utils.logger import logger

active_connections = set()

async def connect(websocket: WebSocket):
    """Add a WebSocket connection and flush buffered logs."""
    if not isinstance(websocket, WebSocket):
        logger.error(f"Attempted to add invalid WebSocket object: {type(websocket)} - {websocket}")
        return
    await websocket.accept()
    active_connections.add(websocket)
    logger.info(f"WebSocket client connected: {websocket.client}")
    await logger.flush_buffer()

async def disconnect(websocket: WebSocket):
    """Remove a WebSocket connection."""
    active_connections.discard(websocket)
    logger.info(f"WebSocket client disconnected: {websocket.client}")

async def broadcast_message(message: str):
    """Broadcast a message to all connected WebSocket clients."""
    if active_connections:
        for connection in list(active_connections):
            try:
                if not isinstance(connection, WebSocket):
                    logger.error(f"Invalid connection type in active_connections: {type(connection)} - {connection}")
                    active_connections.discard(connection)
                    continue
                await connection.send_text(message)
            except Exception as e:
                logger.error(f"Failed to send message to WebSocket {connection.client}: {e}")
                active_connections.discard(connection)