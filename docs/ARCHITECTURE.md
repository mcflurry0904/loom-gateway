# 系统架构设计 (ARCHITECTURE)

## 1. 整体定位

`loom-gateway` 位于上层应用（`weaver`、`loom-eval`）和底层执行端（真机硬件、`virtual-loom-3d`）之间，承担单机/多机柜的统一边缘接入层职责。

```text
          [weaver 业务大脑]            [loom-eval 评测台]
                  │                           │
          ────────┴───────────┬───────────────┴────────
                              ▼  (REST 控制 + WS 事件总线, 透传 trace_id)
          ┌───────────────────────────────────────────────┐
          │          loom-gateway (FastAPI / Python)      │
          │  • 多机柜路由 (/api/v1/racks/{rack_id}/...)    │
          │  • 单机柜互斥锁 + 独立串口工作线程               │
          │  • loom_gateway.motion (标定、规划、安全检查)   │
          │  • 急停直通通道 (绕过动作锁)                    │
          │  • 事件总线 (WS 广播) & 相机地址信令            │
          └──────────────────────┬────────────────────────┘
                                 │  (RackDriver 统一南向契约)
            ┌────────────────────┼────────────────────┐
            ▼                    ▼                    ▼
     [MockRackDriver]   [VirtualRackDriver]  [HardwareRackDriver]
     • 内存 Mock 串口    • virtual-loom-3d    • 物理 GRBL USB 串口
     • 内存槽位/电源     • socket://:8761     • 本地 phones.yaml
     • 用于单测/无依赖跑  • 代理 3D 相机/故障   • UVC 相机 URL / USB Hub
```

## 2. 边界划分（什么管，什么不管）

- **全量收口**：动作下发（tap/swipe/move）、急停与复位、槽位热更新、单路电源开关、状态与异常事件推送、`trace_id` 埋点。
- **只做信令，不中转流量**：相机接口只返回 `snapshot_url` 和 `mjpeg_url`，上层视觉模块直接点对点拉取图像，不让 4K 视频流拖垮网关。
- **不做业务调度和队列堆积**：单台龙门同一时刻只能干一件事。机柜忙时直接返回 `409 RACK_BUSY`，把重试和排队策略留给上层 `weaver`，防止视觉画面已经变了、机械臂还在点旧坐标。

## 3. 运动内核与并发隔离

运动学与安全内核已内置于 `loom_gateway.motion`，随网关安装，无需单独安装 `loom-motion`。内核同步执行坐标标定、轨迹规划、安全校验、G-code 编译与传输。它只依赖自身与基础库，不导入网关外层或异步、HTTP 框架。二维仿真仅在绘图时加载 Matplotlib。

`HardwareRackDriver` 和 `VirtualRackDriver` 共用 `GrblSerialTransport`，分别通过物理串口和 `socket://` 连接。网关按机柜隔离阻塞式串口操作，确保执行动作时仍能响应急停。

1. **单机柜专属串行执行器（Single-Thread Worker）**：每个 `RackRuntime` 绑定一个 `ThreadPoolExecutor(max_workers=1)`（或专用串口线程）和一把非阻塞状态锁（检查 busy 立即拒绝）。所有 `MotionController` 调用（`open` / `execute` / `close`）都在该工作线程里执行。
2. **急停直通**。收到 `POST .../estop` 时立即将机柜置为 `alarm`，由独立线程调用 `Transport.emergency_stop()`。运行时随后记录抬笔时间并广播 `hardware.alarm`。复位后再次落笔仍须满足 `min_cooldown_ms`。预演使用局部控制器，保留当前标定和冷却状态。
3. **槽位热重载**：通过 API 增删改槽位时，先校验配置合法性，确认机柜不在 `busy` 状态（否则返回 `409 RACK_BUSY`），再更新底层 `SlotRegistryDriver` 并重建 `MotionController` 的标定器，无需重启网关进程。
