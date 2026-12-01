# CreaseCheck — Architecture & Interface Contract

**CreaseCheck** is a unified IPL ball-by-ball analytics directory, search tool, statistical/ML modeling engine, and commentator claim fact-checker built on Cricsheet ball-by-ball IPL data (2008–present).

---

## 1. Repository Layout & Ownership

- `pipeline/` — ETL ingestion, cleaning, bowling-style enrichment, venue/team canonicalization, DuckDB + Parquet/CSV unified directory export.
- `data/`
  - `data/raw/` — Downloaded Cricsheet `ipl_json.zip`, `people.csv`, `player_meta.csv`.
  - `data/unified/` — Cleaned unified directory:
    - `ipl.duckdb` — Master DuckDB database containing `matches`, `players`, `deliveries`, and pre-aggregated views/tables.
    - `deliveries.parquet`, `matches.parquet`, `players.parquet`
    - `player_stats/` — Unified player stat splits exported as both `.parquet` and `.csv`:
      - `by_ground.parquet` / `by_ground.csv`
      - `by_bowling_type.parquet` / `by_bowling_type.csv`
      - `by_innings.parquet` / `by_innings.csv`
      - `by_phase.parquet` / `by_phase.csv`
      - `batter_vs_bowler.parquet` / `batter_vs_bowler.csv`
    - `manifest.json` — Dataset coverage & quality summary.
  - `data/models/` — Serialized trained ML models + `metrics.json`.
- `models/` — Statistical & ML models (`win_probability.py`, `matchup_model.py`, `claim_verifier.py`, `train_all.py`).
- `api/` — FastAPI backend (`main.py`, `db.py`, `schemas.py`) serving `http://127.0.0.1:8000`.
- `web/` — React + Vite + TypeScript + Tailwind + Recharts frontend serving `http://127.0.0.1:5173` (proxying `/api` to `:8000`).
- `tests/` — `test_pipeline.py`, `test_models.py`, `test_api.py`.

---

## 2. Unified Data Schema (`data/unified/ipl.duckdb` & Parquets)

### Table: `matches`
- `match_id` (VARCHAR, PK) — Cricsheet match ID (filename stem)
- `season` (INTEGER) — e.g. 2008..2026 (normalized from "2007/08" -> 2008, "2020/21" -> 2020, etc.)
- `date` (DATE)
- `venue_raw` (VARCHAR)
- `venue_canonical` (VARCHAR) — Canonicalized ground name (e.g., `"M. Chinnaswamy Stadium, Bengaluru"`, `"Wankhede Stadium, Mumbai"`, `"Eden Gardens, Kolkata"`, `"M. A. Chidambaram Stadium, Chennai"`, `"Arun Jaitley Stadium, Delhi"`, `"Narendra Modi Stadium, Ahmedabad"`, `"Rajiv Gandhi International Stadium, Hyderabad"`, `"Sawai Mansingh Stadium, Jaipur"`, `"Punjab Cricket Association IS Bindra Stadium, Mohali"`, `"BRSABV Ekana Cricket Stadium, Lucknow"`, `"Maharaja Yadavindra Singh International Cricket Stadium, Mullanpur"`, etc.)
- `city` (VARCHAR)
- `team1` (VARCHAR) — Canonical team name
- `team2` (VARCHAR) — Canonical team name
- `toss_winner` (VARCHAR)
- `toss_decision` (VARCHAR) — `"bat"` or `"field"`
- `winner` (VARCHAR, nullable for no-result)
- `result_type` (VARCHAR) — `"runs"`, `"wickets"`, `"tie"`, `"no result"`
- `result_margin` (INTEGER, nullable)
- `player_of_match` (VARCHAR, nullable)
- `innings1_team` (VARCHAR)
- `innings1_runs` (INTEGER)
- `innings1_wickets` (INTEGER)
- `innings2_team` (VARCHAR, nullable)
- `innings2_runs` (INTEGER, nullable)
- `innings2_wickets` (INTEGER, nullable)
- `is_super_over` (BOOLEAN)

### Table: `players`
- `player_id` (VARCHAR, PK) — Cricsheet `identifier`
- `name` (VARCHAR) — Cricsheet display name used in matches (e.g. `"V Kohli"`)
- `full_name` (VARCHAR) — Full name from `player_meta.csv` / `people.csv` (e.g. `"Virat Kohli"`), falls back to `name`
- `unique_name` (VARCHAR)
- `cricinfo_id` (VARCHAR, nullable)
- `country` (VARCHAR, nullable)
- `playing_role` (VARCHAR, nullable)
- `batting_hand` (VARCHAR) — `"Right-hand"`, `"Left-hand"`, `"Unknown"`
- `bowling_style_raw` (VARCHAR, nullable)
- `bowling_category` (VARCHAR) — `"Pace"`, `"Spin"`, `"Unknown"`
- `bowling_type` (VARCHAR) — One of:
  - `"Right-arm Pace"`
  - `"Left-arm Pace"`
  - `"Off-spin"`
  - `"Leg-spin"`
  - `"Left-arm Orthodox"`
  - `"Left-arm Wrist-spin"`
  - `"Unknown"`
- `first_season` (INTEGER)
- `last_season` (INTEGER)
- `matches_played` (INTEGER)
- `total_runs` (INTEGER)
- `total_balls_faced` (INTEGER)
- `total_wickets` (INTEGER)
- `total_balls_bowled` (INTEGER)

