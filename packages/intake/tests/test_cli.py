"""Tests for the BATCH mode CLI.

The CLI is the preview/edit interface in v1: extract → list → preview
→ edit → run → export. This file drives every subcommand against
generated fixtures and asserts the side effects land on disk via
`BatchStore`.

The `run` subcommand is exercised in `test_batch_e2e.py` against a
real in-memory VerifyEngine; here we cover the non-verify subcommands
which the CLI alone is responsible for.
"""
from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from cortex_intake.cli import main
from cortex_intake.persistence import BatchStore


def _run_cli(*argv: str) -> tuple[int, str]:
    """Invoke main with argv; return (exit_code, captured_stdout)."""
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main(list(argv))
    return code, buf.getvalue()


def test_cli_extract_creates_batch_with_summary(
    rfp_docx: Path, tmp_path: Path,
):
    store_path = tmp_path / "store.sqlite"
    code, out = _run_cli(
        "--store", str(store_path),
        "extract", str(rfp_docx), "--language", "en",
    )
    assert code == 0, out
    # Summary lines.
    assert "batch_id:" in out
    assert "blocks:" in out
    assert "requirements:" in out
    # Per-classification breakdown.
    assert "technical" in out or "non_technical" in out
    # Batch was actually written to disk.
    with BatchStore.open(store_path) as store:
        batches = store.list_batches()
        assert len(batches) == 1
        assert batches[0].status == "extracted"
        assert batches[0].source_format == "docx"


def test_cli_extract_rejects_unknown_extension(tmp_path: Path):
    f = tmp_path / "not_a_real_format.xyz"
    f.write_text("garbage")
    code, _ = _run_cli("--store", str(tmp_path / "s.sqlite"),
                       "extract", str(f))
    assert code == 2


def test_cli_extract_handles_missing_file(tmp_path: Path):
    code, _ = _run_cli("--store", str(tmp_path / "s.sqlite"),
                       "extract", str(tmp_path / "nope.docx"))
    assert code == 2


def test_cli_list_shows_batches(rfp_docx: Path, tmp_path: Path):
    store_path = tmp_path / "store.sqlite"
    _run_cli("--store", str(store_path),
             "extract", str(rfp_docx))
    code, out = _run_cli("--store", str(store_path), "list")
    assert code == 0
    # batch_id present in listing.
    assert "batch_" in out
    assert "extracted" in out
    assert rfp_docx.name in out


def test_cli_preview_emits_human_table(rfp_docx: Path, tmp_path: Path):
    store_path = tmp_path / "store.sqlite"
    _, extract_out = _run_cli(
        "--store", str(store_path), "extract", str(rfp_docx),
    )
    batch_id = next(line.split()[-1] for line in extract_out.splitlines()
                    if line.startswith("batch_id:"))
    code, out = _run_cli("--store", str(store_path), "preview", batch_id)
    assert code == 0
    assert batch_id in out
    # Classification markers appear in human view.
    assert "[T]" in out or "[N]" in out or "[M]" in out


def test_cli_preview_json_mode_is_parseable(rfp_docx: Path, tmp_path: Path):
    store_path = tmp_path / "store.sqlite"
    _, extract_out = _run_cli(
        "--store", str(store_path), "extract", str(rfp_docx),
    )
    batch_id = next(line.split()[-1] for line in extract_out.splitlines()
                    if line.startswith("batch_id:"))
    code, out = _run_cli(
        "--store", str(store_path), "preview", batch_id, "--json",
    )
    assert code == 0
    payload = json.loads(out)
    assert payload["batch_id"] == batch_id
    assert isinstance(payload["requirements"], list)
    assert len(payload["requirements"]) > 0
    # Every requirement carries its source location for traceability.
    for r in payload["requirements"]:
        assert "source" in r
        assert "paragraph_index" in r["source"]


