"""End-to-end walking skeleton — Phase 3.

Stubbed: imports the pipeline once it exists; for now this file documents
the contract the Phase 3 tests will fulfill.
"""
import pytest


@pytest.mark.integration
@pytest.mark.skip(reason="Phase 3: walking skeleton not yet implemented")
def test_xsiam_en_verify_returns_native_with_citation():
    """Given XSIAM EN gold case xsiam_001_ueba_native,
    /verify returns support_kind='native' with ≥1 citation,
    AnalysisResult is persisted to state.analyses, and the audit log
    contains entries for parse, normalize, retrieve, rerank, reason, calibrate.
    """
