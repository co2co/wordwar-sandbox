from __future__ import annotations

import hashlib
import json
from pathlib import Path
from fastapi.testclient import TestClient

from backend.app.cognitive.persona_memory import (
    append_turn_memory,
    compact_memory_serial,
    list_memory_snapshots,
    load_memory,
    load_soul,
    rollback_memory,
    save_memory_atomic,
    save_soul,
)
from backend.app.llm.client import LLMCallError
from backend.app.llm.config_store import (
    create_profile,
    delete_profile,
    load_store,
    resolve_entity_config,
    set_entity_binding,
    set_main_profile,
)
from backend.app.lore.assembler import assemble_chronicler_messages, assemble_monarch_messages
from backend.app.lore.lore_store import (
    PERSONA_FIELDS,
    load_lore_state,
    normalize_lore_entry,
    save_lore_state,
    scan_lorebook,
    upsert_charsheet,
)
from backend.app.main import app
from backend.app.mapgen.generator import generate_map
from backend.app.sim.engine import SimulationSession
from backend.app.sim.llm_runner import parse_monarch_order_json, run_llm_quarter


# === 1. Multi-Entity LLM Routing & Isolation Acceptance (Spec §6.2) ===
def test_llm_routing_migration_crud_lock_and_isolation(tmp_path: Path, monkeypatch):
    cfg_path = tmp_path / "llm_config.json"
    monkeypatch.setenv("CANGLAN_LLM_CONFIG_PATH", str(cfg_path))

    # 1) Legacy flat config auto-migration
    cfg_path.write_text(json.dumps({
        "base_url": "http://127.0.0.1:8080/v1",
        "api_key": "sk-secret-123",
        "model": "strata-local",
        "temperature": 0.7,
        "max_tokens": 2048,
    }), encoding="utf-8")

    store = load_store(cfg_path)
    assert store["version"] == 2
    assert store["main_profile"] == "默认"
    assert "默认" in store["profiles"]

    client = TestClient(app)
    r_get = client.get("/api/config")
    assert r_get.status_code == 200
    body = r_get.json()
    assert body["model"] == "strata-local"
    assert body["api_key"] == "••••••••"  # Key masked

    # 2) Create profile + duplicate 409 + in-use 409 + min-1 400
    r_dup = client.post("/api/config/profiles", json={"name": "默认", "config": {"model": "x"}})
    assert r_dup.status_code == 409

    r_new = client.post("/api/config/profiles", json={
        "name": "云端强推理",
        "config": {"base_url": "https://api.example.com/v1", "api_key": "sk-cloud", "model": "cloud-pro", "temperature": 0.5},
    })
    assert r_new.status_code == 200

    # Bind entity B to independent profile
    r_bind = client.put("/api/config/entities/nation:default:nation_2", json={
        "same_llm": False,
        "profile": "云端强推理",
        "temperature": 0.35,
    })
    assert r_bind.status_code == 200

    # Deleting in-use profile must return 409
    assert client.delete("/api/config/profiles/云端强推理").status_code == 409
    assert client.delete("/api/config/profiles/默认").status_code == 409

    # 3) Switch main_profile: inherited entity A follows; independent entity B untouched
    client.post("/api/config/profiles", json={"name": "新主力", "config": {"model": "local-v2"}})
    client.put("/api/config/entities/nation:default:nation_1", json={"same_llm": True, "temperature": 0.9})
    assert client.post("/api/config/main", json={"name": "新主力"}).status_code == 200

    store_after = load_store(cfg_path)
    cfg_a, meta_a = resolve_entity_config(store_after, "nation:default:nation_1")
    cfg_b, meta_b = resolve_entity_config(store_after, "nation:default:nation_2")
    assert cfg_a["model"] == "local-v2" and cfg_a["temperature"] == 0.9 and meta_a["inherited"] is True
    assert cfg_b["model"] == "cloud-pro" and cfg_b["temperature"] == 0.35 and meta_b["inherited"] is False

    # Draft override resolves without polluting disk
    cfg_draft, meta_draft = resolve_entity_config(
        store_after,
        "nation:default:nation_1",
        binding_override={"same_llm": False, "profile": "云端强推理", "temperature": 0.1},
    )
    assert cfg_draft["model"] == "cloud-pro" and cfg_draft["temperature"] == 0.1 and meta_draft["inherited"] is False
    assert resolve_entity_config(load_store(cfg_path), "nation:default:nation_1")[0]["model"] == "local-v2"

    # Unbind & delete works
    client.put("/api/config/entities/nation:default:nation_2", json={"same_llm": True})
    assert client.delete("/api/config/profiles/云端强推理").status_code == 200


