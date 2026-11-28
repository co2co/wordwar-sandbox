from __future__ import annotations

from typing import Any
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..cognitive.persona_memory import (
    DEFAULT_MEMORY_BUDGET,
    list_memory_snapshots,
    load_memory,
    load_soul,
    reset_memory,
    rollback_memory,
    save_memory_atomic,
    save_soul,
)
from ..lore.lore_store import (
    DEFAULT_WRITER_PRESETS,
    PERSONA_FIELDS,
    load_lore_state,
    normalize_lore_entry,
    save_lore_state,
    scan_lorebook,
    upsert_charsheet,
)

router = APIRouter(prefix="/api", tags=["cognitive-and-lore"])


class ContentReq(BaseModel):
    content: str


class RollbackReq(BaseModel):
    snapshot: str


class LorePreviewReq(BaseModel):
    target: str = "monarch_decision"
    sample_texts: list[str] = []


class WriterVoiceReq(BaseModel):
    id: str = "custom"
    name: str
    content: str


# === SOUL & MEMORY endpoints ===
@router.get("/entities/{entity_id}/soul")
def get_entity_soul(entity_id: str) -> dict[str, Any]:
    content = load_soul(entity_id)
    return {"entity_id": entity_id, "content": content, "chars": len(content)}


@router.put("/entities/{entity_id}/soul")
def put_entity_soul(entity_id: str, req: ContentReq) -> dict[str, Any]:
    try:
        saved = save_soul(entity_id, req.content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"entity_id": entity_id, "content": saved, "chars": len(saved)}


@router.get("/entities/{entity_id}/memory")
def get_entity_memory(entity_id: str, save_id: str = "default") -> dict[str, Any]:
    content = load_memory(entity_id, save_id)
    snaps = list_memory_snapshots(entity_id, save_id)
    return {
        "entity_id": entity_id,
        "save_id": save_id,
        "content": content,
        "chars": len(content),
        "budget": DEFAULT_MEMORY_BUDGET,
        "snapshots": snaps,
    }


@router.put("/entities/{entity_id}/memory")
def put_entity_memory(entity_id: str, req: ContentReq, save_id: str = "default") -> dict[str, Any]:
    ok = save_memory_atomic(entity_id, save_id, req.content)
    if not ok:
        raise HTTPException(status_code=400, detail="记忆内容为空、过短或超出硬上限")
    return get_entity_memory(entity_id, save_id=save_id)


@router.post("/entities/{entity_id}/memory/rollback")
def post_rollback_memory(entity_id: str, req: RollbackReq, save_id: str = "default") -> dict[str, Any]:
    ok = rollback_memory(entity_id, save_id, req.snapshot)
    if not ok:
        raise HTTPException(status_code=404, detail="快照不存在或回滚失败")
    return get_entity_memory(entity_id, save_id=save_id)


@router.delete("/entities/{entity_id}/memory")
def del_entity_memory(entity_id: str, save_id: str = "default") -> dict[str, Any]:
    reset_memory(entity_id, save_id)
    return get_entity_memory(entity_id, save_id=save_id)


# === CharSheet, Lorebook & Writer Voice endpoints ===
@router.get("/lore")
def get_lore_bundle() -> dict[str, Any]:
    state = load_lore_state()
    return {
        **state,
        "persona_fields": list(PERSONA_FIELDS),
        "writer_presets": list(DEFAULT_WRITER_PRESETS.values()),
    }


@router.put("/lore/charsheets/{entity_id}")
def put_charsheet(entity_id: str, body: dict[str, Any]) -> dict[str, Any]:
    updated = upsert_charsheet(entity_id, body)
    return {"entity_id": entity_id, "charsheet": updated}


@router.post("/lore/entries")
def post_lore_entry(body: dict[str, Any]) -> dict[str, Any]:
    state = load_lore_state()
    try:
        entry = normalize_lore_entry(body, max_content_chars=state["budgets"]["max_content_chars"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state["lorebook"] = [e for e in state["lorebook"] if e.get("id") != entry["id"]]
    state["lorebook"].append(entry)
    save_lore_state(state)
    return {"entry": entry, "lorebook": state["lorebook"]}


@router.delete("/lore/entries/{entry_id}")
def del_lore_entry(entry_id: str) -> dict[str, Any]:
    state = load_lore_state()
    before = len(state["lorebook"])
    state["lorebook"] = [e for e in state["lorebook"] if e.get("id") != entry_id]
    if len(state["lorebook"]) == before:
        raise HTTPException(status_code=404, detail="条目不存在")
    save_lore_state(state)
    return {"ok": True, "lorebook": state["lorebook"]}


@router.post("/lore/preview")
def post_lore_preview(req: LorePreviewReq) -> dict[str, Any]:
    state = load_lore_state()
    budgets = state["budgets"]
    return scan_lorebook(
        state["lorebook"],
        recent_texts=req.sample_texts,
        target=req.target,
        constant_budget=budgets["constant_chars"],
        dynamic_budget=budgets["dynamic_chars"],
        default_depth=budgets["default_depth"],
    )


@router.put("/lore/writer")
def put_writer_voice(req: WriterVoiceReq) -> dict[str, Any]:
    state = load_lore_state()
    state["writer_voice"] = {"id": req.id, "name": req.name.strip()[:40], "content": req.content.strip()[:1200]}
    save_lore_state(state)
    return {"writer_voice": state["writer_voice"]}
