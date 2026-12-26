"""Fail-closed validation of physical motion plans."""

import math

from loom_gateway.motion.calibration import CoordinateMapper
from loom_gateway.motion.config import MachineConfig
from loom_gateway.motion.models import MotionPlan, MotionState


class SafetyViolationError(ValueError):
    """A motion plan violates a physical safety constraint."""


class SafetyGuard:
    def __init__(self, machine: MachineConfig, mapper: CoordinateMapper):
        self.machine = machine
        self.mapper = mapper

    def validate(self, plan: MotionPlan, current_state: MotionState | None = None) -> MotionState:
        state = current_state or MotionState()
        down = state.z_is_down
        phone_id = state.phone_id
        xy = state.xy_mm
        on_ms = 0.0
        cooldown = state.cooldown_elapsed_ms
        limits = self.machine.machine.work_area_mm
        z = self.machine.z_actuator
        rates = self.machine.machine.feedrate_mm_per_min
        for index, segment in enumerate(plan.segments):
            point = segment.target_xy_mm
            if not math.isfinite(segment.duration_ms):
                raise SafetyViolationError(f"segment {index}: non-finite duration")
            if point is not None:
                x, y = point
                if not (
                    math.isfinite(x)
                    and math.isfinite(y)
                    and limits.x_min <= x <= limits.x_max
                    and limits.y_min <= y <= limits.y_max
                ):
                    raise SafetyViolationError(f"segment {index}: XY outside work area")
            if segment.feedrate_mm_min is not None:
                feed = segment.feedrate_mm_min
                if not math.isfinite(feed) or not rates.swipe_min <= feed <= rates.swipe_max:
                    raise SafetyViolationError(f"segment {index}: feedrate outside range")
            if segment.kind in ("rapid", "linear") and point is None:
                raise SafetyViolationError(f"segment {index}: missing target")
            if segment.kind == "linear" and segment.feedrate_mm_min is None:
                raise SafetyViolationError(f"segment {index}: missing feedrate")
            elapsed_ms = segment.duration_ms
            if xy is not None and point is not None:
                speed = rates.rapid_travel if segment.kind == "rapid" else segment.feedrate_mm_min
                if speed is not None and speed > 0:
                    elapsed_ms = max(elapsed_ms, math.dist(xy, point) / speed * 60_000)
            if segment.kind == "rapid":
                if down:
                    raise SafetyViolationError(f"segment {index}: rapid while Z down")
                xy = point
            elif segment.kind == "z_down":
                if down or xy is None or segment.phone_id not in self.mapper.phones:
                    raise SafetyViolationError(f"segment {index}: invalid Z down")
                if cooldown < z.min_cooldown_ms:
                    raise SafetyViolationError(f"segment {index}: cooldown too short")
                assert segment.phone_id is not None
                if not self.mapper.is_inside_phone_safe_zone(segment.phone_id, *xy):
                    raise SafetyViolationError(f"segment {index}: Z down outside phone")
                down = True
                phone_id = segment.phone_id
                on_ms = z.engage_delay_ms
            elif segment.kind == "z_up":
                if not down:
                    raise SafetyViolationError(f"segment {index}: Z already up")
                down = False
                phone_id = None
                cooldown = z.release_delay_ms
                on_ms = 0.0
            elif segment.kind == "linear":
                if not down or phone_id is None or segment.phone_id != phone_id:
                    raise SafetyViolationError(f"segment {index}: linear without matching phone")
                assert xy is not None and point is not None
                if not (
                    self.mapper.is_inside_phone_safe_zone(phone_id, *xy)
                    and self.mapper.is_inside_phone_safe_zone(phone_id, *point)
                ):
                    raise SafetyViolationError(f"segment {index}: cross-phone or edge drag")
                xy = point
            if down:
                on_ms += elapsed_ms
                if on_ms > z.max_continuous_on_ms:
                    raise SafetyViolationError(f"segment {index}: solenoid on too long")
            elif segment.kind != "z_up":
                cooldown += elapsed_ms
        if down:
            raise SafetyViolationError("plan ends with Z down")
        return MotionState(
            xy_mm=xy,
            z_is_down=False,
            cooldown_elapsed_ms=cooldown,
            last_z_up_monotonic=state.last_z_up_monotonic,
        )
