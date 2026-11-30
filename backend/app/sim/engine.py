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

SEASONS: list[SeasonType] = ["spring", "summer", "autumn", "winter"]
SEASON_CN: dict[SeasonType, str] = {
    "spring": "春季",
    "summer": "夏季",
    "autumn": "秋季",
    "winter": "冬季",
}
POLICY_CN: dict[PolicyType, str] = {
    "farm": "种田发展",
    "tax": "加税增收",
    "pacify": "安抚维稳",
    "recruit": "征兵扩军",
    "fortify": "加固防线",
    "trade": "港口贸易",
}

# 3 mutually exclusive strategic law pairs (6 total) — concise frostgov-inspired trade-offs
LAWS_CATALOG: dict[str, dict] = {
    "conscription": {
        "name": "全民兵役",
        "excl": "elite_army",
        "desc": "征兵量+40%，但每季动荡+3、粮产-12%",
    },
    "elite_army": {
        "name": "精锐募兵",
        "excl": "conscription",
        "desc": "全军战力+15%，但军费维护+25%",
    },
    "agrarian_focus": {
        "name": "重农屯田",
        "excl": "maritime_trade",
        "desc": "粮产+25%、每季动荡-2，但金币税收-12%",
    },
    "maritime_trade": {
        "name": "海贸重商",
        "excl": "agrarian_focus",
        "desc": "港口金币+35%、跨海战力+12%，但陆地防守-10%",
    },
    "iron_rule": {
        "name": "严刑集权",
        "excl": "light_tax",
        "desc": "每季控制力+4，但每季动荡+3",
    },
    "light_tax": {
        "name": "轻徭减负",
        "excl": "iron_rule",
        "desc": "每季动荡-4，但金币税收-15%",
    },
}

# 4 national-level permanent strategic buildings (1 per nation, clear long-term differentiation)
BUILDINGS_CATALOG: dict[str, dict] = {
    "granary": {
        "name": "大粮仓",
        "cost": 650,
        "desc": "全国粮产+25%，旱灾减半（造价650钱）",
    },
    "armory": {
        "name": "兵工坊",
        "cost": 800,
        "desc": "全军战力+15%，征兵费用-15%（造价800钱）",
    },
    "shipyard": {
        "name": "深水船坞",
        "cost": 750,
        "desc": "抵消跨海登陆惩罚，港口商税+25%（造价750钱）",
    },
    "relay_station": {
        "name": "枢密驿站",
        "cost": 700,
        "desc": "疆域过大时控制力衰减减半，每季控制力+2（造价700钱）",
    },
}

TERRAIN_DEF_BONUS = {
    "plains": 1.00,
    "hills": 1.22,
    "mountain": 1.48,
    "forest": 1.20,
    "marsh": 1.24,
    "steppe": 0.94,
    "desert": 1.32,
    "island": 1.28,
    "sea": 1.00,
}

MONARCH_TRAITS_CATALOG: dict[str, dict[str, str]] = {
    # --- 正面 / 中性特质 (7) ---
    "bellicose": {
        "name": "好战尚武",
        "desc": "进攻战力+10%，但每季国内动荡+1；偏爱主动出兵扩张",
        "polarity": "positive",
    },
    "benevolent": {
        "name": "仁厚爱民",
        "desc": "每季国内动荡-2、控制力+1；重视休养生息与民生",
        "polarity": "positive",
    },
    "suspicious": {
        "name": "生性多疑",
        "desc": "防备他国背刺，遇背刺动荡减半；对外盟约极度谨慎",
        "polarity": "neutral",
    },
    "ambitious": {
        "name": "雄才大略",
        "desc": "钱粮产出+8%；志在一统天下，渴望吞并扩张",
        "polarity": "positive",
    },
    "cautious": {
        "name": "老成持重",
        "desc": "守城战力+12%；不打无把握之仗，稳步守成",
        "polarity": "positive",
    },
    "mercantile": {
        "name": "精于算计",
        "desc": "钱财收入+12%；擅长算经济账与筹码交换",
        "polarity": "positive",
    },
    "honorable": {
        "name": "重诺守信",
        "desc": "履约信誉恢复加倍、控制力+1；看重盟约与信用",
        "polarity": "positive",
    },
    # --- 负面 / 暗黑戏剧张力特质 (9) ---
    "treacherous": {
        "name": "权谋善变",
        "desc": "背刺爽约时自身动荡惩罚减半；为利益可随时翻脸捅刀",
        "polarity": "negative",
    },
    "tyrannical": {
        "name": "残暴不仁",
        "desc": "苛政强征（每季全国动荡+3、麾下名将忠诚-2）；极易逼反名将与触发藩镇割据",
        "polarity": "negative",
    },
    "extravagant": {
        "name": "奢靡无度",
        "desc": "大兴土木挥霍国库（每季赋税净损-15%）；财政吃紧时易铤而走险掠夺他国",
        "polarity": "negative",
    },
    "paranoid_purger": {
        "name": "猜忌功臣",
        "desc": "兔死狗烹（麾下名将每季忠诚-3，极易被敌国重金挖角叛逃）",
        "polarity": "negative",
    },
    "indecisive": {
        "name": "优柔寡断",
        "desc": "临阵迟疑（进攻战力-10%）；易错失战机或在盟友求援时爽约观望",
        "polarity": "negative",
    },
    "reckless": {
        "name": "穷兵黩武",
        "desc": "孤注一掷（进攻+8%但守城-12%、每季动荡+2）；爱四面开战，极易打空家底崩盘",
        "polarity": "negative",
    },
    "vengeful": {
        "name": "睚眦必报",
        "desc": "有仇必报（进攻战力+10%，每季动荡+1）；记恨宿敌不死不休，极难停战讲和",
        "polarity": "negative",
    },
    "corrupt": {
        "name": "宠信奸佞",
        "desc": "朝纲败坏（每季控制力-2、赋税-12%）；盛极而衰的典型昏君，边疆极易失控",
        "polarity": "negative",
    },
    "timid": {
        "name": "怯懦畏战",
        "desc": "软弱偏安（进攻战力-14%、守城+5%）；面对强敌易卑辞求和或割地退让",
        "polarity": "negative",
    },
}

