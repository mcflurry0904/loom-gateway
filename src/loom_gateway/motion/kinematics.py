"""Humanized tap and swipe plan generation."""

import math

import numpy as np
from numpy.typing import NDArray

from loom_gateway.motion.calibration import CoordinateMapper
from loom_gateway.motion.config import Feedrates, Profile
from loom_gateway.motion.models import MotionPlan, MotionSegment, SwipeIntent, TapIntent


class KinematicsEngine:
    def __init__(
        self,
        mapper: CoordinateMapper,
        profile: Profile,
        feedrates: Feedrates,
        rng: np.random.Generator,
    ):
        self.mapper = mapper
        self.profile = profile
        self.feedrates = feedrates
        self.rng = rng

    def _jitter(self, sigma: float, radius: float) -> NDArray[np.float64]:
        for _ in range(1000):
            offset = np.asarray(self.rng.normal(0, sigma, 2), dtype=np.float64)
            if np.linalg.norm(offset) <= radius:
                return offset
        raise ValueError("could not sample bounded jitter")

    def tap(self, intent: TapIntent) -> MotionPlan:
        cfg = self.profile.tap
        center = np.asarray(self.mapper.pixel_to_mm(intent.phone_id, intent.pixel_xy))
        raw_safe = self.mapper.is_inside_phone_safe_zone(intent.phone_id, *center)
        point: tuple[float, float] | None = None
        for _ in range(1000 if raw_safe else 1):
            candidate = (
                center + self._jitter(cfg.jitter_sigma_mm, cfg.jitter_max_radius_mm)
                if raw_safe
                else center
            )
            xy = (float(candidate[0]), float(candidate[1]))
            if raw_safe and not self.mapper.is_inside_phone_safe_zone(intent.phone_id, *xy):
                continue
            if raw_safe and intent.bbox_px is not None:
                u, v = self.mapper.mm_to_pixel(intent.phone_id, xy)
                left, top, right, bottom = intent.bbox_px
                if not (left <= u <= right and top <= v <= bottom):
                    continue
            point = xy
            break
        if point is None:
            raise ValueError("tap bbox cannot contain a sampled point")
        dwell = intent.dwell_ms
        if dwell is None:
            dwell = float(
                np.clip(
                    self.rng.normal(cfg.dwell_mean_ms, cfg.dwell_std_ms),
                    cfg.dwell_min_ms,
                    cfg.dwell_max_ms,
                )
            )
        segments = [
            MotionSegment(
                kind="rapid", target_xy_mm=point, duration_ms=0, phone_id=intent.phone_id
            ),
            MotionSegment(kind="z_down", duration_ms=0, phone_id=intent.phone_id),
            MotionSegment(kind="dwell", duration_ms=dwell, phone_id=intent.phone_id),
            MotionSegment(kind="z_up", duration_ms=0, phone_id=intent.phone_id),
        ]
        return MotionPlan(segments=segments, estimated_total_ms=dwell)

    def swipe(self, intent: SwipeIntent) -> MotionPlan:
        cfg = self.profile.swipe
        raw_start = np.asarray(self.mapper.pixel_to_mm(intent.phone_id, intent.start_px))
        raw_end = np.asarray(self.mapper.pixel_to_mm(intent.phone_id, intent.end_px))
        raw_safe = all(
            self.mapper.is_inside_phone_safe_zone(intent.phone_id, *point)
            for point in (raw_start, raw_end)
        )
        if not raw_safe:
            start_xy = (float(raw_start[0]), float(raw_start[1]))
            end_xy = (float(raw_end[0]), float(raw_end[1]))
            segments = [
                MotionSegment(
                    kind="rapid", target_xy_mm=start_xy, duration_ms=0, phone_id=intent.phone_id
                ),
                MotionSegment(kind="z_down", duration_ms=0, phone_id=intent.phone_id),
                MotionSegment(
                    kind="linear",
                    target_xy_mm=end_xy,
                    feedrate_mm_min=self.feedrates.swipe_min,
                    duration_ms=0,
                    phone_id=intent.phone_id,
                ),
                MotionSegment(kind="z_up", duration_ms=0, phone_id=intent.phone_id),
            ]
            return MotionPlan(segments=segments, estimated_total_ms=0)
        points: NDArray[np.float64] | None = None
        for _ in range(1000):
            start = raw_start + self._jitter(
                cfg.endpoint_jitter_sigma_mm, cfg.endpoint_jitter_max_mm
            )
            end = raw_end + self._jitter(cfg.endpoint_jitter_sigma_mm, cfg.endpoint_jitter_max_mm)
            direction = end - start
            length = float(np.linalg.norm(direction))
            if length < 1e-6:
                continue
            normal = np.asarray([-direction[1], direction[0]]) / length
            curvature = float(
                np.clip(
                    self.rng.normal(cfg.curvature_mean, cfg.curvature_std),
                    -cfg.curvature_max,
                    cfg.curvature_max,
                )
            )
            p1 = (
                start + float(self.rng.uniform(0.25, 0.4)) * direction + curvature * length * normal
            )
            p2 = (
                start + float(self.rng.uniform(0.6, 0.75)) * direction + curvature * length * normal
            )
            count = int(
                np.clip(
                    math.floor(length / cfg.segment_step_mm), cfg.min_segments, cfg.max_segments
                )
            )
            t = np.linspace(0, 1, count + 1)
            candidate = np.asarray(
                [
                    (1 - s) ** 3 * start
                    + 3 * (1 - s) ** 2 * s * p1
                    + 3 * (1 - s) * s**2 * p2
                    + s**3 * end
                    for s in t
                ]
            )
            if all(
                self.mapper.is_inside_phone_safe_zone(intent.phone_id, *point)
                for point in candidate
            ):
                points = candidate
                break
        if points is None:
            raise ValueError("could not sample a swipe inside phone safe zone")
        distances = np.linalg.norm(np.diff(points, axis=0), axis=1)
        shape = np.sin(math.pi * (t[:-1] + t[1:]) / 2) ** 0.8
        duration = cfg.default_duration_ms if intent.duration_ms is None else intent.duration_ms
        start_dwell = float(self.rng.uniform(*cfg.start_dwell_range_ms))
        end_dwell = float(self.rng.uniform(*cfg.end_dwell_range_ms))
        motion_ms = duration - start_dwell - end_dwell
        if motion_ms <= 0:
            raise ValueError("swipe duration too short")
        low, high = self.feedrates.swipe_min, self.feedrates.swipe_max

        def elapsed(peak: float) -> float:
            speeds = low + (peak - low) * shape
            return float(np.sum(distances / speeds * 60_000))

        fastest, slowest = elapsed(high), elapsed(low)
        if intent.duration_ms is None:
            motion_ms = float(np.clip(motion_ms, fastest, slowest))
        elif not fastest <= motion_ms <= slowest:
            raise ValueError("swipe duration outside configured speed range")
        left, right = low, high
        for _ in range(50):
            middle = (left + right) / 2
            if elapsed(middle) > motion_ms:
                left = middle
            else:
                right = middle
        speeds = low + (right - low) * shape
        segments = [
            MotionSegment(
                kind="rapid",
                target_xy_mm=(float(start[0]), float(start[1])),
                duration_ms=0,
                phone_id=intent.phone_id,
            ),
            MotionSegment(kind="z_down", duration_ms=0, phone_id=intent.phone_id),
            MotionSegment(kind="dwell", duration_ms=start_dwell, phone_id=intent.phone_id),
        ]
        for point, distance, speed in zip(points[1:], distances, speeds, strict=True):
            segments.append(
                MotionSegment(
                    kind="linear",
                    target_xy_mm=(float(point[0]), float(point[1])),
                    feedrate_mm_min=float(speed),
                    duration_ms=float(distance / speed * 60_000),
                    phone_id=intent.phone_id,
                )
            )
        segments.extend(
            [
                MotionSegment(kind="dwell", duration_ms=end_dwell, phone_id=intent.phone_id),
                MotionSegment(kind="z_up", duration_ms=0, phone_id=intent.phone_id),
            ]
        )
        return MotionPlan(
            segments=segments, estimated_total_ms=sum(s.duration_ms for s in segments)
        )
