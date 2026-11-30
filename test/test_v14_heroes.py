from __future__ import annotations

import numpy as np

from backend.app.mapgen.generator import generate_map
from backend.app.sim.engine import POACH_COST, RANSOM_FEE, SimulationSession
from backend.app.sim.llm_runner import parse_monarch_order_json
from backend.app.sim.schemas import NationOrder, PrisonerDecision


def test_initial_heroes_and_legacy_save_backfill():
    m = generate_map(seed=202641, nation_count=6)
    sess = SimulationSession(m)
    assert len(sess.latest.heroes) == 12
    assert sum(1 for h in sess.latest.heroes if h.role == "general") == 6
    assert sum(1 for h in sess.latest.heroes if h.role == "strategist") == 6

    # Legacy save without heroes field should backfill cleanly
    save_dict = sess.to_save_dict()
    for snap in save_dict["history"]:
        snap.pop("heroes", None)
    loaded = SimulationSession.from_save_dict(save_dict)
    assert len(loaded.latest.heroes) == 12


def test_prisoner_execute_ransom_and_recruit():
    m = generate_map(seed=202642, nation_count=4)
    sess = SimulationSession(m)
    snap0 = sess.latest

    # Capture nation_2's general by nation_1
    h_n2 = next(h for h in snap0.heroes if h.nation_id == "nation_2" and h.role == "general")
    h_n2.status = "captured"
    h_n2.captor_id = "nation_1"
    h_n2.loyalty = 50  # Moderate-low loyalty -> high recruit chance or loyalty drops on refusal

    # Test ransom first on a forked session
    fork_ransom = sess.fork_from_turn(0)
    n2_orig = next(n for n in fork_ransom.latest.nations if n.id == "nation_2")
    n2_orig.treasury = 1000
    orders_ransom = {
        n.id: NationOrder(
            nation_id=n.id,
            policy="farm",
            prisoner_action=PrisonerDecision(hero_id=h_n2.id, action="ransom") if n.id == "nation_1" else None,
            edict="测试",
        )
        for n in fork_ransom.latest.nations
    }
    snap_r = fork_ransom.step_one_quarter(orders_override=orders_ransom)
    h_after_r = next(h for h in snap_r.heroes if h.id == h_n2.id)
    assert h_after_r.status == "active"
    assert h_after_r.captor_id is None
    assert h_after_r.nation_id == "nation_2"
    assert any(ev.kind == "hero" and "【重金赎将】" in ev.text for ev in snap_r.events)
    assert RANSOM_FEE == 350

    # Test execute on another fork
    fork_exec = sess.fork_from_turn(0)
    orders_exec = {
        n.id: NationOrder(
            nation_id=n.id,
            policy="farm",
            prisoner_action=PrisonerDecision(hero_id=h_n2.id, action="execute") if n.id == "nation_1" else None,
            edict="测试",
        )
        for n in fork_exec.latest.nations
    }
    snap_e = fork_exec.step_one_quarter(orders_override=orders_exec)
    h_after_e = next(h for h in snap_e.heroes if h.id == h_n2.id)
    assert h_after_e.status == "dead"
    assert any(ev.kind == "hero" and "【阵前斩将】" in ev.text for ev in snap_e.events)

    # Test recruit on main session (loyalty=30 -> very high chance)
    orders_rec = {
        n.id: NationOrder(
            nation_id=n.id,
            policy="farm",
            prisoner_action=PrisonerDecision(hero_id=h_n2.id, action="recruit") if n.id == "nation_1" else None,
            edict="测试",
        )
        for n in sess.latest.nations
    }
    snap_rec = sess.step_one_quarter(orders_override=orders_rec)
    h_after_rec = next(h for h in snap_rec.heroes if h.id == h_n2.id)
    assert h_after_rec.nation_id == "nation_1" or h_after_rec.loyalty < 50


def test_poach_low_loyalty_hero_and_rule_ai_prisoner_handling():
    m = generate_map(seed=202643, nation_count=4)
    sess = SimulationSession(m)
    snap0 = sess.latest
    n1 = next(n for n in snap0.nations if n.id == "nation_1")
    n1.treasury = 1200

    # Make nation_3's strategist low loyalty so nation_1 can poach
    h_n3 = next(h for h in snap0.heroes if h.nation_id == "nation_3" and h.role == "strategist")
    h_n3.loyalty = 40
    cands = sess.build_candidates(snap0, "nation_1")
    assert any(p["hero_id"] == h_n3.id for p in cands["poachable_heroes"])

    # Also test JSON parser accepts valid prisoner_action & poach_hero_id
    h_n2 = next(h for h in snap0.heroes if h.nation_id == "nation_2" and h.role == "general")
    h_n2.status = "captured"
    h_n2.captor_id = "nation_1"
    cands2 = sess.build_candidates(snap0, "nation_1")
    raw_json = (
        f'{{"policy":"farm","edict":"招贤纳士",'
        f'"prisoner_action":{{"hero_id":"{h_n2.id}","action":"recruit"}},'
        f'"poach_hero_id":"{h_n3.id}"}}'
    )
    order, _, err = parse_monarch_order_json(raw_json, "nation_1", cands2)
    assert err is None and order is not None
    assert order.prisoner_action is not None and order.prisoner_action.action == "recruit"
    assert order.poach_hero_id == h_n3.id

    # Rule AI must automatically decide prisoner_action when holding a prisoner
    rule_order = sess.mock_decide(snap0, n1, cands2, np.random.default_rng(7))
    assert rule_order.prisoner_action is not None
    assert rule_order.prisoner_action.hero_id == h_n2.id
    assert POACH_COST == 250


def test_prisoner_escapes_over_time_rotk_style():
    m = generate_map(seed=202644, nation_count=4)
    sess = SimulationSession(m)
    snap0 = sess.latest
    h_n2 = next(h for h in snap0.heroes if h.nation_id == "nation_2" and h.role == "general")
    h_n2.status = "captured"
    h_n2.captor_id = "nation_1"
    h_n2.loyalty = 90
    h_n2.captured_turns = 0

    escaped = False
    for _ in range(5):
        calm_orders = {
            n.id: NationOrder(nation_id=n.id, policy="farm", attacks=[], diplomacy=[], edict="按兵不动")
            for n in sess.latest.nations
            if n.is_alive
        }
        snap = sess.step_one_quarter(orders_override=calm_orders)
        if any(ev.kind == "hero" and "【千里走单骑】" in ev.text for ev in snap.events):
            h_now = next(h for h in snap.heroes if h.id == h_n2.id)
            assert h_now.status == "active"
            assert h_now.captor_id is None
            assert h_now.captured_turns == 0
            assert h_now.nation_id == "nation_2"
            escaped = True
            break
    assert escaped

