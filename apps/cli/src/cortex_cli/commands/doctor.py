"""cortex doctor — delegates to the cortex_doctor package.

Wave-R shipped a fully-featured diagnostics package at
``packages/doctor/``. This typer subcommand is a thin wrapper that
forwards all arguments straight through, so users can invoke it
either as ``cortex doctor`` (typer) or ``cortex-doctor`` (the
package's standalone entrypoint) and get the same behavior.
"""
from __future__ import annotations

import sys

import typer

from cortex_doctor.cli import main as doctor_main


app = typer.Typer(
    help="Local diagnostics (delegates to the cortex-doctor package).",
    add_completion=False,
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)


@app.callback(invoke_without_command=True)
def main(ctx: typer.Context) -> None:
    """Forward ``ctx.args`` (everything after ``cortex doctor``) to
    ``cortex_doctor.cli.main``. Exits with the doctor's exit code so
    CI gates work the same whether invoked through typer or directly.
    """
    raise SystemExit(doctor_main(ctx.args))
