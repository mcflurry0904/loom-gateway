"""Command-line dry-run and trajectory simulation."""

from pathlib import Path
from typing import Annotated

import numpy as np
import typer

from loom_gateway.motion.config import PhonesConfig, load_machine, load_phones, load_profile
from loom_gateway.motion.models import ActionIntent, SwipeIntent, TapIntent
from loom_gateway.motion.pipeline import MotionController
from loom_gateway.motion.transport.mock import MockSerialTransport

app = typer.Typer()


def _demo_intents(phones: PhonesConfig) -> list[ActionIntent]:
    intents: list[ActionIntent] = []
    for phone_id, phone in phones.phones.items():
        width, height = phone.screen_resolution
        for _ in range(12):
            intents.append(
                TapIntent(
                    phone_id=phone_id,
                    pixel_xy=(width * 0.5, height / 3),
                    bbox_px=(width * 0.435, height * 0.30, width * 0.565, height * 0.37),
                )
            )
        intents.append(
            SwipeIntent(
                phone_id=phone_id,
                start_px=(width * 0.32, height * 0.42),
                end_px=(width * 0.70, height * 0.71),
            )
        )
    return intents


def _controller(machine: Path, phones: PhonesConfig, profile: Path, seed: int) -> MotionController:
    return MotionController(
        load_machine(machine),
        phones,
        load_profile(profile),
        MockSerialTransport(),
        np.random.default_rng(seed),
    )


@app.command("dry-run")
def dry_run(
    action: Annotated[str | None, typer.Option()] = None,
    phone: Annotated[str | None, typer.Option()] = None,
    u: Annotated[float | None, typer.Option()] = None,
    v: Annotated[float | None, typer.Option()] = None,
    end_u: Annotated[float | None, typer.Option()] = None,
    end_v: Annotated[float | None, typer.Option()] = None,
    machine: Annotated[Path, typer.Option()] = Path("config/machine.yaml"),
    phones: Annotated[Path, typer.Option()] = Path("config/phones.yaml"),
    profile: Annotated[Path, typer.Option()] = Path("config/profiles/human_default.yaml"),
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    devices = load_phones(phones)
    controller = _controller(machine, devices, profile, seed)
    intents: list[ActionIntent]
    if action is None:
        intents = _demo_intents(devices)
    elif phone is None or u is None or v is None:
        raise typer.BadParameter("--phone, --u and --v are required for an action")
    elif action == "tap":
        intents = [TapIntent(phone_id=phone, pixel_xy=(u, v))]
    elif action == "swipe":
        if end_u is None or end_v is None:
            raise typer.BadParameter("--end-u and --end-v are required for swipe")
        intents = [SwipeIntent(phone_id=phone, start_px=(u, v), end_px=(end_u, end_v))]
    else:
        raise typer.BadParameter("--action must be tap or swipe")
    for line in controller.compile(intents).lines:
        typer.echo(line)


@app.command()
def simulate(
    machine: Annotated[Path, typer.Option()],
    phones: Annotated[Path, typer.Option()],
    output: Annotated[Path, typer.Option()],
    profile: Annotated[Path, typer.Option()] = Path("config/profiles/human_default.yaml"),
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    from loom_gateway.motion.simulator.visualizer import render_trajectory

    devices = load_phones(phones)
    controller = _controller(machine, devices, profile, seed)
    plan = controller.plan(_demo_intents(devices))
    controller.guard.validate(plan)
    try:
        render_trajectory(plan, controller.machine, devices, output)
    except ModuleNotFoundError as exc:
        if (exc.name or "").partition(".")[0] != "matplotlib":
            raise
        typer.echo("Simulation requires Matplotlib. Install loom-gateway[sim].", err=True)
        raise typer.Exit(1) from exc
    typer.echo(str(output))
