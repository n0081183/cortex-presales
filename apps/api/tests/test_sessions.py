def test_create_session_rejects_unknown_product(client):
    r = client.post("/sessions", json={
        "name": "Acme", "locale": "en", "product_scope": ["ghost"],
    })
    assert r.status_code == 400


def test_session_lifecycle(client):
    r = client.post("/sessions", json={
        "name": "Acme RFP", "locale": "pl",
        "product_scope": ["xsiam", "xdr"], "alt_mode_enabled": True,
    })
    assert r.status_code == 201
    sid = r.json()["session_id"]

    assert client.get(f"/sessions/{sid}").json()["state"] == "active"
    assert client.post(f"/sessions/{sid}/close").json()["state"] == "closed"
    assert any(s["session_id"] == sid for s in client.get("/sessions?state=closed").json())


def test_export_returns_501_pending_phase3(client):
    r = client.post("/sessions", json={
        "name": "x", "locale": "en", "product_scope": ["xsiam"],
    })
    sid = r.json()["session_id"]
    r = client.post(f"/export/sessions/{sid}?format=json")
    assert r.status_code == 501
