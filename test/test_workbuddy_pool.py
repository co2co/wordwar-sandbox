from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient

from backend.app.llm import client as llm_client
from backend.app.llm import workbuddy_pool as wb
from backend.app.llm.config_store import (
    create_profile,
    load_store,
    resolve_entity_config,
    set_entity_binding,
    set_main_profile,
)
from backend.app.main import app


def _make_encrypted_wrapper(plaintext: str, secret_b64_str: str, *, suite: int = 1, key_id_override: str | None = None) -> dict[str, Any]:
    key = wb.derive_at_rest_key(json.dumps({"atRestSecretKey": secret_b64_str}))
    key_id = key_id_override or wb.derive_at_rest_key_id(key)
    nonce = b"0123456789ab"
    aad = wb.build_field_aad(key_id, suite)
    ct_and_tag = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), aad)
    ct, tag = ct_and_tag[:-16], ct_and_tag[-16:]
    env_obj = {
        "suite": suite,
        "keyId": key_id,
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "authTag": base64.b64encode(tag).decode("ascii"),
        "ciphertext": base64.b64encode(ct).decode("ascii"),
    }
    return {
        "$wbEncrypted": 1,
        "envelope": base64.b64encode(json.dumps(env_obj).encode("utf-8")).decode("ascii"),
    }


def _sample_catalog_models() -> list[wb.WorkBuddyModelInfo]:
    return [
        wb.WorkBuddyModelInfo(
            id="wb-free-mini",
            name="WB Free Mini",
            context_window=128000,
            max_tokens=8192,
            credit_multiplier=0.0,
            promo_badge="限时免费",
        ),
        wb.WorkBuddyModelInfo(
            id="wb-pro-main",
            name="WB Pro Main",
            context_window=200000,
            max_tokens=16384,
            credit_multiplier=0.5,
            promo_badge="夜间折扣",
        ),
    ]


# === 1. 只读与零密钥落盘 ===
def test_readonly_scan_and_zero_token_leakage(tmp_path: Path, monkeypatch):
    secret_token = "wb-real-secret-access-token-998877"
    secret_refresh = "wb-real-secret-refresh-token-665544"
    secret_phone = "13800138000"

    auth_file = tmp_path / "workbuddy-desktop.info"
    auth_doc = {
        "auth": {
            "accessToken": secret_token,
            "refreshToken": secret_refresh,
            "domain": "www.workbuddy.cn",
            "expiresAt": int(time.time() * 1000) + 3600_000,
        },
        "account": {
            "uid": "u123456789",
            "nickname": "小雨测试号",
            "phoneNumber": secret_phone,
        },
    }
    raw_bytes = json.dumps(auth_doc, ensure_ascii=False).encode("utf-8")
    auth_file.write_bytes(raw_bytes)
    mtime_before = auth_file.stat().st_mtime_ns

    cfg_path = tmp_path / "llm_config.json"
    monkeypatch.setenv("WORKBUDDY_AUTH_FILE", str(auth_file))
    monkeypatch.setenv("CANGLAN_LLM_CONFIG_PATH", str(cfg_path))

    wb.pool.invalidate_scan_cache()
    creds = wb.pool.discover_credentials("cn", force=True)
    assert len(creds) == 1
    assert creds[0].access_token == secret_token

    # 桌面端 auth 文件零修改
    assert auth_file.stat().st_mtime_ns == mtime_before
    assert auth_file.read_bytes() == raw_bytes

    # 模拟目录拉取并调用 /api/workbuddy/sync 与 /api/workbuddy/status
    monkeypatch.setattr(wb.pool, "fetch_models", lambda region="cn", timeout=20.0: _sample_catalog_models())
    client = TestClient(app)

    r_status = client.get("/api/workbuddy/status?force_scan=true")
    assert r_status.status_code == 200
    status_text = r_status.text
    assert secret_token not in status_text
    assert secret_refresh not in status_text
    assert secret_phone not in status_text
    assert r_status.json()["regions"]["cn"]["signed_in"] is True

    r_sync = client.post("/api/workbuddy/sync", json={"region": "cn", "set_main": True, "apply_free_to_light_entities": True})
    assert r_sync.status_code == 200
    sync_body = r_sync.json()
    assert sync_body["ok"] is True
    assert "workbuddy-cn" in sync_body["profiles_updated"]
    assert sync_body["config"]["main_profile"] == "workbuddy-cn"
    assert sync_body["config"]["entities"]["memory_summarizer"]["model"] == "wb-free-mini"

    # 落盘配置文件与公开 /api/config 绝无真实 Token
    disk_text = cfg_path.read_text(encoding="utf-8")
    assert secret_token not in disk_text
    assert secret_refresh not in disk_text
    assert secret_phone not in disk_text

    r_cfg = client.get("/api/config")
    assert r_cfg.status_code == 200
    assert secret_token not in r_cfg.text
    assert secret_refresh not in r_cfg.text


