from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import numpy as np
import pytest

from loom_gateway.motion.config import (
    MachineConfig,
    SerialConfig,
    load_machine,
    load_phones,
    load_profile,
)
from loom_gateway.motion.models import GCodeProgram, MotionPlan, MoveIntent, SwipeIntent, TapIntent
from loom_gateway.motion.pipeline import MotionController
from loom_gateway.motion.safety import SafetyViolationError
from loom_gateway.motion.transport import (
    GrblExecutionError,
    GrblSerialTransport,
    MockSerialTransport,
)

ROOT = Path(__file__).resolve().parents[2]


class FakeSerial:
    def __init__(self, responses: list[bytes]):
        self.responses = deque(responses)
        self.written: list[bytes] = []
        self.closed = False

    def write(self, data: bytes) -> int:
        self.written.append(data)
        return len(data)

    def readline(self) -> bytes:
        return self.responses.popleft() if self.responses else b""

    def close(self) -> None:
        self.closed = True


def test_grbl_ok_and_faults() -> None:
    cfg = load_machine(ROOT / "config/machine.yaml").serial
    port = FakeSerial([b"<Idle>\n", b"ok\n"])
    assert GrblSerialTransport(cfg, port).send_line("G21") == "ok"
    assert port.written == [b"G21\n"]
    for response in (b"error:9\n", b"ALARM:1\n"):
        port = FakeSerial([response])
        with pytest.raises(GrblExecutionError):
            GrblSerialTransport(cfg, port).send_line("G0 X1")
        assert port.written[-3:] == [b"!", b"\x18", b"M5\n"]


def test_grbl_timeout() -> None:
    raw = load_machine(ROOT / "config/machine.yaml").serial.model_dump()
    raw["command_timeout_sec"] = 0.02
    # An immediate EOF must not cause a tight polling loop.
    port = FakeSerial([b""] * 1000)
    with pytest.raises(GrblExecutionError, match="timeout"):
        GrblSerialTransport(SerialConfig.model_validate(raw), port).send_line("G1 X1")
    assert port.responses
    assert b"M5\n" in port.written


def test_grbl_estop_interrupts_read_and_rejects_lift_ack() -> None:
    reading = Event()
    lift_written = Event()

    class BlockingSerial(FakeSerial):
        def readline(self) -> bytes:
            reading.set()
            assert lift_written.wait(timeout=2)
            return b"ok\n"  # Only M5 was acknowledged.

        def write(self, data: bytes) -> int:
            count = super().write(data)
            if data == b"M5\n":
                lift_written.set()
            return count

    cfg = load_machine(ROOT / "config/machine.yaml").serial
    port = BlockingSerial([])
    transport = GrblSerialTransport(cfg, port)
    with ThreadPoolExecutor(max_workers=1) as worker:
        pending = worker.submit(transport.send_line, "G1 X1")
        assert reading.wait(timeout=2)
        transport.emergency_stop()
        with pytest.raises(GrblExecutionError, match="^emergency stop$"):
            pending.result(timeout=2)
    with pytest.raises(GrblExecutionError, match="^emergency stop$"):
        transport.send_line("G1 X2")
    assert port.written == [b"G1 X1\n", b"!", b"\x18", b"M5\n"]


def test_grbl_estop_cancels_blocking_read_without_reply() -> None:
    reading = Event()
    cancelled = Event()

    class CancellableSerial(FakeSerial):
        def readline(self) -> bytes:
            reading.set()
            assert cancelled.wait(timeout=2)
            raise OSError("read cancelled")

        def cancel_read(self) -> None:
            cancelled.set()

    cfg = load_machine(ROOT / "config/machine.yaml").serial
    port = CancellableSerial([])
    transport = GrblSerialTransport(cfg, port)
    with ThreadPoolExecutor(max_workers=1) as worker:
        pending = worker.submit(transport.send_line, "G1 X1")
        assert reading.wait(timeout=2)
        transport.emergency_stop()
        with pytest.raises(GrblExecutionError, match="^emergency stop$"):
            pending.result(timeout=2)
    assert port.written == [b"G1 X1\n", b"!", b"\x18", b"M5\n"]


def test_grbl_estop_during_write_skips_read_and_precedes_disconnect() -> None:
    writing = Event()
    release = Event()

    class BlockingWrite(FakeSerial):
        def write(self, data: bytes) -> int:
            if data == b"G1 X1\n":
                writing.set()
                assert release.wait(timeout=2)
            assert not self.closed
            return super().write(data)

        def readline(self) -> bytes:
            pytest.fail("must check for emergency stop before reading")

    cfg = load_machine(ROOT / "config/machine.yaml").serial
    port = BlockingWrite([])
    transport = GrblSerialTransport(cfg, port)

    def send_and_close() -> None:
        # MotionController closes its own connection even when execution fails.
        try:
            transport.send_line("G1 X1")
        finally:
            transport.disconnect()

    with ThreadPoolExecutor(max_workers=2) as workers:
        pending = workers.submit(send_and_close)
        assert writing.wait(timeout=2)
        stop = workers.submit(transport.emergency_stop)
        try:
            assert transport._halted.wait(timeout=2)
            assert port.written == []
        finally:
            release.set()
        stop.result(timeout=2)
        with pytest.raises(GrblExecutionError, match="^emergency stop$"):
            pending.result(timeout=2)
    assert port.written == [b"G1 X1\n", b"!", b"\x18", b"M5\n"]
    assert port.closed


