# 运行方式与部署手册 (RUN_AND_DEPLOY)

## 1. 本地开发运行

```bash
# 1. 确保同级目录已有 loom-motion，安装两个包
pip install -e ../loom-motion
pip install -e ".[dev]"

# 2. 启动默认 mock 驱动网关
loom-gateway serve --config config/gateway.yaml

# 3. 命令行验证配置合法性（不启动服务）
loom-gateway validate-config --config config/gateway.yaml
```

### 快速冒烟请求示例

```bash
# 查状态
curl http://127.0.0.1:8760/api/v1/racks/rack_01/status

# 发一次点击指令（带 trace_id 并返回理论轨迹）
curl -X POST http://127.0.0.1:8760/api/v1/racks/rack_01/actions \
  -H "Content-Type: application/json" \
  -H "X-Loom-Trace-Id: tr_manual_test_01" \
  -d '{
    "intent": {"type": "tap", "phone_id": "phone_01", "pixel_xy": [540, 1200]},
    "options": {"seed": 42, "include_plan": true}
  }'

# 触发急停与复位
curl -X POST http://127.0.0.1:8760/api/v1/racks/rack_01/estop
curl -X POST http://127.0.0.1:8760/api/v1/racks/rack_01/reset
```

## 2. 切换后端驱动

修改 `config/gateway.yaml` 中对应机柜的 `driver` 字段即可，上层代码无需改动：

- `driver: "mock"`：纯内存运行，适合本地联调接口和跑 CI。
- `driver: "virtual"`：先启动 `virtual-loom-3d`，再启动网关，网关自动连接 `virtual.grbl_socket_url` 与 `virtual.daemon_base_url`。
- `driver: "hardware"`：确认 `/dev/ttyLoomGRBL` 权限与 udev 规则已生效，修改 `driver: "hardware"` 启动。

## 3. 工控机生产部署（Systemd）

建议将网关作为边缘节点的常驻进程运行，每台工控机一个进程，管理本机挂载的 1~5 个物理机柜：

- 配置文件外置到 `/etc/loom/gateway.yaml`、`/etc/loom/machine.yaml`、`/etc/loom/phones.yaml`。
- 使用单 worker 运行 uvicorn（**严禁开启多进程 `--workers > 1`**，因为串口连接和机柜互斥锁必须在同一进程内维护）：
  ```bash
  /opt/loom/.venv/bin/loom-gateway serve --config /etc/loom/gateway.yaml --host 0.0.0.0 --port 8760
  ```
- 高带宽视频流由独立的 MediaMTX / ustreamer 进程读取 `/dev/video*` 并对外提供 MJPEG/RTSP，`gateway.yaml` 仅填写其 URL。
