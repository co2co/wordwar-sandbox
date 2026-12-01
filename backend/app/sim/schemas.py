from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field

from ..mapgen.schemas import MapGraph

SeasonType = Literal["spring", "summer", "autumn", "winter"]
PolicyType = Literal["farm", "tax", "pacify", "recruit", "fortify", "trade"]
RelationStatus = Literal["neutral", "allied", "war", "truce", "vassal", "overlord"]
DiploActionType = Literal["declare_war", "propose_alliance", "propose_peace", "demand_vassal", "break_alliance"]
PactKind = Literal["joint_attack", "non_aggression"]
PactStatus = Literal["pending", "active", "fulfilled", "betrayed", "expired"]
PactDecisionType = Literal["accept", "reject"]
HeroRole = Literal["general", "strategist"]
HeroStatus = Literal["active", "captured", "dead"]
PrisonerActionType = Literal["recruit", "execute", "ransom"]
CouncilVoteType = Literal["yes", "no", "abstain"]
CouncilKind = Literal["sanction_hegemon", "condemn_oathbreaker", "maritime_accord"]


class CouncilProposal(BaseModel):
    turn: int
    kind: CouncilKind
    title: str
    description: str
    target_nation_id: str | None = None
    votes: dict[str, CouncilVoteType] = Field(default_factory=dict)
    passed: bool | None = None
    outcome_text: str = ""


class MonarchProfile(BaseModel):
    name: str = ""
    generation: int = 1
    age: int = 38
    lifespan: int = 62
    traits: list[str] = Field(default_factory=list)


class HeroRecord(BaseModel):
    id: str
    name: str
    title: str
    role: HeroRole
    nation_id: str
    captor_id: str | None = None
    valor: int = 80
    wit: int = 80
    loyalty: int = 85
    status: HeroStatus = "active"
    wins: int = 0
    captured_turns: int = 0


class PrisonerDecision(BaseModel):
    hero_id: str
    action: PrisonerActionType


class PactResponse(BaseModel):
    pact_id: str
    decision: PactDecisionType


class SecretPact(BaseModel):
    id: str
    kind: PactKind
    proposer_id: str
    partner_id: str
    target_id: str | None = None
    created_turn: int
    due_turn: int
    status: PactStatus = "active"
    proposer_acted: bool = False
    partner_acted: bool = False
    note: str = ""


class DiplomaticAction(BaseModel):
    action: DiploActionType
    target_nation_id: str


class AttackOrder(BaseModel):
    from_province_id: str
    target_province_id: str
    troops: int = Field(ge=100)
    is_naval: bool = False


class NationOrder(BaseModel):
    nation_id: str
    policy: PolicyType = "farm"
    recruit_ratio: float = Field(default=0.25, ge=0.0, le=0.6)
    diplomacy: list[DiplomaticAction] = Field(default_factory=list)
    attacks: list[AttackOrder] = Field(default_factory=list)
    enact_law: str | None = None
    repeal_law: str | None = None
    build: str | None = None
    prisoner_action: PrisonerDecision | None = None
    poach_hero_id: str | None = None
    pact_response: PactResponse | None = None
    council_vote: CouncilVoteType | None = None
    edict: str = ""
    memory: str = ""


class BattleRecord(BaseModel):
    attacker_id: str
    defender_id: str | None
    from_province_id: str
    target_province_id: str
    target_name: str
    from_pos: list[float]
    extra_from_pos: list[list[float]] = Field(default_factory=list)
    to_pos: list[float]
    attacker_troops: int
    defender_troops: int
    attacker_loss: int
    defender_loss: int
    captured: bool
    is_naval: bool


class SimEvent(BaseModel):
    turn: int
    year: int
    season: SeasonType
    kind: Literal[
        "war",
        "peace",
        "alliance",
        "capture",
        "elimination",
        "disaster",
        "policy",
        "vassal",
        "succession",
        "pact",
        "betrayal",
        "hero",
        "council",
        "schism",
        "narrative",
    ]
    text: str
    nation_ids: list[str] = Field(default_factory=list)
    major: bool = False


class NationSnapshot(BaseModel):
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
    is_alive: bool = True
    last_policy: PolicyType = "farm"
    last_edict: str = ""
    laws: list[str] = Field(default_factory=list)
    buildings: list[str] = Field(default_factory=list)
    gold_delta: int = 0
    food_delta: int = 0
    reputation: int = 100
    monarch: MonarchProfile | None = None
    grudges: dict[str, int] = Field(default_factory=dict)
    grudge_reasons: dict[str, list[str]] = Field(default_factory=dict)


class ProvinceDynamic(BaseModel):
    owner_id: str | None
    is_capital: bool
    development: int
    control: int
    unrest: int
    garrison: int
    is_isolated: bool = False


class TurnSnapshot(BaseModel):
    turn: int
    year: int
    season: SeasonType
    provinces: dict[str, ProvinceDynamic]
    nations: list[NationSnapshot]
    diplomacy: dict[str, dict[str, RelationStatus]]
    battles: list[BattleRecord] = Field(default_factory=list)
    events: list[SimEvent] = Field(default_factory=list)
    pacts: list[SecretPact] = Field(default_factory=list)
    heroes: list[HeroRecord] = Field(default_factory=list)
    era: str = "群雄初起"
    council: CouncilProposal | None = None
    has_major_event: bool = False


class SimulationCreateRequest(BaseModel):
    seed: int | None = None
    nation_count: int = Field(default=7, ge=4, le=8)


class SimulationStepRequest(BaseModel):
    steps: int = Field(default=1, ge=1, le=40)


class SimulationForkRequest(BaseModel):
    turn: int = Field(ge=0)


class SimulationSummary(BaseModel):
    sim_id: str
    seed: int
    current_turn: int
    total_turns: int
    map: MapGraph
    latest: TurnSnapshot
    timeline_markers: list[dict]