_MONARCH_TRAIT_IDS: list[str] = list(MONARCH_TRAITS_CATALOG.keys())
_POSITIVE_TRAIT_IDS: list[str] = [k for k, v in MONARCH_TRAITS_CATALOG.items() if v.get("polarity") != "negative"]
_NEGATIVE_TRAIT_IDS: list[str] = [k for k, v in MONARCH_TRAITS_CATALOG.items() if v.get("polarity") == "negative"]
_INCOMPATIBLE_TRAIT_PAIRS: set[frozenset[str]] = {
    frozenset({"benevolent", "tyrannical"}),
    frozenset({"honorable", "treacherous"}),
    frozenset({"bellicose", "timid"}),
    frozenset({"reckless", "cautious"}),
    frozenset({"reckless", "timid"}),
    frozenset({"mercantile", "extravagant"}),
    frozenset({"benevolent", "paranoid_purger"}),
}


def _pick_monarch_traits(rng: np.random.Generator) -> list[str]:
    """立体抽签：55% 一正一负（最具历史人物张力）、25% 双负面（暴君/昏君危机）、20% 双正面（明君），并避开逻辑矛盾组合。"""
    roll = float(rng.random())
    if roll < 0.55:
        pools = (_POSITIVE_TRAIT_IDS, _NEGATIVE_TRAIT_IDS)
    elif roll < 0.80:
        pools = (_NEGATIVE_TRAIT_IDS, _NEGATIVE_TRAIT_IDS)
    else:
        pools = (_POSITIVE_TRAIT_IDS, _POSITIVE_TRAIT_IDS)

    for _ in range(24):
        t1 = str(pools[0][int(rng.integers(0, len(pools[0])))])
        t2 = str(pools[1][int(rng.integers(0, len(pools[1])))])
        if t1 != t2 and frozenset({t1, t2}) not in _INCOMPATIBLE_TRAIT_PAIRS:
            return [t1, t2]
    picked = rng.choice(_MONARCH_TRAIT_IDS, size=2, replace=False)
    return [str(t) for t in picked]

_INITIAL_MONARCH_PRESETS: dict[str, dict] = {
    "nation_1": {"surname": "萧", "first": "明", "traits": ["benevolent", "cautious"], "age": 42},
    "nation_2": {"surname": "拓跋", "first": "烈", "traits": ["bellicose", "ambitious"], "age": 39},
    "nation_3": {"surname": "秦", "first": "岳", "traits": ["cautious", "suspicious"], "age": 45},
    "nation_4": {"surname": "沈", "first": "衡", "traits": ["mercantile", "benevolent"], "age": 36},
    "nation_5": {"surname": "顾", "first": "清澜", "traits": ["mercantile", "treacherous"], "age": 34},
    "nation_6": {"surname": "林", "first": "沧月", "traits": ["ambitious", "bellicose"], "age": 31},
    "nation_7": {"surname": "苏", "first": "瑾", "traits": ["suspicious", "treacherous"], "age": 29},
    "nation_8": {"surname": "呼延", "first": "朔", "traits": ["bellicose", "honorable"], "age": 37},
}

