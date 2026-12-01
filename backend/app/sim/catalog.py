from __future__ import annotations

import numpy as np

from .schemas import HeroRecord, MonarchProfile, PolicyType, SeasonType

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
