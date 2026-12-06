from typing import Any

from fastapi import APIRouter, Request

from ..schemas import Model
from . import RackDep, reply

router = APIRouter()


class Charging(Model):
    charging: bool


@router.get("/power")
async def power(request: Request, rack: RackDep) -> dict[str, Any]:
    return reply(request, slots=await rack.driver.get_power_driver().get_status())


@router.patch("/power/{slot_id}")
async def charge(request: Request, rack: RackDep, slot_id: str, body: Charging) -> dict[str, Any]:
    driver = rack.driver.get_power_driver()
    state = await driver.set_charging(slot_id, body.charging)
    slots = await driver.get_status()
    rack.bus.publish(
        "power.telemetry",
        request.state.trace,
        slots={key: value.model_dump() for key, value in slots.items()},
    )
    return reply(request, slot_id=slot_id, **state.model_dump())
