from __future__ import annotations

from pathlib import Path
import time
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.sim.engine import REGISTRY, SimulationRegistry


def test_save_persistence_auto_prune_5_and_latest_load(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CANGLAN_RUNTIME_DIR", str(tmp_path / "runtime"))
    REGISTRY._sessions.clear()

    client = TestClient(app)

    # Empty initially
    r_empty = client.get("/api/sim/saves/latest")
    assert r_empty.status_code == 200
    assert r_empty.json()["found"] is False

    # Create 7 simulations sequentially -> auto-prune must keep only the newest 5!
    created_ids: list[str] = []
    for i in range(7):
        r = client.post("/api/sim/create", json={"seed": 10000 + i, "nation_count": 4})
        assert r.status_code == 200
        sid = r.json()["sim_id"]
        created_ids.append(sid)
        if i == 6:
            # Advance the newest save to turn 3
            assert client.post(f"/api/sim/{sid}/step", json={"steps": 3}).status_code == 200
        time.sleep(0.02)

    r_list = client.get("/api/sim/saves")
    assert r_list.status_code == 200
    saves = r_list.json()["saves"]
    assert len(saves) == 5, f"Expected max 5 saves, got {len(saves)}"
    kept_ids = {s["sim_id"] for s in saves}
    assert created_ids[-1] in kept_ids
    assert created_ids[0] not in kept_ids
    assert created_ids[1] not in kept_ids

    # Simulate cold server restart: clear in-memory cache and load latest from disk
    REGISTRY._sessions.clear()
    r_latest = client.get("/api/sim/saves/latest")
    assert r_latest.status_code == 200
    latest_data = r_latest.json()
    assert latest_data["found"] is True
    assert latest_data["summary"]["sim_id"] == created_ids[-1]
    assert latest_data["summary"]["current_turn"] == 3

    # Delete a save
    r_del = client.delete(f"/api/sim/saves/{created_ids[-1]}")
    assert r_del.status_code == 200
    assert len(r_del.json()["saves"]) == 4
