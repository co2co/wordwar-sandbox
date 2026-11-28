from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.mapgen.generator import generate_map
from backend.app.sim.engine import SimulationSession


def test_simulation_40_quarters_evolution_and_invariants():
    m = generate_map(seed=634566, nation_count=7)
    sess = SimulationSession(m)
    assert sess.latest.turn == 0
    assert sess.latest.year == 1
    assert sess.latest.season == "spring"

    sess.step_quarters(40)
    assert sess.latest.turn == 40
    assert sess.latest.year == 11
    assert sess.latest.season == "spring"
    assert len(sess.history) == 41

    total_battles = sum(len(s.battles) for s in sess.history)
    total_events = sum(len(s.events) for s in sess.history)
    assert total_battles >= 10, f"Expected active warfare over 40 quarters, got {total_battles} battles"
    assert total_events >= 10

    # At least 1 nation still alive and all alive nations have valid capitals
    alive = [n for n in sess.latest.nations if n.is_alive]
    assert len(alive) >= 1
    for n in alive:
        assert n.province_count >= 1
        assert sess.latest.provinces[n.capital_province_id].owner_id == n.id
        assert sess.latest.provinces[n.capital_province_id].is_capital is True


def test_simulation_api_step_replay_and_fork():
    client = TestClient(app)
    r_create = client.post("/api/sim/create", json={"seed": 459857, "nation_count": 7})
    assert r_create.status_code == 200
    sim_id = r_create.json()["sim_id"]

    # Step 8 quarters (2 years)
    r_step = client.post(f"/api/sim/{sim_id}/step", json={"steps": 8})
    assert r_step.status_code == 200
    data = r_step.json()
    assert data["current_turn"] == 8
    assert len(data["timeline_markers"]) == 9

    # Replay turn 3
    r_turn3 = client.get(f"/api/sim/{sim_id}/turn/3")
    assert r_turn3.status_code == 200
    assert r_turn3.json()["turn"] == 3
    assert r_turn3.json()["season"] == "winter"

    # Fork from turn 3
    r_fork = client.post(f"/api/sim/{sim_id}/fork", json={"turn": 3})
    assert r_fork.status_code == 200
    forked = r_fork.json()
    assert forked["sim_id"] != sim_id
    assert forked["current_turn"] == 3
    assert len(forked["timeline_markers"]) == 4

    # Step forked timeline forward without mutating original
    r_fork_step = client.post(f"/api/sim/{forked['sim_id']}/step", json={"steps": 2})
    assert r_fork_step.status_code == 200
    assert r_fork_step.json()["current_turn"] == 5

    r_orig = client.get(f"/api/sim/{sim_id}")
    assert r_orig.status_code == 200
    assert r_orig.json()["current_turn"] == 8
