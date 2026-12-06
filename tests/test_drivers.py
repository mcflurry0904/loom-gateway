import numpy as np
import pytest
from loom_motion.config import load_machine, load_phones, load_profile
from loom_motion.models import MoveIntent
from loom_motion.pipeline import MotionController
from loom_motion.transport.base import GrblExecutionError

from loom_gateway.config import load_config
from loom_gateway.drivers.mock import MockRackDriver
from loom_gateway.schemas import FaultInjectionConfig


async def test_mock():
    config = load_config("config/gateway.yaml").racks["rack_01"]
    driver = MockRackDriver("rack_01", config)
    await driver.startup()
    with MotionController(
        load_machine(config.machine_config),
        load_phones(config.phones_config),
        load_profile(config.profiles_dir / "human_default.yaml"),
        driver.get_motion_transport(),
        np.random.default_rng(1),
    ) as controller:
        move = MoveIntent(target_mm=(10.0, 10.0))
        assert controller.execute([move]).lines == driver.transport.lines
        await driver.configure_faults(FaultInjectionConfig(grbl_timeout_next=True))
        with pytest.raises(GrblExecutionError):
            controller.execute([move])
    assert (await driver.set_charging("phone_01", True)).charging
    assert await driver.remove_slot("phone_01")
    assert "phone_01" in load_phones(config.phones_config).phones


async def test_hardware(tmp_path):
    from shutil import copyfile
    from unittest.mock import AsyncMock

    from loom_gateway.drivers.hardware import HardwareRackDriver

    cfg = load_config("config/gateway.yaml").racks["rack_01"]
    dest = tmp_path / "phones.yaml"
    copyfile(cfg.phones_config, dest)
    cfg.phones_config = dest
    run = AsyncMock()
    driver = HardwareRackDriver("r", cfg, run)
    await driver.startup()
    slot = (await driver.list_slots())[0].model_copy(update={"slot_id": "phone_03"})
    await driver.upsert_slot(slot)
    assert "phone_03" in load_phones(dest).phones
    cfg.hardware.power.backend = "uhubctl"
    cfg.hardware.power.hub_location = "1-2"
    await driver.set_charging("phone_03", True)
    run.assert_awaited_once_with("uhubctl", "-l", "1-2", "-p", "3", "-a", "on")
    await driver.remove_slot("phone_03")
    assert "phone_03" not in load_phones(dest).phones


async def test_virtual():
    import httpx

    from loom_gateway.drivers.virtual import VirtualRackDriver
    from loom_gateway.schemas import SlotConfig

    cfg = load_config("config/gateway.yaml").racks["rack_01"]
    phone = load_phones(cfg.phones_config).phones["phone_01"]
    slot = SlotConfig(slot_id="phone_01", **phone.model_dump())
    calls = []

    def daemon(request):
        calls.append((request.method, request.url.path))
        data = {
            "/api/slots": [slot.model_dump(mode="json")],
            "/api/cameras": [],
            "/api/power": {"phone_01": {"charging": True}},
        }.get(request.url.path, {})
        return httpx.Response(200, json=data)

    driver = VirtualRackDriver("r", cfg, httpx.MockTransport(daemon))
    try:
        assert await driver.list_slots() == [slot]
        await driver.upsert_slot(slot)
        await driver.remove_slot(slot.slot_id)
        await driver.upsert_slot(slot)
        assert (await driver.set_charging(slot.slot_id, True)).charging
        assert await driver.list_cameras() == []
        await driver.configure_faults(FaultInjectionConfig())
        assert ("PATCH", "/api/slots/phone_01") in calls
        assert ("POST", "/api/faults") in calls
    finally:
        await driver.shutdown()


def test_hardware_fault_route(monkeypatch):
    from fastapi.testclient import TestClient
    from loom_motion.transport.mock import MockSerialTransport

    from loom_gateway.app import create_app
    from loom_gateway.drivers.hardware import HardwareRackDriver

    def factory(key, cfg):
        driver = HardwareRackDriver(key, cfg)
        driver.transport = MockSerialTransport()
        return driver

    with TestClient(create_app(driver_factory=factory)) as client:
        result = client.post("/api/v1/racks/rack_01/debug/faults", json={})
        assert result.status_code == 501
        assert result.json()["error"]["code"] == "UNSUPPORTED_IN_DRIVER"
