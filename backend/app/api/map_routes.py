from __future__ import annotations

from fastapi import APIRouter

from ..mapgen.generator import generate_map
from ..mapgen.schemas import MapGenerateRequest, MapGraph

router = APIRouter(prefix="/api/map", tags=["map"])


@router.post("/generate", response_model=MapGraph)
def post_generate_map(req: MapGenerateRequest) -> MapGraph:
    return generate_map(seed=req.seed, nation_count=req.nation_count)


@router.get("/generate", response_model=MapGraph)
def get_generate_map(seed: int | None = None, nation_count: int = 7) -> MapGraph:
    clamped_nations = max(4, min(8, nation_count))
    return generate_map(seed=seed, nation_count=clamped_nations)
