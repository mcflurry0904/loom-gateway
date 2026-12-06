from typing import Any

from fastapi import APIRouter, Request

from . import RackDep, reply

router = APIRouter()


@router.get("/cameras")
async def cameras(request: Request, rack: RackDep) -> dict[str, Any]:
    return reply(request, cameras=await rack.driver.get_camera_provider().list_cameras())
