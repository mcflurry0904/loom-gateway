import yaml

from loom_gateway.motion.config import PhonesConfig

from .conftest import BASE


def test_slots(client):
    slot = client.get(BASE + "/slots").json()["slots"][0] | {"slot_id": "copy"}
    assert client.post(BASE + "/slots", json=slot).status_code == 200
    assert client.patch(BASE + "/slots/copy", json={"safe_margin_mm": 3}).status_code == 200
    action = {"intent": {"type": "tap", "phone_id": "copy", "pixel_xy": [540, 1200]}}
    assert client.post(BASE + "/actions", json=action).status_code == 200
    exported = client.get(BASE + "/slots/export-phones-yaml")
    assert PhonesConfig.model_validate(yaml.safe_load(exported.text), strict=False).phones["copy"]
    assert client.patch(BASE + "/power/copy", json={"charging": True}).json()["charging"]
    assert client.get(BASE + "/power").json()["slots"]["copy"]["charging"]
    assert client.get(BASE + "/cameras").json()["cameras"][0]["snapshot_url"]
    assert client.delete(BASE + "/slots/copy").status_code == 200
    assert client.post(BASE + "/actions", json=action).status_code == 404


def test_slot_response_and_calibration_use_registry_result(client, monkeypatch):
    rack = client.app.state.racks["rack_01"]
    registry = rack.driver.get_slot_registry()
    upsert = registry.upsert_slot

    async def normalize(slot):
        return await upsert(slot.model_copy(update={"model_name": "device", "safe_margin_mm": 4.0}))

    monkeypatch.setattr(registry, "upsert_slot", normalize)
    slot = client.get(BASE + "/slots").json()["slots"][0] | {"slot_id": "new"}
    response = client.post(BASE + "/slots", json=slot)
    assert response.status_code == 200, response.text
    assert response.json()["slot"] == slot | {"model_name": "device", "safe_margin_mm": 4.0}
    assert rack.slots["new"].model_name == "device"
    assert rack.controller.mapper.phones["new"].safe_margin_mm == 4.0
