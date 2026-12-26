import asyncio
import os
import re
import tempfile
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from typing import Literal

import yaml

from ..config import Rack
from ..errors import GatewayError
from ..motion.config import load_machine
from ..motion.transport.grbl import GrblSerialTransport
from ..schemas import CameraDescriptor, SlotConfig, SlotPowerState
from .mock import MemoryDriver


def persist(path: Path, slots: dict[str, SlotConfig]) -> None:
    phones = {
        key: slot.model_dump(mode="json", exclude={"slot_id", "model_name"})
        for key, slot in slots.items()
    }
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        with tmp.open("w", encoding="utf8") as out:
            yaml.safe_dump({"phones": phones}, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


async def run_command(*args: str) -> None:
    process = await asyncio.create_subprocess_exec(*args, stderr=asyncio.subprocess.PIPE)
    try:
        _, error = await asyncio.wait_for(process.communicate(), timeout=10)
    except TimeoutError as exc:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()
        raise OSError(f"{args[0]} timed out after 10 seconds") from exc
    if process.returncode:
        raise OSError(error.decode(errors="replace"))


class HardwareRackDriver(MemoryDriver):
    driver_kind: Literal["mock", "virtual", "hardware"] = "hardware"

    def __init__(
        self, rack_id: str, config: Rack, runner: Callable[..., Awaitable[None]] = run_command
    ):
        super().__init__(rack_id, config)

        assert config.hardware is not None
        self.settings = config.hardware
        machine = load_machine(config.machine_config)
        self.transport = GrblSerialTransport(
            machine.serial.model_copy(update={"port": self.settings.serial_port}),
            up_command=machine.z_actuator.up_command,
        )
        self.runner = runner

    async def list_cameras(self) -> list[CameraDescriptor]:
        return self.settings.cameras

    def get_fault_driver(self) -> None:
        return None

    async def save(self, slots: dict[str, SlotConfig]) -> None:
        try:
            await asyncio.to_thread(persist, self.config.phones_config, slots)
        except OSError as exc:
            raise GatewayError("INVALID_CONFIG", str(exc)) from exc

    async def upsert_slot(self, slot: SlotConfig) -> SlotConfig:
        await self.save(self.slots | {slot.slot_id: slot})
        return await super().upsert_slot(slot)

    async def remove_slot(self, slot_id: str) -> bool:
        await self.save({key: slot for key, slot in self.slots.items() if key != slot_id})
        return await super().remove_slot(slot_id)

    async def set_charging(self, slot_id: str, enabled: bool) -> SlotPowerState:
        if slot_id not in self.slots:
            raise GatewayError("SLOT_NOT_FOUND", slot_id)
        if self.settings.power.backend == "uhubctl":
            port = re.search(r"(\d+)$", slot_id)
            if port is None or not self.settings.power.hub_location:
                raise GatewayError(
                    "INVALID_CONFIG", "uhubctl requires a hub location and numeric slot suffix"
                )
            try:
                await self.runner(
                    "uhubctl",
                    "-l",
                    self.settings.power.hub_location,
                    "-p",
                    str(int(port[1])),
                    "-a",
                    "on" if enabled else "off",
                )
            except OSError as exc:
                raise GatewayError("HARDWARE_EXECUTION_ERROR", str(exc)) from exc
        return await super().set_charging(slot_id, enabled)
