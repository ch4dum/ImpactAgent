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
  /** §F: 0–100 aim score for this match (our formula), null when there is too little evidence. */
  aim_score: number | null;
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
  /** Where the demo came from (detected from the demo header at parse). */
  source?: "upload" | "mm" | "faceit" | null;
};

export type MatchResponse = { match: Match; players: Player[] };

/** One row of `GET /players/{steam_id}/matches` (the player's side of the match). */
export type PlayerMatch = {
  match_id: string;
  name: string;
  team: "a" | "b";
  played_at: string;
  map: string;
  rounds_played: number;
  kills: number;
  deaths: number;
  assists: number;
  adr: number | null;
  kast_pct: number | null;
  hs_pct: number | null;
  impact: number | null;
  aim_score: number | null;
  /** 0–100 utility score of this match (our own formula, registry `utility_score`). */
  utility_score?: number | null;
  /** Rating 1.0 of this match. */
  rating?: number | null;
  /** Where the demo came from: `upload`, Valve `mm`, or `faceit`. */
  source?: "upload" | "mm" | "faceit" | null;
  score_a: number;
  score_b: number;
  winner: "a" | "b" | "draw";
  /** Highest-rated player on the player's own team in that match (team naming rule 3). */
  team_top?: string | null;
};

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
  /** A kill after the match was decided: not part of a round on the page. */
  post_match?: boolean;
  /** The field `/kills` really sends (a `team_kill` key never existed - review R212). */
  is_team_kill?: boolean;
  is_suicide?: boolean;
  attacker_place?: string | null;
  victim_place?: string | null;
  [key: string]: unknown;
};

/** The kills a round shows on the Timeline: its own kills by tick, never the post-match ones. */
export function roundKills<K extends Pick<Kill, "round_no" | "tick" | "post_match">>(
  kills: K[], roundNo: number): K[] {
  return kills.filter((kill) => Number(kill.round_no) === roundNo && !kill.post_match)
    .sort((a, b) => a.tick - b.tick);
}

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

export type RatingRound = {
  round_no: number;
  total: number;
  parts: { category: string; sum: number }[];
};

export type RatingBreakdown = {
  steam_id: string;
  parts: RatingPart[];
  total: number;
  rounds?: RatingRound[];
};
export type ChatHistoryItem = { role: "user" | "assistant"; text: string };

export type ReplayPlayer = { label: string; name: string; team: "a" | "b"; redacted: boolean };

export type ReplayFramePlayer = {
  label: string | null;
  team: "a" | "b" | null;
  x: (number | null)[];
  y: (number | null)[];
  z?: (number | null)[];
  yaw: (number | null)[];
  pitch?: (number | null)[];
  hp: number[];
  armor: number[];
  weapon: number[];
  alive: number[];
  /** flag bits: ducking 1 · scoped 2 · defusing 4 · blind 8 · bomb 16 · helmet 32 · defuser 64 ·
   * airborne 128 · spotted 256 (pipeline/replay.py FLAG_BITS). */
  flags: number[];
  /** money (r3) */
  money?: (number | null)[];
  flash?: (number | null)[];
  smoke?: (number | null)[];
  he?: (number | null)[];
  molly?: (number | null)[];
  /** who spotted this player: a bit per player index (r3, `approximate_spotted_by`) */
  spotted_by?: (number | null)[];
  /** r4: the player's callout at this tick (the in-game `last_place_name`) */
  place?: (string | null)[];
};

export type ReplayRoundInfo = {
  round_no: number;
  start_tick: number | null;
  freeze_end_tick: number | null;
  end_tick: number | null;
  plant_tick: number | null;
  defuse_tick: number | null;
  plant_site: "A" | "B" | null;
  ct_team: "a" | "b" | null;
  t_team: "a" | "b" | null;
  winner_team: "a" | "b" | null;
  winner_side: "CT" | "T" | null;
  tickrate: number;
  hz: number;
  step_ticks: number;
};