def test_grbl_disconnect_cleans_up_after_close_failure() -> None:
    class UnpluggedSerial(FakeSerial):
        def close(self) -> None:
            raise OSError("unplugged")

    cfg = load_machine(ROOT / "config/machine.yaml").serial
    transport = GrblSerialTransport(cfg, UnpluggedSerial([]))
    transport.connect()
    transport.emergency_stop()
    with pytest.raises(OSError, match="unplugged"):
        transport.disconnect()
    assert transport.port is None
    assert not transport._ready
    assert not transport._halted.is_set()
    with pytest.raises(GrblExecutionError, match="not connected"):
        transport.send_line("G21")


def test_grbl_estop_attempts_all_writes_on_port_errors() -> None:
    class FailingSerial(FakeSerial):
        def write(self, data: bytes) -> int:
            super().write(data)
            if data == b"!":
                raise ValueError("closed")
            raise OSError("unplugged")

    cfg = load_machine(ROOT / "config/machine.yaml").serial
    port = FailingSerial([])
    transport = GrblSerialTransport(cfg, port)
    with pytest.raises(GrblExecutionError, match="unplugged"):
        transport.send_line("G21")
    assert port.written == [b"G21\n", b"!", b"\x18", b"M5\n"]
    with pytest.raises(GrblExecutionError, match="startup failed"):
        transport.connect()
    assert port.closed and not transport.is_connected


def test_grbl_reconnect_discards_stale_lift_ack() -> None:
    class BufferedSerial(FakeSerial):
        def reset_input_buffer(self) -> None:
            self.responses.clear()

    cfg = load_machine(ROOT / "config/machine.yaml").serial
    port = BufferedSerial([])
    transport = GrblSerialTransport(cfg, port)
    transport.connect()
    transport.emergency_stop()
    port.responses.append(b"ok\n")
    transport.connect()
    assert not port.responses
    port.responses.extend([b"ok\n", b"ok\n"])
    program = GCodeProgram(lines=["G21"], source_plan=MotionPlan(segments=[], estimated_total_ms=0))
    report = transport.execute_program(program)
    assert report.responses == ["ok", "ok"]
    assert port.written[-2:] == [b"G21\n", b"G4 P0\n"]


@pytest.mark.parametrize("line", ["M5\rG0 X1", "G1 X1\nM3"])
def test_grbl_rejects_multiline_before_writing(line: str) -> None:
    cfg = load_machine(ROOT / "config/machine.yaml").serial
    port = FakeSerial([b"ok\n"])
    with pytest.raises(GrblExecutionError):
        GrblSerialTransport(cfg, port).send_line(line)
    assert port.written == []


def test_mock_unavailable_raises_execution_error() -> None:
    transport = MockSerialTransport()
    with pytest.raises(GrblExecutionError):
        transport.send_line("G21")
    transport.connect()
    transport.emergency_stop()
    with pytest.raises(GrblExecutionError):
        transport.send_line("G21")
    assert transport.lines == []


