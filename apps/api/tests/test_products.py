def test_list_products(client):
    r = client.get("/products")
    assert r.status_code == 200
    assert "xsiam" in [p["id"] for p in r.json()["products"]]


def test_get_product_404(client):
    assert client.get("/products/ghost").status_code == 404


def test_get_product_ok(client):
    r = client.get("/products/xsiam")
    assert r.status_code == 200
    assert r.json()["id"] == "xsiam"