_SUCCESSOR_GIVEN_POOL: list[str] = [
    "昭", "景", "渊", "恒", "毅", "宁", "宣", "锋", "澈", "峻", "岚", "熙", "承", "凛", "晏", "策",
]

POACH_COST = 250
RANSOM_FEE = 350
COUNCIL_INTERVAL = 8
_REBEL_COLORS = ["#c86b5e", "#6d8fb0", "#a685b8", "#7aa686", "#c49a52"]

INITIAL_HERO_PRESETS: dict[str, list[dict]] = {
    "nation_1": [
        {"name": "霍镇岳", "title": "镇国大将军", "role": "general", "valor": 91, "wit": 76, "loyalty": 88},
        {"name": "裴景行", "title": "中书令", "role": "strategist", "valor": 62, "wit": 93, "loyalty": 86},
    ],
    "nation_2": [
        {"name": "赫连铁", "title": "玄甲先锋", "role": "general", "valor": 95, "wit": 70, "loyalty": 86},
        {"name": "宇文策", "title": "北境军师", "role": "strategist", "valor": 68, "wit": 86, "loyalty": 84},
    ],
    "nation_3": [
        {"name": "白守关", "title": "铁门都督", "role": "general", "valor": 90, "wit": 78, "loyalty": 89},
        {"name": "公孙度", "title": "西岐谋主", "role": "strategist", "valor": 65, "wit": 91, "loyalty": 85},
    ],
    "nation_4": [
        {"name": "陆清帆", "title": "水泽都统", "role": "general", "valor": 85, "wit": 80, "loyalty": 86},
        {"name": "范知水", "title": "江南计相", "role": "strategist", "valor": 60, "wit": 92, "loyalty": 88},
    ],
    "nation_5": [
        {"name": "戚破浪", "title": "楼船总兵", "role": "general", "valor": 88, "wit": 77, "loyalty": 84},
        {"name": "沈算珠", "title": "东澜财相", "role": "strategist", "valor": 58, "wit": 94, "loyalty": 85},
    ],
    "nation_6": [
        {"name": "林惊涛", "title": "东海女将", "role": "general", "valor": 92, "wit": 75, "loyalty": 87},
        {"name": "谢观澜", "title": "海权参赞", "role": "strategist", "valor": 66, "wit": 87, "loyalty": 84},
    ],
    "nation_7": [
        {"name": "周断锋", "title": "游击骁将", "role": "general", "valor": 86, "wit": 74, "loyalty": 82},
        {"name": "苏纵横", "title": "纵横策士", "role": "strategist", "valor": 61, "wit": 95, "loyalty": 83},
    ],
    "nation_8": [
        {"name": "阿史那狼", "title": "草原狼骑", "role": "general", "valor": 94, "wit": 68, "loyalty": 88},
        {"name": "萨满苍", "title": "大帐智者", "role": "strategist", "valor": 64, "wit": 84, "loyalty": 86},
    ],
}


def create_initial_heroes(nation_ids: list[str]) -> list[HeroRecord]:
    heroes: list[HeroRecord] = []
    for nid in nation_ids:
        presets = INITIAL_HERO_PRESETS.get(nid, [])
        for idx, hp in enumerate(presets, start=1):
            heroes.append(
                HeroRecord(
                    id=f"hero_{nid}_{idx}",
                    name=hp["name"],
                    title=hp["title"],
                    role=hp["role"],
                    nation_id=nid,
                    valor=hp["valor"],
                    wit=hp["wit"],
                    loyalty=hp["loyalty"],
                    status="active",
                )
            )
    return heroes


def create_initial_monarch(nation_id: str, seed: int) -> MonarchProfile:
    idx = sum(ord(c) for c in nation_id)
    rng = np.random.default_rng(seed + idx * 977)
    preset = _INITIAL_MONARCH_PRESETS.get(nation_id)
    if preset:
        name = f"{preset['surname']}{preset['first']}"
        age = int(preset["age"]) + int(rng.integers(-5, 6))
    else:
        name = f"赵{_SUCCESSOR_GIVEN_POOL[int(rng.integers(0, len(_SUCCESSOR_GIVEN_POOL)))]}"
        age = int(rng.integers(28, 48))
    traits = _pick_monarch_traits(rng)
    lifespan = int(rng.integers(max(age + 8, 56), 74))
    return MonarchProfile(name=name, generation=1, age=age, lifespan=lifespan, traits=traits)


