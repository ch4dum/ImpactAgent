export type Me = {
  user_id: string;
  steam_id: string;
  persona_name: string | null;
  avatar_url: string | null;
  is_admin: boolean;
};

export type UploadCreate = {
  request_id: string;
  status: string;
  upload_url?: string;
  headers?: Record<string, string>;
  expires_at?: string;
  match_id?: string;
};

export type UploadRequest = {
  request_id: string;
  status: string;
  filename: string;
  declared_size: number | null;
  match_id: string | null;
  created_at: string;
  finished_at: string | null;
  stage?: string | null;
  progress?: Record<string, unknown>;
  error?: string;
};

export type MetricValues = Record<string, [number | null, number | null, number | null]>;

export type Player = {
  steam_id: string | null;
  label: string | null;
  name: string;
  team: "a" | "b";
  rounds_played: number;
  kills: number;
  deaths: number;
  assists: number;
  adr: number | null;
  kast_pct: number | null;
  hs_pct: number | null;
  impact: number | null;
  metrics: { all?: MetricValues; CT?: MetricValues; T?: MetricValues };
};

export type Match = {
  match_id: string;
  map: string;
  tickrate: number;
  rounds_played: number;
  score_a: number;
  score_b: number;
  winner: string;
  client_build: string | null;
  played_at: string;
  pipeline_version: string;
  created_at: string;
};

export type MatchResponse = { match: Match; players: Player[] };

export type Round = {
  round_no: number;
  winner_side: "CT" | "T" | null;
  winner_team: "a" | "b" | null;
  win_reason: string | null;
  ct_team: string | null;
  t_team: "a" | "b" | null;
  side_a: "CT" | "T" | null;
  plant_site: "A" | "B" | null;
  ct_equip_value: number | null;
  t_equip_value: number | null;
  ct_buy_type: string | null;
  t_buy_type: string | null;
  start_tick: number | null;
  freeze_end_tick: number | null;
  end_tick: number | null;
  plant_tick: number | null;
  defuse_tick: number | null;
};

export type RegistryMetric = {
  id: string;
  label: string;
  category?: string;
  unit?: string;
  format?: string;
  direction?: string;
  status?: string;
  coach_hint?: string;
};

export type Kill = {
  round_no: number;
  tick: number;
  attacker_id: string | null;
  victim_id: string | null;
  assister_id: string | null;
  weapon: string | null;
  headshot?: boolean;
  attacker_place?: string | null;
  victim_place?: string | null;
  [key: string]: unknown;
};

export type CoachUsage = { used: number; limit: number; resets_at: string | null };

export type CoachMeta = { coach: string; model: string; you: string | null };

export type WpPoint = { round_no: number; tick: number; wp: number };

export type WpRound = {
  round_no: number;
  winner_side: "CT" | "T";
  t_team: "a" | "b" | null;
  winner_team: "a" | "b" | null;
  opening_wp: number;
  closing_wp: number;
};

export type WpResponse = {
  points: WpPoint[];
  rounds: WpRound[];
  tickrate: number | null;
};

/** One deterministic finding (GET /matches/{id}/findings). */
export type Finding = {
  id: string;
  sentence: string;
  value: string;
  value_label: string;
  side?: string;
  round_no: number | null;
};

export type PlayerFindings = {
  label: string;
  name: string;
  team: "a" | "b";
  redacted: boolean;
  findings: Finding[];
  suggestions: string[];
  partial: boolean;
};

export type FindingsResponse = {
  players: Record<string, PlayerFindings>;
  mvp: string | null;
  you: string | null;
};

export type RatingPart = { part: string; category: string; sum: number; count: number };

export type RatingBreakdown = { steam_id: string; parts: RatingPart[]; total: number };
export type ChatHistoryItem = { role: "user" | "assistant"; text: string };
