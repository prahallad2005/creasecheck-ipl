/**
 * Response and request types for every route in `api/main.py`.
 *
 * Field names, wrapper keys and nullability are copied from the handlers and
 * the query/model functions they return (api/queries.py, models/*.py). The
 * backend's SafeJSONResponse turns NaN into null, so any computed ratio
 * (average, strike rate, economy, percentages) is typed `number | null`.
 */

// ---------- Shared enums ----------

export type BowlingCategory = "Pace" | "Spin" | "Unknown";
export type BowlingType =
  | "Right-arm Pace"
  | "Left-arm Pace"
  | "Off-spin"
  | "Leg-spin"
  | "Left-arm Orthodox"
  | "Left-arm Wrist-spin"
  | "Unknown";
export type Phase = "Powerplay" | "Middle" | "Death";
export type BattingHand = "Right-hand" | "Left-hand" | "Unknown";
export type Role = "batting" | "bowling";
export type InningsNum = 1 | 2;

export const BOWLING_TYPES: Exclude<BowlingType, "Unknown">[] = [
  "Right-arm Pace",
  "Left-arm Pace",
  "Off-spin",
  "Leg-spin",
  "Left-arm Orthodox",
  "Left-arm Wrist-spin",
];
export const PHASES: Phase[] = ["Powerplay", "Middle", "Death"];

type Num = number | null;

// ---------- GET /api/health ----------

export interface Manifest {
  generated_at: string;
  total_matches: number;
  total_deliveries: number;
  seasons: number[];
  total_players: number;
  total_grounds: number;
  bowling_style_delivery_coverage_pct: number;
  bowling_style_bowler_coverage_pct: number;
  batting_hand_delivery_coverage_pct: number;
}

export interface HealthResponse {
  status: "ok" | "degraded";
  manifest: Manifest | null;
  models_ready: boolean;
  database_ready: boolean;
  /** True when a TypeSafe key is set, so the fact-checker may route claims through Jev. */
  jev_enabled?: boolean;
}

// ---------- GET /api/meta/filters ----------

export interface MetaFilters {
  grounds: string[];
  bowling_types: string[];
  bowling_categories: string[];
  phases: Phase[];
  seasons: number[];
  teams?: string[];
  stages?: string[];
  batter_hands?: string[];
}

// ---------- GET /api/search ----------

export interface SearchPlayer {
  player_id: string;
  display_name: string;
  recent_team: string | null;
  latest_team: string | null;
  primary_role: MoneyballRole;
  full_name: string;
  name: string;
  batting_hand: string | null;
  bowling_type: string | null;
  bowling_category: string | null;
  total_runs: number | null;
  total_wickets: number | null;
  matches_played: number | null;
}

export interface SearchGround {
  venue_canonical: string;
  city: string | null;
  matches: number;
}

export interface SearchResponse {
  players: SearchPlayer[];
  grounds: SearchGround[];
  teams: string[];
}

// ---------- GET /api/players ----------

/** Query filters shared by `/api/players` and `/api/players/{id}`. */
export interface PlayerFilters {
  team?: string;
  opposition?: string;
  stage?: string;
  result?: string;
  batter_hand?: string;
  over_from?: number;
  over_to?: number;
  ground?: string;
  bowling_type?: string;
  bowling_category?: string;
  innings?: InningsNum | "";
  phase?: Phase | "";
  season_from?: number;
  season_to?: number;
}

export type BattingSort = "runs" | "strike_rate" | "average" | "boundary_pct" | "dot_pct" | "balls" | "sixes";
export type BowlingSort = "wickets" | "economy" | "strike_rate" | "average" | "dot_pct" | "boundary_pct" | "balls";
export type LeaderboardSort = BattingSort | BowlingSort;

export interface PlayerListParams extends PlayerFilters {
  role: Role;
  sort?: LeaderboardSort;
  min_balls?: number;
  limit?: number;
}

/** Columns every leaderboard row carries, whichever role. */
interface PlayerRowBase {
  player_id: string;
  display_name: string;
  full_name: string;
  name: string;
  batting_hand: string | null;
  bowling_type: string | null;
  bowling_category: string | null;
  country: string | null;
  matches: number;
  innings: number;
  rank: number;
}

export interface BattingLeaderRow extends PlayerRowBase {
  runs: number;
  balls: number;
  dismissals: number;
  fours: number;
  sixes: number;
  dots: number;
  average: Num;
  strike_rate: Num;
  boundary_pct: Num;
  dot_pct: Num;
  balls_per_dismissal: Num;
}

export interface BowlingLeaderRow extends PlayerRowBase {
  balls: number;
  overs: number;
  runs_conceded: number;
  wickets: number;
  fours: number;
  sixes: number;
  dots: number;
  average: Num;
  economy: Num;
  /** Balls per wicket. */
  strike_rate: Num;
  dot_pct: Num;
  boundary_pct: Num;
}

/** A row from either role; role-specific columns are optional on the union. */
export type PlayerListRow = PlayerRowBase & Partial<Omit<BattingLeaderRow, keyof PlayerRowBase>> & Partial<Omit<BowlingLeaderRow, keyof PlayerRowBase>>;

export interface PlayerListResponse {
  role: Role;
  /** The sort actually applied: a sort that only exists for the other role falls back to this role's default. */
  sort: LeaderboardSort;
  sort_requested: string;
  min_balls: number;
  filters: Record<string, unknown>;
  total: number;
  players: PlayerListRow[];
}

// ---------- GET /api/players/{id} ----------

/** A full row of the `players` table. */
export interface PlayerMeta {
  player_id: string;
  display_name: string;
  name: string;
  full_name: string;
  unique_name: string | null;
  cricinfo_id: string | null;
  country: string | null;
  playing_role: string | null;
  batting_hand: string | null;
  bowling_style_raw: string | null;
  bowling_category: string | null;
  bowling_type: string | null;
  first_season: number | null;
  last_season: number | null;
  matches_played: number;
  total_runs: number;
  total_balls_faced: number;
  total_wickets: number;
  total_balls_bowled: number;
}

export interface BattingSummary {
  innings: number;
  runs: number;
  balls: number;
  dismissals: number;
  fours: number;
  sixes: number;
  dots: number;
  average: Num;
  strike_rate: Num;
  boundary_pct: Num;
  dot_pct: Num;
  balls_per_dismissal: Num;
}

export interface BowlingSummary {
  innings: number;
  balls: number;
  overs: number;
  runs_conceded: number;
  wickets: number;
  fours: number;
  sixes: number;
  dots: number;
  average: Num;
  economy: Num;
  /** Balls per wicket. */
  strike_rate: Num;
  dot_pct: Num;
  boundary_pct: Num;
}

/** `overall` is the career; `filtered` is null unless a filter is set. Either can be null for a player who never batted/bowled. */
export interface SummaryBlock<T> {
  overall: T | null;
  filtered: T | null;
}

/**
 * One split row. Batting rows carry batting aggregates; bowling rows carry
 * bowling aggregates with `runs` set equal to `runs_conceded`. Both carry
 * `dismissals_or_wickets` so a table can render either role.
 */
export interface PeerSplitRates {
  peer_sr?: Num;
  peer_econ?: Num;
  peer_delta?: Num;
  peer_bpd?: Num;
  peer_bpw?: Num;
  peer_covered_balls?: number;
}

export interface SplitStatRow extends PeerSplitRates {
  role: Role;
  matches: number;
  innings?: number;
  runs: number;
  balls: number;
  dismissals_or_wickets: number;
  dismissals?: number;
  wickets?: number;
  runs_conceded?: number;
  overs?: number;
  fours?: number;
  sixes?: number;
  dots?: number;
  average?: Num;
  strike_rate?: Num;
  economy?: Num;
  boundary_pct?: Num;
  dot_pct?: Num;
  balls_per_dismissal?: Num;
}

export interface GroundSplitRow extends SplitStatRow {
  venue_canonical: string;
}
export interface BowlingTypeSplitRow extends SplitStatRow {
  bowling_category: string;
  bowling_type: string;
}
export interface InningsSplitRow extends SplitStatRow {
  innings_num: InningsNum;
}
export interface PhaseSplitRow extends SplitStatRow {
  phase: Phase;
}

export interface SeasonSplitRow {
  league_sr?: Num;
  league_econ?: Num;
  peer_bpd?: Num;
  peer_bpw?: Num;
  season: number;
  innings: number | null;
  runs: number | null;
  balls: number | null;
  dismissals: number | null;
  average: Num;
  strike_rate: Num;
  boundary_pct: Num;
  bowling_innings: number | null;
  bowling_balls: number | null;
  overs: Num;
  runs_conceded: number | null;
  wickets: number | null;
  economy: Num;
  bowling_average: Num;
  bowling_strike_rate: Num;
}

/** A head-to-head row; stats are always from the batter's side of the contest. */
export interface MatchupRow {
  role: Role;
  batter_id: string;
  bowler_id: string;
  opponent_id: string;
  opponent_name: string;
  display_name?: string;
  opponent_display_name?: string;
  bowler_name?: string;
  bowler_short_name?: string;
  batter_name?: string;
  batter_short_name?: string;
  bowling_type?: string | null;
  bowling_category?: string | null;
  batting_hand?: string | null;
  innings?: number;
  runs: number;
  balls: number;
  dismissals: number;
  fours?: number;
  sixes?: number;
  dots?: number;
  average: Num;
  strike_rate: Num;
  dot_pct: Num;
  boundary_pct: Num;
  balls_per_dismissal?: Num;
}

export interface TopMatchups {
  bowlers_faced: MatchupRow[];
  batters_bowled_to: MatchupRow[];
}

export interface PlayerSplits {
  by_ground: GroundSplitRow[];
  by_bowling_type: BowlingTypeSplitRow[];
  bowling_category_peers?: Record<string, PeerSplitRates>;
  by_innings: InningsSplitRow[];
  by_phase: PhaseSplitRow[];
  by_season: SeasonSplitRow[];
  top_matchups: TopMatchups;
}

export interface PlayerProfile {
  player: PlayerMeta;
  filters: Record<string, unknown>;
  batting_summary: SummaryBlock<BattingSummary>;
  bowling_summary: SummaryBlock<BowlingSummary>;
  splits: PlayerSplits;
}

// ---------- GET /api/grounds ----------

export interface GroundRow {
  venue_canonical: string;
  city: string | null;
  matches: number;
  first_season: number | null;
  last_season: number | null;
  avg_first_innings: Num;
  avg_second_innings: Num;
  avg_first_innings_score: Num;
  avg_second_innings_score: Num;
  chase_win_pct: Num;
  bat_first_win_pct: Num;
  toss_field_pct: Num;
  toss_winner_win_pct: Num;
  highest_first_innings: Num;
  pace_economy: Num;
  pace_strike_rate: Num;
  pace_wicket_share: Num;
  spin_economy: Num;
  spin_vs_pace_did_rpo?: Num;
  spin_strike_rate: Num;
  spin_wicket_share: Num;
  /** Runs per over across the selected era. */
  overall_rpo: Num;
  /** Ground RPO minus the league RPO of the same seasons (weighted by balls hosted). */
  rpo_vs_league: Num;
  /** Same delta over the Impact Sub era (2023–26) regardless of the selected era. */
  recent_rpo_vs_league: Num;
}

/** Era filter for the grounds endpoints. */
export type GroundEra = "all" | "pre_impact" | "impact_sub";

export interface GroundListResponse {
  total: number;
  grounds: GroundRow[];
}

// ---------- GET /api/grounds/{venue} ----------

export interface GroundSeasonPoint {
  season: number;
  matches: number;
  avg_first_innings_score: Num;
  avg_second_innings_score: Num;
  chase_win_pct: Num;
  run_rate: Num;
  league_avg_first_innings: Num;
  first_innings_vs_league: Num;
  league_rpo: Num;
  rpo_vs_league: Num;
  pace_econ: Num;
  spin_econ: Num;
  era_tag: "Pre-Impact Sub" | "Impact Sub Era";
}

