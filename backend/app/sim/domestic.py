from __future__ import annotations

from typing import Any, Callable
import numpy as np

from .catalog import BUILDINGS_CATALOG, LAWS_CATALOG, POACH_COST, RANSOM_FEE
from .schemas import (
    HeroRecord,
    NationOrder,
    NationSnapshot,
    ProvinceDynamic,
    RelationStatus,
    SeasonType,
    SimEvent,
)


def resolve_prisoner_and_poach_phase(
    *,
    next_turn: int,
    next_year: int,
    next_season: SeasonType,
    orders: dict[str, NationOrder],
    nation_map: dict[str, NationSnapshot],
    heroes: list[HeroRecord],
    hero_map: dict[str, HeroRecord],
    provs: dict[str, ProvinceDynamic],
    events: list[SimEvent],
    rng: np.random.Generator,
    record_grudge: Callable[[str | None, str | None, int, str], None],
) -> None:
    # 2.8 Prisoner Handling (Recruit / Execute / Ransom) & Hero Poaching
    for nid, order in orders.items():
        actor = nation_map[nid]
        if not actor.is_alive:
            continue
        a_traits = set(actor.monarch.traits) if actor.monarch else set()
        has_strat = any(h.status == "active" and h.nation_id == nid and h.role == "strategist" for h in heroes)

        if order.prisoner_action is not None:
            pa = order.prisoner_action
            target_h = hero_map.get(pa.hero_id)
            if target_h and target_h.status == "captured" and target_h.captor_id == nid:
                orig_nat = nation_map.get(target_h.nation_id)
                orig_name = orig_nat.name if orig_nat else target_h.nation_id
                if pa.action == "recruit":
                    chance = (100 - target_h.loyalty) * 0.014
                    if "benevolent" in a_traits:
                        chance += 0.18
                    if has_strat:
                        chance += 0.12
                    if orig_nat and not orig_nat.is_alive:
                        chance += 0.35
                    if rng.random() < max(0.15, min(0.92, chance)):
                        target_h.nation_id = nid
                        target_h.captor_id = None
                        target_h.status = "active"
                        target_h.captured_turns = 0
                        target_h.loyalty = 74
                        events.append(SimEvent(
                            turn=next_turn, year=next_year, season=next_season, kind="hero",
                            text=f"【名将归降】原{orig_name}{target_h.title}{target_h.name}感念礼遇，正式投降归顺{actor.name}！",
                            nation_ids=[x for x in [nid, orig_nat.id if orig_nat else None] if x], major=True,
                        ))
                    else:
                        if target_h.loyalty > 35:
                            target_h.loyalty = max(35, target_h.loyalty - 4)
                        events.append(SimEvent(
                            turn=next_turn, year=next_year, season=next_season, kind="hero",
                            text=f"{actor.name}劝降俘虏{target_h.name}遭到拒绝，对方仍心怀故主。",
                            nation_ids=[nid], major=False,
                        ))
                elif pa.action == "execute":
                    target_h.status = "dead"
                    target_h.captor_id = None
                    target_h.captured_turns = 0
                    actor.reputation = max(0, actor.reputation - 5)
                    if orig_nat:
                        record_grudge(orig_nat.id, nid, 35, f"第{next_year}年斩杀{target_h.name}")
                    for pid, pd in provs.items():
                        if pd.owner_id == nid:
                            pd.control = min(98, pd.control + 3)
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="hero",
                        text=f"【阵前斩将】{actor.name}下令将俘虏{orig_name}{target_h.title}{target_h.name}斩首示众，震慑诸侯！",
                        nation_ids=[x for x in [nid, orig_nat.id if orig_nat else None] if x], major=True,
                    ))
                elif pa.action == "ransom" and orig_nat and orig_nat.is_alive and orig_nat.treasury >= RANSOM_FEE:
                    orig_nat.treasury -= RANSOM_FEE
                    actor.treasury += RANSOM_FEE
                    target_h.status = "active"
                    target_h.captor_id = None
                    target_h.captured_turns = 0
                    target_h.loyalty = min(98, target_h.loyalty + 10)
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="hero",
                        text=f"【重金赎将】{orig_name}支付 {RANSOM_FEE} 钱向{actor.name}赎回{target_h.title}{target_h.name}，君臣重聚！",
                        nation_ids=[nid, orig_nat.id], major=True,
                    ))

        if order.poach_hero_id and actor.treasury >= POACH_COST:
            ph = hero_map.get(order.poach_hero_id)
            if ph and ph.status == "active" and ph.nation_id != nid and ph.loyalty <= 68:
                actor.treasury -= POACH_COST
                old_nat = nation_map.get(ph.nation_id)
                old_name = old_nat.name if old_nat else ph.nation_id
                poach_p = (78 - ph.loyalty) * 0.016 + (0.14 if has_strat else 0.0)
                if "mercantile" in a_traits or "treacherous" in a_traits:
                    poach_p += 0.10
                if rng.random() < max(0.18, min(0.88, poach_p)):
                    ph.nation_id = nid
                    ph.loyalty = 76
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="hero",
                        text=f"【重金策反】{actor.name}暗中砸下重金，成功挖角{old_name}{ph.title}{ph.name}连夜叛逃投诚！",
                        nation_ids=[x for x in [nid, old_nat.id if old_nat else None] if x], major=True,
                    ))
                else:
                    ph.loyalty = max(20, ph.loyalty - 5)
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="hero",
                        text=f"{actor.name}试图重金策反{old_name}的{ph.name}遭到婉拒，但暗中已埋下猜忌。",
                        nation_ids=[nid], major=False,
                    ))



