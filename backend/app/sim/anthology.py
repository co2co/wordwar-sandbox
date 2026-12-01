from __future__ import annotations

from typing import TYPE_CHECKING

from .catalog import SEASON_CN

if TYPE_CHECKING:
    from .engine import SimulationSession


def export_chronicle_markdown(sess: SimulationSession) -> str:
    """Export complete battle & chronicle history as a clean Markdown document."""
    lines = [
        f"# 沧澜域编年史（种子 {sess.map.seed} · 局号 {sess.sim_id}）",
        "",
        f"- **海域**：{sess.map.sea_name}",
        f"- **推演跨度**：第 1 年春季 — 第 {sess.latest.year} 年{SEASON_CN[sess.latest.season]}（共 {sess.latest.turn} 季）",
        "",
        "## 当前诸侯格局",
        "",
        "| 国家 | 状态 | 领土（郡） | 总兵力 | 国库 | 粮仓 | 控制力 | 动荡度 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for n in sorted(sess.latest.nations, key=lambda x: (-int(x.is_alive), -x.province_count, -x.manpower)):
        st = "存续" if n.is_alive else "已亡国"
        lines.append(
            f"| {n.name} | {st} | {n.province_count} | {n.manpower:,} | {n.treasury} | {n.food} | {n.control}% | {n.unrest}% |"
        )

    lines.extend(["", "## 历季大事与编年史", ""])
    for snap in sess.history:
        header = f"### 第 {snap.year} 年 · {SEASON_CN[snap.season]}（T{snap.turn}）"
        chron = sess.chronicles.get(snap.turn, "").strip()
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


def build_anthology(sess: SimulationSession) -> dict:
    """Build structured 《沧澜通鉴》 (Chronicle Anthology) for in-app viewing and Markdown export."""
    latest = sess.latest
    nation_name_map: dict[str, str] = {}
    nation_color_map: dict[str, str] = {}
    for snap in sess.history:
        for n in snap.nations:
            nation_name_map[n.id] = n.name
            nation_color_map[n.id] = n.color

    peak_provs: dict[str, tuple[int, int]] = {}
    elim_info: dict[str, tuple[int, int]] = {}
    battle_stats: dict[str, list[int]] = {}
    all_battles: list[dict] = []
    total_casualties = 0

    for snap in sess.history:
        for n in snap.nations:
            cur_peak = peak_provs.get(n.id, (-1, 1))
            if n.province_count > cur_peak[0]:
                peak_provs[n.id] = (n.province_count, snap.year)
            if not n.is_alive and n.id not in elim_info:
                elim_info[n.id] = (snap.turn, snap.year)

        for b in snap.battles:
            total_casualties += b.attacker_loss + b.defender_loss
            st_a = battle_stats.setdefault(b.attacker_id, [0, 0])
            st_a[0] += 1
            if b.captured:
                st_a[1] += 1
            if b.defender_id:
                st_d = battle_stats.setdefault(b.defender_id, [0, 0])
                st_d[0] += 1
                if not b.captured:
                    st_d[1] += 1
            all_battles.append({
                "turn": snap.turn,
                "year": snap.year,
                "season": snap.season,
                "season_cn": SEASON_CN[snap.season],
                "attacker_id": b.attacker_id,
                "attacker_name": nation_name_map.get(b.attacker_id, b.attacker_id),
                "defender_id": b.defender_id,
                "defender_name": nation_name_map.get(b.defender_id, "无主守军") if b.defender_id else "无主守军",
                "target_province_id": b.target_province_id,
                "target_name": b.target_name,
                "attacker_troops": b.attacker_troops,
                "defender_troops": b.defender_troops,
                "attacker_loss": b.attacker_loss,
                "defender_loss": b.defender_loss,
                "total_troops": b.attacker_troops + b.defender_troops,
                "captured": b.captured,
                "is_naval": b.is_naval,
                "focus_pos": list(b.to_pos),
            })

    major_battles = sorted(
        all_battles,
        key=lambda x: (x["total_troops"] + (1200 if x["captured"] else 0)),
        reverse=True,
    )[:8]

    dynasties: list[dict] = []
    nemesis_pairs: list[dict] = []
    for n in sorted(latest.nations, key=lambda x: (-int(x.is_alive), -x.province_count, -x.manpower)):
        pk_cnt, pk_yr = peak_provs.get(n.id, (n.province_count, latest.year))
        el = elim_info.get(n.id)
        fought, won = battle_stats.get(n.id, [0, 0])
        top_nem = None
        if n.grudges:
            nem_id, nem_val = max(n.grudges.items(), key=lambda kv: kv[1])
            if nem_val >= 15:
                top_nem = {
                    "target_id": nem_id,
                    "target_name": nation_name_map.get(nem_id, nem_id),
                    "value": nem_val,
                    "reasons": n.grudge_reasons.get(nem_id, []),
                }
                nemesis_pairs.append({
                    "nation_id": n.id,
                    "nation_name": n.name,
                    "target_id": nem_id,
                    "target_name": nation_name_map.get(nem_id, nem_id),
                    "value": nem_val,
                    "reasons": n.grudge_reasons.get(nem_id, []),
                })
        dynasties.append({
            "id": n.id,
            "name": n.name,
            "short_name": n.short_name,
            "color": n.color,
            "archetype": n.archetype,
            "is_alive": n.is_alive,
            "current_provinces": n.province_count,
            "peak_provinces": pk_cnt,
            "peak_year": pk_yr,
            "manpower": n.manpower,
            "eliminated_turn": el[0] if el else None,
            "eliminated_year": el[1] if el else None,
            "monarch_name": n.monarch.name if n.monarch else None,
            "monarch_generation": n.monarch.generation if n.monarch else 1,
            "reputation": n.reputation,
            "battles_fought": fought,
            "battles_won": won,
            "top_nemesis": top_nem,
            "focus_pos": list(n.label_pos),
        })

    nemesis_pairs.sort(key=lambda x: x["value"], reverse=True)

    hero_deeds: dict[str, list[str]] = {}
    for snap in sess.history:
        for ev in snap.events:
            if ev.kind == "hero":
                for h in latest.heroes:
                    if h.name in ev.text:
                        hero_deeds.setdefault(h.id, []).append(f"第{snap.year}年{SEASON_CN[snap.season]}：{ev.text}")

    status_cn_map = {"active": "在世效力", "captured": "身陷囹圄", "dead": "殉国/伏诛", "retired": "挂印隐退"}
    hero_biographies: list[dict] = []
    for h in sorted(latest.heroes, key=lambda x: (-x.wins, -(x.valor + x.wit))):
        hero_biographies.append({
            "id": h.id,
            "name": h.name,
            "title": h.title,
            "role": h.role,
            "role_cn": "大将" if h.role == "general" else "谋士",
            "nation_id": h.nation_id,
            "nation_name": nation_name_map.get(h.nation_id, h.nation_id),
            "nation_color": nation_color_map.get(h.nation_id, "#8a6d3b"),
            "valor": h.valor,
            "wit": h.wit,
            "loyalty": h.loyalty,
            "wins": h.wins,
            "status": h.status,
            "status_cn": status_cn_map.get(h.status, h.status),
            "deeds": hero_deeds.get(h.id, [])[:6],
        })

    highlight_meta = {
        "elimination": ("王朝覆灭", "event_elimination", 8),
        "schism": ("藩镇割据", "event_schism", 7),
        "betrayal": ("密约背刺", "event_betrayal", 6),
        "council": ("沧澜会盟", "event_council", 5),
        "hero": ("名将风云", "event_hero", 4),
        "succession": ("国丧易主", "event_succession", 3),
        "capture": ("名城易主", "event_capture_capital", 2),
        "narrative": ("天道大势", "event_narrative", 1),
    }
    high_drama: list[dict] = []
    for snap in sess.history:
        nation_pos = {n.id: list(n.label_pos) for n in snap.nations}
        for ev in snap.events:
            if not ev.major and ev.kind not in ("elimination", "schism", "betrayal", "council"):
                continue
            if ev.kind == "capture" and ("夺取" not in ev.text and "合击" not in ev.text):
                continue
            meta = highlight_meta.get(ev.kind)
            if not meta:
                continue
            seal, scene, prio = meta
            focus_pos = None
            for b in snap.battles:
                if b.target_name in ev.text:
                    focus_pos = list(b.to_pos)
                    break
            if focus_pos is None and ev.nation_ids:
                for nid in ev.nation_ids:
                    if nid in nation_pos:
                        focus_pos = nation_pos[nid]
                        break
            high_drama.append({
                "turn": snap.turn,
                "year": snap.year,
                "season": snap.season,
                "season_cn": SEASON_CN[snap.season],
                "kind": ev.kind,
                "seal": seal,
                "scene": scene,
                "priority": prio,
                "text": ev.text,
                "nation_ids": list(ev.nation_ids),
                "focus_pos": focus_pos,
            })

    alive_nations = [n for n in latest.nations if n.is_alive]
    leader = max(alive_nations, key=lambda n: (n.province_count, n.manpower)) if alive_nations else None
    overview = {
        "sim_id": sess.sim_id,
        "seed": sess.map.seed,
        "sea_name": sess.map.sea_name,
        "era": latest.era,
        "turns": latest.turn,
        "years": latest.year,
        "season_cn": SEASON_CN[latest.season],
        "alive_count": len(alive_nations),
        "eliminated_count": len(latest.nations) - len(alive_nations),
        "total_battles": len(all_battles),
        "total_casualties": total_casualties,
        "leader_name": leader.name if leader else None,
        "leader_provinces": leader.province_count if leader else 0,
    }

    md_lines = [
        f"# 《沧澜通鉴》· 局号 {sess.sim_id}（种子 {sess.map.seed}）",
        "",
        f"- **纪年跨度**：第 1 年春 — 第 {latest.year} 年{SEASON_CN[latest.season]}（共 {latest.turn} 季）",
        f"- **当前时代**：{latest.era} | **存续诸侯**：{len(alive_nations)} 国 | **已亡国**：{len(latest.nations) - len(alive_nations)} 国",
        f"- **累计征战**：{len(all_battles)} 场战役，总计阵亡 {total_casualties:,} 兵",
        "",
        "## 一、诸侯兴衰录",
        "",
        "| 王朝 | 状态 | 现领/鼎盛郡数 | 战绩(胜/总) | 当代君主 | 头号宿敌 |",
        "|---|---|---|---|---|---|",
    ]
    for d in dynasties:
        st = "存续" if d["is_alive"] else f"第{d['eliminated_year']}年亡国"
        nem = f"{d['top_nemesis']['target_name']}(仇{d['top_nemesis']['value']})" if d["top_nemesis"] else "—"
        md_lines.append(
            f"| {d['name']} | {st} | {d['current_provinces']} / {d['peak_provinces']}(第{d['peak_year']}年) | "
            f"{d['battles_won']}/{d['battles_fought']} | 第{d['monarch_generation']}代 {d['monarch_name'] or '—'} | {nem} |"
        )

    if nemesis_pairs:
        md_lines.extend(["", "## 二、天下血海深仇榜", ""])
        for np_item in nemesis_pairs[:6]:
            rs = "；".join(np_item["reasons"]) if np_item["reasons"] else "世仇积怨"
            md_lines.append(f"- **{np_item['nation_name']} 恨 {np_item['target_name']}**（仇恨 {np_item['value']}）：{rs}")

    if major_battles:
        md_lines.extend(["", "## 三、十大名战役", ""])
        for idx, b in enumerate(major_battles, 1):
            res = "攻克" if b["captured"] else "守军击退"
            md_lines.append(
                f"{idx}. **第{b['year']}年{b['season_cn']} · {b['target_name']}之战**："
                f"{b['attacker_name']}({b['attacker_troops']:,}兵) vs {b['defender_name']}({b['defender_troops']:,}兵) → **{res}**"
                f"（双方折损 {b['attacker_loss'] + b['defender_loss']:,}）"
            )

    if hero_biographies:
        md_lines.extend(["", "## 四、名将谋士列传", ""])
        for hb in hero_biographies[:12]:
            deed_str = "；".join(hb["deeds"]) if hb["deeds"] else "镇守一方，未有惊变记录"
            md_lines.append(
                f"- **{hb['nation_name']} · {hb['title']}{hb['name']}**（{hb['role_cn']} | 武{hb['valor']} 谋{hb['wit']} | {hb['wins']}胜 | {hb['status_cn']}）：{deed_str}"
            )

    if high_drama:
        md_lines.extend(["", "## 五、史册高光大事记", ""])
        for hd in high_drama[-24:]:
            md_lines.append(f"- **[第{hd['year']}年{hd['season_cn']} · {hd['seal']}]** {hd['text']}")

    return {
        "overview": overview,
        "dynasties": dynasties,
        "nemesis_pairs": nemesis_pairs[:8],
        "major_battles": major_battles,
        "hero_biographies": hero_biographies,
        "high_drama": high_drama[-40:],
        "filename": f"canglan_anthology_{sess.map.seed}_{sess.sim_id}.md",
        "markdown": "\n".join(md_lines).strip() + "\n",
    }