def test_cli_edit_text_marks_user_edited(rfp_docx: Path, tmp_path: Path):
    store_path = tmp_path / "store.sqlite"
    _, extract_out = _run_cli(
        "--store", str(store_path), "extract", str(rfp_docx),
    )
    batch_id = next(line.split()[-1] for line in extract_out.splitlines()
                    if line.startswith("batch_id:"))
    with BatchStore.open(store_path) as store:
        target = store.list_requirements(
            batch_id, classification="technical",
        )[0]
    code, out = _run_cli(
        "--store", str(store_path),
        "edit", target.requirement_id,
        "--text", "Cortex XSIAM shall natively support UEBA.",
    )
    assert code == 0
    assert "updated text" in out
    with BatchStore.open(store_path) as store:
        edited = store.get_requirement(target.requirement_id)
        assert edited is not None
        assert edited.text == "Cortex XSIAM shall natively support UEBA."
        assert edited.user_edited is True


def test_cli_edit_exclude_round_trip(rfp_docx: Path, tmp_path: Path):
    store_path = tmp_path / "store.sqlite"
    _, extract_out = _run_cli(
        "--store", str(store_path), "extract", str(rfp_docx),
    )
    batch_id = next(line.split()[-1] for line in extract_out.splitlines()
                    if line.startswith("batch_id:"))
    with BatchStore.open(store_path) as store:
        target = store.list_requirements(batch_id)[0]

    code, _ = _run_cli(
        "--store", str(store_path),
        "edit", target.requirement_id, "--exclude",
    )
    assert code == 0
    with BatchStore.open(store_path) as store:
        assert store.get_requirement(target.requirement_id).user_excluded is True

    # Round-trip back to include.
    code, _ = _run_cli(
        "--store", str(store_path),
        "edit", target.requirement_id, "--include",
    )
    assert code == 0
    with BatchStore.open(store_path) as store:
        assert store.get_requirement(target.requirement_id).user_excluded is False


def test_cli_edit_classification_persists(rfp_docx: Path, tmp_path: Path):
    store_path = tmp_path / "store.sqlite"
    _, extract_out = _run_cli(
        "--store", str(store_path), "extract", str(rfp_docx),
    )
    batch_id = next(line.split()[-1] for line in extract_out.splitlines()
                    if line.startswith("batch_id:"))
    with BatchStore.open(store_path) as store:
        non_tech = store.list_requirements(
            batch_id, classification="non_technical",
        )
        assert non_tech, "fixture should yield ≥1 non_technical requirement"
        target = non_tech[0]

    code, out = _run_cli(
        "--store", str(store_path),
        "edit", target.requirement_id,
        "--classification", "technical",
    )
    assert code == 0
    assert "technical" in out

    with BatchStore.open(store_path) as store:
        promoted = store.get_requirement(target.requirement_id)
        assert promoted is not None
        assert promoted.classification == "technical"
        assert promoted.user_edited is True


def test_cli_edit_with_no_changes_returns_error(
    rfp_docx: Path, tmp_path: Path,
):
    """`edit` without --text / --classification / --exclude / --include
    is user error — return non-zero rather than no-op silently."""
    store_path = tmp_path / "store.sqlite"
    _, extract_out = _run_cli(
        "--store", str(store_path), "extract", str(rfp_docx),
    )
    batch_id = next(line.split()[-1] for line in extract_out.splitlines()
                    if line.startswith("batch_id:"))
    with BatchStore.open(store_path) as store:
        rid = store.list_requirements(batch_id)[0].requirement_id
    code, _ = _run_cli("--store", str(store_path), "edit", rid)
    assert code == 2


def test_cli_edit_unknown_requirement_returns_error(tmp_path: Path):
    store_path = tmp_path / "store.sqlite"
    with BatchStore.open(store_path):
        pass  # init the store
    code, _ = _run_cli(
        "--store", str(store_path),
        "edit", "req_nonexistent_id", "--exclude",
    )
    assert code == 2


def test_cli_preview_unknown_batch_returns_error(tmp_path: Path):
    store_path = tmp_path / "store.sqlite"
    with BatchStore.open(store_path):
        pass
    code, _ = _run_cli("--store", str(store_path),
                       "preview", "batch_does_not_exist")
    assert code == 2
