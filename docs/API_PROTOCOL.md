# 北向接口协议规范 (API_PROTOCOL)

本规范定义了 `loom-gateway` 对外暴露的全部 HTTP REST 接口与 WebSocket 事件流。`weaver`、`loom-eval` 及所有客户端只依赖本协议。

## 1. 全局约定

- **路由前缀**：`/api/v1/racks/{rack_id}`，单机开发期默认 `rack_id = rack_01`。
- **`trace_id` 透传**：
  - 请求头可传 `X-Loom-Trace-Id`；未传时网关自动生成 `tr_<24位十六进制>`。
  - 所有 HTTP 响应头回写 `X-Loom-Trace-Id`，响应体与对应 WebSocket 事件均携带同一 `trace_id`。
- **统一错误体**：

```json
{
  "error": {
    "code": "SAFETY_VIOLATION",
    "message": "Swipe segment exits phone_01 safe zone",
    "trace_id": "tr_0193a2f8c1d0...",
    "details": {}
  }
}
```

### 错误码映射表

| HTTP 状态码 | `error.code` | 触发条件 |
| :--- | :--- | :--- |
| `400` | `INVALID_INTENT` / `INVALID_CONFIG` | 参数校验失败、非法动作或标定配置错误 |
| `404` | `RACK_NOT_FOUND` / `SLOT_NOT_FOUND` | 机柜 ID 或目标槽位不存在 |
| `409` | `RACK_BUSY` | 机柜正在执行动作，拒绝并发新指令或槽位热更新 |
| `409` | `RACK_ALARMED` | 机柜处于急停/报警锁定状态，必须先调用 `/reset` |
| `422` | `SAFETY_VIOLATION` | 被 `loom_gateway.motion` 的 `SafetyGuard` 拦截，底层未发送任何指令 |
| `501` | `UNSUPPORTED_IN_DRIVER` | 在不支持的驱动（如 `hardware`）上调用虚拟端专属调试接口 |
| `503` | `HARDWARE_EXECUTION_ERROR` | 底层串口返回 `error`/`ALARM` 或超时，网关已自动触发急停并切入 `alarm` 态 |

---

## 2. 基础与状态接口

### 2.1 健康检查与机柜列表

- `GET /health` → `{"status": "ok", "version": "0.1.0"}`
- `GET /api/v1/racks` → 返回所有已加载机柜的摘要列表（`rack_id`, `driver`, `state`）。

### 2.2 机柜实时状态

`GET /api/v1/racks/{rack_id}/status`

响应示例：
```json
{
  "rack_id": "rack_01",
  "driver": "mock",
  "state": "idle",
  "gantry_mm": [56.312, 61.840],
  "z_is_down": false,
  "active_trace_id": null,
  "last_alarm": null
}
```
`state` 枚举：`idle` | `busy` | `alarm`。

---

## 3. 运动控制接口

### 3.1 执行动作

`POST /api/v1/racks/{rack_id}/actions`

默认同步等待本次动作物理执行完毕后返回结果（单次动作约 100~600ms）。

**请求体示例（Tap / Swipe / Move）：**

```json
{
  "intent": {
    "type": "tap",
    "phone_id": "phone_01",
    "pixel_xy": [540, 1200],
    "bbox_px": [500, 1160, 580, 1240],
    "dwell_ms": 85.0
  },
  "options": {
    "profile": "human_default",
    "seed": 42,
    "dry_run": false,
    "include_plan": false
  }
}
```

- `intent` 为联合类型（按 `type` 区分）：
  - `tap`: `phone_id`, `pixel_xy: [u, v]`, 可选 `bbox_px: [u_min, v_min, u_max, v_max]`, 可选 `dwell_ms`
  - `swipe`: `phone_id`, `start_px: [u, v]`, `end_px: [u, v]`, 可选 `duration_ms`
  - `move`: `target_mm: [x, y]`
- `options.dry_run = true`：仅执行标定、拟人化、安检和 G-code 编译，不下发底层，也不改变物理位置（但在 `alarm` 态下依然拒绝或需明确状态，本规范规定 `dry_run` 允许在 `idle` 下执行）。
- `options.include_plan = true`：在响应体里返回 `plan_snapshot`（L2 理论轨迹段）与 `gcode_lines`，供 `loom-eval` 对账。

**成功响应（`200 OK`）：**

```json
{
  "trace_id": "tr_0193a2f8c1d0...",
  "rack_id": "rack_01",
  "status": "completed",
  "dry_run": false,
  "timing": {
    "accepted_at_ms": 1765012345000,
    "planned_ms": 1.2,
    "executed_ms": 148.6,
    "finished_at_ms": 1765012345150
  },
  "execution": {
    "gcode_lines_sent": 9,
    "estimated_plan_ms": 135.0,
    "final_gantry_mm": [56.104, 100.320],
    "z_is_down": false
  },
  "plan_snapshot": null,
  "gcode_lines": null
}
```