### Table: `deliveries`
Every ball bowled in IPL (excluding Super Overs from standard innings 1/2 by flagging `is_super_over = true` and `innings` in {1, 2, 3, 4}):
- `match_id` (VARCHAR)
- `season` (INTEGER)
- `date` (DATE)
- `venue_canonical` (VARCHAR)
- `innings` (INTEGER) — 1 or 2 (3+ for super overs)
- `is_super_over` (BOOLEAN)
- `over_num` (INTEGER) — 0-indexed (0..19)
- `ball_in_over` (INTEGER) — 1-indexed sequential delivery in over
- `legal_ball_num` (INTEGER) — 1..120 cumulative legal ball in innings
- `phase` (VARCHAR) — `"Powerplay"` (overs 0-5), `"Middle"` (overs 6-14), `"Death"` (overs 15-19)
- `batting_team` (VARCHAR) — Canonical team name
- `bowling_team` (VARCHAR) — Canonical team name
- `batter` (VARCHAR) — Cricsheet match name
- `batter_id` (VARCHAR) — Cricsheet identifier
- `batter_hand` (VARCHAR) — `"Right-hand"`, `"Left-hand"`, `"Unknown"`
- `non_striker` (VARCHAR)
- `non_striker_id` (VARCHAR)
- `bowler` (VARCHAR)
- `bowler_id` (VARCHAR)
- `bowling_category` (VARCHAR) — `"Pace"`, `"Spin"`, `"Unknown"`
- `bowling_type` (VARCHAR) — Canonical 7-way enum above
- `runs_batter` (INTEGER)
- `runs_extras` (INTEGER)
- `runs_total` (INTEGER)
- `runs_conceded` (INTEGER) — runs charged to the bowler: runs_batter plus the wides and no-balls as scored. Byes, leg byes and penalty runs are excluded, including byes run off a no-ball
- `extras_type` (VARCHAR, nullable) — `"wides"`, `"noballs"`, `"byes"`, `"legbyes"`, `"penalty"`, or NULL
- `is_wide` (BOOLEAN)
- `is_noball` (BOOLEAN)
- `is_legal_ball` (BOOLEAN) — NOT is_wide AND NOT is_noball
- `is_batter_ball` (BOOLEAN) — NOT is_wide (balls faced by batter)
- `is_four` (BOOLEAN) — runs_batter == 4
- `is_six` (BOOLEAN) — runs_batter == 6
- `is_dot` (BOOLEAN) — is_legal_ball AND runs_total == 0
- `is_wicket` (BOOLEAN)
- `is_bowler_wicket` (BOOLEAN) — wicket excluding run out, retired hurt, retired out, obstructing the field
- `wicket_kind` (VARCHAR, nullable)
- `player_out` (VARCHAR, nullable)
- `player_out_id` (VARCHAR, nullable)
- `team_runs_before` (INTEGER) — Score before this delivery
- `team_wickets_before` (INTEGER) — Wickets fallen before this delivery
- `target_runs` (INTEGER, nullable) — For innings 2, innings1_runs + 1 (or Duckworth-Lewis target from Cricsheet `target.runs`)
- `runs_required_before` (INTEGER, nullable) — For innings 2
- `balls_remaining_before` (INTEGER) — 120 - legal_balls_bowled_before
- `batting_team_won` (BOOLEAN, nullable) — True if batting_team == winner (NULL if no result / tie)

### Pre-Aggregated Tables in `ipl.duckdb` & `data/unified/player_stats/`
All exclude Super Overs (`is_super_over = FALSE` and `innings IN (1, 2)`):
1. `player_stats_by_ground` (`by_ground.parquet` / `.csv`):
   Columns: `player_id`, `full_name`, `name`, `role` (`"batting"` | `"bowling"`), `venue_canonical`, `matches`, `innings`, `runs`, `balls`, `dismissals_or_wickets`, `fours`, `sixes`, `dots`, `average`, `strike_rate`, `economy`, `boundary_pct`, `dot_pct`
2. `player_stats_by_bowling_type` (`by_bowling_type.parquet` / `.csv`):
   Batter splits vs each `bowling_category` & `bowling_type`:
   Columns: `player_id`, `full_name`, `name`, `bowling_category`, `bowling_type`, `innings`, `runs`, `balls`, `dismissals`, `fours`, `sixes`, `dots`, `average`, `strike_rate`, `boundary_pct`, `dot_pct`, `balls_per_dismissal`
3. `player_stats_by_innings` (`by_innings.parquet` / `.csv`):
   Columns: `player_id`, `full_name`, `name`, `role` (`"batting"` | `"bowling"`), `innings_num` (1 or 2), `matches`, `runs`, `balls`, `dismissals_or_wickets`, `fours`, `sixes`, `dots`, `average`, `strike_rate`, `economy`, `boundary_pct`, `dot_pct`
4. `player_stats_by_phase` (`by_phase.parquet` / `.csv`):
   Columns: `player_id`, `full_name`, `name`, `role` (`"batting"` | `"bowling"`), `phase`, `innings`, `runs`, `balls`, `dismissals_or_wickets`, `fours`, `sixes`, `dots`, `average`, `strike_rate`, `economy`, `boundary_pct`, `dot_pct`
