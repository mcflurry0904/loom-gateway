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


@pytest.mark.parametrize("empty", [False, True])
@pytest.mark.parametrize("wrapped", [False, True])
async def test_virtual(empty, wrapped):
    import json

    import httpx

    from loom_gateway.drivers.virtual import VirtualRackDriver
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


@pytest.mark.parametrize("kind", ["virtual", "hardware"])
async def test_grbl_tcp_reconnect_and_configured_lift(tmp_path, kind):
    import socket
    from concurrent.futures import ThreadPoolExecutor

    import yaml

    from loom_gateway.drivers.hardware import HardwareRackDriver
    from loom_gateway.drivers.virtual import VirtualRackDriver

    cfg = load_config("config/gateway.yaml").racks["rack_01"]
    machine = yaml.safe_load(cfg.machine_config.read_text(encoding="utf8"))
    machine["z_actuator"].update(mode="coolant_m8", down_command="M8", up_command="M9")
    machine["serial"].update(timeout_sec=0.15, startup_delay_sec=0, command_timeout_sec=2)
    cfg.machine_config = tmp_path / "machine.yaml"
    cfg.machine_config.write_text(yaml.safe_dump(machine), encoding="utf8")

    def serve(listener):
        sessions = []
        for _ in range(2):
            conn, _ = listener.accept()
            received = bytearray()
            with conn:
                conn.settimeout(5)
                conn.sendall(b"Grbl 1.1h ['$' for help]\r\n")
                line = bytearray()
                while chunk := conn.recv(256):
                    received.extend(chunk)
                    for byte in chunk:
                        if byte in (ord("!"), 0x18):
                            continue
                        if byte == 10:
                            if line.strip():
                                conn.sendall(b"ok\r\n")
                            line.clear()
                        else:
                            line.append(byte)
            sessions.append(bytes(received))
        return sessions

    with socket.socket() as listener, ThreadPoolExecutor(1) as worker:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(5)
        url = f"socket://127.0.0.1:{listener.getsockname()[1]}"
        cfg.hardware.serial_port = cfg.virtual.grbl_socket_url = url
        driver = (HardwareRackDriver if kind == "hardware" else VirtualRackDriver)("r", cfg)
        transport = driver.get_motion_transport()
        server = worker.submit(serve, listener)
        try:
            transport.connect()
            assert transport.port.readline() == b""
            assert transport.send_line("G0 X1") == "ok"
            transport.emergency_stop()
            with pytest.raises(GrblExecutionError):
                transport.send_line("G0 X99")
            # Consume the lift acknowledgement before closing the TCP stream.
            assert transport.port.readline() == b"ok\r\n"
            transport.disconnect()
            assert transport.port is None
            transport.connect()
            assert transport.send_line("G0 X2") == "ok"
        finally:
            transport.disconnect()
            await driver.shutdown()
        assert server.result(timeout=5) == [b"\r\n\r\nG0 X1\n!\x18M9\n", b"\r\n\r\nG0 X2\n"]