### 3.2 紧急停止（最高优先级）

`POST /api/v1/racks/{rack_id}/estop`

请求体可选：`{"reason": "manual_operator_stop"}`。
行为：绕过机柜动作锁，立即调用底层 `transport.emergency_stop()`，将机柜置为 `alarm` 状态，广播 `hardware.alarm` 事件，返回 `200 OK`。

### 3.3 复位解除锁定

`POST /api/v1/racks/{rack_id}/reset`

请求体可选：`{"home": false}`。
行为：清除 `alarm` 状态恢复为 `idle`；若 `home=true`，发送回零/归位空移至配置的 `home_position_mm`。

---

## 4. 槽位、电源、相机与故障注入接口

### 4.1 槽位管理（热重载标定）

- `GET /api/v1/racks/{rack_id}/slots`：列出所有槽位。
- `POST /api/v1/racks/{rack_id}/slots`：新增槽位。
- `PATCH /api/v1/racks/{rack_id}/slots/{slot_id}`：局部更新槽位标定点或安全边距。
- `DELETE /api/v1/racks/{rack_id}/slots/{slot_id}`：删除槽位。
- `GET /api/v1/racks/{rack_id}/slots/export-phones-yaml` 以 `text/yaml` 返回 `loom_gateway.motion` 可直接加载的 `phones.yaml`。

槽位 JSON 结构：
```json
{
  "slot_id": "phone_01",
  "screen_resolution": [1080, 2400],
  "calibration_points": {
    "pixel": [[0, 0], [1080, 0], [1080, 2400], [0, 2400]],
    "physical_mm": [[20.0, 20.0], [92.0, 20.0], [92.0, 180.0], [20.0, 180.0]]
  },
  "safe_margin_mm": 2.0,
  "model_name": "Generic-6.7-inch"
}
```

### 4.2 电源管理

- `GET /api/v1/racks/{rack_id}/power`：返回各槽位 `{slot_id: {charging, battery_pct, temp_c, fan_rpm}}`（真机无传感器时数值字段可为 `null`）。
- `PATCH /api/v1/racks/{rack_id}/power/{slot_id}`：Body `{"charging": true}`，控制单路通断电。

### 4.3 相机信令

- `GET /api/v1/racks/{rack_id}/cameras`：返回该机柜下所有相机的描述与直连 URL 列表（`cam_id`, `role`, `resolution`, `snapshot_url`, `mjpeg_url`）。

### 4.4 故障注入（仅 `mock` / `virtual` 驱动支持）

- `POST /api/v1/racks/{rack_id}/debug/faults`
  - Body：`{"grbl_timeout_next": false, "grbl_alarm_after_lines": null, "touch_drop_rate": 0.0}`
  - `grbl_alarm_after_lines` 为 `null` 时关闭行号报警。设为正整数 N 时，在第 N 行触发报警。设为 `1` 时首行即报警，`0` 返回 HTTP 400。
  - 在 `hardware` 驱动下必须返回 `501 UNSUPPORTED_IN_DRIVER`。

---

## 5. 上行事件总线（WebSocket）

`WS /ws/v1/racks/{rack_id}/events`

支持同一机柜多个订阅者同时连接（例如 `weaver` 和 `loom-eval` 同时监听）。慢客户端不得阻塞主业务，单连接发送队列满时丢弃旧遥测或断开慢连接。

**统一事件信封：**

```json
{
  "event_id": "evt_000042",
  "rack_id": "rack_01",
  "trace_id": "tr_0193a2f8c1d0...",
  "ts_ms": 1765012345150,
  "type": "action.completed",
  "payload": {}
}
```

| `type` | 触发时机 | 关键 `payload` 字段 |
| :--- | :--- | :--- |
| `action.accepted` | 拿到机柜锁准备执行 | `intent`, `dry_run` |
| `action.planned` | `loom_gateway.motion` 规划并安检通过 | `estimated_ms`, `gcode_line_count`, `segment_count` |
| `action.completed` | 底层执行完成 | `executed_ms`, `final_gantry_mm`, `z_is_down` |
| `action.rejected` | 安检或参数拦截 | `code`, `reason` |
| `hardware.alarm` | 串口异常/超时或手动 `/estop` | `source`, `reason`, `estop_triggered` |
| `rack.reset` | 机柜解除报警锁定 | `home_requested` |
| `slot.updated` | 槽位增删改成功 | `slot_id`, `change_type` (`created`/`updated`/`deleted`) |
| `power.telemetry` | 后台定时推送或通断电变更 | `slots` 字典 |
