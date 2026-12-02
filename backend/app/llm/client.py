from __future__ import annotations

import copy
import json
import threading
from typing import Any, Iterator
from urllib.parse import urlparse

import httpx

from . import workbuddy_pool
from .config_store import load_store, resolve_entity_config

_LOCAL_ENDPOINT_LOCKS: dict[str, threading.Lock] = {}
_LOCK_GUARD = threading.Lock()
_WORKBUDDY_MIN_MAX_TOKENS = 2048


def is_local_base_url(base_url: str) -> bool:
    host = (urlparse(base_url).hostname or "").lower()
    return host in ("localhost", "::1") or host.startswith("127.") or host.startswith("0.")


def _get_endpoint_lock(base_url: str) -> threading.Lock:
    key = base_url.strip().rstrip("/").lower()
    with _LOCK_GUARD:
        lock = _LOCAL_ENDPOINT_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCAL_ENDPOINT_LOCKS[key] = lock
        return lock


class LLMCallError(RuntimeError):
    """Error carrying entity & profile attribution (never logs api_key)."""

    def __init__(self, entity_id: str | None, profile: str, message: str):
        self.entity_id = entity_id or "global"
        self.profile = profile
        super().__init__(f"[{self.entity_id} / {self.profile}] {message}")


def _build_payload(
    effective: dict[str, Any],
    messages: list[dict[str, str]],
    frequency_penalty: float | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": effective["model"],
        "messages": messages,
        "temperature": effective["temperature"],
        "max_tokens": effective["max_tokens"],
        "stream": False,
    }
    if frequency_penalty is not None:
        payload["frequency_penalty"] = frequency_penalty

    think = effective.get("think", "auto")
    if think == "off":
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    elif think == "on":
        payload["chat_template_kwargs"] = {"enable_thinking": True}
    return payload


def _build_candidate_chain(
    active_store: dict[str, Any],
    primary_profile: str,
    primary_effective: dict[str, Any],
) -> list[tuple[str, dict[str, Any]]]:
    """按 fallback_profiles 展开候选容灾链，去重防环。"""
    chain: list[tuple[str, dict[str, Any]]] = [(primary_profile, primary_effective)]
    seen: set[str] = {primary_profile}
    profiles = active_store.get("profiles") or {}
    queue = list(primary_effective.get("fallback_profiles") or [])
    while queue:
        fb_name = str(queue.pop(0) or "").strip()
        if not fb_name or fb_name in seen or fb_name not in profiles:
            continue
        seen.add(fb_name)
        fb_eff = copy.deepcopy(profiles[fb_name])
        chain.append((fb_name, fb_eff))
        for nested in fb_eff.get("fallback_profiles") or []:
            if nested not in seen:
                queue.append(nested)
    return chain


def _http_chat_request(
    effective: dict[str, Any],
    profile_name: str,
    entity_id: str | None,
    messages: list[dict[str, str]],
    frequency_penalty: float | None = None,
) -> str:
    base_url = effective["base_url"].rstrip("/")
    url = f"{base_url}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {effective.get('api_key', 'sk-no-key-required')}",
    }
    payload = _build_payload(effective, messages, frequency_penalty=frequency_penalty)
    timeout = float(effective.get("timeout", 90.0))
    local = is_local_base_url(base_url)

    def _do_request() -> str:
        try:
            with httpx.Client(timeout=timeout, trust_env=not local) as client:
                resp = client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                snippet = resp.text[:240].replace("\n", " ")
                raise LLMCallError(entity_id, profile_name, f"HTTP {resp.status_code}: {snippet}")
            data = resp.json()
            choices = data.get("choices") or []
            if not choices:
                raise LLMCallError(entity_id, profile_name, "上游返回空 choices")
            msg = choices[0].get("message") or {}
            content = msg.get("content")
            if content is None:
                raise LLMCallError(entity_id, profile_name, "上游返回空 content")
            return str(content)
        except LLMCallError:
            raise
        except httpx.TimeoutException as exc:
            raise LLMCallError(entity_id, profile_name, f"请求超时 ({timeout}s)") from exc
        except Exception as exc:
            raise LLMCallError(entity_id, profile_name, f"连接或解析异常: {exc}") from exc

    if local:
        lock = _get_endpoint_lock(base_url)
        with lock:
            return _do_request()
    return _do_request()