5. `batter_vs_bowler` (`batter_vs_bowler.parquet` / `.csv`):
   Columns: `batter_id`, `batter_name`, `bowler_id`, `bowler_name`, `bowling_type`, `bowling_category`, `innings`, `runs`, `balls`, `dismissals`, `fours`, `sixes`, `dots`, `average`, `strike_rate`, `dot_pct`, `boundary_pct`

### `data/unified/manifest.json`
```json
{
  "generated_at": "ISO-8601",
  "total_matches": 1169,
  "total_deliveries": 278000,
  "seasons": [2008, ..., 2026],
  "total_players": 750,
  "total_grounds": 35,
  "bowling_style_delivery_coverage_pct": 98.5,
  "bowling_style_bowler_coverage_pct": 95.0,
  "batting_hand_delivery_coverage_pct": 98.5
}
```

---

## 3. Models Module Contract (`models/`)

All models load from `data/models/` (trained by `uv run python -m models.train_all`) and query `data/unified/ipl.duckdb`.

1. `models/win_probability.py`:
   - `class WinProbabilityModel`
   - `train(db_path: str, out_dir: str) -> dict` (returns evaluation metrics dict: `train_seasons`, `test_seasons`, `innings1_auc`, `innings1_brier`, `innings2_auc`, `innings2_brier`, `calibration_bins`)
     Uses match-weighted L2-regularized **Monotone I-Spline Logistic Regression** (`MonotoneSplineLogit`, solved deterministically via box-constrained L-BFGS-B) plus a smooth 2D monotone I-spline NNLS for `remaining_share(balls_remaining, wickets)`. Strictly convex with a unique global optimum, exact $C^2$ smoothness, guaranteed 0 monotonicity violations across the state space, and ~25–30× smaller WPA refit sensitivity than tree/isotonic models.
   - `load(model_dir: str) -> WinProbabilityModel`
   - `predict_state(innings: int, over: float, runs: int, wickets: int, venue_canonical: str, target: int | None = None) -> dict`:
     Returns `{ "batting_win_prob": float, "bowling_win_prob": float, "venue_par_score": float, "expected_final_score": float | None, "required_run_rate": float | None, "current_run_rate": float }`
   - `predict_match_curve(db_path: str, match_id: str) -> dict`:
     Returns match metadata + list of over-by-over points `[{ "innings": 1|2, "over": int, "team": str, "runs": int, "wickets": int, "team1_win_prob": float, "key_events": [str] }]`.

2. `models/matchup_model.py`:
   - `class MatchupPredictor`
   - `train(db_path: str, out_dir: str) -> dict` (trains Empirical Bayes + calibrated ML ball-outcome predictor for expected runs/ball, boundary prob, dot prob, dismissal prob; returns evaluation metrics)
   - `load(model_dir: str) -> MatchupPredictor`
   - `predict_matchup(batter_id: str, bowler_id: str | None = None, bowling_type: str | None = None, venue_canonical: str | None = None, phase: str = "Middle", innings: int = 1) -> dict`:
     Returns:
     ```json
     {
       "batter": { "player_id": "...", "full_name": "...", "batting_hand": "..." },
       "opponent": { "type": "bowler" | "bowling_type", "id": "...", "label": "...", "bowling_type": "..." },
       "context": { "venue_canonical": "...", "phase": "...", "innings": 1 },
       "historical": { "balls": 45, "runs": 62, "dismissals": 2, "strike_rate": 137.8, "average": 31.0, "dot_pct": 33.3, "boundary_pct": 17.8 },
       "predicted": {
         "expected_runs_per_ball": 1.34,
         "expected_strike_rate": 134.0,
         "expected_strike_rate_ci": [118.2, 149.8],
         "dismissal_prob_per_ball": 0.048,
         "expected_balls_per_dismissal": 20.8,
         "boundary_prob": 0.172,
         "dot_prob": 0.341,
         "advantage_label": "Slight Batter Edge" | "Strong Batter Edge" | "Even Contest" | "Slight Bowler Edge" | "Strong Bowler Edge",
         "advantage_score": 0.24,
         "sample_reliability": "High" | "Medium" | "Low" | "Prior Only",
         "shrinkage_weight": 0.62
       },
       "league_baseline": { "strike_rate": 129.5, "dismissal_prob": 0.051, "boundary_pct": 16.4, "dot_pct": 36.2 }
     }
     ```

