from typing import Literal

from loom_motion.config import CalibrationPoints, PhoneConfig
from loom_motion.models import MoveIntent, SwipeIntent, TapIntent
from pydantic import BaseModel, ConfigDict, Field


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Tap(TapIntent):
    model_config = ConfigDict(strict=False, allow_inf_nan=False)
    type: Literal["tap"]


class Swipe(SwipeIntent):
    model_config = ConfigDict(strict=False, allow_inf_nan=False)
    type: Literal["swipe"]


class Move(MoveIntent):
    model_config = ConfigDict(strict=False, allow_inf_nan=False)
    type: Literal["move"]


class Options(Model):
    profile: str | None = Field(default=None, pattern=r"^[\w-]+$")
    seed: int | None = Field(default=None, ge=0)
    dry_run: bool = False
    include_plan: bool = False


class Action(Model):
    intent: Tap | Swipe | Move = Field(discriminator="type")
    options: Options = Field(default_factory=Options)


class SlotCalibration(CalibrationPoints):
    model_config = ConfigDict(strict=False, allow_inf_nan=False)


class SlotConfig(PhoneConfig):
    calibration_points: SlotCalibration
    model_config = ConfigDict(strict=False, allow_inf_nan=False)
    slot_id: str = Field(min_length=1)
    model_name: str | None = None


class CameraDescriptor(Model):
    cam_id: str
    role: str
    resolution: tuple[int, int]
    snapshot_url: str
    mjpeg_url: str


class SlotPowerState(Model):
    charging: bool = False
    battery_pct: float | None = None
    temp_c: float | None = None
    fan_rpm: int | None = None


class FaultInjectionConfig(Model):
    grbl_timeout_next: bool = False
    grbl_alarm_after_lines: int | None = Field(default=None, ge=0)
    touch_drop_rate: float = Field(default=0, ge=0, le=1)
