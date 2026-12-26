from contextlib import AbstractAsyncContextManager, nullcontext
from typing import Any, Literal, TypeVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from ..config import Rack
from ..errors import GatewayError
from ..motion.config import load_machine
from ..motion.transport.grbl import GrblSerialTransport
from ..schemas import CameraDescriptor, FaultInjectionConfig, SlotConfig, SlotPowerState
from .base import FaultDriver
from .mock import MemoryDriver

ResponseModel = TypeVar("ResponseModel", bound=BaseModel)

# Expire idle connections before the daemon's 5s keep-alive timeout.
HTTP_LIMITS = httpx.Limits(keepalive_expiry=2.5, max_keepalive_connections=10, max_connections=20)


def parse_response(model: type[ResponseModel], data: object) -> ResponseModel:
    if isinstance(data, dict):
        # Ignore simulator-only pose, adapter and telemetry metadata.
        data = {key: value for key, value in data.items() if key in model.model_fields}
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise GatewayError("HARDWARE_EXECUTION_ERROR", f"Invalid {model.__name__}: {exc}") from exc


class VirtualRackDriver(MemoryDriver):
    driver_kind: Literal["mock", "virtual", "hardware"] = "virtual"

    def __init__(
        self, rack_id: str, config: Rack, http_transport: httpx.AsyncBaseTransport | None = None
    ):
        super().__init__(rack_id, config)
        assert config.virtual is not None
        settings = config.virtual
        self._has_custom_transport = http_transport is not None
        self.client = httpx.AsyncClient(
            base_url=settings.daemon_base_url,
            timeout=settings.request_timeout_sec,
            limits=HTTP_LIMITS,
            transport=http_transport,
        )
        machine = load_machine(config.machine_config)
        self.transport = GrblSerialTransport(
            machine.serial.model_copy(update={"port": settings.grbl_socket_url}),
            up_command=machine.z_actuator.up_command,
        )

    async def startup(self) -> None:
        pass

    async def shutdown(self) -> None:
        await self.client.aclose()

    def _retry_client(self) -> AbstractAsyncContextManager[httpx.AsyncClient]:
        if self._has_custom_transport:
            # The original client owns the injected transport and its lifetime.
            return nullcontext(self.client)
        # A separate pool guarantees a fresh socket without interrupting concurrent requests.
        return httpx.AsyncClient(
            base_url=self.client.base_url, timeout=self.client.timeout, limits=HTTP_LIMITS
        )

    async def request(self, method: str, path: str, data: dict[str, Any] | None = None) -> Any:
        url = "/api/" + path
        try:
            try:
                response = await self.client.request(method, url, json=data)
            except (httpx.RemoteProtocolError, httpx.ReadError):
                if method.upper() != "GET":
                    raise
                async with self._retry_client() as client:
                    response = await client.request(method, url, json=data)
            response.raise_for_status()
            return response.json() if response.content else None
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404 and path.startswith(("slots/", "power/")):
                raise GatewayError("SLOT_NOT_FOUND", path) from exc
            raise GatewayError("HARDWARE_EXECUTION_ERROR", str(exc)) from exc
        except (httpx.RequestError, ValueError) as exc:
            raise GatewayError("HARDWARE_EXECUTION_ERROR", str(exc)) from exc

    async def _list(self, path: str, model: type[ResponseModel]) -> list[ResponseModel]:
        data = await self.request("GET", path)
        rows = data.get(path) if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise GatewayError("HARDWARE_EXECUTION_ERROR", f"Expected a list from /api/{path}")
        return [parse_response(model, row) for row in rows]

    async def list_slots(self) -> list[SlotConfig]:
        return await self._list("slots", SlotConfig)

    async def upsert_slot(self, slot: SlotConfig) -> SlotConfig:
        data = await self.request(
            "PUT",
            "slots/" + quote(slot.slot_id, safe=""),
            slot.model_dump(mode="json", exclude={"slot_id"}, exclude_none=True),
        )
        return parse_response(SlotConfig, data)

    async def remove_slot(self, slot_id: str) -> bool:
        await self.request("DELETE", "slots/" + quote(slot_id, safe=""))
        return True

    async def list_cameras(self) -> list[CameraDescriptor]:
        return await self._list("cameras", CameraDescriptor)

    async def get_status(self) -> dict[str, SlotPowerState]:
        data = await self.request("GET", "power")
        rows = data.get("slots", data) if isinstance(data, dict) else None
        if not isinstance(rows, dict):
            raise GatewayError("HARDWARE_EXECUTION_ERROR", "Expected a slot map from /api/power")
        states = {}
        for key, row in rows.items():
            if not isinstance(row, dict):
                raise GatewayError("HARDWARE_EXECUTION_ERROR", f"Invalid power state for {key}")
            if "slots" in data:
                # A slot-specific reading takes precedence over the rack fan.
                row = {"fan_rpm": data.get("fan_rpm"), **row}
            states[key] = parse_response(SlotPowerState, row)
        return states

    async def set_charging(self, slot_id: str, enabled: bool) -> SlotPowerState:
        data = await self.request(
            "PATCH", "power/" + quote(slot_id, safe=""), {"charging": enabled}
        )
        if data is None:
            states = await self.get_status()
            if slot_id not in states:
                raise GatewayError("HARDWARE_EXECUTION_ERROR", f"Missing power state for {slot_id}")
            return states[slot_id]
        return parse_response(SlotPowerState, data)

    async def configure_faults(self, config: FaultInjectionConfig) -> FaultInjectionConfig:
        data = await self.request("POST", "faults", config.model_dump())
        return config if data is None else parse_response(FaultInjectionConfig, data)

    def get_fault_driver(self) -> FaultDriver:
        return self
