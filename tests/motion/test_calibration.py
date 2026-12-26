from math import dist
from pathlib import Path

import numpy as np
import pytest

from loom_gateway.motion.calibration import CalibrationError, CoordinateMapper
from loom_gateway.motion.config import PhonesConfig, load_phones

PHONES = Path(__file__).resolve().parents[2] / "config/phones.yaml"


def test_corners_and_safe_zone() -> None:
    phones = load_phones(PHONES)
    mapper = CoordinateMapper(phones)
    phone = phones.phones["phone_01"]
    for pixel, mm in zip(
        phone.calibration_points.pixel, phone.calibration_points.physical_mm, strict=True
    ):
        assert np.allclose(mapper.pixel_to_mm("phone_01", pixel), mm, atol=1e-6)
        assert np.allclose(mapper.mm_to_pixel("phone_01", mm), pixel, atol=1e-6)
    assert mapper.is_inside_phone_safe_zone("phone_01", 55, 90)
    assert not mapper.is_inside_phone_safe_zone("phone_01", 21, 90)


def test_perspective_and_singular() -> None:
    pixel = [(0.0, 0.0), (100.0, 0.0), (100.0, 200.0), (0.0, 200.0)]
    physical = [(20.0, 20.0), (95.0, 25.0), (90.0, 175.0), (15.0, 180.0)]
    raw = {
        "phones": {
            "p": {
                "screen_resolution": (100, 200),
                "calibration_points": {"pixel": pixel, "physical_mm": physical},
                "safe_margin_mm": 1.0,
            }
        }
    }
    mapper = CoordinateMapper(PhonesConfig.model_validate(raw))
    point = (43.0, 71.0)
    assert np.allclose(mapper.mm_to_pixel("p", mapper.pixel_to_mm("p", point)), point)
    raw["phones"]["p"]["calibration_points"]["physical_mm"] = [
        (0.0, 0.0),
        (1.0, 1.0),
        (2.0, 2.0),
        (3.0, 3.0),
    ]
    with pytest.raises(CalibrationError):
        CoordinateMapper(PhonesConfig.model_validate(raw))


@pytest.mark.parametrize("x,y", [(320.0, 240.0), (32000.0, 24000.0)])
def test_high_resolution_calibration_at_large_offsets(x: float, y: float) -> None:
    pixel = [(0.0, 0.0), (1206.0, 0.0), (1206.0, 2622.0), (0.0, 2622.0)]
    physical = [(x, y), (x + 72, y), (x + 72, y + 150), (x, y + 150)]
    phones = PhonesConfig.model_validate(
        {
            "phones": {
                "p": {
                    "screen_resolution": (1206, 2622),
                    "calibration_points": {"pixel": pixel, "physical_mm": physical},
                    "safe_margin_mm": 1.0,
                }
            }
        }
    )
    mapper = CoordinateMapper(phones)
    for px, mm in zip(pixel, physical, strict=True):
        assert dist(mapper.pixel_to_mm("p", px), mm) < 1e-6
        assert dist(mapper.mm_to_pixel("p", mm), px) < 1e-6
    assert dist(mapper.pixel_to_mm("p", (603.0, 1311.0)), (x + 36, y + 75)) < 1e-6


@pytest.mark.parametrize("space", ["pixel", "physical_mm"])
@pytest.mark.parametrize(
    "corners",
    [
        [(0.0, 0.0), (2.0, 2.0), (2.0, 0.0), (0.0, 2.0)],  # crossed
        [(0.0, 0.0), (2.0, 0.0), (0.5, 0.5), (0.0, 2.0)],  # concave
        [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (0.0, 2.0)],  # one flat corner
    ],
)
def test_nonconvex_calibration_rejected(space: str, corners: list[tuple[float, float]]) -> None:
    raw = load_phones(PHONES).model_dump()
    raw["phones"]["phone_01"]["calibration_points"][space] = corners
    with pytest.raises(CalibrationError):
        CoordinateMapper(PhonesConfig.model_validate(raw))


def test_ill_conditioned_convex_calibration_rejected() -> None:
    phones = load_phones(PHONES)
    phones.phones["phone_01"].calibration_points.physical_mm = [
        (0.0, 0.0),
        (1e-10, 0.0),
        (1e-10, 1.0),
        (0.0, 1.0),
    ]
    with pytest.raises(CalibrationError, match="ill-conditioned"):
        CoordinateMapper(phones)


def test_inverse_failure_raises_calibration_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def singular(matrix: object) -> None:
        raise np.linalg.LinAlgError("singular matrix")

    monkeypatch.setattr(np.linalg, "inv", singular)
    with pytest.raises(CalibrationError) as caught:
        CoordinateMapper(load_phones(PHONES))
    assert isinstance(caught.value.__cause__, np.linalg.LinAlgError)


def test_unknown_phone_raises_calibration_error() -> None:
    mapper = CoordinateMapper(load_phones(PHONES))
    with pytest.raises(CalibrationError, match="missing"):
        mapper.pixel_to_mm("missing", (1.0, 2.0))
    with pytest.raises(CalibrationError, match="missing"):
        mapper.mm_to_pixel("missing", (1.0, 2.0))
    with pytest.raises(CalibrationError, match="missing"):
        mapper.is_inside_phone_safe_zone("missing", 1.0, 2.0)
