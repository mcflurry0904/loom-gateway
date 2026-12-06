import os
import re
from pathlib import Path
from typing import Literal

import yaml
from loom_motion.config import load_machine, load_phones, load_profile
from pydantic import Field

from .errors import GatewayError
from .schemas import CameraDescriptor, Model


class Server(Model):
    host: str
    port: int = Field(gt=0, le=65535)
    log_level: str


class Virtual(Model):
    daemon_base_url: str
    grbl_socket_url: str
    request_timeout_sec: float = Field(gt=0)


class Power(Model):
    backend: Literal["noop", "uhubctl"]
    hub_location: str = ""


class Hardware(Model):
    serial_port: str
    cameras: list[CameraDescriptor]
    power: Power


class Telemetry(Model):
    power_poll_interval_sec: float = Field(gt=0)


class Rack(Model):
    driver: Literal["mock", "virtual", "hardware"]
    machine_config: Path
    phones_config: Path
    profiles_dir: Path
    default_profile: str = Field(pattern=r"^[\w-]+$")
    virtual: Virtual | None = None
    hardware: Hardware | None = None
    telemetry: Telemetry


class GatewayConfig(Model):
    server: Server
    racks: dict[str, Rack] = Field(min_length=1)


def find_config(config: Path | None = None, preset: str | None = None) -> Path:
    if config is not None:
        return config.resolve()
    if preset is not None:
        if not re.fullmatch(r"[\w-]+", preset):
            raise GatewayError("INVALID_CONFIG", f"Invalid preset name: {preset!r}")
        relative = Path("config", "presets", f"{preset}.yaml")
    else:
        env_path = os.getenv("LOOM_GATEWAY_CONFIG")
        if env_path:
            return Path(env_path).resolve()
        relative = Path("config/gateway.yaml")

    cwd = Path.cwd()
    for directory in (cwd, *cwd.parents):
        candidate = directory / relative
        if candidate.is_file():
            return candidate
    raise GatewayError("INVALID_CONFIG", f"Could not find {relative} from {cwd}")


def load_config(path: str | Path) -> GatewayConfig:
    path = Path(path).resolve()
    try:
        config = GatewayConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf8")))
        for rack in config.racks.values():
            if rack.driver != "mock" and getattr(rack, rack.driver) is None:
                raise ValueError(f"missing {rack.driver} configuration")
            for field in ("machine_config", "phones_config", "profiles_dir"):
                entry = Path(getattr(rack, field))
                base = path.parent.parent if entry.parts[:1] == (path.parent.name,) else path.parent
                setattr(rack, field, (base / entry).resolve())
            load_machine(rack.machine_config)
            load_phones(rack.phones_config)
            load_profile(rack.profiles_dir / f"{rack.default_profile}.yaml")
        return config
    except (OSError, ValueError, TypeError, yaml.YAMLError) as exc:
        raise GatewayError("INVALID_CONFIG", str(exc)) from exc
