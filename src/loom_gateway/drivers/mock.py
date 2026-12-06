import random
import time
from typing import Literal

from loom_motion.config import load_phones
from loom_motion.models import ExecutionReport, GCodeProgram
from loom_motion.transport.base import GrblExecutionError, Transport
from loom_motion.transport.mock import MockSerialTransport

from ..config import Rack
from ..errors import GatewayError
from ..schemas import CameraDescriptor, FaultInjectionConfig, SlotConfig, SlotPowerState
from .base import CameraProvider, FaultDriver, PowerDriver, SlotRegistryDriver


class FaultTransport(MockSerialTransport):
    def __init__(self) -> None:
        super().__init__()
        self.faults = FaultInjectionConfig()

    def send_line(self, line: str) -> str:
        if self.stopped:
            raise GrblExecutionError("emergency stop")
        if self.faults.grbl_timeout_next:
            self.faults.grbl_timeout_next = False
            raise GrblExecutionError("simulated timeout")
        remaining = self.faults.grbl_alarm_after_lines
        if remaining is not None:
            if remaining == 0:
                self.faults.grbl_alarm_after_lines = None
                raise GrblExecutionError("simulated ALARM")
            self.faults.grbl_alarm_after_lines = remaining - 1
        return super().send_line(line)

    def execute_program(self, program: GCodeProgram) -> ExecutionReport:
        start = len(self.trajectory)
        report = super().execute_program(program)
        if self.faults.touch_drop_rate and random.random() < self.faults.touch_drop_rate:
            self.trajectory[start:] = [
                segment
                for segment in self.trajectory[start:]
                if segment.kind not in ("z_down", "z_up", "linear")
            ]
        return report

    def connect(self) -> None:
        super().connect()
        self.stopped = False


class MemoryDriver:
    driver_kind: Literal["mock", "virtual", "hardware"]
    transport: Transport

    def __init__(self, rack_id: str, config: Rack):
        self.rack_id = rack_id
        self.config = config
        self.slots: dict[str, SlotConfig] = {}
        self.power: dict[str, SlotPowerState] = {}

    async def startup(self) -> None:
        for key, phone in load_phones(self.config.phones_config).phones.items():
            await MemoryDriver.upsert_slot(self, SlotConfig(slot_id=key, **phone.model_dump()))

    async def shutdown(self) -> None:
        pass

    def get_motion_transport(self) -> Transport:
        return self.transport

    def get_camera_provider(self) -> CameraProvider:
        return self

    def get_power_driver(self) -> PowerDriver:
        return self

    def get_slot_registry(self) -> SlotRegistryDriver:
        return self

    async def list_slots(self) -> list[SlotConfig]:
        return list(self.slots.values())

    async def upsert_slot(self, slot: SlotConfig) -> SlotConfig:
        self.slots[slot.slot_id] = slot
        self.power.setdefault(slot.slot_id, SlotPowerState())
        return slot

    async def remove_slot(self, slot_id: str) -> bool:
        self.power.pop(slot_id, None)
        return self.slots.pop(slot_id, None) is not None

    async def list_cameras(self) -> list[CameraDescriptor]:
        if self.config.hardware:
            return self.config.hardware.cameras
        return [
            CameraDescriptor(
                cam_id="sentry",
                role="overhead_sentry",
                resolution=(640, 480),
                snapshot_url="http://localhost/sentry.jpg",
                mjpeg_url="http://localhost/sentry.mjpg",
            )
        ]

    async def get_status(self) -> dict[str, SlotPowerState]:
        return self.power.copy()

    async def set_charging(self, slot_id: str, enabled: bool) -> SlotPowerState:
        if slot_id not in self.power:
            raise GatewayError("SLOT_NOT_FOUND", slot_id)
        self.power[slot_id] = self.power[slot_id].model_copy(update={"charging": enabled})
        return self.power[slot_id]


class MockRackDriver(MemoryDriver):
    transport: FaultTransport
    driver_kind: Literal["mock", "virtual", "hardware"] = "mock"

    def __init__(self, rack_id: str, config: Rack):
        super().__init__(rack_id, config)
        self.transport = FaultTransport()
        self.last_sample = time.monotonic()

    async def get_status(self) -> dict[str, SlotPowerState]:
        now = time.monotonic()
        elapsed = now - self.last_sample
        self.last_sample = now
        for state in self.power.values():
            pct = state.battery_pct if state.battery_pct is not None else 70.0
            state.battery_pct = min(
                100.0, max(0.0, pct + elapsed * (0.01 if state.charging else -0.005))
            )
            state.temp_c = 32.0 if state.charging else 26.0
            state.fan_rpm = 1200 if state.charging else 800
        return self.power.copy()

    async def configure_faults(self, config: FaultInjectionConfig) -> FaultInjectionConfig:
        self.transport.faults = config.model_copy()
        return config

    def get_fault_driver(self) -> FaultDriver:
        return self
