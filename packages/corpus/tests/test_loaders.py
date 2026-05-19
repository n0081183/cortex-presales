from pathlib import Path

from cortex_corpus.aliases import load_aliases
from cortex_corpus.ontology import load_ontology

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_load_repo_ontology_yaml():
    onto = load_ontology(REPO_ROOT / "corpus/ontology/cortex.yaml")
    assert "xsiam" in onto.product_ids()


def test_load_repo_aliases_yaml():
    a = load_aliases(REPO_ROOT / "corpus/aliases.yaml")
    assert a.resolve("UEBA") == "ueba"
