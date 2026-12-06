import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..runtime import RackManager

router = APIRouter()


@router.websocket("/ws/v1/racks/{rack_id}/events")
async def events(ws: WebSocket, rack_id: str) -> None:
    manager: RackManager = ws.app.state.racks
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

        tasks = [asyncio.create_task(broadcast()), asyncio.create_task(listen())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except WebSocketDisconnect:
            pass
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