export interface GroundEraBlock {
  seasons: string;
  matches: number;
  avg_first_innings: Num;
  chase_win_pct: Num;
  overall_rpo: Num;
  league_rpo: Num;
  rpo_vs_league: Num;
  pace_econ: Num;
  spin_econ: Num;
}

export interface GroundEraComparison {
  pre_impact: GroundEraBlock | null;
  impact_sub: GroundEraBlock | null;
  rpo_shift: Num;
  relative_pitch_shift: Num;
}

export interface GroundPhasePoint {
  phase: Phase;
  innings: number;
  innings_count: number;
  balls: number;
  runs: number;
  wickets: number;
  run_rate: Num;
  avg_runs: Num;
  wickets_per_match: Num;
  boundary_pct: Num;
  dot_pct: Num;
}

export interface GroundPaceSpin {
  bowling_category: string;
  balls: number;
  overs: number;
  runs: number;
  wickets: number;
  economy: Num;
  strike_rate: Num;
  average: Num;
  dot_pct: Num;
  boundary_pct: Num;
  share_of_overs_pct: Num;
  wicket_share_pct: Num;
}

export interface GroundTopPlayer {
  display_name?: string;
  player_id: string;
  full_name: string;
  name: string;
  matches: number;
  batting_hand?: string | null;
  bowling_type?: string | null;
  bowling_category?: string | null;
  innings?: number;
  runs?: number;
  balls?: number;
  dismissals?: number;
  wickets?: number;
  runs_conceded?: number;
  overs?: number;
  average?: Num;
  strike_rate?: Num;
  economy?: Num;
  boundary_pct?: Num;
  dot_pct?: Num;
}

export interface GroundDetail extends GroundRow {
  ground: GroundRow;
  summary: GroundRow;
  highest_total: { runs: number; team: string; season: number; match_id: string } | null;
  min_balls_for_leaders: number;
  season_trend: GroundSeasonPoint[];
  phase_breakdown: GroundPhasePoint[];
  phase_scoring: GroundPhasePoint[];
  pace_vs_spin: GroundPaceSpin[];
  top_batters: GroundTopPlayer[];
  top_bowlers: GroundTopPlayer[];
  era_comparison: GroundEraComparison;
}

// ---------- GET /api/matchups ----------

export type AdvantageLabel =
  | "Strong Batter Edge"
  | "Slight Batter Edge"
  | "Even Contest"
  | "Slight Bowler Edge"
  | "Strong Bowler Edge";
export type SampleReliability = "High" | "Medium" | "Low" | "Prior Only";

export type MatchupPhase = Phase | "All";
export type MatchupInnings = InningsNum | "Both";

export interface MatchupParams {
  batter_id: string;
  bowler_id?: string;
  bowling_type?: string;
  venue_canonical?: string;
  phase?: MatchupPhase;
  innings?: MatchupInnings;
}

/** Rates per ball: `dismissal_prob` is 0..1; `strike_rate`, `boundary_pct`, `dot_pct` are already per 100 balls. */
export interface MatchupBaseline {
  strike_rate: Num;
  dismissal_prob: Num;
  boundary_pct: Num;
  dot_pct: Num;
}

export interface MatchupPredicted {
  expected_runs_per_ball: number;
  expected_strike_rate: number;
  expected_strike_rate_ci: [number, number];
  /** 0..1 */
  dismissal_prob_per_ball: number;
  expected_balls_per_dismissal: number;
  /** 0..1 */
  boundary_prob: number;
  /** 0..1 */
  dot_prob: number;
  advantage_label: AdvantageLabel;
  advantage_score: number;
  sample_reliability: SampleReliability;
  shrinkage_weight: number;
}

export interface MatchupHistorical {
  balls: number;
  runs: number;
  dismissals: number;
  strike_rate: Num;
  average: Num;
  /** Per 100 balls. */
  dot_pct: Num;
  /** Per 100 balls. */
  boundary_pct: Num;
  fours?: number;
  sixes?: number;
}

/** Head-to-head aggregate rows (batting aggregates from the batter's side). */
export interface MatchupBreakdownRow {
  phase?: Phase;
  venue_canonical?: string;
  innings_num?: InningsNum;
  innings: number;
  runs: number;
  balls: number;
  dismissals: number;
  fours: number;
  sixes: number;
  dots: number;
  average: Num;
  strike_rate: Num;
  boundary_pct: Num;
  dot_pct: Num;
  balls_per_dismissal: Num;
}

export interface MatchupResponse {
  batter: { player_id: string; display_name?: string; full_name: string; name?: string; batting_hand: string | null };
  opponent: { type: "bowler" | "bowling_type"; id: string | null; display_name?: string | null; label: string; bowling_type: string | null; bowling_category?: string | null };
  context: { venue_canonical: string | null; phase: MatchupPhase | null; innings: MatchupInnings | null };
  observed_filtered: MatchupBreakdownRow;
  observed_career: MatchupBreakdownRow;
  historical: MatchupHistorical;
  /** Null when the matchup model isn't trained (`model_status: "unavailable"`). */
  predicted: MatchupPredicted | null;
  /** Same phase and innings, all bowlers at the venue context. Missing when the model is unavailable. */
  context_baseline?: MatchupBaseline;
  league_baseline: MatchupBaseline;
  model_status: "ok" | "unavailable";
  model_error: string | null;
  head_to_head: MatchupBreakdownRow;
  head_to_head_in_context: MatchupBreakdownRow;
  by_phase: MatchupBreakdownRow[];
  by_ground: MatchupBreakdownRow[];
  by_innings: MatchupBreakdownRow[];
  breakdown: { by_phase: MatchupBreakdownRow[]; by_ground: MatchupBreakdownRow[]; by_innings: MatchupBreakdownRow[] };
}

// ---------- POST /api/fact-check ----------

export type Verdict = "CONFIRMED" | "PARTIALLY TRUE" | "BUSTED" | "UNPROVEN" | "SMALL SAMPLE";
export type Confidence = "High" | "Medium" | "Low";
export type ClaimType =
  | "player_vs_bowling_type"
  | "player_at_ground"
  | "player_in_phase"
  | "player_innings_split"
  | "ground_chasing_bias"
  | "ground_toss_impact"
  | "ground_pace_vs_spin"
  | "ground_scoring"
  | "batting_hand_vs_bowling_type"
  | "bowler_in_phase"
  | "batter_vs_bowler"
  | "player_comparison"
  | "era_scoring_shift"
  | "player_clutch_wpa"
  | "playoff_performance"
  | "franchise_performance"
  | "player_pacing"
  | "player_form_shift"
  | "left_right_partnership";

export interface ClaimMetric {
  label: string;
  actual: Num;
  baseline: Num;
  delta: Num;
  unit: string;
  relative_delta_pct?: Num;
}

export interface ClaimChartPoint {
  label: string;
  value: Num;
  baseline: Num;
  sample: number;
  highlight: boolean;
}

export interface ClaimLens {
  label: string;
  primary: ClaimMetric;
  secondary: ClaimMetric | null;
  sample: number;
  total_n: number;
  covered_n: number;
  sample_unit: string;
  z_score: Num;
  p_value: Num;
  secondary_p_value?: Num;
  note: string;
  is_verdict_basis: boolean;
}

export interface ClaimContext {
  title: string;
  subtitle: string;
  cells: {
    label: string;
    sample: number;
    total_n: number;
    actual: Num;
    peer: Num;
    delta: Num;
    unit: string;
    good_when: "lower" | "higher";
    secondary_label: string;
    secondary_actual: Num;
    secondary_peer: Num;
    dismissals: number;
    small_sample: boolean;
  }[];
  subtype_chips?: { label: string; delta: number; unit: string; sample: number; small_sample: boolean }[];
}

export type JevAnswer = { name: string; label: string } & (
  | { type: "noul"; noul: number }
  | { type: "choice"; choice: string; confidence: number; probabilities: Record<string, number> }
  | { type: "score"; score: number; confidence: number }
);

export interface JevDecision {
  source: "jev" | "rules";
  reason: string;
  cache_hit: boolean;
  schema_version: "jev-v2";
  model_requested: string;
  model_returned: string | null;
  elapsed_ms: number;
  question_count: number;
  token_usage: Record<string, unknown> | null;
  applied_fields: string[];
  answers: JevAnswer[];
  router?: "jev" | "deterministic";
  rule_claim_type?: ClaimType | null;
  resolved_claim_type?: ClaimType | null;
}

interface JevAlternative {
  value: string;
  label: string;
  prob: number;
}

export interface JevChip {
  key: string;
  label: string;
  value: string | number | boolean | string[] | null;
  confidence: number | null;
  uncertain: boolean;
  alternatives: JevAlternative[];
}

export type JevDestination =
  | "entity_player" | "entity_team" | "entity_ground" | "compare" | "statsguru" | "fact_check"
  | "moneyball_board" | "moneyball_twins" | "moneyball_roster" | "moneyball_auction"
  | "simulator_match" | "simulator_season" | "matches" | "matchup" | "war_room" | "unsupported";

export interface JevEntities {
  players: { player_id: string; display_name: string; full_name: string; match_text: string }[];
  teams: string[];
  grounds: string[];
  team: string | null;
  opposition: string | null;
  exact_entity: "players" | "teams" | "grounds" | null;
  phase: string | null;
  bowling_type: string | null;
  bowling_category: string | null;
  batter_hand: string | null;
  innings: InningsNum | null;
  stage: string | null;
  result: string | null;
  season_from: number | null;
  season_to: number | null;
  over_from: number | null;
  over_to: number | null;
  min_balls: number | null;
  min_innings: number | null;
  max_cr: number | null;
  nationality: "india" | "overseas" | null;
  role: MoneyballRole | null;
  max_age: number | null;
}

export interface JevRouteResponse {
  status: "resolved" | "clarify" | "unsupported";
  destination: JevDestination;
  route_tab: string;
  route_rest: string[];
  route_query: Record<string, string>;
  target_hash: string;
  summary: string;
  chips: JevChip[];
  alternatives: (JevAlternative & { destination: JevDestination; target_hash: string })[];
  entities: JevEntities;
  decision: JevDecision;
}

export interface JevStatsguruResponse {
  status: "resolved" | "clarify";
  params: StatsguruParams;
  chips: JevChip[];
  unresolved: string[];
  target_hash: string;
  decision: JevDecision;
}

export type JevScenarioAction =
  | "roster_swap" | "find_twins" | "shortlist" | "season_whatif" | "match_sim" | "impact_sub" | "unsupported";

export interface JevScenarioResponse {
  status: "resolved" | "clarify" | "unsupported";
  action: JevScenarioAction;
  squad_season?: string;
  draft: {
    strategy?: "win_now" | "future_3yr" | "budget_value" | "balanced";
    team?: string;
    teams?: string[];
    ground?: string;
    player_id?: string;
    remove_player_id?: string;
    add_player_id?: string;
    role?: MoneyballRole;
    phase?: string;
    bowling_type?: string;
    bowling_category?: string;
    nationality?: "india" | "overseas";
    max_cr?: number;
    max_age?: number;
    season_from?: number;
    season_to?: number;
    squad_season?: string;
  };
  chips: JevChip[];
  unresolved: string[];
  target_hash: string;
  decision: JevDecision;
}

export interface JevTranscriptTriageResponse {
  input_segments: number;
  lines: { index: number; text: string; is_testable: boolean; is_sarcastic: boolean }[];
  decision: JevDecision;
}

export interface LeaderboardRow {
  rank: number;
  id: string;
  label: string;
  secondary_label: string | null;
  value: number;
  runs: number;
  balls: number;
  wickets_or_outs: number;
  average: Num;
  strike_rate: Num;
  economy: Num;
  matches: number;
  link_tab: "players" | "teams" | "grounds";
  link_id: string;
}

