import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..runtime import RackManager

router = APIRouter()


@router.websocket("/ws/v1/racks/{rack_id}/events")
async def events(ws: WebSocket, rack_id: str) -> None:
    manager: RackManager = ws.app.state.racks
    try:
        if rack_id not in manager:
            await ws.close(code=1008)
            return
        with manager[rack_id].bus.subscribe() as queue:
            await ws.accept()

            async def broadcast() -> None:
                while True:
                    event = await queue.get()
                    if not event:
                        await ws.close(code=1013, reason="subscriber queue full")
                        return
                    await ws.send_json(event)

            async def listen() -> None:
                while (await ws.receive())["type"] != "websocket.disconnect":
                    pass

            # Join both tasks even when the ASGI server cancels us during disconnect.
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(broadcast()), group.create_task(listen())]
                _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
    except* (WebSocketDisconnect, RuntimeError, OSError):
        pass
