import pytest

from .conftest import BASE


@pytest.mark.parametrize("fault", [{"grbl_timeout_next": True}, {"grbl_alarm_after_lines": 1}])
def test_fault(client, fault):
    assert client.post(BASE + "/debug/faults", json=fault).status_code == 200
    action = {"intent": {"type": "move", "target_mm": [10, 20]}}
    with client.websocket_connect("/ws/v1/racks/rack_01/events") as ws:
        response = client.post(BASE + "/actions", json=action)
        assert response.status_code == 503
        assert [ws.receive_json()["type"] for _ in range(3)][-1] == "hardware.alarm"
    assert client.post(BASE + "/actions", json=action).status_code == 409
    assert client.post(BASE + "/reset", json={"home": True}).status_code == 200
    assert client.post(BASE + "/actions", json=action).status_code == 200
