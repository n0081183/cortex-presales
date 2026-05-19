def test_health_returns_paths_and_versions(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["ir_version"] >= 1


def test_ready_after_startup(client):
    r = client.get("/health/ready")
    assert r.status_code == 200
    assert r.json()["ready"] is True
