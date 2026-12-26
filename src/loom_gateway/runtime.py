import asyncio
import logging
import time
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, TypeVar

import numpy as np
from pydantic import ValidationError

from .config import Rack
from .drivers.base import RackDriver
from .errors import GatewayError
from .event_bus import EventBus, new_trace, now_ms
from .motion.config import PhonesConfig, load_machine, load_profile
from .motion.models import MotionPlan, MotionState, MoveIntent
from .motion.pipeline import MotionController
from .motion.safety import SafetyViolationError
from .motion.transport.base import GrblExecutionError
from .schemas import Action, SlotConfig

T = TypeVar("T")


def phones(slots: list[SlotConfig]) -> PhonesConfig:
    return PhonesConfig.model_validate(
        {"phones": {s.slot_id: s.model_dump(exclude={"slot_id", "model_name"}) for s in slots}}
    )


class RackRuntime:
    def __init__(self, driver: RackDriver, config: Rack):
        self.driver = driver
        self.config = config
        self.id = driver.rack_id
        self.bus = EventBus(self.id)
        self.worker = ThreadPoolExecutor(1, thread_name_prefix=self.id)
        self.stop_worker = ThreadPoolExecutor(1, thread_name_prefix=self.id + "-estop")
        self.transport = driver.get_motion_transport()
        self.machine = load_machine(config.machine_config)
        self.positions = MotionState(xy_mm=self.machine.machine.home_position_mm)
        self.active: str | None = None
        self.alarm: str | None = None
        self.stopping = 0
        self.stop_sequence = 0
        self.poller: asyncio.Task[None] | None = None
        self.slots: dict[str, SlotConfig] = {}
        self.controller: MotionController
        self.tasks: set[asyncio.Task[Any]] = set()

    def controller_for(
        self, profile: str, seed: int | None, slots: list[SlotConfig]
    ) -> MotionController:
        try:
            parameters = load_profile(self.config.profiles_dir / f"{profile}.yaml")
            controller = MotionController(
                self.machine,
                phones(slots),
                parameters,
                self.transport,
                np.random.default_rng(seed),
                clock=self.controller.clock if hasattr(self, "controller") else time.monotonic,
            )
        except (OSError, ValueError, TypeError) as exc:
            raise GatewayError("INVALID_CONFIG", str(exc)) from exc
        controller.state = self.positions
        return controller

    def validated_end_state(self, plan: MotionPlan) -> MotionState:
        state = self.controller.state
        if state.last_z_up_monotonic is not None:
            elapsed = max(0.0, self.controller.clock() - state.last_z_up_monotonic)
            state = state.model_copy(update={"cooldown_elapsed_ms": elapsed * 1000})
        return self.controller.guard.validate(plan, state)

    async def work(self, fn: Callable[..., T], *args: Any) -> T:
        return await asyncio.get_running_loop().run_in_executor(self.worker, partial(fn, *args))

    async def startup(self) -> None:
        await self.driver.startup()
        slots = await self.driver.get_slot_registry().list_slots()
        self.slots = {s.slot_id: s for s in slots}
        self.controller = await self.work(
            self.controller_for, self.config.default_profile, None, slots
        )
        await self.work(self.controller.open)

        self.poller = asyncio.create_task(self.telemetry())

    async def telemetry(self) -> None:
        while True:
            await asyncio.sleep(self.config.telemetry.power_poll_interval_sec)
            try:
                slots = await self.driver.get_power_driver().get_status()
                self.bus.publish(
                    "power.telemetry",
                    new_trace(),
                    slots={key: value.model_dump() for key, value in slots.items()},
                )
            except (GatewayError, ValueError, OSError):
                logging.getLogger(__name__).exception("Power telemetry failed for %s", self.id)

    async def shutdown(self) -> None:
        try:
            if self.poller:
                self.poller.cancel()
                await asyncio.gather(self.poller, return_exceptions=True)
            if self.tasks:
                await asyncio.gather(*self.tasks, return_exceptions=True)
            if hasattr(self, "controller"):
                await self.work(self.controller.close)
        finally:
            await self.driver.shutdown()
            self.worker.shutdown()
            self.stop_worker.shutdown()

    def status(self) -> dict[str, Any]:
        return {
            "rack_id": self.id,
            "driver": self.driver.driver_kind,
            "state": "alarm" if self.alarm is not None else "busy" if self.active else "idle",
            "gantry_mm": self.positions.xy_mm,
            "z_is_down": self.positions.z_is_down,
            "active_trace_id": self.active,
            "last_alarm": self.alarm,
        }

    def reserve(self, trace: str, allow_alarm: bool = False) -> None:
        if self.alarm is not None and not allow_alarm:
            raise GatewayError("RACK_ALARMED", self.alarm)
        if self.active is not None or self.stopping:
            raise GatewayError("RACK_BUSY", "rack in use")
        self.active = trace

    async def protected(self, operation: Coroutine[Any, Any, T]) -> T:
        task = asyncio.create_task(operation)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return await asyncio.shield(task)

    async def estop(self, trace: str, reason: str, source: str = "manual") -> None:
        self.stop_sequence += 1
        self.alarm = reason
        self.stopping += 1
        try:
            await asyncio.get_running_loop().run_in_executor(
                self.stop_worker, self.transport.emergency_stop
            )
        finally:
            self.stopping -= 1
            # Start cooldown after the lift write, even if the port was disconnected.
            controller = getattr(self, "controller", None)
            self.positions = self.positions.model_copy(
                update={
                    "z_is_down": False,
                    "phone_id": None,
                    "cooldown_elapsed_ms": 0.0,
                    "last_z_up_monotonic": controller.clock() if controller else time.monotonic(),
                }
            )
            if controller is not None:
                controller.state = self.positions
        self.bus.publish(
            "hardware.alarm", trace, source=source, reason=reason, estop_triggered=True
        )

    async def reset(self, trace: str, home: bool) -> None:
        self.reserve(trace, True)
        previous = self.stop_sequence
        try:
            await self.work(self.controller.close)
            await self.work(self.controller.open)
            if self.stop_sequence != previous:
                raise GatewayError("RACK_ALARMED", "interrupted reset")
            if home:
                await self.work(
                    self.controller.execute,
                    [MoveIntent(target_mm=self.machine.machine.home_position_mm)],
                )
                if self.stop_sequence != previous:
                    self.controller.state = self.positions
                    raise GatewayError("RACK_ALARMED", "interrupted reset")
                self.positions = self.controller.state
            self.alarm = None
            self.bus.publish("rack.reset", trace, home_requested=home)
        except (GrblExecutionError, OSError) as exc:
            await self.estop(trace, str(exc), "transport")
            raise GatewayError("HARDWARE_EXECUTION_ERROR", str(exc)) from exc
        finally:
            self.active = None

    async def action(self, trace: str, action: Action) -> dict[str, Any]:
        self.reserve(trace)
        return await self.protected(self._action(trace, action))

    async def _action(self, trace: str, action: Action) -> dict[str, Any]:
        accepted = now_ms()
        started = time.monotonic()
        opt = action.options
        intent = action.intent
        self.bus.publish("action.accepted", trace, intent=intent.model_dump(), dry_run=opt.dry_run)
        try:
            if intent.type != "move" and intent.phone_id not in self.slots:
                raise GatewayError("SLOT_NOT_FOUND", intent.phone_id)
            controller = await self.work(
                self.controller_for,
                opt.profile or self.config.default_profile,
                opt.seed,
                list(self.slots.values()),
            )
            program = await self.work(controller.compile, [intent])
            plan = program.source_plan
            planned = time.monotonic()
            self.bus.publish(
                "action.planned",
                trace,
                estimated_ms=plan.estimated_total_ms,
                segment_count=len(plan.segments),
                gcode_line_count=len(program.lines),
            )
            count = 0
            if self.alarm is not None:
                raise GrblExecutionError("interrupted by emergency stop")
            if not opt.dry_run:
                self.controller = controller
                next_state = await self.work(self.validated_end_state, plan)
                if self.alarm is not None:
                    raise GrblExecutionError("interrupted by emergency stop")
                report = await self.work(self.transport.execute_program, program)
                if self.alarm is not None:
                    raise GrblExecutionError("interrupted by emergency stop")
                if any(s.kind == "z_up" for s in plan.segments):
                    next_state.last_z_up_monotonic = controller.clock()
                self.positions = controller.state = next_state
                count = report.lines_sent
            executed = (time.monotonic() - planned) * 1000 if not opt.dry_run else 0
            final = {"final_gantry_mm": self.positions.xy_mm, "z_is_down": self.positions.z_is_down}
            self.bus.publish("action.completed", trace, executed_ms=executed, **final)
            return {
                "trace_id": trace,
                "rack_id": self.id,
                "status": "completed",
                "dry_run": opt.dry_run,
                "timing": {
                    "accepted_at_ms": accepted,
                    "finished_at_ms": now_ms(),
                    "planned_ms": (planned - started) * 1000,
                    "executed_ms": executed,
                },
                "execution": dict(
                    gcode_lines_sent=count, estimated_plan_ms=plan.estimated_total_ms, **final
                ),
                "plan_snapshot": plan.model_dump() if opt.include_plan else None,
                "gcode_lines": program.lines if opt.include_plan else None,
            }
        except (GrblExecutionError, OSError) as exc:
            if self.alarm is None:
                await self.estop(trace, str(exc), "transport")
            raise GatewayError("HARDWARE_EXECUTION_ERROR", str(exc)) from exc
        except (ValueError, GatewayError) as exc:
            error = (
                exc
                if isinstance(exc, GatewayError)
                else GatewayError(
                    "SAFETY_VIOLATION"
                    if isinstance(exc, SafetyViolationError)
                    else "INVALID_INTENT",
                    str(exc),
                )
            )
            self.bus.publish("action.rejected", trace, code=error.code, reason=str(error))
            raise error
        finally:
            self.active = None

    async def change_slot(self, trace: str, key: str, change: str, data: dict[str, Any]) -> None:
        self.reserve(trace)
        try:
            previous = self.slots.get(key)
            if change == "created" and previous:
                raise GatewayError("INVALID_CONFIG", "duplicate slot")
            if change != "created" and previous is None:
                raise GatewayError("SLOT_NOT_FOUND", key)
            slots = self.slots.copy()
            if change == "deleted":
                del slots[key]
            else:
                fields = previous.model_dump() if previous else {}
                slots[key] = SlotConfig.model_validate(
                    fields | data | {"slot_id": key}, strict=False
                )
            controller = await self.work(
                self.controller_for, self.config.default_profile, None, list(slots.values())
            )
            registry = self.driver.get_slot_registry()
            if change == "deleted":
                await registry.remove_slot(key)
            else:
                requested = slots[key]
                slots[key] = await registry.upsert_slot(requested)
                if slots[key] != requested:
                    # A registry can normalize calibration as well as device metadata.
                    controller = await self.work(
                        self.controller_for, self.config.default_profile, None, list(slots.values())
                    )
            self.slots = slots
            controller.state = self.positions
            self.controller = controller
            self.bus.publish("slot.updated", trace, slot_id=key, change_type=change)
        except ValidationError as exc:
            raise GatewayError("INVALID_CONFIG", str(exc)) from exc
        finally:
            self.active = None


class RackManager(dict[str, RackRuntime]):
    def rack(self, key: str) -> RackRuntime:
        if key not in self:
            raise GatewayError("RACK_NOT_FOUND", key)
        return self[key]