export interface LeaderboardAnswer {
  subject_type: "batter" | "bowler" | "team" | "ground";
  metric_key: string;
  metric_label: string;
  unit: string;
  min_sample: number;
  sample_unit: "balls" | "matches";
  sample_options: number[];
  total_qualified: number;
  baseline_value: Num;
  baseline_label: string;
  high_volume_leader?: (LeaderboardRow & { min_sample: number }) | null;
  rows: LeaderboardRow[];
  statsguru_query?: Record<string, string | number> | null;
  compare_ids?: string[] | null;
  compare_query?: Omit<CompareParams, "ids"> | null;
}

export interface FactCheckResult {
  verdict_line?: string;
  comparator_label?: string | null;
  comparison_lenses?: ClaimLens[];
  context_breakdown?: ClaimContext | null;
  verdict_reason?: string;
  claim: string;
  unmatched?: boolean;
  unsupported_filter?: string;
  applied_filters?: Array<{ label: string; value: string }>;
  decision?: JevDecision;
  parsed_intent: {
    /** "unsupported" when the claim matched no testable pattern (then metrics/statistics are null). */
    claim_type: ClaimType | "unsupported" | "leaderboard";
    entities: {
      player?: string | null;
      bowling_type?: string | null;
      ground?: string | null;
      phase?: string | null;
      innings?: number | null;
      batter_role?: string | null;
      bowler_role?: string | null;
      batter_country?: string | null;
      bowler_country?: string | null;
      [key: string]: unknown;
    };
    hypothesis: "negative" | "positive" | "null";
    /** Which parser classified the claim: TypeSafe's Jev model or the keyword rules. */
    router?: "jev" | "deterministic";
    sarcastic?: boolean;
  };
  verdict: Verdict | "ANSWER";
  confidence: Confidence;
  headline: string;
  explanation: string;
  primary_metric: ClaimMetric | null;
  secondary_metrics: ClaimMetric[];
  statistics: {
    sample_size: number;
    covered_n?: number;
    total_n?: number;
    sample_unit: string;
    p_value: Num;
    z_score: Num;
    ci_low: Num;
    ci_high: Num;
  } | null;
  comparison_chart: ClaimChartPoint[];
  chart_metric_label: string | null;
  /** Present (false) only on unsupported claims. */
  supported?: boolean;
  answer_kind?: "leaderboard";
  leaderboard?: LeaderboardAnswer;
  compare_ids?: string[];
}

export interface PlayerBrief {
  player_id: string;
  display_name: string;
  full_name: string;
  recent_bowl_balls: number;
  career_bowl_balls: number;
}

type WarHighlight = Pick<WarRow, "player_id" | "display_name" | "full_name" | "archetype" | "value_tier" | "recent_fair_cr" |
  "recent_war_per_season" | "season_war_series">;
export interface MoneyballHighlightsResponse {
  top_war: WarHighlight[];
  bargains: WarHighlight[];
}

export interface FactCheckRequest {
  claim: string;
  min_balls?: number;
}

export interface WarRoomState {
  match_id: string;
  innings: InningsNum;
  over: number;
  over_start: number;
  runs: number;
  wickets: number;
  target: number | null;
  legal_balls_bowled: number;
  legal_balls_remaining: number;
  venue_canonical: string;
  season: number;
  date: string;
  batting_team: string;
  bowling_team: string;
  real_result_summary: string;
  striker_id: string;
  non_striker_id: string;
  dismissed_ids: string[];
  batting_xi: string[];
  batting_match_player_ids: string[];
  bowling_xi: string[];
  available_batter_ids: string[];
  previous_over_bowler_id: string | null;
  actual_over_bowler_id: string;
  bowlers: { player_id: string; legal_balls_used: number; overs_left: number; eligible_this_over: boolean; ineligible_reason: string | null }[];
  players: Record<string, { display_name: string }>;
  simulation_supported: boolean;
  simulation_unavailable_reason: string | null;
}

// ---------- GET /api/matches/recent ----------

export interface RecentMatch {
  match_id: string;
  season: number;
  date: string;
  venue_canonical: string;
  city: string | null;
  team1: string;
  team2: string;
  toss_winner: string | null;
  toss_decision: string | null;
  winner: string | null;
  result_type: string | null;
  result_margin: number | null;
  player_of_match: string | null;
  innings1_team: string | null;
  innings1_runs: number | null;
  innings1_wickets: number | null;
  innings2_team: string | null;
  innings2_runs: number | null;
  innings2_wickets: number | null;
  is_super_over: boolean;
  balls_remaining: number | null;
  is_final: boolean;
  closeness_score: Num;
  is_thriller: boolean;
  tag: string | null;
}

export interface RecentMatchesParams {
  limit?: number;
  season?: number;
  close_only?: boolean;
}

export interface RecentMatchesResponse {
  total: number;
  matches: RecentMatch[];
}

// ---------- GET /api/matches/{id}/win-curve ----------

export interface WinCurvePoint {
  innings: InningsNum;
  over: number;
  team: string;
  runs: number;
  wickets: number;
  /** 0..1 */
  team1_win_prob: number;
  key_events: string[];
}

export interface WinCurve {
  super_over: boolean;
  super_over_summary: string | null;
  match_id: string;
  season: number;
  date: string;
  venue_canonical: string;
  team1: string;
  team2: string;
  toss_winner: string | null;
  toss_decision: string | null;
  winner: string | null;
  result_type: string | null;
  result_margin: number | null;
  player_of_match: string | null;
  innings1_team: string | null;
  /** e.g. "182/5" */
  innings1_score: string | null;
  innings2_team: string | null;
  innings2_score: string | null;
  target: number | null;
  venue_par_score: Num;
  points: WinCurvePoint[];
}

// ---------- POST /api/models/win-prob ----------

export interface WinProbRequest {
  innings: InningsNum;
  /** Cricket notation: the digit after the decimal is balls (0-5). */
  over: number;
  runs: number;
  wickets: number;
  venue_canonical: string;
  /** Required when innings is 2; ignored for innings 1. */
  target: number | null;
}

export interface WinProbResponse {
  /** 0..1 */
  batting_win_prob: number;
  /** 0..1 */
  bowling_win_prob: number;
  venue_par_score: number;
  expected_final_score: Num;
  required_run_rate: Num;
  current_run_rate: Num;
  /** Innings 2 only. */
  runs_required?: number;
  balls_remaining?: number;
  target?: number;
}

// ---------- GET /api/models/metrics ----------

export interface CalibrationBin {
  bin: number;
  lower: number;
  upper: number;
  /** 0..1, null for an empty bin. */
  mean_predicted: Num;
  /** 0..1, null for an empty bin. */
  actual_win_rate: Num;
  count: number;
}

export interface WinProbMetrics {
  train_seasons?: number[];
  test_seasons?: number[];
  sample_counts?: Record<string, number>;
  innings1_auc?: number;
  innings1_brier?: number;
  innings2_auc?: number;
  innings2_brier?: number;
  innings1_calibration_bins?: CalibrationBin[];
  innings2_calibration_bins?: CalibrationBin[];
  calibration_bins?: CalibrationBin[];
  baseline_brier_coin_flip?: number;
  final_model_fit_seasons?: number[];
  era_par_score_now?: number;
}

export interface MatchupScoreBlock {
  runs_rmse: number;
  runs_mae: number;
  dismissal_logloss: number;
  boundary_logloss: number;
  dot_logloss: number;
}

export interface MatchupMetrics {
  train_seasons?: number[];
  test_seasons?: number[];
  test_balls?: number;
  train_balls?: number;
  league_baseline?: MatchupScoreBlock;
  context_only?: MatchupScoreBlock;
  empirical_bayes?: MatchupScoreBlock;
  model?: MatchupScoreBlock;
  improvement_vs_league_pct?: Partial<MatchupScoreBlock>;
  stacker_fit_seasons?: number[];
  /** Strike-rate error per batter-vs-bowling-type pair with 60+ test balls. */
  pair_level_sr_mae?: { pairs_with_60_plus_balls: number; model: number; context_only: number };
}

/**
 * data/models/metrics.json is written by `models.train_all`. It nests each
 * model's metrics under its name; older single-model files are flat.
 * `api.modelMetrics` normalises both into this shape.
 */
export interface ModelMetrics {
  win_probability: WinProbMetrics | null;
  matchup: MatchupMetrics | null;
}

// ---------- GET /api/impact/leaderboard ----------

export type ImpactSort = "total_wpa" | "clutch_wpa" | "raa" | "true_sr_delta" | "true_econ_delta" | "impact_rating";

export interface ImpactLeaderboardParams {
  role: Role;
  sort: ImpactSort;
  min_balls?: number;
  season_from?: number;
  season_to?: number;
  limit?: number;
}

export interface ImpactBattingRow {
  display_name?: string;
  player_id: string;
  full_name: string;
  name: string;
  batting_hand: string | null;
  matches: number;
  innings: number;
  runs: number;
  balls: number;
  raw_sr: Num;
  expected_sr: Num;
  /** Actual SR minus context-expected SR; positive is good. */
  true_sr_delta: Num;
  batting_raa: Num;
  /** Sum of win probability added, 0..1 scale per match. */
  total_wpa: Num;
  clutch_wpa: Num;
  wpa_per_match: Num;
  /** Percentile 0..100 among qualified players; null below the 250-ball bar. */
  impact_rating: Num;
}

export interface ImpactBowlingRow {
  display_name?: string;
  player_id: string;
  full_name: string;
  name: string;
  bowling_type: string | null;
  bowling_category: string | null;
  matches: number;
  innings: number;
  balls: number;
  runs_conceded: number;
  wickets: number;
  raw_econ: Num;
  expected_econ: Num;
  /** Actual economy minus context-expected economy; negative is good. */
  true_econ_delta: Num;
  bowling_raa: Num;
  total_wpa: Num;
  clutch_wpa: Num;
  wpa_per_match: Num;
  impact_rating: Num;
}

export type ImpactRow = ImpactBattingRow | ImpactBowlingRow;

export interface ImpactLeaderboardResponse {
  role: Role;
  sort: ImpactSort;
  min_balls: number;
  players: ImpactRow[];
}

// ---------- GET /api/impact/player/{id} ----------

export interface ImpactSeasonPoint {
  season: number;
  batting_runs: number | null;
  batting_balls: number | null;
  batting_raa: Num;
  batting_wpa: Num;
  true_sr_delta: Num;
  bowling_wickets: number | null;
  bowling_raa: Num;
  bowling_wpa: Num;
  true_econ_delta: Num;
}

export interface ClutchPerformance {
  match_id: string;
  date: string;
  season: number;
  venue_canonical: string;
  opponent: string;
  role: Role;
  summary: string;
  wpa_added: number;
  clutch_wpa: number;
  team_won: boolean;
}

export interface PlayerImpact {
  display_name?: string;
  player_id: string;
  full_name: string;
  batting: (ImpactBattingRow & { dismissals?: number; average?: Num; fours?: number; sixes?: number }) | null;
  bowling: (ImpactBowlingRow & { dots?: number; extras_per_ball?: Num }) | null;
  season_trend: ImpactSeasonPoint[];
  top_clutch_performances: ClutchPerformance[];
}

// ---------- GET /api/impact/eras ----------

export interface EraSeason {
  season: number;
  matches: number;
  avg_first_innings: Num;
  overall_rpo: Num;
  powerplay_rpo: Num;
  middle_rpo: Num;
  death_rpo: Num;
  boundary_pct: Num;
  six_rate_per_100: Num;
  chase_win_pct: Num;
  dot_pct: Num;
  runs_per_wicket: Num;
}

// ---------- POST /api/tactics/recommend-bowler ----------

