from pathlib import Path

import pytest

from loom_gateway.config import load_config
from loom_gateway.errors import GatewayError
from loom_gateway.schemas import Action


def test_config(tmp_path):
    path = Path("config/gateway.yaml")
    assert load_config(path).racks["rack_01"].phones_config.is_file()
    invalid = tmp_path / "invalid.yaml"
    invalid.write_text(
        path.read_text(encoding="utf8").replace('"mock"', '"unknown"'), encoding="utf8"
    )
    with pytest.raises(GatewayError, match="driver"):
        load_config(invalid)


@pytest.mark.parametrize(
    "intent",
    [
        {"type": "tap", "phone_id": "p", "pixel_xy": [1, 2]},
        {"type": "swipe", "phone_id": "p", "start_px": [1, 2], "end_px": [2, 3]},
        {"type": "move", "target_mm": [2, 3]},
    ],
)
def test_intents(intent):
    assert Action.model_validate({"intent": intent}).intent.type == intent["type"]
