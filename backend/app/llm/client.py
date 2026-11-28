from __future__ import annotations

import json
import threading
from typing import Any, Iterator
from urllib.parse import urlparse

import httpx

from .config_store import load_store, resolve_entity_config

_LOCAL_ENDPOINT_LOCKS: dict[str, threading.Lock] = {}
_LOCK_GUARD = threading.Lock()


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
    else:
        effective, meta = resolve_entity_config(active_store, entity_id=entity_id, binding_override=binding_override)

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
                raise LLMCallError(entity_id, meta["profile"], f"HTTP {resp.status_code}: {snippet}")
            data = resp.json()
            choices = data.get("choices") or []
            if not choices:
                raise LLMCallError(entity_id, meta["profile"], "上游返回空 choices")
            msg = choices[0].get("message") or {}
            content = msg.get("content")
            if content is None:
                raise LLMCallError(entity_id, meta["profile"], "上游返回空 content")
            return str(content)
        except LLMCallError:
            raise
        except httpx.TimeoutException as exc:
            raise LLMCallError(entity_id, meta["profile"], f"请求超时 ({timeout}s)") from exc
        except Exception as exc:
            raise LLMCallError(entity_id, meta["profile"], f"连接或解析异常: {exc}") from exc

    if local:
        lock = _get_endpoint_lock(base_url)
        with lock:
            text = _do_request()
    else:
        text = _do_request()

    return text, meta


def chat_completion_stream(
    messages: list[dict[str, str]],
    entity_id: str | None = None,
    store: dict[str, Any] | None = None,
    frequency_penalty: float | None = None,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Stream text deltas from an OpenAI-compatible endpoint with local proxy bypass & serial lock."""
    active_store = store if store is not None else load_store()
    effective, meta = resolve_entity_config(active_store, entity_id=entity_id)
    base_url = effective["base_url"].rstrip("/")
    url = f"{base_url}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {effective.get('api_key', 'sk-no-key-required')}",
    }
    payload = _build_payload(effective, messages, frequency_penalty=frequency_penalty)
    payload["stream"] = True
    timeout = float(effective.get("timeout", 90.0))
    local = is_local_base_url(base_url)

    def _stream_iter() -> Iterator[tuple[str, dict[str, Any]]]:
        with httpx.Client(timeout=timeout, trust_env=not local) as client:
            with client.stream("POST", url, headers=headers, json=payload) as resp:
                if resp.status_code >= 400:
                    raise LLMCallError(entity_id, meta["profile"], f"HTTP {resp.status_code}")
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
                            yield str(delta), meta
                    except Exception:
                        continue

    if local:
        lock = _get_endpoint_lock(base_url)
        with lock:
            yield from _stream_iter()
    else:
        yield from _stream_iter()


def fetch_models(base_url: str, api_key: str, timeout: float = 15.0) -> list[str]:
    clean_url = base_url.strip().rstrip("/")
    local = is_local_base_url(clean_url)
    headers = {"Authorization": f"Bearer {api_key or 'sk-no-key-required'}"}
    with httpx.Client(timeout=timeout, trust_env=not local) as client:
        resp = client.get(f"{clean_url}/models", headers=headers)
        resp.raise_for_status()
        data = resp.json()
        items = data.get("data") if isinstance(data, dict) else []
        return [str(m["id"]) for m in items if isinstance(m, dict) and m.get("id")]