/** One bullet of the round (replay-standard §8.5): the tracer is drawn from these. */
export type ReplayShot = { tick: number; a: string; w: string | null };

export type ReplayKill = {
  tick: number;
  time_s: number | null;
  attacker: string | null;
  victim: string | null;
  assister: string | null;
  weapon: string | null;
  headshot: boolean;
  wallbang: boolean;
  through_smoke: boolean;
  noscope: boolean;
  attacker_blind: boolean;
  team_kill: boolean;
  x: number | null;
  y: number | null;
};

export type ReplayBlind = { tick: number; end: number; victim: string | null; thrower: string | null };

/** One thrown grenade with its real flight path and lifetime (replay-standard §7.3). */
export type ReplayUtility = {
  id: number | null;
  kind: "smoke" | "molotov" | "flash" | "he" | "decoy" | string;
  thrower: string | null;
  side: "a" | "b" | null;
  /** when it left the hand and when it went off */
  throw_tick: number;
  detonate_tick: number;
  /** the effect window (smoke = detonate..expire, molly = fire window, flash/he = 0 length) */
  start: number;
  end: number;
  /** [tick, x, y, z] in world units; the last point is where it detonated / landed */
  path: [number, number, number, number][];
  approx: boolean;
  x: number;
  y: number;
  /** smoke radius (world units) */
  r?: number;
  /** molotov / incendiary: flame offsets from (x, y) in world units, one circle per flame (8.9) */
  flames?: [number, number][];
  /** radius of one flame blob (world units) */
  flame_r?: number;
};

export type ReplayBombEvent = {
  tick: number;
  type: "plant_start" | "defuse_start" | "defuse_abort" | string;
  label: string | null;
  has_kit: boolean | null;
};

export type ReplayResponse = {
  round: ReplayRoundInfo;
  /** the map the round was played on (`de_dust2`): the radar index and the zone file key */
  map_name: string | null;
  players: ReplayPlayer[];
  weapons: { id: number; name: string | null }[];
  frames: { ticks: number[]; players: ReplayFramePlayer[] };
  /** [tick, x, y, kind] with kind 0 dropped / 1 carried / 2 planted */
  bomb: number[][];
  kills: ReplayKill[];
  /** every bullet fired in the round:  = shooter label, w = weapon, one tracer per shot */
  shots?: ReplayShot[];
  utility: ReplayUtility[];
  bomb_events: ReplayBombEvent[];
  blinds: ReplayBlind[];
};

/** One round a team-analysis item points at (the page opens the replay at `second`). */
export type TeamRoundRef = { round_no: number; second: number | null; zone: string | null };

export type TeamItem = {
  id: string;
  kind: string;
  sentence: string;
  value: string;
  value_label: string;
  side?: "CT" | "T" | null;
  zone?: string | null;
  rounds: TeamRoundRef[];
};

export type TeamZone = { name: string; x: number; y: number; count: number };

export type PatternRef = { round_no: number; second: number | null };

export type TeamSitePattern = {
  site: "A" | "B";
  rounds: number;
  second: number | null;
  players: number | null;
  refs: PatternRef[];
};

export type TeamUtilityPattern = {
  type: string;
  zone: string | null;
  x: number;
  y: number;
  rounds: number;
  refs: PatternRef[];
};

export type TeamHoldPattern = {
  label: string;
  name?: string | null;
  zone: string;
  x: number;
  y: number;
  rounds: number;
  refs: PatternRef[];
};

/** §D4–D5: one side's T site hits, repeated utility spots and CT hold spots at second 15. */
export type TeamPatterns = {
  team: "a" | "b";
  t_rounds: number;
  t_sites: TeamSitePattern[];
  utility: TeamUtilityPattern[];
  ct_holds: TeamHoldPattern[];
};

