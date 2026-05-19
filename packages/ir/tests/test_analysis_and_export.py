from cortex_ir.analysis import AnalysisResult, CitationRef, PerProductVerdict
from cortex_ir.export import ExportRow
from cortex_ir.types import new_run_id, utcnow


def _sample_result() -> AnalysisResult:
    now = utcnow()
    cite = CitationRef(
        source_url="https://docs-cortex.paloaltonetworks.com/r/abc",
        publication_id="pub-1", topic_id="t-1", chunk_id="a"*64,
        excerpt="UEBA is natively supported in XSIAM.",
        breadcrumb=["XSIAM", "UEBA"],
    )
    return AnalysisResult(
        run_id=new_run_id(), mode="verify",
        input_text="Does XSIAM provide UEBA?",
        language="en", product_scope=["xsiam"],
        per_product=[PerProductVerdict(
            product_id="xsiam", support_kind="native",
            confidence=0.91, citations=[cite],
        )],
        overall_support_kind="native",
        overall_confidence=0.91, requires_dc_review=False,
        created_at=now, completed_at=now,
    )


def test_analysis_result_roundtrip():
    a = _sample_result()
    b = AnalysisResult.model_validate_json(a.model_dump_json())
    assert b == a


def test_export_row_flattening():
    a = _sample_result()
    row = ExportRow.from_analysis(a)
    assert row.run_id == a.run_id
    assert row.product_scope_csv == "xsiam"
    assert row.citation_count == 1
    assert "xsiam=native" in row.per_product_support_kind_csv
