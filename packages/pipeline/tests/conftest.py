from pathlib import Path

import pytest

from cortex_corpus.aliases import load_aliases
from cortex_corpus.ontology import load_ontology

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture()
def ontology():
    return load_ontology(REPO_ROOT / "corpus/ontology/cortex.yaml")


@pytest.fixture()
def aliases():
    return load_aliases(REPO_ROOT / "corpus/aliases.yaml")