export type TeamResponse = {  team: "a" | "b";
  team_name: string;
  opponent: "a" | "b";
  sides: { CT: number; T: number };
  rounds_played: number;
  items: TeamItem[];
  patterns: { ours: TeamPatterns; theirs: TeamPatterns };
  zones: TeamZone[];
  zone_losses: { round_no: number; zone: string; second: number; side: "CT" | "T" | null }[];
  entries: {
    round_no: number;
    zone: string | null;
    second: number;
    x: number;
    y: number;
    side: "CT" | "T" | null;
    enemy_attacked: boolean;
  }[];
  deaths: { round_no: number; second: number | null; zone: string | null; x: number; y: number }[];
  commit: { ours_s: number | null; theirs_s: number | null; rounds: number };
  per_round: { round_no: number; side: "CT" | "T" | null; lost_zones: { zone: string; second: number }[] }[];
  you: boolean;
  your_team: "a" | "b" | null;
  units: {
    commit_units: number;
    commit_metres: number;
    bucket_s: number;
    zone_max_units: number;
    zone_max_metres: number;
    site_hit_players?: number;
    site_hit_units?: number;
    site_hit_metres?: number;
    ct_hold_second?: number;
    pattern_min_rounds?: number;
    pattern_cluster_units?: number;
    pattern_cluster_metres?: number;
  };
};

/** One attacker -> victim pair of `GET /matches/{id}/head-to-head` (labels). */
export type H2HPair = { attacker: string; victim: string; kills: number; damage: number };

export type HeadToHeadResponse = {
  players: { label: string; name: string; team: "a" | "b"; redacted: boolean }[];
  pairs: H2HPair[];
};

/** One row of the Activity table (`GET /matches/{id}/activity`): a player across the rounds. */
export type ActivityRow = {
  label: string;
  name: string;
  team: "a" | "b";
  kills: number;
  deaths: number;
  damage: number;
  rounds: { round_no: number; kills: number; deaths: number; damage: number; survived: boolean }[];
};

export type ActivityResponse = {
  rounds: { round_no: number; ct_team: "a" | "b" | null }[];
  players: ActivityRow[];
};

/** `GET /matches/{id}/zones`: one callout with its share / K/D and the kills to click through. */
export type ZoneEvent = {
  round_no: number;
  tick: number;
  kind: "kill" | "death";
  /** our position (where the event happened) */
  x: number | null;
  y: number | null;
  /** the other player: the victim of our kill, or the killer when we died */
  x2?: number | null;
  y2?: number | null;
  /** replay time for the round link (seconds from freeze end), null when unknown */
  second?: number | null;
  weapon: string | null;
  headshot: boolean;
};

/** One callout's real nav-mesh polygons (`web/public/zones/<map>.json`, §9). */
export type ZonePolygon = { outer: [number, number][]; holes: [number, number][][] };

export type ZoneShape = {
  polygons: ZonePolygon[];
  /** 0..1 of the full radar image (older files; same point as `label` in smoothed files) */
  centroid: [number, number];
  /** the label anchor: the pole of inaccessibility, the deepest point of the zone (0..1) */
  label?: [number, number];
  areas: number;
  /** grid style: this callout lies under another floor - its own blocks, drawn dashed on top */
  overlay?: { polygons: ZonePolygon[]; label: [number, number] };
};

export type ZonesFile = {
  map: string;
  projection: { pos_x: number; pos_y: number; scale: number; width: number; height: number };
  places: Record<string, ZoneShape>;
};

export type ZoneStat = {
  name: string;
  x: number;
  y: number;
  kills: number;
  deaths: number;
  events: number;
  share: number;
  kd: number | null;
  tone: "good" | "bad" | "even" | "none";
  points: ZoneEvent[];
};

export type ZonesResponse = {
  zones: ZoneStat[];
  kills: number;
  deaths: number;
  events: number;
  scope: "me" | "team";
  label: string | null;
  filters: { side: string; phase: string; economy: string };
};
