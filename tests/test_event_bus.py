from loom_gateway.event_bus import EventBus


def test_subscriptions():
    bus = EventBus("r", 1)
    with bus.subscribe() as one, bus.subscribe() as two:
        bus.publish("power.telemetry", "a")
        bus.publish("action.completed", "b")
        assert one.get_nowait() == two.get_nowait()
    assert not bus.listeners


def test_slow_listener_disconnected():
    bus = EventBus("r", 1)
    with bus.subscribe() as queue:
        bus.publish("action.accepted", "a")
        bus.publish("action.completed", "a")
        assert not bus.listeners
        assert queue.get_nowait() == {}
