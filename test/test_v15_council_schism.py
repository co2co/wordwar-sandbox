from __future__ import annotations

from backend.app.mapgen.generator import generate_map
from backend.app.sim.engine import SimulationSession
from backend.app.sim.llm_runner import parse_monarch_order_json
from backend.app.sim.schemas import NationOrder


def test_canglan_council_triggers_every_8_turns_and_resolves():
    m = generate_map(seed=202651, nation_count=6)
    sess = SimulationSession(m)
    # Advance to turn 7 (just before turn 8 council)
    sess.step_quarters(7)
    prop = sess.build_council_proposal(sess.latest)
    assert prop is not None
    assert prop.turn == 8

    # Verify JSON parser reads council_vote cleanly
    cands = sess.build_candidates(sess.latest, "nation_1")
    assert cands["council_proposal"] is not None
    order, _, err = parse_monarch_order_json(
        '{"policy":"farm","edict":"赞成通商","council_vote":"yes"}',
        "nation_1",
        cands,
    )
    assert err is None and order is not None and order.council_vote == "yes"

    # Step turn 8 -> council resolves with rule AI votes
    snap8 = sess.step_one_quarter()
    assert snap8.council is not None
    assert snap8.council.passed is not None
    assert len(snap8.council.votes) >= 3
    assert any(ev.kind == "council" and "【沧澜会盟】" in ev.text for ev in snap8.events)
    assert snap8.era in ("合纵争霸", "霸主临朝", "乱世决战")


def test_storyteller_breaks_long_peace_streak():
    m = generate_map(seed=202652, nation_count=5)
    sess = SimulationSession(m)
    # Force 4 peaceful turns with no attacks -> storyteller must trigger narrative event
    peaceful_orders = {
        n.id: NationOrder(nation_id=n.id, policy="farm", attacks=[], diplomacy=[], edict="休养生息")
        for n in sess.latest.nations
    }
    triggered = False
    for _ in range(5):
        snap = sess.step_one_quarter(orders_override=peaceful_orders)
        if any(ev.kind == "narrative" and "【天道叙事" in ev.text for ev in snap.events):
            triggered = True
            break
    assert triggered


def test_empire_schism_splits_unstable_large_empire():
    m = generate_map(seed=202653, nation_count=5)
    sess = SimulationSession(m)
    snap0 = sess.latest
    # Give nation_1 10 provinces with very high unrest and low control
    land_ids = list(snap0.provinces.keys())
    for pid in land_ids[:10]:
        snap0.provinces[pid].owner_id = "nation_1"
        snap0.provinces[pid].unrest = 80
        snap0.provinces[pid].control = 30
    n1 = next(n for n in snap0.nations if n.id == "nation_1")
    n1.province_count = 10
    n1.unrest = 80
    n1.control = 30

    # Step a few quarters with calm orders until 30% schism roll triggers
    schism_seen = False
    for _ in range(12):
        # Keep unrest high & control low to sustain schism eligibility
        for pid, pd in sess.latest.provinces.items():
            if pd.owner_id == "nation_1":
                pd.unrest = 80
                pd.control = 30
        calm_orders = {
            n.id: NationOrder(nation_id=n.id, policy="tax", attacks=[], diplomacy=[], edict="加税")
            for n in sess.latest.nations
            if n.is_alive
        }
        snap = sess.step_one_quarter(orders_override=calm_orders)
        if any(ev.kind == "schism" and "【藩镇割据】" in ev.text for ev in snap.events):
            schism_seen = True
            assert snap.era == "乱世决战"
            break
    assert schism_seen