3. `models/claim_verifier.py`:
   - `class ClaimVerifier`
   - `verify_claim(claim_text: str) -> dict`
   - `get_featured_claims() -> list[dict]` (returns 8–10 iconic, freshly verified IPL commentator claims evaluated directly on the live dataset!)
   - Response schema for `verify_claim`:
     ```json
     {
       "claim": "Virat Kohli struggles against left-arm spin in the middle overs",
       "parsed_intent": {
         "claim_type": "player_vs_bowling_type" | "player_at_ground" | "player_in_phase" | "player_innings_split" | "ground_chasing_bias" | "ground_toss_impact" | "ground_pace_vs_spin" | "ground_scoring" | "batting_hand_vs_bowling_type" | "bowler_in_phase" | "batter_vs_bowler" | "era_scoring_shift" | "player_clutch_wpa" | "unsupported",
         "entities": { "player": "...", "bowling_type": "...", "ground": "...", "phase": "...", "innings": null },
         "hypothesis": "negative" | "positive" | "comparison"
       },
       "verdict": "CONFIRMED" | "PARTIALLY TRUE" | "BUSTED" | "UNPROVEN" | "SMALL SAMPLE",
       "confidence": "High" | "Medium" | "Low",
       "headline": "Short 1-sentence verdict summary backed by key numbers",
       "explanation": "2-3 sentence analytical breakdown citing exact stats, baseline, sample size, and p-value/z-score.",
       "primary_metric": { "label": "Strike Rate", "actual": 118.4, "baseline": 131.2, "delta": -12.8, "unit": "" },
       "secondary_metrics": [
         { "label": "Average", "actual": 34.5, "baseline": 28.4, "delta": 6.1, "unit": "" },
         { "label": "Dot Ball %", "actual": 39.2, "baseline": 34.8, "delta": 4.4, "unit": "%" },
         { "label": "Boundary %", "actual": 9.8, "baseline": 14.5, "delta": -4.7, "unit": "%" }
       ],
       "statistics": { "sample_size": 412, "sample_unit": "balls", "p_value": 0.004, "z_score": -2.85, "ci_low": 110.1, "ci_high": 126.7 },
       "comparison_chart": [
         { "label": "vs Left-arm Orthodox", "value": 118.4, "baseline": 131.2, "sample": 412, "highlight": true },
         { "label": "vs Leg-spin", "value": 134.2, "baseline": 131.2, "sample": 510, "highlight": false }
       ],
       "chart_metric_label": "Strike Rate"
     }
     ```

---

## 4. REST API Contract (`api/main.py` on `127.0.0.1:8000`)

All endpoints return JSON. CORS enabled for `http://localhost:5173` and `http://127.0.0.1:5173`.

- `GET /api/health` — `{ "status": "ok", "manifest": <manifest.json> }`
- `GET /api/meta/filters` — `{ "grounds": [str], "bowling_types": [str], "bowling_categories": [str], "phases": ["Powerplay","Middle","Death"], "seasons": [int], "teams": [str] }`
- `GET /api/search?q=<query>&limit=15` — Unified fuzzy search returning:
  `{ "players": [{ "player_id", "full_name", "name", "batting_hand", "bowling_type", "bowling_category", "total_runs", "total_wickets", "matches_played" }], "grounds": [{ "venue_canonical", "city", "matches" }], "teams": [str] }`
- `GET /api/players?role=batting|bowling&sort=runs|wickets|strike_rate|economy&min_balls=100&ground=&bowling_type=&bowling_category=&innings=&phase=&season_from=&season_to=&limit=50` — Leaderboard / filtered player directory
- `GET /api/players/{player_id}?ground=&bowling_type=&bowling_category=&innings=&phase=&season_from=&season_to=` — Full player profile:
  - `player` (metadata from `players` table)
  - `batting_summary` (overall + filtered stats: innings, runs, balls, dismissals, average, strike_rate, fours, sixes, boundary_pct, dot_pct)
  - `bowling_summary` (overall + filtered stats: innings, overs, runs_conceded, wickets, average, economy, strike_rate, dot_pct, boundary_pct)
  - `splits`:
    - `by_ground`: list of batting & bowling rows per ground
    - `by_bowling_type`: list of batter splits per `bowling_type` (with `bowling_category`)
    - `by_innings`: 1st vs 2nd innings (batting & bowling)
    - `by_phase`: Powerplay / Middle / Death (batting & bowling)
    - `by_season`: season-by-season trend (`season`, `runs`, `strike_rate`, `wickets`, `economy`)
    - `top_matchups`: top bowlers faced / top batters bowled to
- `GET /api/grounds` — List of all canonical grounds with matches, avg 1st-innings score, chase win %, toss-field %, pace economy/SR vs spin economy/SR
- `GET /api/grounds/{venue_canonical}` — Detailed venue profile + season scoring trend + phase scoring + pace vs spin breakdown + top batters & bowlers at the ground
- `GET /api/matchups?batter_id=&bowler_id=&bowling_type=&venue_canonical=&phase=&innings=` — Returns historical head-to-head + ML `predict_matchup` result + phase/ground breakdown
- `POST /api/fact-check` — Body: `{ "claim": str }` -> returns `ClaimVerifier.verify_claim(claim)`
- `GET /api/fact-check/featured` — Returns `ClaimVerifier.get_featured_claims()`
- `GET /api/matches/recent?limit=30&season=` — List of matches (prioritizing close thrillers / finals / recent seasons) for win-prob replay
- `GET /api/matches/{match_id}/win-curve` — Returns `WinProbabilityModel.predict_match_curve`
- `POST /api/models/win-prob` — Body: `{ "innings": 1|2, "over": float, "runs": int, "wickets": int, "venue_canonical": str, "target": int | null }` -> returns `WinProbabilityModel.predict_state`
- `GET /api/models/metrics` — Returns `data/models/metrics.json` (real out-of-sample AUC, Brier scores, calibration bins, matchup log-loss/RMSE)

---

## 5. Frontend Design & UX Direction (`web/`)