def _workbuddy_chat_request(
    region: str,
    effective: dict[str, Any],
    profile_name: str,
    entity_id: str | None,
    messages: list[dict[str, str]],
) -> tuple[str, str, bool]:
    """返回 (content, account_label, ok)；失败抛 LLMCallError 并附加 retryable 属性。"""
    # 规范 §8.1：WorkBuddy 网关部分模型默认带思考链且不可关闭，max_tokens 自动保底 >= 2048
    max_tokens = max(int(effective.get("max_tokens", _WORKBUDDY_MIN_MAX_TOKENS)), _WORKBUDDY_MIN_MAX_TOKENS)
    res = workbuddy_pool.pool.chat_completion(
        region,
        model=effective["model"],
        messages=messages,
        temperature=float(effective.get("temperature", 0.7)),
        max_tokens=max_tokens,
        timeout=float(effective.get("timeout", 90.0)),
    )
    if res.get("ok"):
        return str(res.get("content") or ""), str(res.get("account_label") or ""), True
    err = LLMCallError(entity_id, profile_name, str(res.get("error") or "WorkBuddy 上游调用失败"))
    setattr(err, "retryable", bool(res.get("retryable", False)))
    raise err


def chat_completion(
    messages: list[dict[str, str]],
    entity_id: str | None = None,
    store: dict[str, Any] | None = None,
    binding_override: dict[str, Any] | None = None,
    profile_config_override: dict[str, Any] | None = None,
    frequency_penalty: float | None = None,
) -> tuple[str, dict[str, Any]]:
    active_store = store if store is not None else load_store()
    if profile_config_override is not None:
        effective = dict(profile_config_override)
        meta = {
            "entity_id": entity_id,
            "profile": "草稿",
            "model": effective.get("model", ""),
            "base_url": effective.get("base_url", ""),
            "inherited": False,
        }
        candidates = [(meta["profile"], effective)]
    else:
        effective, meta = resolve_entity_config(active_store, entity_id=entity_id, binding_override=binding_override)
        candidates = _build_candidate_chain(active_store, meta["profile"], effective)

    primary_profile = meta["profile"]
    last_err: LLMCallError | None = None

    for idx, (cand_profile, cand_eff) in enumerate(candidates):
        region = workbuddy_pool.parse_workbuddy_region(cand_eff.get("base_url", ""))
        try:
            if region is not None:
                text, account_label, _ = _workbuddy_chat_request(
                    region, cand_eff, cand_profile, entity_id, messages
                )
            else:
                text = _http_chat_request(
                    cand_eff, cand_profile, entity_id, messages, frequency_penalty=frequency_penalty
                )
                account_label = ""
        except LLMCallError as exc:
            last_err = exc
            # 请求级错误（retryable=False，例如 400 / 11128 / 策略拒绝）立即止损，不走 fallback
            if region is not None and not getattr(exc, "retryable", False):
                raise
            continue

        result_meta = dict(meta)
        result_meta["profile"] = cand_profile
        result_meta["model"] = cand_eff.get("model", "")
        result_meta["base_url"] = cand_eff.get("base_url", "")
        if account_label:
            result_meta["account_label"] = account_label
        if idx > 0:
            result_meta["fallback_from"] = primary_profile
        return text, result_meta

    assert last_err is not None
    raise last_err


