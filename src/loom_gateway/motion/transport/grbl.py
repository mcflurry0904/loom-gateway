"""Simple send-response GRBL serial transport."""

import threading
import time
from contextlib import suppress
from typing import Protocol

import serial

from loom_gateway.motion.config import SerialConfig
from loom_gateway.motion.models import ExecutionReport, GCodeProgram
from loom_gateway.motion.transport.base import GrblExecutionError


class SerialPort(Protocol):
    def write(self, data: bytes) -> int | None: ...
    def readline(self) -> bytes: ...
    def close(self) -> None: ...


class GrblSerialTransport:
    def __init__(
        self, config: SerialConfig, serial_port: SerialPort | None = None, up_command: str = "M5"
    ):
        self.config = config
        self.port = serial_port
        self.up_command = up_command
        self._injected = serial_port is not None
        self._ready = False
        # Only one command may own the next reply. Emergency writes bypass this lock.
        self._command_lock = threading.Lock()
        # Once a stop is signalled, keep the port open until the lift write finishes.
        self._stop_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._halted = threading.Event()

    @property
    def is_connected(self) -> bool:
        return self.port is not None

    def _open_port(self) -> SerialPort:
        if self.port is None:
            try:
                url = self.config.port
                opener = serial.serial_for_url if url.startswith("socket://") else serial.Serial
                self.port = opener(url, self.config.baudrate, timeout=self.config.timeout_sec)
            except (OSError, ValueError) as exc:
                raise GrblExecutionError(f"serial connection failed: {exc}") from exc
            self._injected = False
        return self.port

    def connect(self) -> None:
        with self._command_lock:
            with self._stop_lock:
                if self._ready and not self._halted.is_set():
                    return
                port = self._open_port()
                # Clear before startup so a stop during the handshake stays latched.
                self._halted.clear()
            try:
                with self._write_lock:
                    self._check_active(port)
                    port.write(b"\r\n\r\n")
                if self.config.port.startswith("socket://"):
                    # Wait for a delayed greeting, bounded by the configured read timeout.
                    port.readline()
                if self.config.startup_delay_sec and not self._injected:
                    time.sleep(self.config.startup_delay_sec)
                reset = getattr(port, "reset_input_buffer", None)
                if callable(reset):
                    reset()
                else:
                    for _ in range(32):
                        if not port.readline():
                            break
            except (OSError, ValueError) as exc:
                self.disconnect()
                raise GrblExecutionError(f"GRBL startup failed: {exc}") from exc
            with self._write_lock:
                self._check_active(port)
                self._ready = True

    def disconnect(self) -> None:
        with self._stop_lock, self._write_lock:
            port = self.port
            try:
                if port is not None:
                    port.close()
            finally:
                self.port = None
                self._ready = False
                self._halted.clear()

    def _check_active(self, port: SerialPort | None) -> SerialPort:
        if self._halted.is_set():
            raise GrblExecutionError("emergency stop")
        if port is None or port is not self.port:
            raise GrblExecutionError("serial port is not connected")
        return port

    def send_line(self, line: str) -> str:
        if "\r" in line or "\n" in line:
            raise GrblExecutionError("expected a single G-code line")
        port = self._check_active(self.port)
        with self._command_lock:
            try:
                with self._write_lock:
                    self._check_active(port)
                    port.write((line + "\n").encode("ascii"))
                return self._read_response(port, line)
            except (OSError, ValueError) as exc:
                self._check_active(port)
                self.emergency_stop()
                raise GrblExecutionError(str(exc)) from exc

    def _read_response(self, port: SerialPort, line: str) -> str:
        deadline = time.monotonic() + self.config.command_timeout_sec
        while time.monotonic() < deadline:
            self._check_active(port)
            raw = port.readline()
            self._check_active(port)
            if not raw:
                # Some disconnected streams return EOF immediately.
                self._halted.wait(min(0.005, deadline - time.monotonic()))
                continue
            response = raw.decode("ascii", errors="replace").strip()
            if response.lower() == "ok":
                return response
            if response.lower().startswith(("error:", "alarm:")):
                break
        else:
            response = f"timeout waiting for response to {line}"
        self._check_active(port)
        self.emergency_stop()
        raise GrblExecutionError(response)

    def execute_program(self, program: GCodeProgram) -> ExecutionReport:
        responses = [self.send_line(line) for line in program.lines]
        responses.append(self.send_line("G4 P0"))
        return ExecutionReport(lines_sent=len(responses), responses=responses)

    def emergency_stop(self) -> None:
        with self._stop_lock:
            self._halted.set()
            port = self.port
            if port is None:
                return
            with self._write_lock:
                for command in ("!", "\x18", self.up_command + "\n"):
                    with suppress(OSError, ValueError):
                        port.write(command.encode("ascii"))
                # Wake a blocked pySerial read even if the controller never replies.
                cancel_read = getattr(port, "cancel_read", None)
                if callable(cancel_read):
                    with suppress(OSError, ValueError):
                        cancel_read()
