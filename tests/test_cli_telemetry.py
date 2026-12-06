from fastapi.testclient import TestClient
from typer.testing import CliRunner

from loom_gateway.app import create_app
from loom_gateway.cli import app
from loom_gateway.drivers.mock import MockRackDriver


def test_cli(tmp_path):
    runner = CliRunner()
    assert runner.invoke(app, ["validate-config"]).exit_code == 0
    assert (
        runner.invoke(app, ["validate-config", "--config", str(tmp_path / "absent")]).exit_code == 1
    )


def test_periodic():
    def factory(key, cfg):
        cfg.telemetry.power_poll_interval_sec = 0.025
        return MockRackDriver(key, cfg)

    with (
        TestClient(create_app(driver_factory=factory)) as client,
        client.websocket_connect("/ws/v1/racks/rack_01/events") as ws,
    ):
        event = ws.receive_json()
        assert event["type"] == "power.telemetry"
        assert event["payload"]["slots"]["phone_01"]["battery_pct"] is not None
