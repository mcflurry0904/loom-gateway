"""Four point projective calibration without a vision library."""

import numpy as np
from numpy.typing import NDArray

from loom_gateway.motion.config import PhoneConfig, PhonesConfig


class CalibrationError(ValueError):
    """Invalid or singular calibration."""


def _is_convex(points: list[tuple[float, float]]) -> bool:
    corners = np.asarray(points, dtype=np.float64)
    dx, dy = (np.roll(corners, -1, axis=0) - corners).T
    turns = dx * np.roll(dy, -1) - dy * np.roll(dx, -1)
    return bool(np.all(turns > 0) or np.all(turns < 0))


def _normalize_points(
    points: list[tuple[float, float]],
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Return Hartley-normalized points and their homogeneous transform."""
    coords = np.asarray(points, dtype=np.float64)
    center = coords.mean(axis=0)
    centered = coords - center
    mean_distance = np.linalg.norm(centered, axis=1).mean()
    if not np.isfinite(mean_distance) or mean_distance == 0:
        raise CalibrationError("degenerate calibration points")
    scale = np.sqrt(2.0) / mean_distance
    transform = np.asarray(
        [
            [scale, 0, -scale * center[0]],
            [0, scale, -scale * center[1]],
            [0, 0, 1],
        ],
        dtype=np.float64,
    )
    return centered * scale, transform


def _homography(
    source: list[tuple[float, float]], target: list[tuple[float, float]]
) -> NDArray[np.float64]:
    src, src_transform = _normalize_points(source)
    dst, dst_transform = _normalize_points(target)
    rows: list[list[float]] = []
    values: list[float] = []
    for (u, v), (x, y) in zip(src, dst, strict=True):
        rows.extend(([u, v, 1, 0, 0, 0, -u * x, -v * x], [0, 0, 0, u, v, 1, -u * y, -v * y]))
        values.extend((x, y))
    matrix = np.asarray(rows, dtype=np.float64)
    try:
        condition = np.linalg.cond(matrix)
        if not np.isfinite(condition) or condition > 1e8:
            raise CalibrationError("singular or ill-conditioned calibration")
        vector = np.linalg.solve(matrix, np.asarray(values, dtype=np.float64))
        normalized = np.append(vector, 1.0).reshape(3, 3)
        # H = inv(T_dst) @ H_normalized @ T_src.
        homography = np.linalg.solve(dst_transform, normalized @ src_transform)
    except np.linalg.LinAlgError as exc:
        raise CalibrationError("singular calibration") from exc
    if homography[2, 2] == 0 or not np.isfinite(homography).all():
        raise CalibrationError("invalid homography")
    return np.asarray(homography / homography[2, 2], dtype=np.float64)


def _project(
    matrices: dict[str, NDArray[np.float64]], phone_id: str, point: tuple[float, float]
) -> tuple[float, float]:
    matrix = matrices.get(phone_id)
    if matrix is None:
        raise CalibrationError(f"unknown phone: {phone_id}")
    result = matrix @ np.asarray([*point, 1.0], dtype=np.float64)
    if abs(result[2]) < 1e-12:
        raise CalibrationError("point projects to infinity")
    return float(result[0] / result[2]), float(result[1] / result[2])


class CoordinateMapper:
    def __init__(self, phones: PhonesConfig):
        self.phones = phones.phones
        self.matrices: dict[str, NDArray[np.float64]] = {}
        self.inverses: dict[str, NDArray[np.float64]] = {}
        for phone_id, phone in self.phones.items():
            points = phone.calibration_points
            if not _is_convex(points.pixel) or not _is_convex(points.physical_mm):
                raise CalibrationError(f"calibration for {phone_id} must be strictly convex")
            matrix = _homography(points.pixel, points.physical_mm)
            try:
                inverse = np.linalg.inv(matrix)
            except np.linalg.LinAlgError as exc:
                raise CalibrationError(f"singular calibration for {phone_id}") from exc
            self.matrices[phone_id] = matrix
            self.inverses[phone_id] = np.asarray(inverse, dtype=np.float64)

    def pixel_to_mm(self, phone_id: str, pixel: tuple[float, float]) -> tuple[float, float]:
        return _project(self.matrices, phone_id, pixel)

    def mm_to_pixel(self, phone_id: str, mm: tuple[float, float]) -> tuple[float, float]:
        return _project(self.inverses, phone_id, mm)

    def is_inside_phone_safe_zone(self, phone_id: str, x_mm: float, y_mm: float) -> bool:
        u, v = self.mm_to_pixel(phone_id, (x_mm, y_mm))
        phone: PhoneConfig = self.phones[phone_id]
        width, height = phone.screen_resolution
        if not (0 <= u <= width and 0 <= v <= height):
            return False
        margin = phone.safe_margin_mm
        if margin == 0:
            return True
        point = np.asarray([x_mm, y_mm], dtype=np.float64)
        corners = [np.asarray(p, dtype=np.float64) for p in phone.calibration_points.physical_mm]
        for start, end in zip(corners, corners[1:] + corners[:1], strict=True):
            edge = end - start
            offset = point - start
            distance = abs(float(edge[0] * offset[1] - edge[1] * offset[0])) / float(
                np.linalg.norm(edge)
            )
            if distance < margin - 1e-9:
                return False
        return True