# === 2. AES-256-GCM 向量解密、错误 keyId / 篡改拒绝与失败缓存 ===
def test_aes256_gcm_decrypt_and_reject_tampered_or_wrong_keyid(monkeypatch):
    secret_str = base64.b64encode(b"my-desktop-at-rest-secret-material").decode("ascii")
    key = wb.derive_at_rest_key(json.dumps({"atRestSecretKey": secret_str}))

    # 正确解密
    wrapper = _make_encrypted_wrapper("tok-decrypted-ok", secret_str)
    assert wb.is_encrypted_wrapper(wrapper) is True
    assert wb.open_encrypted_field(wrapper, key) == "tok-decrypted-ok"

    # 错误 keyId 显式拒绝
    wrong_key = wb.derive_at_rest_key(json.dumps({"atRestSecretKey": "other-secret"}))
    with pytest.raises(ValueError, match="keyId mismatch"):
        wb.open_encrypted_field(wrapper, wrong_key)

    # 篡改密文显式拒绝
    env_dict = json.loads(base64.b64decode(wrapper["envelope"]).decode("utf-8"))
    ct_bytes = bytearray(base64.b64decode(env_dict["ciphertext"]))
    ct_bytes[0] ^= 0xFF
    env_dict["ciphertext"] = base64.b64encode(bytes(ct_bytes)).decode("ascii")
    tampered = {"$wbEncrypted": 1, "envelope": base64.b64encode(json.dumps(env_dict).encode("utf-8")).decode("ascii")}
    with pytest.raises(Exception):
        wb.open_encrypted_field(tampered, key)

    # 失败缓存命中：未安装 App 时第二次调用不再重复探测
    wb.clear_at_rest_key_cache()
    probe_calls = {"n": 0}

    def fake_find(_env=None):
        probe_calls["n"] += 1
        return None

    monkeypatch.setattr(wb, "find_workbuddy_app_executable", fake_find)
    assert wb.get_at_rest_key() is None
    assert wb.get_at_rest_key() is None
    assert probe_calls["n"] == 1
    wb.clear_at_rest_key_cache()


# === 3. 协议门禁守卫（UUID 三元组、system 首条、stream: true、max_tokens >= 2048 保底） ===
def test_protocol_guards_headers_system_head_stream_and_max_tokens_floor(tmp_path: Path, monkeypatch):
    cred = wb.WorkBuddyCredential(
        account_id="acc1",
        region="cn",
        access_token="tok-1",
        uid="u1",
        domain="www.workbuddy.cn",
    )
    h1 = wb.build_chat_headers(cred)
    h2 = wb.build_chat_headers(cred)
    for k in ("X-Conversation-ID", "X-Conversation-Request-ID", "X-Conversation-Message-ID"):
        assert h1[k] and h2[k]
        assert h1[k] != h2[k]
    assert len({h1["X-Conversation-ID"], h1["X-Conversation-Request-ID"], h1["X-Conversation-Message-ID"]}) == 3

    guarded = wb.ensure_system_head([{"role": "user", "content": "hi"}])
    assert guarded[0]["role"] == "system"
    assert guarded[1]["role"] == "user"

    # 验证通过 llm_client 调用 workbuddy://cn 时自动保底 max_tokens >= 2048 且强制 stream=True
    captured_payloads: list[dict[str, Any]] = []

    class FakeResp:
        status_code = 200
        headers = {"content-type": "text/event-stream"}
        text = 'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n'

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, headers=None, json=None):
            captured_payloads.append(dict(json or {}))
            return FakeResp()

    pool = wb.WorkBuddyPool()
    monkeypatch.setattr(pool, "discover_credentials", lambda region=None, force=False: [cred])
    monkeypatch.setattr(wb, "pool", pool)
    monkeypatch.setattr(httpx, "Client", FakeClient)

    cfg_path = tmp_path / "llm.json"
    create_profile("workbuddy-cn", {
        "base_url": "workbuddy://cn",
        "api_key": "workbuddy-local-session",
        "model": "wb-pro-main",
        "max_tokens": 256,
    }, set_main=True, config_path=cfg_path)
    store = load_store(cfg_path)

    text, meta = llm_client.chat_completion(
        [{"role": "user", "content": "ping"}],
        entity_id="chronicler",
        store=store,
    )
    assert text == "OK"
    assert captured_payloads[0]["stream"] is True
    assert captured_payloads[0]["max_tokens"] >= 2048
    assert captured_payloads[0]["messages"][0]["role"] == "system"


