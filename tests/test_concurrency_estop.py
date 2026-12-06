import asyncio
import threading

import pytest

from loom_gateway.config import load_config
from loom_gateway.drivers.mock import MockRackDriver
from loom_gateway.errors import GatewayError
from loom_gateway.runtime import RackRuntime
from loom_gateway.schemas import Action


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

    from .conftest import BASE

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
