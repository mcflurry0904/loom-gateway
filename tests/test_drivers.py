import httpx
import numpy as np
import pytest

from loom_gateway.config import load_config
from loom_gateway.drivers.mock import MockRackDriver
from loom_gateway.drivers.virtual import VirtualRackDriver
from loom_gateway.errors import GatewayError
from loom_gateway.motion.config import load_machine, load_phones, load_profile
from loom_gateway.motion.models import MoveIntent
from loom_gateway.motion.pipeline import MotionController
from loom_gateway.motion.transport import GrblExecutionError, GrblSerialTransport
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
    assert (await driver.list_cameras())[0].snapshot_url == "http://localhost/sentry.jpg"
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
    assert await driver.list_cameras() == cfg.hardware.cameras
    slot = (await driver.list_slots())[0].model_copy(update={"slot_id": "phone_03"})
    await driver.upsert_slot(slot)
    assert "phone_03" in load_phones(dest).phones
    cfg.hardware.power.backend = "uhubctl"
    cfg.hardware.power.hub_location = "1-2"
    await driver.set_charging("phone_03", True)
    run.assert_awaited_once_with("uhubctl", "-l", "1-2", "-p", "3", "-a", "on")
    await driver.remove_slot("phone_03")
    assert "phone_03" not in load_phones(dest).phones


