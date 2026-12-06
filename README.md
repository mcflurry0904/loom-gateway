# loom-gateway

Loom 项目的边缘设备网关。负责把底层的物理龙门架（真机）和 3D 虚拟替身（`virtual-loom-3d`）收口成同一套 HTTP + WebSocket 接口，供上层的 `weaver` 调度大脑和 `loom-eval` 评测台调用。

## 它解决什么问题

- **屏蔽真机与虚拟端差异**：上层只管按 `rack_id` 发动作指令、查状态、拿相机流地址。底层到底是 `MockRackDriver`、`VirtualRackDriver` 还是 `HardwareRackDriver`，可在启动时通过 `--preset` 切换。
- **内嵌 `loom-motion`**：网关直接把 `loom-motion` 当 Python 库调用，在边缘侧完成坐标换算、拟人化轨迹、安全安检和 G-code 发送。
- **统一追踪与事件推送**：每条请求自动分配或透传 `trace_id`，并通过 WebSocket 广播动作生命周期、急停报警和电源心跳，方便 `loom-eval` 做全链路对账。
- **控制面与数据面分离**：网关只管控制指令、状态事件和相机地址信令，不中转高带宽视频字节流。

## 快速开始

前提：本地已检出或安装同级仓库 `loom-motion`。

```bash
# 1. 创建虚拟环境
python3.11 -m venv .venv
source .venv/bin/activate

# 2. 先以可编辑模式安装 loom-motion，再安装本仓库
pip install -e ../loom-motion
pip install -e ".[dev]"

# 3. 跑静态检查、类型检查和测试
ruff check src tests
mypy src
pytest -v --cov=loom_gateway

# 4. 启动网关（默认 mock 驱动，无需任何硬件或模拟器）
loom-gateway validate-config
loom-gateway serve
```

启动后可访问 `http://127.0.0.1:8760/docs` 查看自动生成的 OpenAPI 文档。

## 使用预设

从仓库根目录或其子目录运行以下命令。先启动本机的 `virtual-loom-3d` 守护进程，再启动虚拟网关。

```bash
loom-gateway validate-config --preset virtual
loom-gateway serve --preset virtual
```

真机使用 `--preset hardware`，默认串口为 `/dev/ttyLoomGRBL`。`-p` 是 `--preset` 的简写。两个子命令都按以下优先级选择配置：显式 `--config PATH`、`--preset NAME` 对应的 `config/presets/NAME.yaml`、环境变量 `LOOM_GATEWAY_CONFIG`、默认文件 `config/gateway.yaml`。

## 目录结构

- `config/`：网关总配置、龙门参数、手机槽位与拟人化参数模板。
- `docs/`：架构设计、接口协议、驱动契约、部署手册、测试验收标准与开发步骤。
- `CODEX_PROMPT.md`：直接交给 CodingAgent 开工的提示词。
- `src/loom_gateway/`：网关源码。
- `tests/`：单元测试、并发/急停测试、协议契约测试与端到端测试。
