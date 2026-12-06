import asyncio
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any


def new_trace() -> str:
    return "tr_" + secrets.token_hex(12)


def now_ms() -> int:
    return time.time_ns() // 1_000_000


class EventBus:
    def __init__(self, rack_id: str, capacity: int = 64):
        self.rack_id = rack_id
        self.capacity = capacity
        self.sequence = 0
        self.listeners: set[asyncio.Queue[dict[str, Any]]] = set()

    @contextmanager
    def subscribe(self) -> Iterator[asyncio.Queue[dict[str, Any]]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(self.capacity)
        self.listeners.add(queue)
        try:
            yield queue
        finally:
            self.listeners.discard(queue)

    def publish(self, kind: str, trace: str, **payload: Any) -> None:
        self.sequence += 1
        event = {
            "event_id": f"evt_{self.sequence:06}",
            "rack_id": self.rack_id,
            "trace_id": trace,
            "ts_ms": now_ms(),
            "type": kind,
            "payload": payload,
        }
        for queue in tuple(self.listeners):
            if queue.full():
                oldest = queue.get_nowait()
                if oldest["type"] != "power.telemetry":
                    self.listeners.discard(queue)
                    while not queue.empty():
                        queue.get_nowait()
                    queue.put_nowait({})
                    continue
            queue.put_nowait(event)
