from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from .app import create_app
from .config import find_config, load_config
from .errors import GatewayError
from .motion.cli import app as motion_app

Preset = Annotated[str | None, typer.Option("--preset", "-p")]
app = typer.Typer()
app.add_typer(motion_app, name="motion", help="Preview G-code or render a 2D trajectory.")


@app.command()
def validate_config(config: Path | None = None, preset: Preset = None) -> None:
    try:
        settings = load_config(find_config(config, preset))
    except GatewayError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"OK: {len(settings.racks)} rack(s)")


@app.command()
def serve(
    config: Path | None = None,
    preset: Preset = None,
    host: str | None = None,
    port: int | None = None,
) -> None:
    try:
        path = find_config(config, preset)
        server = load_config(path).server
    except GatewayError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    uvicorn.run(
        create_app(path),
        host=host or server.host,
        port=port or server.port,
        log_level=server.log_level.lower(),
        workers=1,
    )
