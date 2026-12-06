from typing import Any

from fastapi import APIRouter, Request

from ..schemas import Action
from . import RackDep

router = APIRouter()


@router.post("/actions")
async def action(request: Request, rack: RackDep, body: Action) -> dict[str, Any]:
    return await rack.action(request.state.trace, body)
