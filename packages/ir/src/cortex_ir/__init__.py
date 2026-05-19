"""Cortex Presales IR — Pydantic data contracts, frozen for v1.

JSON Schemas exportable via Model.model_json_schema().
"""
from cortex_ir.version import (
    ALIASES_VERSION,
    CHUNKER_VERSION,
    IR_VERSION,
    ONTOLOGY_VERSION,
    RULES_VERSION,
)

__all__ = [
    "ALIASES_VERSION",
    "CHUNKER_VERSION",
    "IR_VERSION",
    "ONTOLOGY_VERSION",
    "RULES_VERSION",
]
