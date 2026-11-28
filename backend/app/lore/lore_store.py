from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import threading
from typing import Any

# Single source of truth for CharSheet editable fields (G1 & G2)
PERSONA_FIELDS: tuple[str, ...] = ("id", "name", "bio", "desire", "fear", "short_goal")
VALID_TARGETS: tuple[str, ...] = ("monarch_decision", "chronicler")
VALID_CHANNELS: tuple[str, ...] = ("lore", "demo", "secret")

DEFAULT_LORE_PATH = Path("runtime") / "lore_state.json"
_LORE_LOCK = threading.RLock()

DEFAULT_WRITER_PRESETS: dict[str, dict[str, str]] = {
    "plain": {
        "id": "plain",
        "name": "白话战报体（默认）",
        "content": "用清晰、流畅、一看就懂的现代大白话撰写本季度战报：像战略解说和局势复盘一样直白自然，讲清谁结盟了、谁突袭拿下了哪里、谁陷入危机，严禁使用文言文和「之乎者也、矣、遂、乃」等古文虚词。",
    },
    "geopolitics": {
        "id": "geopolitics",
        "name": "现代地缘简报",
        "content": "以现代战略研究所简报口吻用白话文落笔：条理清晰、直指补给线、制海权、缓冲地带与均势变化，语言冷静专业。",
    },
    "yanyi": {
        "id": "yanyi",
        "name": "白话评书体",
        "content": "用生动带感的现代白话说书口吻讲述本季战局：节奏明快、有画面感，突出各国合纵连横与背刺翻盘的戏剧性，不用晦涩文言文。",
    },
    "tongjian": {
        "id": "tongjian",
        "name": "通鉴文言体",
        "content": "以《资治通鉴》般的冷峻编年笔法落笔：克制、凝练、重因果与地缘利害，直书诸侯兴衰与战局转折。",
    },
}

DEFAULT_CHARSHEETS: dict[str, dict[str, Any]] = {
    "nation_1": {
        "id": "nation_1",
        "name": "景朝国主",
        "bio": "掌管中原大河平原的大国领袖，性格沉稳，擅长用钱粮优势和外交平衡局势。",
        "desire": "稳住中原核心优势，逐步吃掉周边要地扩大版图。",
        "fear": "同时遭到大渊、西岐、南泽多面围攻，首尾顾不过来。",
        "short_goal": "先稳住首都周边防线，找一个靠谱盟友，避免四面开战。",
    },
    "nation_2": {
        "id": "nation_2",
        "name": "大渊国主",
        "bio": "北境陆军统帅，做事果断强硬，讲究实力说话、绝不拖泥带水。",
        "desire": "突破关口南下抢占富庶平原，并向东打通出海港口。",
        "fear": "主力被坚城拖死、后方控制力崩盘导致攻势瓦解。",
        "short_goal": "集中兵力抢占关口或吃掉弱小邻国，打开南下通道。",
    },
    "nation_3": {
        "id": "nation_3",
        "name": "西岐国主",
        "bio": "守着西南群山关口的务实领袖，沉得住气，擅长防守反击。",
        "desire": "找准机会向东打进中原，或者向南抢占出海口。",
        "fear": "被强邻封死在山里出不去，或者冒进导致老家失守。",
        "short_goal": "守稳关键山口，等中原或南泽打起来再趁机出兵。",
    },
    "nation_4": {
        "id": "nation_4",
        "name": "南泽国主",
        "bio": "南部水乡林地之主，精明灵活，重视地方安稳、水路和港口贸易。",
        "desire": "先稳住内部控制力，再靠海贸富国，伺机北上或抢海岛。",
        "fear": "国内动荡爆发内乱，或者被北方骑兵在平原打崩。",
        "short_goal": "优先安抚国内降低动荡，同时派兵抢占海峡跳板小岛。",
    },
    "nation_5": {
        "id": "nation_5",
        "name": "东澜国主",
        "bio": "东岸商贸半岛执政官，精于算账，习惯用钱、港口和航线做交易。",
        "desire": "控制海峡商路赚大钱，在陆上大国和海岛国之间左右逢源。",
        "fear": "半岛陆路后方被切断，同时被蓬国从海上夹击。",
        "short_goal": "发展港口贸易，抢下海峡中间的小岛并与陆上强邻保持均势。",
    },
    "nation_6": {
        "id": "nation_6",
        "name": "蓬国国主",
        "bio": "东海群岛之主，自信果敢，最擅长跨海突袭和离岸制衡。",
        "desire": "牢牢掌握制海权，并在大陆沿海抢下稳固的桥头堡。",
        "fear": "大陆出现大一统帝国，集中全力跨海反攻把蓬国灭掉。",
        "short_goal": "第一时间抢占海峡跳板小岛，帮弱国牵制大陆最强的国家。",
    },
    "nation_7": {
        "id": "nation_7",
        "name": "岚国国主",
        "bio": "夹缝小国之主，警觉务实，深谙找靠山和趁乱捡漏的生存法则。",
        "desire": "在强邻夹缝中活下来，并趁大国互殴时偷抢地盘做大。",
        "fear": "孤立无援地被大渊或景朝单独吞并。",
        "short_goal": "赶紧找一个大国结盟保命，绝不和强国硬碰硬。",
    },
}


