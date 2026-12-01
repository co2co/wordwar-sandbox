from __future__ import annotations

from typing import Any, Callable
import numpy as np

from .schemas import (
    CouncilProposal,
    NationOrder,
    NationSnapshot,
    ProvinceDynamic,
    RelationStatus,
    SeasonType,
    SecretPact,
    SimEvent,
)


def resolve_pacts_handshake(
    *,
    next_turn: int,
    next_year: int,
    next_season: SeasonType,
    pacts: list[SecretPact],
    new_pacts: list[SecretPact] | None,
    orders: dict[str, NationOrder],
    nation_map: dict[str, NationSnapshot],
    events: list[SimEvent],
) -> None:
    # 1.5 Handshake: resolve pending pacts from previous turn, then append newly proposed pacts
    for pact in pacts:
        if pact.status != "pending":
            continue
        p_order = orders.get(pact.partner_id)
        resp = p_order.pact_response if p_order else None
        if resp and resp.pact_id == pact.id and resp.decision == "accept":
            pact.status = "active"
            pact.due_turn = next_turn + 2
            p_a = nation_map.get(pact.proposer_id)
            p_b = nation_map.get(pact.partner_id)
            if p_a and p_b:
                kind_cn = (
                    f"共击{nation_map[pact.target_id].name}"
                    if pact.kind == "joint_attack" and pact.target_id in nation_map
                    else "互不侵犯"
                )
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="pact",
                    text=f"【密约达成】{p_b.name}答应了{p_a.name}的私下提议，双方暗中缔结「{kind_cn}」密约！",
                    nation_ids=[p_a.id, p_b.id], major=False,
                ))
        else:
            # Rejected or ignored -> expires cleanly without betrayal penalty
            pact.status = "expired"

    if new_pacts:
        for npact in new_pacts:
            pacts.append(npact.model_copy(deep=True))



def resolve_diplomacy_phase(
    *,
    sess: Any,
    next_turn: int,
    next_year: int,
    next_season: SeasonType,
    orders: dict[str, NationOrder],
    nation_map: dict[str, NationSnapshot],
    diplo: dict[str, dict[str, RelationStatus]],
    hostile_pairs: set[tuple[str, str]],
    events: list[SimEvent],
    rng: np.random.Generator,
    record_grudge: Callable[[str | None, str | None, int, str], None],
) -> None:
    # 2. Diplomacy Phase
    for nid, order in orders.items():
        n = nation_map[nid]
        for da in order.diplomacy:
            tid = da.target_nation_id
            if tid not in nation_map or not nation_map[tid].is_alive or tid == nid:
                continue
            t_nat = nation_map[tid]
            curr_rel = diplo[nid].get(tid, "neutral")
            if da.action == "declare_war" and curr_rel in ("neutral", "allied", "vassal", "overlord"):
                diplo[nid][tid] = "war"
                diplo[tid][nid] = "war"
                hostile_pairs.add((nid, tid))
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="war",
                    text=f"{n.name}正式向{t_nat.name}宣战，双方开打！",
                    nation_ids=[nid, tid], major=True,
                ))
            elif da.action == "break_alliance" and curr_rel == "allied":
                diplo[nid][tid] = "neutral"
                diplo[tid][nid] = "neutral"
                record_grudge(tid, nid, 30, f"第{next_year}年撕毁盟约")
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="war",
                    text=f"{n.name}单方面撕毁了与{t_nat.name}的盟约！",
                    nation_ids=[nid, tid], major=True,
                ))
            elif da.action == "propose_peace" and curr_rel == "war":
                t_wars = sum(1 for oid, r in diplo.get(tid, {}).items() if r == "war" and nation_map[oid].is_alive)
                accept_p = 0.55
                if t_wars >= 2:
                    accept_p += 0.30
                if t_nat.unrest >= 35 or t_nat.manpower <= n.manpower:
                    accept_p += 0.20
                if t_nat.manpower > n.manpower * 1.8 and t_wars == 1:
                    accept_p -= 0.35
                if rng.random() < max(0.1, min(0.95, accept_p)):
                    diplo[nid][tid] = "truce"
                    diplo[tid][nid] = "truce"
                    pair = (nid, tid) if nid < tid else (tid, nid)
                    sess.truces[pair] = next_turn + 4
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="peace",
                        text=f"{n.name}和{t_nat.name}谈妥停战，休战一年。",
                        nation_ids=[nid, tid], major=True,
                    ))
                else:
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="peace",
                        text=f"{t_nat.name}拒绝了{n.name}的停战议和，战事继续。",
                        nation_ids=[nid, tid], major=False,
                    ))
            elif da.action == "propose_alliance" and curr_rel == "neutral":
                n_enemies = {oid for oid, r in diplo.get(nid, {}).items() if r == "war" and nation_map[oid].is_alive}
                t_enemies = {oid for oid, r in diplo.get(tid, {}).items() if r == "war" and nation_map[oid].is_alive}
                accept_p = 0.45
                if n_enemies & t_enemies:
                    accept_p += 0.35
                if t_enemies:
                    accept_p += 0.15
                if n.province_count >= 8:
                    accept_p -= 0.25
                if n.reputation < 80:
                    accept_p -= (80 - n.reputation) * 0.012
                t_traits = set(t_nat.monarch.traits) if t_nat.monarch else set()
                if "suspicious" in t_traits:
                    accept_p -= 0.15
                if "honorable" in t_traits and n.reputation >= 90:
                    accept_p += 0.10
                if rng.random() < max(0.05, min(0.95, accept_p)):
                    diplo[nid][tid] = "allied"
                    diplo[tid][nid] = "allied"
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="alliance",
                        text=f"{n.name}和{t_nat.name}正式结盟，准备联手行动。",
                        nation_ids=[nid, tid], major=True,
                    ))
                else:
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="alliance",
                        text=f"{t_nat.name}权衡利弊后，拒绝了{n.name}的结盟提议。",
                        nation_ids=[nid, tid], major=False,
                    ))
            elif da.action == "demand_vassal" and curr_rel in ("neutral", "war"):
                overwhelming = (n.manpower >= max(1, t_nat.manpower) * 1.8 and n.province_count > t_nat.province_count) or (
                    t_nat.province_count <= 2 and n.manpower >= max(1, t_nat.manpower) * 1.5
                )
                if overwhelming:
                    diplo[tid][nid] = "vassal"
                    diplo[nid][tid] = "overlord"
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="vassal",
                        text=f"{t_nat.name}迫于实力悬殊向{n.name}屈服称臣，此后每季上贡 15% 税收！",
                        nation_ids=[nid, tid], major=True,
                    ))
                else:
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="vassal",
                        text=f"{t_nat.name}强硬拒绝了{n.name}的称臣要求！",
                        nation_ids=[nid, tid], major=False,
                    ))



