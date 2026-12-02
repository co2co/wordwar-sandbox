from __future__ import annotations

from backend.app.mapgen.generator import generate_map
from backend.app.sim.engine import MONARCH_TRAITS_CATALOG, SimulationSession
from backend.app.sim.llm_runner import parse_monarch_order_json
from backend.app.sim.schemas import DiplomaticAction, NationOrder, PactResponse, SecretPact


def test_initial_monarch_and_aging_succession():
    m = generate_map(seed=202611, nation_count=6)
    sess = SimulationSession(m)
    n1 = sess.latest.nations[0]
    assert n1.monarch is not None
    assert n1.monarch.generation == 1
    assert len(n1.monarch.traits) == 2
    assert all(t in MONARCH_TRAITS_CATALOG for t in n1.monarch.traits)
    assert n1.reputation == 75

    # Different seeds should produce randomized initial traits across games
    trait_sets = {
        tuple(SimulationSession(generate_map(seed=1000 + s, nation_count=5)).latest.nations[0].monarch.traits)  # type: ignore[union-attr]
        for s in range(6)
    }
    assert len(trait_sets) >= 3

    # Force monarch to reach lifespan next turn with altered reputation -> successor resets to 75
    old_name = n1.monarch.name
    n1.reputation = 35
    n1.monarch.age = n1.monarch.lifespan
    snap = sess.step_one_quarter()
    n1_after = next(n for n in snap.nations if n.id == n1.id)
    assert n1_after.monarch is not None
    assert n1_after.monarch.generation == 2
    assert n1_after.monarch.name != old_name
    assert len(n1_after.monarch.traits) == 2
    assert n1_after.reputation in (75, 77)
    assert any(ev.kind == "succession" and "【国丧易主】" in ev.text for ev in snap.events)


def test_parse_secret_note_with_pact():
    cands = {
        "diplomatic_targets": ["nation_2", "nation_3"],
        "land_targets": [],
        "naval_targets": [],
        "can_enact_laws": [],
        "can_repeal_laws": [],
        "can_build": [],
    }
    raw_joint = (
        '{"policy":"farm","recruit_ratio":0.2,"diplomacy":[],"attacks":[],'
        '"edict":"先囤粮","secret_note":{"to":"nation_2","text":"一起打西岐",'
        '"pact":{"kind":"joint_attack","target":"nation_3"}},"memory":"拉拢大渊"}'
    )
    order, sn, err = parse_monarch_order_json(raw_joint, "nation_1", cands)
    assert err is None and order is not None and sn is not None
    assert sn["pact"] == {"kind": "joint_attack", "target": "nation_3"}

    # Invalid self/partner target should be dropped cleanly without failing parse
    raw_bad = (
        '{"policy":"farm","edict":"囤粮","secret_note":{"to":"nation_2","text":"密谋",'
        '"pact":{"kind":"joint_attack","target":"nation_2"}}}'
    )
    order2, sn2, err2 = parse_monarch_order_json(raw_bad, "nation_1", cands)
    assert err2 is None and order2 is not None and sn2 is not None
    assert "pact" not in sn2


def test_pact_direct_betrayal_penalizes_reputation():
    m = generate_map(seed=202612, nation_count=6)
    sess = SimulationSession(m)
    pact = SecretPact(
        id="p_non_agg",
        kind="non_aggression",
        proposer_id="nation_1",
        partner_id="nation_2",
        created_turn=0,
        due_turn=3,
        note="互不侵犯",
    )
    # nation_1 betrays by declaring war on nation_2
    orders = {
        n.id: NationOrder(
            nation_id=n.id,
            policy="farm",
            diplomacy=[DiplomaticAction(action="declare_war", target_nation_id="nation_2")] if n.id == "nation_1" else [],
            attacks=[],
            edict="测试",
        )
        for n in sess.latest.nations
    }
    snap = sess.step_one_quarter(orders_override=orders, new_pacts=[pact])
    n1 = next(n for n in snap.nations if n.id == "nation_1")
    # -25 betrayal penalty from initial 75 (plus optional +2 if nation_1 holds imperial_seat landmark)
    assert n1.reputation in (50, 52)
    assert any(ev.kind == "betrayal" and "【背刺丑闻】" in ev.text for ev in snap.events)
    assert any(p.id == "p_non_agg" and p.status == "betrayed" for p in snap.pacts)


