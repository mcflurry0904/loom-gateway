"""Compile validated motion plans to GRBL G-code."""

from loom_gateway.motion.config import MachineConfig
from loom_gateway.motion.models import GCodeProgram, MotionPlan, MotionState
from loom_gateway.motion.safety import SafetyGuard


class GCodeCompiler:
    def __init__(self, machine: MachineConfig, guard: SafetyGuard):
        self.machine = machine
        self.guard = guard

    def compile(self, plan: MotionPlan, state: MotionState | None = None) -> GCodeProgram:
        self.guard.validate(plan, state)
        z = self.machine.z_actuator
        lines = ["G21", "G90"]
        for segment in plan.segments:
            if segment.kind in ("rapid", "linear"):
                assert segment.target_xy_mm is not None
                x, y = segment.target_xy_mm
                if segment.kind == "rapid":
                    lines.append(f"G0 X{x:.3f} Y{y:.3f}")
                else:
                    assert segment.feedrate_mm_min is not None
                    lines.append(f"G1 X{x:.3f} Y{y:.3f} F{segment.feedrate_mm_min:.1f}")
            elif segment.kind == "z_down":
                lines.extend((z.down_command, f"G4 P{z.engage_delay_ms / 1000:.3f}"))
            elif segment.kind == "z_up":
                lines.extend((z.up_command, f"G4 P{z.release_delay_ms / 1000:.3f}"))
            else:
                lines.append(f"G4 P{segment.duration_ms / 1000:.3f}")
        return GCodeProgram(lines=lines, source_plan=plan)
