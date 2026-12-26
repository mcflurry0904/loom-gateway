# 分阶段开发计划 (DEV_PLAN)

严格按 Milestone 0 → Milestone 5 顺序推进。**每完成一个 Milestone，立刻补齐对应测试并运行 `ruff`、`mypy` 和 `pytest`，全绿后再进入下一步。**

- **Milestone 0：配置加载、错误体系与 Pydantic 模型**
  - 实现 `config.py`、`schemas.py`、`errors.py`（定义统一错误体与 HTTP 状态码映射）。
  - 自检：`tests/test_config_models.py`、`mypy src` 通过。

- **Milestone 1：南向驱动契约与 `MockRackDriver`**
  - 实现 `drivers/base.py` 与 `drivers/mock.py`（含可编程故障注入的 Mock Transport、内存槽位与模拟电源）。
  - 驱动基础单测应通过，并能与 `loom_gateway.motion` 的 `MotionController` 正常衔接。

- **Milestone 2：事件总线与机柜运行时（核心并发控制）**
  - 实现 `event_bus.py`（每机柜多订阅者广播，防慢消费者阻塞）。
  - 实现 `runtime.py`（`RackRuntime` 与 `RackManager`：单机柜专属工作线程、非阻塞忙锁、`trace_id` 生命周期、`dry_run`、无锁急停直通、槽位热重载）。
  - 自检：`tests/test_event_bus.py` 与并发/急停核心逻辑测试通过。

- **Milestone 3：北向 REST API 与 WebSocket 路由**
  - 实现 `app.py`（FastAPI 应用工厂 + lifespan 管理机柜启停）、`routes/actions.py`、`routes/racks.py`、`routes/slots.py`、`routes/power.py`、`routes/cameras.py`、`routes/debug.py`、`routes/ws.py`。
  - 自检：`tests/test_actions_api.py`、`tests/test_concurrency_estop.py`、`tests/test_faults_and_alarm.py`、`tests/test_slots_power_cameras.py`、`tests/test_ws_events.py` 全绿。

- **Milestone 4：`VirtualRackDriver` 与 `HardwareRackDriver` 实现**
  - 实现 `drivers/virtual.py`（对接 `virtual-loom-3d` 的 HTTP 代理与 `socket://` GRBL 通道）和 `drivers/hardware.py`（物理串口、原子写入 `phones.yaml`、UVC 相机信令、`noop`/`uhubctl` 电源、禁用故障注入）。
  - 自检：`tests/test_drivers.py` 全绿（用 `httpx.MockTransport` 和临时文件，无需真实硬件）。

- **Milestone 5：CLI、遥测后台任务与全量验收**
  - 实现 `cli.py`（`serve` 与 `validate-config` 子命令）及后台 `power.telemetry` 定时推送任务。
  - 自检：全量跑通 `ruff check src tests`、`mypy src`、`pytest -v --cov=loom_gateway --cov-report=term-missing`、`loom-gateway validate-config --config config/gateway.yaml`。