- **Aesthetic**: Sharp, editorial sports-analytics workstation (**CreaseCheck**). Warm off-white / stadium-chalk canvas (`#FAF9F5`) with deep pitch-slate typography (`#0F172A`), turf-emerald (`#0F766E`) for confirmed/batter-edge accents, crimson (`#DC2626`) for busted/wicket accents, amber (`#D97706`) for nuanced/small-sample states, subtle hairline borders (`#E2E8F0`), crisp tabular numerals (`font-variant-numeric: tabular-nums`), generous whitespace, and clear Recharts visualizations.
- **Navigation**: Clean top header with brand mark, global instant search bar (⌘K / live dropdown jumping straight to any player or ground), and 5 tabs:
  1. **Fact-Checker** (Hero claim input + featured clickable commentator myths + verdict card + baseline comparison bar chart)
  2. **Player Explorer** (Filterable unified directory + rich player drilldown showing splits by **Ground**, **Bowling Type**, **Innings**, **Phase**, and **Season**)
  3. **Matchup Lab** (Interactive Batter × Bowler / Bowling Type × Ground × Phase × Innings simulator showing Historical vs Empirical-Bayes ML predictions + confidence interval)
  4. **Grounds** (Sortable venue table + detailed ground intelligence modal/drawer with Pace vs Spin and Chasing Bias visuals)
  5. **Win Probability** (Interactive custom match-state calculator + historical IPL match win-probability worm chart + transparent ML model evaluation metrics)

---

## 6. Advanced Intelligence Extensions (Impact/WPA, Captain's War Room, Expanded Fact-Checker)

### A. Context-Adjusted Impact & Win Probability Added (`models/impact_model.py`)

Computes delivery-level Expected Runs (`xR`) and Expected Wickets (`xW`) conditioned on `(era_bucket, venue_canonical, innings, phase, wickets_bucket)` and ball-by-ball **Win Probability Added (`WPA`)** using `WinProbabilityModel`. Per-ground `xR` cells are shrunk toward the all-grounds cell and then rescaled so that expected runs sum to actual runs inside each `(era_bucket, innings, phase, wickets_bucket)` context: league-wide runs above average are exactly zero.

- `class ImpactModel`
- `train(db_path: str, win_prob_model: WinProbabilityModel, out_dir: str) -> dict`
  - Computes and persists precomputed Parquet/DuckDB artifacts inside `data/models/` (e.g. `impact_batting.parquet`, `impact_bowling.parquet`, `impact_match_performances.parquet`, `impact_match_ledger.parquet`, `impact_eras.parquet`) so API queries are instant (<50ms).
  - WPA is scored only for matches the win-probability model can read (`clean_match_ids` with a result or a tie; a tie settles at 0.5). `impact_match_ledger` has one row per scored match: `start_first`, `result_first`, `players_first`, `players_second`, `wides_first`, `wides_second`, `handover`, with `players_first + wides_first - handover = result_first - start_first` and `players_second + wides_second + handover = start_first - result_first`. `wpa_matches` in the player tables is the number of scored matches a player appeared in and is the denominator of `wpa_per_match`.
  - Returns summary metrics dict (`players_scored`, `top_batting_wpa_player`, `top_bowling_wpa_player`, `era_2023_2026_rpo`, `era_2008_2012_rpo`, `wpa_matches_scored`, `wpa_matches_not_scored`, `wpa_conservation_check`, `wpa_unassigned_wides_per_match`, `wpa_handover_mean`, `wpa_handover_mean_abs`).
- `load(model_dir: str) -> ImpactModel`
- `get_leaderboard(role: str = "batting", sort: str = "total_wpa", min_balls: int = 250, season_from: int | None = None, season_to: int | None = None, limit: int = 50) -> list[dict]`:
  - Each row for batting:
    `{ "player_id", "full_name", "name", "batting_hand", "matches", "innings", "runs", "balls", "raw_sr", "expected_sr", "true_sr_delta", "batting_raa", "total_wpa", "clutch_wpa", "wpa_per_match", "impact_rating" }`
  - Each row for bowling:
    `{ "player_id", "full_name", "name", "bowling_type", "bowling_category", "matches", "innings", "balls", "runs_conceded", "wickets", "raw_econ", "expected_econ", "true_econ_delta", "bowling_raa", "total_wpa", "clutch_wpa", "wpa_per_match", "impact_rating" }`
  - Note: For bowling, negative `true_econ_delta` (conceding fewer runs than expected) is BETTER, while positive `bowling_raa` (runs saved + wicket value above context expectation) and positive `total_wpa` are BETTER!
- `get_player_impact(player_id: str) -> dict`:
  - Returns `{ "player_id", "full_name", "batting": {...}|None, "bowling": {...}|None, "season_trend": [{ "season", "batting_raa", "batting_wpa", "true_sr_delta", "bowling_raa", "bowling_wpa", "true_econ_delta" }], "top_clutch_performances": [{ "match_id", "date", "season", "venue_canonical", "opponent", "role", "summary", "wpa_added" }] }`
- `get_era_trends() -> list[dict]`:
  - Season-by-season IPL scoring context (2008–2026): `{ "season", "matches", "avg_first_innings", "overall_rpo", "powerplay_rpo", "middle_rpo", "death_rpo", "boundary_pct", "six_rate_per_100", "chase_win_pct" }`.