def resolve_council_phase(
    *,
    sess: Any,
    next_turn: int,
    next_year: int,
    next_season: SeasonType,
    council_result: CouncilProposal | None,
    nations: list[NationSnapshot],
    nation_map: dict[str, NationSnapshot],
    orders: dict[str, NationOrder],
    provs: dict[str, ProvinceDynamic],
    diplo: dict[str, dict[str, RelationStatus]],
    hostile_pairs: set[tuple[str, str]],
    events: list[SimEvent],
) -> None:
    # 2.9 Canglan Council Resolution (every 8 quarters when >=3 nations alive)
    if council_result is not None:
        yes_ids: list[str] = []
        no_ids: list[str] = []
        for n in nations:
            if not n.is_alive:
                continue
            v = orders.get(n.id).council_vote if n.id in orders else None
            vote: CouncilVoteType = v if v in ("yes", "no", "abstain") else "abstain"
            council_result.votes[n.id] = vote
            if vote == "yes":
                yes_ids.append(n.id)
            elif vote == "no":
                no_ids.append(n.id)

        passed = len(yes_ids) > len(no_ids)
        council_result.passed = passed
        yes_names = "、".join(nation_map[i].name for i in yes_ids) or "无"
        no_names = "、".join(nation_map[i].name for i in no_ids) or "无"

        if passed:
            if council_result.kind == "sanction_hegemon" and council_result.target_nation_id in nation_map:
                tgt = nation_map[council_result.target_nation_id]
                tgt.reputation = max(0, tgt.reputation - 10)
                for yid in yes_ids:
                    if yid == tgt.id:
                        continue
                    diplo[yid][tgt.id] = "war"
                    diplo[tgt.id][yid] = "war"
                    hostile_pairs.add((yid, tgt.id))
                council_result.outcome_text = (
                    f"会盟通过「{council_result.title}」（赞成:{yes_names}；反对:{no_names}）！"
                    f"赞成诸侯联合对{tgt.name}宣战讨逆，{tgt.name}信誉降至 {tgt.reputation}。"
                )
            elif council_result.kind == "condemn_oathbreaker" and council_result.target_nation_id in nation_map:
                tgt = nation_map[council_result.target_nation_id]
                tgt.treasury = max(0, tgt.treasury - 350)
                for pid, pd in provs.items():
                    if pd.owner_id == tgt.id:
                        pd.unrest = min(95, pd.unrest + 10)
                council_result.outcome_text = (
                    f"会盟通过「{council_result.title}」（赞成:{yes_names}；反对:{no_names}）！"
                    f"{tgt.name}遭诸侯联合封锁制裁，国库折损 350、举国动荡大增。"
                )
            else:
                for n in nations:
                    if not n.is_alive:
                        continue
                    has_port = any(sess.prov_static[pid].is_port for pid, pd in provs.items() if pd.owner_id == n.id)
                    n.treasury += 320 if has_port else 180
                council_result.outcome_text = (
                    f"会盟通过「{council_result.title}」（赞成:{yes_names}；反对:{no_names}）！"
                    f"沧澜海陆商路大开，天下诸侯国库喜获通商红利。"
                )
        else:
            council_result.outcome_text = (
                f"沧澜会盟否决了「{council_result.title}」（赞成 {len(yes_ids)} 票，反对 {len(no_ids)} 票），诸侯不欢而散。"
            )

        events.append(SimEvent(
            turn=next_turn, year=next_year, season=next_season, kind="council",
            text=f"【沧澜会盟】{council_result.outcome_text}",
            nation_ids=[n.id for n in nations if n.is_alive], major=True,
        ))



