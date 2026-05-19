"""audit subcommand. Lands in a later phase."""
from __future__ import annotations

import typer

app = typer.Typer(help="audit subcommand.")


@app.callback(invoke_without_command=True)
def main() -> None:
    typer.echo("audit: not yet implemented")
