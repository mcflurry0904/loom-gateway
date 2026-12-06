# 架构设计 (ARCHITECTURE)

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
          │  • 内置 loom-motion (坐标 -> 拟人 -> 安检 -> 发送)│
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

## 3. 核心并发与阻塞隔离设计

`loom-motion` 的 `GrblSerialTransport` 基于同步阻塞的 `pyserial`。如果直接在 FastAPI 的 `asyncio` 事件循环里调用 `controller.execute()`，在动作执行的 100~600ms 内，整个网关会卡死，连 `/estop` 急停请求都进不来。

本仓库强制采用以下隔离方案：

1. **单机柜专属串行执行器（Single-Thread Worker）**：每个 `RackRuntime` 绑定一个 `ThreadPoolExecutor(max_workers=1)`（或专用串口线程）和一把非阻塞状态锁（检查 busy 立即拒绝）。所有 `MotionController` 调用（`open` / `execute` / `close`）都在该工作线程里执行。
2. **急停直通（Lock-Free E-Stop）**：收到 `POST .../estop` 时，**绝对不等待**动作锁或工作线程空闲，直接在独立线程向底层 `Transport.emergency_stop()` 写入实时急停序列，并立即将机柜状态置为 `alarm`，同时广播 `hardware.alarm` 事件。
3. **槽位热重载**：通过 API 增删改槽位时，先校验配置合法性，确认机柜不在 `busy` 状态（否则返回 `409 RACK_BUSY`），再更新底层 `SlotRegistryDriver` 并重建 `MotionController` 的标定器，无需重启网关进程。
