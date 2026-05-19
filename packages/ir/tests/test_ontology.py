import pytest
from pydantic import ValidationError

from cortex_ir.ontology import ProductOntology

_BASE = {
    "version": 1,
    "products": [
        {"id": "xsiam", "label_en": "XSIAM", "label_pl": "XSIAM",
         "docs_dir": "xsiam", "includes_capabilities": ["ueba"],
         "version_dimensions": ["product"]},
        {"id": "xdr", "label_en": "XDR", "label_pl": "XDR", "docs_dir": "xdr"},
    ],
    "capabilities": [{"id": "ueba", "label_en": "UEBA", "label_pl": "UEBA"}],
}


def test_loads_minimal_valid_ontology():
    o = ProductOntology.model_validate(_BASE)
    assert o.product("xsiam").id == "xsiam"
    assert "xdr" in o.product_ids()


def test_rejects_unknown_capability_reference():
    bad = {**_BASE, "products": [{**_BASE["products"][0], "includes_capabilities": ["nope"]}]}
    with pytest.raises(ValidationError):
        ProductOntology.model_validate(bad)


def test_rejects_unknown_parent():
    bad = {**_BASE, "products": _BASE["products"] +
           [{"id": "child", "label_en": "C", "label_pl": "C",
             "docs_dir": "c", "parent": "ghost"}]}
    with pytest.raises(ValidationError):
        ProductOntology.model_validate(bad)


def test_rejects_extra_top_level_keys():
    with pytest.raises(ValidationError):
        ProductOntology.model_validate({**_BASE, "surprise": True})


def test_product_lookup_raises_on_unknown():
    with pytest.raises(KeyError):
        ProductOntology.model_validate(_BASE).product("ghost")
