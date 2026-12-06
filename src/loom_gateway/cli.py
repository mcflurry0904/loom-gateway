from pathlib import Path

import typer
import uvicorn

from .app import create_app
from .config import load_config
from .errors import GatewayError

DEFAULT_CONFIG = Path("config/gateway.yaml")
app = typer.Typer()


@app.command()
def validate_config(config: Path = DEFAULT_CONFIG) -> None:
    try:
        settings = load_config(config)
    except GatewayError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"OK: {len(settings.racks)} rack(s)")


@app.command()
def serve(
    config: Path = DEFAULT_CONFIG,
    host: str | None = None,
    port: int | None = None,
) -> None:
    server = load_config(config).server
    uvicorn.run(
        create_app(config),
        host=host or server.host,
        port=port or server.port,
        log_level=server.log_level.lower(),
        workers=1,
    )
