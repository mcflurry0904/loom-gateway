"""Intent to validated G-code orchestration."""

import time
from collections.abc import Callable
from typing import Self

import numpy as np

from loom_gateway.motion.calibration import CoordinateMapper
from loom_gateway.motion.compiler import GCodeCompiler
from loom_gateway.motion.config import MachineConfig, PhonesConfig, ProfileConfig
from loom_gateway.motion.kinematics import KinematicsEngine
from loom_gateway.motion.models import (
    ActionIntent,
    GCodeProgram,
    MotionPlan,
    MotionSegment,
    MotionState,
    SwipeIntent,
    TapIntent,
)
from loom_gateway.motion.safety import SafetyGuard
from loom_gateway.motion.transport.base import Transport
from loom_gateway.motion.transport.grbl import GrblSerialTransport


class MotionController:
    def __init__(
        self,
        machine: MachineConfig,
        phones: PhonesConfig,
        profile: ProfileConfig,
        transport: Transport,
        rng: np.random.Generator,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.mapper = CoordinateMapper(phones)
        self.machine = machine
        self.transport = transport
        if isinstance(transport, GrblSerialTransport):
            transport.up_command = machine.z_actuator.up_command
        self.clock = clock
        self.state = MotionState()
        self._opened = False
        self.guard = SafetyGuard(machine, self.mapper)
        self.engine = KinematicsEngine(
            self.mapper, profile.profile, machine.machine.feedrate_mm_per_min, rng
        )
        self.compiler = GCodeCompiler(machine, self.guard)

    def open(self) -> None:
        if not self._connected():
            self.transport.connect()
        self._opened = True

    def close(self) -> None:
        if self._connected():
            self.transport.disconnect()
        self._opened = False

    def __enter__(self) -> Self:
        self.open()
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self.close()

    def _connected(self) -> bool:
        return bool(
            getattr(
                self.transport, "is_connected", getattr(self.transport, "connected", self._opened)
            )
        )

    def _current_state(self) -> MotionState:
        if self.state.last_z_up_monotonic is None:
            return self.state
        elapsed = max(0.0, (self.clock() - self.state.last_z_up_monotonic) * 1000)
        return self.state.model_copy(update={"cooldown_elapsed_ms": elapsed})

    def _prepared_plan(self, intents: list[ActionIntent], state: MotionState) -> MotionPlan:
        plan = self.plan(intents)
        remaining = self.machine.z_actuator.min_cooldown_ms - state.cooldown_elapsed_ms
        if remaining > 0 and any(s.kind == "z_down" for s in plan.segments):
            dwell = MotionSegment(kind="dwell", duration_ms=remaining)
            plan = MotionPlan(
                segments=[dwell, *plan.segments],
                estimated_total_ms=plan.estimated_total_ms + remaining,
            )
        return plan

    def plan(self, intents: list[ActionIntent]) -> MotionPlan:
        segments: list[MotionSegment] = []
        for index, intent in enumerate(intents):
            if index:
                segments.append(
                    MotionSegment(kind="dwell", duration_ms=self.machine.z_actuator.min_cooldown_ms)
                )
            if isinstance(intent, TapIntent):
                segments.extend(self.engine.tap(intent).segments)
            elif isinstance(intent, SwipeIntent):
                segments.extend(self.engine.swipe(intent).segments)
            else:
                segments.append(
                    MotionSegment(kind="rapid", target_xy_mm=intent.target_mm, duration_ms=0)
                )
        return MotionPlan(
            segments=segments, estimated_total_ms=sum(s.duration_ms for s in segments)
        )

    def compile(self, intents: list[ActionIntent]) -> GCodeProgram:
        state = self._current_state()
        return self.compiler.compile(self._prepared_plan(intents, state), state)

    def execute(self, intents: list[ActionIntent]) -> GCodeProgram:
        state = self._current_state()
        program = self.compiler.compile(self._prepared_plan(intents, state), state)
        next_state = self.guard.validate(program.source_plan, state)
        was_connected = self._connected()
        if not was_connected:
            self.transport.connect()
        try:
            self.transport.execute_program(program)
        finally:
            if not was_connected:
                self.transport.disconnect()
        timestamp = (
            self.clock()
            if any(s.kind == "z_up" for s in program.source_plan.segments)
            else state.last_z_up_monotonic
        )
        self.state = next_state.model_copy(update={"last_z_up_monotonic": timestamp})
        return program
