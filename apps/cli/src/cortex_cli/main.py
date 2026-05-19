"""Typer entry point. Subcommands land in later phases."""
from __future__ import annotations

import typer

from cortex_cli.commands import audit as audit_cmd
from cortex_cli.commands import doctor as doctor_cmd
from cortex_cli.commands import index as index_cmd
from cortex_cli.commands import sync as sync_cmd
from cortex_cli.commands import verify as verify_cmd

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Cortex Presales CLI.")
app.add_typer(doctor_cmd.app, name="doctor")
app.add_typer(verify_cmd.app, name="verify")
app.add_typer(index_cmd.app,  name="index")
app.add_typer(sync_cmd.app,   name="sync")
app.add_typer(audit_cmd.app,  name="audit")


if __name__ == "__main__":
    app()