def test_joint_attack_fulfillment_and_slacker_betrayal():
    m = generate_map(seed=202613, nation_count=6)
    sess = SimulationSession(m)

    # Case A: both act -> fulfilled
    pact_ok = SecretPact(
        id="p_joint_ok",
        kind="joint_attack",
        proposer_id="nation_1",
        partner_id="nation_2",
        target_id="nation_3",
        created_turn=0,
        due_turn=2,
    )
    orders_ok = {
        n.id: NationOrder(
            nation_id=n.id,
            policy="farm",
            diplomacy=(
                [DiplomaticAction(action="declare_war", target_nation_id="nation_3")]
                if n.id in ("nation_1", "nation_2")
                else []
            ),
            attacks=[],
            edict="合纵夹击",
        )
        for n in sess.latest.nations
    }
    snap1 = sess.step_one_quarter(orders_override=orders_ok, new_pacts=[pact_ok])
    assert any(ev.kind == "pact" and "【合纵成事】" in ev.text for ev in snap1.events)
    assert any(p.id == "p_joint_ok" and p.status == "fulfilled" for p in snap1.pacts)

    # Case B: only nation_4 acts by due_turn, nation_5 slacks -> slacker penalized
    pact_slack = SecretPact(
        id="p_joint_slack",
        kind="joint_attack",
        proposer_id="nation_4",
        partner_id="nation_5",
        target_id="nation_6",
        created_turn=1,
        due_turn=2,
    )
    orders_slack = {
        n.id: NationOrder(
            nation_id=n.id,
            policy="farm",
            diplomacy=(
                [DiplomaticAction(action="declare_war", target_nation_id="nation_6")]
                if n.id == "nation_4"
                else []
            ),
            attacks=[],
            edict="出兵",
        )
        for n in sess.latest.nations
    }
    snap2 = sess.step_one_quarter(orders_override=orders_slack, new_pacts=[pact_slack])
    n5 = next(n for n in snap2.nations if n.id == "nation_5")
    assert n5.reputation in (57, 59, 61)
    assert any(ev.kind == "betrayal" and "【爽约卖友】" in ev.text for ev in snap2.events)


def test_legacy_save_backfills_monarch():
    m = generate_map(seed=202614, nation_count=4)
    sess = SimulationSession(m)
    save_dict = sess.to_save_dict()
    for snap in save_dict["history"]:
        for nat in snap["nations"]:
            nat.pop("monarch", None)
            nat.pop("reputation", None)
    loaded = SimulationSession.from_save_dict(save_dict)
    assert all(n.monarch is not None for n in loaded.latest.nations)
    assert all(n.reputation == 75 for n in loaded.latest.nations)


def test_rule_ai_respects_reputation_for_alliances():
    import numpy as np

    m = generate_map(seed=202615, nation_count=5)
    sess = SimulationSession(m)
    snap = sess.latest
    weak_nat = next(n for n in snap.nations if n.tier in ("weak", "medium"))
    # Tank reputation of every other nation below 65 -> rule AI must not propose alliance to any oath-breaker
    for other in snap.nations:
        if other.id != weak_nat.id:
            other.reputation = 50
    cands = sess.build_candidates(snap, weak_nat.id)
    for seed_i in range(25):
        order = sess.mock_decide(snap, weak_nat, cands, np.random.default_rng(seed_i))
        assert not any(d.action == "propose_alliance" for d in order.diplomacy)


def test_pending_pact_cannot_trigger_betrayal_until_accepted():
    m = generate_map(seed=202616, nation_count=5)
    sess = SimulationSession(m)
    # Turn 1: nation_4 proposes a pending non_aggression pact to nation_5,
    # while nation_5 declares war on nation_4 in the SAME turn (never accepted!).
    pending_pact = SecretPact(
        id="p_pending_1",
        kind="non_aggression",
        proposer_id="nation_4",
        partner_id="nation_5",
        created_turn=1,
        due_turn=3,
        status="pending",
    )
    orders_t1 = {
        n.id: NationOrder(
            nation_id=n.id,
            policy="farm",
            diplomacy=[DiplomaticAction(action="declare_war", target_nation_id="nation_4")] if n.id == "nation_5" else [],
            attacks=[],
            edict="测试",
        )
        for n in sess.latest.nations
    }
    snap1 = sess.step_one_quarter(orders_override=orders_t1, new_pacts=[pending_pact])
    n5 = next(n for n in snap1.nations if n.id == "nation_5")
    # Must NOT be branded a betrayer because nation_5 never accepted!
    assert n5.reputation in (75, 77)
    assert not any(ev.kind == "betrayal" for ev in snap1.events)

    # Turn 2: nation_5 explicitly accepts a pending pact -> becomes active, then betrayal applies if broken
    orders_t2 = {
        n.id: NationOrder(
            nation_id=n.id,
            policy="farm",
            pact_response=PactResponse(pact_id="p_pending_1", decision="accept") if n.id == "nation_5" else None,
            edict="接受密约",
        )
        for n in snap1.nations
    }
    snap2 = sess.step_one_quarter(orders_override=orders_t2)
    assert any(p.id == "p_pending_1" and p.status == "active" for p in snap2.pacts)
    assert any(ev.kind == "pact" and "【密约达成】" in ev.text for ev in snap2.events)


