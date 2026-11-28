from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..cognitive.persona_memory import append_shared_memory
from ..sim.engine import REGISTRY, SEASON_CN
from ..sim.llm_runner import run_llm_quarter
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
    return {
        "summary": _to_summary(sess).model_dump(),
        "llm_report": llm_report,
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
