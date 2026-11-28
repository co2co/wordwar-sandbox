from __future__ import annotations

import json
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..cognitive.persona_memory import append_shared_memory
from ..sim.engine import REGISTRY, SEASON_CN
from ..sim.llm_runner import iter_llm_quarter_events, run_llm_quarter
from ..sim.schemas import (
    SimulationCreateRequest,
    SimulationForkRequest,
    SimulationStepRequest,
    SimulationSummary,
    TurnSnapshot,
)

router = APIRouter(prefix="/api/sim", tags=["simulation"])


class LLMStepRequest(BaseModel):
    include_chronicler: bool = True
    scenario_id: str = "default"


class DivineInterventionRequest(BaseModel):
    kind: str
    province_id: str
    note: str = ""


def _to_summary(sess) -> SimulationSummary:
    return SimulationSummary(
        sim_id=sess.sim_id,
        seed=sess.map.seed,
        current_turn=sess.latest.turn,
        total_turns=len(sess.history),
        map=sess.map,
        latest=sess.latest,
        timeline_markers=sess.timeline_markers(),
    )


@router.post("/create", response_model=SimulationSummary)
def create_simulation(req: SimulationCreateRequest) -> SimulationSummary:
    sess = REGISTRY.create(seed=req.seed, nation_count=req.nation_count)
    return _to_summary(sess)


@router.get("/saves")
def list_saved_simulations() -> dict:
    return {"max_saves": REGISTRY.max_saves, "saves": REGISTRY.list_saves()}


@router.get("/saves/latest")
def get_latest_saved_simulation() -> dict:
    sess = REGISTRY.load_latest_session()
    if not sess:
        return {"found": False}
    turn = sess.latest.turn
    return {
        "found": True,
        "summary": _to_summary(sess).model_dump(),
        "decisions": sess.decision_logs.get(turn, []),
        "chronicle": sess.chronicles.get(turn, ""),
    }


@router.post("/saves/{sim_id}/load")
def load_saved_simulation(sim_id: str) -> dict:
    sess = REGISTRY.load_session(sim_id)
    if not sess:
        raise HTTPException(status_code=404, detail="存档不存在")
    turn = sess.latest.turn
    return {
        "summary": _to_summary(sess).model_dump(),
        "decisions": sess.decision_logs.get(turn, []),
        "chronicle": sess.chronicles.get(turn, ""),
    }


@router.delete("/saves/{sim_id}")
def delete_saved_simulation(sim_id: str) -> dict:
    ok = REGISTRY.delete_save(sim_id)
    if not ok:
        raise HTTPException(status_code=404, detail="存档不存在")
    return {"ok": True, "saves": REGISTRY.list_saves()}


@router.get("/{sim_id}", response_model=SimulationSummary)
def get_simulation(sim_id: str) -> SimulationSummary:
    sess = REGISTRY.get(sim_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Simulation not found")
    return _to_summary(sess)


@router.post("/{sim_id}/step", response_model=SimulationSummary)
def step_simulation(sim_id: str, req: SimulationStepRequest) -> SimulationSummary:
    sess = REGISTRY.get(sim_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Simulation not found")
    sess.step_quarters(steps=req.steps)
    REGISTRY.save_session(sess)
    return _to_summary(sess)


@router.get("/{sim_id}/turn/{turn}", response_model=TurnSnapshot)
def get_turn_snapshot(sim_id: str, turn: int) -> TurnSnapshot:
    sess = REGISTRY.get(sim_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Simulation not found")
    snap = sess.get_turn(turn)
    if not snap:
        raise HTTPException(status_code=404, detail=f"Turn {turn} not found")
    return snap


@router.post("/{sim_id}/step-llm")
def step_simulation_llm(sim_id: str, req: LLMStepRequest) -> dict:
    sess = REGISTRY.get(sim_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Simulation not found")
    llm_report = run_llm_quarter(
        sess,
        scenario_id=req.scenario_id,
        include_chronicler=req.include_chronicler,
    )
    REGISTRY.save_session(sess)
    return {
        "summary": _to_summary(sess).model_dump(),
        "llm_report": llm_report,
    }


@router.post("/{sim_id}/step-llm-stream")
def step_simulation_llm_stream(sim_id: str, req: LLMStepRequest) -> StreamingResponse:
    sess = REGISTRY.get(sim_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Simulation not found")

    def event_stream():
        for ev in iter_llm_quarter_events(
            sess,
            scenario_id=req.scenario_id,
            include_chronicler=req.include_chronicler,
        ):
            if ev.get("type") in ("quarter_settled", "quarter_complete"):
                REGISTRY.save_session(sess)
                ev = {**ev, "summary": _to_summary(sess).model_dump()}
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{sim_id}/decisions/{turn}")
def get_turn_decisions(sim_id: str, turn: int) -> dict:
    sess = REGISTRY.get(sim_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Simulation not found")
    return {
        "turn": turn,
        "decisions": sess.decision_logs.get(turn, []),
        "chronicle": sess.chronicles.get(turn, ""),
    }


@router.post("/{sim_id}/intervene")
def post_divine_intervention(sim_id: str, req: DivineInterventionRequest) -> dict:
    sess = REGISTRY.get(sim_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Simulation not found")
    try:
        ev = sess.apply_divine_intervention(req.kind, req.province_id, req.note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    season_label = f"第{ev.year}年{SEASON_CN[ev.season]}"
    append_shared_memory(sess.sim_id, f"[{season_label}] {ev.text}")
    REGISTRY.save_session(sess)
    return {"summary": _to_summary(sess).model_dump(), "event": ev.model_dump()}


@router.get("/{sim_id}/chronicle")
def get_chronicle_markdown(sim_id: str) -> dict:
    sess = REGISTRY.get(sim_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Simulation not found")
    md = sess.export_chronicle_markdown()
    return {
        "filename": f"canglan_chronicle_{sess.map.seed}_{sess.sim_id}.md",
        "markdown": md,
    }


@router.post("/{sim_id}/fork", response_model=SimulationSummary)
def fork_simulation(sim_id: str, req: SimulationForkRequest) -> SimulationSummary:
    sess = REGISTRY.get(sim_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Simulation not found")
    try:
        forked = sess.fork_from_turn(req.turn)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    REGISTRY.register(forked)
    return _to_summary(forked)
