from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import threading
import time
from typing import Any

MASK_PLACEHOLDER = "••••••••"
RULE_ENGINE_PROFILE = "__rule__"
DEFAULT_CONFIG_PATH = Path("runtime") / "llm_config.json"

DEFAULT_PROFILE: dict[str, Any] = {
    "base_url": "http://127.0.0.1:8080/v1",
    "api_key": "sk-no-key-required",
    "model": "local-model",
    "temperature": 0.7,
    "max_tokens": 2048,
    "think": "auto",  # auto | on | off
    "timeout": 90.0,
    "retries": 1,
    "fallback_profiles": [],
}

_STORE_LOCK = threading.RLock()
_ATOMIC_REPLACE_DELAYS = (0.02, 0.05, 0.1, 0.18, 0.3, 0.45)


def _clamp_float(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        v = float(val)
        return max(lo, min(hi, v))
    except (TypeError, ValueError):
        return default


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    try:
        v = int(val)
        return max(lo, min(hi, v))
    except (TypeError, ValueError):
        return default


def _normalize_think(val: Any, allow_none: bool = False) -> str | None:
    if val is None or val == "":
        return None if allow_none else "auto"
    s = str(val).strip().lower()
    if s in ("auto", "on", "off"):
        return s
    return None if allow_none else "auto"


def _normalize_fallback_profiles(val: Any) -> list[str]:
    if not isinstance(val, list):
        return []
    out: list[str] = []
    for item in val:
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def normalize_profile(raw: dict[str, Any], existing_api_key: str | None = None) -> dict[str, Any]:
    api_key_raw = str(raw.get("api_key", "")).strip()
    if api_key_raw == MASK_PLACEHOLDER and existing_api_key is not None:
        api_key = existing_api_key
    else:
        api_key = api_key_raw or DEFAULT_PROFILE["api_key"]

    return {
        "base_url": str(raw.get("base_url") or DEFAULT_PROFILE["base_url"]).strip().rstrip("/"),
        "api_key": api_key,
        "model": str(raw.get("model") or DEFAULT_PROFILE["model"]).strip(),
        "temperature": _clamp_float(raw.get("temperature"), 0.0, 2.0, DEFAULT_PROFILE["temperature"]),
        "max_tokens": _clamp_int(raw.get("max_tokens"), 1, 131072, DEFAULT_PROFILE["max_tokens"]),
        "think": _normalize_think(raw.get("think"), allow_none=False) or "auto",
        "timeout": _clamp_float(raw.get("timeout"), 5.0, 600.0, DEFAULT_PROFILE["timeout"]),
        "retries": _clamp_int(raw.get("retries"), 0, 5, DEFAULT_PROFILE["retries"]),
        "fallback_profiles": _normalize_fallback_profiles(raw.get("fallback_profiles")),
    }


def normalize_binding(raw: dict[str, Any] | None, main_profile: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {
            "same_llm": True,
            "profile": main_profile,
            "model": None,
            "temperature": None,
            "max_tokens": None,
            "think": None,
        }
    temp_raw = raw.get("temperature")
    max_tok_raw = raw.get("max_tokens")
    model_raw = raw.get("model")
    model_clean = str(model_raw).strip() if isinstance(model_raw, str) and model_raw.strip() else None
    return {
        "same_llm": bool(raw.get("same_llm", True)),
        "profile": str(raw.get("profile") or main_profile).strip(),
        "model": model_clean,
        "temperature": None if (temp_raw is None or temp_raw == "") else _clamp_float(temp_raw, 0.0, 2.0, 0.7),
        "max_tokens": None if (max_tok_raw is None or max_tok_raw == "") else _clamp_int(max_tok_raw, 1, 131072, 2048),
        "think": _normalize_think(raw.get("think"), allow_none=True),
    }


def _default_store() -> dict[str, Any]:
    return {
        "version": 2,
        "main_profile": "默认本地",
        "profiles": {
            "默认本地": dict(DEFAULT_PROFILE),
        },
        "entities": {
            "memory_summarizer": {
                "same_llm": True,
                "profile": "默认本地",
                "temperature": 0.2,
                "max_tokens": 1024,
                "think": "off",
            },
            "chronicler": {
                "same_llm": True,
                "profile": "默认本地",
                "temperature": 0.8,
                "max_tokens": 1536,
                "think": "off",
            },
        },
    }


def _migrate_if_needed(raw: dict[str, Any]) -> dict[str, Any]:
    """Auto-upgrade legacy flat config into Schema v2."""
    if not isinstance(raw, dict):
        return _default_store()
    if isinstance(raw.get("profiles"), dict) and raw["profiles"]:
        profiles = {
            str(k).strip()[:40]: normalize_profile(v)
            for k, v in raw["profiles"].items()
            if str(k).strip()
        }
        if not profiles:
            return _default_store()
        main_name = str(raw.get("main_profile") or "").strip()
        if main_name not in profiles:
            main_name = next(iter(profiles))
        entities_raw = raw.get("entities") if isinstance(raw.get("entities"), dict) else {}
        entities = {str(eid): normalize_binding(b, main_name) for eid, b in entities_raw.items()}
        return {
            "version": 2,
            "main_profile": main_name,
            "profiles": profiles,
            "entities": entities,
        }

    migrated_profile = normalize_profile(raw)
    return {
        "version": 2,
        "main_profile": "默认",
        "profiles": {"默认": migrated_profile},
        "entities": {},
    }


def _resolve_path(config_path: Path | None = None) -> Path:
    if config_path is not None:
        return config_path
    env_path = os.environ.get("CANGLAN_LLM_CONFIG_PATH")
    return Path(env_path) if env_path else DEFAULT_CONFIG_PATH


def load_store(config_path: Path | None = None) -> dict[str, Any]:
    path = _resolve_path(config_path)
    with _STORE_LOCK:
        if not path.exists():
            return _default_store()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return _default_store()
        return _migrate_if_needed(raw)


def save_store(store: dict[str, Any], config_path: Path | None = None) -> dict[str, Any]:
    path = _resolve_path(config_path)
    normalized = _migrate_if_needed(store)
    serialized = json.dumps(normalized, ensure_ascii=False, indent=2) + "\n"
    with _STORE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(serialized, encoding="utf-8")
        last_exc: OSError | None = None
        for delay in (0.0, *_ATOMIC_REPLACE_DELAYS):
            if delay > 0:
                time.sleep(delay)
            try:
                os.replace(tmp, path)
                last_exc = None
                break
            except OSError as exc:
                last_exc = exc
        if last_exc is not None:
            raise last_exc
        # 回读校验，确保 Windows 写入未静默丢失
        verified = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(verified, dict) or verified.get("main_profile") != normalized["main_profile"]:
            raise IOError("配置写入后回读校验不一致")
    return normalized


def compute_usage(store: dict[str, Any]) -> dict[str, list[str]]:
    usage: dict[str, list[str]] = {name: [] for name in store["profiles"]}
    main_name = store["main_profile"]
    if main_name in usage:
        usage[main_name].append("主 LLM")
    for eid, binding in store.get("entities", {}).items():
        if not binding.get("same_llm", True):
            pname = binding.get("profile")
            if pname in usage:
                usage[pname].append(eid)
    return usage


def create_profile(
    name: str,
    config: dict[str, Any],
    set_main: bool = False,
    config_path: Path | None = None,
) -> dict[str, Any]:
    clean_name = (name or "").strip()
    if not clean_name or len(clean_name) > 40:
        raise ValueError("档案名称不能为空且不超过 40 字符")
    with _STORE_LOCK:
        store = load_store(config_path)
        if clean_name in store["profiles"]:
            raise FileExistsError(f"档案「{clean_name}」已存在，请更换名称或直接更新已有档案")
        store["profiles"][clean_name] = normalize_profile(config)
        if set_main:
            store["main_profile"] = clean_name
        return save_store(store, config_path)


def update_profile(
    name: str,
    config: dict[str, Any],
    config_path: Path | None = None,
) -> dict[str, Any]:
    with _STORE_LOCK:
        store = load_store(config_path)
        if name not in store["profiles"]:
            raise KeyError(f"档案「{name}」不存在")
        existing_key = store["profiles"][name].get("api_key", "")
        store["profiles"][name] = normalize_profile(config, existing_api_key=existing_key)
        return save_store(store, config_path)


def delete_profile(name: str, config_path: Path | None = None) -> dict[str, Any]:
    with _STORE_LOCK:
        store = load_store(config_path)
        if name not in store["profiles"]:
            raise KeyError(f"档案「{name}」不存在")
        if len(store["profiles"]) <= 1:
            raise ValueError("至少需要保留 1 个模型档案")
        usage = compute_usage(store)
        if usage.get(name):
            raise PermissionError(f"档案「{name}」正在被占用：{', '.join(usage[name])}")
        del store["profiles"][name]
        return save_store(store, config_path)


def set_main_profile(name: str, config_path: Path | None = None) -> dict[str, Any]:
    with _STORE_LOCK:
        store = load_store(config_path)
        if name not in store["profiles"]:
            raise KeyError(f"档案「{name}」不存在")
        store["main_profile"] = name
        return save_store(store, config_path)


def set_entity_binding(
    entity_id: str,
    binding: dict[str, Any],
    config_path: Path | None = None,
) -> dict[str, Any]:
    clean_id = (entity_id or "").strip()
    if not clean_id:
        raise ValueError("entity_id 不能为空")
    with _STORE_LOCK:
        store = load_store(config_path)
        norm = normalize_binding(binding, store["main_profile"])
        if not norm["same_llm"] and norm["profile"] != RULE_ENGINE_PROFILE and norm["profile"] not in store["profiles"]:
            raise KeyError(f"目标档案「{norm['profile']}」不存在")
        store["entities"][clean_id] = norm
        return save_store(store, config_path)


def resolve_entity_config(
    store: dict[str, Any],
    entity_id: str | None = None,
    binding_override: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Pure deterministic resolver returning (effective_config, meta) without side effects."""
    profiles = store["profiles"]
    main_name = store["main_profile"]
    if main_name not in profiles:
        main_name = next(iter(profiles))

    if binding_override is not None:
        binding = normalize_binding(binding_override, main_name)
    elif entity_id and entity_id in store.get("entities", {}):
        binding = normalize_binding(store["entities"][entity_id], main_name)
    else:
        binding = normalize_binding(None, main_name)

    same_llm = bool(binding.get("same_llm", True))
    if not same_llm and binding.get("profile") == RULE_ENGINE_PROFILE:
        effective = {"engine": "rule", "model": "内置规则", "base_url": ""}
        meta = {
            "entity_id": entity_id,
            "same_llm": False,
            "profile": "【规则】",
            "main_profile": main_name,
            "inherited": False,
            "is_rule": True,
            "model": "内置引擎",
            "base_url": "",
            "temperature": None,
            "max_tokens": None,
            "think": None,
            "has_param_override": False,
        }
        return effective, meta

    target_profile = main_name if same_llm else (binding.get("profile") or main_name)
    if target_profile not in profiles:
        target_profile = main_name
        same_llm = True

    effective = copy.deepcopy(profiles[target_profile])
    has_override = False
    model_override = binding.get("model")
    if isinstance(model_override, str) and model_override.strip():
        effective["model"] = model_override.strip()
        has_override = True
    for key in ("temperature", "max_tokens", "think"):
        val = binding.get(key)
        if val is not None and val != "":
            effective[key] = val
            has_override = True

    meta = {
        "entity_id": entity_id,
        "same_llm": same_llm,
        "profile": target_profile,
        "main_profile": main_name,
        "inherited": same_llm,
        "model": effective.get("model", ""),
        "model_override": model_override,
        "base_url": effective.get("base_url", ""),
        "temperature": effective.get("temperature"),
        "max_tokens": effective.get("max_tokens"),
        "think": effective.get("think", "auto"),
        "fallback_profiles": list(effective.get("fallback_profiles") or []),
        "has_param_override": has_override,
    }
    return effective, meta


def _mask_profile(p: dict[str, Any]) -> dict[str, Any]:
    masked = dict(p)
    if masked.get("api_key"):
        masked["api_key"] = MASK_PLACEHOLDER
    return masked


def build_public_config(store: dict[str, Any], entity_ids: list[str] | None = None) -> dict[str, Any]:
    """Build backward-compatible public view with masked API keys, usage, and resolved map."""
    main_name = store["main_profile"]
    main_prof = store["profiles"][main_name]
    usage = compute_usage(store)
    locked = {name: bool(users) for name, users in usage.items()}

    all_eids = list(dict.fromkeys(["chronicler", "memory_summarizer", *(entity_ids or []), *store.get("entities", {}).keys()]))
    resolved: dict[str, dict[str, Any]] = {}
    for eid in all_eids:
        _, meta = resolve_entity_config(store, eid)
        resolved[eid] = meta

    return {
        "base_url": main_prof["base_url"],
        "api_key": MASK_PLACEHOLDER if main_prof.get("api_key") else "",
        "model": main_prof["model"],
        "temperature": main_prof["temperature"],
        "max_tokens": main_prof["max_tokens"],
        "think": main_prof.get("think", "auto"),
        "version": 2,
        "main_profile": main_name,
        "profiles": {k: _mask_profile(v) for k, v in store["profiles"].items()},
        "entities": store.get("entities", {}),
        "resolved": resolved,
        "usage": usage,
        "locked": locked,
    }
