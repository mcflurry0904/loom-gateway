"""Transport contract and execution errors."""

from typing import Protocol

from loom_gateway.motion.models import ExecutionReport, GCodeProgram


class GrblExecutionError(RuntimeError):
    """GRBL rejected a line or failed to respond."""


class Transport(Protocol):
    def connect(self) -> None: ...
    def disconnect(self) -> None: ...
    def send_line(self, line: str) -> str: ...
    def execute_program(self, program: GCodeProgram) -> ExecutionReport: ...
    def emergency_stop(self) -> None: ...
