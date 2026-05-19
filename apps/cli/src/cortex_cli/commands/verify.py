"""cortex verify — runs the verify pipeline from the command line."""
from __future__ import annotations

import json
from pathlib import Path

import typer
from rich import print as rprint

app = typer.Typer(help="Run the verify pipeline locally.")


@app.callback(invoke_without_command=True)
def verify_cmd(
    text: str = typer.Argument(..., help="Requirement text to verify."),
    product: list[str] = typer.Option(..., "--product", "-p",
                                      help="Product ID in scope (repeatable)."),
    language: str = typer.Option("en", "--lang", "-l", help="Locale: en or pl."),
    json_out: bool = typer.Option(False, "--json", help="Print JSON of AnalysisResult."),
    markdown_out: Path = typer.Option(
        None, "--md", help="Write Markdown export to a file.",
    ),
) -> None:
    """Run verify pipeline locally (no HTTP)."""
    from cortex_api.config import get_settings
    from cortex_api.state import AppState

    settings = get_settings()
    state = AppState(settings)
    out = state.verify_engine.verify(
        input_text=text, language=language, product_scope=product,
    )
    if json_out:
        rprint(json.dumps(out.result.model_dump(mode="json"),
                          indent=2, default=str))
    else:
        rprint(out.answer_text)
    if markdown_out is not None:
        markdown_out.write_text(out.markdown, encoding="utf-8")
        rprint(f"[green]wrote markdown to {markdown_out}[/green]")