def _resolve_path(state_path: Path | None = None) -> Path:
    if state_path is not None:
        return state_path
    env = os.environ.get("CANGLAN_LORE_PATH")
    return Path(env) if env else DEFAULT_LORE_PATH


def _default_state() -> dict[str, Any]:
    # Engine seeds ZERO default lorebook entries (Spec §2.2.2 Rule 7)
    return {
        "version": 1,
        "charsheets": {k: dict(v) for k, v in DEFAULT_CHARSHEETS.items()},
        "lorebook": [],
        "budgets": {
            "constant_chars": 600,
            "dynamic_chars": 800,
            "max_content_chars": 600,
            "default_depth": 4,
        },
        "writer_voice": dict(DEFAULT_WRITER_PRESETS["plain"]),
    }


def load_lore_state(state_path: Path | None = None) -> dict[str, Any]:
    path = _resolve_path(state_path)
    with _LORE_LOCK:
        if not path.exists():
            return _default_state()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return _default_state()
            base = _default_state()
            if isinstance(raw.get("charsheets"), dict):
                base["charsheets"] = raw["charsheets"]
            if isinstance(raw.get("lorebook"), list):
                base["lorebook"] = raw["lorebook"]
            if isinstance(raw.get("budgets"), dict):
                base["budgets"].update(raw["budgets"])
            if isinstance(raw.get("writer_voice"), dict):
                base["writer_voice"] = raw["writer_voice"]
            return base
        except Exception:
            return _default_state()


def save_lore_state(state: dict[str, Any], state_path: Path | None = None) -> dict[str, Any]:
    path = _resolve_path(state_path)
    with _LORE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    return state


def upsert_charsheet(
    entity_id: str,
    patch: dict[str, Any],
    state_path: Path | None = None,
) -> dict[str, Any]:
    """Update whitelisted CharSheet fields while preserving unknown extension fields (G2)."""
    with _LORE_LOCK:
        state = load_lore_state(state_path)
        existing = dict(state["charsheets"].get(entity_id, {"id": entity_id}))
        # Preserve unknown extension fields untouched; update incoming known + unknown fields cleanly
        for k, v in patch.items():
            if k == "id":
                continue
            if k in ("name",):
                existing[k] = str(v).strip()[:40]
            elif k in ("bio", "desire", "fear", "short_goal"):
                existing[k] = str(v).strip()[:400]
            else:
                existing[k] = v
        existing["id"] = entity_id
        state["charsheets"][entity_id] = existing
        save_lore_state(state, state_path)
        return existing


def normalize_lore_entry(raw: dict[str, Any], max_content_chars: int = 600) -> dict[str, Any]:
    targets = raw.get("targets")
    if not isinstance(targets, list) or not targets:
        raise ValueError("世界书条目必须至少指定一个生效调用点 (targets 不能为空)")
    valid_t = [str(t) for t in targets if str(t) in VALID_TARGETS]
    if not valid_t:
        raise ValueError(f"targets 必须包含合法调用点：{VALID_TARGETS}")

    content = str(raw.get("content") or "").strip()[:max_content_chars]
    if not content:
        raise ValueError("世界书正文 content 不能为空")

    title = str(raw.get("title") or "").strip()[:40]
    keys_raw = raw.get("keys") if isinstance(raw.get("keys"), list) else []
    keys = [str(k).strip()[:20] for k in keys_raw if str(k).strip()][:8]

    depth_raw = raw.get("depth")
    depth = None if (depth_raw is None or depth_raw == "") else max(1, int(depth_raw))

    position = str(raw.get("position") or "before").strip()
    if position not in ("before", "after"):
        position = "before"

    channel = str(raw.get("channel") or "lore").strip()
    if channel not in VALID_CHANNELS:
        channel = "lore"

    priority = max(1, min(999, int(raw.get("priority", 100))))

    return {
        "id": str(raw.get("id") or f"lore_{abs(hash(title + content)) % 1000000}"),
        "title": title,
        "content": content,
        "constant": bool(raw.get("constant", False)),
        "keys": keys,
        "depth": depth,
        "position": position,
        "targets": valid_t,
        "priority": priority,
        "enabled": bool(raw.get("enabled", True)),
        "channel": channel,
    }