def chat_completion_stream(
    messages: list[dict[str, str]],
    entity_id: str | None = None,
    store: dict[str, Any] | None = None,
    frequency_penalty: float | None = None,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Stream text deltas from an OpenAI-compatible or WorkBuddy endpoint with fallback support."""
    active_store = store if store is not None else load_store()
    effective, meta = resolve_entity_config(active_store, entity_id=entity_id)
    candidates = _build_candidate_chain(active_store, meta["profile"], effective)
    primary_profile = meta["profile"]
    last_err: LLMCallError | None = None

    for idx, (cand_profile, cand_eff) in enumerate(candidates):
        region = workbuddy_pool.parse_workbuddy_region(cand_eff.get("base_url", ""))
        cand_meta = dict(meta)
        cand_meta["profile"] = cand_profile
        cand_meta["model"] = cand_eff.get("model", "")
        cand_meta["base_url"] = cand_eff.get("base_url", "")
        if idx > 0:
            cand_meta["fallback_from"] = primary_profile

        if region is not None:
            try:
                text, account_label, _ = _workbuddy_chat_request(
                    region, cand_eff, cand_profile, entity_id, messages
                )
                if account_label:
                    cand_meta["account_label"] = account_label
                if text:
                    yield text, cand_meta
                return
            except LLMCallError as exc:
                last_err = exc
                if not getattr(exc, "retryable", False):
                    raise
                continue

        base_url = cand_eff["base_url"].rstrip("/")
        url = f"{base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cand_eff.get('api_key', 'sk-no-key-required')}",
        }
        payload = _build_payload(cand_eff, messages, frequency_penalty=frequency_penalty)
        payload["stream"] = True
        timeout = float(cand_eff.get("timeout", 90.0))
        local = is_local_base_url(base_url)

        yielded_any = False

        def _stream_iter() -> Iterator[tuple[str, dict[str, Any]]]:
            nonlocal yielded_any
            with httpx.Client(timeout=timeout, trust_env=not local) as client:
                with client.stream("POST", url, headers=headers, json=payload) as resp:
                    if resp.status_code >= 400:
                        raise LLMCallError(entity_id, cand_profile, f"HTTP {resp.status_code}")
                    for raw_line in resp.iter_lines():
                        if not raw_line:
                            continue
                        line = raw_line.strip()
                        if not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                            choices = chunk.get("choices") or []
                            if not choices:
                                continue
                            delta = (choices[0].get("delta") or {}).get("content")
                            if delta:
                                yielded_any = True
                                yield str(delta), cand_meta
                        except Exception:
                            continue

        try:
            if local:
                lock = _get_endpoint_lock(base_url)
                with lock:
                    yield from _stream_iter()
            else:
                yield from _stream_iter()
            return
        except LLMCallError as exc:
            if yielded_any:
                raise
            last_err = exc
            continue
        except Exception as exc:
            if yielded_any:
                raise LLMCallError(entity_id, cand_profile, f"流式传输中断: {exc}") from exc
            last_err = LLMCallError(entity_id, cand_profile, f"流式连接异常: {exc}")
            continue

    assert last_err is not None
    raise last_err


def fetch_models_detailed(base_url: str, api_key: str, timeout: float = 20.0) -> list[dict[str, Any]]:
    """拉取模型详细列表；对 workbuddy://<region> 返回含倍率与活动标签的实时目录。"""
    region = workbuddy_pool.parse_workbuddy_region(base_url)
    if region is not None:
        models = workbuddy_pool.pool.fetch_models(region, timeout=timeout)
        return [m.to_public_dict() for m in models]

    clean_url = base_url.strip().rstrip("/")
    local = is_local_base_url(clean_url)
    headers = {"Authorization": f"Bearer {api_key or 'sk-no-key-required'}"}
    with httpx.Client(timeout=timeout, trust_env=not local) as client:
        resp = client.get(f"{clean_url}/models", headers=headers)
        resp.raise_for_status()
        data = resp.json()
        items = data.get("data") if isinstance(data, dict) else []
        out: list[dict[str, Any]] = []
        for m in items:
            if isinstance(m, dict) and m.get("id"):
                mid = str(m["id"])
                out.append({
                    "id": mid,
                    "name": str(m.get("name") or mid),
                    "context_window": m.get("context_window"),
                    "max_tokens": m.get("max_tokens"),
                    "credit_multiplier": None,
                    "description_zh": "",
                    "supports_images": None,
                    "promo_badge": "",
                })
        return out


def fetch_models(base_url: str, api_key: str, timeout: float = 15.0) -> list[str]:
    return [m["id"] for m in fetch_models_detailed(base_url, api_key, timeout=timeout)]
