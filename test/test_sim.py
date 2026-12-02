from __future__ import annotations

from fastapi.testclient import TestClient
import numpy as np

from backend.app.main import app
from backend.app.mapgen.generator import generate_map
from backend.app.sim.engine import SimulationSession
from backend.app.sim.schemas import AttackOrder, DiplomaticAction, NationOrder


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


def test_mock_decide_peace_targets_strongest_and_no_attack_on_peace_target():
    m = generate_map(seed=634566, nation_count=7)
    sess = SimulationSession(m)
    snap = sess.latest.model_copy(deep=True)

    # Pick or construct a nation with at least 2 neighboring nations
    actor = None
    neighbor_nations: list[str] = []
    for n in snap.nations:
        cands = sess.build_candidates(snap, n.id)
        owners = []
        for t in cands["land_targets"] + cands["naval_targets"]:
            o = t["owner"]
            if o is not None and o != n.id and o not in owners:
                owners.append(o)
        if len(owners) >= 2:
            actor = n
            neighbor_nations = owners[:2]
            break
    if actor is None:
        actor = snap.nations[0]
        cap_nbs = [nb for nb in sess.prov_static[actor.capital_province_id].neighbors if nb in snap.provinces]
        assert len(cap_nbs) >= 2
        n_a, n_b = snap.nations[1].id, snap.nations[2].id
        snap.provinces[cap_nbs[0]].owner_id = n_a
        snap.provinces[cap_nbs[1]].owner_id = n_b
        neighbor_nations = [n_a, n_b]
    assert actor is not None and len(neighbor_nations) == 2

    strong_id, weak_id = neighbor_nations[0], neighbor_nations[1]
    nation_by_id = {n.id: n for n in snap.nations}
    nation_by_id[strong_id].manpower = 15000
    nation_by_id[weak_id].manpower = 4000
    actor.unrest = 10
    actor.manpower = 10000

    # Set actor at war with both neighbors
    snap.diplomacy[actor.id][strong_id] = "war"
    snap.diplomacy[strong_id][actor.id] = "war"
    snap.diplomacy[actor.id][weak_id] = "war"
    snap.diplomacy[weak_id][actor.id] = "war"

    # Boost actor garrisons so attacks are tempting against both
    for pid, pd in snap.provinces.items():
        if pd.owner_id == actor.id:
            pd.garrison = 3000
        elif pd.owner_id in (strong_id, weak_id):
            pd.garrison = 400

    cands = sess.build_candidates(snap, actor.id)
    order = sess.mock_decide(snap, actor, cands, np.random.default_rng(42))

    peace_targets = [d.target_nation_id for d in order.diplomacy if d.action == "propose_peace"]
    assert peace_targets == [strong_id], f"Expected peace with strongest enemy {strong_id}, got {peace_targets}"
    attacked_owners = {snap.provinces[a.target_province_id].owner_id for a in order.attacks}
    assert strong_id not in attacked_owners, "Should not attack a nation we proposed peace to in the same turn"

    # Exhausted nation (high unrest) should not launch offensive attacks against any nation
    actor.unrest = 55
    order_exhausted = sess.mock_decide(snap, actor, cands, np.random.default_rng(42))
    exhausted_attacked_owners = {
        snap.provinces[a.target_province_id].owner_id
        for a in order_exhausted.attacks
        if snap.provinces[a.target_province_id].owner_id is not None
    }
    assert not exhausted_attacked_owners, f"Exhausted nation should not attack other nations: {exhausted_attacked_owners}"


def test_combat_phase_blocks_attacks_after_same_turn_truce():
    m = generate_map(seed=634566, nation_count=7)
    sess = SimulationSession(m)
    snap = sess.latest

    # Find or construct an adjacent province pair owned by two different nations
    pair = None
    for pid, pd in snap.provinces.items():
        if pd.owner_id is None:
            continue
        for nb in sess.prov_static[pid].neighbors:
            nb_dyn = snap.provinces.get(nb)
            if nb_dyn and nb_dyn.owner_id and nb_dyn.owner_id != pd.owner_id:
                pair = (pid, pd.owner_id, nb, nb_dyn.owner_id)
                break
        if pair:
            break
    if pair is None:
        n1_cap = snap.nations[0].capital_province_id
        nb_pid = next(nb for nb in sess.prov_static[n1_cap].neighbors if nb in snap.provinces)
        snap.provinces[nb_pid].owner_id = snap.nations[1].id
        pair = (n1_cap, snap.nations[0].id, nb_pid, snap.nations[1].id)
    assert pair is not None
    src_pid, n1_id, dst_pid, n2_id = pair

    # Put n1 and n2 at war, make n2 eager to accept peace (2-front war + high unrest & lower manpower -> accept_p=0.95)
    snap.diplomacy[n1_id][n2_id] = "war"
    snap.diplomacy[n2_id][n1_id] = "war"
    other_id = next(n.id for n in snap.nations if n.id not in (n1_id, n2_id))
    snap.diplomacy[other_id][n2_id] = "war"
    snap.diplomacy[n2_id][other_id] = "war"
    snap.provinces[src_pid].garrison = 4000
    snap.provinces[dst_pid].garrison = 500
    for n in snap.nations:
        if n.id == n1_id:
            n.manpower = 12000
        elif n.id == n2_id:
            n.manpower = 2000
            n.unrest = 60

    # Try stepping with n1 both proposing peace and attacking n2 in the same turn
    orders_override = {
        n1_id: NationOrder(
            nation_id=n1_id,
            policy="fortify",
            diplomacy=[DiplomaticAction(action="propose_peace", target_nation_id=n2_id)],
            attacks=[AttackOrder(from_province_id=src_pid, target_province_id=dst_pid, troops=2000, is_naval=False)],
            edict="测试停战拦截",
        ),
        n2_id: NationOrder(
            nation_id=n2_id,
            policy="fortify",
            diplomacy=[],
            attacks=[AttackOrder(from_province_id=dst_pid, target_province_id=src_pid, troops=400, is_naval=False)],
            edict="测试停战拦截",
        ),
        other_id: NationOrder(
            nation_id=other_id,
            policy="farm",
            diplomacy=[],
            attacks=[],
            edict="观望",
        ),
    }

    # Ensure peace is accepted in this seed (accept_p = 0.55 + 0.20 = 0.75, verify truce occurred)
    next_snap = sess.step_one_quarter(orders_override=orders_override)
    assert next_snap.diplomacy[n1_id][n2_id] == "truce"
    pair_battles = [
        b for b in next_snap.battles
        if {b.attacker_id, b.defender_id} == {n1_id, n2_id}
    ]
    assert pair_battles == [], f"Expected no battles after same-turn truce, got {pair_battles}"
    assert next_snap.provinces[dst_pid].owner_id == n2_id

