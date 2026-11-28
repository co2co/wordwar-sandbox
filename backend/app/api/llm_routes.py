from __future__ import annotations

from typing import Any
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..llm.client import LLMCallError, chat_completion, fetch_models
from ..llm.config_store import (
    MASK_PLACEHOLDER,
    build_public_config,
    create_profile,
    delete_profile,
    load_store,
    normalize_profile,
    set_entity_binding,
    set_main_profile,
    update_profile,
)

router = APIRouter(prefix="/api/config", tags=["llm-config"])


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
    temperature: float | None = None
    max_tokens: int | None = None
    think: str | None = None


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
        models = fetch_models(req.base_url, api_key)
        return {"ok": True, "models": models, "message": f"拉取到 {len(models)} 个模型"}
    except Exception as exc:
        return {"ok": False, "models": [], "message": f"拉取失败: {exc}"}
