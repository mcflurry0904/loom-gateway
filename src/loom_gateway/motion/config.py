"""YAML configuration loading with explicit validation."""

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field, PositiveInt, field_validator, model_validator

from loom_gateway.motion.models import Contract


class WorkArea(Contract):
    x_min: float
    x_max: float
    y_min: float
    y_max: float

    @model_validator(mode="after")
    def ordered(self) -> "WorkArea":
        if self.x_min >= self.x_max or self.y_min >= self.y_max:
            raise ValueError("invalid work area")
        return self


class Feedrates(Contract):
    rapid_travel: float = Field(gt=0)
    swipe_min: float = Field(gt=0)
    swipe_max: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self) -> "Feedrates":
        if self.swipe_min > self.swipe_max:
            raise ValueError("swipe_min must not exceed swipe_max")
        return self


class Machine(Contract):
    name: str
    work_area_mm: WorkArea
    home_position_mm: tuple[float, float]
    feedrate_mm_per_min: Feedrates


class ZActuator(Contract):
    mode: Literal["solenoid_m3", "coolant_m8", "stepper_z"]
    down_command: str
    up_command: str
    engage_delay_ms: float = Field(ge=0)
    release_delay_ms: float = Field(ge=0)
    max_continuous_on_ms: float = Field(gt=0)
    min_cooldown_ms: float = Field(ge=0)

    @field_validator("down_command", "up_command")
    @classmethod
    def single_line(cls, command: str) -> str:
        if "\r" in command or "\n" in command:
            raise ValueError("actuator commands must be single lines")
        return command


class SerialConfig(Contract):
    port: str
    baudrate: int = Field(gt=0)
    timeout_sec: float = Field(gt=0)
    command_timeout_sec: float = Field(gt=0)
    startup_delay_sec: float = Field(default=2.0, ge=0)


class MachineConfig(Contract):
    machine: Machine
    z_actuator: ZActuator
    serial: SerialConfig


class CalibrationPoints(Contract):
    pixel: list[tuple[float, float]]
    physical_mm: list[tuple[float, float]]

    @model_validator(mode="after")
    def four_points(self) -> "CalibrationPoints":
        if len(self.pixel) != 4 or len(self.physical_mm) != 4:
            raise ValueError("exactly four calibration points required")
        return self


class PhoneConfig(Contract):
    screen_resolution: tuple[PositiveInt, PositiveInt]
    calibration_points: CalibrationPoints
    safe_margin_mm: float = Field(ge=0)


class PhonesConfig(Contract):
    phones: dict[str, PhoneConfig]


class TapProfile(Contract):
    jitter_sigma_mm: float = Field(ge=0)
    jitter_max_radius_mm: float = Field(gt=0)
    dwell_mean_ms: float = Field(gt=0)
    dwell_std_ms: float = Field(ge=0)
    dwell_min_ms: float = Field(gt=0)
    dwell_max_ms: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self) -> "TapProfile":
        if self.dwell_min_ms > self.dwell_max_ms:
            raise ValueError("dwell_min_ms must not exceed dwell_max_ms")
        return self


class SwipeProfile(Contract):
    endpoint_jitter_sigma_mm: float = Field(ge=0)
    endpoint_jitter_max_mm: float = Field(gt=0)
    curvature_mean: float
    curvature_std: float = Field(ge=0)
    curvature_max: float = Field(gt=0)
    default_duration_ms: float = Field(gt=0)
    start_dwell_range_ms: tuple[float, float]
    end_dwell_range_ms: tuple[float, float]
    segment_step_mm: float = Field(gt=0)
    min_segments: int = Field(gt=0)
    max_segments: int = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self) -> "SwipeProfile":
        if self.min_segments > self.max_segments:
            raise ValueError("min_segments must not exceed max_segments")
        return self

    @field_validator("start_dwell_range_ms", "end_dwell_range_ms")
    @classmethod
    def dwell_range(cls, bounds: tuple[float, float]) -> tuple[float, float]:
        low, high = bounds
        if not 0 <= low <= high:
            raise ValueError("dwell range must satisfy 0 <= low <= high")
        return bounds


class Profile(Contract):
    name: str
    tap: TapProfile
    swipe: SwipeProfile


class ProfileConfig(Contract):
    profile: Profile


def _read_yaml(path: str | Path) -> dict[str, Any]:
    with Path(path).open(encoding="utf-8") as stream:
        value: Any = yaml.safe_load(stream)
    if not isinstance(value, dict):
        raise TypeError(f"configuration must be a mapping: {path}")
    return value


def load_machine(path: str | Path) -> MachineConfig:
    return MachineConfig.model_validate(_read_yaml(path), strict=False)


def load_phones(path: str | Path) -> PhonesConfig:
    return PhonesConfig.model_validate(_read_yaml(path), strict=False)


def load_profile(path: str | Path) -> ProfileConfig:
    return ProfileConfig.model_validate(_read_yaml(path), strict=False)
