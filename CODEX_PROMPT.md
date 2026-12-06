你是一名资深 Python 后端与工业控制网关工程师。请严格阅读当前仓库中的文档作为唯一规范，从零实现 `loom-gateway` 项目：
- `README.md`
- `pyproject.toml`
- `config/gateway.yaml`、`config/machine.yaml`、`config/phones.yaml`、`config/profiles/human_default.yaml`
- `docs/ARCHITECTURE.md`
- `docs/API_PROTOCOL.md`
- `docs/DRIVER_CONTRACT.md`
- `docs/TESTING_AND_ACCEPTANCE.md`
- `docs/DEV_PLAN.md`

### 执行规则
1. **严格按 `docs/DEV_PLAN.md` 的 Milestone 0 → Milestone 5 顺序逐步推进**，不要跳步，不要一次性写完所有文件再统一调试。
2. **先检查 `loom-motion` 依赖的真实接口**：开始写代码前，先查看当前 Python 环境中已安装的 `loom_motion` 包的实际类签名和异常类型（如 `MotionController`、`TapIntent`、`SwipeIntent`、`MoveIntent`、`SafetyViolationError`、`GrblExecutionError`、`MockSerialTransport`、`GrblSerialTransport`），确保无缝对接，不要凭记忆瞎猜字段名。
3. **每完成一个 Milestone**，立刻编写对应单元测试并在终端执行 `ruff check src tests`、`mypy src` 和 `pytest`，全部通过后再进入下一个 Milestone。
4. **核心工程红线（必须严格遵守）**：
   - **禁止在 `asyncio` 事件循环里直接调用同步阻塞串口**：每个机柜的 `MotionController` 调用必须隔离在单机柜专属工作线程中。
   - **急停绝对不能被动作锁阻塞**：`POST /api/v1/racks/{rack_id}/estop` 必须绕过机柜动作锁，立即调用底层 `emergency_stop()` 并将机柜置为 `alarm` 状态。
   - **机柜忙时直接返回 `409 RACK_BUSY`**，不做隐式任务排队。
   - **`trace_id` 全链路一致**：HTTP 响应头 `X-Loom-Trace-Id`、JSON 响应体和对应 WebSocket 事件必须严格一致。
   - **`hardware` 驱动调用 `/debug/faults` 必须返回 `501 UNSUPPORTED_IN_DRIVER`**。
   - 所有对外错误响应必须符合 `docs/API_PROTOCOL.md` 中的统一 `{"error": {"code", "message", "trace_id", "details"}}` 格式。
5. **验收自检**：全部完成后依次运行以下命令并确认全绿：
   - `ruff check src tests`
   - `mypy src`
   - `pytest -v --cov=loom_gateway --cov-report=term-missing`
   - `loom-gateway validate-config --config config/gateway.yaml`
6. 最终向我汇报：每个 Milestone 完成情况、测试覆盖率结果，以及与 `loom-motion` 对接时发现的任何接口细节或边界问题。现在先检查环境里的 `loom_motion` 接口，然后开始执行 Milestone 0。