def scan_lorebook(
    entries: list[dict[str, Any]],
    recent_texts: list[str],
    target: str,
    constant_budget: int = 600,
    dynamic_budget: int = 800,
    default_depth: int = 4,
) -> dict[str, Any]:
    """
    Scan lorebook with:
    - Constant pool & dynamic trigger pool budget isolation (G4)
    - Entry-level depth scanning
    - #title# BFS recursive expansion with cycle guard; refs ordered after primary hits (G5)
    - Non-'lore' channels excluded from lore quota
    - Whole-entry skip into 'dropped' when over budget (never half-truncated)
    """
    eligible = [
        e for e in entries
        if e.get("enabled", True)
        and e.get("channel", "lore") == "lore"
        and target in (e.get("targets") or [])
    ]
    by_title = {e["title"]: e for e in eligible if e.get("title")}

    # 1. Separate constant hits vs keyword hits
    const_candidates = [e for e in eligible if e.get("constant")]
    const_candidates.sort(key=lambda e: (-int(e.get("priority", 100)), str(e.get("id", ""))))

    dyn_primary: list[dict[str, Any]] = []
    for e in eligible:
        if e.get("constant"):
            continue
        keys = e.get("keys") or []
        if not keys:
            continue  # Empty keys + non-constant => never matches (G5)
        depth = e.get("depth") or default_depth
        corpus = "\n".join(recent_texts[-depth:]).lower()
        if any(k.lower() in corpus for k in keys):
            dyn_primary.append(e)
    dyn_primary.sort(key=lambda e: (-int(e.get("priority", 100)), str(e.get("id", ""))))

    # 2. BFS recursive expansion for #name# references (referenced entries ordered AFTER primary hits)
    def expand_refs(primaries: list[dict[str, Any]], seen_ids: set[str]) -> list[tuple[dict[str, Any], str]]:
        ordered: list[tuple[dict[str, Any], str]] = []
        queue: deque[dict[str, Any]] = deque()
        for e in primaries:
            if e["id"] not in seen_ids:
                seen_ids.add(e["id"])
                ordered.append((e, "constant" if e.get("constant") else "keyword"))
                queue.append(e)

        while queue:
            curr = queue.popleft()
            text = curr.get("content", "")
            for title, ref_entry in by_title.items():
                if f"#{title}#" in text and ref_entry["id"] not in seen_ids:
                    seen_ids.add(ref_entry["id"])
                    ordered.append((ref_entry, f"ref:{curr.get('title') or curr['id']}"))
                    queue.append(ref_entry)
        return ordered

    seen_all: set[str] = set()
    const_expanded = expand_refs(const_candidates, seen_all)
    dyn_expanded = expand_refs(dyn_primary, seen_all)

    # 3. Apply isolated budgets (whole-entry drop, never truncate)
    before_hits: list[dict[str, Any]] = []
    after_hits: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []

    const_used = 0
    for entry, source in const_expanded:
        cost = len(entry["content"])
        if const_used + cost <= constant_budget:
            const_used += cost
            rec = {"entry": entry, "source": source, "pool": "constant"}
            (before_hits if entry.get("position", "before") == "before" else after_hits).append(rec)
        else:
            dropped.append({"id": entry["id"], "title": entry.get("title", ""), "pool": "constant", "reason": "超常量池预算"})

    dyn_used = 0
    for entry, source in dyn_expanded:
        cost = len(entry["content"])
        if dyn_used + cost <= dynamic_budget:
            dyn_used += cost
            rec = {"entry": entry, "source": source, "pool": "dynamic"}
            (before_hits if entry.get("position", "before") == "before" else after_hits).append(rec)
        else:
            dropped.append({"id": entry["id"], "title": entry.get("title", ""), "pool": "dynamic", "reason": "超动态池预算"})

    return {
        "before": before_hits,
        "after": after_hits,
        "dropped": dropped,
        "constant_used": const_used,
        "constant_budget": constant_budget,
        "dynamic_used": dyn_used,
        "dynamic_budget": dynamic_budget,
    }
