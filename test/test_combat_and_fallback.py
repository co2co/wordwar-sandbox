from pathlib import Path
from unittest.mock import patch

from backend.app.mapgen.generator import generate_map
from backend.app.sim.engine import SimulationSession
from backend.app.sim.schemas import AttackOrder, NationOrder
from backend.app.sim.llm_runner import iter_llm_quarter_events
from backend.app.llm.client import LLMCallError


def _make_session(seed: int = 42) -> SimulationSession:
    mg = generate_map(seed=seed)
    return SimulationSession(mg)


def _find_two_prong_setup(sess: SimulationSession):
    """Find or construct a target province with >= 2 adjacent provinces owned by one attacker."""
    snap = sess.latest
    land_provs = [p for p in sess.map.provinces if p.kind == "land"]
    for p in land_provs:
        dst_owner = snap.provinces[p.id].owner_id
        by_owner: dict[str, list[str]] = {}
        for nb in p.neighbors:
            if nb not in snap.provinces:
                continue
            nb_owner = snap.provinces[nb].owner_id
            if nb_owner is not None and nb_owner != dst_owner:
                by_owner.setdefault(nb_owner, []).append(nb)
        for atk_nid, srcs in by_owner.items():
            if len(srcs) >= 2:
                return atk_nid, srcs[:2], p.id, dst_owner
    # With 1-province fair start, construct a two-prong setup around a neutral land province
    atk_nid = snap.nations[0].id
    for p in land_provs:
        if snap.provinces[p.id].owner_id == atk_nid:
            continue
        land_nbs = [nb for nb in p.neighbors if nb in snap.provinces and snap.provinces[nb].owner_id is None]
        if len(land_nbs) >= 2:
            src1, src2 = land_nbs[0], land_nbs[1]
            snap.provinces[src1].owner_id = atk_nid
            snap.provinces[src2].owner_id = atk_nid
            return atk_nid, [src1, src2], p.id, snap.provinces[p.id].owner_id
    raise AssertionError("No two-prong attack setup found on generated map")


def test_multi_prong_attack_merges_troops_and_captures():
    sess = _make_session(seed=42)
    atk_nid, (src1, src2), dst_pid, dst_owner = _find_two_prong_setup(sess)
    snap = sess.latest

    # Make sure target is attackable (not allied/truce) and set garrisons so
    # neither prong alone (~2000) can beat defender (2600), but combined (~4000) can.
    if dst_owner is not None:
        snap.diplomacy[atk_nid][dst_owner] = "war"
        snap.diplomacy[dst_owner][atk_nid] = "war"
    snap.provinces[src1].garrison = 3000
    snap.provinces[src2].garrison = 2500
    snap.provinces[dst_pid].garrison = 2600
    snap.provinces[dst_pid].is_capital = False

    orders = {
        n.id: NationOrder(nation_id=n.id, policy="pacify", recruit_ratio=0.0, diplomacy=[], attacks=[])
        for n in snap.nations
    }
    orders[atk_nid] = NationOrder(
        nation_id=atk_nid,
        policy="pacify",
        recruit_ratio=0.0,
        diplomacy=[],
        attacks=[
            AttackOrder(from_province_id=src1, target_province_id=dst_pid, troops=2200, is_naval=False),
            AttackOrder(from_province_id=src2, target_province_id=dst_pid, troops=1800, is_naval=False),
        ],
    )

    new_snap = sess.step_one_quarter(orders_override=orders)
    matching_battles = [
        b for b in new_snap.battles
        if b.attacker_id == atk_nid and b.target_province_id == dst_pid
    ]
    assert len(matching_battles) == 1
    battle = matching_battles[0]
    assert battle.attacker_troops == 4000
    assert battle.from_province_id == src1  # lead prong has 2200 > 1800
    assert len(battle.extra_from_pos) == 1
    assert battle.captured is True
    assert new_snap.provinces[dst_pid].owner_id == atk_nid
    assert any("2路合击" in ev.text for ev in new_snap.events if ev.kind == "capture")