export interface RecommendBowlerRequest {
  bowler_overs_left?: Record<string, number>;
  last_bowler_id?: string | null;
  striker_id: string;
  non_striker_id: string | null;
  /** 1-11 ids. */
  bowler_ids: string[];
  venue_canonical: string;
  innings: InningsNum;
  /** Cricket notation, 0-20. */
  over: number;
  runs: number;
  /** 0-9. */
  wickets: number;
  /** Required when innings is 2. */
  target: number | null;
}

export interface TacticsPerson {
  display_name?: string;
  player_id: string;
  full_name: string;
  batting_hand: string | null;
}

export interface BowlerRecommendation {
  /** 0..1: wicket probability on a single delivery. */
  wicket_prob_per_ball: number;
  display_name?: string;
  rank: number;
  bowler_id: string;
  full_name: string;
  bowling_type: string | null;
  bowling_category: string | null;
  expected_over_runs: number;
  /** 0..1: chance of at least one wicket in the over. */
  expected_wicket_prob: number;
  /** 0..1 */
  expected_bowling_win_prob_after: number;
  /** Change in bowling-side win probability over the over, 0..1 scale. */
  expected_wp_swing: number;
  historical_h2h_balls: number;
  historical_h2h_sr: Num;
  historical_h2h_dismissals: number;
  tactical_rationale: string;
}

export interface RecommendBowlerResponse {
  match_state: {
    innings: InningsNum;
    over: number;
    runs: number;
    wickets: number;
    target: number | null;
    venue_canonical: string;
    phase: Phase;
    balls_in_simulated_over: number;
    /** 0..1 */
    current_bowling_win_prob: number;
  };
  striker: TacticsPerson;
  non_striker: TacticsPerson | null;
  recommendations: BowlerRecommendation[];
}

// ---------------------------------------------------------------- Teams

/** One franchise row from `/api/teams`. Rates and percentages are null when the team has no qualifying balls or games. */
export interface TeamSummary {
  team: string;
  seasons_played: number;
  first_season: number | null;
  last_season: number | null;
  matches: number;
  wins: number;
  losses: number;
  ties: number;
  super_over_wins: number;
  no_results: number;
  win_pct: Num;
  chase_win_pct: Num;
  defend_win_pct: Num;
  toss_field_pct: Num;
  avg_first_innings: Num;
  batting_rpo: Num;
  bowling_econ: Num;
  powerplay_rpo: Num;
  middle_rpo: Num;
  death_rpo: Num;
  powerplay_econ: Num;
  middle_econ: Num;
  death_econ: Num;
  pace_econ: Num;
  spin_econ: Num;
  finals: number;
  titles: number;
}

export interface TeamListResponse {
  total: number;
  teams: TeamSummary[];
}

export interface TeamSeasonPoint {
  season: number;
  matches: number;
  wins: number;
  win_pct: Num;
  batting_rpo: Num;
  bowling_econ: Num;
}

export interface TeamPhaseRow {
  phase: Phase;
  batting_rpo: Num;
  league_batting_rpo: Num;
  bowling_econ: Num;
  league_bowling_econ: Num;
}

export interface TeamAttackRow {
  bowling_category: "Pace" | "Spin";
  balls: number;
  overs: number;
  runs: number;
  wickets: number;
  economy: Num;
  strike_rate: Num;
  /** Share of the team's wickets taken by this category, in percent. */
  wicket_share: Num;
}

export interface HeadToHeadRow {
  opponent: string;
  matches: number;
  wins: number;
  losses: number;
  ties: number;
  no_results: number;
  win_pct: Num;
}

export interface TeamTopBatter {
  display_name?: string;
  player_id: string;
  full_name: string;
  innings: number;
  runs: number;
  balls: number;
  dismissals: number;
  average: Num;
  strike_rate: Num;
  fours: number;
  sixes: number;
}

export interface TeamTopBowler {
  display_name?: string;
  player_id: string;
  full_name: string;
  bowling_type: string | null;
  innings: number;
  wickets: number;
  balls: number;
  overs: number;
  runs_conceded: number;
  economy: Num;
  average: Num;
  strike_rate: Num;
}

export interface FranchiseRosterMetadata {
  squad_season: number;
  roster_context: string;
  purse_remaining_cr: number;
  slots_remaining: number;
  overseas_slots_remaining: number;
  retained_count: number;
  mentor: string | null;
  captain_id: string | null;
  notable_trades: string[];
  notable_releases: string[];
}

export interface TeamDetail extends Partial<{ [K in keyof FranchiseRosterMetadata]: FranchiseRosterMetadata[K] | null }> {
  summary: TeamSummary;
  current_squad_season: number | null;
  current_squad: {
    player_id: string;
    display_name: string;
    full_name: string;
    archetype: string | null;
    recent_fair_cr: Num;
    projected_3yr_war: Num;
    retention_charge_cr?: Num;
    is_overseas: boolean;
    is_keeper?: boolean;
    is_wicketkeeper: boolean;
    has_ipl_history?: boolean;
    primary_role: MoneyballRole;
    squad_status?: "XI" | "Reserve";
    captain?: boolean;
    last_season?: number | null;
  }[];
  season_trend: TeamSeasonPoint[];
  phase_profile: TeamPhaseRow[];
  bowling_attack: TeamAttackRow[];
  head_to_head: HeadToHeadRow[];
  top_batters: TeamTopBatter[];
  top_bowlers: TeamTopBowler[];
}

// ---------------------------------------------------------------- Player comparison

export type MvpSort = "mvp_points" | "mvp_per_match" | "total_raa" | "total_wpa" | "clutch_wpa";
export type MvpRole = "Batter" | "Bowler" | "All-rounder";
export type CompareRole = Role | "overall";

export interface MvpFormula {
  summary: string;
  description: string;
  bat_weight_wpa: number;
  bowl_weight_wpa: number;
  clutch_weight_wpa: number;
}

export interface MvpPoints {
  bat_pts: number;
  bowl_pts: number;
  clutch_pts: number;
  mvp_points: number;
}

export interface MvpValue extends MvpPoints {
  bat_raa: number;
  bowl_raa: number;
  total_raa: number;
  total_wpa: number;
  clutch_wpa: number;
}

export interface MvpPlayer extends MvpValue {
  rank: number;
  player_id: string;
  display_name: string;
  full_name: string;
  role_tag: MvpRole;
  matches: number;
  bat_balls: number;
  runs: number;
  bowl_balls: number;
  wickets: number;
  bat_wpa: number;
  bowl_wpa: number;
  mvp_per_match: number;
  is_season_mvp: boolean;
}

export interface MvpParams {
  season?: number;
  season_from?: number;
  season_to?: number;
  phase?: Phase;
  min_matches?: number;
  sort?: MvpSort;
  limit?: number;
  player_id?: string;
}

export interface MvpLeaderboard {
  season_from: number;
  season_to: number;
  phase: Phase | null;
  min_matches: number;
  formula: MvpFormula;
  leader: MvpPlayer | null;
  selected_player: MvpPlayer | null;
  spotlight_match_id: string | null;
  spotlight_finish_runs: number | null;
  players: MvpPlayer[];
}

export interface MatchMvpPlayer extends MvpValue {
  rank: number;
  player_id: string;
  display_name: string;
  team: string;
  team_won: boolean;
  role_in_match: MvpRole;
  bat_summary: string | null;
  bowl_summary: string | null;
  phases: (MvpPoints & { phase: Phase; raa: number; wpa: number })[];
}

interface MatchMvpPerformance {
  player_id: string;
  display_name: string;
  team: string;
  summary: string;
  raa: number;
  wpa: number;
  mvp_points: number;
}

export interface MatchImpact {
  match_id: string;
  season: number;
  team1: string;
  team2: string;
  winner: string | null;
  player_of_match: string | null;
  wpa_scored: boolean;
  formula: MvpFormula;
  top_batter: MatchMvpPerformance | null;
  top_bowler: MatchMvpPerformance | null;
  headline_insight: string;
  players: MatchMvpPlayer[];
}

export interface CompareParams {
  /** 2 to 4 distinct player ids. */
  ids: string[];
  role: CompareRole;
  ground?: string;
  bowling_type?: string;
  bowling_category?: string;
  innings?: InningsNum;
  phase?: Phase;
  season_from?: number;
  season_to?: number;
}

export interface RadarAxis {
  key: string;
  label: string;
  description: string;
}

/** How the 0-100 DNA percentiles were computed, so the page can say so. */
export interface DnaBasis {
  scope: string;
  qualify_balls: number;
  split_min_balls: number;
  qualify_matches: number;
  clutch_available: boolean;
}

export interface ArchetypeDetail {
  tag: string;
  basis: string | null;
  percentile: Num;
  reason: string;
}

export interface CompareBattingImpact {
  true_sr_delta: Num;
  raa: Num;
  total_wpa: Num;
  clutch_wpa: Num;
  impact_rating: Num;
}

export interface CompareBowlingImpact {
  true_econ_delta: Num;
  raa: Num;
  total_wpa: Num;
  clutch_wpa: Num;
  impact_rating: Num;
}

export interface CompareImpact {
  batting: CompareBattingImpact | null;
  bowling: CompareBowlingImpact | null;
}

export interface CompareSeasonPoint extends Partial<MvpValue> {
  season: number;
  runs: number;
  strike_rate: Num;
  wickets: number;
  economy: Num;
  league_sr?: Num;
  league_econ?: Num;
  league_mvp_avg?: Num;
}

type CompareMvp = Omit<MvpPlayer, "rank" | "player_id"> & { mvp_rank: Num; mvp_pool_size: number };

export interface ComparePlayer {
  player: PlayerMeta;
  batting_summary: BattingSummary | null;
  bowling_summary: BowlingSummary | null;
  /** Null when the impact model isn't trained. */
  impact: CompareImpact | null;
  mvp: CompareMvp | null;
  impact_by_phase: (MvpValue & { phase: Phase; bat_wpa: number; bowl_wpa: number })[];
  /** 0-100 percentile per radar axis key; null when the player lacks the balls to qualify on that axis. */
  dna: Record<string, Num>;
  dna_values: Record<string, Num>;
  dna_qualified: boolean;
  dna_balls: number;
  archetypes: string[];
  archetype_details: ArchetypeDetail[];
  by_phase: PhaseSplitRow[];
  /** Batting only; empty for bowling. */
  by_bowling_type: BowlingTypeSplitRow[];
  by_season: CompareSeasonPoint[];
}

export interface CompareResponse {
  role: CompareRole;
  season_from: number;
  season_to: number;
  phase: Phase | null;
  formula: MvpFormula | null;
  filters: Record<string, unknown>;
  dna_basis: DnaBasis;
  players: ComparePlayer[];
  radar_axes: RadarAxis[];
}

// ---------------------------------------------------------------- Batch fact-check

export type VerdictCounts = Record<Verdict, number>;

export type BatchFactCheckResult = FactCheckResult & {
  segment_index: number;
  segment_text: string;
  tested: boolean;
};

export interface BatchFactCheckResponse {
  input_segments: number;
  total_segments: number;
  tested_claims: number;
  skipped_segments: number;
  counts: VerdictCounts;
  decided_claims: number;
  /** Percent of decided claims that held up (Partially True counts half); null when nothing was decided. */
  accuracy_score: Num;
  /** Tested results first. */
  results: BatchFactCheckResult[];
  /** Lines with no testable claim (filler, crowd noise). */
  untested: string[];
  /** Testable lines dropped because the transcript went over `max_claims`. */
  segments_over_cap: string[];
  max_claims: number;
  triage?: JevTranscriptTriageResponse["lines"];
  decision?: JevDecision;
}

// ---------- GET /api/pacing/leaderboard, /api/pacing/player/{id} ----------

export type KimberQuadrant = "Elite Destroyer" | "Power Hitter" | "Strike Rotator" | "Anchor / Accumulator" | "Below Par";
export type PacingSort = "true_sr_delta" | "true_avg_delta" | "true_boundary_delta" | "true_dot_delta" | "nbsr" | "sr_b1_10" | "settling_jump_sr";

