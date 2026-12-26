"""Two-dimensional motion plan rendering."""

from pathlib import Path

import numpy as np

from loom_gateway.motion.config import MachineConfig, PhonesConfig
from loom_gateway.motion.models import MotionPlan


def render_trajectory(
    plan: MotionPlan, machine: MachineConfig, phones: PhonesConfig, output: str | Path
) -> Path:
    """Render a validated plan to a PNG file."""
    from matplotlib.collections import LineCollection
    from matplotlib.figure import Figure
    from matplotlib.patches import Polygon, Rectangle

    figure = Figure(figsize=(8, 8))
    axis = figure.subplots()
    area = machine.machine.work_area_mm
    axis.add_patch(
        Rectangle(
            (area.x_min, area.y_min),
            area.x_max - area.x_min,
            area.y_max - area.y_min,
            fill=False,
            color="black",
        )
    )
    for phone_id, phone in phones.phones.items():
        corners = phone.calibration_points.physical_mm
        axis.add_patch(Polygon(corners, fill=False, edgecolor="steelblue", linewidth=2))
        center = np.mean(np.asarray(corners), axis=0)
        axis.text(center[0], center[1], phone_id, ha="center", va="center", alpha=0.5)
    current: tuple[float, float] | None = None
    down = False
    dragged = False
    drag: list[tuple[tuple[float, float], tuple[float, float]]] = []
    speeds: list[float] = []
    taps: list[tuple[float, float]] = []
    for segment in plan.segments:
        target = segment.target_xy_mm
        if segment.kind == "rapid" and target is not None:
            if current is not None:
                axis.plot(
                    [current[0], target[0]],
                    [current[1], target[1]],
                    linestyle="--",
                    color="gray",
                    linewidth=1,
                )
            current = target
        elif segment.kind == "z_down":
            down = True
            dragged = False
        elif segment.kind == "linear" and target is not None:
            if down and current is not None:
                drag.append((current, target))
                speeds.append(segment.feedrate_mm_min or 0)
                dragged = True
            current = target
        elif segment.kind == "z_up":
            if down and current is not None and not dragged:
                taps.append(current)
            down = False
    if drag:
        collection = LineCollection(drag, array=np.asarray(speeds), cmap="plasma", linewidth=2.5)
        axis.add_collection(collection)
        figure.colorbar(collection, ax=axis, label="Feedrate (mm/min)")
    if taps:
        tap_x, tap_y = zip(*taps, strict=True)
        axis.scatter(tap_x, tap_y, color="crimson", s=28, zorder=5, label="Tap")
        axis.legend()
    axis.set(
        xlim=(area.x_min, area.x_max),
        ylim=(area.y_min, area.y_max),
        xlabel="X (mm)",
        ylabel="Y (mm)",
        title="Loom motion trajectory",
    )
    axis.set_aspect("equal")
    axis.grid(alpha=0.2)
    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output_path, dpi=140, bbox_inches="tight")
    return output_path