def create_successor_monarch(nation_id: str, prev: MonarchProfile | None, rng: np.random.Generator) -> MonarchProfile:
    preset = _INITIAL_MONARCH_PRESETS.get(nation_id)
    surname = preset["surname"] if preset else "赵"
    old_name = prev.name if prev else ""
    given = _SUCCESSOR_GIVEN_POOL[int(rng.integers(0, len(_SUCCESSOR_GIVEN_POOL)))]
    if f"{surname}{given}" == old_name:
        given = _SUCCESSOR_GIVEN_POOL[(int(rng.integers(1, len(_SUCCESSOR_GIVEN_POOL))) + 3) % len(_SUCCESSOR_GIVEN_POOL)]
    new_gen = (prev.generation if prev else 1) + 1
    new_age = int(rng.integers(19, 34))
    new_lifespan = int(rng.integers(56, 75))
    return MonarchProfile(
        name=f"{surname}{given}",
        generation=new_gen,
        age=new_age,
        lifespan=new_lifespan,
        traits=_pick_monarch_traits(rng),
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
                reputation=100,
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
        """Export complete battle & chronicle history as a clean Markdown document."""
        lines = [
            f"# 沧澜域编年史（种子 {self.map.seed} · 局号 {self.sim_id}）",
            "",
            f"- **海域**：{self.map.sea_name}",
            f"- **推演跨度**：第 1 年春季 — 第 {self.latest.year} 年{SEASON_CN[self.latest.season]}（共 {self.latest.turn} 季）",
            "",
            "## 当前诸侯格局",
            "",
            "| 国家 | 状态 | 领土（郡） | 总兵力 | 国库 | 粮仓 | 控制力 | 动荡度 |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for n in sorted(self.latest.nations, key=lambda x: (-int(x.is_alive), -x.province_count, -x.manpower)):
            st = "存续" if n.is_alive else "已亡国"
            lines.append(
                f"| {n.name} | {st} | {n.province_count} | {n.manpower:,} | {n.treasury} | {n.food} | {n.control}% | {n.unrest}% |"
            )

        lines.extend(["", "## 历季大事与编年史", ""])
        for snap in self.history:
            header = f"### 第 {snap.year} 年 · {SEASON_CN[snap.season]}（T{snap.turn}）"
            chron = self.chronicles.get(snap.turn, "").strip()
            if not snap.events and not chron and snap.turn > 0:
                continue
            lines.append(header)
            if chron:
                lines.extend(["", f"> {chron}", ""])
            for ev in snap.events:
                prefix = "**[大事]** " if ev.major else ""
                lines.append(f"- {prefix}{ev.text}")
            lines.append("")
        return "\n".join(lines).strip() + "\n"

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
                if land_nb != from_prov_id:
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
                        self.truces[pair] = next_turn + 4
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
                        has_port = any(self.prov_static[pid].is_port for pid, pd in provs.items() if pd.owner_id == n.id)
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
                ps = self.prov_static[pid]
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
                    if any(provs[nb].owner_id != n.id for nb in self.prov_static[pid].neighbors if nb in provs)
                    or provs[pid].is_capital
                ] or owned
                per_p = max(1, new_troops // len(frontline))
                for pid in frontline:
                    provs[pid].garrison = min(9000, provs[pid].garrison + per_p)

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
        for nid, order in orders.items():
            attacker = nation_map[nid]
            if not attacker.is_alive:
                continue
            for atk in order.attacks:
                src_p = provs.get(atk.from_province_id)
                dst_p = provs.get(atk.target_province_id)
                if not src_p or not dst_p or src_p.owner_id != nid or dst_p.owner_id == nid:
                    continue

                def_id = dst_p.owner_id
                if def_id is not None:
                    curr_rel = diplo.get(nid, {}).get(def_id, "neutral")
                    if curr_rel in ("truce", "allied", "vassal", "overlord"):
                        continue

                sent = min(atk.troops, max(0, src_p.garrison - 300))
                if sent < 300:
                    continue
                src_p.garrison -= sent

                def_troops = dst_p.garrison
                dst_static = self.prov_static[atk.target_province_id]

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
                pre_turn_owner = prev.provinces[atk.target_province_id].owner_id if atk.target_province_id in prev.provinces else None
                if def_id is not None and pre_turn_owner == def_id:
                    hostile_pairs.add((nid, def_id))

                atk_res = {self.prov_static[pid].resource for pid, pd in provs.items() if pd.owner_id == nid and self.prov_static[pid].resource}
                def_res = {self.prov_static[pid].resource for pid, pd in provs.items() if def_id and pd.owner_id == def_id and self.prov_static[pid].resource}

                atk_mult = 1.0
                if not atk.is_naval and "horses" in atk_res:
                    atk_mult += 0.10
                if atk.is_naval and "timber" in atk_res:
                    atk_mult += 0.12
                if atk_gen is not None:
                    atk_mult += max(0.04, (atk_gen.valor - 60) * 0.004)
                if "bellicose" in atk_traits:
                    atk_mult += 0.10
                if "reckless" in atk_traits:
                    atk_mult += 0.08
                if "vengeful" in atk_traits:
                    atk_mult += 0.10
                if "indecisive" in atk_traits:
                    atk_mult -= 0.10
                if "timid" in atk_traits:
                    atk_mult -= 0.14
                if "elite_army" in atk_laws:
                    atk_mult += 0.15
                if "armory" in atk_blds:
                    atk_mult += 0.15
                if atk.is_naval and "maritime_trade" in atk_laws:
                    atk_mult += 0.12

                edge_pair = (
                    (atk.from_province_id, atk.target_province_id)
                    if atk.from_province_id < atk.target_province_id
                    else (atk.target_province_id, atk.from_province_id)
                )
                is_river_crossing = (not atk.is_naval) and (edge_pair in self.river_edges)
                if is_river_crossing and next_season != "winter":
                    atk_mult *= 0.85  # River crossing penalty; frozen in winter allows ice-crossing surprise!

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
                if atk.is_naval and next_season != "summer" and "shipyard" not in atk_blds:
                    def_mult += 0.14
                if def_id and orders.get(def_id) and orders[def_id].policy == "fortify":
                    def_mult += 0.15
                if "elite_army" in def_laws:
                    def_mult += 0.15
                if "armory" in def_blds:
                    def_mult += 0.15
                if not atk.is_naval and "maritime_trade" in def_laws:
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
                    move_verb = "渡海" if atk.is_naval else ("踏冰渡河" if (is_river_crossing and next_season == "winter") else "")
                    lm_suffix = f"【夺取{dst_static.landmark_name}！】" if dst_static.landmark_name else ""
                    events.append(SimEvent(
                        turn=next_turn, year=next_year, season=next_season, kind="capture",
                        text=f"{attacker.name}{lead_str}{move_verb}拿下了{dst_static.name}（原属{old_owner_name}）！{lm_suffix}",
                        nation_ids=[x for x in [nid, def_id] if x],
                        major=(def_id is not None or bool(dst_static.landmark)),
                    ))
                    # Battlefield hero capture / KIA roll on defeated defender's general
                    if def_gen is not None and def_id is not None:
                        def_gen.loyalty = max(20, def_gen.loyalty - 6)
                        roll = float(rng.random())
                        if roll < 0.06:
                            def_gen.status = "dead"
                            events.append(SimEvent(
                                turn=next_turn, year=next_year, season=next_season, kind="hero",
                                text=f"【大将阵亡】{old_owner_name}{def_gen.title}{def_gen.name}在{dst_static.name}血战中力竭阵亡！",
                                nation_ids=[nid, def_id], major=True,
                            ))
                        elif roll < 0.28:
                            def_gen.status = "captured"
                            def_gen.captor_id = nid
                            def_gen.captured_turns = 0
                            events.append(SimEvent(
                                turn=next_turn, year=next_year, season=next_season, kind="hero",
                                text=f"【生擒名将】{old_owner_name}{def_gen.title}{def_gen.name}在{dst_static.name}之战中被{attacker.name}生擒活捉，押入大牢！",
                                nation_ids=[nid, def_id], major=True,
                            ))
                else:
                    atk_loss = int(sent * 0.62)
                    def_loss = int(def_troops * min(0.55, (atk_power / max(def_power, 1.0)) * 0.45))
                    dst_p.garrison = max(200, def_troops - def_loss)
                    src_p.garrison += max(0, sent - atk_loss)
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

                battles.append(BattleRecord(
                    attacker_id=nid,
                    defender_id=def_id,
                    from_province_id=atk.from_province_id,
                    target_province_id=atk.target_province_id,
                    target_name=dst_static.name,
                    from_pos=list(self.prov_static[atk.from_province_id].center),
                    to_pos=list(dst_static.center),
                    attacker_troops=sent,
                    defender_troops=def_troops,
                    attacker_loss=atk_loss,
                    defender_loss=def_loss,
                    captured=captured,
                    is_naval=atk.is_naval,
                ))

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
                            if p_land in owned_set and p_land not in supplied:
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
                splinter.reputation = 90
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
                    reputation=85,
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