export interface PacingLeaderboardParams {
  sort?: PacingSort;
  quadrant?: KimberQuadrant | null;
  min_balls?: number;
  limit?: number;
}

export interface PacingBucket {
  bucket: "1-10" | "11-20" | "21-30" | "31+";
  balls: number;
  runs: number;
  dismissals: number;
  sr: Num;
  expected_sr: Num;
  true_sr_delta: Num;
  boundary_pct: Num;
  dot_pct: Num;
  dismissal_pct: Num;
}

/** One batter's context-adjusted pacing row (models/ball_simulator.py `_pacing_table`). Deltas are actual minus expected. */
export interface PacingRow {
  display_name?: string;
  player_id: string;
  full_name: string;
  name: string;
  batting_hand: string | null;
  innings: number;
  balls: number;
  runs: number;
  dismissals: number;
  raw_sr: Num;
  expected_sr: Num;
  true_sr_delta: Num;
  raw_avg: Num;
  expected_avg: Num;
  true_avg_delta: Num;
  raw_boundary_pct: Num;
  expected_boundary_pct: Num;
  true_boundary_delta: Num;
  raw_dot_pct: Num;
  expected_dot_pct: Num;
  true_dot_delta: Num;
  nbsr: Num;
  balls_per_boundary: Num;
  kimber_quadrant: KimberQuadrant;
  median_entry_over: Num;
  pct_pp_entries: Num;
  pct_mid_entries: Num;
  pct_death_entries: Num;
  sr_b1_10: Num;
  true_sr_b1_10: Num;
  balls_b1_10: number;
  sr_b11_20: Num;
  true_sr_b11_20: Num;
  balls_b11_20: number;
  sr_b21_30: Num;
  true_sr_b21_30: Num;
  balls_b21_30: number;
  sr_b31_plus: Num;
  true_sr_b31_plus: Num;
  balls_b31_plus: number;
  settling_jump_sr: Num;
  buckets_json: string;
}

export interface PacingLeaderboardResponse {
  sort: PacingSort;
  quadrant: KimberQuadrant | null;
  min_balls: number;
  total: number;
  players: PacingRow[];
}

export interface PlayerPacing extends PacingRow {
  buckets: PacingBucket[];
  entry_point_profile: {
    median_entry_over: Num;
    pct_pp_entries: Num;
    pct_mid_entries: Num;
    pct_death_entries: Num;
  };
}

// ---------- /api/simulator/* ----------

export type SimulationEra = "impact_sub" | "pre_impact_sub" | "all_time";
export type SimulationSide = "team1" | "team2";
export type SimulationBattingOrder = SimulationSide | "random";
export type SimulationSides<T> = Record<SimulationSide, T>;

export interface SimulatorPreset {
  id: string;
  name: string;
  venue_canonical: string;
  team1_name: string;
  team1_batters: string[];
  team1_bowlers: string[];
  team2_name: string;
  team2_batters: string[];
  team2_bowlers: string[];
}

export interface SimulatorPresetsResponse {
  presets: SimulatorPreset[];
}

export interface SimulateMatchdayRequest {
  team1_name: string;
  /** 7–11 player ids in batting order. */
  team1_batters: string[];
  /** 5–7 player ids. */
  team1_bowlers: string[];
  team2_name: string;
  team2_batters: string[];
  team2_bowlers: string[];
  venue_canonical: string;
  era?: SimulationEra;
  seed?: number;
  batting_first?: SimulationBattingOrder;
  bowling_plan_ids?: Partial<SimulationSides<string[]>> | null;
}

export interface SimulateMatchRequest extends SimulateMatchdayRequest {
  /** 100–5000. */
  n_sims?: number;
}

export interface BattingProjection {
  display_name?: string;
  player_id: string;
  full_name: string;
  avg_runs: number;
  avg_balls: number;
  projected_sr: Num;
  /** 0..1 */
  prob_30_plus: number;
  /** 0..1 */
  prob_50_plus: number;
  projected_fours: number;
  projected_sixes: number;
  boundary_pct: Num;
  dismissal_prob: number;
}

export interface BowlingProjection {
  display_name?: string;
  player_id: string;
  full_name: string;
  overs: number;
  avg_runs: number;
  avg_wickets: number;
  projected_econ: Num;
  p_2plus_wickets: number;
  p_3plus_wickets: number;
  dot_pct: Num;
}

export interface TeamProjection {
  name: string;
  /** 0..1 */
  win_prob: number;
  avg_score: number;
  avg_wickets: number;
  p10_score: number;
  p25_score: number;
  median_score: number;
  p75_score: number;
  p90_score: number;
  batting_projections: BattingProjection[];
  bowling_projections: BowlingProjection[];
}

export interface ScoreHistogramBin {
  bin_label: string;
  bin_start: number;
  /** 0..100 */
  team1_pct: number;
  team2_pct: number;
}

export interface OverProgressionPoint {
  over: number;
  team1_avg_runs: number;
  team1_p25: number;
  team1_p75: number;
  team2_avg_runs: number;
  team2_p25: number;
  team2_p75: number;
  team1_p10?: number;
  team1_p50?: number;
  team1_p90?: number;
  team1_mean?: number;
  team1_active_frac?: number;
  team2_p10?: number;
  team2_p50?: number;
  team2_p90?: number;
  team2_mean?: number;
  team2_active_frac?: number;
}

export interface PlayerWinImpact {
  display_name?: string;
  player_id: string;
  full_name: string;
  team: "team1" | "team2";
  role: "batting" | "bowling";
  win_correlation: number;
}

export interface SimulatorTeamStats {
  avg_score: number;
  avg_run_rate: Num;
  avg_wickets: number;
  avg_fours: number;
  avg_sixes: number;
  avg_boundaries: number;
  dot_pct: Num;
  avg_extras: number;
  target_limited: boolean;
}

export type SimulatorPhase = "powerplay" | "middle" | "death";

export interface SimulatorPhaseTeamStats {
  avg_runs: number;
  avg_wickets: number;
  rpo: Num;
  reach_pct: number;
}

export interface SimulatorPhaseStats extends SimulationSides<SimulatorPhaseTeamStats> {
  eligible_sims: number;
  team1_outscored_pct: Num;
  team2_outscored_pct: Num;
  tied_pct: Num;
}

export type CloseFinishMetric = "narrow_defense_pct" | "narrow_chase_pct" | "tie_pct" | "blowout_pct";

export interface SimulatorCloseFinishes extends Record<CloseFinishMetric, number> {
  definitions: Record<CloseFinishMetric, string>;
}

export interface MatchOrderSplits {
  team1_bat_first_win_prob: number;
  team2_bat_first_win_prob: number;
  n_team1_bat_first: number;
  n_team2_bat_first: number;
}

export interface SimulateMatchResponse {
  venue_canonical: string;
  n_sims: number;
  seed: number;
  era: SimulationEra;
  team1: TeamProjection;
  team2: TeamProjection;
  /** 0..1 */
  tie_prob: number;
  score_histogram: ScoreHistogramBin[];
  over_progression: OverProgressionPoint[];
  player_win_impact?: PlayerWinImpact[];
  /** Full name of each side's bowler for every scheduled over. */
  bowling_plans: SimulationSides<string[]>;
  resolved_plan_ids: SimulationSides<string[]>;
  team_stats: SimulationSides<SimulatorTeamStats>;
  phase_stats: Record<SimulatorPhase, SimulatorPhaseStats>;
  close_finishes: SimulatorCloseFinishes;
  order_splits?: MatchOrderSplits;
  runtime_ms: number;
}

export interface MatchdayToss {
  winner: SimulationSide;
  decision: "bat" | "bowl";
}

export interface MatchdayResult {
  winner: SimulationSide | "tie";
  winner_name: string | null;
  margin_text: string;
  team1_score_str: string;
  team2_score_str: string;
  margin_type: "runs" | "wickets" | "tie" | "super_over";
}

export interface MatchdayPlayerRating {
  display_name?: string;
  player_id: string;
  full_name: string;
  rating: Num;
  /** Combined batting and bowling win probability added. */
  wpa: Num;
}

export interface MatchdayBattingLine extends MatchdayPlayerRating {
  runs: number;
  balls: number;
  fours: number;
  sixes: number;
  sr: Num;
  out: boolean;
  did_bat: boolean;
  dismissal_text: string;
  batting_wpa: Num;
}

export interface MatchdayBowlingLine extends MatchdayPlayerRating {
  overs_str: string;
  balls: number;
  deliveries_bowled: number;
  maidens: number;
  runs: number;
  wickets: number;
  econ: Num;
  dots: number;
  bowling_wpa: Num;
}

export interface MatchdayScorecard {
  batting: MatchdayBattingLine[];
  bowling: MatchdayBowlingLine[];
  extras: number;
  total_runs: number;
  wickets: number;
  legal_balls: number;
  overs_str: string;
}

export interface MatchdayMomentumPoint {
  innings: InningsNum;
  over: number;
  batting_team: SimulationSide;
  bowler_id: string;
  bowler_name: string;
  runs: number;
  wickets: number;
  score_after: number;
  wickets_after: number;
  team1_wp_before: number;
  team1_wp_after: number;
  team1_wp_swing: number;
}

export interface MatchdayTurningPoint extends MatchdayMomentumPoint {
  headline: string;
  note: string;
}

export interface MatchdayBall {
  ball_label: string;
  /** Byes and leg byes leave the batter on zero. See runs and extras for the team score. */
  outcome_chip: "·" | "1" | "2" | "3" | "4" | "6" | "W" | "Wd" | "Nb";
  commentary: string;
  batter_id: string;
  partner_id?: string;
  dismissed_player_id: string | null;
  legal: boolean;
  free_hit: boolean;
  runs: number;
  bat_runs: number;
  extras: number;
  bowler_wicket: boolean;
}

export interface MatchdayOver {
  innings: InningsNum;
  over: number;
  batting_team: SimulationSide;
  bowler_name: string;
  runs: number;
  wickets: number;
  score_str: string;
  balls: MatchdayBall[];
}

export interface MatchdayPlayerOfTheMatch {
  display_name?: string;
  player_id: string;
  full_name: string;
  team: SimulationSide;
  rating: number;
  wpa: number;
  summary_line: string;
  tied_with: Pick<MatchdayPlayerOfTheMatch, "player_id" | "display_name" | "full_name" | "team">[];
}

export interface MatchdayIdentity {
  seed: number;
  match_number: number;
  venue_canonical: string;
  era: SimulationEra;
  team1_name: string;
  team2_name: string;
}

export interface SimulateMatchdayResponse extends MatchdayIdentity {
  no_result: false;
  batting_first_team: SimulationSide;
  toss: MatchdayToss | null;
  result: MatchdayResult;
  scorecards: SimulationSides<MatchdayScorecard>;
  team_stats: SimulationSides<SimulatorTeamStats>;
  phase_stats: Record<SimulatorPhase, SimulatorPhaseStats>;
  close_finishes: SimulatorCloseFinishes;
  resolved_plan_ids: SimulationSides<string[]>;
  momentum: MatchdayMomentumPoint[];
  turning_points: MatchdayTurningPoint[];
  player_of_the_match: MatchdayPlayerOfTheMatch;
  overs: MatchdayOver[];
}

export interface EntryPointRequest {
  batter_id: string;
  venue_canonical: string;
  opposition_bowler_ids?: string[] | null;
  innings?: InningsNum;
  era?: SimulationEra;
  /** 100–3000. */
  n_sims?: number;
  seed?: number;
}

export interface EntryPointCurvePoint {
  entry_over: number;
  phase: Phase;
  expected_team_runs_added: number;
  runs_added_ci: [number, number];
  expected_batter_runs: number;
  expected_batter_balls: number;
  expected_batter_sr: Num;
  expected_boundary_pct: Num;
  /** 0..1 */
  dismissal_prob: number;
}