def test_grbl_injected_handshake_and_configured_estop(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_machine(ROOT / "config/machine.yaml").serial
    port = FakeSerial([b"Grbl 1.1h ['$' for help]\n", b"", b"ok\n"])
    sleeps: list[float] = []
    monkeypatch.setattr("loom_gateway.motion.transport.grbl.time.sleep", sleeps.append)
    transport = GrblSerialTransport(cfg, port, up_command="M9")
    transport.connect()
    transport.connect()
    assert port.written == [b"\r\n\r\n"]
    assert sleeps == []
    assert transport.send_line("G21") == "ok"
    transport.emergency_stop()
    assert port.written[-3:] == [b"!", b"\x18", b"M9\n"]
    stepper_port = FakeSerial([])
    GrblSerialTransport(cfg, stepper_port, up_command="G0 Z5").emergency_stop()
    assert stepper_port.written == [b"!", b"\x18", b"G0 Z5\n"]


def test_grbl_real_open_waits_and_clears(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_machine(ROOT / "config/machine.yaml").serial
    port = FakeSerial([])
    sleeps: list[float] = []
    monkeypatch.setattr("loom_gateway.motion.transport.grbl.serial.Serial", lambda *a, **kw: port)
    monkeypatch.setattr("loom_gateway.motion.transport.grbl.time.sleep", sleeps.append)
    transport = GrblSerialTransport(cfg)
    transport.emergency_stop()
    transport.connect()
    assert sleeps == [cfg.startup_delay_sec]
    assert port.written == [b"\r\n\r\n"]
    port.responses.append(b"ok\n")
    assert transport.send_line("G21") == "ok"
    transport.disconnect()
    assert port.closed


def test_grbl_socket_greeting_delay_and_flush(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock, call

    from loom_gateway.motion.transport import grbl

    cfg = load_machine(ROOT / "config/machine.yaml").serial
    cfg.port = "socket://127.0.0.1:8761"
    port = Mock()
    port.readline.return_value = b"Grbl 1.1h\r\n"
    open_url = Mock(return_value=port)
    monkeypatch.setattr(grbl.serial, "serial_for_url", open_url)
    monkeypatch.setattr(grbl.time, "sleep", port.delay)
    transport = GrblSerialTransport(cfg)
    transport.emergency_stop()
    transport.connect()
    transport.connect()
    open_url.assert_called_once_with(cfg.port, cfg.baudrate, timeout=cfg.timeout_sec)
    assert port.mock_calls == [
        call.write(b"\r\n\r\n"),
        call.readline(),
        call.delay(cfg.startup_delay_sec),
        call.reset_input_buffer(),
    ]
    assert transport._ready and not transport._halted.is_set()
    transport.disconnect()


def test_grbl_failed_open_keeps_stop_latched(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable(*args: object, **kwargs: object) -> None:
        raise OSError("port unavailable")

    monkeypatch.setattr("loom_gateway.motion.transport.grbl.serial.Serial", unavailable)
    transport = GrblSerialTransport(load_machine(ROOT / "config/machine.yaml").serial)
    transport.emergency_stop()
    with pytest.raises(GrblExecutionError, match="connection failed"):
        transport.connect()
    assert not transport.is_connected
    with pytest.raises(GrblExecutionError, match="^emergency stop$"):
        transport.send_line("G21")


def test_pipeline_preflight_blocks_all_send() -> None:
    machine = load_machine(ROOT / "config/machine.yaml")
    phones = load_phones(ROOT / "config/phones.yaml")
    profile = load_profile(ROOT / "config/profiles/human_default.yaml")
    transport = MockSerialTransport()
    controller = MotionController(machine, phones, profile, transport, np.random.default_rng(42))
    with pytest.raises(SafetyViolationError):
        controller.execute(
            [
                TapIntent(phone_id="phone_01", pixel_xy=(540.0, 1200.0)),
                MoveIntent(target_mm=(500.0, 500.0)),
            ]
        )
    assert transport.lines == []
    with pytest.raises(SafetyViolationError):
        controller.execute(
            [TapIntent(phone_id="phone_01", pixel_xy=(540.0, 1200.0), dwell_ms=5000.0)]
        )
    assert transport.lines == []
    with pytest.raises(SafetyViolationError):
        controller.execute(
            [SwipeIntent(phone_id="phone_01", start_px=(540.0, 1200.0), end_px=(2000.0, 1200.0))]
        )
    assert transport.lines == []
    controller.execute(
        [
            TapIntent(phone_id="phone_01", pixel_xy=(540.0, 1200.0)),
            TapIntent(phone_id="phone_02", pixel_xy=(540.0, 1200.0)),
        ]
    )
    assert transport.lines


def test_long_connection_cooldown_and_failed_state() -> None:
    machine = load_machine(ROOT / "config/machine.yaml")
    phones = load_phones(ROOT / "config/phones.yaml")
    profile = load_profile(ROOT / "config/profiles/human_default.yaml")

    class CountingTransport(MockSerialTransport):
        connects = 0
        disconnects = 0

        def connect(self) -> None:
            self.connects += 1
            super().connect()

        def disconnect(self) -> None:
            self.disconnects += 1
            super().disconnect()

    now = [100.0]
    transport = CountingTransport()
    controller = MotionController(
        machine, phones, profile, transport, np.random.default_rng(7), clock=lambda: now[0]
    )
    tap = [TapIntent(phone_id="phone_01", pixel_xy=(540.0, 1200.0))]
    with controller as active:
        assert active is controller
        controller.execute(tap)
        assert transport.connects == 1 and transport.disconnects == 0
        second = controller.execute(tap)
        assert second.source_plan.segments[0].kind == "dwell"
        assert second.source_plan.segments[0].duration_ms >= machine.z_actuator.min_cooldown_ms
        assert transport.connects == 1 and transport.disconnects == 0
        saved = controller.state
        with pytest.raises(SafetyViolationError):
            controller.execute([MoveIntent(target_mm=(500.0, 500.0))])
        assert controller.state == saved
        now[0] += 1.0
        third = controller.execute(tap)
        assert third.source_plan.segments[0].kind == "rapid"
    assert transport.disconnects == 1
    controller.open()
    controller.open()
    assert transport.connects == 2
    controller.close()
    assert transport.disconnects == 2


def test_preconnected_transport_and_machine_up_command() -> None:
    machine = load_machine(ROOT / "config/machine.yaml")
    phones = load_phones(ROOT / "config/phones.yaml")
    profile = load_profile(ROOT / "config/profiles/human_default.yaml")
    mock = MockSerialTransport()
    mock.connect()
    controller = MotionController(machine, phones, profile, mock, np.random.default_rng(3))
    controller.execute([TapIntent(phone_id="phone_01", pixel_xy=(540.0, 1200.0))])
    assert mock.connected
    mock.disconnect()

    raw = machine.model_dump()
    raw["z_actuator"].update(mode="coolant_m8", down_command="M8", up_command="M9")
    port = FakeSerial([b"error:9\n"])
    grbl = GrblSerialTransport(machine.serial, port)
    MotionController(
        MachineConfig.model_validate(raw), phones, profile, grbl, np.random.default_rng(3)
    )
    with pytest.raises(GrblExecutionError):
        grbl.send_line("G0 X1")
    assert port.written[-1] == b"M9\n"


def test_execution_failure_does_not_commit_state() -> None:
    machine = load_machine(ROOT / "config/machine.yaml")
    phones = load_phones(ROOT / "config/phones.yaml")
    profile = load_profile(ROOT / "config/profiles/human_default.yaml")

    class FailingTransport(MockSerialTransport):
        def execute_program(self, program: object) -> None:
            raise GrblExecutionError("injected failure")

    transport = FailingTransport()
    controller = MotionController(machine, phones, profile, transport, np.random.default_rng(1))
    saved = controller.state
    with pytest.raises(GrblExecutionError):
        controller.execute([TapIntent(phone_id="phone_01", pixel_xy=(540.0, 1200.0))])
    assert controller.state == saved
    assert not transport.connected


def test_disconnect_failure_does_not_commit_state() -> None:
    machine = load_machine(ROOT / "config/machine.yaml")
    phones = load_phones(ROOT / "config/phones.yaml")
    profile = load_profile(ROOT / "config/profiles/human_default.yaml")

    class FailingDisconnect(MockSerialTransport):
        def disconnect(self) -> None:
            super().disconnect()
            raise OSError("disconnect failed")

    controller = MotionController(
        machine, phones, profile, FailingDisconnect(), np.random.default_rng(1)
    )
    saved = controller.state
    with pytest.raises(OSError, match="disconnect failed"):
        controller.execute([TapIntent(phone_id="phone_01", pixel_xy=(540.0, 1200.0))])
    assert controller.state == saved


def test_grbl_tcp_reconnect_and_configured_lift() -> None:
    import socket

    def serve(listener):
        sessions = []
        for _ in range(2):
            conn, _ = listener.accept()
            received = bytearray()
            with conn:
                conn.settimeout(5)
                conn.sendall(b"Grbl 1.1h ['$' for help]\r\n")
                line = bytearray()
                while chunk := conn.recv(256):
                    received.extend(chunk)
                    for byte in chunk:
                        if byte in (ord("!"), 0x18):
                            continue
                        if byte == 10:
                            if line.strip():
                                conn.sendall(b"ok\r\n")
                            line.clear()
                        else:
                            line.append(byte)
            sessions.append(bytes(received))
        return sessions

    with socket.socket() as listener, ThreadPoolExecutor(1) as worker:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(5)
        url = f"socket://127.0.0.1:{listener.getsockname()[1]}"
        config = SerialConfig(
            port=url, baudrate=115200, timeout_sec=0.15, startup_delay_sec=0, command_timeout_sec=2
        )
        transport = GrblSerialTransport(config, up_command="M9")
        server = worker.submit(serve, listener)
        try:
            transport.connect()
            assert transport.port.readline() == b""
            assert transport.send_line("G0 X1") == "ok"
            transport.emergency_stop()
            with pytest.raises(GrblExecutionError):
                transport.send_line("G0 X99")
            # Consume the lift acknowledgement before closing the TCP stream.
            assert transport.port.readline() == b"ok\r\n"
            transport.disconnect()
            assert transport.port is None and not transport._ready
            assert not transport._halted.is_set()
            transport.emergency_stop()  # No port to close before the next connect.
            transport.connect()
            assert transport.send_line("G0 X2") == "ok"
        finally:
            transport.disconnect()
        assert server.result(timeout=5) == [b"\r\n\r\nG0 X1\n!\x18M9\n", b"\r\n\r\nG0 X2\n"]
