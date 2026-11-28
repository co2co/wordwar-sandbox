from __future__ import annotations

import json

from backend.app.mapgen.generator import generate_map
from backend.app.sim.engine import BUILDINGS_CATALOG, SimulationSession
from backend.app.sim.llm_runner import parse_monarch_order_json
from backend.app.sim.schemas import NationOrder


def test_laws_mutual_exclusion_repeal_and_buildings():
    m = generate_map(seed=634566, nation_count=4)
    sess = SimulationSession(m)
    nid = sess.latest.nations[0].id
    # Give enough treasury to construct armory
    sess.latest.nations[0].treasury = 2000

    # 1) Enact conscription + build armory
    snap1 = sess.step_one_quarter(orders_override={
        nid: NationOrder(nation_id=nid, policy="farm", enact_law="conscription", build="armory", edict="立法建坊")
    })
    n1 = next(n for n in snap1.nations if n.id == nid)
    assert "conscription" in n1.laws
    assert "armory" in n1.buildings
    assert n1.treasury < 2000

    # 2) Enacting mutually exclusive elite_army automatically replaces conscription
    snap2 = sess.step_one_quarter(orders_override={
        nid: NationOrder(nation_id=nid, policy="farm", enact_law="elite_army", edict="改行精兵")
    })
    n2 = next(n for n in snap2.nations if n.id == nid)
    assert "elite_army" in n2.laws
    assert "conscription" not in n2.laws

    # 3) Repeal elite_army
    snap3 = sess.step_one_quarter(orders_override={
        nid: NationOrder(nation_id=nid, policy="pacify", repeal_law="elite_army", edict="废止精兵法")
    })
    n3 = next(n for n in snap3.nations if n.id == nid)
    assert "elite_army" not in n3.laws


def test_parser_validates_laws_and_buildings_against_closed_set():
    cands = {
        "owned_provinces": ["prov_1"],
        "land_targets": [],
        "naval_targets": [],
        "diplomatic_targets": ["nation_2"],
        "policies": ["farm"],
        "can_enact_laws": ["conscription", "maritime_trade"],
        "can_repeal_laws": [],
        "can_build": ["granary"],
    }
    raw = json.dumps({
        "policy": "farm",
        "enact_law": "maritime_trade",
        "repeal_law": "nonexistent_law",
        "build": "granary",
        "edict": "搞海贸建粮仓",
        "memory": "先搞经济",
    })
    order, _, err = parse_monarch_order_json(raw, "nation_1", cands)
    assert err is None and order is not None
    assert order.enact_law == "maritime_trade"
    assert order.repeal_law is None  # Invalid repeal safely ignored
    assert order.build == "granary"
    assert BUILDINGS_CATALOG["granary"]["cost"] == 650


def test_break_alliance_and_demand_vassal_tribute():
    from backend.app.sim.schemas import DiplomaticAction

    m = generate_map(seed=634566, nation_count=4)
    sess = SimulationSession(m)
    n_strong = sess.latest.nations[0].id
    n_weak = sess.latest.nations[3].id

    # Force alliance then break it
    sess.latest.diplomacy[n_strong][n_weak] = "allied"
    sess.latest.diplomacy[n_weak][n_strong] = "allied"
    snap1 = sess.step_one_quarter(orders_override={
        n_strong: NationOrder(
            nation_id=n_strong,
            policy="farm",
            diplomacy=[DiplomaticAction(action="break_alliance", target_nation_id=n_weak)],
        )
    })
    assert snap1.diplomacy[n_strong][n_weak] == "neutral"
    assert any("撕毁" in ev.text for ev in snap1.events)

    # Make n_strong overwhelmingly stronger and demand vassalage
    sess.latest.nations[0].manpower = 30000
    sess.latest.nations[3].manpower = 2000
    sess.latest.nations[3].province_count = 1
    snap2 = sess.step_one_quarter(orders_override={
        n_strong: NationOrder(
            nation_id=n_strong,
            policy="farm",
            diplomacy=[DiplomaticAction(action="demand_vassal", target_nation_id=n_weak)],
        )
    })
    assert snap2.diplomacy[n_weak][n_strong] == "vassal"
    assert snap2.diplomacy[n_strong][n_weak] == "overlord"
    assert any("屈服称臣" in ev.text for ev in snap2.events)