def test_multi_prong_attack_defeat_returns_survivors_proportionally():
    sess = _make_session(seed=42)
    atk_nid, (src1, src2), dst_pid, dst_owner = _find_two_prong_setup(sess)
    snap = sess.latest

    if dst_owner is not None:
        snap.diplomacy[atk_nid][dst_owner] = "war"
        snap.diplomacy[dst_owner][atk_nid] = "war"
    snap.provinces[src1].garrison = 3000
    snap.provinces[src2].garrison = 2000
    snap.provinces[dst_pid].garrison = 15000  # Overwhelming defense to guarantee defeat

    orders = {
        n.id: NationOrder(nation_id=n.id, policy="pacify", recruit_ratio=0.0, diplomacy=[], attacks=[])
        for n in snap.nations
    }
    orders[atk_nid] = NationOrder(
        nation_id=atk_nid,
        policy="pacify",
        recruit_ratio=0.0,
        diplomacy=[],
        attacks=[
            AttackOrder(from_province_id=src1, target_province_id=dst_pid, troops=2000, is_naval=False),
            AttackOrder(from_province_id=src2, target_province_id=dst_pid, troops=1000, is_naval=False),
        ],
    )

    new_snap = sess.step_one_quarter(orders_override=orders)
    matching_battles = [
        b for b in new_snap.battles
        if b.attacker_id == atk_nid and b.target_province_id == dst_pid
    ]
    assert len(matching_battles) == 1
    battle = matching_battles[0]
    assert battle.attacker_troops == 3000
    assert battle.captured is False
    # Both source provinces should have received retreating survivors back (not just src1)
    assert new_snap.provinces[src1].garrison > 1000
    assert new_snap.provinces[src2].garrison > 1000


def test_llm_timeout_falls_back_to_rule_engine(tmp_path: Path):
    sess = _make_session(seed=42)
    fake_store = {
        "main_profile": "local_test",
        "profiles": {
            "local_test": {
                "name": "本地测试",
                "base_url": "http://127.0.0.1:8080/v1",
                "api_key": "",
                "model": "test-model",
                "timeout_s": 5.0,
            }
        },
        "bindings": {},
    }

    def always_timeout(*args, **kwargs):
        raise LLMCallError("请求超时 (5.0s)")

    sentinel_order_called = []
    orig_mock_decide = sess.mock_decide

    def spy_mock_decide(snap, nation, candidates, rng):
        sentinel_order_called.append(nation.id)
        return orig_mock_decide(snap, nation, candidates, rng)

    with patch.object(sess, "mock_decide", side_effect=spy_mock_decide):
        events = list(
            iter_llm_quarter_events(
                sess=sess,
                scenario_id="default",
                include_chronicler=False,
                llm_fn=always_timeout,
                store=fake_store,
                runtime_dir=tmp_path,
            )
        )

    alive_ids = [n.id for n in sess.history[0].nations if n.is_alive]
    assert set(sentinel_order_called) == set(alive_ids)

    err_cards = [e for e in events if e.get("type") == "nation_error"]
    assert len(err_cards) == len(alive_ids)
    for card in err_cards:
        assert card["fallback"] == "rule"
        assert "已回退规则引擎代管" in card["error"]
        assert card["policy"] in ("farm", "tax", "pacify", "recruit", "fortify", "trade")

    live_reports = [e for e in events if e.get("type") == "live_report"]
    assert any("[规则代管]" in r["text"] for r in live_reports)

    done_ev = [e for e in events if e.get("type") == "quarter_complete"][0]
    assert len(done_ev["llm_report"]["failures"]) == len(alive_ids)


def test_parse_filters_contradictory_attack_when_proposing_peace():
    from backend.app.sim.llm_runner import parse_monarch_order_json

    cands = {
        "diplomatic_targets": ["nation_2", "nation_3"],
        "land_targets": [
            {"from": "prov_1", "target": "prov_2", "owner": "nation_2", "defender_garrison": 1000, "terrain": "plain"},
            {"from": "prov_1", "target": "prov_3", "owner": "nation_3", "defender_garrison": 1000, "terrain": "plain"},
        ],
        "naval_targets": [],
    }
    raw = (
        '{"policy":"pacify","recruit_ratio":0.1,'
        '"diplomacy":[{"action":"propose_peace","target_nation_id":"nation_2"}],'
        '"attacks":['
        '{"from_province_id":"prov_1","target_province_id":"prov_2","troops":1200,"is_naval":false},'
        '{"from_province_id":"prov_1","target_province_id":"prov_3","troops":1200,"is_naval":false}'
        '],"edict":"停战大渊，转打西岐"}'
    )
    order, _, err = parse_monarch_order_json(raw, "nation_1", cands)
    assert err is None and order is not None
    assert len(order.attacks) == 1
    assert order.attacks[0].target_province_id == "prov_3"


