from __future__ import annotations

from collections import deque
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.mapgen.generator import generate_map


def test_generate_map_determinism_and_speed():
    m1 = generate_map(seed=123456, nation_count=7)
    m2 = generate_map(seed=123456, nation_count=7)

    assert m1.seed == m2.seed
    assert len(m1.provinces) == len(m2.provinces)
    assert len(m1.nations) == 7
    assert m1.generation_ms < 2500.0, f"Map generation too slow: {m1.generation_ms}ms"
    assert [p.id for p in m1.provinces] == [p.id for p in m2.provinces]


def test_generate_map_has_mainland_islands_ports_and_full_connectivity():
    for seed in (42001, 88888, 202611):
        m = generate_map(seed=seed, nation_count=7)
        land_provs = [p for p in m.provinces if p.kind == "land"]
        sea_provs = [p for p in m.provinces if p.kind == "sea"]
        ports = [p for p in land_provs if p.is_port]
        islands = [p for p in land_provs if p.terrain == "island"]

        assert len(land_provs) >= 30
        assert len(sea_provs) >= 8
        assert len(ports) >= 8
        assert len(islands) >= 3, f"Seed {seed} missing main + stepping-stone island provinces"
        assert len(m.coastline_loops) >= 3, f"Seed {seed} should have mainland + main island + stepping-stone coastlines"

        # Check full land + sea connectivity
        prov_map = {p.id: p for p in m.provinces}
        visited = {land_provs[0].id}
        q = deque([land_provs[0].id])
        while q:
            u = q.popleft()
            for nb in prov_map[u].neighbors + prov_map[u].sea_neighbors:
                if nb not in visited:
                    visited.add(nb)
                    q.append(nb)

        unreachable = [p.id for p in land_provs if p.id not in visited]
        assert not unreachable, f"Seed {seed} has unreachable land provinces: {unreachable}"


def test_api_map_generate_endpoint():
    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    resp_map = client.post("/api/map/generate", json={"seed": 54321, "nation_count": 7})
    assert resp_map.status_code == 200
    data = resp_map.json()
    assert len(data["nations"]) == 7
    assert data["width"] == 1600
    assert data["height"] == 960
    assert len(data["coastline_loops"]) >= 2