async def test_uhubctl_timeout_kills_and_reaps_process(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, Mock, call

    from loom_gateway.drivers.hardware import run_command

    process = Mock(communicate=AsyncMock(), wait=AsyncMock())
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
    wait_for = asyncio.wait_for

    async def expire(awaitable, timeout):
        assert timeout == 10
        return await wait_for(awaitable, timeout=0)

    monkeypatch.setattr(asyncio, "wait_for", expire)
    with pytest.raises(OSError, match="uhubctl timed out"):
        await run_command("uhubctl", "-a", "off")
    assert process.mock_calls == [call.communicate(), call.kill(), call.wait()]
    process.wait.assert_awaited_once()


@pytest.mark.parametrize("empty", [False, True])
@pytest.mark.parametrize("wrapped", [False, True])
async def test_virtual(empty, wrapped):
    import json

    from loom_gateway.schemas import SlotConfig

    cfg = load_config("config/gateway.yaml").racks["rack_01"]
    phone = load_phones(cfg.phones_config).phones["phone_01"]
    slot = SlotConfig(slot_id="phone_01", **phone.model_dump())
    virtual_slot = slot.model_dump(mode="json") | {
        "model_name": "Generic-6.7-inch",
        "adapter_type": "web_mock",
        "adapter_target": None,
        "physical_size_mm": [72.0, 160.0, 8.2],
        "pose": {"center_mm": [56.0, 100.0], "yaw_deg": 0.0},
        "pose_drifted": False,
        "mock_mode": "target_grid",
    }
    expected = slot.model_copy(update={"model_name": virtual_slot["model_name"]})
    camera = cfg.hardware.cameras[0]
    power = {"phone_01": {"slot_id": "phone_01", "charging": True}}
    if wrapped:
        power["phone_02"] = {"slot_id": "phone_02", "fan_rpm": 1500}
    else:
        power["phone_01"]["fan_rpm"] = 1234
    calls = []

    def daemon(request):
        calls.append((request.method, request.url.path))
        if request.method == "PUT" and request.url.path == "/api/slots/phone_01":
            assert json.loads(request.content) == slot.model_dump(
                mode="json", exclude={"slot_id"}, exclude_none=True
            )
            return httpx.Response(200, json=virtual_slot)
        if request.method == "PATCH" and request.url.path.startswith("/api/power/"):
            if empty:
                return httpx.Response(204)
            return httpx.Response(
                200,
                json={"slot_id": "phone_01", "charging": True, "battery_pct": 89, "online": True},
            )
        data = {
            "/api/slots": {"slots": [virtual_slot]} if wrapped else [virtual_slot],
            "/api/cameras": {"cameras": [camera.model_dump(mode="json") | {"noise_level": 0.1}]},
            "/api/faults": {"touch_drop_rate": 0.2, "virtual_only": True},
            "/api/power": {"fan_rpm": 1800, "slots": power} if wrapped else power,
        }.get(request.url.path, {})
        return httpx.Response(200, json=data)

    driver = VirtualRackDriver("r", cfg, httpx.MockTransport(daemon))
    try:
        assert await driver.list_slots() == [expected]
        assert await driver.upsert_slot(slot) == expected
        await driver.remove_slot(slot.slot_id)
        assert await driver.upsert_slot(slot) == expected
        state = await driver.set_charging(slot.slot_id, True)
        assert state.charging and state.battery_pct == (None if empty else 89)
        expected_rpm = 1800 if wrapped else 1234
        if empty:
            assert state.fan_rpm == expected_rpm
        assert calls.count(("GET", "/api/power")) == int(empty)
        states = await driver.get_status()
        assert states["phone_01"].fan_rpm == expected_rpm
        if wrapped:
            assert states["phone_02"].fan_rpm == 1500
        assert await driver.list_cameras() == [camera]
        assert (await driver.configure_faults(FaultInjectionConfig())).touch_drop_rate == 0.2
        assert calls.count(("PUT", "/api/slots/phone_01")) == 2
        assert ("POST", "/api/faults") in calls
    finally:
        await driver.shutdown()


@pytest.mark.parametrize("error_type", [httpx.RemoteProtocolError, httpx.ReadError])
async def test_virtual_retries_power_poll_once(error_type):
    calls = []

    def daemon(request):
        calls.append((request.method, request.url.path))
        if len(calls) == 1:
            raise error_type("Server disconnected without sending a response")
        return httpx.Response(200, json={"phone_01": {"charging": True}})

    cfg = load_config("config/gateway.yaml").racks["rack_01"]
    driver = VirtualRackDriver("r", cfg, httpx.MockTransport(daemon))
    try:
        assert (await driver.get_status())["phone_01"].charging
        assert calls == [("GET", "/api/power")] * 2
    finally:
        await driver.shutdown()


@pytest.mark.parametrize("error_type", [httpx.RemoteProtocolError, httpx.ReadError])
@pytest.mark.parametrize(
    "method, path, attempts",
    [
        ("GET", "power", 2),
        ("PATCH", "power/phone_01", 1),
        ("POST", "faults", 1),
        ("PUT", "slots/phone_01", 1),
        ("DELETE", "slots/phone_01", 1),
    ],
)
async def test_virtual_disconnect_retry_limit(method, path, attempts, error_type):
    calls = []
    message = "Server disconnected without sending a response"

    def daemon(request):
        calls.append((request.method, request.url.path))
        raise error_type(message)

    cfg = load_config("config/gateway.yaml").racks["rack_01"]
    driver = VirtualRackDriver("r", cfg, httpx.MockTransport(daemon))
    try:
        with pytest.raises(GatewayError, match=message) as exc:
            await driver.request(method, path)
        assert exc.value.code == "HARDWARE_EXECUTION_ERROR"
        assert calls == [(method, "/api/" + path)] * attempts
    finally:
        await driver.shutdown()


@pytest.mark.parametrize(
    "path, code",
    [
        ("slots/missing", "SLOT_NOT_FOUND"),
        ("power/missing", "SLOT_NOT_FOUND"),
        ("slots", "HARDWARE_EXECUTION_ERROR"),
        ("power", "HARDWARE_EXECUTION_ERROR"),
        ("cameras", "HARDWARE_EXECUTION_ERROR"),
        ("faults", "HARDWARE_EXECUTION_ERROR"),
    ],
)
async def test_virtual_404_is_slot_specific(path, code):
    def daemon(request):
        assert request.url.path == "/api/" + path
        return httpx.Response(404)

    cfg = load_config("config/gateway.yaml").racks["rack_01"]
    driver = VirtualRackDriver("r", cfg, httpx.MockTransport(daemon))
    try:
        with pytest.raises(GatewayError) as exc:
            if path == "cameras":
                await driver.list_cameras()
            else:
                await driver.request("GET", path)
        assert exc.value.code == code
    finally:
        await driver.shutdown()


@pytest.mark.parametrize(
    "path, body",
    [
        ("slots", None),
        ("slots", {"other": []}),
        ("slots", {"slots": [None]}),
        ("cameras", None),
        ("cameras", {"cameras": {}}),
        ("cameras", [{"cam_id": "broken"}]),
        ("power", None),
        ("power", []),
        ("power", {"slots": None}),
        ("power", {"slots": {"phone_01": "offline"}}),
        ("power", {"phone_01": {"charging": []}}),
    ],
)
async def test_virtual_invalid_daemon_response(path, body):
    def daemon(request):
        assert request.url.path == "/api/" + path
        return httpx.Response(200) if body is None else httpx.Response(200, json=body)

    cfg = load_config("config/gateway.yaml").racks["rack_01"]
    driver = VirtualRackDriver("r", cfg, httpx.MockTransport(daemon))
    read = {"slots": driver.list_slots, "cameras": driver.list_cameras, "power": driver.get_status}
    try:
        with pytest.raises(GatewayError) as exc:
            await read[path]()
        assert exc.value.code == "HARDWARE_EXECUTION_ERROR"
        assert exc.value.status == 503
    finally:
        await driver.shutdown()


def test_hardware_fault_route(monkeypatch):
    from fastapi.testclient import TestClient

    from loom_gateway.app import create_app
    from loom_gateway.drivers.hardware import HardwareRackDriver
    from loom_gateway.motion.transport.mock import MockSerialTransport

    def factory(key, cfg):
        driver = HardwareRackDriver(key, cfg)
        driver.transport = MockSerialTransport()
        return driver

    with TestClient(create_app(driver_factory=factory)) as client:
        result = client.post("/api/v1/racks/rack_01/debug/faults", json={})
        assert result.status_code == 501
        assert result.json()["error"]["code"] == "UNSUPPORTED_IN_DRIVER"


@pytest.mark.parametrize("kind", ["virtual", "hardware"])
async def test_driver_grbl_port_and_configured_lift(tmp_path, kind):
    import yaml

    from loom_gateway.drivers.hardware import HardwareRackDriver

    cfg = load_config("config/gateway.yaml").racks["rack_01"]
    machine = yaml.safe_load(cfg.machine_config.read_text(encoding="utf8"))
    machine["z_actuator"].update(mode="coolant_m8", down_command="M8", up_command="M9")
    cfg.machine_config = tmp_path / "machine.yaml"
    cfg.machine_config.write_text(yaml.safe_dump(machine), encoding="utf8")

    driver = (HardwareRackDriver if kind == "hardware" else VirtualRackDriver)("r", cfg)
    try:
        transport = driver.get_motion_transport()
        assert type(transport) is GrblSerialTransport
        assert transport.config.port == (
            cfg.hardware.serial_port if kind == "hardware" else cfg.virtual.grbl_socket_url
        )
        assert transport.up_command == "M9"
    finally:
        await driver.shutdown()
