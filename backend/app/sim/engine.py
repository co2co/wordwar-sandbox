from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
import threading
import uuid
import numpy as np

from ..cognitive.persona_memory import get_runtime_dir
from ..mapgen.generator import generate_map
from ..mapgen.schemas import MapGraph, Province
from .combat import resolve_combat_phase
from .diplomacy import (
    resolve_council_phase,
    resolve_diplomacy_phase,
    resolve_pact_evaluation,
    resolve_pacts_handshake,
)
from .domestic import (
    resolve_domestic_phase,
    resolve_prisoner_and_poach_phase,
    resolve_prisoner_escape_phase,
)
from .anthology import (
    build_anthology as _build_anthology,
    export_chronicle_markdown as _export_chronicle_markdown,
)
from .catalog import (
    BUILDINGS_CATALOG,
    COUNCIL_INTERVAL,
    INITIAL_HERO_PRESETS,
    LAWS_CATALOG,
    MONARCH_TRAITS_CATALOG,
    POACH_COST,
    POLICY_CN,
    RANSOM_FEE,
    SEASONS,
    SEASON_CN,
    TERRAIN_DEF_BONUS,
    _INCOMPATIBLE_TRAIT_PAIRS,
    _INITIAL_MONARCH_PRESETS,
    _MONARCH_TRAIT_IDS,
    _NEGATIVE_TRAIT_IDS,
    _POSITIVE_TRAIT_IDS,
    _REBEL_COLORS,
    _SUCCESSOR_GIVEN_POOL,
    _pick_monarch_traits,
    create_initial_heroes,
    create_initial_monarch,
    create_successor_monarch,
)
from .schemas import (
    AttackOrder,
    BattleRecord,
    CouncilProposal,
    CouncilVoteType,
    DiplomaticAction,
    HeroRecord,
    MonarchProfile,
    NationOrder,
    NationSnapshot,
    PactResponse,
    PolicyType,
    PrisonerDecision,
    ProvinceDynamic,
    RelationStatus,
    SeasonType,
    SecretPact,
    SimEvent,
    TurnSnapshot,
)

