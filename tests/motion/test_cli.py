from pathlib import Path

import pytest
from typer.testing import CliRunner

from loom_gateway.motion.cli import _demo_intents, app
from loom_gateway.motion.config import PhonesConfig, load_phones

ROOT = Path(__file__).resolve().parents[2]


def test_single_action_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    # Run from the repository root so the documented default config paths apply.
    monkeypatch.chdir(ROOT)
    runner = CliRunner()
    tap = runner.invoke(
        app, ["dry-run", "--action", "tap", "--phone", "phone_01", "--u", "540", "--v", "1200"]
    )
    assert tap.exit_code == 0, tap.output
    assert "M3 S1000" in tap.output
    swipe = runner.invoke(
        app,
        [
            "dry-run",
            "--action",
            "swipe",
            "--phone",
            "phone_01",
            "--u",
            "300",
            "--v",
            "500",
            "--end-u",
            "800",
            "--end-v",
            "1500",
        ],
    )
    assert swipe.exit_code == 0, swipe.output
    assert "G1 X" in swipe.output
    invalid = runner.invoke(
        app, ["dry-run", "--action", "swipe", "--phone", "phone_01", "--u", "300", "--v", "500"]
    )
    assert invalid.exit_code != 0


def test_demo_uses_configured_phone_ids() -> None:
    raw = load_phones(ROOT / "config/phones.yaml").model_dump()
    raw["phones"] = {"custom_phone": raw["phones"]["phone_01"]}
    intents = _demo_intents(PhonesConfig.model_validate(raw))
    assert len(intents) == 13
    assert {intent.phone_id for intent in intents} == {"custom_phone"}


def test_architecture_is_utf8_text() -> None:
    content = (ROOT / "docs/ARCHITECTURE.md").read_bytes()
    decoded = content.decode("utf-8")
    assert b"\x00" not in content
    assert "\ufffd" not in decoded
    assert "系统架构设计" in decoded
