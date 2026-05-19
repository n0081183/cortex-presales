"""Product ontology."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from cortex_ir.ontology import ProductDefinition, ProductOntology

router = APIRouter(prefix="/products", tags=["products"])


@router.get("", response_model=ProductOntology)
def list_products(request: Request) -> ProductOntology:
    return request.app.state.app_state.ontology


@router.get("/{product_id}", response_model=ProductDefinition)
def get_product(product_id: str, request: Request) -> ProductDefinition:
    onto: ProductOntology = request.app.state.app_state.ontology
    try:
        return onto.product(product_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
