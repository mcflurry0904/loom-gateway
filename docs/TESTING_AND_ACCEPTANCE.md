# 自动化测试策略与验收标准 (TESTING_AND_ACCEPTANCE)

## 1. 测试分层清单

| 测试模块 | 文件 | 核心验证点 |
| :--- | :--- | :--- |
| **配置与数据模型** | `tests/test_config_models.py` | `gateway.yaml` 加载校验、无效驱动名报错、`Tap/Swipe/Move` 联合体校验 |
| **事件总线** | `tests/test_event_bus.py` | 多订阅者同时收到同一事件、客户端断开后自动清理、慢客户端不阻塞发布者 |
| **动作流水线与错误映射** | `tests/test_actions_api.py` | `tap`/`swipe`/`move` 正常执行、`dry_run` 不下发指令、`include_plan` 返回轨迹、`trace_id` 透传与自动生成、越界/超时按压返回 `422 SAFETY_VIOLATION` 且底层发送行数为 `0` |
| **并发锁与急停直通** | `tests/test_concurrency_estop.py` | 模拟慢执行动作期间：第二条动作请求立刻返回 `409 RACK_BUSY`；同时发起 `POST /estop` **不阻塞**且立即触发底层 `emergency_stop()` 并切入 `alarm` 态；`alarm` 态拒绝新动作返回 `409 RACK_ALARMED`；`/reset` 后恢复 `idle` |
| **故障注入与硬件异常** | `tests/test_faults_and_alarm.py` | 通过 `/debug/faults` 注入超时或 ALARM 后，执行动作返回 `503 HARDWARE_EXECUTION_ERROR`，自动触发急停并广播 `hardware.alarm`；`hardware` 驱动调用 `/debug/faults` 返回 `501` |
| **槽位热重载、电源与相机** | `tests/test_slots_power_cameras.py` | 验证驱动返回的槽位配置、动作热更新、导出 YAML 兼容性、电源通断和相机信令 |
| **同步运动内核** | `tests/motion/`、`tests/test_motion_boundary.py` | 检查标定、轨迹、安全约束、G-code、串口和 TCP 回环、二维仿真、模块边界及无 Matplotlib 预演 |
| **WebSocket 端到端** | `tests/test_ws_events.py` | 订阅 `/ws/v1/racks/rack_01/events`，执行一次动作，验证按顺序收到带相同 `trace_id` 的 `action.accepted` → `action.planned` → `action.completed` |
| **南向驱动适配测试** | `tests/test_drivers.py` | 使用 `httpx.MockTransport` 测试 `VirtualRackDriver` 代理逻辑；使用临时目录测试 `HardwareRackDriver` 的 `phones.yaml` 原子写入 |

## 2. 最终验收标准（Definition of Done）

1. **代码质量门禁 0 报错**：
   - `ruff check src tests` 退出码为 `0`。
   - `mypy src` 退出码为 `0`（strict 模式）。
2. **全量测试与覆盖率**：
   - `pytest -v --cov=loom_gateway --cov-report=term-missing` 全部通过。
   - 核心目录（`runtime.py`、`event_bus.py`、`routes/`）行覆盖率 **>= 85%**。
3. **关键非功能红线全部通过自动化验证**：
   - `POST /estop` 在机柜忙时响应延迟 `< 200ms`（不被阻塞在动作线程里）。
   - `SafetyViolationError` 拦截后底层执行行数为 `0`。
   - `trace_id` 在 HTTP Header、HTTP Body 和 WS 事件三处 100% 一致。
4. **CLI 冒烟通过**：
   - `loom-gateway validate-config --config config/gateway.yaml` 退出码为 `0`。
