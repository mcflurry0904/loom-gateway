import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.websockets import WebSocketDisconnect

from loom_gateway.event_bus import EventBus
from loom_gateway.routes.ws import events

from .conftest import BASE


def test_trace(client):
    with client.websocket_connect("/ws/v1/racks/rack_01/events") as ws:
        ws.send_text("listening")
        response = client.post(
            BASE + "/actions",
            headers={"X-Loom-Trace-Id": "given"},
            json={"intent": {"type": "move", "target_mm": [10, 11]}},
        )
        assert response.headers["X-Loom-Trace-Id"] == response.json()["trace_id"] == "given"
        for name in ["accepted", "planned", "completed"]:
            event = ws.receive_json()
            assert event["type"] == "action." + name
            assert event["trace_id"] == "given"


def test_unknown_rack(client):
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/ws/v1/racks/missing/events"),
    ):
        pass


@pytest.mark.parametrize("error", [RuntimeError, ConnectionResetError])
async def test_send_failure_unsubscribes_and_cancels_reader(error):
    bus = EventBus("rack_01")
    racks = {"rack_01": SimpleNamespace(bus=bus)}
    readers = []

    async def receive():
        readers.append(asyncio.current_task())
        bus.publish("hardware.alarm", "trace")
        await asyncio.Future()

    ws = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(racks=racks)),
        accept=AsyncMock(),
        send_json=AsyncMock(side_effect=error("disconnected")),
        receive=receive,
    )
    await asyncio.wait_for(events(ws, "rack_01"), timeout=2)
    ws.send_json.assert_awaited_once()
    assert not bus.listeners
    assert len(readers) == 1 and readers[0].cancelled()
