from pathlib import Path

import numpy as np
import pytest

from loom_gateway.motion.calibration import CoordinateMapper
from loom_gateway.motion.config import load_machine, load_phones, load_profile
from loom_gateway.motion.kinematics import KinematicsEngine
from loom_gateway.motion.models import SwipeIntent, TapIntent

ROOT = Path(__file__).resolve().parents[2]


def engine(seed: int) -> KinematicsEngine:
    mapper = CoordinateMapper(load_phones(ROOT / "config/phones.yaml"))
    profile = load_profile(ROOT / "config/profiles/human_default.yaml").profile
    rates = load_machine(ROOT / "config/machine.yaml").machine.feedrate_mm_per_min
    return KinematicsEngine(mapper, profile, rates, np.random.default_rng(seed))


def test_tap_reproducible_and_bounded() -> None:
    intent = TapIntent(
        phone_id="phone_01", pixel_xy=(540.0, 1200.0), bbox_px=(500.0, 1100.0, 600.0, 1300.0)
    )
    assert engine(42).tap(intent) == engine(42).tap(intent)
    motion = engine(43)
    offsets = []
    for _ in range(1000):
        plan = motion.tap(intent)
        point = plan.segments[0].target_xy_mm
        assert point is not None
        u, v = motion.mapper.mm_to_pixel(intent.phone_id, point)
        assert 500 <= u <= 600 and 1100 <= v <= 1300
        offsets.append(point[0] - 56.0)
    assert 0.2 < np.std(offsets) < 1.5


def test_swipe_curved_and_shaped() -> None:
    plan = engine(0).swipe(
        SwipeIntent(phone_id="phone_01", start_px=(300.0, 500.0), end_px=(800.0, 1500.0))
    )
    lines = [s for s in plan.segments if s.kind == "linear"]
    start = np.asarray(plan.segments[0].target_xy_mm)
    end = np.asarray(lines[-1].target_xy_mm)
    deviation = [
        abs(np.linalg.det(np.stack((end - start, np.asarray(s.target_xy_mm) - start))))
        / np.linalg.norm(end - start)
        for s in lines
    ]
    assert max(deviation) > 0.5
    feeds = [s.feedrate_mm_min for s in lines]
    assert feeds[0] is not None and feeds[-1] is not None
    assert max(f for f in feeds if f is not None) > feeds[0]
    assert max(f for f in feeds if f is not None) > feeds[-1]


def test_swipe_duration_defaults_only_for_none() -> None:
    intent = SwipeIntent(
        phone_id="phone_01", start_px=(300.0, 500.0), end_px=(800.0, 1500.0), duration_ms=1000.0
    )
    assert engine(0).swipe(intent).estimated_total_ms == pytest.approx(1000.0)
    # model_copy bypasses validation, so the engine must not replace zero with the default.
    with pytest.raises(ValueError, match="duration too short"):
        engine(0).swipe(intent.model_copy(update={"duration_ms": 0.0}))


def test_safe_edge_sampling() -> None:
    motion = engine(11)
    tap = TapIntent(phone_id="phone_01", pixel_xy=(40.0, 1200.0))
    swipe = SwipeIntent(phone_id="phone_01", start_px=(40.0, 600.0), end_px=(80.0, 1500.0))
    for _ in range(100):
        tap_xy = motion.tap(tap).segments[0].target_xy_mm
        assert tap_xy is not None
        assert motion.mapper.is_inside_phone_safe_zone("phone_01", *tap_xy)
        plan = motion.swipe(swipe)
        for segment in plan.segments:
            if segment.target_xy_mm is not None:
                assert motion.mapper.is_inside_phone_safe_zone("phone_01", *segment.target_xy_mm)
