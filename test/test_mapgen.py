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
    assert all(n.province_count == 1 for n in m1.nations)
    assert all(sum(1 for p in m1.provinces if p.owner_id == n.id) == 1 for n in m1.nations)
    assert m1.generation_ms < 2500.0, f"Map generation too slow: {m1.generation_ms}ms"
    assert [p.id for p in m1.provinces] == [p.id for p in m2.provinces]


def test_generate_map_has_mainland_islands_ports_and_full_connectivity():
    for seed in (42001, 88888, 202611):
        m = generate_map(seed=seed, nation_count=7)
        land_provs = [p for p in m.provinces if p.kind == "land"]
        sea_provs = [p for p in m.provinces if p.kind == "sea"]
        ports = [p for p in land_provs if p.is_port]
        islands = [p for p in land_provs if p.terrain == "island"]

        assert len(land_provs) >= 55
        assert len(sea_provs) >= 12
        assert 9 <= len(ports) <= 16, f"Seed {seed} port count out of curated range: {len(ports)}"
        # All mainland ports must be on the East / Southeast coast (no fake North/West frontier ports)
        for p in ports:
            if p.terrain != "island":
                nx = p.center[0] / m.width
                ny = p.center[1] / m.height
                assert (nx >= 0.50 and ny >= 0.22) or (nx >= 0.42 and ny >= 0.66), (
                    f"Seed {seed} has non-southeast mainland port {p.name} at ({nx:.2f}, {ny:.2f})"
                )
        assert len(islands) >= 5, f"Seed {seed} missing Japan/Taiwan/Ryukyu/Hainan island provinces"
        assert len(m.coastline_loops) >= 4, f"Seed {seed} should have mainland + multiple island coastlines"

        terrains = {p.terrain for p in land_provs}
        assert "desert" in terrains, f"Seed {seed} missing Western Regions desert terrain"
        assert "steppe" in terrains, f"Seed {seed} missing Northern Mongolia steppe terrain"

        landmarks = {p.landmark for p in land_provs if p.landmark}
        assert landmarks == {"fortress", "granary", "gold_port", "imperial_seat"}

        resources = {p.resource for p in land_provs if p.resource}
        assert resources == {"horses", "iron", "salt", "timber"}

        passes = [p for p in land_provs if p.is_chokepoint]
        pass_names = {p.name for p in passes}
        assert pass_names == {"嘉峪关", "剑门关", "函谷关", "居庸关", "山海关"}
        # Verify geographical anchoring (Jiayuguan in West, Shanhaiguan in Northeast)
        jiayu = next(p for p in passes if p.name == "嘉峪关")
        shanhai = next(p for p in passes if p.name == "山海关")
        assert jiayu.center[0] < m.width * 0.38
        assert shanhai.center[0] > m.width * 0.52
        # Strict regional fencing: Chengdu must stay in Sichuan (not Tibet), Panyu in Pearl River Delta
        for p in land_provs:
            if p.name == "成都郡":
                assert 0.27 <= p.center[0] / m.width <= 0.44
                assert 0.52 <= p.center[1] / m.height <= 0.68
            if p.name == "番禺郡":
                assert 0.46 <= p.center[0] / m.width <= 0.63
                assert 0.65 <= p.center[1] / m.height <= 0.82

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
    assert data["width"] == 2200
    assert data["height"] == 1320
    assert len(data["coastline_loops"]) >= 4


def test_isolated_enclave_supply_cutoff_penalty():
    from backend.app.sim.engine import SimulationSession
    from backend.app.sim.schemas import NationOrder

    m = generate_map(seed=202660, nation_count=5)
    sess = SimulationSession(m)
    snap0 = sess.latest
    n1 = next(n for n in snap0.nations if n.id == "nation_1")
    # Pick a non-port inland province far from nation_1's capital and assign it to nation_1 as an isolated enclave
    n1_owned = {pid for pid, pd in snap0.provinces.items() if pd.owner_id == "nation_1"}
    inland_far = next(
        p.id
        for p in m.provinces
        if p.kind == "land"
        and not p.is_port
        and p.id not in n1_owned
        and all(nb not in n1_owned for nb in p.neighbors)
    )
    snap0.provinces[inland_far].owner_id = "nation_1"
    snap0.provinces[inland_far].control = 70
    snap0.provinces[inland_far].unrest = 15
    snap0.provinces[inland_far].garrison = 1000

    calm_orders = {
        n.id: NationOrder(nation_id=n.id, policy="farm", attacks=[], diplomacy=[], edict="静观")
        for n in snap0.nations
    }
    snap1 = sess.step_one_quarter(orders_override=calm_orders)
    enclave = snap1.provinces[inland_far]
    assert enclave.is_isolated is True
    assert enclave.control < 70
    assert enclave.unrest > 15
    assert any("【后路断绝】" in ev.text for ev in snap1.events)


def test_nation_positions_truly_randomize_across_seeds():
    """Different seeds should genuinely shuffle nation spawn regions (not pin Jing to center / Ze to south)."""
    n1_caps = set()
    n4_caps = set()
    n1_xs = []
    n4_ys = []
    for s in (1001, 2002, 3003, 4004, 5005):
        m = generate_map(seed=s, nation_count=7)
        prov_by_id = {p.id: p for p in m.provinces}
        n1 = next(n for n in m.nations if n.id == "nation_1")
        n4 = next(n for n in m.nations if n.id == "nation_4")
        c1 = prov_by_id[n1.capital_province_id]
        c4 = prov_by_id[n4.capital_province_id]
        n1_caps.add(c1.name)
        n4_caps.add(c4.name)
        n1_xs.append(c1.center[0] / m.width)
        n4_ys.append(c4.center[1] / m.height)

    assert len(n1_caps) >= 3
    assert len(n4_caps) >= 3
    assert max(n1_xs) - min(n1_xs) >= 0.20
    assert max(n4_ys) - min(n4_ys) >= 0.20