export interface EntryPointResponse {
  display_name?: string;
  player_id: string;
  full_name: string;
  venue_canonical: string;
  innings: InningsNum;
  n_sims: number;
  seed: number;
  era: SimulationEra;
  curve: EntryPointCurvePoint[];
  optimal_entry_over: number;
  optimal_window_label: string;
  insight: string;
}

// ============================================================ Wave 2B flagship engines

// ---------- POST /api/models/win-prob-player-aware ----------

export interface PlayerAwareWinProbRequest {
  innings: InningsNum;
  /** Cricket notation: the digit after the decimal is balls (0-5). */
  over: number;
  runs: number;
  wickets: number;
  venue_canonical: string;
  target?: number | null;
  striker_id?: string | null;
  non_striker_id?: string | null;
  remaining_batter_ids?: string[] | null;
  remaining_bowler_ids?: string[] | null;
  bowler_overs_left?: Record<string, number>;
  next_bowler_id?: string | null;
}

export interface ScenarioRequest extends WinProbRequest {
  striker_id: string;
  non_striker_id: string;
  next_batter_ids: string[];
  era?: SimulationEra;
  allow_shared_players?: boolean;
  n_sims?: number;
  seed?: number;
}

export interface ScenarioBall {
  ball_label: string;
  striker_name: string;
  bowler_name: string;
  outcome: "0" | "1" | "2" | "3" | "4" | "6" | "W" | "WD" | "NB";
  runs: number;
  is_wicket: boolean;
  is_legal: boolean;
  score_after: number;
  wickets_after: number;
  batting_win_prob_after: number;
  commentary: string;
}

export interface ScenarioOverResponse {
  n_sims: number;
  bowler_id: string;
  batting_win_prob_before: number;
  balls: ScenarioBall[];
  end_state: {
    over: number; runs: number; wickets: number; striker_id: string | null; non_striker_id: string | null;
    next_batter_ids: string[]; innings_complete: boolean; result_summary: string;
  };
  distribution: {
    mean_runs: number; median_runs: number; p10_runs: number; p90_runs: number;
    wicket_prob: number; dot_pct: number; boundary_pct: number; chase_completed_prob: number | null;
    mean_batting_wp_after: number; p10_batting_wp_after: number; p90_batting_wp_after: number;
    runs_histogram: { runs: number; count: number }[];
  };
}

export interface ScenarioInningsResponse {
  n_sims: number;
  chase_win_prob: number | null;
  mean_score: number; median_score: number; p10_score: number; p90_score: number;
  all_out_prob: number; mean_wickets: number;
  score_distribution: { score: number; count: number }[];
  sample_result_summary: string;
  quota_note: string | null;
  sample_overs: {
    over_num: number; bowler_id: string | null; bowler_name: string; runs: number; wickets: number;
    score_after: number; batting_wp_after: number; balls: ScenarioBall[];
  }[];
}

export interface PlayerSkillBat {
  display_name?: string;
  player_id: string;
  full_name: string;
  bat_skill: number;
}

export interface PlayerSkillBowl {
  display_name?: string;
  player_id: string;
  full_name: string;
  bowl_skill: number;
}

export interface PlayerAwareWinProbResponse extends WinProbResponse {
  /** 0..1, the context-only model (scoreboard + venue). */
  context_win_prob: number;
  /** 0..1, after the player-skill shift. Same value as `batting_win_prob`. */
  player_aware_win_prob: number;
  /** player_aware_win_prob minus context_win_prob, 0..1 scale. */
  player_skill_delta: number;
  skill_breakdown: {
    striker: PlayerSkillBat | null;
    non_striker: PlayerSkillBat | null;
    crease_batting_skill: number;
    remaining_batting_depth: number;
    remaining_bowling_strength: number;
    remaining_bowlers: PlayerSkillBowl[];
  };
}

// ---------- /api/bowling/* ----------

export type BowlerQuadrant = "All-Round Elite" | "Defensive Strangler" | "Strike Enforcer" | "Expensive / Below Par";

export type BowlerQuadrantSort =
  | "true_econ_delta"
  | "true_wicket_delta"
  | "true_dot_delta"
  | "partner_wicket_lift"
  | "overall_partner_lift"
  | "spell_fade_econ"
  | "balls"
  | "wickets";

export interface BowlerQuadrantParams {
  sort?: BowlerQuadrantSort;
  quadrant?: BowlerQuadrant;
  bowling_category?: "Pace" | "Spin";
  min_balls?: number;
  limit?: number;
}

export interface SpellOver {
  bowler_over_num: number;
  balls: number;
  runs_conceded: number;
  wickets: number;
  economy: Num;
  wicket_rate_per_24: Num;
  dot_pct: Num;
  expected_econ: Num;
  true_econ_delta: Num;
}

export interface BowlerAnalyticsRow {
  display_name?: string;
  player_id: string;
  full_name: string | null;
  name: string | null;
  bowling_type: string | null;
  bowling_category: string | null;
  country: string | null;
  balls: number;
  runs_conceded: number;
  wickets: number;
  dots: number;
  expected_runs: number;
  expected_wickets: number;
  expected_dots: number;
  matches: number;
  innings: number;
  raw_econ: Num;
  expected_econ: Num;
  /** Runs per over vs par; negative = cheaper than par. */
  true_econ_delta: Num;
  raw_sr: Num;
  expected_sr: Num;
  true_sr_delta: Num;
  wicket_rate_per_24: Num;
  expected_wicket_rate_per_24: Num;
  /** Wickets per 4 overs vs par; positive = more wickets. */
  true_wicket_delta: Num;
  raw_dot_pct: Num;
  expected_dot_pct: Num;
  true_dot_delta: Num;
  bowler_quadrant: BowlerQuadrant;
  /** Partner's next-over wickets vs phase mean, per 100 overs, after any over by this bowler. */
  overall_partner_lift: Num;
  overs_followed: number;
  /** Same, but only after this bowler's tight overs (6 runs or fewer). */
  partner_wicket_lift: Num;
  tight_overs_followed: number;
  spell_overs_json: string;
  econ_over_1: Num;
  econ_over_4: Num;
  /** Over-4 economy minus over-1 economy; positive = fades. */
  spell_fade_econ: Num;
}

export interface BowlerQuadrantsResponse {
  sort: string;
  quadrant: string | null;
  min_balls: number;
  total: number;
  bowlers: BowlerAnalyticsRow[];
}

export interface BowlerProfile extends BowlerAnalyticsRow {
  spell_overs: SpellOver[];
}

export interface HandRates {
  balls: number;
  sr: Num;
  boundary_pct: Num;
  dot_pct: Num;
  dismissal_rate_per_100: Num;
}

export interface LeftRightComparison {
  left_right: HandRates;
  same_hand: HandRates;
  rr: HandRates;
  ll: HandRates;
  matched_left_right_balls: number;
  matched_same_hand_balls: number;
  matched_left_right_sr: Num;
  /** Same-hand SR re-weighted to the left-right phase/season mix. */
  matched_baseline_sr: Num;
  delta_sr: Num;
  match_clusters: number;
  clustered_se: Num;
  p_value: Num;
}

export interface LeftRightSummary {
  overall: LeftRightComparison;
  by_phase: Record<string, LeftRightComparison>;
  by_bowling_category: Record<string, LeftRightComparison>;
  by_bowling_type: Record<string, LeftRightComparison>;
  by_era: Record<string, LeftRightComparison>;
}

// ---------- /api/moneyball/* ----------

export type MoneyballSort =
  | "recent_fair_cr"
  | "fair_auction_cr"
  | "total_war"
  | "war_per_season"
  | "recent_war_per_season"
  | "batting_war"
  | "bowling_war"
  | "win_now_fair_cr"
  | "projected_3yr_war"
  | "value_score"
  | "trajectory_delta";
export type CareerStage = "Ascending" | "Prime" | "Veteran" | "Unknown";
export type MoneyballRole = "Batter" | "Bowler" | "All-Rounder";
export type MoneyballFormTrend = "Hot" | "Steady" | "Cold";
export type MoneyballTrajectory = MoneyballFormTrend | "Rising" | "Peak" | "Declining";
export type MoneyballAgePhase = "Rising" | "Prime" | "Veteran" | "Late Career" | "Unknown";

export interface MoneyballAvailability {
  retained_2027_team: string | null;
  in_2027_auction_pool: boolean;
  is_retired_2027: boolean;
}

export interface MoneyballPlayerDetails extends MoneyballAvailability {
  has_ipl_history?: boolean;
  display_name?: string;
  short_name?: string;
  age_phase?: MoneyballAgePhase | null;
  form_trend?: MoneyballFormTrend | null;
  war_lo?: number | null;
  war_hi?: number | null;
  fair_cr_lo?: number | null;
  fair_cr_hi?: number | null;
  is_keeper?: boolean;
  value_tier?: MoneyballValueTier;
  annual_forecast?: {
    season: number;
    expected_war: number;
    return_probability: number;
    expected_balls_if_returning: number;
  }[];
}
export type MoneyballValueTier = "Cornerstone" | "Core Starter" | "High-Value Bargain" | "Role Specialist" | "Depth";

export interface MoneyballWarParams {
  role?: MoneyballRole;
  nationality?: "all" | "india" | "overseas";
  sort?: MoneyballSort;
  active_since?: number;
  min_balls?: number;
  limit?: number;
  /** Career-stage filter; absent means every stage. */
  stage?: Exclude<CareerStage, "Unknown">;
  max_cr?: number;
  archetype?: string;
  tier?: MoneyballValueTier;
}

export interface WarRow extends MoneyballPlayerDetails {
  player_id: string;
  name: string | null;
  full_name: string;
  country: string;
  batting_hand: string | null;
  bowling_type: string | null;
  playing_role: string | null;
  first_season: number | null;
  last_season: number | null;
  matches: number | null;
  nationality_known: boolean;
  is_overseas: boolean;
  batting_balls: number;
  batting_raa: number;
  bowling_balls: number;
  bowling_raa: number;
  balls: number;
  primary_role: MoneyballRole;
  seasons_active: number;
  recent_seasons: number;
  batting_war: number;
  bowling_war: number;
  recent_batting_war: number;
  recent_bowling_balls?: number;
  recent_bowling_war: number;
  recent_balls: number;
  total_war: number;
  war_per_season: number;
  recent_war_per_season: number;
  specialty: string;
  scarcity_multiplier: number;
  /** Career-rate fair price, in crore rupees. */
  fair_auction_cr: number;
  /** Three-year, age-adjusted fair price in crore rupees. */
  recent_fair_cr: number;
  // Age-curve fields. Optional: older API builds omit them and the UI hides what is missing.
  age?: number | null;
  career_stage?: CareerStage;
  /** Aging-curve factor applied to the player's value (1.00 = no age adjustment). */
  age_curve_multiplier?: number;
  /** WAR projected over the next three seasons, aging included. */
  projected_3yr_war?: number;
  /** One-season price for a team buying for this year only, in crore rupees. */
  win_now_fair_cr?: number;
  archetype?: string;
  trajectory?: MoneyballTrajectory;
  trajectory_delta?: number;
  availability_factor?: number;
  season_war_series?: SeasonWarPoint[];
  war_percentile?: number;
  value_score?: number;
}

/** GET /api/moneyball/age-curves: relative output by age for each discipline. */
export interface MoneyballAgeCurves {
  ages: number[];
  batter: number[];
  pace: number[];
  spin: number[];
  /** Null when a discipline had too few seasons to fit; that curve is then flat at 1.0. */
  peak_ages: { batter: number | null; pace: number | null; spin: number | null };
  method: string;
}

export interface MoneyballWarResponse {
  sort: string;
  nationality: string;
  role: string | null;
  active_since: number | null;
  total: number;
  players: WarRow[];
}

