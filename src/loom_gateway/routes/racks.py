from typing import Any

from fastapi import APIRouter, Request

from ..schemas import Model
from . import RackDep, reply

router = APIRouter()


class Stop(Model):
    reason: str = "manual_operator_stop"


class Reset(Model):
    home: bool = False


@router.get("/status")
async def status(request: Request, rack: RackDep) -> dict[str, Any]:
    return reply(request, **rack.status())


@router.post("/estop")
async def estop(request: Request, rack: RackDep, body: Stop | None = None) -> dict[str, Any]:
    await rack.protected(rack.estop(request.state.trace, (body or Stop()).reason))
    return reply(request, **rack.status())


@router.post("/reset")
async def reset(request: Request, rack: RackDep, body: Reset | None = None) -> dict[str, Any]:
    await rack.protected(rack.reset(request.state.trace, (body or Reset()).home))
    return reply(request, **rack.status())
