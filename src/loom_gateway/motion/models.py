"""Validated contracts shared by the motion pipeline."""

import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class TapIntent(Contract):
    phone_id: str
    pixel_xy: tuple[float, float]
    bbox_px: tuple[float, float, float, float] | None = None
    dwell_ms: float | None = None

    @model_validator(mode="after")
    def check_bounds(self) -> "TapIntent":
        if self.bbox_px is not None:
            left, top, right, bottom = self.bbox_px
            if left >= right or top >= bottom:
                raise ValueError("invalid bbox")
        if self.dwell_ms is not None and self.dwell_ms < 0:
            raise ValueError("negative dwell")
        return self


class SwipeIntent(Contract):
    phone_id: str
    start_px: tuple[float, float]
    end_px: tuple[float, float]
    duration_ms: float | None = Field(default=None, gt=0)


class MoveIntent(Contract):
    target_mm: tuple[float, float]


ActionIntent = TapIntent | SwipeIntent | MoveIntent


class MotionSegment(Contract):
    kind: Literal["rapid", "linear", "z_down", "z_up", "dwell"]
    target_xy_mm: tuple[float, float] | None = None
    feedrate_mm_min: float | None = None
    duration_ms: float = Field(ge=0)
    phone_id: str | None = None


class MotionPlan(Contract):
    segments: list[MotionSegment]
    estimated_total_ms: float = Field(ge=0)


class MotionState(Contract):
    xy_mm: tuple[float, float] | None = None
    z_is_down: bool = False
    phone_id: str | None = None
    # Before the first Z engagement, any finite cooldown requirement is satisfied.
    cooldown_elapsed_ms: float = sys.float_info.max
    last_z_up_monotonic: float | None = None


class GCodeProgram(Contract):
    lines: list[str]
    source_plan: MotionPlan


class ExecutionReport(Contract):
    lines_sent: int
    responses: list[str]
