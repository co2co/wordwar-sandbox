from __future__ import annotations

from pathlib import Path
from typing import Any

from ..cognitive.persona_memory import (
    DEFAULT_MEMORY_BUDGET,
    load_memory,
    load_shared_memory,
    load_soul,
    load_world,
)
from .lore_store import load_lore_state, scan_lorebook


def _render_lore_block(title: str, hits: list[dict[str, Any]]) -> str:
    """Render lorebook content ONLY (never inject entry titles into prompt text)."""
    if not hits:
        return ""
    lines = [f"[{title}]"]
    for h in hits:
        lines.append(f"- {h['entry']['content']}")
    return "\n".join(lines)


def assemble_monarch_messages(
    nation_id: str,
    save_id: str,
    brief_text: str,
    candidates_json: str,
    recent_public_logs: list[str],
    private_messages: list[str] | None = None,
    retry_hint: str | None = None,
    entities_dir: Path | None = None,
    runtime_dir: Path | None = None,
    lore_path: Path | None = None,
    memory_char_budget: int = DEFAULT_MEMORY_BUDGET,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """
    Callsite A (Structured Monarch Decision):
    - Strictly NO Writer Voice injected (G8)
    - Single messages[0] system block (G8)
    - Identical shared prefix (WORLD + Common Rules + before Lore + SHARED_MEMORY) placed first for KV Cache reuse
    - SOUL.md never truncated; private MEMORY.md isolated per (save_id, nation_id)
    - Order at end of user message: after Lore -> retry_hint -> task + strict JSON contract
    """
    lore_state = load_lore_state(lore_path)
    budgets = lore_state["budgets"]
    scan = scan_lorebook(
        lore_state["lorebook"],
        recent_texts=[*recent_public_logs, brief_text],
        target="monarch_decision",
        constant_budget=budgets["constant_chars"],
        dynamic_budget=budgets["dynamic_chars"],
        default_depth=budgets["default_depth"],
    )

    world_text = load_world(entities_dir)
    shared_mem = load_shared_memory(save_id, runtime_dir)
    soul_text = load_soul(nation_id, entities_dir)
    private_mem = load_memory(nation_id, save_id, runtime_dir)
    charsheet = lore_state["charsheets"].get(nation_id, {})

    mem_truncated = False
    if len(private_mem) > memory_char_budget:
        private_mem = private_mem[:memory_char_budget].rstrip() + "\n...(记忆已达预算上限，待压缩)"
        mem_truncated = True

    # === 1. Contiguous Shared Prefix (identical across all nations in same quarter for KV Cache reuse) ===
    sys_sections: list[str] = []
    if world_text:
        sys_sections.append(f"## 世界与公共背景\n{world_text}")

    sys_sections.append(
        "## 季度决策基本规则\n"
        "你是一个国家的最高领导人，每季度根据国情简报和合法候选列表下达一次结构化决策。\n"
        "- 合法性由规则引擎检查：只能从候选列表里选择真实存在的地盘 ID、国家 ID 和政策选项，不能编造不存在的地名或兵力。\n"
        "- 世界设定是补充约束，不改变输出 JSON 格式要求。\n"
        "- 语言硬要求：所有文字字段（edict、secret_note、memory）必须使用自然直白的现代大白话，严禁使用文言文、半文言或四字古风套话！"
    )

    before_lore = _render_lore_block("世界设定", scan["before"])
    if before_lore:
        sys_sections.append(before_lore)

    if shared_mem:
        sys_sections.append(f"## 天下公开大事记\n{shared_mem}")

    # === 2. Per-Entity Private Cognitive Layer (SOUL + CharSheet + Private MEMORY) ===
    if soul_text:
        sys_sections.append(f"## 你的核心身份与灵魂（最高准则）\n{soul_text}")

    if charsheet:
        cs_lines = [
            f"【国主档案】{charsheet.get('name', nation_id)}：{charsheet.get('bio', '')}",
            f"核心渴望：{charsheet.get('desire', '')}",
            f"核心恐惧：{charsheet.get('fear', '')}",
        ]
        if charsheet.get("short_goal"):
            cs_lines.append(f"近期意图：{charsheet['short_goal']}")
        sys_sections.append("\n".join(cs_lines))

    if private_mem:
        sys_sections.append(f"## 你的私人长期记忆（仅本国所知）\n{private_mem}")

    sys_sections.append(
        "## 表达与视角守恒\n"
        "请严格以本国国主视角作断：遵循你的核心渴望与核心恐惧，保持你灵魂中的诏书口吻与判断节奏；"
        "只使用你已知或亲历的情报，绝不凭空知晓他国密谋。"
    )

    system_prompt = "\n\n".join(sys_sections)

    # === 3. User Message (Context -> Private Envoys -> after Lore -> retry_hint -> Task + Contract) ===
    user_parts: list[str] = [f"【本季国情简报】\n{brief_text}"]

    if private_messages:
        user_parts.append("【本国收到的密信与专使情报（仅你可见）】\n" + "\n".join(f"- {m}" for m in private_messages))

    after_lore = _render_lore_block("世界设定·此刻", scan["after"])
    if after_lore:
        user_parts.append(after_lore)

    if retry_hint:
        user_parts.append(f"[上次未通过的原因，本次必须修正]\n{retry_hint}")

    user_parts.append(
        f"【本季合法候选闭集（严禁超出以下 ID 与枚举）】\n{candidates_json}\n\n"
        "【要求与输出契约】\n"
        "- policy 必选，只能是 farm / tax / pacify / recruit / fortify / trade 之一。\n"
        "- recruit_ratio 为 0.0 到 0.5 的小数。\n"
        "- diplomacy 可为空数组；每项 {\"action\":\"declare_war|propose_alliance|propose_peace|demand_vassal\",\"target_nation_id\":\"...\"}。\n"
        "- attacks 可为空数组（最多 2 路）；每项 {\"from_province_id\":\"...\",\"target_province_id\":\"...\",\"troops\":整数,\"is_naval\":布尔}，必须来自合法候选。\n"
        "- enact_law 可选，填 can_enact_laws 里的一个法典 ID（如 \"conscription\"）或 null；repeal_law 可选，填 can_repeal_laws 里的 ID 或 null；build 可选，填 can_build 里的一个基建 ID（如 \"armory\"）或 null。\n"
        "- prisoner_action 可选：若 captured_prisoners 非空，可填 {\"hero_id\":\"...\",\"action\":\"recruit|execute|ransom\"}（劝降/斩杀/索赎金350）或 null。\n"
        "- poach_hero_id 可选：若 poachable_heroes 非空且国库>=250，可填其中一个 hero_id 花250钱重金策反敌国低忠诚名臣，或 null。\n"
        "- council_vote 可选：若 council_proposal 非空（本季召开沧澜会盟），必须表态填 \"yes\"（赞成）/ \"no\"（反对）/ \"abstain\"（弃权），非会盟季填 null。\n"
        "- edict 必填，30 字以内的本季公开表态，必须用大白话直接说清楚打算干什么（例：「先把国内动荡压下去，同时找东澜结盟防着大渊」），严禁文言文！\n"
        "- secret_note 可选，给某一国的私密密信 {\"to\":\"nation_id\",\"text\":\"...\"} 或 null，必须用现代大白话直白沟通，严禁文言文！\n"
        "  若想在密信中附带可追踪的私下密约提议，可加可选字段 pact：{\"to\":\"nation_id\",\"text\":\"...\",\"pact\":{\"kind\":\"joint_attack\",\"target\":\"第三方nation_id\"}}（提议两季内共击第三方）或 {\"kind\":\"non_aggression\"}（提议两季内互不侵犯）；\n"
        "  注意：密信与密约提议需跨季由专使送达，对方要到下一季才会收到并答复，请耐心等待切勿心急！若本季简报已列出你与某国存在「当前生效密约」或「已发出待答复密约」，严禁重复向该国再发同类密约提议！\n"
        "- pact_response 可选：若 pending_pacts 非空（有他国上季发来的密约提议），可填 {\"pact_id\":\"...\",\"decision\":\"accept|reject\"} 决定接受或拒绝，未答复视为默认拒绝。\n"
        "- memory 必填，用 1 句现代大白话记下本季最核心的盘算、提防对象或恩怨（供下季回忆），严禁文言文！\n"
        "只输出一行严格 JSON，不要代码块、不要解释：\n"
        "{\"policy\":\"farm\",\"recruit_ratio\":0.25,\"diplomacy\":[],\"attacks\":[],\"enact_law\":null,\"repeal_law\":null,\"build\":null,\"edict\":\"...\",\"secret_note\":null,\"memory\":\"...\"}"
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "\n\n".join(user_parts)},
    ]
    meta = {
        "callsite": "monarch_decision",
        "entity_id": nation_id,
        "save_id": save_id,
        "has_soul": bool(soul_text),
        "memory_chars": len(private_mem),
        "memory_budget": memory_char_budget,
        "memory_truncated": mem_truncated,
        "lore_scan": scan,
        "writer_voice_injected": False,
    }
    return messages, meta


