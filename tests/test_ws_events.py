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
    import pytest
    from starlette.websockets import WebSocketDisconnect

    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/ws/v1/racks/missing/events"),
    ):
        pass