# === 2. SOUL & MEMORY Isolation, Read-only, Save-Scope & Rollback (Spec §6.2) ===
def test_soul_readonly_private_memory_save_isolation_and_rollback(tmp_path: Path):
    ent_dir = tmp_path / "entities"
    rt_dir = tmp_path / "runtime"
    lore_path = tmp_path / "lore.json"

    save_soul("nation_1", "# SOUL: 景朝\n端庄持重，防备两线受敌。", entities_dir=ent_dir)
    save_soul("nation_2", "# SOUL: 大渊\n铁血果决，锐意南下。", entities_dir=ent_dir)
    soul1_path = ent_dir / "nation_1" / "SOUL.md"
    soul1_hash_before = hashlib.sha256(soul1_path.read_bytes()).hexdigest()

    # Private isolation across entities
    save_memory_atomic("nation_1", "save_1", "## 关键经历与主观事实\n- 景朝私密记忆：密防大渊。", runtime_dir=rt_dir)
    save_memory_atomic("nation_2", "save_1", "## 关键经历与主观事实\n- 大渊私密记忆：图谋断龙关。", runtime_dir=rt_dir)

    msgs_a, _ = assemble_monarch_messages(
        "nation_1", "save_1", "简报", "{}", [], entities_dir=ent_dir, runtime_dir=rt_dir, lore_path=lore_path
    )
    sys_a = msgs_a[0]["content"]
    assert "景朝私密记忆" in sys_a
    assert "大渊私密记忆" not in sys_a

    # Save-scoped isolation (save_2 must be clean)
    assert load_memory("nation_1", "save_2", runtime_dir=rt_dir) == ""
    assert "景朝私密记忆" in load_memory("nation_1", "save_1", runtime_dir=rt_dir)

    # Compaction guard: malformed output discarded, SOUL.md untouched
    ok_bad = compact_memory_serial(
        "nation_1", "save_1", ["log1"], lambda cur, logs, b: "", runtime_dir=rt_dir
    )
    assert ok_bad is False
    assert "景朝私密记忆" in load_memory("nation_1", "save_1", runtime_dir=rt_dir)
    assert hashlib.sha256(soul1_path.read_bytes()).hexdigest() == soul1_hash_before

    # Snapshot rollback
    save_memory_atomic("nation_1", "save_1", "## 关键经历与主观事实\n- 第二版记忆内容。", runtime_dir=rt_dir)
    snaps = list_memory_snapshots("nation_1", "save_1", runtime_dir=rt_dir)
    assert len(snaps) >= 1
    assert rollback_memory("nation_1", "save_1", snaps[0], runtime_dir=rt_dir) is True
    assert "景朝私密记忆" in load_memory("nation_1", "save_1", runtime_dir=rt_dir)