- `recommend_bowlers(matchup_model: MatchupPredictor, win_prob_model: WinProbabilityModel, striker_id: str, non_striker_id: str | None, bowler_ids: list[str], venue_canonical: str, innings: int, over: float, runs: int, wickets: int, target: int | None = None) -> dict`:
  - **Captain's War Room**: Evaluates each candidate bowler against the batters at the crease in the exact live match state!
  - Returns:
    ```json
    {
      "match_state": { "innings": 2, "over": 16.0, "runs": 145, "wickets": 4, "target": 185, "venue_canonical": "...", "current_bowling_win_prob": 0.42 },
      "striker": { "player_id": "...", "full_name": "...", "batting_hand": "..." },
      "non_striker": { "player_id": "...", "full_name": "...", "batting_hand": "..." },
      "recommendations": [
        {
          "rank": 1,
          "bowler_id": "...",
          "full_name": "...",
          "bowling_type": "...",
          "bowling_category": "...",
          "expected_over_runs": 7.4,
          "expected_wicket_prob": 0.28,
          "expected_bowling_win_prob_after": 0.51,
          "expected_wp_swing": 0.09,
          "historical_h2h_balls": 34,
          "historical_h2h_sr": 108.8,
          "historical_h2h_dismissals": 3,
          "tactical_rationale": "Concise 1-sentence tactical insight citing matchup + match situation"
        }
      ]
    }
    ```

### B. Expanded Fact-Checker (`models/claim_verifier.py`)
Must support natural-language alias resolution (e.g. `Kohli`/`VK` -> Virat Kohli, `MSD`/`Dhoni` -> MS Dhoni, `Bumrah` -> Jasprit Bumrah, `SKY` -> Suryakumar Yadav, `Chepauk` -> M. A. Chidambaram Stadium, `Kotla` -> Arun Jaitley Stadium, `Chinnaswamy` -> M. Chinnaswamy Stadium, `Wankhede`, `Eden Gardens`, `Motera`/`Ahmedabad`, `left arm spin`/`SLA` -> Left-arm Orthodox, `leggie`/`leg spin` -> Leg-spin, `offie`/`off spin` -> Off-spin, `chinaman`/`left arm wrist` -> Left-arm Wrist-spin, `pace`/`fast`/`seam` -> Pace) AND handle 12+ archetypes including:
- `player_vs_bowling_type`, `player_at_ground`, `player_in_phase`, `player_innings_split`, `batter_vs_bowler`, `bowler_in_phase`, `ground_chasing_bias`, `ground_toss_impact`, `ground_pace_vs_spin`, `ground_scoring` (e.g. "Eden Gardens is a batting paradise", tested on match run rates against other grounds in the same seasons), `batting_hand_vs_bowling_type`, `era_scoring_shift` (e.g. Impact Player era 2023–2026 vs earlier IPL), and `player_clutch_wpa` (e.g. "MS Dhoni is the most clutch finisher in IPL history" / "Jasprit Bumrah is the highest-impact IPL bowler").
- `get_featured_claims()` returns 10–12 iconic, varied, freshly verified IPL claims spanning all these categories!

### C. Additional REST API Endpoints (`api/main.py`)
- `GET /api/impact/leaderboard?role=batting|bowling&sort=total_wpa|clutch_wpa|raa|true_sr_delta|true_econ_delta|impact_rating&min_balls=250&season_from=&season_to=&limit=50`
- `GET /api/impact/player/{player_id}`
- `GET /api/impact/eras`
- `POST /api/tactics/recommend-bowler` — Body: `{ "striker_id": str, "non_striker_id": str | null, "bowler_ids": [str], "venue_canonical": str, "innings": 1|2, "over": float, "runs": int, "wickets": int, "target": int | null }`
- `GET /api/teams` & `GET /api/teams/{team_name}` — Franchise intelligence directory and deep-dive (titles, finals, chasing/defending splits, phase DNA vs league, pace vs spin attack, head-to-head rivalries, all-time franchise leaders).
- `GET /api/players/compare?ids=id1,id2[,id3,id4]&role=batting|bowling&...` — Side-by-side multi-player comparison with 6-axis peer-percentile DNA radar scores and data-earned archetype badges.
- `POST /api/fact-check/batch` — Body: `{ "text": str }` — Splits a multi-sentence commentary transcript/thread and returns a Commentator Accuracy Scorecard with individual verdicts.

---

## 7. Multinomial Ball Engine, Monte Carlo Match Simulator, Kimber Pacing & 17-Pattern Fact-Checker

### A. Exact Playoff Stages (`match_stages` table in `ipl.duckdb`)
- Columns: `match_id` (VARCHAR), `stage` (VARCHAR: `"League"`, `"Qualifier 1"`, `"Eliminator"`, `"Qualifier 2"`, `"Final"`, `"Semi Final"`, `"3rd Place Play-Off"`, `"Elimination Final"`), `is_playoff` (BOOLEAN).

