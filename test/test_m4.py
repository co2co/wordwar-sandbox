from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.main import app


def test_chronicle_export():
    client = TestClient(app)
    r_create = client.post("/api/sim/create", json={"seed": 634566, "nation_count": 7})
    assert r_create.status_code == 200
    sim_id = r_create.json()["sim_id"]

    r_step = client.post(f"/api/sim/{sim_id}/step", json={"steps": 2})
    assert r_step.status_code == 200

    r_chron = client.get(f"/api/sim/{sim_id}/chronicle")
    assert r_chron.status_code == 200
    data = r_chron.json()
    assert data["filename"].endswith(".md")
    assert "# 沧澜域编年史" in data["markdown"]