export interface SquadReservePlayer {
  player_id: string;
  display_name: string;
  role: MoneyballRole;
  natural_batting_position: number;
  full_name?: string;
  is_keeper?: boolean;
  is_overseas?: boolean;
  has_ipl_history?: boolean;
}

type AuctionSquadMetadata = "purse_remaining_cr" | "slots_remaining" | "overseas_slots_remaining" | "retained_count";

export interface DefaultSquad extends Omit<FranchiseRosterMetadata, AuctionSquadMetadata> {
  purse_remaining_cr: number | null;
  slots_remaining: number | null;
  overseas_slots_remaining: number | null;
  retained_count: number | null;
  reserve_players: SquadReservePlayer[];
  team: string;
  home_venue: string;
  venue_canonical: string;
  xi_ids: string[];
  batting_order: string[];
  bowling_options: string[];
  reserves: string[];
  key_xi: (SquadReservePlayer & { full_name: string })[];
}

export interface MoneyballSquadsResponse {
  squads: Record<string, DefaultSquad>;
}

export interface SimulatorSquadsResponse extends MoneyballSquadsResponse {
  season: string;
  label: string;
  is_pre_auction: boolean;
  teams_count: number;
  available_seasons: string[];
}

export interface SquadGapsRequest {
  team_name: string;
  /** 7–11 distinct player ids. */
  current_xi_ids: string[];
  venue_canonical: string;
  budget_cr?: number;
  max_overseas_add?: number;
  role_filter?: MoneyballRole | null;
  limit?: number;
}

export interface SquadGap {
  dimension: string;
  gap: string;
  severity: number;
  venue_weight: number;
}

export interface AuctionTarget extends MoneyballAvailability {
  player_id: string;
  full_name: string;
  country: string;
  primary_role: MoneyballRole;
  specialty: string;
  is_overseas: boolean;
  marginal_wins_added: number;
  recent_war_per_season: number;
  fair_auction_cr: number;
  wins_per_10cr: number;
  fit_reason: string;
}

export interface SquadGapsResponse {
  team: string;
  venue_canonical: string;
  budget_cr: number;
  overseas_count: number;
  overseas_slots_available: number;
  detected_gaps: SquadGap[];
  recommendations: AuctionTarget[];
}

export interface SeasonWarPoint {
  season: number;
  war: number;
  balls: number;
}

export interface PlayerDna6 {
  pp_bat: number;
  middle_bat: number;
  death_bat: number;
  pp_bowl: number;
  middle_spin: number;
  death_bowl: number;
}

export interface RosterXiPlayer extends MoneyballPlayerDetails {
  player_id: string;
  full_name: string;
  country: string;
  is_overseas: boolean;
  primary_role: MoneyballRole;
  specialty: string;
  archetype: string;
  age: number | null;
  career_stage: CareerStage;
  trajectory: MoneyballTrajectory;
  recent_fair_cr: number;
  win_now_fair_cr: number;
  recent_war_per_season: number;
  projected_3yr_war: number;
  last_season: number | null;
  availability_factor: number;
  season_war_series: SeasonWarPoint[];
}

export interface TwinPlayer extends RosterXiPlayer {
  dna: PlayerDna6;
  similarity_pct: number;
  savings_cr: number;
  age_delta: number | null;
  shared_traits: string[];
  retained_war_pct?: number;
  phase_overlap_pct?: number;
  below_style_threshold?: boolean;
}

export interface AggregateBundle {
  players: RosterXiPlayer[];
  total_cost_cr: number;
  savings_cr: number;
  slots_used: number;
  overseas_added: number;
  phase_coverage: { pp: number; middle: number; death: number };
  combined_war: number;
  war_retained_pct: number;
  label: string;
}

export interface MoneyballTwinsParams {
  max_cr?: number;
  limit?: number;
  cheaper_only?: boolean;
  domestic_only?: boolean;
}

export interface MoneyballTwinsResponse {
  target: RosterXiPlayer & { dna: PlayerDna6 };
  target_qualified: boolean;
  twins: TwinPlayer[];
  style_twins: TwinPlayer[];
  cheaper_replacements: TwinPlayer[];
  aggregate_bundles: AggregateBundle[];
  domestic_aggregate_bundle?: AggregateBundle;
}

export interface RosterReplacementConstraints {
  remove_player_id?: string;
  max_cr?: number;
  nationality?: "india" | "overseas";
  role?: MoneyballRole;
  specialty?: "powerplay" | "middle" | "death";
  lens: "1yr" | "3yr";
}

export interface RosterEvalRequest {
  team_name: string;
  xi_ids: string[];
  venue_canonical: string;
  cap_cr?: number;
  /** Defaults to the lowest-WAR player in a full XI. Omit to add to an incomplete XI. */
  swap_slot_player_id?: string | null;
  impact_sub_id?: string | null;
  replacement?: RosterReplacementConstraints;
  limit?: number;
}

export interface RosterBalanceDim {
  dimension: keyof PlayerDna6;
  label: string;
  short_label: string;
  team_score: number;
  league_median: number;
  percentile: number;
  gap_severity: number;
  venue_weight: number;
  status: "strength" | "average" | "gap";
}

export interface RosterProjection {
  projected_wins: number;
  baseline_wins: number;
  wins_delta: number;
  playoff_prob: number | null;
  baseline_playoff_prob: number;
  playoff_prob_delta: number | null;
  title_prob: number | null;
  baseline_title_prob: number;
  title_prob_delta: number | null;
  xi_total_war: number;
  baseline_xi_war: number;
  is_provisional?: boolean;
}

export interface RosterSwapCandidate extends Omit<RosterXiPlayer, "season_war_series"> {
  marginal_wins_added: number;
  projected_wins_if_swapped: number;
  playoff_prob_delta_if_swapped: number | null;
  net_cap_delta_cr: number;
  fit_reason: string;
}

export interface RosterValidity {
  has_keeper: boolean;
  has_20_overs: boolean;
  bowling_options_count: number;
  overseas_compliant: boolean;
  cap_compliant: boolean;
}

export interface RosterEvalResponse {
  team: string;
  venue_canonical: string;
  xi_spend_cr: number;
  cap_cr: number;
  xi_cap_target_cr: number;
  remaining_cap_cr: number;
  overseas_count: number;
  overseas_limit: number;
  cap_compliant: boolean;
  overseas_compliant: boolean;
  swap_slot_player_id: string | null;
  validity: RosterValidity;
  impact_sub_id: string | null;
  impact_sub_player?: RosterXiPlayer | null;
  post_sub_xi_players: RosterXiPlayer[] | null;
  xi_players: RosterXiPlayer[];
  balance_matrix: RosterBalanceDim[];
  projection: RosterProjection;
  detected_gaps: SquadGap[];
  suggested_swaps: RosterSwapCandidate[];
}

export type AuctionSet =
  | "Marquee" | "Powerplay Batters" | "Middle & Finishers" | "Fast Bowlers" | "Spinners" | "All-Rounders" | "Reserve Players";

export interface AuctionPlayer {
  player_id: string;
  has_ipl_history?: boolean;
  display_name: string;
  short_name: string;
  country: string;
  is_overseas: boolean;
  primary_role: MoneyballRole;
  lineup_role: MoneyballRole;
  natural_batting_position: number;
  recent_batting_war: number;
  archetype: string;
  age: number | null;
  age_phase: MoneyballAgePhase | null;
  form_trend: MoneyballFormTrend | null;
  fair_cr: number;
  win_now_cr: number;
  recent_war: number;
  projected_3yr_war: number;
  is_keeper: boolean;
  bowling_overs_cap: number;
  dna: PlayerDna6;
}

export interface AuctionLot extends AuctionPlayer {
  set_name: AuctionSet;
  base_price_cr: number;
  released_by: string | null;
}

export interface AuctionFranchisePreset extends FranchiseRosterMetadata {
  team: string;
  short_name: string;
  home_venue: string;
  color: string;
  retained_core: (AuctionPlayer & { retention_charge_cr: number })[];
  key_xi_ids: string[];
  remaining_purse_cr: number;
  cap_adjustment_cr: number;
  overseas_count: number;
  gap_weights: PlayerDna6;
}

export interface AuctionPoolResponse {
  squad_season: number;
  roster_context: string;
  purse_cr: number;
  xi_target_cr: number;
  overseas_limit: number;
  squad_overseas_limit: number;
  squad_target: number;
  reserve_price_cr: number;
  increment_ladder: { up_to_cr: number | null; increment_cr: number }[];
  franchises: AuctionFranchisePreset[];
  lots: AuctionLot[];
  reserve_lots: AuctionLot[];
}

// ---------- /api/teams/power-tiers ----------

export type TeamPowerTierEra = "impact_sub" | "all_time";
export type TeamPowerTier = "Contender" | "Explosive Batting" | "Bowling Fortress" | "Rebuilding";
export type TeamPowerTierMode = "season" | "cycle" | "era";
export type TeamPowerTierPhase = "overall" | "powerplay" | "middle" | "death";

export interface TeamPowerTierCycle {
  key: string;
  label: string;
  season_from: number;
  season_to: number;
}

export interface TeamPowerTierRow {
  team: string;
  short_name: string;
  matches: number;
  wins: number;
  win_pct: number | null;
  color: string;
  batting_rpo: number;
  bowling_econ: number;
  net_rpo: number;
  batting_rating: number;
  bowling_rating: number;
  powerplay_rpo: number | null;
  powerplay_econ: number | null;
  middle_rpo: number | null;
  middle_econ: number | null;
  death_rpo: number | null;
  death_econ: number | null;
  tier: TeamPowerTier;
  is_champion?: boolean;
  prev_net_rpo?: number | null;
  yoy_net_rpo_delta?: number | null;
  yoy_delta_by_phase?: Record<TeamPowerTierPhase, number | null>;
}

export interface TeamPowerTiersResponse {
  era: TeamPowerTierEra;
  total: number;
  league_avg_rpo: number | null;
  league_avg_econ: number | null;
  teams: TeamPowerTierRow[];
  mode?: TeamPowerTierMode;
  window_label?: string;
  season?: number | null;
  cycle?: string | null;
  season_from?: number;
  season_to?: number;
  available_seasons?: number[];
  cycles?: TeamPowerTierCycle[];
  champion?: string | null;
}

// ---------- /api/tactics/impact-sub* ----------

export interface ImpactSubHistoryRow {
  wins_without_sub?: number;
  decided_without_sub_matches?: number;
  win_rate_without_sub?: Num;
  decided_with_sub_matches?: number;
  team: string;
  matches_2023_26: number;
  impact_sub_matches: number;
  inferred_impact_sub_matches: number;
  /** 0..100 */
  usage_pct: Num;
  batter_sub_pct: Num;
  bowler_sub_pct: Num;
  win_pct_with_sub: Num;
  win_pct_without_sub: Num;
  avg_sub_runs: number;
  avg_sub_wickets: number;
  most_used_subs: { player_id: string; display_name?: string; full_name: string; matches: number }[];
}

export interface ImpactSubRequest {
  allow_shared_players?: boolean;
  bowling_team_xi?: string[];
  batting_captain_id?: string | null;
  bowling_captain_id?: string | null;
  innings: InningsNum;
  over: number;
  runs: number;
  wickets: number;
  venue_canonical: string;
  target?: number | null;
  /** 7–11 ids in batting order. */
  batting_team_batters: string[];
  /** 5–11 ids. */
  bowling_team_bowlers: string[];
  /** Legacy shared list, used when no side-specific list is supplied (1–15 ids). */
  sub_candidates?: string[];
  /** Up to 15 reserves for each side. */
  batting_sub_candidates?: string[];
  bowling_sub_candidates?: string[];
  side?: "batting" | "bowling" | "auto";
  era?: SimulationEra;
  n_sims?: number;
  seed?: number;
}