# === 4. 五级全序排序与按类自动换号边界 ===
def test_five_level_ranking_and_rotation_boundaries(monkeypatch):
    now_ms = int(time.time() * 1000)
    pool = wb.WorkBuddyPool()

    c_cooled = wb.WorkBuddyCredential(account_id="acc_cooled", region="cn", access_token="t0", expires_at_ms=now_ms + 9999_000)
    c_rich = wb.WorkBuddyCredential(account_id="acc_rich", region="cn", access_token="t1", expires_at_ms=now_ms + 5000_000)
    c_expiring = wb.WorkBuddyCredential(account_id="acc_expiring", region="cn", access_token="t2", expires_at_ms=now_ms + 2000_000)
    c_low = wb.WorkBuddyCredential(account_id="acc_low", region="cn", access_token="t3", expires_at_ms=now_ms + 8000_000)

    # 设置健康观测：acc_cooled 限流冷却；acc_expiring 有 2 天后到期积分；acc_rich 总积分更高
    pool._health["acc_cooled"] = wb.AccountHealth(status="rate_limited", cooldown_until_ms=now_ms + 600_000)
    pool._health["acc_rich"] = wb.AccountHealth(credits_total=5000.0, credits_fetched_at_ms=now_ms)
    pool._health["acc_expiring"] = wb.AccountHealth(
        credits_total=100.0,
        expiring_credits=50.0,
        expiring_at_ms=now_ms + 2 * 24 * 3600 * 1000,
        credits_fetched_at_ms=now_ms,
    )
    pool._health["acc_low"] = wb.AccountHealth(credits_total=200.0, credits_fetched_at_ms=now_ms)

    ranked = pool.rank_credentials([c_cooled, c_low, c_rich, c_expiring], now_ms=now_ms)
    assert [c.account_id for c in ranked] == ["acc_expiring", "acc_rich", "acc_low", "acc_cooled"]

    # 模拟 429 自动换号并解析重置时间戳
    c1 = wb.WorkBuddyCredential(account_id="a1", region="cn", access_token="tok1", nickname="号1")
    c2 = wb.WorkBuddyCredential(account_id="a2", region="cn", access_token="tok2", nickname="号2")
    pool2 = wb.WorkBuddyPool()
    monkeypatch.setattr(pool2, "discover_credentials", lambda region=None, force=False: [c1, c2])

    responses_429 = [
        (429, "text/plain", "频率受限，将在 2027-01-02 08:30:00 UTC+8 重置"),
        (200, "text/event-stream", 'data: {"choices":[{"delta":{"content":"switched-ok"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n'),
    ]
    call_idx = {"i": 0}

    class SeqClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, headers=None, json=None):
            status, ctype, text = responses_429[call_idx["i"]]
            call_idx["i"] += 1
            return type("R", (), {"status_code": status, "headers": {"content-type": ctype}, "text": text})()

    monkeypatch.setattr(httpx, "Client", SeqClient)
    res = pool2.chat_completion("cn", model="wb-pro", messages=[{"role": "user", "content": "hi"}])
    assert res["ok"] is True
    assert res["content"] == "switched-ok"
    assert res["tried"] == 2
    assert res["account_label"] == "号2"
    assert pool2._health["a1"].status == "rate_limited"
    assert pool2._health["a1"].cooldown_until_ms > now_ms

    # 模拟 400 / 11128 绝不换号直接止损且不记为账号故障
    pool3 = wb.WorkBuddyPool()
    monkeypatch.setattr(pool3, "discover_credentials", lambda region=None, force=False: [c1, c2])
    attempts_400 = {"n": 0}

    class BadReqClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, headers=None, json=None):
            attempts_400["n"] += 1
            return type("R", (), {
                "status_code": 400,
                "headers": {"content-type": "application/json"},
                "text": '{"code": 11128, "message": "unapproved channel"}',
            })()

    monkeypatch.setattr(httpx, "Client", BadReqClient)
    res400 = pool3.chat_completion("cn", model="wb-pro", messages=[{"role": "user", "content": "hi"}])
    assert res400["ok"] is False
    assert res400["retryable"] is False
    assert attempts_400["n"] == 1
    assert pool3.is_account_available("a1") is True


