from typing import Annotated, Any

from fastapi import Depends, Request

from ..runtime import RackManager, RackRuntime


def rack_for(request: Request, rack_id: str) -> RackRuntime:
    manager: RackManager = request.app.state.racks
    return manager.rack(rack_id)


RackDep = Annotated[RackRuntime, Depends(rack_for)]


def reply(request: Request, **fields: Any) -> dict[str, Any]:
    return {"trace_id": request.state.trace, **fields}
