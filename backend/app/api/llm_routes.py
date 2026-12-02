from __future__ import annotations

from typing import Any
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..llm import workbuddy_pool
from ..llm.client import (
    LLMCallError,
    chat_completion,
    fetch_models_detailed,
    is_local_base_url,
)
from ..llm.config_store import (
    MASK_PLACEHOLDER,
    RULE_ENGINE_PROFILE,
    build_public_config,
    create_profile,
    delete_profile,
    load_store,
    normalize_binding,
    normalize_profile,
    save_store,
    set_entity_binding,
    set_main_profile,
    update_profile,
)

router = APIRouter(prefix="/api/config", tags=["llm-config"])
workbuddy_router = APIRouter(prefix="/api/workbuddy", tags=["workbuddy-pool"])


class ProfileCreateReq(BaseModel):
    name: str
    config: dict[str, Any]
    set_main: bool = False


class ProfileUpdateReq(BaseModel):
    config: dict[str, Any]


class MainProfileReq(BaseModel):
    name: str


class EntityBindingReq(BaseModel):
    same_llm: bool = True
    profile: str | None = None
    model: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    think: str | None = None


class WorkBuddySyncReq(BaseModel):
    region: str = "auto"  # "auto" | "cn" | "global"
    set_main: bool = False
    apply_free_to_light_entities: bool = False


class ConfigTestReq(BaseModel):
    entity: str | None = None
    override: dict[str, Any] | None = None
    profile: str | None = None
    config: dict[str, Any] | None = None


class ModelsFetchReq(BaseModel):
    base_url: str
    api_key: str = ""
    profile_name: str | None = None


@router.get("")
def get_config(entities: str | None = None) -> dict[str, Any]:
    store = load_store()
    entity_ids = [e.strip() for e in entities.split(",") if e.strip()] if entities else None
    return build_public_config(store, entity_ids=entity_ids)


@router.post("")
def post_legacy_config(body: dict[str, Any]) -> dict[str, Any]:
    store = load_store()
    main_name = store["main_profile"]
    try:
        updated = update_profile(main_name, body)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return build_public_config(updated)


@router.post("/profiles")
def post_create_profile(req: ProfileCreateReq) -> dict[str, Any]:
    try:
        updated = create_profile(req.name, req.config, set_main=req.set_main)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return build_public_config(updated)


@router.put("/profiles/{name}")
def put_update_profile(name: str, req: ProfileUpdateReq) -> dict[str, Any]:
    try:
        updated = update_profile(name, req.config)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return build_public_config(updated)


