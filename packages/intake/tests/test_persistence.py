"""BatchStore persistence tests."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from cortex_intake.docx_parser import parse_docx
from cortex_intake.persistence import BatchStore, BatchVerifyResult
from cortex_intake.segment import extract_requirements


def test_create_batch_persists_summary_and_requirements(
    rfp_docx: Path, tmp_path: Path,
):
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)

    with BatchStore.open(tmp_path / "store.sqlite") as store:
        batch_id = store.create_batch(pd, reqs)
        summary = store.get_batch(batch_id)
        assert summary is not None
        assert summary.source_filename == "rfp.docx"
        assert summary.source_format == "docx"
        assert summary.status == "extracted"

        loaded = store.list_requirements(batch_id)
        assert len(loaded) == len(reqs)
        # Order preserved.
        assert [r.requirement_id for r in loaded] == [
            r.requirement_id for r in reqs
        ]


def test_list_requirements_filters_by_classification(
    rfp_docx: Path, tmp_path: Path,
):
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)
    with BatchStore.open(tmp_path / "store.sqlite") as store:
        batch_id = store.create_batch(pd, reqs)
        tech = store.list_requirements(batch_id, classification="technical")
        non_tech = store.list_requirements(
            batch_id, classification="non_technical",
        )
        assert all(r.classification == "technical" for r in tech)
        assert all(r.classification == "non_technical" for r in non_tech)
        assert len(tech) + len(non_tech) <= len(reqs)


def test_update_requirement_text_marks_user_edited(
    rfp_docx: Path, tmp_path: Path,
):
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)
    with BatchStore.open(tmp_path / "store.sqlite") as store:
        batch_id = store.create_batch(pd, reqs)
        first = store.list_requirements(batch_id)[0]
        store.update_requirement_text(first.requirement_id, "Edited text.")
        again = store.get_requirement(first.requirement_id)
        assert again is not None
        assert again.text == "Edited text."
        assert again.user_edited is True


def test_classification_override_persisted(rfp_docx: Path, tmp_path: Path):
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)
    with BatchStore.open(tmp_path / "store.sqlite") as store:
        batch_id = store.create_batch(pd, reqs)
        # Find a metadata requirement and promote it to technical.
        meta = next(
            r for r in store.list_requirements(batch_id)
            if r.classification == "metadata"
        )
        store.update_requirement_classification(meta.requirement_id, "technical")
        again = store.get_requirement(meta.requirement_id)
        assert again is not None
        assert again.classification == "technical"
        assert again.user_edited is True


def test_exclude_round_trip(rfp_docx: Path, tmp_path: Path):
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)
    with BatchStore.open(tmp_path / "store.sqlite") as store:
        batch_id = store.create_batch(pd, reqs)
        target = store.list_requirements(batch_id)[0]
        store.set_excluded(target.requirement_id, True)
        active = store.list_requirements(batch_id, include_excluded=False)
        assert all(r.requirement_id != target.requirement_id for r in active)
        store.set_excluded(target.requirement_id, False)
        active = store.list_requirements(batch_id, include_excluded=False)
        assert any(r.requirement_id == target.requirement_id for r in active)


def test_save_and_get_verify_result(rfp_docx: Path, tmp_path: Path):
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)
    with BatchStore.open(tmp_path / "store.sqlite") as store:
        batch_id = store.create_batch(pd, reqs)
        rid = reqs[0].requirement_id
        result = BatchVerifyResult(
            requirement_id=rid, batch_id=batch_id,
            run_id="run_test", support_kind="native",
            confidence=0.81, inconclusive_reason=None,
            answer_text="ok", markdown="# ok",
            citations=[], requires_dc_review=False,
            completed_at=datetime.now(timezone.utc),
        )
        store.save_verify_result(result)
        back = store.get_verify_result(rid)
        assert back is not None
        assert back.support_kind == "native"
        assert back.confidence == 0.81


def test_state_transitions(rfp_docx: Path, tmp_path: Path):
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)
    with BatchStore.open(tmp_path / "store.sqlite") as store:
        batch_id = store.create_batch(pd, reqs)
        assert store.get_batch(batch_id).status == "extracted"  # type: ignore[union-attr]
        store.mark_reviewed(batch_id)
        assert store.get_batch(batch_id).status == "reviewed"  # type: ignore[union-attr]
        store.mark_verified(batch_id)
        assert store.get_batch(batch_id).status == "verified"  # type: ignore[union-attr]
        store.mark_exported(batch_id)
        assert store.get_batch(batch_id).status == "exported"  # type: ignore[union-attr]


def test_re_parsing_same_doc_yields_same_ids(rfp_docx: Path, tmp_path: Path):
    """Stable IDs: re-extracting and re-creating produces the same
    requirement_ids — useful for incremental re-runs."""
    pd1 = parse_docx(rfp_docx)
    reqs1 = extract_requirements(pd1)
    pd2 = parse_docx(rfp_docx)
    reqs2 = extract_requirements(pd2)
    assert [r.requirement_id for r in reqs1] == [r.requirement_id for r in reqs2]
