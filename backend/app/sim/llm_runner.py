from __future__ import annotations

import json
from pathlib import Path
import re
import time
from typing import Any, Callable, Iterator
import numpy as np

from ..cognitive.persona_memory import append_shared_memory, append_turn_memory
from ..llm.client import LLMCallError, chat_completion, chat_completion_stream
from ..llm.config_store import load_store, resolve_entity_config
from ..lore.assembler import assemble_chronicler_messages, assemble_monarch_messages
from .engine import (
    BUILDINGS_CATALOG,
    LAWS_CATALOG,
    MONARCH_TRAITS_CATALOG,
    POLICY_CN,
    SEASON_CN,
    SimulationSession,
)
from .schemas import AttackOrder, DiplomaticAction, NationOrder, PactResponse, PolicyType, PrisonerDecision, SecretPact

DIPLO_CN = {
    "declare_war": "宣战",
    "propose_alliance": "提议结盟",
    "propose_peace": "遣使议和",
    "demand_vassal": "索求称臣",
    "break_alliance": "撕毁盟约",
}

VALID_POLICIES: set[str] = set(POLICY_CN.keys())
VALID_DIPLO_ACTIONS: set[str] = {
    "declare_war",
    "propose_alliance",
    "propose_peace",
    "demand_vassal",
    "break_alliance",
}

LLMCallable = Callable[..., tuple[str, dict[str, Any]]]


