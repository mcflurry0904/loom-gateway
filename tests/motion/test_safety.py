import math
from pathlib import Path

import pytest

from loom_gateway.motion.calibration import CoordinateMapper
from loom_gateway.motion.config import load_machine, load_phones
from loom_gateway.motion.models import MotionPlan, MotionSegment, MotionState
from loom_gateway.motion.safety import SafetyGuard, SafetyViolationError

ROOT = Path(__file__).resolve().parents[2]


def guard() -> SafetyGuard:
    return SafetyGuard(
        load_machine(ROOT / "config/machine.yaml"),
        CoordinateMapper(load_phones(ROOT / "config/phones.yaml")),
    )


def plan(*segments: MotionSegment) -> MotionPlan:
    return MotionPlan(segments=list(segments), estimated_total_ms=0)


def seg(
    kind: str, xy: tuple[float, float] | None = None, duration: float = 0, phone: str | None = None
) -> MotionSegment:
    return MotionSegment(kind=kind, target_xy_mm=xy, duration_ms=duration, phone_id=phone)  # type: ignore[arg-type]


def test_valid_tap_and_limits() -> None:
    valid = plan(
        seg("rapid", (50, 50)),
        seg("z_down", phone="phone_01"),
        seg("dwell", duration=85),
        seg("z_up"),
    )
    assert not guard().validate(valid).z_is_down
    with pytest.raises(SafetyViolationError, match="XY"):
        guard().validate(plan(seg("rapid", (401, 50))))


def test_initial_move_preserves_completed_cooldown() -> None:
    safety = guard()
    state = safety.validate(plan(seg("rapid", (50.0, 50.0))))
    assert math.isfinite(state.cooldown_elapsed_ms)
    tap = plan(seg("z_down", phone="phone_01"), seg("z_up"))
    assert not safety.validate(tap, state).z_is_down


@pytest.mark.parametrize(
    "segments",
    [
        [
            seg("rapid", (50, 50)),
            seg("z_down", phone="phone_01"),
            seg("rapid", (60, 60)),
            seg("z_up"),
        ],
        [seg("rapid", (50, 50)), seg("z_down", phone="phone_01")],
        [
            seg("rapid", (50, 50)),
            seg("z_down", phone="phone_01"),
            seg("dwell", duration=5000),
            seg("z_up"),
        ],
        [
            seg("rapid", (50, 50)),
            seg("z_down", phone="phone_01"),
            seg("linear", (150, 50), phone="phone_02"),
            seg("z_up"),
        ],
    ],
)
def test_red_lines(segments: list[MotionSegment]) -> None:
    with pytest.raises(SafetyViolationError):
        guard().validate(plan(*segments))


def test_cooldown_and_invalid_values() -> None:
    tap = plan(seg("rapid", (50, 50)), seg("z_down", phone="phone_01"), seg("z_up"))
    state = guard().validate(tap)
    with pytest.raises(SafetyViolationError, match="cooldown"):
        guard().validate(tap, state)
    with pytest.raises(SafetyViolationError, match="non-finite"):
        guard().validate(plan(seg("dwell").model_copy(update={"duration_ms": float("nan")})))
    with pytest.raises(SafetyViolationError, match="feedrate"):
        guard().validate(
            plan(
                seg("rapid", (50, 50)),
                seg("z_down", phone="phone_01"),
                seg("linear", (51, 50), phone="phone_01"),
                seg("z_up"),
            )
        )
    with pytest.raises(SafetyViolationError, match="invalid Z down"):
        guard().validate(plan(seg("z_down", phone="phone_01")))
    with pytest.raises(SafetyViolationError, match="outside phone"):
        guard().validate(plan(seg("rapid", (21, 50)), seg("z_down", phone="phone_01")))


def test_heat_uses_physical_minimum_duration() -> None:
    long_drag = plan(
        seg("rapid", (25, 50)),
        seg("z_down", phone="phone_01"),
        MotionSegment(
            kind="linear",
            target_xy_mm=(85.0, 50.0),
            feedrate_mm_min=1200.0,
            duration_ms=0,
            phone_id="phone_01",
        ),
        seg("z_up"),
    )
    with pytest.raises(SafetyViolationError, match="solenoid"):
        guard().validate(long_drag)
    with pytest.raises(SafetyViolationError, match="already up"):
        guard().validate(plan(seg("z_up")))
    with pytest.raises(SafetyViolationError, match="rapid while Z down"):
        guard().validate(
            plan(seg("rapid", (60, 50))),
            MotionState(xy_mm=(50.0, 50.0), z_is_down=True, phone_id="phone_01"),
        )
