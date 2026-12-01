from __future__ import annotations

from typing import Any, Callable
import numpy as np

from .catalog import TERRAIN_DEF_BONUS
from .schemas import (
    AttackOrder,
    BattleRecord,
    HeroRecord,
    NationOrder,
    NationSnapshot,
    ProvinceDynamic,
    RelationStatus,
    SeasonType,
    SimEvent,
    TurnSnapshot,
)


def resolve_combat_phase(
    *,
    sess: Any,
    prev: TurnSnapshot,
    next_turn: int,
    next_year: int,
    next_season: SeasonType,
    orders: dict[str, NationOrder],
    nation_map: dict[str, NationSnapshot],
    provs: dict[str, ProvinceDynamic],
    diplo: dict[str, dict[str, RelationStatus]],
    heroes: list[HeroRecord],
    hostile_pairs: set[tuple[str, str]],
    capital_fallen_nations: set[str],
    last_conqueror: dict[str, str],
    events: list[SimEvent],
    battles: list[BattleRecord],
    rng: np.random.Generator,
    record_grudge: Callable[[str | None, str | None, int, str], None],
) -> None:
    # 5. Combat & Conquest Phase (merge multi-prong attacks from the same nation onto the same target province)
    for nid, order in orders.items():
        attacker = nation_map[nid]
        if not attacker.is_alive:
            continue

        grouped_attacks: dict[str, list[AttackOrder]] = {}
        for atk in order.attacks:
            grouped_attacks.setdefault(atk.target_province_id, []).append(atk)

        for dst_pid, atk_group in grouped_attacks.items():
            dst_p = provs.get(dst_pid)
            if not dst_p or dst_p.owner_id == nid:
                continue

            def_id = dst_p.owner_id
            if def_id is not None:
                curr_rel = diplo.get(nid, {}).get(def_id, "neutral")
                if curr_rel in ("truce", "allied", "vassal", "overlord"):
                    continue

            prongs: list[dict[str, Any]] = []
            for atk in atk_group:
                src_p = provs.get(atk.from_province_id)
                if not src_p or src_p.owner_id != nid:
                    continue
                if atk.is_naval:
                    if not sess.prov_static[atk.from_province_id].is_port or not sess.prov_static[dst_pid].is_port:
                        continue
                prong_sent = min(atk.troops, max(0, src_p.garrison - 300))
                if prong_sent < 300:
                    continue
                src_p.garrison -= prong_sent
                edge_pair = (
                    (atk.from_province_id, dst_pid)
                    if atk.from_province_id < dst_pid
                    else (dst_pid, atk.from_province_id)
                )
                is_river_crossing = (not atk.is_naval) and (edge_pair in sess.river_edges)
                prongs.append({
                    "atk": atk,
                    "src_p": src_p,
                    "sent": prong_sent,
                    "is_naval": atk.is_naval,
                    "is_river_crossing": is_river_crossing,
                })

            if not prongs:
                continue

            sent = sum(p["sent"] for p in prongs)
            lead_prong = max(prongs, key=lambda p: p["sent"])
            all_naval = all(p["is_naval"] for p in prongs)
            any_river_crossing = any(p["is_river_crossing"] for p in prongs)

            def_troops = dst_p.garrison
            dst_static = sess.prov_static[dst_pid]

            # Terrain + Season + Capital + Naval + Law & Building combat multipliers
            atk_laws = set(attacker.laws)
            atk_blds = set(attacker.buildings)
            atk_traits = set(attacker.monarch.traits) if attacker.monarch else set()
            def_nat = nation_map.get(def_id) if def_id else None
            def_laws = set(def_nat.laws) if def_nat else set()
            def_blds = set(def_nat.buildings) if def_nat else set()
            def_traits = set(def_nat.monarch.traits) if (def_nat and def_nat.monarch) else set()
            atk_gens = [h for h in heroes if h.status == "active" and h.nation_id == nid and h.role == "general"]
            atk_gen = max(atk_gens, key=lambda h: h.valor) if atk_gens else None
            def_gens = [h for h in heroes if h.status == "active" and h.nation_id == def_id and h.role == "general"] if def_id else []
            def_gen = max(def_gens, key=lambda h: h.valor) if def_gens else None
            pre_turn_owner = prev.provinces[dst_pid].owner_id if dst_pid in prev.provinces else None
            if def_id is not None and pre_turn_owner == def_id:
                hostile_pairs.add((nid, def_id))

            atk_res = {sess.prov_static[pid].resource for pid, pd in provs.items() if pd.owner_id == nid and sess.prov_static[pid].resource}
            def_res = {sess.prov_static[pid].resource for pid, pd in provs.items() if def_id and pd.owner_id == def_id and sess.prov_static[pid].resource}

            base_atk_mult = 1.0
            if atk_gen is not None:
                base_atk_mult += max(0.04, (atk_gen.valor - 60) * 0.004)
            if "bellicose" in atk_traits:
                base_atk_mult += 0.10
            if "reckless" in atk_traits:
                base_atk_mult += 0.08
            if "vengeful" in atk_traits:
                base_atk_mult += 0.10
            if "indecisive" in atk_traits:
                base_atk_mult -= 0.10
            if "timid" in atk_traits:
                base_atk_mult -= 0.14
            if "elite_army" in atk_laws:
                base_atk_mult += 0.15
            if "armory" in atk_blds:
                base_atk_mult += 0.15

            weighted_atk_power_base = 0.0
            for p in prongs:
                p_mult = base_atk_mult
                if not p["is_naval"] and "horses" in atk_res:
                    p_mult += 0.10
                if p["is_naval"] and "timber" in atk_res:
                    p_mult += 0.12
                if p["is_naval"] and "maritime_trade" in atk_laws:
                    p_mult += 0.12
                if p["is_river_crossing"] and next_season != "winter":
                    p_mult *= 0.85  # River crossing penalty; frozen in winter allows ice-crossing surprise!
                weighted_atk_power_base += p["sent"] * p_mult
            atk_mult = weighted_atk_power_base / sent

            def_mult = TERRAIN_DEF_BONUS.get(dst_static.terrain, 1.0)
            if "iron" in def_res:
                def_mult += 0.08
            if dst_static.is_chokepoint:
                def_mult += 0.25  # Rare strategic pass fortification bonus
            if dst_static.landmark == "fortress":
                def_mult += 0.35
            if def_gen is not None:
                def_mult += max(0.04, (def_gen.valor - 60) * 0.0035)
            if "cautious" in def_traits:
                def_mult += 0.12
            if "reckless" in def_traits:
                def_mult -= 0.12
            if "timid" in def_traits:
                def_mult += 0.05
            if dst_p.is_capital:
                def_mult += 0.20
            if next_season == "winter":
                def_mult += 0.22
            if all_naval and next_season != "summer" and "shipyard" not in atk_blds:
                def_mult += 0.14
            if def_id and orders.get(def_id) and orders[def_id].policy == "fortify":
                def_mult += 0.15
            if "elite_army" in def_laws:
                def_mult += 0.15
            if "armory" in def_blds:
                def_mult += 0.15
            if not all_naval and "maritime_trade" in def_laws:
                def_mult = max(0.85, def_mult - 0.10)

            atk_power = sent * atk_mult * float(rng.uniform(0.92, 1.10))
            def_power = max(150.0, def_troops * def_mult * float(rng.uniform(0.92, 1.08)))

            captured = atk_power > def_power
            if captured:
                atk_loss = int(sent * min(0.65, (def_power / max(atk_power, 1.0)) * 0.58))
                def_loss = int(def_troops * 0.78)
                survivors = max(250, sent - atk_loss)
                old_owner_name = nation_map[def_id].name if (def_id and def_id in nation_map) else "无主守军"
                if dst_p.is_capital and def_id is not None:
                    capital_fallen_nations.add(def_id)
                    record_grudge(def_id, nid, 40, f"第{next_year}年攻破旧都{dst_static.name}")
                elif def_id is not None:
                    if dst_static.landmark:
                        record_grudge(def_id, nid, 15, f"第{next_year}年夺取{dst_static.landmark_name}")
                    else:
                        record_grudge(def_id, nid, 6, f"第{next_year}年夺取{dst_static.name}")
                if def_id is not None:
                    last_conqueror[def_id] = nid
                dst_p.owner_id = nid
                dst_p.garrison = survivors
                dst_p.control = max(35, dst_p.control - 18)
                dst_p.unrest = min(85, dst_p.unrest + 14)
                dst_p.is_capital = False
                lead_str = f"大将{atk_gen.name}率兵" if atk_gen else "派兵"
                if atk_gen:
                    atk_gen.wins += 1
                prong_str = f"{len(prongs)}路合击" if len(prongs) >= 2 else ""
                move_verb = "渡海" if all_naval else ("踏冰渡河" if (any_river_crossing and next_season == "winter") else "")
                lm_suffix = f"【夺取{dst_static.landmark_name}！】" if dst_static.landmark_name else ""
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="capture",
                    text=f"{attacker.name}{lead_str}{prong_str}{move_verb}拿下了{dst_static.name}（原属{old_owner_name}）！{lm_suffix}",
                    nation_ids=[x for x in [nid, def_id] if x],
                    major=(def_id is not None or bool(dst_static.landmark)),
                ))
                # Battlefield hero capture / KIA roll on defeated defender's general
                if def_gen is not None and def_id is not None:
                    def_gen.loyalty = max(20, def_gen.loyalty - 6)
                    roll = float(rng.random())
                    if roll < 0.06:
                        def_gen.status = "dead"
                        record_grudge(def_id, nid, 25, f"第{next_year}年击杀{def_gen.name}")
                        events.append(SimEvent(
                            turn=next_turn, year=next_year, season=next_season, kind="hero",
                            text=f"【大将阵亡】{old_owner_name}{def_gen.title}{def_gen.name}在{dst_static.name}血战中力竭阵亡！",
                            nation_ids=[nid, def_id], major=True,
                        ))
                    elif roll < 0.28:
                        def_gen.status = "captured"
                        def_gen.captor_id = nid
                        def_gen.captured_turns = 0
                        record_grudge(def_id, nid, 18, f"第{next_year}年生擒{def_gen.name}")
                        events.append(SimEvent(
                            turn=next_turn, year=next_year, season=next_season, kind="hero",
                            text=f"【生擒名将】{old_owner_name}{def_gen.title}{def_gen.name}在{dst_static.name}之战中被{attacker.name}生擒活捉，押入大牢！",
                            nation_ids=[nid, def_id], major=True,
                        ))
            else:
                atk_loss = int(sent * 0.62)
                def_loss = int(def_troops * min(0.55, (atk_power / max(def_power, 1.0)) * 0.45))
                dst_p.garrison = max(200, def_troops - def_loss)
                retreat_total = max(0, sent - atk_loss)
                retreat_assigned = 0
                for idx, p in enumerate(prongs):
                    if idx == len(prongs) - 1:
                        share = retreat_total - retreat_assigned
                    else:
                        share = int(round(retreat_total * (p["sent"] / sent)))
                        retreat_assigned += share
                    p["src_p"].garrison += max(0, share)
                if def_gen:
                    def_gen.wins += 1
                if atk_gen is not None and def_id is not None:
                    atk_gen.loyalty = max(20, atk_gen.loyalty - 5)
                    roll = float(rng.random())
                    if roll < 0.14:
                        atk_gen.status = "captured"
                        atk_gen.captor_id = def_id
                        atk_gen.captured_turns = 0
                        def_name = nation_map[def_id].name if def_id in nation_map else def_id
                        events.append(SimEvent(
                            turn=next_turn, year=next_year, season=next_season, kind="hero",
                            text=f"【反杀生擒】{attacker.name}{atk_gen.title}{atk_gen.name}强攻{dst_static.name}受挫，反被{def_name}守军生擒！",
                            nation_ids=[nid, def_id], major=True,
                        ))

            extra_from_pos = [
                list(sess.prov_static[p["atk"].from_province_id].center)
                for p in prongs
                if p is not lead_prong
            ]

            battles.append(BattleRecord(
                attacker_id=nid,
                defender_id=def_id,
                from_province_id=lead_prong["atk"].from_province_id,
                target_province_id=dst_pid,
                target_name=dst_static.name,
                from_pos=list(sess.prov_static[lead_prong["atk"].from_province_id].center),
                extra_from_pos=extra_from_pos,
                to_pos=list(dst_static.center),
                attacker_troops=sent,
                defender_troops=def_troops,
                attacker_loss=atk_loss,
                defender_loss=def_loss,
                captured=captured,
                is_naval=all_naval,
            ))

