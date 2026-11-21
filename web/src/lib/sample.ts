import type {
  Finding,
  Kill,
  Match,
  Player,
  Round,
  WpPoint,
} from "@/lib/types";

/**
 * One deterministic sample match for the home page. It is the same shape the API returns, so the
 * home page renders the real components (findings, round band, chart) with sample data instead of
 * a drawing of them.
 */

const ID = (n: number) => `sample-${n}`;

const NAMES = [
  ["Nova", "a", 1.28, 5.1],
  ["Vex", "a", 1.19, 3.6],
  ["Kite", "a", 0.94, -2.1],
  ["Ash", "a", 0.88, -0.3],
  ["Piper", "a", 1.05, 3.9],
  ["Moth", "b", 1.34, 0.7],
  ["Ivy", "b", 1.12, -0.5],
  ["Dune", "b", 0.91, 0.8],
  ["Rook", "b", 0.86, 0.2],
  ["Cinder", "b", 0.41, -7.4],
] as const;

export const SAMPLE_MATCH: Match = {
  match_id: "sample",
  map: "de_mirage",
  tickrate: 64,
  rounds_played: 24,
  score_a: 13,
  score_b: 11,
  winner: "a",
  client_build: "2000935",
  played_at: "2026-11-20T22:30:00Z",
  created_at: "2026-11-20T22:30:00Z",
  pipeline_version: "sample",
};

export const SAMPLE_PLAYERS: Player[] = NAMES.map(([name, team, rating, impact], index) => ({
  steam_id: ID(index + 1),
  label: `P${index + 1}`,
  name,
  team: team as "a" | "b",
  rounds_played: 24,
  kills: 27 - index * 2,
  deaths: 15 + (index % 4),
  assists: 3 + (index % 5),
  adr: 106 - index * 4,
  kast_pct: 0.75,
  hs_pct: 0.42,
  impact,
  aim_score: 78 - index * 3,
  metrics: {
    all: {
      hltv_rating: [rating, null, null],
      adr: [106 - index * 4, 1, 1],
      kast: [0.75, 1, 1],
      hs_kill_pct: [0.42, 1, 1],
      impact: [impact, null, null],
    },
  },
}));

// team A starts CT; 7:5 at the half, then 6:6 on T
const WINNERS: ("a" | "b")[] = [
  "a", "a", "b", "a", "b", "b", "a", "a", "a", "b", "a", "b",
  "a", "b", "a", "a", "b", "a", "b", "a", "b", "b", "a", "a",
];
const SITES: ("A" | "B" | null)[] = [
  null, null, "A", null, "B", null, "A", null, null, null, "B", null,
  null, "A", null, null, "B", null, "A", "A", null, null, "B", null,
];
const BUYS = ["pistol", "eco", "force", "full", "full", "eco", "force", "full"];

export const SAMPLE_ROUNDS: Round[] = WINNERS.map((winner, index) => {
  const roundNo = index + 1;
  const ctTeam = roundNo <= 12 ? "a" : "b";
  const tTeam = ctTeam === "a" ? "b" : "a";
  const freeze = 1761 + index * 2200;
  const site = SITES[index];
  return {
    round_no: roundNo,
    winner_side: winner === ctTeam ? "CT" : "T",
    winner_team: winner,
    win_reason: site ? "bomb_exploded" : winner === ctTeam ? "t_killed" : "ct_killed",
    ct_team: ctTeam,
    t_team: tTeam,
    side_a: roundNo <= 12 ? "CT" : "T",
    plant_site: site,
    ct_equip_value: 800 + index * 170,
    t_equip_value: 700 + index * 150,
    ct_buy_type: BUYS[index % BUYS.length],
    t_buy_type: BUYS[(index + 2) % BUYS.length],
    start_tick: freeze - 340,
    freeze_end_tick: freeze,
    end_tick: freeze + 112 * 64,
    plant_tick: site ? freeze + (42 + (index % 5) * 4) * 64 : null,
    defuse_tick: roundNo === 20 ? freeze + 95 * 64 : null,
  };
});

/** P(T wins) points, 6 per round, so the chart has a real shape. */
export const SAMPLE_POINTS: WpPoint[] = SAMPLE_ROUNDS.flatMap((round) => {
  const roundIndex = round.round_no - 1;
  const tTeam = round.t_team;
  const tWon = round.winner_team === tTeam;
  const opening = 0.5;
  const middle = [0.62, 0.55, 0.44, 0.38, 0.3][roundIndex % 5];
  const values = round.round_no === 9
    ? [0.5, 0.58, 0.52, 0.34, 0.22, tWon ? 1 : 0]
    : [opening, middle, middle - 0.06, middle - 0.1, tWon ? 0.72 : 0.28, tWon ? 1 : 0];
  const base = round.freeze_end_tick ?? 0;
  return values.map((wp, pointIndex) => ({
    round_no: round.round_no,
    tick: base + pointIndex * 22 * 64,
    wp: Number(wp.toFixed(3)),
  }));
});

export const SAMPLE_KILLS: Kill[] = [
  { round_no: 9, tick: 1761 + 8 * 2200 + 46 * 64, attacker_id: ID(2), victim_id: ID(7), assister_id: null, weapon: "ak47", attacker_place: "Middle", victim_place: "Middle" },
  { round_no: 9, tick: 1761 + 8 * 2200 + 47 * 64, attacker_id: ID(6), victim_id: ID(2), assister_id: null, weapon: "deagle", attacker_place: "TopofMid", victim_place: "Middle" },
  { round_no: 9, tick: 1761 + 8 * 2200 + 66 * 64, attacker_id: ID(1), victim_id: ID(6), assister_id: null, weapon: "awp", attacker_place: "Jungle", victim_place: "TopofMid" },
];

export const SAMPLE_FINDINGS: Finding[] = [
  {
    id: "untraded",
    sentence: "9 deaths went untraded, costing 118 points of win probability.",
    value: "-118 pp",
    value_label: "win probability lost",
    round_no: 6,
  },
  {
    id: "worst_death",
    sentence: "Worst death: second 34 of round 6 at Middle, nearest teammate 15 m away.",
    value: "-18.4 pp",
    value_label: "win probability",
    round_no: 6,
  },
  {
    id: "side_gap",
    sentence: "The T half: 0.82 K/D over 12 rounds, the weaker side.",
    value: "0.82",
    value_label: "T K/D",
    side: "T",
    round_no: 19,
  },
];

export const SAMPLE_SUGGESTIONS = [
  "Why did the death in round 6 go untraded?",
  "What happened in round 9?",
  "How did the T half go?",
];

export const SAMPLE_COACH_ANSWER = `Your T half is the problem: 0.82 K/D in 12 rounds, and six of your nine untraded deaths happen there.

- **Round 6:** you died at Middle on **second 34**, with your nearest teammate 15 m away. The killer survived the round.
- **Round 19:** the same shape at Connector on **second 51**. You were first contact with no rotator behind you.
- **Round 9** worked because you held the angle with a teammate 4 m behind you.

Train one thing: when you take first contact, keep a rotator within 6-8 m. If nobody is there, fall back instead of peeking again.`;