### B. Multinomial 7-Outcome Ball Engine, Kimber Pacing, Match Simulator & Entry-Point Optimizer (`models/ball_simulator.py`)
- Outcomes: `OUTCOMES = ("0", "1", "2", "3", "4", "6", "W")` (7-class calibrated multinomial distribution per legal delivery, plus wide/no-ball extra rates).
- Context features: `(phase, innings, balls_faced_bucket ∈ {"1-10", "11-20", "21-30", "31+"}, wickets_bucket, venue_canonical, bowling_type)` + hierarchical Empirical-Bayes shrinkage for batter overall, batter-vs-bowling_type, batter-by-balls_faced_bucket, bowler overall, bowler-vs-hand, and bowler-by-phase.
- Chronological out-of-sample evaluation (`<= 2023` train, `2024–2026` test): 7-class multiclass log-loss & Brier score vs league and context-only baselines, saved to `data/models/ball_simulator_metrics.json`.
- **Batter Pacing & Jarrod Kimber Metrics (`data/models/batter_pacing.parquet`)**:
  - Per qualified batter: `player_id`, `full_name`, `name`, `batting_hand`, `innings`, `balls`, `runs`, `dismissals`, `raw_sr`, `expected_sr`, `true_sr_delta`, `raw_avg`, `expected_avg`, `true_avg_delta`, `raw_boundary_pct`, `expected_boundary_pct`, `true_boundary_delta`, `raw_dot_pct`, `expected_dot_pct`, `true_dot_delta`, `nbsr` (Non-Boundary Strike Rate), `balls_per_boundary`, `kimber_quadrant` (`"Elite Destroyer"` | `"Power Hitter"` | `"Strike Rotator"` | `"Anchor / Accumulator"` | `"Below Par"`), `median_entry_over`, `pct_pp_entries`, `pct_mid_entries`, `pct_death_entries`, `sr_b1_10`, `true_sr_b1_10`, `sr_b11_20`, `true_sr_b11_20`, `sr_b21_30`, `true_sr_b21_30`, `sr_b31_plus`, `true_sr_b31_plus`, `settling_jump_sr` (`sr_b11_20` or set SR minus `sr_b1_10`), plus per-bucket JSON/table splits (`balls`, `runs`, `dismissals`, `sr`, `expected_sr`, `true_sr_delta`, `boundary_pct`, `dot_pct`, `dismissal_pct`).
- **Class `BallSimulatorModel`** (`train()`, `load()`, `predict_ball_probs(...)`, `get_pacing_leaderboard(...)`, `get_player_pacing(player_id)`, `get_presets()`, `simulate_match(...)`, `optimize_entry_point(...)`):
  - `simulate_match(team1_name, team1_batters, team1_bowlers, team2_name, team2_batters, team2_bowlers, venue_canonical, n_sims=2000, seed=42)` — vectorized NumPy 20-over Monte Carlo simulator enforcing strike rotation, 4-over bowler quotas, phase bowling allocation, live batter `balls_faced` settling curves, and 2nd-innings chase termination. Returns win probabilities, score distributions (mean/median/p10/p25/p75/p90 + histogram bins), over-by-over expected score trajectories, and player projections.
  - `optimize_entry_point(batter_id, venue_canonical, opposition_bowler_ids=None, innings=1, n_sims=1000, seed=42)` — evaluates candidate entry overs (`1, 3, 5, 7, 9, 11, 13, 15, 17`), returning expected team runs added vs replacement batter, expected batter runs/SR/dismissal risk per entry over, and the optimal entry window.

### C. 4 New Fact-Checker Archetypes (`models/claim_verifier.py` — 17 Patterns Total)
14. `playoff_performance` — Player or franchise performance in exact Cricsheet IPL playoff/knockout matches vs league-stage matches in the same seasons.
15. `franchise_performance` — Franchise win rate at a specific ground, home vs away, or head-to-head rivalry against another IPL franchise (continuity-corrected binomial / matched-season test).
16. `player_pacing` — Batter scoring & dismissal rate in balls 1–10 (slow starter / fast starter) or set balls 15+/20+ (accelerates after settling) vs matched phase/season peers.
17. `player_form_shift` — Player's recent-era performance (`>= split_season`) vs earlier career (`< split_season`), context-adjusted for IPL scoring inflation so personal evolution is separated from era shifts.

### D. New REST API Endpoints (`api/main.py` + `api/simulator.py`)
- `GET /api/pacing/leaderboard?sort=true_sr_delta|true_avg_delta|true_boundary_delta|true_dot_delta|nbsr|sr_b1_10|settling_jump_sr&quadrant=&min_balls=250&limit=100`
- `GET /api/pacing/player/{player_id}`
- `GET /api/simulator/presets`
- `POST /api/simulator/match`
- `POST /api/simulator/entry-point`

---

## 8. Flagship IPL Intelligence Extensions (All 6 Upgrades)

### A. Player-Aware Win Probability (`models/player_aware_wp.py`)
- Class `PlayerAwareWinProbModel`: trains leak-free rolling player batting/bowling skill priors (only using matches strictly prior to date `D`) and fits a strictly convex **Monotone I-Spline Logistic Regression** adding 3 player-aware features (`crease_batting_skill`, `remaining_batting_depth`, `remaining_bowling_strength`) on top of the context features.
- Chronological hold-out (`<= 2023` train, `2024–2026` test) comparing `context_only` vs `player_aware` AUC & Brier, saved to `data/models/player_aware_wp.joblib` and `data/models/player_aware_wp_metrics.json`.
- `predict_state_player_aware(innings, over, runs, wickets, venue_canonical, target=None, striker_id=None, non_striker_id=None, remaining_batter_ids=None, remaining_bowler_ids=None) -> dict` returning BOTH `context_win_prob` and `player_aware_win_prob`, `player_skill_delta`, and skill breakdowns.