def _extract_first_json_object(raw_text: str) -> dict[str, Any] | None:
    """Tolerantly extract the first balanced JSON object from raw model output without throwing."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None
    text = raw_text.strip()
    # Strip markdown code fences if present
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        try:
            obj = json.loads(fence.group(1))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass

    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_str = False
    escape = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    obj = json.loads(text[start : idx + 1])
                    return obj if isinstance(obj, dict) else None
                except Exception:
                    return None
    return None


def _normalize_enum(raw: Any, valid_set: set[str]) -> str | None:
    """Normalize separator-joined enum copies (e.g., 'farm/tax') to first valid whitelist item."""
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if not s:
        return None
    if s in valid_set:
        return s
    for token in re.split(r"[/|、,\s]+", s):
        tok = token.strip()
        if tok in valid_set:
            return tok
    return None


def parse_monarch_order_json(
    raw_text: str,
    nation_id: str,
    candidates: dict[str, Any],
) -> tuple[NationOrder | None, dict[str, str] | None, str | None]:
    """
    G7-compliant parser:
    - Never throws uncaught exceptions
    - Separates required fields (policy, edict) from optional fields
    - Validates all IDs strictly against closed-set candidates
    Returns: (NationOrder | None, secret_note | None, error_reason | None)
    """
    obj = _extract_first_json_object(raw_text)
    if obj is None:
        return None, None, "输出不是合法 JSON 对象"

    policy_norm = _normalize_enum(obj.get("policy"), VALID_POLICIES)
    if policy_norm is None:
        return None, None, f"必填字段 policy 非法或缺失（收到: {obj.get('policy')!r}），必须是 {sorted(VALID_POLICIES)} 之一"

    edict_raw = obj.get("edict")
    if not isinstance(edict_raw, str) or not edict_raw.strip():
        return None, None, "必填字段 edict 缺失或为空"
    edict = edict_raw.strip()[:60]

    # Optional: recruit_ratio
    try:
        recruit_ratio = float(obj.get("recruit_ratio", 0.25))
        recruit_ratio = max(0.0, min(0.5, recruit_ratio))
    except (TypeError, ValueError):
        recruit_ratio = 0.25

    # Optional: diplomacy (strictly validated against diplomatic_targets)
    valid_diplo_ids = set(candidates.get("diplomatic_targets") or [])
    diplomacy: list[DiplomaticAction] = []
    if isinstance(obj.get("diplomacy"), list):
        for item in obj["diplomacy"][:3]:
            if not isinstance(item, dict):
                continue
            act = _normalize_enum(item.get("action"), VALID_DIPLO_ACTIONS)
            tid = str(item.get("target_nation_id") or "").strip()
            if act and tid in valid_diplo_ids:
                diplomacy.append(DiplomaticAction(action=act, target_nation_id=tid))  # type: ignore[arg-type]

    # Optional: attacks (strictly validated against closed-set land & naval target pairs)
    # Also filter out contradictory attacks against nations we are proposing peace/alliance to this same turn
    peace_or_ally_nations = {
        da.target_nation_id
        for da in diplomacy
        if da.action in ("propose_peace", "propose_alliance")
    }
    target_owner_map: dict[str, str | None] = {}
    for t in (candidates.get("land_targets") or []):
        target_owner_map[t["target"]] = t.get("owner")
    for t in (candidates.get("naval_targets") or []):
        target_owner_map.setdefault(t["target"], t.get("owner"))

    land_pairs = {(t["from"], t["target"]) for t in (candidates.get("land_targets") or [])}
    naval_pairs = {(t["from"], t["target"]) for t in (candidates.get("naval_targets") or [])}
    attacks: list[AttackOrder] = []
    if isinstance(obj.get("attacks"), list):
        for item in obj["attacks"][:2]:
            if not isinstance(item, dict):
                continue
            src = str(item.get("from_province_id") or "").strip()
            dst = str(item.get("target_province_id") or "").strip()
            if (src, dst) in land_pairs:
                is_naval = False
            elif (src, dst) in naval_pairs:
                is_naval = True
            else:
                continue
            dst_owner = target_owner_map.get(dst)
            if dst_owner and dst_owner in peace_or_ally_nations:
                continue
            try:
                troops = max(100, int(item.get("troops", 800)))
            except (TypeError, ValueError):
                troops = 800
            attacks.append(AttackOrder(from_province_id=src, target_province_id=dst, troops=troops, is_naval=is_naval))

    # Optional: enact_law / repeal_law / build (strictly validated against closed-set candidates)
    valid_enact = set(candidates.get("can_enact_laws") or [])
    valid_repeal = set(candidates.get("can_repeal_laws") or [])
    valid_build = set(candidates.get("can_build") or [])
    enact_law = _normalize_enum(obj.get("enact_law"), valid_enact) if valid_enact else None
    repeal_law = _normalize_enum(obj.get("repeal_law"), valid_repeal) if valid_repeal else None
    build_choice = _normalize_enum(obj.get("build"), valid_build) if valid_build else None

    # Optional: prisoner_action & poach_hero_id (strictly validated against closed-set candidates)
    valid_prisoner_ids = {p["hero_id"] for p in (candidates.get("captured_prisoners") or []) if isinstance(p, dict) and p.get("hero_id")}
    prisoner_action: PrisonerDecision | None = None
    pa_raw = obj.get("prisoner_action")
    if isinstance(pa_raw, dict) and valid_prisoner_ids:
        hid = str(pa_raw.get("hero_id") or "").strip()
        act = _normalize_enum(pa_raw.get("action"), {"recruit", "execute", "ransom"})
        if hid in valid_prisoner_ids and act:
            prisoner_action = PrisonerDecision(hero_id=hid, action=act)  # type: ignore[arg-type]

    valid_poach_ids = {p["hero_id"] for p in (candidates.get("poachable_heroes") or []) if isinstance(p, dict) and p.get("hero_id")}
    poach_raw = str(obj.get("poach_hero_id") or "").strip()
    poach_hero_id = poach_raw if poach_raw in valid_poach_ids else None

    valid_pending_pacts = {p["pact_id"] for p in (candidates.get("pending_pacts") or []) if isinstance(p, dict) and p.get("pact_id")}
    pact_response: PactResponse | None = None
    pr_raw = obj.get("pact_response")
    if isinstance(pr_raw, dict) and valid_pending_pacts:
        pid_str = str(pr_raw.get("pact_id") or "").strip()
        dec_str = _normalize_enum(pr_raw.get("decision"), {"accept", "reject"})
        if pid_str in valid_pending_pacts and dec_str:
            pact_response = PactResponse(pact_id=pid_str, decision=dec_str)  # type: ignore[arg-type]

    council_vote = None
    if candidates.get("council_proposal"):
        council_vote = _normalize_enum(obj.get("council_vote"), {"yes", "no", "abstain"})

    # Optional: secret_note (must target a valid diplomatic nation; optional pact sub-object)
    secret_note: dict[str, Any] | None = None
    sn_raw = obj.get("secret_note")
    if isinstance(sn_raw, dict):
        to_id = str(sn_raw.get("to") or "").strip()
        sn_text = str(sn_raw.get("text") or "").strip()[:120]
        if to_id in valid_diplo_ids and sn_text:
            secret_note = {"to": to_id, "text": sn_text}
            pact_raw = sn_raw.get("pact")
            if isinstance(pact_raw, dict):
                p_kind = _normalize_enum(pact_raw.get("kind"), {"joint_attack", "non_aggression"})
                if p_kind == "non_aggression":
                    secret_note["pact"] = {"kind": "non_aggression"}
                elif p_kind == "joint_attack":
                    p_target = str(pact_raw.get("target") or "").strip()
                    if p_target in valid_diplo_ids and p_target != to_id and p_target != nation_id:
                        secret_note["pact"] = {"kind": "joint_attack", "target": p_target}

    # Optional: memory (fallback handled by caller if empty)
    mem_raw = obj.get("memory")
    memory_note = mem_raw.strip()[:160] if isinstance(mem_raw, str) else ""

    order = NationOrder(
        nation_id=nation_id,
        policy=policy_norm,  # type: ignore[arg-type]
        recruit_ratio=recruit_ratio,
        diplomacy=diplomacy,
        attacks=attacks,
        enact_law=enact_law,
        repeal_law=repeal_law,
        build=build_choice,
        prisoner_action=prisoner_action,
        poach_hero_id=poach_hero_id,
        pact_response=pact_response,
        council_vote=council_vote,  # type: ignore[arg-type]
        edict=edict,
        memory=memory_note,
    )
    return order, secret_note, None


def _build_nation_brief(
    sess: SimulationSession,
    nation_id: str,
    store: dict[str, Any] | None = None,
    scenario_id: str = "default",
) -> str:
    snap = sess.latest
    nation = next(n for n in snap.nations if n.id == nation_id)
    nation_by_id = {n.id: n for n in snap.nations}
    diplo = snap.diplomacy.get(nation_id, {})

    owned = [pid for pid, pd in snap.provinces.items() if pd.owner_id == nation_id]
    if len(owned) <= 8:
        focus_ids = owned
        rear_ids: list[str] = []
    else:
        focus_ids = []
        rear_ids = []
        for pid in owned:
            ps = sess.prov_static[pid]
            pd = snap.provinces[pid]
            is_front = any(
                snap.provinces.get(nb) is not None and snap.provinces[nb].owner_id != nation_id
                for nb in ps.neighbors
            )
            if pd.is_capital or is_front or pd.is_isolated or bool(ps.landmark) or bool(ps.resource) or pd.unrest >= 45:
                focus_ids.append(pid)
            else:
                rear_ids.append(pid)

    prov_lines = [
        f"{sess.prov_static[pid].name}({pid}, 地形:{sess.prov_static[pid].terrain}"
        f"{', 名关要冲' if sess.prov_static[pid].is_chokepoint else ''}"
        f"{', 地标:' + sess.prov_static[pid].landmark_name if sess.prov_static[pid].landmark_name else ''}"
        f"{', 物产:' + sess.prov_static[pid].resource_name if sess.prov_static[pid].resource_name else ''}"
        f"{', [孤立断补!]' if snap.provinces[pid].is_isolated else ''}"
        f", 驻军:{snap.provinces[pid].garrison}, 控制:{snap.provinces[pid].control}%, 动荡:{snap.provinces[pid].unrest}%)"
        for pid in focus_ids
    ]
    if rear_ids:
        rear_garr = sum(snap.provinces[pid].garrison for pid in rear_ids)
        rear_ctrl = int(round(sum(snap.provinces[pid].control for pid in rear_ids) / len(rear_ids)))
        prov_lines.append(f"后方安全腹地共 {len(rear_ids)} 郡(总驻军:{rear_garr}, 均控制:{rear_ctrl}%)")

    landmark_lines: list[str] = []
    for p in sess.map.provinces:
        if p.landmark and p.landmark_name:
            o_id = snap.provinces[p.id].owner_id if p.id in snap.provinces else None
            o_name = nation_by_id[o_id].name if (o_id and o_id in nation_by_id) else "无主"
            landmark_lines.append(f"{p.landmark_name}({p.name}, 属{o_name})")
    landmarks_block = f"天下战略地标：{'；'.join(landmark_lines)}\n" if landmark_lines else ""
    diplo_lines: list[str] = []
    for oid, rel in diplo.items():
        if oid not in nation_by_id or not nation_by_id[oid].is_alive:
            continue
        other = nation_by_id[oid]
        rule_tag = ""
        if store is not None:
            _, o_meta = resolve_entity_config(store, f"nation:{scenario_id}:{oid}")
            if o_meta.get("is_rule"):
                rule_tag = "[规则托管，只认正式外交指令，不读密信]"
        rep_tag = f"（信誉:{other.reputation}）"
        diplo_lines.append(f"{other.name}({oid}): {rel}{rep_tag}{rule_tag}")
    laws_str = "、".join(LAWS_CATALOG[lid]["name"] for lid in nation.laws if lid in LAWS_CATALOG) or "暂无"
    blds_str = "、".join(BUILDINGS_CATALOG[bid]["name"] for bid in nation.buildings if bid in BUILDINGS_CATALOG) or "暂无"

    monarch_line = ""
    if nation.monarch is not None:
        m = nation.monarch
        trait_descs = "；".join(
            f"{MONARCH_TRAITS_CATALOG[t]['name']}({MONARCH_TRAITS_CATALOG[t]['desc']})"
            for t in m.traits
            if t in MONARCH_TRAITS_CATALOG
        )
        monarch_line = (
            f"当代国主：第 {m.generation} 代 {m.name}（{m.age} 岁）| 天下信誉 {nation.reputation}/100 | "
            f"性格特质：{trait_descs or '无'}\n"
        )

    pact_lines: list[str] = []
    for p in snap.pacts:
        if p.status != "active":
            continue
        if nation_id not in (p.proposer_id, p.partner_id):
            continue
        other_id = p.partner_id if p.proposer_id == nation_id else p.proposer_id
        other_name = nation_by_id[other_id].name if other_id in nation_by_id else other_id
        remain = max(1, p.due_turn - snap.turn)
        if p.kind == "joint_attack" and p.target_id:
            tgt_name = nation_by_id[p.target_id].name if p.target_id in nation_by_id else p.target_id
            pact_lines.append(f"与{other_name}密约共击{tgt_name}（剩余{remain}季，违约/背刺将暴跌信誉）")
        else:
            pact_lines.append(f"与{other_name}密约互不侵犯（剩余{remain}季，背刺突袭将暴跌信誉）")
    pending_lines: list[str] = []
    outgoing_pending_lines: list[str] = []
    for p in snap.pacts:
        if p.status != "pending":
            continue
        if p.partner_id == nation_id:
            from_name = nation_by_id[p.proposer_id].name if p.proposer_id in nation_by_id else p.proposer_id
            if p.kind == "joint_attack" and p.target_id:
                tgt_name = nation_by_id[p.target_id].name if p.target_id in nation_by_id else p.target_id
                pending_lines.append(f"{from_name}提议共击{tgt_name}（pact_id:{p.id}，可在 pact_response 填 accept 或 reject）")
            else:
                pending_lines.append(f"{from_name}提议互不侵犯（pact_id:{p.id}，可在 pact_response 填 accept 或 reject）")
        elif p.proposer_id == nation_id:
            to_name = nation_by_id[p.partner_id].name if p.partner_id in nation_by_id else p.partner_id
            if p.kind == "joint_attack" and p.target_id:
                tgt_name = nation_by_id[p.target_id].name if p.target_id in nation_by_id else p.target_id
                outgoing_pending_lines.append(f"已向{to_name}提议共击{tgt_name}（对方本季才会答复，请耐心等待勿重复发送）")
            else:
                outgoing_pending_lines.append(f"已向{to_name}提议互不侵犯（对方本季才会答复，请耐心等待勿重复发送）")
    pending_block = f"待答复密约提议：{'；'.join(pending_lines)}\n" if pending_lines else ""
    outgoing_block = f"已发出待对方答复的密约：{'；'.join(outgoing_pending_lines)}\n" if outgoing_pending_lines else ""

    pacts_block = f"当前生效密约：{'；'.join(pact_lines)}\n" if pact_lines else ""

    own_heroes = [h for h in snap.heroes if h.status == "active" and h.nation_id == nation_id]
    heroes_str = (
        "、".join(
            f"{h.title}{h.name}({'武' + str(h.valor) if h.role == 'general' else '谋' + str(h.wit)},忠{h.loyalty})"
            for h in own_heroes
        )
        or "暂无"
    )
    prisoners_here = [h for h in snap.heroes if h.status == "captured" and h.captor_id == nation_id]
    prisoners_line = (
        f"本国关押敌将：{'、'.join(f'{h.name}({h.id},忠{h.loyalty})' for h in prisoners_here)}\n"
        if prisoners_here
        else ""
    )

    council_prop = sess.build_council_proposal(snap)
    council_line = (
        f"【本季召开沧澜会盟】议题：{council_prop.title} —— {council_prop.description}（请在 council_vote 投 yes/no/abstain）\n"
        if council_prop
        else ""
    )

    # Grudge / Nemesis ledger line (high-priority emotional & narrative hook)
    grudge_items = sorted(
        ((oid, val) for oid, val in nation.grudges.items() if val >= 15 and oid in nation_by_id and nation_by_id[oid].is_alive),
        key=lambda x: x[1],
        reverse=True,
    )
    grudge_line = ""
    if grudge_items:
        g_parts: list[str] = []
        for oid, val in grudge_items[:3]:
            o_name = nation_by_id[oid].name
            reasons = nation.grudge_reasons.get(oid, [])
            r_str = f"（{'；'.join(reasons[-2:])}）" if reasons else ""
            tag = "【死敌】" if val >= 40 else ""
            g_parts.append(f"{tag}{o_name}({oid},仇恨{val}){r_str}")
        grudge_line = f"血海深仇（宿敌账本）：{'；'.join(g_parts)}\n"

    # Kill-shot endgame cue: adjacent 1-province enemies that can be eliminated now
    kill_shot_parts: list[str] = []
    seen_ks: set[str] = set()
    for pid in owned:
        for nb in sess.prov_static[pid].neighbors:
            nb_pd = snap.provinces.get(nb)
            if not nb_pd or not nb_pd.owner_id or nb_pd.owner_id == nation_id or nb_pd.owner_id in seen_ks:
                continue
            o_nat = nation_by_id.get(nb_pd.owner_id)
            if not o_nat or not o_nat.is_alive or o_nat.province_count != 1:
                continue
            if diplo.get(o_nat.id) in ("allied", "truce", "vassal", "overlord"):
                continue
            seen_ks.add(o_nat.id)
            kill_shot_parts.append(f"{o_nat.name}({o_nat.id})仅剩{sess.prov_static[nb].name}({nb},守军{nb_pd.garrison})")
    kill_shot_line = (
        f"【灭国战机】{'；'.join(kill_shot_parts)}——可集结多路合击一战灭国！\n"
        if kill_shot_parts
        else ""
    )

    return (
        f"当前时间：第 {snap.year} 年 · {SEASON_CN[snap.season]}（第 {snap.turn} 季）| 当前时代：{snap.era}\n"
        f"{council_line}"
        f"{monarch_line}"
        f"{grudge_line}"
        f"{kill_shot_line}"
        f"本国：{nation.name}（{nation.archetype}）| 领土 {nation.province_count} 郡 | 总兵力 {nation.manpower} | "
        f"国库 {nation.treasury}（上季{nation.gold_delta:+d}） | 粮仓 {nation.food}（上季{nation.food_delta:+d}） | 平均控制力 {nation.control}% | 动荡度 {nation.unrest}%\n"
        f"麾下名臣：{heroes_str}\n"
        f"{prisoners_line}"
        f"已生效法典：{laws_str} | 已建成战略基建：{blds_str}\n"
        f"{pacts_block}"
        f"{pending_block}"
        f"{outgoing_block}"
        f"{landmarks_block}"
        f"本国郡县：{'；'.join(prov_lines)}\n"
        f"外交态势：{'；'.join(diplo_lines) or '暂无'}\n"
    )


def _compact_candidates_for_llm(
    sess: SimulationSession,
    snap: Any,
    nation_id: str,
    cands: dict[str, Any],
    max_land: int = 12,
    max_naval: int = 4,
) -> dict[str, Any]:
    """
    Build a high-signal, token-lean candidate payload for the LLM prompt without weakening
    strict closed-set validation (parse_monarch_order_json still validates against full cands).
    """
    nation_by_id = {n.id: n for n in snap.nations}
    nation = nation_by_id.get(nation_id)
    diplo = snap.diplomacy.get(nation_id, {})
    grudges = nation.grudges if nation else {}
    naval_cap = 6 if (nation and nation.archetype == "东海海权岛国") else max_naval

    def _select_targets(raw_targets: list[dict[str, Any]], cap: int) -> list[dict[str, Any]]:
        scored: list[tuple[float, dict[str, Any]]] = []
        for t in raw_targets:
            owner = t.get("owner")
            rel = diplo.get(owner, "neutral") if owner else "neutral"
            if owner is not None and rel in ("allied", "truce", "vassal", "overlord"):
                continue
            src_pd = snap.provinces.get(t["from"])
            my_g = src_pd.garrison if src_pd else 0
            def_g = max(200, int(t.get("defender_garrison", 200)))
            ratio = my_g / def_g
            o_nat = nation_by_id.get(owner) if owner else None
            is_kill_shot = bool(o_nat and o_nat.is_alive and o_nat.province_count == 1)
            is_nemesis = bool(owner and grudges.get(owner, 0) >= 25)
            is_war = rel == "war"

            score = ratio * 10.0
            if is_kill_shot:
                score += 25.0
            if is_nemesis:
                score += 14.0
            if is_war:
                score += 10.0
            if owner is None:
                score += 8.0

            compact_item: dict[str, Any] = {
                "from": t["from"],
                "target": t["target"],
                "owner": owner,
                "my_g": my_g,
                "def_g": t["defender_garrison"],
                "terrain": t["terrain"],
            }
            if is_kill_shot:
                compact_item["kill_shot"] = True
            if is_nemesis:
                compact_item["nemesis"] = True
            if is_war:
                compact_item["at_war"] = True
            scored.append((score, compact_item))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:cap]]

    compact: dict[str, Any] = {
        "policies": cands.get("policies", []),
        "diplomatic_targets": cands.get("diplomatic_targets", []),
        "land_targets": _select_targets(cands.get("land_targets") or [], max_land),
        "naval_targets": _select_targets(cands.get("naval_targets") or [], naval_cap),
    }
    if cands.get("can_enact_laws"):
        compact["can_enact_laws"] = cands.get("law_hints") or cands["can_enact_laws"]
    if cands.get("can_repeal_laws"):
        compact["can_repeal_laws"] = cands.get("repeal_hints") or cands["can_repeal_laws"]
    if cands.get("can_build"):
        compact["can_build"] = cands.get("build_hints") or cands["can_build"]
    if cands.get("captured_prisoners"):
        compact["captured_prisoners"] = cands["captured_prisoners"]
    if cands.get("poachable_heroes"):
        compact["poachable_heroes"] = cands["poachable_heroes"]
    if cands.get("pending_pacts"):
        compact["pending_pacts"] = cands["pending_pacts"]
    if cands.get("council_proposal"):
        compact["council_proposal"] = cands["council_proposal"]
    return compact


def iter_llm_quarter_events(
    sess: SimulationSession,
    scenario_id: str = "default",
    include_chronicler: bool = True,
    llm_fn: LLMCallable = chat_completion,
    store: dict[str, Any] | None = None,
    entities_dir: Path | None = None,
    runtime_dir: Path | None = None,
    lore_path: Path | None = None,
) -> Iterator[dict[str, Any]]:
    """
    Generator yielding real-time events as each nation monarch and chronicler completes.
    Used by both SSE streaming endpoint and synchronous run_llm_quarter().
    """
    active_store = store if store is not None else load_store()
    snap_before = sess.latest
    recent_public = [ev.text for s in sess.history[-4:] for ev in s.events]
    nation_name_map = {n.id: n.name for n in snap_before.nations}

    inbox: dict[str, list[str]] = getattr(sess, "_private_inbox", {})
    next_inbox: dict[str, list[str]] = {}

    orders_override: dict[str, NationOrder] = {}
    nation_metas: dict[str, dict[str, Any]] = {}
    failures: list[dict[str, str]] = []
    decision_cards: list[dict[str, Any]] = []
    new_pacts: list[SecretPact] = []
    sent_secrets_count = 0
    rule_rng = np.random.default_rng(sess.map.seed + (snap_before.turn + 1) * 31337)

    for n in snap_before.nations:
        if not n.is_alive:
            continue
        entity_route_id = f"nation:{scenario_id}:{n.id}"
        _, planned_meta = resolve_entity_config(active_store, entity_route_id)

        # Fast built-in Rule Engine branch (zero LLM call!)
        if planned_meta.get("is_rule"):
            cands = sess.build_candidates(snap_before, n.id)
            rule_order = sess.mock_decide(snap_before, n, cands, rule_rng)
            orders_override[n.id] = rule_order
            nation_metas[n.id] = planned_meta
            card = {
                "type": "nation_done",
                "nation_id": n.id,
                "nation_name": n.name,
                "short_name": n.short_name,
                "color": n.color,
                "profile": "【规则】",
                "model": "内置引擎",
                "inherited": False,
                "elapsed_s": 0.0,
                "policy": rule_order.policy,
                "policy_cn": POLICY_CN.get(rule_order.policy, rule_order.policy),
                "enact_law_cn": LAWS_CATALOG[rule_order.enact_law]["name"] if rule_order.enact_law in LAWS_CATALOG else None,
                "repeal_law_cn": LAWS_CATALOG[rule_order.repeal_law]["name"] if rule_order.repeal_law in LAWS_CATALOG else None,
                "build_cn": BUILDINGS_CATALOG[rule_order.build]["name"] if rule_order.build in BUILDINGS_CATALOG else None,
                "edict": rule_order.edict,
                "attacks": [
                    {
                        "from_name": sess.prov_static[a.from_province_id].name,
                        "target_name": sess.prov_static[a.target_province_id].name,
                        "troops": a.troops,
                        "is_naval": a.is_naval,
                    }
                    for a in rule_order.attacks
                ],
                "diplomacy": [
                    {
                        "action_cn": DIPLO_CN.get(d.action, d.action),
                        "target_name": nation_name_map.get(d.target_nation_id, d.target_nation_id),
                    }
                    for d in rule_order.diplomacy
                ],
                "secret_note": None,
                "memory": "",
            }
            decision_cards.append(card)
            yield card
            for d in card["diplomacy"]:
                yield {"type": "live_report", "text": f"[规则] {n.name}向{d['target_name']}{d['action_cn']}！", "major": True}
            for a in card["attacks"]:
                yield {"type": "live_report", "text": f"[规则] {n.name}从{a['from_name']}派 {a['troops']:,} 兵{'渡海' if a['is_naval'] else ''}进攻{a['target_name']}！", "major": True}
            continue

        yield {
            "type": "nation_start",
            "nation_id": n.id,
            "nation_name": n.name,
            "short_name": n.short_name,
            "color": n.color,
            "profile": planned_meta["profile"],
            "model": planned_meta["model"],
            "inherited": planned_meta["inherited"],
        }

        t_n = time.perf_counter()
        cands = sess.build_candidates(snap_before, n.id)
        brief = _build_nation_brief(sess, n.id, store=active_store, scenario_id=scenario_id)
        compact_cands = _compact_candidates_for_llm(sess, snap_before, n.id, cands)
        cands_json = json.dumps(compact_cands, ensure_ascii=False, separators=(",", ":"))
        priv_msgs = inbox.get(n.id, [])

        parsed_order: NationOrder | None = None
        secret_note: dict[str, str] | None = None
        last_err: str | None = None
        last_meta: dict[str, Any] = {}

        for attempt in range(2):
            messages, ctx_meta = assemble_monarch_messages(
                nation_id=n.id,
                save_id=sess.sim_id,
                brief_text=brief,
                candidates_json=cands_json,
                recent_public_logs=recent_public,
                private_messages=priv_msgs,
                retry_hint=last_err if attempt > 0 else None,
                entities_dir=entities_dir,
                runtime_dir=runtime_dir,
                lore_path=lore_path,
            )
            try:
                raw_out, call_meta = llm_fn(
                    messages,
                    entity_id=entity_route_id,
                    store=active_store,
                    frequency_penalty=0.0,
                )
                last_meta = {**call_meta, "memory_chars": ctx_meta["memory_chars"]}
            except LLMCallError as exc:
                last_err = str(exc)
                break
            except Exception as exc:
                last_err = f"[{entity_route_id}] 调用异常: {exc}"
                break

            order, sn, parse_err = parse_monarch_order_json(raw_out, n.id, cands)
            if order is not None:
                parsed_order = order
                secret_note = sn
                last_err = None
                break
            last_err = parse_err

        elapsed_s = round(time.perf_counter() - t_n, 1)

        if parsed_order is not None:
            orders_override[n.id] = parsed_order
            nation_metas[n.id] = last_meta
            pact_label: str | None = None
            if secret_note:
                pact_info = secret_note.get("pact")
                if isinstance(pact_info, dict):
                    p_kind = pact_info.get("kind")
                    p_target = pact_info.get("target")
                    pair_set = {n.id, secret_note["to"]}
                    duplicate_exists = any(
                        ep.status in ("active", "pending")
                        and {ep.proposer_id, ep.partner_id} == pair_set
                        and ep.kind == p_kind
                        and (p_kind != "joint_attack" or ep.target_id == p_target)
                        for ep in (*snap_before.pacts, *new_pacts)
                    )
                    pact_id = f"pact_{snap_before.turn + 1}_{n.id}_{secret_note['to']}"
                    if duplicate_exists:
                        next_inbox.setdefault(secret_note["to"], []).append(
                            f"来自{n.name}的密信：{secret_note['text']}"
                        )
                    elif p_kind == "joint_attack" and p_target:
                        tgt_name = nation_name_map.get(p_target, p_target)
                        pact_label = f"密约·共击{tgt_name}"
                        new_pacts.append(
                            SecretPact(
                                id=pact_id,
                                kind="joint_attack",
                                proposer_id=n.id,
                                partner_id=secret_note["to"],
                                target_id=p_target,
                                created_turn=snap_before.turn + 1,
                                due_turn=snap_before.turn + 3,
                                status="pending",
                                note=secret_note["text"],
                            )
                        )
                        next_inbox.setdefault(secret_note["to"], []).append(
                            f"来自{n.name}的密信（附【{pact_label}】）：{secret_note['text']}"
                        )
                        # 15% chance target nation's spies intercept the joint-attack plot
                        if float(rule_rng.random()) < 0.15:
                            to_name = nation_name_map.get(secret_note["to"], secret_note["to"])
                            next_inbox.setdefault(p_target, []).append(
                                f"【细作密报】我方密探截获{n.name}致{to_name}的密信，双方密谋两季内联手攻打我国！"
                            )
                    elif p_kind == "non_aggression":
                        pact_label = "密约·互不侵犯"
                        new_pacts.append(
                            SecretPact(
                                id=pact_id,
                                kind="non_aggression",
                                proposer_id=n.id,
                                partner_id=secret_note["to"],
                                created_turn=snap_before.turn + 1,
                                due_turn=snap_before.turn + 3,
                                status="pending",
                                note=secret_note["text"],
                            )
                        )
                        next_inbox.setdefault(secret_note["to"], []).append(
                            f"来自{n.name}的密信（附【{pact_label}】）：{secret_note['text']}"
                        )
                else:
                    next_inbox.setdefault(secret_note["to"], []).append(
                        f"来自{n.name}的密信：{secret_note['text']}"
                    )
                sent_secrets_count += 1

            card = {
                "type": "nation_done",
                "nation_id": n.id,
                "nation_name": n.name,
                "short_name": n.short_name,
                "color": n.color,
                "profile": last_meta.get("profile", planned_meta["profile"]),
                "model": last_meta.get("model", planned_meta["model"]),
                "inherited": last_meta.get("inherited", planned_meta["inherited"]),
                "elapsed_s": elapsed_s,
                "policy": parsed_order.policy,
                "policy_cn": POLICY_CN.get(parsed_order.policy, parsed_order.policy),
                "enact_law_cn": LAWS_CATALOG[parsed_order.enact_law]["name"] if parsed_order.enact_law in LAWS_CATALOG else None,
                "repeal_law_cn": LAWS_CATALOG[parsed_order.repeal_law]["name"] if parsed_order.repeal_law in LAWS_CATALOG else None,
                "build_cn": BUILDINGS_CATALOG[parsed_order.build]["name"] if parsed_order.build in BUILDINGS_CATALOG else None,
                "edict": parsed_order.edict,
                "attacks": [
                    {
                        "from_name": sess.prov_static[a.from_province_id].name,
                        "target_name": sess.prov_static[a.target_province_id].name,
                        "troops": a.troops,
                        "is_naval": a.is_naval,
                    }
                    for a in parsed_order.attacks
                ],
                "diplomacy": [
                    {
                        "action_cn": DIPLO_CN.get(d.action, d.action),
                        "target_name": nation_name_map.get(d.target_nation_id, d.target_nation_id),
                    }
                    for d in parsed_order.diplomacy
                ],
                "secret_note": (
                    {
                        "to_name": nation_name_map.get(secret_note["to"], secret_note["to"]),
                        "text": secret_note["text"],
                        "pact_label": pact_label,
                    }
                    if secret_note
                    else None
                ),
                "memory": parsed_order.memory,
            }
            decision_cards.append(card)
            yield card

            # Immediately stream readable live battle/diplomacy/law/build report lines into the left feed
            if card.get("enact_law_cn"):
                yield {"type": "live_report", "text": f"[实时] {n.name}颁布新法典「{card['enact_law_cn']}」！", "major": True}
            if card.get("build_cn"):
                yield {"type": "live_report", "text": f"[实时] {n.name}启动建设战略基建「{card['build_cn']}」！", "major": True}
            for d in card["diplomacy"]:
                yield {
                    "type": "live_report",
                    "text": f"[实时] {n.name}向{d['target_name']}{d['action_cn']}！",
                    "major": True,
                }
            for a in card["attacks"]:
                yield {
                    "type": "live_report",
                    "text": f"[实时] {n.name}从{a['from_name']}调动 {a['troops']:,} 兵{'渡海' if a['is_naval'] else ''}扑向{a['target_name']}！",
                    "major": True,
                }
            if not card["diplomacy"] and not card["attacks"]:
                yield {
                    "type": "live_report",
                    "text": f"[实时] {n.name}本季选择「{card['policy_cn']}」：{card['edict']}",
                    "major": False,
                }
        else:
            err_msg = last_err or "未知失败"
            failures.append({"nation_id": n.id, "nation_name": n.name, "error": err_msg})
            rule_order = sess.mock_decide(snap_before, n, cands, rule_rng)
            orders_override[n.id] = rule_order
            fb_policy_cn = POLICY_CN.get(rule_order.policy, rule_order.policy)
            fb_attacks = [
                {
                    "from_name": sess.prov_static[a.from_province_id].name,
                    "target_name": sess.prov_static[a.target_province_id].name,
                    "troops": a.troops,
                    "is_naval": a.is_naval,
                }
                for a in rule_order.attacks
            ]
            fb_diplomacy = [
                {
                    "action_cn": DIPLO_CN.get(d.action, d.action),
                    "target_name": nation_name_map.get(d.target_nation_id, d.target_nation_id),
                }
                for d in rule_order.diplomacy
            ]
            err_card = {
                "type": "nation_error",
                "nation_id": n.id,
                "nation_name": n.name,
                "short_name": n.short_name,
                "color": n.color,
                "profile": planned_meta["profile"],
                "model": planned_meta["model"],
                "elapsed_s": elapsed_s,
                "error": f"{err_msg}（已回退规则引擎代管：{fb_policy_cn}）",
                "fallback": "rule",
                "policy": rule_order.policy,
                "policy_cn": fb_policy_cn,
                "edict": rule_order.edict,
                "attacks": fb_attacks,
                "diplomacy": fb_diplomacy,
            }
            decision_cards.append(err_card)
            yield err_card
            yield {
                "type": "live_report",
                "text": f"[规则代管] {n.name}模型调用失败，已由规则引擎接管：{fb_policy_cn}。",
                "major": False,
            }
            for d in fb_diplomacy:
                yield {"type": "live_report", "text": f"[规则代管] {n.name}向{d['target_name']}{d['action_cn']}！", "major": True}
            for a in fb_attacks:
                yield {
                    "type": "live_report",
                    "text": f"[规则代管] {n.name}从{a['from_name']}派 {a['troops']:,} 兵{'渡海' if a['is_naval'] else ''}进攻{a['target_name']}！",
                    "major": True,
                }

    setattr(sess, "_private_inbox", next_inbox)

    new_snap = sess.step_one_quarter(orders_override=orders_override, new_pacts=new_pacts)
    sess.decision_logs[new_snap.turn] = decision_cards
    season_label = f"第{new_snap.year}年{SEASON_CN[new_snap.season]}"

    for n in new_snap.nations:
        if not n.is_alive:
            continue
        ord_used = orders_override.get(n.id)
        if ord_used:
            note = ord_used.memory or (f"行{POLICY_CN[ord_used.policy]}，{ord_used.edict}" if ord_used.edict else "")
            if note:
                append_turn_memory(n.id, sess.sim_id, new_snap.turn, season_label, note, runtime_dir=runtime_dir)

    for ev in new_snap.events:
        if ev.kind in ("betrayal", "succession", "pact", "hero", "council", "schism") and ev.major:
            for rel_nid in ev.nation_ids:
                append_turn_memory(rel_nid, sess.sim_id, new_snap.turn, season_label, ev.text, runtime_dir=runtime_dir)
        if ev.major:
            append_shared_memory(sess.sim_id, f"[{season_label}] {ev.text}", runtime_dir=runtime_dir)

    # Immediately notify frontend that battles & borders are settled (before chronicler starts writing!)
    yield {"type": "quarter_settled", "turn": new_snap.turn}

    chronicle_text = ""
    chronicle_meta: dict[str, Any] = {}
    if include_chronicler:
        _, c_planned = resolve_entity_config(active_store, "chronicler")
        yield {"type": "chronicler_start", "profile": c_planned["profile"], "model": c_planned["model"]}
        t_c = time.perf_counter()
        facts_lines = [ev.text for ev in new_snap.events]
        if not facts_lines:
            facts_lines = [f"{n.name}本季选择{POLICY_CN[n.last_policy]}，各方暂未爆发大规模交战。" for n in new_snap.nations if n.is_alive]
        c_msgs, c_ctx = assemble_chronicler_messages(
            year=new_snap.year,
            season_cn=SEASON_CN[new_snap.season],
            facts_text="\n".join(f"- {ln}" for ln in facts_lines),
            recent_public_logs=recent_public,
            lore_path=lore_path,
            entities_dir=entities_dir,
        )
        try:
            if llm_fn is chat_completion:
                chunks: list[str] = []
                c_call_meta: dict[str, Any] = dict(c_planned)
                for delta, meta_chunk in chat_completion_stream(c_msgs, entity_id="chronicler", store=active_store):
                    chunks.append(delta)
                    c_call_meta = meta_chunk
                    yield {"type": "chronicler_delta", "delta": delta}
                chronicle_text = "".join(chunks).strip()
            else:
                c_out, c_call_meta = llm_fn(c_msgs, entity_id="chronicler", store=active_store)
                chronicle_text = c_out.strip()
            if chronicle_text:
                sess.chronicles[new_snap.turn] = chronicle_text
            chronicle_meta = {**c_call_meta, "writer_voice": c_ctx["writer_voice"]}
            yield {
                "type": "chronicler_done",
                "chronicle": chronicle_text,
                "writer_voice": c_ctx["writer_voice"],
                "profile": c_call_meta.get("profile", c_planned["profile"]),
                "model": c_call_meta.get("model", c_planned["model"]),
                "elapsed_s": round(time.perf_counter() - t_c, 1),
            }
        except Exception as exc:
            failures.append({"nation_id": "chronicler", "nation_name": "史官", "error": str(exc)})

    report = {
        "turn": new_snap.turn,
        "year": new_snap.year,
        "season": new_snap.season,
        "nation_metas": nation_metas,
        "failures": failures,
        "decisions": decision_cards,
        "secret_notes_delivered": sent_secrets_count,
        "chronicle": chronicle_text,
        "chronicle_meta": chronicle_meta,
    }
    yield {"type": "quarter_complete", "llm_report": report}


def run_llm_quarter(
    sess: SimulationSession,
    scenario_id: str = "default",
    include_chronicler: bool = True,
    llm_fn: LLMCallable = chat_completion,
    store: dict[str, Any] | None = None,
    entities_dir: Path | None = None,
    runtime_dir: Path | None = None,
    lore_path: Path | None = None,
) -> dict[str, Any]:
    """Synchronous wrapper around iter_llm_quarter_events returning the final report."""
    final_report: dict[str, Any] = {}
    for ev in iter_llm_quarter_events(
        sess,
        scenario_id=scenario_id,
        include_chronicler=include_chronicler,
        llm_fn=llm_fn,
        store=store,
        entities_dir=entities_dir,
        runtime_dir=runtime_dir,
        lore_path=lore_path,
    ):
        if ev.get("type") == "quarter_complete":
            final_report = ev["llm_report"]
    return final_report