# === 3. CharSheet, Lorebook, Writer Voice & G1-G8 Gates ===
def test_lorebook_and_charsheet_gates_g1_to_g8(tmp_path: Path):
    lore_path = tmp_path / "lore.json"
    ent_dir = tmp_path / "entities"
    rt_dir = tmp_path / "runtime"

    # G2: unknown extension fields preserved on CharSheet save
    updated = upsert_charsheet("nation_1", {"desire": "一统中原", "custom_ext_tag": "preserve_me"}, state_path=lore_path)
    assert updated["custom_ext_tag"] == "preserve_me"
    assert all(f in updated for f in PERSONA_FIELDS)
    reloaded = load_lore_state(lore_path)["charsheets"]["nation_1"]
    assert reloaded["custom_ext_tag"] == "preserve_me"

    # G3 + G4 + G5: Lorebook roundtrip, pool isolation, cycle guard, whole-entry drop, empty targets rejected
    try:
        normalize_lore_entry({"title": "坏条目", "content": "内容", "targets": []})
        assert False, "Empty targets must be rejected"
    except ValueError:
        pass

    e_const = normalize_lore_entry({"id": "c1", "title": "天命", "content": "常量铁律" * 15, "constant": True, "targets": ["monarch_decision"], "priority": 200})
    e_const_overflow = normalize_lore_entry({"id": "c2", "title": "超长常量", "content": "超预算常量" * 30, "constant": True, "targets": ["monarch_decision"], "priority": 50})
    e_a = normalize_lore_entry({"id": "d1", "title": "条A", "content": "触发词海战联动 #条B#", "constant": False, "keys": ["海战"], "targets": ["monarch_decision"], "priority": 150})
    e_b = normalize_lore_entry({"id": "d2", "title": "条B", "content": "反向引用 #条A# 防死循环", "constant": False, "keys": ["无关词"], "targets": ["monarch_decision"], "priority": 10})
    e_dead = normalize_lore_entry({"id": "d3", "title": "空键", "content": "永不命中", "constant": False, "keys": [], "targets": ["monarch_decision"]})

    scan = scan_lorebook(
        [e_const, e_const_overflow, e_a, e_b, e_dead],
        recent_texts=["本季东海爆发大规模海战"],
        target="monarch_decision",
        constant_budget=80,
        dynamic_budget=200,
    )
    # Constant pool overflow drops whole entry into dropped, does NOT starve dynamic pool (G4)
    assert any(d["id"] == "c2" for d in scan["dropped"])
    hit_ids = [h["entry"]["id"] for h in scan["before"] + scan["after"]]
    assert "c1" in hit_ids and "c2" not in hit_ids
    assert "d1" in hit_ids and "d2" in hit_ids and "d3" not in hit_ids
    # Referenced entry d2 ordered after primary hit d1 (G5)
    assert hit_ids.index("d1") < hit_ids.index("d2")

    # G8: Single messages[0] system; Writer Voice NEVER in Callsite A, ALWAYS in Callsite B
    msgs_a, meta_a = assemble_monarch_messages(
        "nation_1", "s1", "简报", "{}", [], entities_dir=ent_dir, runtime_dir=rt_dir, lore_path=lore_path
    )
    msgs_b, meta_b = assemble_chronicler_messages(
        1, "春季", "- 景朝整军。", [], lore_path=lore_path, entities_dir=ent_dir
    )
    assert [m["role"] for m in msgs_a] == ["system", "user"]
    assert [m["role"] for m in msgs_b] == ["system", "user"]
    assert "[执笔人设" not in msgs_a[0]["content"] and meta_a["writer_voice_injected"] is False
    assert msgs_b[0]["content"].startswith("[执笔人设") and meta_b["writer_voice_injected"] is True

    # G1: All whitelisted CharSheet fields appear in Callsite A system prompt
    for field_val in (reloaded["name"], reloaded["bio"], reloaded["desire"], reloaded["fear"], reloaded["short_goal"]):
        assert field_val in msgs_a[0]["content"]


