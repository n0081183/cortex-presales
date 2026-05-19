"""Health + readiness."""
from __future__ import annotations

from fastapi import APIRouter, Request

from cortex_api import __version__
from cortex_ir.version import IR_VERSION

router = APIRouter(prefix="/health", tags=["health"])


@router.get("")
def healthz(request: Request) -> dict:
    s = request.app.state.settings
    st = request.app.state.app_state
    return {
        "status": "ok",
        "version": __version__,
        "ir_version": IR_VERSION,
        "online": s.network.allow_online,
        "online_modes": s.network.allow_online_modes,
        "paths": {
            "data_root":           str(st.paths.data_root),
            "corpus_docs_exists":  st.paths.corpus_docs.exists(),
            "index_exists":        st.paths.index_dir.exists(),
            "models_exists":       st.paths.models_dir.exists(),
            "manifest_db_exists":  st.paths.manifest_db.exists(),
            "state_db_exists":     st.paths.state_db.exists(),
            "audit_db_exists":     st.paths.audit_db.exists(),
        },
        "locales": s.app.supported_locales,
        "knowledge": {
            "ontology_products": len(st.ontology.products),
            "alias_clusters":    len(st.aliases.clusters),
        },
    }


@router.get("/ready")
def readyz(request: Request) -> dict:
    st = request.app.state.app_state
    checks = {
        "ontology": st.ontology is not None and len(st.ontology.products) > 0,
        "aliases":  st.aliases is not None and len(st.aliases.clusters) > 0,
        "state_db": st.paths.state_db.exists(),
        "audit_db": st.paths.audit_db.exists(),
    }
    return {"ready": all(checks.values()), "checks": checks}