def resolve_pact_evaluation(
    *,
    next_turn: int,
    next_year: int,
    next_season: SeasonType,
    pacts: list[SecretPact],
    nation_map: dict[str, NationSnapshot],
    provs: dict[str, ProvinceDynamic],
    hostile_pairs: set[tuple[str, str]],
    events: list[SimEvent],
    record_grudge: Callable[[str | None, str | None, int, str], None],
) -> None:
    # 5.5 Secret Pact Evaluation (Fulfillment & Betrayal Tracking)
    for pact in pacts:
        if pact.status != "active":
            continue
        p_a = nation_map.get(pact.proposer_id)
        p_b = nation_map.get(pact.partner_id)
        if not p_a or not p_b or not p_a.is_alive or not p_b.is_alive:
            pact.status = "expired"
            continue

        # Direct betrayal: either side declared war or attacked the other during an active pact
        betrayer_id: str | None = None
        victim_id: str | None = None
        if (p_a.id, p_b.id) in hostile_pairs:
            betrayer_id, victim_id = p_a.id, p_b.id
        elif (p_b.id, p_a.id) in hostile_pairs:
            betrayer_id, victim_id = p_b.id, p_a.id

        if betrayer_id and victim_id:
            betrayer = nation_map[betrayer_id]
            victim = nation_map[victim_id]
            pact.status = "betrayed"
            betrayer.reputation = max(0, betrayer.reputation - 25)
            record_grudge(victim.id, betrayer.id, 35, f"第{next_year}年背刺密约")
            b_traits = set(betrayer.monarch.traits) if betrayer.monarch else set()
            v_traits = set(victim.monarch.traits) if victim.monarch else set()
            b_unrest = 4 if "treacherous" in b_traits else 8
            v_unrest = 3 if "suspicious" in v_traits else 6
            for pid, pd in provs.items():
                if pd.owner_id == betrayer.id:
                    pd.unrest = min(95, pd.unrest + b_unrest)
                elif pd.owner_id == victim.id:
                    pd.unrest = min(95, pd.unrest + v_unrest)
            events.append(SimEvent(
                turn=next_turn, year=next_year, season=next_season, kind="betrayal",
                text=(
                    f"【背刺丑闻】{betrayer.name}公然撕毁与{victim.name}的私下密约，背后捅刀发动突袭！"
                    f"{betrayer.name}天下信誉暴跌至 {betrayer.reputation}。"
                ),
                nation_ids=[betrayer.id, victim.id], major=True,
            ))
            continue

        if pact.kind == "joint_attack" and pact.target_id:
            tgt = nation_map.get(pact.target_id)
            if not tgt or not tgt.is_alive:
                pact.status = "expired"
                continue
            if (p_a.id, tgt.id) in hostile_pairs:
                pact.proposer_acted = True
            if (p_b.id, tgt.id) in hostile_pairs:
                pact.partner_acted = True

            if pact.proposer_acted and pact.partner_acted:
                pact.status = "fulfilled"
                for side in (p_a, p_b):
                    s_traits = set(side.monarch.traits) if side.monarch else set()
                    bonus = 10 if "honorable" in s_traits else 6
                    side.reputation = min(100, side.reputation + bonus)
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="pact",
                    text=f"【合纵成事】{p_a.name}与{p_b.name}按密约夹击{tgt.name}，两家守信履约、声望大增！",
                    nation_ids=[p_a.id, p_b.id, tgt.id], major=True,
                ))
            elif next_turn >= pact.due_turn:
                if pact.proposer_acted != pact.partner_acted:
                    acted = p_a if pact.proposer_acted else p_b
                    slacker = p_b if pact.proposer_acted else p_a
                    pact.status = "betrayed"
                    slacker.reputation = max(0, slacker.reputation - 18)
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="betrayal",
                        text=(
                            f"【爽约卖友】{acted.name}依密约出兵攻打{tgt.name}，{slacker.name}却坐山观虎斗公然爽约！"
                            f"{slacker.name}天下信誉降至 {slacker.reputation}。"
                        ),
                        nation_ids=[acted.id, slacker.id, tgt.id], major=True,
                    ))
                else:
                    pact.status = "expired"
        elif pact.kind == "non_aggression" and next_turn >= pact.due_turn:
            pact.status = "fulfilled"
            for side in (p_a, p_b):
                s_traits = set(side.monarch.traits) if side.monarch else set()
                bonus = 6 if "honorable" in s_traits else 4
                side.reputation = min(100, side.reputation + bonus)
            events.append(SimEvent(
                turn=next_turn, year=next_year, season=next_season, kind="pact",
                text=f"【密约期满】{p_a.name}与{p_b.name}恪守互不侵犯密约直至期满，双方声望提升。",
                nation_ids=[p_a.id, p_b.id], major=False,
            ))

