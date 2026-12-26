import pytest

from .conftest import BASE


def test_grbl_alarm_rejects_zero(client):
    response = client.post(BASE + "/debug/faults", json={"grbl_alarm_after_lines": 0})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_INTENT"


@pytest.mark.parametrize(
    "fault, sent",
    [
        ({"grbl_timeout_next": True}, []),
        ({"grbl_alarm_after_lines": 1}, []),
        ({"grbl_alarm_after_lines": 2}, ["G21"]),
    ],
)
def test_fault(client, fault, sent):
    assert client.post(BASE + "/debug/faults", json=fault).status_code == 200
    action = {"intent": {"type": "move", "target_mm": [10, 20]}}
    with client.websocket_connect("/ws/v1/racks/rack_01/events") as ws:
        response = client.post(BASE + "/actions", json=action)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "HARDWARE_EXECUTION_ERROR"
        if "grbl_alarm_after_lines" in fault:
            assert response.json()["error"]["message"] == "simulated ALARM"
        assert client.app.state.racks["rack_01"].transport.lines == sent
        assert [ws.receive_json()["type"] for _ in range(3)][-1] == "hardware.alarm"
    assert client.post(BASE + "/actions", json=action).status_code == 409
    assert client.post(BASE + "/reset", json={"home": True}).status_code == 200
    assert client.post(BASE + "/actions", json=action).status_code == 200
