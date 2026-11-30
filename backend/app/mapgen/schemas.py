from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


TerrainType = Literal["plains", "hills", "mountain", "forest", "marsh", "steppe", "desert", "island", "sea"]
ProvinceKind = Literal["land", "sea"]
EdgeKind = Literal["land", "mountain_pass", "river", "sea", "port"]
LandmarkKind = Literal["fortress", "granary", "gold_port", "imperial_seat"]
ResourceKind = Literal["horses", "iron", "salt", "timber"]


class MountainPeak(BaseModel):
    x: float
    y: float
    size: float


class ForestCluster(BaseModel):
    x: float
    y: float
    radius: float


class Province(BaseModel):
    id: str
    name: str
    kind: ProvinceKind
    terrain: TerrainType
    owner_id: str | None = None
    is_capital: bool = False
    is_port: bool = False
    is_chokepoint: bool = False
    landmark: LandmarkKind | None = None
    landmark_name: str = ""
    resource: ResourceKind | None = None
    resource_name: str = ""
    center: list[float]
    rings: list[list[list[float]]]
    elevation: float
    development: int = 0
    control: int = 0
    unrest: int = 0
    garrison: int = 0
    food_yield: int = 0
    gold_yield: int = 0
    neighbors: list[str] = Field(default_factory=list)
    sea_neighbors: list[str] = Field(default_factory=list)


class Nation(BaseModel):
    id: str
    name: str
    short_name: str
    archetype: str
    tier: Literal["strong", "medium", "weak"]
    color: str
    capital_province_id: str
    treasury: int
    food: int
    manpower: int
    control: int
    unrest: int
    province_count: int
    label_pos: list[float]


class MapEdge(BaseModel):
    source: str
    target: str
    kind: EdgeKind


class MapGraph(BaseModel):
    seed: int
    width: int
    height: int
    generation_ms: float
    sea_name: str
    coastline_loops: list[list[list[float]]]
    rivers: list[list[list[float]]]
    mountain_peaks: list[MountainPeak]
    forest_clusters: list[ForestCluster]
    provinces: list[Province]
    nations: list[Nation]
    edges: list[MapEdge]


class MapGenerateRequest(BaseModel):
    seed: int | None = None
    nation_count: int = Field(default=7, ge=4, le=8)
