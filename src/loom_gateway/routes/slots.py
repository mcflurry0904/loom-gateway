from typing import Any

import yaml
from fastapi import APIRouter, Request
from fastapi.responses import Response

from ..runtime import phones
from ..schemas import SlotConfig
from . import RackDep, reply

router = APIRouter()


@router.get("/slots")
async def slots(request: Request, rack: RackDep) -> dict[str, Any]:
    return reply(request, slots=list(rack.slots.values()))


@router.get("/slots/export-phones-yaml")
async def export(request: Request, rack: RackDep) -> Response:
    data = phones(list(rack.slots.values())).model_dump(mode="json")
    return Response(
        f"# trace_id: {request.state.trace}\n" + yaml.safe_dump(data), media_type="text/yaml"
    )


@router.post("/slots")
async def create(request: Request, rack: RackDep, body: SlotConfig) -> dict[str, Any]:
    await rack.protected(
        rack.change_slot(request.state.trace, body.slot_id, "created", body.model_dump())
    )
    return reply(request, slot=rack.slots[body.slot_id])


@router.patch("/slots/{slot_id}")
async def patch(
    request: Request, rack: RackDep, slot_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    await rack.protected(rack.change_slot(request.state.trace, slot_id, "updated", body))
    return reply(request, slot=rack.slots[slot_id])


@router.delete("/slots/{slot_id}")
async def delete(request: Request, rack: RackDep, slot_id: str) -> dict[str, Any]:
    await rack.protected(rack.change_slot(request.state.trace, slot_id, "deleted", {}))
    return reply(request, slot_id=slot_id)