class SimulationSession:
    """In-memory deterministic quarterly grand strategy simulation with full snapshot history & branching."""

    def __init__(self, map_graph: MapGraph, sim_id: str | None = None):
        self.sim_id = sim_id or uuid.uuid4().hex[:10]
        self.map = map_graph
        self.prov_static: dict[str, Province] = {p.id: p for p in map_graph.provinces}
        self.land_ids: list[str] = [p.id for p in map_graph.provinces if p.kind == "land"]
        self.river_edges: set[tuple[str, str]] = {
            (e.source, e.target) if e.source < e.target else (e.target, e.source)
            for e in map_graph.edges
            if e.kind == "river"
        }

        # Build initial snapshot (turn 0: Year 1 Spring)
        init_provs: dict[str, ProvinceDynamic] = {}
        for p in map_graph.provinces:
            if p.kind != "land":
                continue
            init_provs[p.id] = ProvinceDynamic(
                owner_id=p.owner_id,
                is_capital=p.is_capital,
                development=p.development,
                control=p.control,
                unrest=p.unrest,
                garrison=p.garrison,
            )

        init_nations = [
            NationSnapshot(
                id=n.id,
                name=n.name,
                short_name=n.short_name,
                archetype=n.archetype,
                tier=n.tier,
                color=n.color,
                capital_province_id=n.capital_province_id,
                treasury=n.treasury,
                food=n.food,
                manpower=n.manpower,
                control=n.control,
                unrest=n.unrest,
                province_count=n.province_count,
                label_pos=list(n.label_pos),
                is_alive=True,
                last_policy="farm",
                last_edict="刚开局，先稳住地盘观察周边动静。",
                reputation=75,
                monarch=create_initial_monarch(n.id, map_graph.seed),
            )
            for n in map_graph.nations
        ]

        init_diplo: dict[str, dict[str, RelationStatus]] = {
            n.id: {m.id: "neutral" for m in init_nations if m.id != n.id}
            for n in init_nations
        }

        self.truces: dict[tuple[str, str], int] = {}
        self.chronicles: dict[int, str] = {}
        self.decision_logs: dict[int, list[dict]] = {}
        self.updated_at: str = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        self.history: list[TurnSnapshot] = [
            TurnSnapshot(
                turn=0,
                year=1,
                season="spring",
                provinces=init_provs,
                nations=init_nations,
                diplomacy=init_diplo,
                battles=[],
                events=[
                    SimEvent(
                        turn=0,
                        year=1,
                        season="spring",
                        kind="policy",
                        text=f"第 1 年春季，{len(init_nations)} 个国家在{map_graph.sea_name}两岸正式开局，大战拉开帷幕。",
                        major=True,
                    )
                ],
                heroes=create_initial_heroes([n.id for n in init_nations]),
                has_major_event=True,
            )
        ]

    @property
    def latest(self) -> TurnSnapshot:
        return self.history[-1]

    def get_turn(self, turn: int) -> TurnSnapshot | None:
        if 0 <= turn < len(self.history):
            return self.history[turn]
        return None

    def timeline_markers(self) -> list[dict]:
        return [
            {
                "turn": snap.turn,
                "year": snap.year,
                "season": snap.season,
                "major": snap.has_major_event,
                "battles": len(snap.battles),
                "alive_nations": sum(1 for n in snap.nations if n.is_alive),
            }
            for snap in self.history
        ]

    def fork_from_turn(self, turn: int) -> SimulationSession:
        if not (0 <= turn < len(self.history)):
            raise ValueError(f"Invalid turn {turn}")
        new_sess = SimulationSession(self.map)
        new_sess.history = [snap.model_copy(deep=True) for snap in self.history[: turn + 1]]
        new_sess.chronicles = {t: txt for t, txt in self.chronicles.items() if t <= turn}
        new_sess.decision_logs = {t: list(logs) for t, logs in self.decision_logs.items() if t <= turn}
        new_sess.truces = {}
        return new_sess

    def export_chronicle_markdown(self) -> str:
        return _export_chronicle_markdown(self)

    def build_anthology(self) -> dict:
        return _build_anthology(self)

    def _naval_reachable_land(self, from_prov_id: str, max_sea_hops: int = 2) -> list[str]:
        """Return land provinces reachable from a coastal port within max_sea_hops sea zones."""
        p = self.prov_static[from_prov_id]
        if not p.is_port or not p.sea_neighbors:
            return []
        visited_sea: set[str] = set()
        q: deque[tuple[str, int]] = deque()
        for sz in p.sea_neighbors:
            visited_sea.add(sz)
            q.append((sz, 1))
        targets: set[str] = set()
        while q:
            sz_id, hops = q.popleft()
            sz = self.prov_static[sz_id]
            for land_nb in sz.neighbors:
                if land_nb != from_prov_id and self.prov_static[land_nb].is_port:
                    targets.add(land_nb)
            if hops < max_sea_hops:
                for next_sz in sz.sea_neighbors:
                    if next_sz not in visited_sea:
                        visited_sea.add(next_sz)
                        q.append((next_sz, hops + 1))
        return sorted(targets)

    def build_council_proposal(self, snap: TurnSnapshot) -> CouncilProposal | None:
        """Build the Canglan Council agenda when the upcoming turn is a council turn (every 8 quarters)."""
        next_turn = snap.turn + 1
        alive = [n for n in snap.nations if n.is_alive and n.province_count > 0]
        if next_turn <= 0 or next_turn % COUNCIL_INTERVAL != 0 or len(alive) < 3:
            return None

        total_land = max(1, len(self.land_ids))
        top_nation = max(alive, key=lambda n: n.province_count)
        if top_nation.province_count / total_land >= 0.35:
            return CouncilProposal(
                turn=next_turn,
                kind="sanction_hegemon",
                title=f"共讨霸主：{top_nation.name}",
                description=f"{top_nation.name}疆域已占全图 {top_nation.province_count}/{total_land} 郡，提议诸侯联合讨伐以抑霸权！若通过，赞成国将对{top_nation.name}宣战且其信誉-10。",
                target_nation_id=top_nation.id,
            )

        oathbreakers = [n for n in alive if n.reputation < 75]
        if oathbreakers:
            worst = min(oathbreakers, key=lambda n: n.reputation)
            return CouncilProposal(
                turn=next_turn,
                kind="condemn_oathbreaker",
                title=f"制裁失信国：{worst.name}",
                description=f"{worst.name}屡次背约失信（信誉仅 {worst.reputation}），提议天下诸侯联合谴责制裁！若通过，{worst.name}国库减损、动荡飙升。",
                target_nation_id=worst.id,
            )

        return CouncilProposal(
            turn=next_turn,
            kind="maritime_accord",
            title="沧澜通商盟约",
            description="天下诸侯共商开放海陆商路，提议缔结通商盟约！若通过，各国商贸获利、良港国库额外暴涨。",
            target_nation_id=None,
        )

    def build_candidates(self, snap: TurnSnapshot, nation_id: str) -> dict:
        """Build strict closed-set legal targets for a nation (shared by Mock AI and M3 LLM Monarch)."""
        owned_ids = [pid for pid, pd in snap.provinces.items() if pd.owner_id == nation_id]
        land_targets: list[dict] = []
        naval_targets: list[dict] = []
        seen_pairs: set[tuple[str, str]] = set()

        for pid in owned_ids:
            p_static = self.prov_static[pid]
            p_dyn = snap.provinces[pid]
            if p_dyn.garrison < 600:
                continue
            for nb in p_static.neighbors:
                nb_dyn = snap.provinces.get(nb)
                if not nb_dyn or nb_dyn.owner_id == nation_id:
                    continue
                if (pid, nb) not in seen_pairs:
                    seen_pairs.add((pid, nb))
                    land_targets.append({
                        "from": pid,
                        "target": nb,
                        "owner": nb_dyn.owner_id,
                        "defender_garrison": nb_dyn.garrison,
                        "terrain": self.prov_static[nb].terrain,
                    })
            if p_static.is_port:
                for naval_nb in self._naval_reachable_land(pid, max_sea_hops=2):
                    nb_dyn = snap.provinces.get(naval_nb)
                    if not nb_dyn or nb_dyn.owner_id == nation_id:
                        continue
                    if (pid, naval_nb) not in seen_pairs:
                        seen_pairs.add((pid, naval_nb))
                        naval_targets.append({
                            "from": pid,
                            "target": naval_nb,
                            "owner": nb_dyn.owner_id,
                            "defender_garrison": nb_dyn.garrison,
                            "terrain": self.prov_static[naval_nb].terrain,
                        })

        alive_others = [n.id for n in snap.nations if n.is_alive and n.id != nation_id]
        nation_obj = next((n for n in snap.nations if n.id == nation_id), None)
        curr_laws = set(nation_obj.laws) if nation_obj else set()
        curr_blds = set(nation_obj.buildings) if nation_obj else set()
        treasury = nation_obj.treasury if nation_obj else 0

        can_enact = [
            f"{lid}({info['name']}:{info['desc']})"
            for lid, info in LAWS_CATALOG.items()
            if lid not in curr_laws
        ]
        can_repeal = [f"{lid}({LAWS_CATALOG[lid]['name']})" for lid in curr_laws if lid in LAWS_CATALOG]
        can_build = [
            f"{bid}({info['name']}:{info['desc']})"
            for bid, info in BUILDINGS_CATALOG.items()
            if bid not in curr_blds and treasury >= info["cost"]
        ]

        captured_prisoners = [
            {
                "hero_id": h.id,
                "name": h.name,
                "role": h.role,
                "origin_nation": h.nation_id,
                "loyalty": h.loyalty,
            }
            for h in snap.heroes
            if h.status == "captured" and h.captor_id == nation_id
        ]
        poachable_heroes = [
            {
                "hero_id": h.id,
                "name": h.name,
                "role": h.role,
                "nation_id": h.nation_id,
                "loyalty": h.loyalty,
            }
            for h in snap.heroes
            if h.status == "active" and h.nation_id != nation_id and h.loyalty <= 68 and treasury >= POACH_COST
        ]

        pending_pacts = [
            {
                "pact_id": p.id,
                "from_nation": p.proposer_id,
                "kind": p.kind,
                "target_nation": p.target_id,
                "note": p.note,
            }
            for p in snap.pacts
            if p.status == "pending" and p.partner_id == nation_id
        ]

        council_prop = self.build_council_proposal(snap)
        return {
            "owned_provinces": owned_ids,
            "land_targets": land_targets,
            "naval_targets": naval_targets,
            "diplomatic_targets": alive_others,
            "policies": list(POLICY_CN.keys()),
            "can_enact_laws": [lid for lid in LAWS_CATALOG if lid not in curr_laws],
            "can_repeal_laws": [lid for lid in curr_laws if lid in LAWS_CATALOG],
            "can_build": [bid for bid, info in BUILDINGS_CATALOG.items() if bid not in curr_blds and treasury >= info["cost"]],
            "law_hints": can_enact,
            "repeal_hints": can_repeal,
            "build_hints": can_build,
            "captured_prisoners": captured_prisoners,
            "poachable_heroes": poachable_heroes,
            "pending_pacts": pending_pacts,
            "council_proposal": council_prop.model_dump() if council_prop else None,
        }

    def mock_decide(self, snap: TurnSnapshot, nation: NationSnapshot, candidates: dict, rng: np.random.Generator) -> NationOrder:
        """Deterministic rule-based Mock AI adhering to the exact NationOrder contract."""
        diplo = snap.diplomacy.get(nation.id, {})
        nation_by_id = {n.id: n for n in snap.nations}
        traits = set(nation.monarch.traits) if nation.monarch else set()

        # 1. Policy choice based on internal pressure & monarch traits
        if nation.unrest >= 38 or nation.control < 52:
            policy: PolicyType = "pacify"
        elif nation.food < 700:
            policy = "farm"
        elif nation.treasury < 500:
            policy = "trade" if any(self.prov_static[pid].is_port for pid in candidates["owned_provinces"]) else "tax"
        elif any(rel == "war" for rel in diplo.values()):
            policy = "recruit" if (nation.manpower < 12000 or "bellicose" in traits) else "fortify"
        else:
            pool: list[str] = ["farm", "recruit", "trade", "tax"]
            if "bellicose" in traits or "ambitious" in traits:
                pool.extend(["recruit", "recruit"])
            if "benevolent" in traits:
                pool.extend(["farm", "pacify"])
            if "mercantile" in traits:
                pool.extend(["trade", "tax"])
            if "cautious" in traits:
                pool.extend(["fortify", "farm"])
            policy = str(rng.choice(pool))  # type: ignore[assignment]

        recruit_ratio = 0.42 if policy == "recruit" else (0.15 if policy in ("pacify", "farm") else 0.25)

        # 2. Diplomacy
        diplo_actions: list[DiplomaticAction] = []
        wars = [oid for oid, rel in diplo.items() if rel == "war" and nation_by_id[oid].is_alive]
        allies = [oid for oid, rel in diplo.items() if rel == "allied" and nation_by_id[oid].is_alive]

        # Seek peace if exhausted or fighting 2+ wars (prioritize strongest enemy to relieve pressure)
        is_exhausted = nation.unrest >= 48 or nation.manpower < 3500
        peace_targets: set[str] = set()
        ally_targets: set[str] = set()
        if len(wars) >= 2 or (wars and is_exhausted):
            strongest_enemy = max(wars, key=lambda oid: nation_by_id[oid].manpower)
            diplo_actions.append(DiplomaticAction(action="propose_peace", target_nation_id=strongest_enemy))
            peace_targets.add(strongest_enemy)

        # Seek alliance if weak or threatened (respecting monarch suspicion & target reputation)
        ally_prob = 0.14 if "suspicious" in traits else 0.28
        if len(allies) == 0 and nation.tier in ("weak", "medium") and rng.random() < ally_prob:
            cands = [
                oid
                for oid in candidates["diplomatic_targets"]
                if diplo.get(oid) == "neutral" and nation_by_id[oid].reputation >= 65
            ]
            if cands:
                ally_pick = max(
                    cands,
                    key=lambda oid: nation_by_id[oid].manpower * (nation_by_id[oid].reputation / 100.0),
                )
                diplo_actions.append(DiplomaticAction(action="propose_alliance", target_nation_id=ally_pick))
                ally_targets.add(ally_pick)

        # 3. Expansion / Attack selection
        attacks: list[AttackOrder] = []
        all_targets = [
            (t, False) for t in candidates["land_targets"]
        ] + [
            (t, True) for t in candidates["naval_targets"]
        ]

        # Filter out allies, truced nations, overlord/vassal, and nations we are proposing peace/alliance to this turn
        no_attack_nations = peace_targets | ally_targets
        valid_targets = []
        for t, is_naval in all_targets:
            owner = t["owner"]
            if owner is not None:
                if owner in no_attack_nations:
                    continue
                if is_exhausted:
                    continue
                rel = diplo.get(owner, "neutral")
                if rel in ("allied", "truce", "vassal", "overlord"):
                    continue
            valid_targets.append((t, is_naval))

        # Prefer neutral lands first, then enemies already at war, then opportunistic war
        def target_score(item: tuple[dict, bool]) -> float:
            t, is_naval = item
            from_g = snap.provinces[t["from"]].garrison
            def_g = max(200, t["defender_garrison"])
            ratio = (from_g * 0.65) / def_g
            score = ratio * 10.0
            if t["owner"] is None:
                score += 12.0  # Grab unaligned stepping-stone islands & frontier first!
            elif diplo.get(t["owner"]) == "war":
                score += 8.0
            else:
                # Don't start new wars lightly if already at war or weak
                if wars or nation.unrest > 42 or nation.food < 600:
                    score -= 20.0
                if "benevolent" in traits:
                    score -= 4.0
                owner_nat = nation_by_id.get(t["owner"])
                if owner_nat and owner_nat.reputation < 70:
                    score += 2.5  # Opportunistically punish notorious oath-breakers
            if t["owner"] is not None:
                grudge_val = nation.grudges.get(t["owner"], 0)
                if grudge_val >= 25:
                    score += min(10.0, grudge_val * 0.15)
                owner_nat_all = nation_by_id.get(t["owner"])
                if owner_nat_all and owner_nat_all.province_count == 1:
                    score += 9.0  # Endgame kill-shot drive against 1-province holdouts
            if "bellicose" in traits:
                score += 3.5
            if "ambitious" in traits:
                score += 2.0
            if "cautious" in traits:
                score -= 3.0
            if is_naval:
                score += 4.5 if nation.archetype == "东海海权岛国" else -2.5
            if snap.season == "winter":
                score -= 3.5
            return score + float(rng.uniform(-1.5, 1.5))

        scored_targets = sorted(
            ((target_score(item), item) for item in valid_targets),
            key=lambda pair: pair[0],
            reverse=True,
        )
        used_from: set[str] = set()
        used_to: set[str] = set()

        max_attacks = 2 if (nation.tier == "strong" or "bellicose" in traits or "ambitious" in traits) else 1
        for score, (t, is_naval) in scored_targets:
            if len(attacks) >= max_attacks:
                break
            if t["from"] in used_from or t["target"] in used_to:
                continue
            if score < 7.5:
                continue
            from_g = snap.provinces[t["from"]].garrison
            send_troops = int(from_g * 0.62)
            if send_troops < 450:
                continue

            owner = t["owner"]
            if owner is not None and diplo.get(owner) == "neutral":
                # Auto declare war before attacking
                if not any(d.target_nation_id == owner for d in diplo_actions):
                    diplo_actions.append(DiplomaticAction(action="declare_war", target_nation_id=owner))

            attacks.append(AttackOrder(
                from_province_id=t["from"],
                target_province_id=t["target"],
                troops=send_troops,
                is_naval=is_naval,
            ))
            used_from.add(t["from"])
            used_to.add(t["target"])

        edict = f"本季执行「{POLICY_CN[policy]}」"
        if attacks:
            tname = self.prov_static[attacks[0].target_province_id].name
            edict += f"，派兵{'渡海' if attacks[0].is_naval else ''}进攻{tname}。"
        else:
            edict += "，先守住现有地盘看情况。"

        # 4. Rule AI optional law enactment & strategic building
        enact_law: str | None = None
        repeal_law: str | None = None
        build_choice: str | None = None

        if len(nation.laws) < 2 and rng.random() < 0.35:
            if nation.archetype in ("东海海权岛国", "沿海商贸半岛") and "maritime_trade" in candidates["can_enact_laws"]:
                enact_law = "maritime_trade"
            elif nation.tier == "strong" and "conscription" in candidates["can_enact_laws"] and nation.unrest < 30:
                enact_law = "conscription"
            elif "agrarian_focus" in candidates["can_enact_laws"]:
                enact_law = "agrarian_focus"
        elif nation.unrest >= 45 and "conscription" in nation.laws:
            repeal_law = "conscription"

        if candidates["can_build"] and nation.treasury >= 950 and rng.random() < 0.45:
            if nation.archetype in ("东海海权岛国", "沿海商贸半岛") and "shipyard" in candidates["can_build"]:
                build_choice = "shipyard"
            elif "armory" in candidates["can_build"] and nation.tier == "strong":
                build_choice = "armory"
            else:
                build_choice = candidates["can_build"][0]

        # 5. Rule AI prisoner handling & hero poaching
        prisoner_action: PrisonerDecision | None = None
        prisoners = candidates.get("captured_prisoners") or []
        if prisoners:
            p0 = prisoners[0]
            if "benevolent" in traits or "ambitious" in traits or p0["loyalty"] <= 72:
                prisoner_action = PrisonerDecision(hero_id=p0["hero_id"], action="recruit")
            elif "mercantile" in traits and nation.treasury < 800:
                prisoner_action = PrisonerDecision(hero_id=p0["hero_id"], action="ransom")
            elif "bellicose" in traits and p0["loyalty"] >= 82 and rng.random() < 0.45:
                prisoner_action = PrisonerDecision(hero_id=p0["hero_id"], action="execute")
            else:
                prisoner_action = PrisonerDecision(hero_id=p0["hero_id"], action="recruit")

        poach_hero_id: str | None = None
        poachables = candidates.get("poachable_heroes") or []
        if poachables and nation.treasury >= 650 and rng.random() < (0.45 if ("treacherous" in traits or "ambitious" in traits) else 0.30):
            best_p = min(poachables, key=lambda x: x["loyalty"])
            poach_hero_id = best_p["hero_id"]

        # 6. Rule AI Canglan Council voting
        council_vote: CouncilVoteType | None = None
        c_prop = candidates.get("council_proposal")
        if isinstance(c_prop, dict):
            c_kind = c_prop.get("kind")
            c_tgt = c_prop.get("target_nation_id")
            if c_tgt == nation.id:
                council_vote = "no"
            elif c_kind in ("sanction_hegemon", "condemn_oathbreaker") and c_tgt:
                rel_t = diplo.get(c_tgt, "neutral")
                if rel_t in ("allied", "vassal", "overlord"):
                    council_vote = "no"
                elif rel_t == "war" or nation.tier in ("weak", "medium") or "honorable" in traits:
                    council_vote = "yes"
                else:
                    council_vote = "yes" if rng.random() < 0.6 else "abstain"
            else:
                if "mercantile" in traits or "benevolent" in traits or nation.archetype in ("东海海权岛国", "沿海商贸半岛"):
                    council_vote = "yes"
                elif "bellicose" in traits:
                    council_vote = "no"
                else:
                    council_vote = "yes" if rng.random() < 0.65 else "abstain"

        return NationOrder(
            nation_id=nation.id,
            policy=policy,
            recruit_ratio=recruit_ratio,
            diplomacy=diplo_actions,
            attacks=attacks,
            enact_law=enact_law,
            repeal_law=repeal_law,
            build=build_choice,
            prisoner_action=prisoner_action,
            poach_hero_id=poach_hero_id,
            council_vote=council_vote,
            edict=edict,
        )

    def step_quarters(self, steps: int = 1) -> list[TurnSnapshot]:
        produced: list[TurnSnapshot] = []
        for _ in range(steps):
            produced.append(self.step_one_quarter())
        return produced

    def step_one_quarter(
        self,
        orders_override: dict[str, NationOrder] | None = None,
        new_pacts: list[SecretPact] | None = None,
    ) -> TurnSnapshot:
        prev = self.latest
        next_turn = prev.turn + 1
        next_year = 1 + (next_turn // 4)
        next_season = SEASONS[next_turn % 4]
        rng = np.random.default_rng(self.map.seed + next_turn * 104729)

        # Deep copy mutable state
        provs: dict[str, ProvinceDynamic] = {k: v.model_copy(deep=True) for k, v in prev.provinces.items()}
        nations: list[NationSnapshot] = [n.model_copy(deep=True) for n in prev.nations]
        for n in nations:
            if n.monarch is None:
                n.monarch = create_initial_monarch(n.id, self.map.seed)
        nation_map = {n.id: n for n in nations}
        diplo: dict[str, dict[str, RelationStatus]] = {k: dict(v) for k, v in prev.diplomacy.items()}
        pacts: list[SecretPact] = [
            p.model_copy(deep=True) for p in prev.pacts if p.status in ("active", "pending")
        ]
        heroes: list[HeroRecord] = (
            [h.model_copy(deep=True) for h in prev.heroes]
            if prev.heroes
            else create_initial_heroes([n.id for n in nations])
        )
        hero_map: dict[str, HeroRecord] = {h.id: h for h in heroes}
        events: list[SimEvent] = []
        battles: list[BattleRecord] = []
        hostile_pairs: set[tuple[str, str]] = set()
        capital_fallen_nations: set[str] = set()
        succession_nations: set[str] = set()
        last_conqueror: dict[str, str] = {}
        council_result: CouncilProposal | None = self.build_council_proposal(prev)

        def record_grudge(victim_id: str | None, offender_id: str | None, amount: int, reason: str) -> None:
            if not victim_id or not offender_id or victim_id == offender_id:
                return
            v_nat = nation_map.get(victim_id)
            if not v_nat or not v_nat.is_alive:
                return
            v_nat.grudges[offender_id] = min(100, v_nat.grudges.get(offender_id, 0) + amount)
            reasons = v_nat.grudge_reasons.setdefault(offender_id, [])
            if reason and (not reasons or reasons[-1] != reason):
                reasons.append(reason)
                if len(reasons) > 3:
                    del reasons[:-3]

        # Expire truces
        for pair in list(self.truces.keys()):
            if self.truces[pair] <= next_turn:
                del self.truces[pair]
                a, b = pair
                if diplo.get(a, {}).get(b) == "truce":
                    diplo[a][b] = "neutral"
                    diplo[b][a] = "neutral"

        # 1. Gather orders for all alive nations
        orders: dict[str, NationOrder] = {}
        for n in nations:
            if not n.is_alive:
                continue
            if orders_override and n.id in orders_override:
                orders[n.id] = orders_override[n.id]
            else:
                cands = self.build_candidates(prev, n.id)
                orders[n.id] = self.mock_decide(prev, n, cands, rng)

        # 1.5 Handshake: resolve pending pacts & append new pacts
        resolve_pacts_handshake(
            next_turn=next_turn, next_year=next_year, next_season=next_season,
            pacts=pacts, new_pacts=new_pacts, orders=orders, nation_map=nation_map, events=events,
        )

        # 2. Diplomacy Phase
        resolve_diplomacy_phase(
            sess=self, next_turn=next_turn, next_year=next_year, next_season=next_season,
            orders=orders, nation_map=nation_map, diplo=diplo, hostile_pairs=hostile_pairs,
            events=events, rng=rng, record_grudge=record_grudge,
        )

        # 2.8 Prisoner Handling (Recruit / Execute / Ransom) & Hero Poaching
        resolve_prisoner_and_poach_phase(
            next_turn=next_turn, next_year=next_year, next_season=next_season,
            orders=orders, nation_map=nation_map, heroes=heroes, hero_map=hero_map, provs=provs,
            events=events, rng=rng, record_grudge=record_grudge,
        )

        # 2.9 Canglan Council Resolution
        resolve_council_phase(
            sess=self, next_turn=next_turn, next_year=next_year, next_season=next_season,
            council_result=council_result, nations=nations, nation_map=nation_map,
            orders=orders, provs=provs, diplo=diplo, hostile_pairs=hostile_pairs, events=events,
        )

        # 3. Domestic Production, Season Yields, Control & Unrest, Recruitment
        resolve_domestic_phase(
            sess=self, next_turn=next_turn, next_year=next_year, next_season=next_season,
            nations=nations, nation_map=nation_map, orders=orders, provs=provs, diplo=diplo, heroes=heroes, events=events,
        )

        # 4. Random Macro Seasonal Event (15% chance per quarter)
        if rng.random() < 0.16:
            rand_pid = str(rng.choice(self.land_ids))
            rp = provs[rand_pid]
            rps = self.prov_static[rand_pid]
            if next_season == "autumn" and rng.random() < 0.5:
                if rp.owner_id and rp.owner_id in nation_map:
                    nation_map[rp.owner_id].food += 450
                rp.unrest = max(0, rp.unrest - 5)
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="disaster",
                    text=f"{rps.name}秋季大丰收，粮食充裕，地方更安定了。",
                    nation_ids=[rp.owner_id] if rp.owner_id else [], major=False,
                ))
            else:
                rp.unrest = min(95, rp.unrest + 12)
                rp.garrison = max(200, int(rp.garrison * 0.88))
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="disaster",
                    text=f"{rps.name}突发灾疫，兵员受损，地方动荡升高。",
                    nation_ids=[rp.owner_id] if rp.owner_id else [], major=False,
                ))

        # 5. Combat & Conquest Phase
        resolve_combat_phase(
            sess=self, prev=prev, next_turn=next_turn, next_year=next_year, next_season=next_season,
            orders=orders, nation_map=nation_map, provs=provs, diplo=diplo, heroes=heroes,
            hostile_pairs=hostile_pairs, capital_fallen_nations=capital_fallen_nations,
            last_conqueror=last_conqueror, events=events, battles=battles, rng=rng,
            record_grudge=record_grudge,
        )

        # 5.5 Secret Pact Evaluation
        resolve_pact_evaluation(
            next_turn=next_turn, next_year=next_year, next_season=next_season,
            pacts=pacts, nation_map=nation_map, provs=provs, hostile_pairs=hostile_pairs,
            events=events, record_grudge=record_grudge,
        )

        # 6. Recalculate Nation Aggregates, Capital Relocation, Monarch Succession & Elimination
        for n in nations:
            owned = [pid for pid, pd in provs.items() if pd.owner_id == n.id]
            n.province_count = len(owned)
            if not owned:
                if n.is_alive:
                    n.is_alive = False
                    n.manpower = 0
                    conq_id = last_conqueror.get(n.id)
                    if conq_id and conq_id in nation_map and nation_map[conq_id].is_alive:
                        for h in heroes:
                            if h.status == "active" and h.nation_id == n.id:
                                h.status = "captured"
                                h.captor_id = conq_id
                                h.loyalty = max(25, h.loyalty - 20)
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="elimination",
                        text=f"灭国！{n.name}丢光了所有地盘，正式出局。",
                        nation_ids=[n.id], major=True,
                    ))
                continue

            # Ensure capital exists
            if not any(provs[pid].is_capital for pid in owned):
                new_cap = max(owned, key=lambda pid: provs[pid].development)
                provs[new_cap].is_capital = True
                n.capital_province_id = new_cap

            # 6.2 Supply Line & Isolated Enclave Penalty (cutting off behind a pass drains control/unrest/garrison)
            owned_set = set(owned)
            supplied: set[str] = {n.capital_province_id}
            q_sup = deque([n.capital_province_id])
            visited_seas: set[str] = set()
            while q_sup:
                cur_id = q_sup.popleft()
                cur_static = self.prov_static[cur_id]
                for nb in cur_static.neighbors:
                    if nb in owned_set and nb not in supplied:
                        supplied.add(nb)
                        q_sup.append(nb)
                # Maritime supply via own ports through connected sea zones
                if cur_static.is_port:
                    sea_q = deque(s for s in cur_static.sea_neighbors if s not in visited_seas)
                    while sea_q:
                        sid = sea_q.popleft()
                        if sid in visited_seas:
                            continue
                        visited_seas.add(sid)
                        s_static = self.prov_static.get(sid)
                        if not s_static:
                            continue
                        for snb in s_static.sea_neighbors:
                            if snb not in visited_seas:
                                sea_q.append(snb)
                        for p_land in s_static.neighbors:
                            if p_land in owned_set and p_land not in supplied and self.prov_static[p_land].is_port:
                                supplied.add(p_land)
                                q_sup.append(p_land)

            newly_isolated_names: list[str] = []
            for pid in owned:
                pd = provs[pid]
                was_iso = pd.is_isolated
                if pid not in supplied:
                    pd.is_isolated = True
                    pd.control = max(15, pd.control - 6)
                    pd.unrest = min(95, pd.unrest + 8)
                    pd.garrison = max(200, int(pd.garrison * 0.92))
                    if not was_iso:
                        newly_isolated_names.append(self.prov_static[pid].name)
                else:
                    pd.is_isolated = False
            if newly_isolated_names:
                iso_str = "、".join(newly_isolated_names[:3])
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="war",
                    text=f"【后路断绝】{n.name}的{iso_str}与都城补给线被切断沦为孤地，控制力骤降、军心动荡！",
                    nation_ids=[n.id], major=True,
                ))

            # 6.3 Besieged 1-province holdout attrition (endgame drive against turtle capitals)
            if len(owned) == 1:
                only_pid = owned[0]
                only_static = self.prov_static[only_pid]
                only_pd = provs[only_pid]
                land_nbs = list(only_static.neighbors)
                if land_nbs:
                    nb_owners = [provs[nb].owner_id for nb in land_nbs if nb in provs]
                    all_foreign = bool(nb_owners) and all(o is not None and o != n.id for o in nb_owners)
                    has_friendly_nb = any(
                        diplo.get(n.id, {}).get(o, "neutral") in ("allied", "overlord", "vassal")
                        for o in nb_owners
                        if o is not None
                    )
                    if all_foreign and not has_friendly_nb:
                        old_g = only_pd.garrison
                        only_pd.garrison = max(800, int(only_pd.garrison * 0.90))
                        only_pd.unrest = min(95, only_pd.unrest + 4)
                        if next_season == "spring" and old_g > only_pd.garrison:
                            events.append(SimEvent(
                                turn=next_turn, year=next_year, season=next_season, kind="war",
                                text=f"【孤城断援】{n.name}仅存{only_static.name}且四面受敌，兵源枯竭、守军减至 {only_pd.garrison:,}。",
                                nation_ids=[n.id], major=False,
                            ))

            # 6.4 Grudge cooldown & cleanup (vengeful monarchs never cool down)
            n_traits_g = set(n.monarch.traits) if n.monarch else set()
            for oid in list(n.grudges.keys()):
                other_nat = nation_map.get(oid)
                if not other_nat or not other_nat.is_alive:
                    n.grudges.pop(oid, None)
                    n.grudge_reasons.pop(oid, None)
                    continue
                if diplo.get(n.id, {}).get(oid) != "war" and "vengeful" not in n_traits_g:
                    n.grudges[oid] = max(0, n.grudges[oid] - 1)
                    if n.grudges[oid] <= 0:
                        n.grudges.pop(oid, None)
                        n.grudge_reasons.pop(oid, None)

            # 6.5 Monarch Aging & Succession (Light CK3 lifecycle)
            if n.monarch is not None:
                if next_season == "spring":
                    n.monarch.age += 1
                death_reason: str | None = None
                if n.id in capital_fallen_nations and rng.random() < 0.35:
                    death_reason = "在都城陷落之际殉国战死"
                elif n.monarch.age >= n.monarch.lifespan:
                    death_reason = "年迈寿终正寝"
                elif n.monarch.age >= 50 and rng.random() < (n.monarch.age - 48) * 0.015:
                    death_reason = "突发恶疾驾崩"

                if death_reason:
                    old_m = n.monarch
                    new_m = create_successor_monarch(n.id, old_m, rng)
                    n.monarch = new_m
                    n.reputation = 75
                    succession_nations.add(n.id)
                    for pid in owned:
                        provs[pid].control = max(25, provs[pid].control - 5)
                        provs[pid].unrest = min(95, provs[pid].unrest + 6)
                    new_traits_cn = "、".join(
                        MONARCH_TRAITS_CATALOG[t]["name"] for t in new_m.traits if t in MONARCH_TRAITS_CATALOG
                    )
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="succession",
                        text=(
                            f"【国丧易主】{n.name}第 {old_m.generation} 代国主{old_m.name}（享年 {old_m.age} 岁）{death_reason}！"
                            f"第 {new_m.generation} 代新君{new_m.name}（{new_m.age} 岁，性格：{new_traits_cn}）继位，国策风向生变！"
                        ),
                        nation_ids=[n.id], major=True,
                    ))

            # Imperial Seat landmark aura: +2 reputation & +2 national control per quarter
            if any(self.prov_static[pid].landmark == "imperial_seat" for pid in owned):
                n.reputation = min(100, n.reputation + 2)
                for pid in owned:
                    provs[pid].control = min(98, provs[pid].control + 2)

            n.manpower = sum(provs[pid].garrison for pid in owned)
            n.control = int(round(sum(provs[pid].control for pid in owned) / len(owned)))
            n.unrest = int(round(sum(provs[pid].unrest for pid in owned) / len(owned)))
            # Natural loyalty drift for active heroes
            n_traits = set(n.monarch.traits) if n.monarch else set()
            for h in heroes:
                if h.status == "active" and h.nation_id == n.id:
                    if n.unrest >= 45 or n.reputation < 65:
                        h.loyalty = max(20, h.loyalty - 3)
                    elif "benevolent" in n_traits or "honorable" in n_traits:
                        h.loyalty = min(98, h.loyalty + 2)
            n.label_pos = [
                round(sum(self.prov_static[pid].center[0] for pid in owned) / len(owned), 1),
                round(sum(self.prov_static[pid].center[1] for pid in owned) / len(owned), 1),
            ]

        # 6.4 Prisoner Escape Over Time
        resolve_prisoner_escape_phase(
            next_turn=next_turn, next_year=next_year, next_season=next_season,
            heroes=heroes, nation_map=nation_map, events=events, rng=rng,
        )

        # 6.6 Empire Schism / Regional Secession (breaks late-game snowballing when unstable)
        schism_happened = False
        for n in list(nations):
            if not n.is_alive or n.province_count < 8:
                continue
            high_risk = (n.unrest >= 55 and n.control <= 55) or (
                n.id in succession_nations and n.unrest >= 48 and n.control <= 60
            )
            if not high_risk or rng.random() >= 0.30:
                continue
            owned = [pid for pid, pd in provs.items() if pd.owner_id == n.id]
            cap_xy = self.prov_static[n.capital_province_id].center if n.capital_province_id in self.prov_static else [0.0, 0.0]
            non_cap = [pid for pid in owned if pid != n.capital_province_id]
            if len(non_cap) < 3:
                continue
            # Pick farthest frontier province as secession seed and BFS ~40% of territory
            seed_pid = max(
                non_cap,
                key=lambda pid: math.hypot(
                    self.prov_static[pid].center[0] - cap_xy[0],
                    self.prov_static[pid].center[1] - cap_xy[1],
                ),
            )
            target_cnt = max(3, int(round(len(owned) * 0.38)))
            owned_set = set(non_cap)
            rebel_provs: list[str] = [seed_pid]
            q = deque([seed_pid])
            seen = {seed_pid}
            while q and len(rebel_provs) < target_cnt:
                cur = q.popleft()
                for nb in self.prov_static[cur].neighbors:
                    if nb in owned_set and nb not in seen:
                        seen.add(nb)
                        rebel_provs.append(nb)
                        q.append(nb)
                        if len(rebel_provs) >= target_cnt:
                            break
            # If frontier provinces are fragmented exclaves, fill remaining by nearest to seed_pid
            if len(rebel_provs) < target_cnt:
                seed_xy = self.prov_static[seed_pid].center
                rest = sorted(
                    (pid for pid in non_cap if pid not in seen),
                    key=lambda pid: math.hypot(
                        self.prov_static[pid].center[0] - seed_xy[0],
                        self.prov_static[pid].center[1] - seed_xy[1],
                    ),
                )
                for pid in rest:
                    rebel_provs.append(pid)
                    if len(rebel_provs) >= target_cnt:
                        break
            if len(rebel_provs) < 3:
                continue

            # Reuse a dead nation slot if available; otherwise spawn a new splinter regime
            dead_slot = next((dn for dn in nations if not dn.is_alive), None)
            if dead_slot is not None:
                splinter = dead_slot
                splinter.is_alive = True
                splinter.reputation = 75
                splinter.laws = []
                splinter.buildings = []
                splinter.monarch = create_successor_monarch(splinter.id, splinter.monarch, rng)
                splinter.last_edict = f"趁{n.name}内乱起兵复国，誓要夺回故土！"
                splinter_title = f"复国势力{splinter.name}"
            else:
                rebel_idx = sum(1 for x in nations if x.id.startswith("rebel_")) + 1
                rid = f"rebel_{rebel_idx}"
                dir_prefix = "北" if self.prov_static[seed_pid].center[1] < cap_xy[1] else "南"
                rname = f"{dir_prefix}{n.short_name}"
                splinter = NationSnapshot(
                    id=rid,
                    name=rname,
                    short_name=rname[0],
                    archetype="割据新藩",
                    tier="medium",
                    color=_REBEL_COLORS[(rebel_idx - 1) % len(_REBEL_COLORS)],
                    capital_province_id=seed_pid,
                    treasury=0,
                    food=0,
                    manpower=0,
                    control=65,
                    unrest=20,
                    province_count=0,
                    label_pos=list(self.prov_static[seed_pid].center),
                    is_alive=True,
                    last_policy="recruit",
                    last_edict=f"不满{n.name}暴政，举兵割据自立！",
                    reputation=75,
                    monarch=create_successor_monarch(rid, None, rng),
                )
                nations.append(splinter)
                nation_map[rid] = splinter
                diplo[rid] = {}
                for other in nations:
                    if other.id != rid:
                        diplo[rid][other.id] = "neutral"
                        diplo.setdefault(other.id, {})[rid] = "neutral"
                splinter_title = f"割据新藩{splinter.name}"

            # Transfer territory, 35% treasury/food, set capital & declare war on parent
            split_gold = int(n.treasury * 0.35)
            split_food = int(n.food * 0.35)
            n.treasury = max(0, n.treasury - split_gold)
            n.food = max(0, n.food - split_food)
            splinter.treasury = max(500, split_gold)
            splinter.food = max(800, split_food)

            for rpid in rebel_provs:
                provs[rpid].owner_id = splinter.id
                provs[rpid].is_capital = False
                provs[rpid].control = 72
                provs[rpid].unrest = 18
            new_cap = max(rebel_provs, key=lambda pid: provs[pid].development)
            provs[new_cap].is_capital = True
            splinter.capital_province_id = new_cap
            diplo[splinter.id][n.id] = "war"
            diplo[n.id][splinter.id] = "war"

            # Spawn a rebel general if splinter has no active general
            if not any(h.status == "active" and h.nation_id == splinter.id and h.role == "general" for h in heroes):
                heroes.append(
                    HeroRecord(
                        id=f"hero_{splinter.id}_t{next_turn}",
                        name=f"{splinter.monarch.name[0] if splinter.monarch else '陈'}破虏",
                        title="起义都督",
                        role="general",
                        nation_id=splinter.id,
                        valor=87,
                        wit=76,
                        loyalty=92,
                        status="active",
                    )
                )

            # Recompute aggregates for both parent and splinter
            for target_n in (n, splinter):
                t_owned = [pid for pid, pd in provs.items() if pd.owner_id == target_n.id]
                target_n.province_count = len(t_owned)
                if t_owned:
                    target_n.manpower = sum(provs[pid].garrison for pid in t_owned)
                    target_n.control = int(round(sum(provs[pid].control for pid in t_owned) / len(t_owned)))
                    target_n.unrest = int(round(sum(provs[pid].unrest for pid in t_owned) / len(t_owned)))
                    target_n.label_pos = [
                        round(sum(self.prov_static[pid].center[0] for pid in t_owned) / len(t_owned), 1),
                        round(sum(self.prov_static[pid].center[1] for pid in t_owned) / len(t_owned), 1),
                    ]

            events.append(SimEvent(
                turn=next_turn, year=next_year, season=next_season, kind="schism",
                text=(
                    f"【藩镇割据】{n.name}内政失控、民怨沸腾，边陲 {len(rebel_provs)} 郡群起反叛！"
                    f"{splinter_title}于{self.prov_static[new_cap].name}自立称雄，与{n.name}爆发内战！"
                ),
                nation_ids=[n.id, splinter.id], major=True,
            ))
            schism_happened = True
            break  # At most one schism per quarter

        # 6.7 AI Historical Storyteller (RimWorld-style tension pacing, zero player intervention)
        alive_nations = [n for n in nations if n.is_alive and n.province_count > 0]
        total_land = max(1, len(self.land_ids))
        quiet_streak = 0
        if not battles:
            quiet_streak = 1
            for hist_snap in reversed(self.history[-4:]):
                if not hist_snap.battles:
                    quiet_streak += 1
                else:
                    break

        if quiet_streak >= 4 and len(alive_nations) >= 2:
            if rng.random() < 0.5:
                # Drought / grain tension pushes nations to compete for resources
                target_n = alive_nations[int(rng.integers(0, len(alive_nations)))]
                target_n.food = max(200, target_n.food - 450)
                for pid, pd in provs.items():
                    if pd.owner_id == target_n.id:
                        pd.unrest = min(90, pd.unrest + 6)
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="narrative",
                    text=f"【天道叙事·大旱争粮】连年承平突遇天旱，{target_n.name}粮仓锐减、边境骚动，天下暗流涌动！",
                    nation_ids=[target_n.id], major=True,
                ))
            else:
                port_nations = [
                    an for an in alive_nations
                    if any(self.prov_static[pid].is_port for pid, pd in provs.items() if pd.owner_id == an.id)
                ]
                for pn in port_nations:
                    pn.treasury += 260
                if port_nations:
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="narrative",
                        text=f"【天道叙事·海峡商潮】{self.map.sea_name}迎来百年罕见商潮，沿海诸国国库暴涨，海权争夺一触即发！",
                        nation_ids=[pn.id for pn in port_nations], major=True,
                    ))
        elif len(alive_nations) >= 3 and next_turn % 3 == 0:
            hegemon = max(alive_nations, key=lambda x: x.province_count)
            if hegemon.province_count / total_land >= 0.45 and rng.random() < 0.45:
                h_owned = [pid for pid, pd in provs.items() if pd.owner_id == hegemon.id and pid != hegemon.capital_province_id]
                for pid in h_owned[: max(2, len(h_owned) // 3)]:
                    provs[pid].control = max(30, provs[pid].control - 8)
                    provs[pid].unrest = min(92, provs[pid].unrest + 8)
                for other in alive_nations:
                    if other.id != hegemon.id:
                        other.treasury += 200
                        other.food += 300
                events.append(SimEvent(
                    turn=next_turn, year=next_year, season=next_season, kind="narrative",
                    text=(
                        f"【天道叙事·盛极而衰】{hegemon.name}一家独大引发边镇离心，疆域管理渐显疲态；"
                        f"其余诸侯危机感爆棚，纷纷整合资源筹备反扑！"
                    ),
                    nation_ids=[hegemon.id], major=True,
                ))

        # 6.8 Historical Era Progression
        max_share = max((n.province_count / total_land for n in alive_nations), default=0.0)
        if len(alive_nations) <= 3 or schism_happened or prev.era == "乱世决战":
            next_era = "乱世决战"
        elif max_share >= 0.40:
            next_era = "霸主临朝"
        elif next_turn >= 8 or len(battles) >= 2:
            next_era = "合纵争霸"
        else:
            next_era = "群雄初起"

        if next_era != prev.era:
            events.append(SimEvent(
                turn=next_turn, year=next_year, season=next_season, kind="narrative",
                text=f"【时代更迭】沧澜域正式步入「{next_era}」时代！",
                nation_ids=[], major=True,
            ))

        snap = TurnSnapshot(
            turn=next_turn,
            year=next_year,
            season=next_season,
            provinces=provs,
            nations=nations,
            diplomacy=diplo,
            battles=battles,
            events=events,
            pacts=pacts,
            heroes=heroes,
            era=next_era,
            council=council_result,
            has_major_event=any(e.major for e in events),
        )
        self.history.append(snap)
        self.updated_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        return snap

    def to_save_dict(self) -> dict:
        return {
            "version": 1,
            "sim_id": self.sim_id,
            "updated_at": self.updated_at,
            "map": self.map.model_dump(),
            "history": [s.model_dump() for s in self.history],
            "chronicles": {str(k): v for k, v in self.chronicles.items()},
            "decision_logs": {str(k): v for k, v in self.decision_logs.items()},
            "truces": [[a, b, t] for (a, b), t in self.truces.items()],
            "private_inbox": getattr(self, "_private_inbox", {}),
        }

    @classmethod
    def from_save_dict(cls, data: dict) -> SimulationSession:
        m = MapGraph.model_validate(data["map"])
        sess = cls(m, sim_id=str(data["sim_id"]))
        sess.updated_at = str(data.get("updated_at") or datetime.now(timezone.utc).isoformat(timespec="seconds"))
        sess.history = [TurnSnapshot.model_validate(s) for s in data.get("history", [])] or sess.history
        for snap in sess.history:
            for nat in snap.nations:
                if nat.monarch is None:
                    nat.monarch = create_initial_monarch(nat.id, m.seed)
            if not snap.heroes:
                snap.heroes = create_initial_heroes([nat.id for nat in snap.nations])
        sess.chronicles = {int(k): str(v) for k, v in (data.get("chronicles") or {}).items()}
        sess.decision_logs = {int(k): list(v) for k, v in (data.get("decision_logs") or {}).items()}
        sess.truces = {(str(a), str(b)): int(t) for a, b, t in (data.get("truces") or [])}
        setattr(sess, "_private_inbox", dict(data.get("private_inbox") or {}))
        return sess


MAX_SAVED_SESSIONS = 5


class SimulationRegistry:
    """Persistent + in-memory store for simulation sessions with automatic 5-save rolling retention."""

    def __init__(self, max_saves: int = MAX_SAVED_SESSIONS) -> None:
        self._sessions: dict[str, SimulationSession] = {}
        self._lock = threading.RLock()
        self.max_saves = max_saves

    def _saves_root(self) -> Path:
        return get_runtime_dir() / "saves"

    def _session_file(self, sim_id: str) -> Path:
        return self._saves_root() / sim_id / "session.json"

    def save_session(self, sess: SimulationSession) -> None:
        with self._lock:
            sess.updated_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            self._sessions[sess.sim_id] = sess
            path = self._session_file(sess.sim_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(sess.to_save_dict(), ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
            self.prune_old_saves()

    def prune_old_saves(self) -> None:
        with self._lock:
            saves = self.list_saves()
            if len(saves) <= self.max_saves:
                return
            for old in saves[self.max_saves :]:
                old_id = old["sim_id"]
                self._sessions.pop(old_id, None)
                old_dir = self._saves_root() / old_id
                if old_dir.exists():
                    shutil.rmtree(old_dir, ignore_errors=True)

    def list_saves(self) -> list[dict]:
        with self._lock:
            root = self._saves_root()
            if not root.exists():
                return []
            items: list[dict] = []
            for p in root.glob("*/session.json"):
                try:
                    raw = json.loads(p.read_text(encoding="utf-8"))
                    hist = raw.get("history") or []
                    latest = hist[-1] if hist else {}
                    nations = latest.get("nations") or []
                    items.append({
                        "sim_id": str(raw.get("sim_id") or p.parent.name),
                        "seed": int((raw.get("map") or {}).get("seed", 0)),
                        "sea_name": str((raw.get("map") or {}).get("sea_name", "")),
                        "current_turn": int(latest.get("turn", 0)),
                        "year": int(latest.get("year", 1)),
                        "season": str(latest.get("season", "spring")),
                        "alive_nations": sum(1 for n in nations if n.get("is_alive", True)),
                        "total_nations": len(nations),
                        "updated_at": str(raw.get("updated_at") or ""),
                    })
                except Exception:
                    continue
            items.sort(key=lambda x: x["updated_at"], reverse=True)
            return items

    def load_session(self, sim_id: str) -> SimulationSession | None:
        with self._lock:
            if sim_id in self._sessions:
                return self._sessions[sim_id]
            path = self._session_file(sim_id)
            if not path.exists():
                return None
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                sess = SimulationSession.from_save_dict(raw)
                self._sessions[sess.sim_id] = sess
                return sess
            except Exception:
                return None

    def load_latest_session(self) -> SimulationSession | None:
        with self._lock:
            saves = self.list_saves()
            for item in saves:
                sess = self.load_session(item["sim_id"])
                if sess is not None:
                    return sess
            return None

    def delete_save(self, sim_id: str) -> bool:
        with self._lock:
            existed = sim_id in self._sessions
            self._sessions.pop(sim_id, None)
            save_dir = self._saves_root() / sim_id
            if save_dir.exists():
                shutil.rmtree(save_dir, ignore_errors=True)
                existed = True
            return existed

    def create(self, seed: int | None = None, nation_count: int = 7) -> SimulationSession:
        m = generate_map(seed=seed, nation_count=nation_count)
        sess = SimulationSession(m)
        self.save_session(sess)
        return sess

    def get(self, sim_id: str) -> SimulationSession | None:
        return self.load_session(sim_id)

    def register(self, sess: SimulationSession) -> SimulationSession:
        self.save_session(sess)
        return sess


REGISTRY = SimulationRegistry()