export interface ImpactSubRecommendation {
  baseline_win_prob: number;
  with_sub_win_prob: number;
  delta_wp: number;
  sim_baseline_wp: number;
  sim_with_sub_wp: number;
  sim_delta_wp: number;
  natural_batting_position: number;
  simulated_batting_position: number | null;
  display_name?: string;
  player_id: string;
  full_name: string;
  side: "batting" | "bowling";
  sub_role: MoneyballRole;
  replaced_player_id: string | null;
  /** 0..1 for the side the sub plays for. */
  expected_win_prob: number;
  wp_gain_vs_no_sub: number;
  projected_impact_runs_or_wkts: number;
  tactical_rationale: string;
}

export interface ImpactSubResponse {
  baseline_win_prob: number;
  with_sub_win_prob: number;
  delta_wp: number;
  sim_baseline_wp: number;
  side: "batting" | "bowling" | "auto";
  venue_canonical: string;
  innings: InningsNum;
  over: number;
  runs: number;
  wickets: number;
  target: number | null;
  era: SimulationEra;
  n_sims: number;
  seed: number;
  no_sub_win_prob: number;
  no_sub_win_prob_by_side: { batting: number; bowling: number };
  recommendations: ImpactSubRecommendation[];
  ineligible_candidates: { player_id: string; reason: string }[];
  recommended_player_id: string | null;
  runtime_ms: number;
}

// ---------- POST /api/simulator/season ----------

export type SeasonOverride = { team: string } & (
  | { remove_player_id: string; replacement_player_id?: string | null; custom_xi_ids?: never }
  | { custom_xi_ids: string[]; remove_player_id?: never; replacement_player_id?: never }
);

export type SeasonOverrideApplied = { team: string } & (
  | { remove_player_id: string; replacement_player_id: string; removed_player_name: string; replacement_player_name: string; replacement_from_reserves: boolean }
  | { custom_xi_ids: string[] }
);

export type SeasonPlayoffSlot = "q1" | "eliminator" | "q2" | "final";
export type SeasonStage = "League" | "Qualifier 1" | "Eliminator" | "Qualifier 2" | "Final";

export interface SeasonBracketProbability {
  team: string;
  /** Probability of reaching the round or winning the title, from 0 to 1. */
  prob: number;
}

export interface SimulateSeasonRequest {
  squad_season?: string;
  /** 100–2000. */
  n_seasons?: number;
  era?: SimulationEra;
  seed?: number;
  overrides?: SeasonOverride | null;
}

export interface SeasonStanding {
  team: string;
  home_venue: string;
  avg_wins: number;
  avg_points: number;
  avg_nrr: number;
  /** All 0..1. */
  playoff_prob: number;
  top2_prob: number;
  final_prob: number;
  title_prob: number;
  key_xi: { player_id: string; full_name: string; role: string }[];
}

export interface SeasonDelta {
  team: string;
  title_prob_delta: number;
  playoff_prob_delta: number;
  top2_prob_delta: number;
  avg_wins_delta: number;
}

export interface SimulateSeasonResponse {
  n_seasons: number;
  era: SimulationEra;
  seed: number;
  league_matches: number;
  playoff_matches: number;
  overrides_applied: SeasonOverrideApplied | null;
  standings: SeasonStanding[];
  position_probs: Record<string, number[]>;
  bracket_odds: Record<SeasonPlayoffSlot | "champion", SeasonBracketProbability[]>;
  baseline_comparison?: SeasonDelta[];
  runtime_ms: number;
}

export interface SeasonSaveInitRequest {
  squad_season?: string;
  seed?: number;
  era?: SimulationEra;
  overrides?: SeasonOverride | null;
  user_team?: string | null;
}

export interface SeasonSaveAdvanceRequest {
  save: SeasonSave;
  count?: number;
  until_user_fixture?: boolean;
  focus_team?: string;
}

export interface SeasonSaveFixtureRequest {
  save: SeasonSave;
  fixture_index: number;
}

export type SeasonSaveForm = "W" | "L" | "T" | "NR";

export interface SeasonSaveStanding {
  team: string;
  P: number;
  W: number;
  L: number;
  T: number;
  NR: number;
  Pts: number;
  NRR: number;
  runs_for: number;
  runs_against: number;
  balls_for: number;
  balls_against: number;
  qualified: boolean;
  form: SeasonSaveForm[];
}

export interface SeasonSaveFixture {
  fixture_index: number;
  stage: SeasonStage;
  home: string | null;
  away: string | null;
  venue_canonical: string | null;
}

export interface SeasonSavePlayoff extends SeasonSaveFixture {
  winner: string | null;
  tiebreak: boolean;
}

export interface SeasonSaveCompletedFixture extends SeasonSaveFixture {
  home: string;
  away: string;
  venue: string | null;
  winner: string | null;
  margin_text: string;
  home_score: string | null;
  away_score: string | null;
  motm_name: string | null;
  motm_rating: Num;
  no_result: boolean;
  tiebreak: boolean;
}

export interface SeasonSaveAwardRank {
  avg_match_rating?: Num;
  display_name?: string;
  player_id: string;
  full_name: string;
  team: string;
  rank: number;
  joint_leader: boolean;
  avg_rating: Num;
}

export interface SeasonSaveOrangeCap extends SeasonSaveAwardRank {
  innings: number;
  runs: number;
  balls: number;
  sr: Num;
  fours: number;
  sixes: number;
  fifties: number;
}

export interface SeasonSavePurpleCap extends SeasonSaveAwardRank {
  economy?: Num;
  bowling_avg?: Num;
  innings: number;
  overs: string;
  wickets: number;
  runs_conceded: number;
  econ: Num;
  best_bowling: string;
}

export interface SeasonSaveMvp extends SeasonSaveAwardRank {
  mvp_score?: number;
  bowling_runs_saved?: number;
  economy?: Num;
  total_wpa: number;
  runs: number;
  wickets: number;
  matches: number;
}

export interface SeasonSaveTournamentPlayer {
  avg_match_rating?: Num;
  display_name?: string;
  player_id: string;
  full_name: string;
  team: string;
  role: string;
  avg_rating: number;
  is_keeper: boolean;
  is_overseas: boolean;
  can_bowl: boolean;
  batting_position: number;
}

export interface SeasonSavePlayerTotal extends Omit<SeasonSaveTournamentPlayer, "avg_rating" | "batting_position"> {
  matches: number;
  rating_sum: number;
  total_wpa: number;
  batting_innings: number;
  batting_slots: number;
  runs: number;
  balls_faced: number;
  fours: number;
  sixes: number;
  fifties: number;
  bowling_innings: number;
  balls_bowled: number;
  runs_conceded: number;
  wickets: number;
  best_wickets: number;
  best_runs: number;
}

export interface SeasonSaveAwards {
  orange_cap: SeasonSaveOrangeCap[];
  purple_cap: SeasonSavePurpleCap[];
  mvp: SeasonSaveMvp[];
  team_of_tournament: SeasonSaveTournamentPlayer[];
}

export interface SeasonSave {
  schema_version: 1;
  seed: number;
  era: SimulationEra;
  squad_season?: number;
  roster_context?: string;
  user_team: string | null;
  overrides_applied: SeasonOverrideApplied | null;
  next_fixture_index: number;
  fixtures: SeasonSaveFixture[];
  completed_fixtures: SeasonSaveCompletedFixture[];
  standings: SeasonSaveStanding[];
  playoffs: Record<SeasonPlayoffSlot, SeasonSavePlayoff>;
  awards: SeasonSaveAwards;
  player_totals: Record<string, SeasonSavePlayerTotal>;
  champion: string | null;
}

export interface SeasonSavePlayoffTiebreak {
  winner: SimulationSide;
  winner_name: string;
  method: "seeded_coin_flip" | "strength_weighted_super_over";
}

export interface SeasonSaveNoResult extends Omit<MatchdayIdentity, "venue_canonical"> {
  venue_canonical: string | null;
  no_result: true;
  batting_first_team: null;
  toss: null;
  result: {
    winner: "no_result";
    winner_name: null;
    margin_text: string;
    team1_score_str: null;
    team2_score_str: null;
    margin_type: "no_result";
  };
  scorecards: null;
  team_stats: null;
  phase_stats: null;
  close_finishes: null;
  resolved_plan_ids: null;
  player_of_the_match: null;
  momentum: [];
  overs: [];
  turning_points: [];
}

export type SeasonSaveFixtureResponse = {
  fixture_index: number;
  stage: SeasonStage;
} & (
  | SeasonSaveNoResult
  | (SimulateMatchdayResponse & { playoff_tiebreak?: SeasonSavePlayoffTiebreak })
);

export type Discipline = "batting" | "bowling" | "partnerships" | "team";
export interface StatsguruParams extends PlayerFilters {
  vs_bowler_id?: string;
  vs_batter_id?: string;
  left_arm_spin?: 1;
  decided_only?: 1;
  min_matches?: number;
  discipline?: Discipline;
  group_by?: string;
  player_id?: string;
  sort?: string;
  order?: "asc" | "desc";
  min_balls?: number;
  min_innings?: number;
  limit?: number;
}
export interface StatsguruPreset { id: string; title: string; description: string; params: StatsguruParams }
export type StatsRow = Record<string, string | number | boolean | null> & { display_name?: string | null };
export interface StatsguruResult {
  discipline: Discipline;
  group_by: string;
  sort: string;
  order: "asc" | "desc";
  filters: StatsguruParams;
  total_rows: number;
  rows: StatsRow[];
  summary: StatsRow;
  chart_hint: { type: "line" | "bar" | "none"; x_key: string; y_key: string; y_label: string };
}
export interface ArchiveParams {
  season?: number; season_from?: number; season_to?: number; team?: string; opponent?: string; ground?: string;
  search?: string; stage?: string; limit?: number; offset?: number;
}
export interface ArchiveMatch extends Omit<RecentMatch, "balls_remaining" | "is_final" | "closeness_score" | "is_thriller" | "tag"> {
  stage: string;
  is_playoff: boolean;
}
export interface MatchArchive { total: number; offset: number; limit: number; matches: ArchiveMatch[] }
interface ScorePlayer { player_id: string; display_name: string; full_name: string; runs: number; fours: number; sixes: number; dots: number }
export interface ScoreBatter extends ScorePlayer {
  balls: number; strike_rate: Num; dot_pct: Num; dismissal_text: string; not_out: boolean;
}
export interface ScoreBowler extends ScorePlayer {
  overs: string; wickets: number; maidens: number; economy: Num; wides: number; noballs: number;
}
export interface InningsTotal {
  innings_num: number; batting_team: string; bowling_team: string; runs: number;
  wickets: number; overs: string; legal_balls: number;
}
export interface ScoreInnings extends InningsTotal {
  run_rate: Num;
  extras: { total: number; wides: number; noballs: number; byes: number; legbyes: number; penalty: number; unclassified?: number };
  batting: ScoreBatter[];
  bowling: ScoreBowler[];
  fall_of_wickets: { wicket_num: number; score: number; batter_name: string; over: string }[];
  partnerships: { wicket_num: number; batter1_name: string; batter2_name: string; runs: number; balls: number; start_score: number; end_score: number }[];
  overs_summary: { over: number; runs: number; wickets: number; cumulative_runs: number; runs_before: number; wickets_before: number; wicket_batters: string[]; bowler_name: string }[];
  phases: { phase: string; runs: number; wickets: number; overs: string; run_rate: Num }[];
}
export interface MatchScorecard {
  match: ArchiveMatch & { result_text: string };
  innings: ScoreInnings[];
  worm: { over: number; inn1_runs: Num; inn2_runs: Num; inn1_over_runs: Num; inn2_over_runs: Num; inn1_wickets: Num; inn2_wickets: Num }[];
  has_super_over: boolean;
  super_over_summary?: InningsTotal[];
}