def assemble_chronicler_messages(
    year: int,
    season_cn: str,
    facts_text: str,
    recent_public_logs: list[str],
    lore_path: Path | None = None,
    entities_dir: Path | None = None,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """
    Callsite B (Free Narrative Chronicler):
    - Writer Voice MUST be injected at the very top of system prompt (G8)
    - Single messages[0] system block (G8)
    - Only consumes verified settled public facts (never leaks private secret_notes)
    """
    lore_state = load_lore_state(lore_path)
    budgets = lore_state["budgets"]
    writer = lore_state.get("writer_voice") or {"name": "中性史官", "content": "以简洁客观的编年体记录本季大事。"}

    scan = scan_lorebook(
        lore_state["lorebook"],
        recent_texts=[*recent_public_logs, facts_text],
        target="chronicler",
        constant_budget=budgets["constant_chars"],
        dynamic_budget=budgets["dynamic_chars"],
        default_depth=budgets["default_depth"],
    )

    world_text = load_world(entities_dir)
    sys_parts = [
        f"[执笔人设 · {writer.get('name', '史官')}]\n"
        "本段决定口吻、笔法与审美；不决定写什么事实，不得违背下方真实战报与输出纪律。\n"
        f"{writer.get('content', '')}"
    ]
    if world_text:
        sys_parts.append(f"## 世界背景\n{world_text}")

    before_lore = _render_lore_block("世界设定", scan["before"])
    if before_lore:
        sys_parts.append(before_lore)

    sys_parts.append(
        "[输出纪律]\n"
        "你的回复就是本季度的《沧澜编年史》正文（120–240 字）：\n"
        "1. 禁止前言、标题套话、规则复述或自我总结；\n"
        "2. 严格依据下方已发生的真实结算事实书写，绝不凭空捏造未发生的攻城或灭国；\n"
        "3. 除非上方执笔人设明确要求文言文，否则一律使用清晰易懂的现代白话文；\n"
        "4. 直接输出正文，写完即止。"
    )

    user_parts = [f"【第 {year} 年 · {season_cn} 已发生真实大事】\n{facts_text}"]
    after_lore = _render_lore_block("世界设定·此刻", scan["after"])
    if after_lore:
        user_parts.append(after_lore)
    user_parts.append("请撰写本季编年史正文。")

    messages = [
        {"role": "system", "content": "\n\n".join(sys_parts)},
        {"role": "user", "content": "\n\n".join(user_parts)},
    ]
    meta = {
        "callsite": "chronicler",
        "writer_voice": writer.get("name", ""),
        "writer_voice_injected": True,
        "lore_scan": scan,
    }
    return messages, meta
