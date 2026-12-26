import sys

import pytest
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


@pytest.mark.parametrize("with_matplotlib", [True, False])
def test_simulate_command(tmp_path, monkeypatch, with_matplotlib):
    if not with_matplotlib:
        monkeypatch.setitem(sys.modules, "matplotlib.collections", None)
    output = tmp_path / "trajectory.png"
    result = CliRunner().invoke(
        app,
        [
            "motion",
            "simulate",
            "--machine",
            "config/machine.yaml",
            "--phones",
            "config/phones.yaml",
            "--output",
            str(output),
        ],
    )
    if not with_matplotlib:
        assert result.exit_code == 1
        assert "loom-gateway[sim]" in result.stderr
        assert not output.exists()
        return
    assert result.exit_code == 0, result.output
    assert output.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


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


def test_config_selection(monkeypatch, tmp_path):
    from pathlib import Path

    from loom_gateway.config import find_config, load_config

    root = Path.cwd()
    default = root / "config/gateway.yaml"
    virtual = root / "config/presets/virtual.yaml"
    hardware = root / "config/presets/hardware.yaml"
    monkeypatch.chdir(root / "src/loom_gateway")
    monkeypatch.delenv("LOOM_GATEWAY_CONFIG", raising=False)
    assert find_config() == default
    monkeypatch.setenv("LOOM_GATEWAY_CONFIG", str(hardware))
    assert find_config() == hardware
    assert find_config(preset="virtual") == virtual
    assert find_config(default, "virtual") == default
    assert load_config(virtual).racks["rack_01"].driver == "virtual"
    assert load_config(hardware).racks["rack_01"].hardware.serial_port == "/dev/ttyLoomGRBL"
    assert CliRunner().invoke(app, ["validate-config", "-p", "missing"]).exit_code == 1
    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(app, ["validate-config"]).exit_code == 0
    monkeypatch.delenv("LOOM_GATEWAY_CONFIG")
    assert CliRunner().invoke(app, ["validate-config"]).exit_code == 1


def test_serve_preset(monkeypatch):
    from unittest.mock import Mock

    from loom_gateway import cli
    from loom_gateway.config import find_config

    create = Mock()
    run = Mock()
    monkeypatch.setattr(cli, "create_app", create)
    monkeypatch.setattr(cli.uvicorn, "run", run)
    assert CliRunner().invoke(app, ["serve", "-p", "virtual"]).exit_code == 0
    create.assert_called_once_with(find_config(preset="virtual"))
    run.assert_called_once()