@router.delete("/profiles/{name}")
def del_profile(name: str) -> dict[str, Any]:
    try:
        updated = delete_profile(name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return build_public_config(updated)


@router.post("/main")
def post_set_main(req: MainProfileReq) -> dict[str, Any]:
    try:
        updated = set_main_profile(req.name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return build_public_config(updated)


@router.put("/entities/{entity_id:path}")
def put_entity_binding(entity_id: str, req: EntityBindingReq) -> dict[str, Any]:
    try:
        updated = set_entity_binding(entity_id, req.model_dump())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return build_public_config(updated)


@router.post("/test")
def post_test_connection(req: ConfigTestReq) -> dict[str, Any]:
    store = load_store()
    ping_messages = [{"role": "user", "content": "Reply with OK only."}]
    try:
        if req.config is not None:
            existing_key = None
            if req.profile and req.profile in store["profiles"]:
                existing_key = store["profiles"][req.profile].get("api_key")
            norm_cfg = normalize_profile(req.config, existing_api_key=existing_key)
            text, meta = chat_completion(
                ping_messages,
                entity_id=req.entity,
                store=store,
                profile_config_override=norm_cfg,
            )
        elif req.profile is not None:
            if req.profile not in store["profiles"]:
                return {"ok": False, "message": f"档案「{req.profile}」不存在", "effective": None}
            text, meta = chat_completion(
                ping_messages,
                entity_id=req.entity,
                store=store,
                profile_config_override=store["profiles"][req.profile],
            )
        else:
            text, meta = chat_completion(
                ping_messages,
                entity_id=req.entity,
                store=store,
                binding_override=req.override,
            )
        return {"ok": True, "message": f"连接成功：{text.strip()[:40]}", "effective": meta}
    except LLMCallError as exc:
        return {"ok": False, "message": str(exc), "effective": None}
    except Exception as exc:
        return {"ok": False, "message": str(exc), "effective": None}


@router.post("/models")
def post_fetch_models(req: ModelsFetchReq) -> dict[str, Any]:
    store = load_store()
    api_key = req.api_key
    if api_key == MASK_PLACEHOLDER:
        pname = req.profile_name or store["main_profile"]
        api_key = store["profiles"].get(pname, {}).get("api_key", "")
    try:
        details = fetch_models_detailed(req.base_url, api_key)
        models = [m["id"] for m in details]
        return {
            "ok": True,
            "models": models,
            "model_details": details,
            "message": f"拉取到 {len(models)} 个模型",
        }
    except Exception as exc:
        return {"ok": False, "models": [], "model_details": [], "message": f"拉取失败: {exc}"}


def _pick_local_fallback_profiles(store: dict[str, Any]) -> list[str]:
    profiles = store.get("profiles") or {}
    for preferred in ("strata-local", "默认本地"):
        if preferred in profiles:
            return [preferred]
    for name, cfg in profiles.items():
        if is_local_base_url(str(cfg.get("base_url") or "")):
            return [name]
    return []


@workbuddy_router.get("/status")
def get_workbuddy_status(force_scan: bool = False) -> dict[str, Any]:
    return workbuddy_pool.pool.status_summary(force_scan=force_scan)


@workbuddy_router.post("/sync")
def post_workbuddy_sync(req: WorkBuddySyncReq | None = None) -> dict[str, Any]:
    opts = req or WorkBuddySyncReq()
    req_region = (opts.region or "auto").strip().lower()
    if req_region not in ("auto", *workbuddy_pool.VALID_REGIONS):
        raise HTTPException(status_code=400, detail=f"不支持的区域参数: {opts.region}")

    summary = workbuddy_pool.pool.status_summary(force_scan=True)
    if req_region == "auto":
        target_regions = [
            reg for reg in workbuddy_pool.VALID_REGIONS
            if summary["regions"].get(reg, {}).get("signed_in")
        ]
    else:
        target_regions = [req_region]

    if not target_regions:
        return {
            "ok": False,
            "message": "本机未检测到已登录的 WorkBuddy 客户端凭据",
            "synced_regions": [],
            "profiles_updated": [],
            "models_by_region": {},
            "config": build_public_config(load_store()),
        }

    store = load_store()
    local_fallbacks = _pick_local_fallback_profiles(store)
    synced_regions: list[str] = []
    profiles_updated: list[str] = []
    models_by_region: dict[str, list[dict[str, Any]]] = {}
    errors: dict[str, str] = {}

    for reg in target_regions:
        try:
            models = workbuddy_pool.pool.fetch_models(reg)
        except Exception as exc:
            errors[reg] = str(exc)
            continue

        recommended = workbuddy_pool.recommend_pool_profiles(
            models, reg, fallback_profiles=local_fallbacks
        )
        if not recommended:
            errors[reg] = "上游返回空模型目录"
            continue

        pname, rec_cfg = next(iter(recommended.items()))
        valid_ids = {m.id for m in models}
        existing = store["profiles"].get(pname)
        if existing is not None:
            # 保留用户已选的有效模型与采样参数，仅同步接入点与缺失的兜底链
            merged = dict(existing)
            merged["base_url"] = rec_cfg["base_url"]
            merged["api_key"] = rec_cfg["api_key"]
            if not merged.get("model") or merged["model"] not in valid_ids:
                merged["model"] = rec_cfg["model"]
            if not merged.get("fallback_profiles") and local_fallbacks:
                merged["fallback_profiles"] = list(local_fallbacks)
            store["profiles"][pname] = normalize_profile(merged)
        else:
            store["profiles"][pname] = normalize_profile(rec_cfg)

        synced_regions.append(reg)
        profiles_updated.append(pname)
        models_by_region[reg] = [m.to_public_dict() for m in models]

        if opts.apply_free_to_light_entities:
            free_id = workbuddy_pool.pick_free_or_cheapest_model(models)
            if free_id:
                for light_eid in ("memory_summarizer",):
                    cur_b = normalize_binding(store["entities"].get(light_eid), store["main_profile"])
                    if not cur_b["same_llm"] and cur_b["profile"] == RULE_ENGINE_PROFILE:
                        continue
                    if not cur_b.get("model"):
                        cur_b["model"] = free_id
                        store["entities"][light_eid] = cur_b

    if not synced_regions:
        detail = "; ".join(f"{k}: {v}" for k, v in errors.items()) or "目录同步失败"
        return {
            "ok": False,
            "message": f"WorkBuddy 目录同步失败（{detail}）",
            "synced_regions": [],
            "profiles_updated": [],
            "models_by_region": {},
            "config": build_public_config(store),
        }

    if opts.set_main and profiles_updated:
        store["main_profile"] = profiles_updated[0]

    saved = save_store(store)
    return {
        "ok": True,
        "message": f"已同步 {len(synced_regions)} 个区域接入点（{', '.join(profiles_updated)}）",
        "synced_regions": synced_regions,
        "profiles_updated": profiles_updated,
        "models_by_region": models_by_region,
        "errors": errors,
        "config": build_public_config(saved),
    }
