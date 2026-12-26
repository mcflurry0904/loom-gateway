from pathlib import Path

import pytest
from pydantic import ValidationError

from loom_gateway.motion.config import (
    Feedrates,
    MachineConfig,
    PhonesConfig,
    ProfileConfig,
    load_machine,
    load_phones,
    load_profile,
)
from loom_gateway.motion.models import SwipeIntent, TapIntent

ROOT = Path(__file__).resolve().parents[2]


def test_load_configs() -> None:
    assert load_machine(ROOT / "config/machine.yaml").machine.name == "loom-gantry-01"
    assert len(load_phones(ROOT / "config/phones.yaml").phones) == 2
    assert load_profile(ROOT / "config/profiles/human_default.yaml").profile.tap.dwell_mean_ms == 85


def test_strict_contract() -> None:
    with pytest.raises(ValidationError):
        TapIntent(phone_id="p", pixel_xy=("1", 2.0))  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_coordinates_rejected(value: float) -> None:
    with pytest.raises(ValidationError):
        TapIntent(phone_id="p", pixel_xy=(value, 2.0))
    raw = load_phones(ROOT / "config/phones.yaml").model_dump()
    raw["phones"]["phone_01"]["calibration_points"]["physical_mm"][0] = (1.0, value)
    with pytest.raises(ValidationError):
        PhonesConfig.model_validate(raw, strict=False)


@pytest.mark.parametrize("duration", [0.0, -1.0])
def test_nonpositive_swipe_duration_rejected(duration: float) -> None:
    with pytest.raises(ValidationError):
        SwipeIntent(phone_id="p", start_px=(0.0, 0.0), end_px=(1.0, 1.0), duration_ms=duration)


def test_feedrate_interval() -> None:
    with pytest.raises(ValidationError):
        Feedrates(rapid_travel=10.0, swipe_min=6.0, swipe_max=5.0)
    Feedrates(rapid_travel=10.0, swipe_min=5.0, swipe_max=5.0)


@pytest.mark.parametrize("field", ["down_command", "up_command"])
@pytest.mark.parametrize("separator", ["\r", "\n"])
def test_actuator_commands_cannot_span_lines(field: str, separator: str) -> None:
    raw = load_machine(ROOT / "config/machine.yaml").model_dump()
    raw["z_actuator"][field] = f"M5{separator}M3"
    with pytest.raises(ValidationError):
        MachineConfig.model_validate(raw)


@pytest.mark.parametrize("resolution", [(0, 2400), (1080, -1)])
def test_invalid_screen_resolution(resolution: tuple[int, int]) -> None:
    raw = load_phones(ROOT / "config/phones.yaml").model_dump()
    raw["phones"]["phone_01"]["screen_resolution"] = resolution
    with pytest.raises(ValidationError):
        PhonesConfig.model_validate(raw)


@pytest.mark.parametrize(
    "section,changes",
    [
        ("tap", {"dwell_min_ms": 100.0, "dwell_max_ms": 50.0}),
        ("swipe", {"min_segments": 30, "max_segments": 20}),
        ("swipe", {"start_dwell_range_ms": (-1.0, 2.0)}),
        ("swipe", {"start_dwell_range_ms": (2.0, 1.0)}),
        ("swipe", {"end_dwell_range_ms": (-1.0, 2.0)}),
        ("swipe", {"end_dwell_range_ms": (2.0, 1.0)}),
    ],
)
def test_invalid_profile_intervals(section: str, changes: dict[str, object]) -> None:
    raw = load_profile(ROOT / "config/profiles/human_default.yaml").model_dump()
    raw["profile"][section].update(changes)
    with pytest.raises(ValidationError):
        ProfileConfig.model_validate(raw)


def test_equal_profile_bounds_are_allowed() -> None:
    raw = load_profile(ROOT / "config/profiles/human_default.yaml").model_dump()
    raw["profile"]["tap"].update(dwell_min_ms=50.0, dwell_max_ms=50.0)
    raw["profile"]["swipe"].update(
        min_segments=10,
        max_segments=10,
        start_dwell_range_ms=(0.0, 0.0),
        end_dwell_range_ms=(1.0, 1.0),
    )
    ProfileConfig.model_validate(raw)
