import re

import pytest
import yaml

from .conftest import BASE


@pytest.mark.parametrize(
    "intent",
    [
        {"type": "tap", "phone_id": "phone_01", "pixel_xy": [540, 1200]},
        {"type": "swipe", "phone_id": "phone_01", "start_px": [300, 600], "end_px": [700, 1600]},
        {"type": "move", "target_mm": [20, 30]},
    ],
)
def test_actions(client, intent):
    result = client.post(BASE + "/actions", json={"intent": intent, "options": {"seed": 42}})
    assert result.status_code == 200, result.text
    assert result.json()["execution"]["gcode_lines_sent"] > 0
    assert re.fullmatch("tr_[0-9a-f]{24}", result.headers["X-Loom-Trace-Id"])


def test_dry_and_safety(client):
    rack = client.app.state.racks["rack_01"]
    original = rack.positions
    move = {"type": "move", "target_mm": [11, 12]}
    result = client.post(
        BASE + "/actions", json={"intent": move, "options": {"dry_run": True, "include_plan": True}}
    )
    assert result.json()["gcode_lines"] and result.json()["plan_snapshot"]
    assert rack.positions == original
    for bad in [
        move | {"target_mm": [1000, 0]},
        {"type": "tap", "phone_id": "phone_01", "pixel_xy": [540, 1200], "dwell_ms": 2000},
    ]:
        response = client.post(BASE + "/actions", json={"intent": bad})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "SAFETY_VIOLATION"
    assert not rack.transport.lines


def test_dry_run_with_other_profile_preserves_live_controller(client, tmp_path):
    rack = client.app.state.racks["rack_01"]
    original = rack.controller
    profile = yaml.safe_load(
        (rack.config.profiles_dir / "human_default.yaml").read_text(encoding="utf8")
    )
    profile["profile"]["name"] = "preview"
    profile["profile"]["tap"].update(dwell_mean_ms=123, dwell_std_ms=0)
    (tmp_path / "preview.yaml").write_text(yaml.safe_dump(profile), encoding="utf8")
    rack.config.profiles_dir = tmp_path
    response = client.post(
        BASE + "/actions",
        json={
            "intent": {"type": "tap", "phone_id": "phone_01", "pixel_xy": [540, 1200]},
            "options": {"profile": "preview", "dry_run": True, "include_plan": True},
        },
    )
    assert response.status_code == 200, response.text
    assert "G4 P0.123" in response.json()["gcode_lines"]
    assert rack.controller is original
    assert not rack.transport.lines


def test_lookup_and_validation(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/api/v1/racks").json()["racks"]
    assert client.get(BASE + "/status").json()["state"] == "idle"
    assert client.get(BASE.replace("rack_01", "absent") + "/status").status_code == 404
    response = client.post(BASE + "/actions", json={})
    assert response.status_code == 400
    assert response.json()["error"]["trace_id"] == response.headers["X-Loom-Trace-Id"]


def test_separate_taps_track_elapsed_cooldown(client, monkeypatch):
    rack = client.app.state.racks["rack_01"]
    clock = [100.0]
    original = rack.controller_for

    def controller_for(*args):
        controller = original(*args)
        controller.clock = lambda: clock[0]
        return controller

    monkeypatch.setattr(rack, "controller_for", controller_for)
    body = {
        "intent": {"type": "tap", "phone_id": "phone_01", "pixel_xy": [540, 1200]},
        "options": {"seed": 42, "include_plan": True},
    }

    def tap():
        response = client.post(BASE + "/actions", json=body)
        assert response.status_code == 200, response.text
        return response.json()["plan_snapshot"]["segments"][0]

    assert tap()["kind"] != "dwell"
    assert rack.positions.last_z_up_monotonic == clock[0]
    clock[0] += 0.025
    body["options"]["dry_run"] = True
    preview = tap()
    assert rack.positions.last_z_up_monotonic == 100.0
    body["options"]["dry_run"] = False
    assert tap() == preview
    assert preview["kind"] == "dwell"
    assert preview["duration_ms"] == pytest.approx(rack.machine.z_actuator.min_cooldown_ms - 25)
    assert rack.positions.last_z_up_monotonic == clock[0]
    clock[0] += 1
    assert tap()["kind"] != "dwell"
