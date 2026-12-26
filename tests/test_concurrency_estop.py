import asyncio
import threading
import time
from unittest.mock import Mock, call

import pytest
from fastapi.testclient import TestClient

from loom_gateway.app import create_app
from loom_gateway.config import load_config
from loom_gateway.drivers.hardware import HardwareRackDriver
from loom_gateway.drivers.mock import MockRackDriver
from loom_gateway.errors import GatewayError
from loom_gateway.runtime import RackRuntime
from loom_gateway.schemas import Action

from .conftest import BASE


async def test_interrupt(monkeypatch):
    cfg = load_config("config/gateway.yaml").racks["rack_01"]
    driver = MockRackDriver("rack_01", cfg)
    rack = RackRuntime(driver, cfg)
    await rack.startup()
    entered, release = threading.Event(), threading.Event()
    original = driver.transport.execute_program

    def slow(program):
        entered.set()
        assert release.wait(3)
        return original(program)

    monkeypatch.setattr(driver.transport, "execute_program", slow)
    action = Action.model_validate({"intent": {"type": "move", "target_mm": [1, 2]}})
    task = asyncio.create_task(rack.action("a", action))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        with pytest.raises(GatewayError, match="rack in use"):
            await rack.action("b", action)
        await asyncio.wait_for(rack.estop("c", "manual"), 0.2)
        assert driver.transport.stopped
        with pytest.raises(GatewayError, match="manual"):
            await rack.action("d", action)
        release.set()
        with pytest.raises(GatewayError):
            await task
        await rack.reset("e", False)
        assert rack.status()["state"] == "idle"
    finally:
        release.set()
        await rack.shutdown()


def test_http_estop(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from time import monotonic

    transport = client.app.state.racks["rack_01"].transport
    entered, release = threading.Event(), threading.Event()
    execute = transport.execute_program

    def slow(program):
        entered.set()
        assert release.wait(3)
        return execute(program)

    monkeypatch.setattr(transport, "execute_program", slow)
    body = {"intent": {"type": "move", "target_mm": [10, 20]}}
    with ThreadPoolExecutor(1) as worker:
        pending = worker.submit(client.post, BASE + "/actions", json=body)
        try:
            assert entered.wait(2)
            assert client.post(BASE + "/actions", json=body).json()["error"]["code"] == "RACK_BUSY"
            started = monotonic()
            response = client.post(BASE + "/estop")
            assert monotonic() - started < 0.2
            assert response.json()["state"] == "alarm" and transport.stopped
        finally:
            release.set()
        assert pending.result().status_code == 503


async def test_estop_before_controller_startup():
    cfg = load_config("config/gateway.yaml").racks["rack_01"]
    rack = RackRuntime(MockRackDriver("rack_01", cfg), cfg)
    try:
        before = time.monotonic()
        await rack.estop("stop", "manual")
        assert before <= rack.positions.last_z_up_monotonic <= time.monotonic()
        assert not rack.positions.z_is_down
    finally:
        await rack.shutdown()


@pytest.mark.parametrize(
    "address, opener", [("COM5", "Serial"), ("socket://127.0.0.1:8761", "serial_for_url")]
)
def test_disconnected_estop_then_reset_and_tap(monkeypatch, address, opener):
    first, second = Mock(), Mock()
    second.readline.return_value = b"ok\r\n"
    connect = Mock(side_effect=[first, second])
    monkeypatch.setattr(f"loom_gateway.motion.transport.grbl.serial.{opener}", connect)

    def factory(key, cfg):
        cfg.hardware.serial_port = address
        driver = HardwareRackDriver(key, cfg)
        driver.transport.config.startup_delay_sec = 0
        return driver

    with TestClient(create_app(driver_factory=factory)) as client:
        rack = client.app.state.racks["rack_01"]
        rack.transport.disconnect()
        assert not rack.transport.is_connected
        rack.positions.z_is_down = True
        now = 100.0
        rack.controller.clock = lambda: now
        stopped = client.post(BASE + "/estop")
        assert stopped.json()["state"] == "alarm"
        assert stopped.json()["z_is_down"] is False
        assert rack.positions.last_z_up_monotonic == now
        assert rack.controller.state == rack.positions

        now += 0.025
        reset = client.post(BASE + "/reset", json={"home": False})
        assert reset.json()["state"] == "idle"
        assert connect.call_count == 2
        second.write.assert_called_once_with(b"\r\n\r\n")
        response = client.post(
            BASE + "/actions",
            json={
                "intent": {"type": "tap", "phone_id": "phone_01", "pixel_xy": [540, 1200]},
                "options": {"include_plan": True, "seed": 7},
            },
        )
        assert response.status_code == 200, response.text
        dwell = response.json()["plan_snapshot"]["segments"][0]
        assert dwell["kind"] == "dwell"
        assert dwell["duration_ms"] == pytest.approx(rack.machine.z_actuator.min_cooldown_ms - 25)
        assert call(b"M3 S1000\n") in second.write.call_args_list
        assert second.write.call_args == call(b"G4 P0\n")
