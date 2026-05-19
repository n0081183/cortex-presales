"""index subcommand. Lands in a later phase."""
from __future__ import annotations

import typer

app = typer.Typer(help="index subcommand.")


@app.callback(invoke_without_command=True)
def main() -> None:
    typer.echo("index: not yet implemented")
