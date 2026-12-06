import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException

from .config import Rack, load_config
from .drivers.base import RackDriver
from .drivers.hardware import HardwareRackDriver
from .drivers.mock import MockRackDriver
from .drivers.virtual import VirtualRackDriver
from .errors import GatewayError
from .event_bus import new_trace
from .routes import actions, cameras, debug, power, racks, reply, slots, ws
from .runtime import RackManager, RackRuntime


def build_driver(key: str, cfg: Rack) -> RackDriver:
    if cfg.driver == "hardware":
        return HardwareRackDriver(key, cfg)
    if cfg.driver == "virtual":
        return VirtualRackDriver(key, cfg)
    return MockRackDriver(key, cfg)


def create_app(
    config: str | Path = "config/gateway.yaml",
    driver_factory: Callable[[str, Rack], RackDriver] = build_driver,
) -> FastAPI:
    settings = load_config(config)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        manager = RackManager()
        app.state.racks = manager
        try:
            for key, cfg in settings.racks.items():
                manager[key] = RackRuntime(driver_factory(key, cfg), cfg)
                await manager[key].startup()
            yield
        finally:
            for rack in reversed(manager.values()):
                await rack.shutdown()

    app = FastAPI(lifespan=lifespan)

    @app.middleware("http")
    async def trace(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request.state.trace = request.headers.get("X-Loom-Trace-Id") or new_trace()
        try:
            response = await call_next(request)
        except Exception:
            logging.getLogger(__name__).exception("Request failed, trace %s", request.state.trace)
            response = JSONResponse(
                {
                    "error": {
                        "code": "INTERNAL_ERROR",
                        "message": "Internal server error",
                        "trace_id": request.state.trace,
                        "details": {},
                    }
                },
                status_code=500,
            )
        response.headers["X-Loom-Trace-Id"] = request.state.trace
        return response

    @app.exception_handler(GatewayError)
    async def error(request: Request, exc: GatewayError) -> JSONResponse:
        return JSONResponse(exc.body(request.state.trace), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        code = "INVALID_CONFIG" if "/slots" in request.url.path else "INVALID_INTENT"
        if request.url.path.endswith("/actions"):
            runtime = request.app.state.racks.get(request.path_params.get("rack_id"))
            if runtime is not None:
                runtime.bus.publish(
                    "action.rejected", request.state.trace, code=code, reason=str(exc)
                )
        return await error(request, GatewayError(code, str(exc)))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        body = GatewayError("INVALID_INTENT", str(exc.detail)).body(request.state.trace)
        return JSONResponse(body, status_code=exc.status_code)

    @app.get("/health")
    async def health(request: Request) -> dict[str, Any]:
        return reply(request, status="ok", version="0.1.0")

    @app.get("/api/v1/racks")
    async def listing(request: Request) -> dict[str, Any]:
        manager: RackManager = app.state.racks
        return reply(request, racks=[rack.status() for rack in manager.values()])

    for module in (actions, racks, slots, power, cameras, debug):
        app.include_router(module.router, prefix="/api/v1/racks/{rack_id}")
    app.include_router(ws.router)
    return app
