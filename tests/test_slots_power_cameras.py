import yaml
from loom_motion.config import PhonesConfig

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
