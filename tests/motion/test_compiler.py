from pathlib import Path

import pytest

from loom_gateway.motion.calibration import CoordinateMapper
from loom_gateway.motion.compiler import GCodeCompiler
from loom_gateway.motion.config import MachineConfig, load_machine, load_phones
from loom_gateway.motion.models import MotionPlan, MotionSegment
from loom_gateway.motion.safety import SafetyGuard, SafetyViolationError

ROOT = Path(__file__).resolve().parents[2]


def test_compile_and_fail_closed() -> None:
    machine = load_machine(ROOT / "config/machine.yaml")
    guard = SafetyGuard(machine, CoordinateMapper(load_phones(ROOT / "config/phones.yaml")))
    compiler = GCodeCompiler(machine, guard)
    plan = MotionPlan(
        segments=[
            MotionSegment(kind="rapid", target_xy_mm=(50.0, 50.0), duration_ms=0),
            MotionSegment(kind="z_down", phone_id="phone_01", duration_ms=0),
            MotionSegment(kind="dwell", duration_ms=85),
            MotionSegment(kind="z_up", duration_ms=0),
        ],
        estimated_total_ms=85,
    )
    assert compiler.compile(plan).lines == [
        "G21",
        "G90",
        "G0 X50.000 Y50.000",
        "M3 S1000",
        "G4 P0.025",
        "G4 P0.085",
        "M5",
        "G4 P0.025",
    ]
    bad = plan.model_copy(
        update={
            "segments": [MotionSegment(kind="rapid", target_xy_mm=(500.0, 50.0), duration_ms=0)]
        }
    )
    with pytest.raises(SafetyViolationError):
        compiler.compile(bad)


@pytest.mark.parametrize(
    "mode,down,up",
    [
        ("solenoid_m3", "M3 S1000", "M5"),
        ("coolant_m8", "M8", "M9"),
        ("stepper_z", "G1 Z-1", "G0 Z5"),
    ],
)
def test_z_modes(mode: str, down: str, up: str) -> None:
    raw = load_machine(ROOT / "config/machine.yaml").model_dump()
    raw["z_actuator"].update(mode=mode, down_command=down, up_command=up)
    machine = MachineConfig.model_validate(raw)
    compiler = GCodeCompiler(
        machine, SafetyGuard(machine, CoordinateMapper(load_phones(ROOT / "config/phones.yaml")))
    )
    plan = MotionPlan(
        segments=[
            MotionSegment(kind="rapid", target_xy_mm=(50.0, 50.0), duration_ms=0),
            MotionSegment(kind="z_down", phone_id="phone_01", duration_ms=0),
            MotionSegment(kind="z_up", duration_ms=0),
        ],
        estimated_total_ms=0,
    )
    assert down in compiler.compile(plan).lines and up in compiler.compile(plan).lines
