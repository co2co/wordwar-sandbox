export type TerrainType =
  | 'plains'
  | 'hills'
  | 'mountain'
  | 'forest'
  | 'marsh'
  | 'steppe'
  | 'desert'
  | 'island'
  | 'sea';

export type LayerMode = 'political' | 'terrain' | 'development' | 'control' | 'unrest';
export type SeasonType = 'spring' | 'summer' | 'autumn' | 'winter';
export type RelationStatus = 'neutral' | 'allied' | 'war' | 'truce' | 'vassal' | 'overlord';

export interface MountainPeak {
  x: number;
  y: number;
  size: number;
}

export interface ForestCluster {
  x: number;
  y: number;
  radius: number;
}

export interface Province {
  id: string;
  name: string;
  kind: 'land' | 'sea';
  terrain: TerrainType;
  owner_id: string | null;
  is_capital: boolean;
  is_port: boolean;
  is_chokepoint: boolean;
  landmark?: 'fortress' | 'granary' | 'gold_port' | 'imperial_seat' | null;
  landmark_name?: string;
  resource?: 'horses' | 'iron' | 'salt' | 'timber' | null;
  resource_name?: string;
  center: [number, number];
  rings: number[][][];
  elevation: number;
  development: number;
  control: number;
  unrest: number;
  garrison: number;
  is_isolated?: boolean;
  food_yield: number;
  gold_yield: number;
  neighbors: string[];
  sea_neighbors: string[];
}

export interface MonarchProfile {
  name: string;
  generation: number;
  age: number;
  lifespan: number;
  traits: string[];
}

export interface HeroRecord {
  id: string;
  name: string;
  title: string;
  role: 'general' | 'strategist';
  nation_id: string;
  captor_id?: string | null;
  valor: number;
  wit: number;
  loyalty: number;
  status: 'active' | 'captured' | 'dead';
  wins: number;
}

export interface CouncilProposal {
  turn: number;
  kind: 'sanction_hegemon' | 'condemn_oathbreaker' | 'maritime_accord';
  title: string;
  description: string;
  target_nation_id?: string | null;
  votes: Record<string, 'yes' | 'no' | 'abstain'>;
  passed?: boolean | null;
  outcome_text: string;
}

export interface SecretPact {
  id: string;
  kind: 'joint_attack' | 'non_aggression';
  proposer_id: string;
  partner_id: string;
  target_id?: string | null;
  created_turn: number;
  due_turn: number;
  status: 'pending' | 'active' | 'fulfilled' | 'betrayed' | 'expired';
  proposer_acted?: boolean;
  partner_acted?: boolean;
  note?: string;
}

export interface Nation {
  id: string;
  name: string;
  short_name: string;
  archetype: string;
  tier: 'strong' | 'medium' | 'weak';
  color: string;
  capital_province_id: string;
  treasury: number;
  food: number;
  manpower: number;
  control: number;
  unrest: number;
  province_count: number;
  label_pos: [number, number];
  is_alive?: boolean;
  last_policy?: string;
  last_edict?: string;
  laws?: string[];
  buildings?: string[];
  gold_delta?: number;
  food_delta?: number;
  reputation?: number;
  monarch?: MonarchProfile | null;
}

export interface MapEdge {
  source: string;
  target: string;
  kind: 'land' | 'mountain_pass' | 'river' | 'sea' | 'port';
}

export interface MapGraph {
  seed: number;
  width: number;
  height: number;
  generation_ms: number;
  sea_name: string;
  coastline_loops: number[][][];
  rivers: number[][][];
  mountain_peaks: MountainPeak[];
  forest_clusters: ForestCluster[];
  provinces: Province[];
  nations: Nation[];
  edges: MapEdge[];
}

export interface ProvinceDynamic {
  owner_id: string | null;
  is_capital: boolean;
  development: number;
  control: number;
  unrest: number;
  garrison: number;
  is_isolated?: boolean;
}

export interface BattleRecord {
  attacker_id: string;
  defender_id: string | null;
  from_province_id: string;
  target_province_id: string;
  target_name: string;
  from_pos: [number, number];
  extra_from_pos?: [number, number][];
  to_pos: [number, number];
  attacker_troops: number;
  defender_troops: number;
  attacker_loss: number;
  defender_loss: number;
  captured: boolean;
  is_naval: boolean;
}

export interface SimEvent {
  turn: number;
  year: number;
  season: SeasonType;
  kind: string;
  text: string;
  nation_ids: string[];
  major: boolean;
}

export interface TurnSnapshot {
  turn: number;
  year: number;
  season: SeasonType;
  provinces: Record<string, ProvinceDynamic>;
  nations: Nation[];
  diplomacy: Record<string, Record<string, RelationStatus>>;
  battles: BattleRecord[];
  events: SimEvent[];
  pacts?: SecretPact[];
  heroes?: HeroRecord[];
  era?: string;
  council?: CouncilProposal | null;
  has_major_event: boolean;
}

export interface TimelineMarker {
  turn: number;
  year: number;
  season: SeasonType;
  major: boolean;
  battles: number;
  alive_nations: number;
}

export interface SimulationSummary {
  sim_id: string;
  seed: number;
  current_turn: number;
  total_turns: number;
  map: MapGraph;
  latest: TurnSnapshot;
  timeline_markers: TimelineMarker[];
}
