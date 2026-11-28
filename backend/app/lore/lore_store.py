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
        "bio": "坐镇中原大河沃土，举止端方，惯于居中调度、以财赋礼法服人。",
        "desire": "稳固中原霸权，逐步收复并整合周边要地。",
        "fear": "陷入北渊、西岐、南泽多线围攻而首尾难顾。",
        "short_goal": "先固天京周边并寻求一处可靠盟友，避免四面树敌。",
    },
    "nation_2": {
        "id": "nation_2",
        "name": "大渊国主",
        "bio": "北境铁骑统帅，性格冷峻果决，崇尚武功与效率。",
        "desire": "破关南下占据富庶平原，进而谋求东出良港。",
        "fear": "大军顿兵坚城、后方控制力崩塌导致霸业中道崩殂。",
        "short_goal": "集结锐卒抢占关隘或吞并缓冲弱邻，建立南下跳板。",
    },
    "nation_3": {
        "id": "nation_3",
        "name": "西岐国主",
        "bio": "深居群山雄关的兵家君主，沉稳老辣、善于隐忍蓄势。",
        "desire": "择机东出雄关问鼎中原，或南下打通盐铁与出海口。",
        "fear": "被强邻封死关口困死山中，或出兵过早导致老巢空虚。",
        "short_goal": "巩固铁门雄关防务，趁中原或南泽内耗之机出兵扩土。",
    },
    "nation_4": {
        "id": "nation_4",
        "name": "南泽国主",
        "bio": "水乡林泽之主，辞锋华美而重实利，精于舟楫水战与安抚豪强。",
        "desire": "平定内患、掌控南岸海贸，并向海峡岛屿与江淮北上扩张。",
        "fear": "国内豪强叛乱与动荡失控，或被北方骑兵冲破平原作战。",
        "short_goal": "优先稳固中央控制力，同时争夺海峡跳板岛屿。",
    },
    "nation_5": {
        "id": "nation_5",
        "name": "东澜国主",
        "bio": "东岸半岛商贸之主，精明善算，惯用金钱与航线作筹码。",
        "desire": "垄断沧澜海峡商路，以富强之资在陆海大国间左右逢源。",
        "fear": "半岛陆路根部被陆权强国切断，同时遭蓬国水师两面夹击。",
        "short_goal": "发展港口海贸，抢占海峡跳板岛并与陆上强国维持均势。",
    },
    "nation_6": {
        "id": "nation_6",
        "name": "蓬国国主",
        "bio": "东海群岛之主，孤傲灵活，深谙离岸制衡与两栖突袭之道。",
        "desire": "独霸沧澜海制海权，并在大陆沿海夺取稳固桥头堡。",
        "fear": "大陆出现统一大帝国后倾举国之力渡海灭蓬。",
        "short_goal": "第一时间夺取海峡跳板岛屿，并扶弱抑强牵制大陆强国。",
    },
    "nation_7": {
        "id": "nation_7",
        "name": "岚国国主",
        "bio": "夹缝小国之君，警觉谦谨，深谙合纵连横与韬光养晦。",
        "desire": "在强邻夹击下保全社稷，并趁大国火并时浑水摸鱼扩充疆土。",
        "fear": "遭到大渊或景朝单独吞并而孤立无援。",
        "short_goal": "迅速寻找强援结盟，避免与强敌正面硬碰。",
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