### B. Bowler Kimber Quadrants, Spell Sequencing & Left-Right Partnerships (`models/bowling_analytics.py`)
- Class `BowlingAnalyticsModel` (`train`, `load`, `get_bowler_quadrants`, `get_bowler_profile`, `get_left_right_summary`):
  - **Bowler Kimber Metrics** (`data/models/bowler_analytics.parquet`): `player_id`, `full_name`, `bowling_type`, `bowling_category`, `country`, `balls`, `runs_conceded`, `wickets`, `raw_econ`, `expected_econ`, `true_econ_delta` (negative = better), `raw_sr`, `expected_sr`, `true_sr_delta` (negative = faster wicket-taker = better), `raw_dot_pct`, `expected_dot_pct`, `true_dot_delta`, `bowler_quadrant` (`"All-Round Elite"` | `"Defensive Strangler"` | `"Strike Enforcer"` | `"Expensive / Below Par"`), `partner_wicket_lift` (other-end wicket rate in the over immediately following a tight over by this bowler vs league baseline), `spell_overs_json` (Over 1, Over 2, Over 3, Over 4 of a spell: balls, economy, wicket rate, dot %).
  - **Left-Right Batting Combination Analytics** (`data/models/left_right_partnerships.json`): exact `LR` (`batter_hand != non_striker_hand`) vs `RR`/`LL` (same-hand) splits across overall, phase (`Powerplay`/`Middle`/`Death`), and every `bowling_type` (`Off-spin`, `Leg-spin`, `Left-arm Orthodox`, `Left-arm Wrist-spin`, `Right-arm Pace`, `Left-arm Pace`), with SR, boundary %, dot %, dismissal %, and match-clustered p-value!

### C. IPL Moneyball: `WAR`, Fair Auction Value (`₹ Cr`) & Squad-Gap Optimizer (`models/ipl_moneyball.py`)
- Class `IPLMoneyballModel` (`train`, `load`, `get_war_leaderboard`, `optimize_squad_gaps`):
  - Computes replacement-level baselines by role & nationality (`India` vs `Overseas`, reflecting IPL's 4-overseas-player cap and domestic specialist scarcity).
  - Precomputes `data/models/ipl_war.parquet`: `player_id`, `full_name`, `country`, `is_overseas`, `primary_role` (`"Batter"` | `"Bowler"` | `"All-Rounder"`), `batting_hand`, `bowling_type`, `seasons_active`, `last_season`, `matches`, `batting_war`, `bowling_war`, `total_war`, `war_per_season`, `recent_war_per_season` (2023–2026), `scarcity_multiplier`, `fair_auction_cr` (fair IPL mega-auction valuation in ₹ Crore calibrated to real ₹120 Cr franchise purse across ~18–20 active squad slots), `recent_fair_cr`.
  - `optimize_squad_gaps(team_name, current_xi_ids, venue_canonical, budget_cr=25.0, max_overseas_add=2, role_filter=None, limit=15)`: identifies the squad's biggest phase/bowling/batting gaps on that venue and ranks available players by `marginal_wins_added`, `fair_auction_cr`, `wins_per_10cr`, and `fit_reason`.

### D. Impact Sub Tactical Engine & Full 74-Match IPL Season Simulator (`models/season_simulator.py`)
- Class `SeasonAndImpactSubModel` (`load`, `recommend_impact_sub`, `get_impact_sub_history`, `simulate_season`):
  - `recommend_impact_sub(batting_team_batters, bowling_team_bowlers, sub_candidates, side, venue_canonical, innings, over, runs, wickets, target=None, era="impact_sub", n_sims=600, seed=42)` — evaluates each candidate Impact Sub (batter or bowler) in the exact live match state via vectorized simulation from the current over to the end of the match, returning ranked `expected_win_prob`, `wp_gain_vs_no_sub`, `sub_role`, and `tactical_rationale`!
  - `get_impact_sub_history()` — analyzes all 2023–2026 IPL matches (comparing 12-player Impact Sub usage across all 10 active franchises: frequency, batter-sub vs bowler-sub split, win %, scoring impact).
  - `simulate_season(n_seasons=300, era="impact_sub", seed=42, overrides=None)` — simulates a full 10-team, 70-league-match + 4-playoff-match (Q1, Eliminator, Q2, Final) IPL season using each active franchise's latest realistic XI + home ground, computing projected `avg_points`, `avg_wins`, `avg_nrr`, `playoff_prob`, `top2_prob`, `final_prob`, `title_prob`, and optional `"what-if"` delta when `overrides` removes/swaps a player (e.g., injury simulation)!

### E. 18th Fact-Checker Pattern (`models/claim_verifier.py`)
- Pattern 18: `left_right_partnership` — tests claims like *"Left-right batting combinations disrupt spinners"*, *"Left-right pairs score faster against leg-spin"*, or *"Left-right combinations reduce dot balls in the middle overs"* using match-clustered `_Cmp` stratified by `(phase, season)`.

### F. New REST API Endpoints (`api/main.py`)
- `POST /api/models/win-prob-player-aware`
- `GET /api/bowling/quadrants?sort=true_econ_delta|true_sr_delta|partner_wicket_lift&quadrant=&min_balls=250&limit=100`
- `GET /api/bowling/player/{player_id}`
- `GET /api/partnerships/left-right`
- `GET /api/moneyball/war?role=&nationality=all|india|overseas&sort=recent_fair_cr|total_war|war_per_season|fair_auction_cr&active_since=2023&limit=100`
- `POST /api/moneyball/squad-gaps`
- `POST /api/tactics/impact-sub`
- `GET /api/tactics/impact-sub/history`
- `POST /api/simulator/season`
- Static SPA serving: if `web/dist/index.html` exists, mount static assets & SPA fallback cleanly without interfering with `/api/*`.

