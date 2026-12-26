# 南向驱动契约 (DRIVER_CONTRACT)

网关核心业务逻辑不直接操作串口、HTTP 代理或本地文件，而是只调用 `src/loom_gateway/drivers/base.py` 中定义的 `Protocol` 接口。

## 1. 驱动接口定义

```python
from typing import Literal, Protocol
from loom_gateway.motion.transport.base import Transport

class CameraProvider(Protocol):
    async def list_cameras(self) -> list[CameraDescriptor]: ...

class PowerDriver(Protocol):
    async def get_status(self) -> dict[str, SlotPowerState]: ...
    async def set_charging(self, slot_id: str, enabled: bool) -> SlotPowerState: ...

class SlotRegistryDriver(Protocol):
    async def list_slots(self) -> list[SlotConfig]: ...
    async def upsert_slot(self, slot: SlotConfig) -> SlotConfig: ...
    async def remove_slot(self, slot_id: str) -> bool: ...

class FaultDriver(Protocol):
    async def configure_faults(self, config: FaultInjectionConfig) -> FaultInjectionConfig: ...

class RackDriver(Protocol):
    rack_id: str
    driver_kind: Literal["mock", "virtual", "hardware"]

    async def startup(self) -> None: ...
    async def shutdown(self) -> None: ...
    def get_motion_transport(self) -> Transport: ...
    def get_camera_provider(self) -> CameraProvider: ...
    def get_power_driver(self) -> PowerDriver: ...
    def get_slot_registry(self) -> SlotRegistryDriver: ...
    def get_fault_driver(self) -> FaultDriver | None: ...
```

## 2. 三种内置驱动实现要求

### 2.1 `MockRackDriver`（开发与 CI 默认驱动）
- **运动层**使用 `loom_gateway.motion.transport.mock.MockSerialTransport`，可模拟下一次超时或在第 N 行抛出 `GrblExecutionError`，用于测试网关急停与 `503` 恢复流程。
- **槽位层**：初始化时从 `phones.yaml` 加载到内存，支持增删改，不覆盖磁盘原文件。
- **电源与相机**：内存状态机模拟充放电；返回预设的虚拟相机占位 URL。

### 2.2 `VirtualRackDriver`（对接 `virtual-loom-3d`）
- **运动层**使用 `loom_gateway.motion.transport.grbl.GrblSerialTransport`，由 `serial.serial_for_url` 连接 `socket://host:8761`。
- **槽位/电源/相机/故障注入**：使用 `httpx.AsyncClient` 转发到 `virtual-loom-3d` 守护进程对应的 REST 接口（`/api/slots`、`/api/power`、`/api/cameras`、`/api/faults`）。

### 2.3 `HardwareRackDriver`（对接真实物理机架）
- **运动层**：使用 `GrblSerialTransport` 连接配置的物理串口（如 `/dev/ttyLoomGRBL`）。
- **槽位层**：读写本地 `phones.yaml` 文件（采用先写临时文件再原子替换，防止断电写坏配置）。
- **相机层**：直接返回 `gateway.yaml` 中配置的本地 UVC / MediaMTX 流地址。
- **电源层**支持 `noop`（仅记录开关态）和 `uhubctl`。命令执行超过 10 秒时，驱动终止并回收子进程，返回 `HARDWARE_EXECUTION_ERROR`。
- **故障注入**：`get_fault_driver()` 固定返回 `None`，触发北向 `501 UNSUPPORTED_IN_DRIVER`。
