"""Cortex Presales verify pipeline.

Twelve explicit stages, each a pure function over typed IRs.
Orchestrated by cortex_pipeline.orchestrator.VerifyEngine.
"""
from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine, VerifyOutput

__all__ = ["VerifyConfig", "VerifyEngine", "VerifyOutput"]