def resolve_domestic_phase(
    *,
    sess: Any,
    next_turn: int,
    next_year: int,
    next_season: SeasonType,
    nations: list[NationSnapshot],
    nation_map: dict[str, NationSnapshot],
    orders: dict[str, NationOrder],
    provs: dict[str, ProvinceDynamic],
    diplo: dict[str, dict[str, RelationStatus]],
    heroes: list[HeroRecord],
    events: list[SimEvent],
) -> None:
    # 3. Domestic Production, Season Yields, Control & Unrest, Recruitment
    food_mult = 1.45 if next_season == "autumn" else (1.10 if next_season == "spring" else 0.90)
    trade_mult = 1.25 if next_season == "summer" else 1.00

    for n in nations:
        if not n.is_alive:
            continue
        order = orders[n.id]
        n.last_policy = order.policy
        n.last_edict = order.edict
        owned = [pid for pid, pd in provs.items() if pd.owner_id == n.id]
        if not owned:
            n.is_alive = False
            continue

        # 2.5 Enact / Repeal Law & Construct Strategic Building
        if order.repeal_law and order.repeal_law in n.laws and order.repeal_law in LAWS_CATALOG:
            n.laws.remove(order.repeal_law)
            for pid in owned:
                provs[pid].unrest = min(95, provs[pid].unrest + 3)
            events.append(SimEvent(
                turn=next_turn, year=next_year, season=next_season, kind="policy",
                text=f"{n.name}废止了「{LAWS_CATALOG[order.repeal_law]['name']}」法典。",
                nation_ids=[n.id], major=False,
            ))

        if order.enact_law and order.enact_law in LAWS_CATALOG and order.enact_law not in n.laws:
            info = LAWS_CATALOG[order.enact_law]
            excl_id = info.get("excl")
            if excl_id and excl_id in n.laws:
                n.laws.remove(excl_id)
                for pid in owned:
                    provs[pid].unrest = min(95, provs[pid].unrest + 4)
            n.laws.append(order.enact_law)
            events.append(SimEvent(
                turn=next_turn, year=next_year, season=next_season, kind="policy",
                text=f"{n.name}颁布新法典「{info['name']}」（{info['desc']}）！",
                nation_ids=[n.id], major=True,
            ))

        if order.build and order.build in BUILDINGS_CATALOG and order.build not in n.buildings:
            binfo = BUILDINGS_CATALOG[order.build]
            if n.treasury >= binfo["cost"]:
                n.treasury -= binfo["cost"]
                n.buildings.append(order.build)
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="policy",
                    text=f"{n.name}耗资 {binfo['cost']} 建成战略基建「{binfo['name']}」！",
                    nation_ids=[n.id], major=True,
                ))

        law_set = set(n.laws)
        bld_set = set(n.buildings)
        trait_set = set(n.monarch.traits) if n.monarch else set()
        active_strats = [h for h in heroes if h.status == "active" and h.nation_id == n.id and h.role == "strategist"]
        strat_bonus = max(((h.wit - 60) * 0.0025 for h in active_strats), default=0.0)
        # 负面君主特质对麾下名将忠诚的侵蚀（逼反名将 / 兔死狗烹）
        if "tyrannical" in trait_set or "paranoid_purger" in trait_set:
            loy_drop = (2 if "tyrannical" in trait_set else 0) + (3 if "paranoid_purger" in trait_set else 0)
            for h in heroes:
                if h.status == "active" and h.nation_id == n.id:
                    h.loyalty = max(20, h.loyalty - loy_drop)
        prev_treasury = n.treasury
        prev_food = n.food

        gold_in = 0.0
        food_in = 0.0
        for pid in owned:
            ps = sess.prov_static[pid]
            pd = provs[pid]
            eff = 0.45 + 0.55 * (pd.control / 100.0)
            g_y = ps.gold_yield * (1.0 + pd.development / 120.0) * eff
            f_y = ps.food_yield * (1.0 + pd.development / 150.0) * eff * food_mult
            if strat_bonus > 0:
                g_y *= (1.0 + strat_bonus)
                f_y *= (1.0 + strat_bonus)
            if "ambitious" in trait_set:
                g_y *= 1.08
                f_y *= 1.08
            if "mercantile" in trait_set:
                g_y *= 1.12
            if "benevolent" in trait_set:
                pd.unrest = max(0, pd.unrest - 2)
                pd.control = min(98, pd.control + 1)
            if "bellicose" in trait_set:
                pd.unrest = min(95, pd.unrest + 1)
            if "honorable" in trait_set:
                pd.control = min(98, pd.control + 1)
            if "tyrannical" in trait_set:
                pd.unrest = min(95, pd.unrest + 3)
            if "extravagant" in trait_set:
                g_y *= 0.85
            if "reckless" in trait_set:
                pd.unrest = min(95, pd.unrest + 2)
            if "vengeful" in trait_set:
                pd.unrest = min(95, pd.unrest + 1)
            if "corrupt" in trait_set:
                g_y *= 0.88
                pd.control = max(12, pd.control - 2)
            if ps.is_port:
                g_y *= trade_mult
                if "maritime_trade" in law_set:
                    g_y *= 1.35
                if "shipyard" in bld_set:
                    g_y *= 1.25
            if "agrarian_focus" in law_set:
                f_y *= 1.25
                g_y *= 0.88
                pd.unrest = max(0, pd.unrest - 2)
            if "conscription" in law_set:
                f_y *= 0.88
                pd.unrest = min(95, pd.unrest + 3)
            if "iron_rule" in law_set:
                pd.control = min(98, pd.control + 4)
                pd.unrest = min(95, pd.unrest + 3)
            if "light_tax" in law_set:
                g_y *= 0.85
                pd.unrest = max(0, pd.unrest - 4)
            if "granary" in bld_set:
                f_y *= 1.25
            if "relay_station" in bld_set:
                pd.control = min(98, pd.control + 2)

            if order.policy == "tax":
                g_y *= 1.25
                pd.unrest = min(95, pd.unrest + 3)
            elif order.policy == "farm":
                f_y *= 1.25
                pd.development = min(98, pd.development + (2 if next_season == "spring" else 1))
            elif order.policy == "trade" and ps.is_port:
                g_y *= 1.35
            elif order.policy == "pacify":
                pd.control = min(98, pd.control + 5)
                pd.unrest = max(0, pd.unrest - 6)
            elif order.policy == "fortify":
                pd.control = min(98, pd.control + 2)

            # Over-extension natural control drag for huge empires (halved with relay_station)
            if len(owned) > 8 and not pd.is_capital:
                if "relay_station" not in bld_set or (next_turn % 2 == 0):
                    pd.control = max(30, pd.control - 1)

            gold_in += g_y * 4.5
            food_in += f_y * 4.2

        total_garrison = sum(provs[pid].garrison for pid in owned)
        upkeep_gold = total_garrison * 0.018 * (1.25 if "elite_army" in law_set else 1.0)
        upkeep_food = total_garrison * 0.025 * (1.15 if next_season == "winter" else 1.0)

        n.treasury = max(0, int(n.treasury + gold_in - upkeep_gold))
        n.food = max(0, int(n.food + food_in - upkeep_food))

        # Vassal pays 15% gold income tribute to living overlord
        overlord_id = next((oid for oid, r in diplo.get(n.id, {}).items() if r == "vassal" and nation_map[oid].is_alive), None)
        if overlord_id and gold_in > 0:
            tribute = int(gold_in * 0.15)
            actual = min(tribute, n.treasury)
            n.treasury -= actual
            nation_map[overlord_id].treasury += actual

        n.gold_delta = n.treasury - prev_treasury
        n.food_delta = n.food - prev_food

        # Food shortage causes unrest & slight attrition
        if n.food == 0:
            for pid in owned:
                provs[pid].unrest = min(95, provs[pid].unrest + 5)
                provs[pid].garrison = max(200, int(provs[pid].garrison * 0.92))

        # Recruitment distributed toward border/capital provinces
        recruit_spend = int(n.treasury * order.recruit_ratio)
        if recruit_spend >= 40 and n.food >= 150:
            rate = 4.2 if order.policy == "recruit" else 3.2
            if "conscription" in law_set:
                rate *= 1.40
            if "armory" in bld_set:
                rate *= 1.18
            new_troops = int(recruit_spend * rate)
            n.treasury -= recruit_spend
            # Prioritize capital & frontline provinces
            frontline = [
                pid for pid in owned
                if any(provs[nb].owner_id != n.id for nb in sess.prov_static[pid].neighbors if nb in provs)
                or provs[pid].is_capital
            ] or owned
            per_p = max(1, new_troops // len(frontline))
            for pid in frontline:
                provs[pid].garrison = min(9000, provs[pid].garrison + per_p)



def resolve_prisoner_escape_phase(
    *,
    next_turn: int,
    next_year: int,
    next_season: SeasonType,
    heroes: list[HeroRecord],
    nation_map: dict[str, NationSnapshot],
    events: list[SimEvent],
    rng: np.random.Generator,
) -> None:
    # 6.4 Prisoner Escape Over Time (ROTK-style jailbreak: prevents infinite grind-to-100% recruit)
    for h in heroes:
        if h.status != "captured":
            continue
        captor = nation_map.get(h.captor_id) if h.captor_id else None
        orig = nation_map.get(h.nation_id)
        # If captor was eliminated, prisoner automatically breaks free
        if captor is None or not captor.is_alive:
            h.captor_id = None
            h.captured_turns = 0
            if orig and orig.is_alive:
                h.status = "active"
                h.loyalty = min(98, h.loyalty + 8)
            else:
                h.status = "dead"
            continue

        h.captured_turns += 1
        escape_p = 0.08 + h.captured_turns * 0.12 + max(0.0, (h.loyalty - 50) * 0.005)
        if captor.control < 60:
            escape_p += 0.15
        if "iron_rule" in captor.laws:
            escape_p -= 0.08
        if orig is None or not orig.is_alive:
            escape_p *= 0.55

        if h.captured_turns >= 5 or rng.random() < max(0.08, min(0.92, escape_p)):
            turns_held = h.captured_turns
            captor_name = captor.name
            h.captor_id = None
            h.captured_turns = 0
            if orig and orig.is_alive:
                h.status = "active"
                h.loyalty = min(98, h.loyalty + 8)
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="hero",
                    text=(
                        f"【千里走单骑】{orig.name}{h.title}{h.name}被{captor_name}关押 {turns_held} 季后伺机越狱脱逃，"
                        f"星夜奔回故主帐下，忠心更坚！"
                    ),
                    nation_ids=[orig.id, captor.id], major=True,
                ))
            else:
                h.status = "dead"
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="hero",
                    text=f"【挂印隐退】亡国名臣{h.name}趁夜逃出{captor_name}大牢，从此隐姓埋名、淡出乱世。",
                    nation_ids=[captor.id], major=True,
                ))