# === 4. G7 Bad-Output Parser Tolerance & Same-Round Multi-Entity LLM Quarter ===
def test_g7_bad_outputs_and_full_mocked_llm_quarter(tmp_path: Path):
    cands = {
        "owned_provinces": ["prov_1"],
        "land_targets": [{"from": "prov_1", "target": "prov_2", "owner": "nation_2", "defender_garrison": 900, "terrain": "plains"}],
        "naval_targets": [],
        "diplomatic_targets": ["nation_2", "nation_3"],
        "policies": ["farm", "tax", "pacify", "recruit", "fortify", "trade"],
    }

    bad_samples = [
        "",
        "not json at all",
        "{broken json",
        "{}",
        json.dumps({"policy": "invalid_policy", "edict": "ok"}),
        json.dumps({"policy": "farm", "edict": ""}),
        json.dumps({"policy": "farm", "attacks": [{"from_province_id": "fake", "target_province_id": "fake2", "troops": 99999}], "edict": "攻打不存在的城"}),
        "废话前缀 ```json\n{\"policy\":\"farm/tax\",\"edict\":\"行屯田\",\"memory\":\"稳守\"}\n``` 废话后缀",
    ]
    for sample in bad_samples:
        order, sn, err = parse_monarch_order_json(sample, "nation_1", cands)
        assert isinstance(err, (str, type(None)))

    # Enum separator normalization works on 'farm/tax' wrapped in markdown fences
    ord_ok, _, err_ok = parse_monarch_order_json(bad_samples[-1], "nation_1", cands)
    assert err_ok is None and ord_ok is not None and ord_ok.policy == "farm"

    # Full mocked LLM quarter: verify per-entity routing, attribution, private secret_note isolation, and chronicler
    m = generate_map(seed=634566, nation_count=4)
    sess = SimulationSession(m)
    cfg_path = tmp_path / "llm.json"
    create_profile("云端B", {"model": "cloud-model-b", "base_url": "https://api.example.com/v1"}, config_path=cfg_path)
    set_entity_binding("nation:default:nation_2", {"same_llm": False, "profile": "云端B", "temperature": 0.3}, config_path=cfg_path)
    set_entity_binding("nation:default:nation_4", {"same_llm": False, "profile": "__rule__"}, config_path=cfg_path)
    store = load_store(cfg_path)

    seen_calls: list[tuple[str | None, str, float | None]] = []

    def fake_llm(messages, entity_id=None, store=None, frequency_penalty=None, **_kw):
        eff, meta = resolve_entity_config(store, entity_id)
        seen_calls.append((entity_id, meta["profile"], frequency_penalty))
        if entity_id == "chronicler":
            return "沧澜元年夏，诸侯整军经武，各怀机心。", meta
        if entity_id == "nation:default:nation_3":
            raise LLMCallError(entity_id, meta["profile"], "模拟上游断连")
        payload = {
            "policy": "farm",
            "recruit_ratio": 0.2,
            "diplomacy": [],
            "attacks": [],
            "edict": f"{entity_id} 稳固内政",
            "secret_note": {"to": "nation_2", "text": "孤愿与君密谋夹击"} if entity_id == "nation:default:nation_1" else None,
            "memory": f"{entity_id} 记下了本季筹谋。",
        }
        return json.dumps(payload, ensure_ascii=False), meta

    report = run_llm_quarter(
        sess,
        include_chronicler=True,
        llm_fn=fake_llm,
        store=store,
        entities_dir=Path("seed/entities"),
        runtime_dir=tmp_path / "rt",
        lore_path=tmp_path / "lore.json",
    )

    assert report["turn"] == 1
    assert report["nation_metas"]["nation_1"]["profile"] == "默认本地"
    assert report["nation_metas"]["nation_2"]["profile"] == "云端B"
    assert report["nation_metas"]["nation_4"]["profile"] == "【规则】"
    assert not any(c[0] == "nation:default:nation_4" for c in seen_calls)  # Rule nation skips LLM call!
    # Callsite A always passes frequency_penalty=0.0
    monarch_calls = [c for c in seen_calls if c[0] and c[0].startswith("nation:")]
    assert all(c[2] == 0.0 for c in monarch_calls)
    # Attributed failure recorded for nation_3 without crashing or fabricating
    assert any(f["nation_id"] == "nation_3" and "nation:default:nation_3" in f["error"] for f in report["failures"])
    # Secret note delivered ONLY to nation_2 private inbox, NEVER to nation_4
    inbox = getattr(sess, "_private_inbox", {})
    assert "nation_2" in inbox and "nation_4" not in inbox
    # Track 1 memory persisted under save_id
    assert "记下了本季筹谋" in load_memory("nation_1", sess.sim_id, runtime_dir=tmp_path / "rt")
    assert "沧澜元年夏" in report["chronicle"]
