from typing import Any, Literal
from urllib.parse import quote

import httpx
from loom_motion.config import load_machine
from pydantic import TypeAdapter

from ..config import Rack
from ..errors import GatewayError
from ..schemas import CameraDescriptor, FaultInjectionConfig, SlotConfig, SlotPowerState
from .base import FaultDriver
from .hardware import RackSerialTransport
from .mock import MemoryDriver


def _gateway_fields(
    data: dict[str, Any], model: type[SlotConfig] | type[SlotPowerState]
) -> dict[str, Any]:
    # The daemon also returns simulator-only pose, adapter and telemetry metadata.
    return {key: value for key, value in data.items() if key in model.model_fields}


class VirtualRackDriver(MemoryDriver):
    driver_kind: Literal["mock", "virtual", "hardware"] = "virtual"

    def __init__(
        self, rack_id: str, config: Rack, http_transport: httpx.AsyncBaseTransport | None = None
    ):
        super().__init__(rack_id, config)
        assert config.virtual is not None
        settings = config.virtual
        self.client = httpx.AsyncClient(
            base_url=settings.daemon_base_url,
            timeout=settings.request_timeout_sec,
            transport=http_transport,
        )
        machine = load_machine(config.machine_config)
        self.transport = RackSerialTransport(
            machine.serial.model_copy(update={"port": settings.grbl_socket_url}),
            up_command=machine.z_actuator.up_command,
        )
        self.ids: set[str] = set()

    async def startup(self) -> None:
        pass

    async def shutdown(self) -> None:
        await self.client.aclose()

    async def request(self, method: str, path: str, data: dict[str, Any] | None = None) -> Any:
        try:
            response = await self.client.request(method, "/api/" + path, json=data)
            response.raise_for_status()
            return response.json() if response.content else None
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise GatewayError("SLOT_NOT_FOUND", path) from exc
            raise GatewayError("HARDWARE_EXECUTION_ERROR", str(exc)) from exc
        except (httpx.RequestError, ValueError) as exc:
            raise GatewayError("HARDWARE_EXECUTION_ERROR", str(exc)) from exc

    async def list_slots(self) -> list[SlotConfig]:
        data = await self.request("GET", "slots")
        records = data.get("slots", data) if isinstance(data, dict) else data
        slots = [
            SlotConfig.model_validate(_gateway_fields(row, SlotConfig), strict=False)
            for row in records
        ]
        self.ids = {s.slot_id for s in slots}
        return slots

    async def upsert_slot(self, slot: SlotConfig) -> SlotConfig:
        exists = slot.slot_id in self.ids
        await self.request(
            "PATCH" if exists else "POST",
            "slots/" + quote(slot.slot_id, safe="") if exists else "slots",
            slot.model_dump(mode="json"),
        )
        self.ids.add(slot.slot_id)
        return slot

    async def remove_slot(self, slot_id: str) -> bool:
        await self.request("DELETE", "slots/" + quote(slot_id, safe=""))
        self.ids.discard(slot_id)
        return True

    async def list_cameras(self) -> list[CameraDescriptor]:
        data = await self.request("GET", "cameras")
        return TypeAdapter(list[CameraDescriptor]).validate_python(
            data.get("cameras", data) if isinstance(data, dict) else data
        )

    async def get_status(self) -> dict[str, SlotPowerState]:
        data = await self.request("GET", "power")
        states = {}
        for key, row in data.get("slots", data).items():
            fields = _gateway_fields(row, SlotPowerState)
            if "slots" in data:
                fields.setdefault("fan_rpm", data.get("fan_rpm"))
            states[key] = SlotPowerState.model_validate(fields)
        return states

    async def set_charging(self, slot_id: str, enabled: bool) -> SlotPowerState:
        data = await self.request(
            "PATCH", "power/" + quote(slot_id, safe=""), {"charging": enabled}
        )
        if data is None:
            return (await self.get_status())[slot_id]
        return SlotPowerState.model_validate(_gateway_fields(data, SlotPowerState))

    async def configure_faults(self, config: FaultInjectionConfig) -> FaultInjectionConfig:
        await self.request("POST", "faults", config.model_dump())
        return config

    def get_fault_driver(self) -> FaultDriver:
        return self