def test_grudge_ledger_and_compact_candidates_cues():
    from backend.app.sim.llm_runner import _build_nation_brief, _compact_candidates_for_llm

    sess = _make_session(seed=42)
    snap = sess.latest
    n1, n2 = snap.nations[0], snap.nations[1]

    # Trigger break_alliance grudge: n1 breaks alliance with n2
    snap.diplomacy[n1.id][n2.id] = "allied"
    snap.diplomacy[n2.id][n1.id] = "allied"
    orders = {
        n.id: NationOrder(nation_id=n.id, policy="pacify", recruit_ratio=0.0, diplomacy=[], attacks=[])
        for n in snap.nations
    }
    from backend.app.sim.schemas import DiplomaticAction
    orders[n1.id].diplomacy = [DiplomaticAction(action="break_alliance", target_nation_id=n2.id)]
    new_snap = sess.step_one_quarter(orders_override=orders)

    n2_after = next(n for n in new_snap.nations if n.id == n2.id)
    assert n2_after.grudges.get(n1.id, 0) >= 29
    assert any("撕毁盟约" in r for r in n2_after.grudge_reasons.get(n1.id, []))

    brief = _build_nation_brief(sess, n2.id)
    assert "血海深仇（宿敌账本）" in brief
    assert n1.name in brief

    cands = sess.build_candidates(new_snap, n2.id)
    compact = _compact_candidates_for_llm(sess, new_snap, n2.id, cands, max_land=12, max_naval=4)
    assert len(compact["land_targets"]) <= 12
    assert len(compact["naval_targets"]) <= 6
    assert "owned_provinces" not in compact


def test_besieged_one_province_holdout_suffers_attrition():
    sess = _make_session(seed=42)
    snap = sess.latest
    victim = snap.nations[0]
    surrounder = snap.nations[1]

    # Reduce victim to 1 province surrounded completely by surrounder (neutral/war, no allies)
    only_pid = victim.capital_province_id
    for pid, pd in snap.provinces.items():
        if pd.owner_id == victim.id and pid != only_pid:
            pd.owner_id = surrounder.id
            pd.is_capital = False
    for nb in sess.prov_static[only_pid].neighbors:
        snap.provinces[nb].owner_id = surrounder.id
    snap.provinces[only_pid].garrison = 4000
    snap.provinces[only_pid].unrest = 10
    snap.diplomacy[victim.id][surrounder.id] = "neutral"
    snap.diplomacy[surrounder.id][victim.id] = "neutral"

    orders = {
        n.id: NationOrder(nation_id=n.id, policy="pacify", recruit_ratio=0.0, diplomacy=[], attacks=[])
        for n in snap.nations
    }
    new_snap = sess.step_one_quarter(orders_override=orders)
    # After 10% besieged attrition, garrison should be noticeably below 4000
    assert new_snap.provinces[only_pid].garrison <= 3700


def test_anthology_builder_and_api_endpoint():
    from fastapi.testclient import TestClient
    from backend.app.main import app

    client = TestClient(app)
    r_create = client.post("/api/sim/create", json={"seed": 42, "nation_count": 5})
    assert r_create.status_code == 200
    sim_id = r_create.json()["sim_id"]

    r_step = client.post(f"/api/sim/{sim_id}/step", json={"steps": 6})
    assert r_step.status_code == 200

    r_anth = client.get(f"/api/sim/{sim_id}/anthology")
    assert r_anth.status_code == 200
    body = r_anth.json()
    assert body["overview"]["sim_id"] == sim_id
    assert body["overview"]["turns"] == 6
    assert len(body["dynasties"]) >= 5
    assert "《沧澜通鉴》" in body["markdown"]
    assert body["filename"].endswith(".md")


def test_naval_attack_strictly_requires_port_to_port():
    sess = _make_session(seed=42001)
    snap = sess.latest

    # 1. Every naval reachable target from any port MUST itself be a port
    ports = [p for p in sess.map.provinces if p.kind == "land" and p.is_port]
    assert len(ports) >= 9
    for port in ports:
        reachable = sess._naval_reachable_land(port.id, max_sea_hops=2)
        for tid in reachable:
            assert sess.prov_static[tid].is_port is True, f"Non-port {tid} returned as naval target from {port.id}"

    # 2. Combat phase must reject a forced naval attack onto a non-port province
    src_port = next((p for p in ports if snap.provinces[p.id].owner_id is not None), None)
    if src_port is None:
        src_port = ports[0]
        snap.provinces[src_port.id].owner_id = snap.nations[0].id
    atk_nid = snap.provinces[src_port.id].owner_id
    assert atk_nid is not None
    non_port_enemy = next(
        p for p in sess.map.provinces
        if p.kind == "land" and not p.is_port and snap.provinces[p.id].owner_id != atk_nid
    )
    snap.provinces[src_port.id].garrison = 3000
    orders = {
        n.id: NationOrder(nation_id=n.id, policy="pacify", recruit_ratio=0.0, diplomacy=[], attacks=[])
        for n in snap.nations
    }
    orders[atk_nid].attacks = [
        AttackOrder(from_province_id=src_port.id, target_province_id=non_port_enemy.id, troops=1500, is_naval=True)
    ]
    new_snap = sess.step_one_quarter(orders_override=orders)
    assert not any(
        b.attacker_id == atk_nid and b.target_province_id == non_port_enemy.id and b.is_naval
        for b in new_snap.battles
    )