# === 5. 多实体单接入点模型覆写 + WorkBuddy 全不可用时 fallback_profiles 回退 ===
def test_multi_entity_model_override_and_fallback_to_local(tmp_path: Path, monkeypatch):
    cfg_path = tmp_path / "llm.json"
    create_profile("strata-local", {
        "base_url": "http://127.0.0.1:8080/v1",
        "api_key": "sk-no-key-required",
        "model": "qwen-local",
    }, config_path=cfg_path)
    create_profile("workbuddy-cn", {
        "base_url": "workbuddy://cn",
        "api_key": "workbuddy-local-session",
        "model": "wb-pro-main",
        "fallback_profiles": ["strata-local"],
    }, set_main=True, config_path=cfg_path)

    # 同一接入点下不同实体覆写不同模型
    set_entity_binding("memory_summarizer", {"same_llm": True, "model": "wb-free-mini", "temperature": 0.2}, config_path=cfg_path)
    set_entity_binding("chronicler", {"same_llm": True, "model": "wb-pro-main", "temperature": 0.8}, config_path=cfg_path)
    store = load_store(cfg_path)

    eff_sum, meta_sum = resolve_entity_config(store, "memory_summarizer")
    eff_chr, meta_chr = resolve_entity_config(store, "chronicler")
    assert eff_sum["base_url"] == "workbuddy://cn" and eff_sum["model"] == "wb-free-mini"
    assert eff_chr["base_url"] == "workbuddy://cn" and eff_chr["model"] == "wb-pro-main"
    assert meta_sum["inherited"] is True and meta_sum["model_override"] == "wb-free-mini"

    # 模拟 WorkBuddy 无可用凭据 -> 自动回退到 strata-local 并带 fallback_from 归因
    empty_pool = wb.WorkBuddyPool()
    monkeypatch.setattr(empty_pool, "discover_credentials", lambda region=None, force=False: [])
    monkeypatch.setattr(wb, "pool", empty_pool)

    class LocalFallbackClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, headers=None, json=None):
            assert url == "http://127.0.0.1:8080/v1/chat/completions"
            # 回退到 strata-local 时应使用本地模型名而非 WorkBuddy 模型名
            assert json["model"] == "qwen-local"
            return type("R", (), {
                "status_code": 200,
                "text": "",
                "json": lambda self: {"choices": [{"message": {"content": "local-fallback-ok"}}]},
            })()

    monkeypatch.setattr(httpx, "Client", LocalFallbackClient)
    text, meta = llm_client.chat_completion(
        [{"role": "user", "content": "hello"}],
        entity_id="memory_summarizer",
        store=store,
    )
    assert text == "local-fallback-ok"
    assert meta["profile"] == "strata-local"
    assert meta["model"] == "qwen-local"
    assert meta["fallback_from"] == "workbuddy-cn"
