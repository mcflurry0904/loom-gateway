"""In-memory G-code transport."""

from loom_gateway.motion.models import ExecutionReport, GCodeProgram, MotionSegment
from loom_gateway.motion.transport.base import GrblExecutionError


class MockSerialTransport:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.trajectory: list[MotionSegment] = []
        self.connected = False
        self.stopped = False

    @property
    def is_connected(self) -> bool:
        return self.connected

    def connect(self) -> None:
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False

    def send_line(self, line: str) -> str:
        if not self.connected or self.stopped:
            raise GrblExecutionError("transport unavailable")
        self.lines.append(line)
        return "ok"

    def execute_program(self, program: GCodeProgram) -> ExecutionReport:
        responses = [self.send_line(line) for line in program.lines]
        self.trajectory.extend(program.source_plan.segments)
        return ExecutionReport(lines_sent=len(responses), responses=responses)

    def emergency_stop(self) -> None:
        self.stopped = True
