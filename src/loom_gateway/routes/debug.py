from typing import Any

from fastapi import APIRouter, Request

from ..errors import GatewayError
from ..schemas import FaultInjectionConfig
from . import RackDep, reply

router = APIRouter()


@router.post("/debug/faults")
async def faults(request: Request, rack: RackDep, body: FaultInjectionConfig) -> dict[str, Any]:
    driver = rack.driver.get_fault_driver()
    if driver is None:
        raise GatewayError("UNSUPPORTED_IN_DRIVER", "hardware fault injection unavailable")
    return reply(request, faults=await driver.configure_faults(body))
