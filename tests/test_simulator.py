import json
from collections import Counter
from time import perf_counter

import numpy as np
import pandas as pd
import pytest

from models.ball_simulator import (
    BALLS_BUCKETS,
    BUCKET_COLUMNS,
    ENTRY_OVERS,
    OUTCOMES,
    BallSimulatorModel,
    _balls_frame,
    _sample_innings,
)
from models.common import DEFAULT_MODEL_DIR, connect, phase_for_over


@pytest.fixture(scope="module")
def model(tmp_path_factory):
    # A clean checkout omits the reproducible binary artifacts.
    if all((DEFAULT_MODEL_DIR / name).exists() for name in (
        "ball_simulator.joblib", "batter_pacing.parquet", "ball_simulator_metrics.json",
    )):
        directory = DEFAULT_MODEL_DIR
    else:
        directory = tmp_path_factory.mktemp("ball-simulator")
        BallSimulatorModel().train(out_dir=directory)
    return BallSimulatorModel.load(directory), directory


def _player_ids(model):
    return {player["name"]: player_id for player_id, player in model.players.items()}


def _match_args(preset):
    return {key: value for key, value in preset.items() if key not in ("id", "name")}


def test_out_of_sample_multinomial_metrics(model):
    simulator, directory = model
    metrics = json.loads((directory / "ball_simulator_metrics.json").read_text(encoding="utf-8"))
    assert metrics == simulator.metrics
    assert max(metrics["train_seasons"]) == 2023
    assert set(metrics["validation_seasons"]) <= set(metrics["train_seasons"])
    assert list(metrics["skill_prior_balls"].values()) == simulator.layers["skill_priors"]
    assert metrics["test_seasons"] == [2024, 2025, 2026]
    with connect() as db:
        count = db.execute("""
            SELECT count(*) FROM deliveries WHERE season BETWEEN 2024 AND 2026
              AND innings IN (1, 2) AND NOT is_super_over AND is_batter_ball
        """).fetchone()[0]
    assert metrics["test_balls"] == count
    for baseline in ("league_baseline", "context_only"):
        assert metrics["model"]["multiclass_logloss"] < metrics[baseline]["multiclass_logloss"]
        assert metrics[baseline]["expected_runs_rmse"] > 0
        assert 0 < metrics[baseline]["multiclass_brier"] < 2
    assert metrics["improvement_vs_league_pct"]["multiclass_logloss"] > 0
    calibration = metrics["outcome_calibration"]
    assert tuple(calibration) == OUTCOMES
    for key in ("predicted_mean_prob", "actual_frequency"):
        assert sum(point[key] for point in calibration.values()) == pytest.approx(1)


def test_ball_counter_and_class_labels():
    deliveries = pd.DataFrame({
        "match_id": ["m"] * 16, "innings": [1] * 15 + [2],
        "batter_id": ["a"] * 10 + ["b", "a", "a", "a", "a", "a"],
        "is_batter_ball": [True] * 10 + [True, False, True, True, True, True],
        "runs_batter": [0] * 10 + [6, 0, 4, 5, 1, 2],
        "team_wickets_before": [0] * 16, "batter_out": [False] * 16,
        "is_wicket": [False] * 13 + [False, True, True],
        "wicket_kind": [""] * 14 + ["run out", "retired hurt"],
    })
    balls = _balls_frame(deliveries)
    assert balls.loc[12, "balls_faced_before"] == 10
    assert balls.loc[9, "balls_faced_bucket"] == 0
    assert balls.loc[12, "balls_faced_bucket"] == 1
    assert balls.loc[[10, 15], "balls_faced_before"].tolist() == [0, 0]
    assert [OUTCOMES[code] for code in balls.outcome.iloc[10:]] == ["6", "4", "3", "W", "2"]


def test_ball_probs_are_positive_and_change_with_context(model):
    simulator, _ = model
    ids = _player_ids(simulator)
    predictions = [
        simulator.predict_ball_probs(ids["V Kohli"], ids["JJ Bumrah"], venue, phase, innings, age, wickets)
        for venue, phase, innings, age, wickets in (
            ("Wankhede Stadium, Mumbai", "Powerplay", 1, 0, 0),
            ("Eden Gardens, Kolkata", "Middle", 2, 15, 2),
            ("Unseen venue", "Death", 2, 38, 8),
        )
    ]
    for probabilities in predictions:
        assert tuple(probabilities) == OUTCOMES
        assert all(0 < p < 1 for p in probabilities.values())
        assert sum(probabilities.values()) == pytest.approx(1, abs=1e-12)
    assert predictions[0] != predictions[1] != predictions[2]
    cdf, *_ = simulator._simulation_tables(
        [ids["V Kohli"]], [ids["JJ Bumrah"]], ["Right-arm Pace"], [0] * 20, "Eden Gardens, Kolkata", 2,
    )
    assert np.diff(cdf[6, 0, 1, 1], prepend=0) == pytest.approx(list(predictions[1].values()), abs=1e-7)


def test_sparse_tail_batter_uses_lower_scoring_prior_in_both_prediction_paths(model):
    simulator, _ = model
    hazlewood, kohli = "03806cf8", "ba607b88"
    cdf, *_ = simulator._simulation_tables([hazlewood, kohli], [None], ["Right-arm Pace"], [0] * 20, None, 2)
    rates = [simulator.predict_ball_probs(pid, phase="Death", innings=2, wickets_down=8)
             for pid in (hazlewood, kohli)]
    for slot, probs in enumerate(rates):
        assert np.diff(cdf[16, slot, 0, 3], prepend=0) == pytest.approx(list(probs.values()), abs=1e-7)
    tail, batter = rates
    strike_rate = 100 * sum(int(outcome) * p for outcome, p in tail.items() if outcome != "W")
    assert 95 <= strike_rate <= 112
    assert tail["0"] > batter["0"]
    assert tail["W"] > batter["W"]
    assert tail["4"] + tail["6"] < batter["4"] + batter["6"]


def test_pacing_artifact_and_kimber_stats(model):
    simulator, directory = model
    pacing = pd.read_parquet(directory / "batter_pacing.parquet").set_index("name")
    columns = {
        "player_id", "full_name", "batting_hand", "innings", "balls", "runs", "dismissals",
        "raw_sr", "expected_sr", "true_sr_delta", "raw_avg", "expected_avg", "true_avg_delta",
        "raw_boundary_pct", "expected_boundary_pct", "true_boundary_delta",
        "raw_dot_pct", "expected_dot_pct", "true_dot_delta", "nbsr", "balls_per_boundary",
        "kimber_quadrant", "median_entry_over", "pct_pp_entries", "pct_mid_entries", "pct_death_entries",
        "settling_jump_sr", "buckets_json",
    }
    assert columns <= set(pacing)
    assert {f"{metric}_{suffix}" for metric in ("sr", "true_sr", "balls")
            for suffix in BUCKET_COLUMNS} <= set(pacing)
    assert set(pacing.kimber_quadrant) == {
        "Elite Destroyer", "Power Hitter", "Strike Rotator", "Anchor / Accumulator", "Below Par",
    }
    with connect() as db:
        dismissals = db.execute("""
            SELECT count(*) FROM (
                SELECT DISTINCT match_id, innings, player_out_id FROM deliveries
                WHERE innings IN (1, 2) AND NOT is_super_over AND is_wicket
                  AND wicket_kind NOT IN ('retired hurt', 'retired not out')
            )
        """).fetchone()[0]
    assert pacing.dismissals.sum() == dismissals
    for metric in ("true_sr_delta", "true_dot_delta", "true_boundary_delta"):
        assert (pacing[metric] * pacing.balls).sum() == pytest.approx(0, abs=1e-7)
    for suffix in BUCKET_COLUMNS:
        assert (pacing[f"true_sr_{suffix}"] * pacing[f"balls_{suffix}"]).sum() == pytest.approx(0, abs=1e-7)

    for player, strike_rate, average in (
        ("V Kohli", (128, 150), (33, 48)),
        ("AB de Villiers", (145, 160), (35, 45)),
        ("AD Russell", (160, 182), (24, 36)),
        ("SA Yadav", (140, 160), (29, 40)),
        ("CH Gayle", (142, 157), (36, 46)),
    ):
        row = pacing.loc[player]
        assert strike_rate[0] < row.raw_sr < strike_rate[1]
        assert average[0] < row.raw_avg < average[1]
        assert row.raw_avg == pytest.approx(row.runs / row.dismissals)
        assert row.true_avg_delta == pytest.approx(row.raw_avg - row.expected_avg)
        assert row.true_boundary_delta == pytest.approx(row.raw_boundary_pct - row.expected_boundary_pct)
        assert row.true_dot_delta == pytest.approx(row.raw_dot_pct - row.expected_dot_pct)
        assert 0 < row.nbsr < row.raw_sr
        assert row.balls_per_boundary == pytest.approx(100 / row.raw_boundary_pct)
        assert row.pct_pp_entries + row.pct_mid_entries + row.pct_death_entries == pytest.approx(100)
        assert len(row.player_id) > 0
        splits = json.loads(row.buckets_json)
        assert tuple(split["bucket"] for split in splits) == BALLS_BUCKETS
        assert sum(split["balls"] for split in splits) == row.balls
        assert sum(split["runs"] for split in splits) == row.runs
        assert sum(split["dismissals"] for split in splits) == row.dismissals
        assert row.settling_jump_sr == pytest.approx(
            100 * (splits[1]["runs"] + splits[2]["runs"]) / (splits[1]["balls"] + splits[2]["balls"]) - splits[0]["sr"],
        )
        assert simulator.get_player_pacing(row.player_id)["name"] == player

    leaderboard = simulator.get_pacing_leaderboard(sort="true_dot_delta", quadrant="Elite Destroyer", limit=10)
    assert len(leaderboard) == 10
    assert all(row["true_boundary_delta"] >= 0 >= row["true_dot_delta"] and row["balls"] >= 250
               for row in leaderboard)
    assert [row["true_dot_delta"] for row in leaderboard] == sorted(row["true_dot_delta"] for row in leaderboard)
    json.dumps(leaderboard, allow_nan=False)


def test_presets_resolve_real_players(model):
    simulator, _ = model
    with connect() as db:
        registered = set(db.execute("SELECT player_id FROM players").fetchnumpy()["player_id"])
        venues = set(db.execute("SELECT DISTINCT venue_canonical FROM matches").fetchnumpy()["venue_canonical"])
    presets = simulator.get_presets()
    assert [preset["name"] for preset in presets] == [
        "MI 2020 Dynasty vs CSK 2023 Champions", "All-Time IPL Icons XI vs Modern 2024-26 Powerhouse XI",
        "Spin Masters XI vs Pace Express XI", "RCB Legends XI vs KKR Legends XI",
    ]
    for preset in presets:
        assert preset["venue_canonical"] in venues
        for team in ("team1", "team2"):
            batters, bowlers = preset[f"{team}_batters"], preset[f"{team}_bowlers"]
            assert 5 <= len(set(bowlers)) == len(bowlers) <= 7
            assert len(batters) == len(set(batters)) == 11
            assert set(bowlers) <= set(batters) <= registered


def test_match_simulation_runtime_and_reproducibility(model):
    simulator, _ = model
    args = _match_args(simulator.get_presets()[0])
    start = perf_counter()
    match = simulator.simulate_match(**args, n_sims=2000, seed=42)
    runtime = perf_counter() - start
    assert runtime < 3
    assert match["runtime_ms"] < 3000
    assert match["n_sims"] == 2000 and match["seed"] == 42
    assert match["venue_canonical"] == args["venue_canonical"]
    assert match["era"] == "impact_sub"
    assert match["team1"]["win_prob"] + match["team2"]["win_prob"] + match["tie_prob"] == pytest.approx(1)
    assert [row["over"] for row in match["over_progression"]] == list(range(1, 21))

    for label in ("team1", "team2"):
        side = match[label]
        plans = match["bowling_plans"][label]
        assert len(plans) == 20
        assert max(Counter(plans).values()) <= 4
        assert all(a != b for a, b in zip(plans, plans[1:]))
        assert set(plans) <= {simulator.players[player]["full_name"] for player in args[f"{label}_bowlers"]}
        assert 140 <= side["avg_score"] <= 210
        quantiles = [side[f"{key}_score"] for key in ("p10", "p25", "median", "p75", "p90")]
        assert quantiles == sorted(quantiles)
        assert 0 < side["avg_wickets"] < 10
        assert all(p["overs"] <= 4 for p in side["bowling_projections"])
        assert sum(bin[f"{label}_pct"] for bin in match["score_histogram"]) == pytest.approx(100)
        assert len(side["batting_projections"]) == len(args[f"{label}_batters"])
        assert len(side["bowling_projections"]) == len(args[f"{label}_bowlers"])
        progression = [row[f"{label}_avg_runs"] for row in match["over_progression"]]
        assert progression == sorted(progression) and progression[-1] == side["avg_score"]

    json.dumps(match, allow_nan=False)
    repeated = simulator.simulate_match(**args, n_sims=2000, seed=42)
    match.pop("runtime_ms")
    repeated.pop("runtime_ms")
    assert match == repeated


def test_hyderabad_simulation_uses_scoring_and_venue_from_the_selected_era(model):
    simulator, _ = model
    venue = "Rajiv Gandhi International Stadium, Hyderabad"
    args = _match_args(simulator.get_presets()[0]) | {"venue_canonical": venue, "n_sims": 1000, "seed": 42}
    scores = {}
    for era in ("pre_impact_sub", "impact_sub", "all_time"):
        match = simulator.simulate_match(**args, era=era)
        assert match["era"] == era
        scores[era] = match["team1"]["avg_score"]
    assert scores["pre_impact_sub"] < scores["all_time"] < scores["impact_sub"]
    assert scores["impact_sub"] - scores["pre_impact_sub"] >= 15
    with pytest.raises(ValueError, match="Era"):
        simulator.simulate_match(**args, era="unknown")

    profiles = simulator.layers["era_profiles"]
    six = OUTCOMES.index("6")
    pre, modern = profiles["pre_impact_sub"], profiles["impact_sub"]
    assert modern["baseline"][six] > pre["baseline"][six]
    assert pre["venue"].loc[venue, six] < 1 < modern["venue"].loc[venue, six]


def test_match_roster_validation_and_simulation_cap(model):
    simulator, _ = model
    args = _match_args(simulator.get_presets()[0])
    with pytest.raises(ValueError, match="team1 batters"):
        simulator.simulate_match(**(args | {"team1_batters": args["team1_batters"][:6]}))
    with pytest.raises(ValueError, match="team2 bowlers"):
        simulator.simulate_match(**(args | {"team2_bowlers": args["team2_bowlers"][:4]}))
    with pytest.raises(ValueError, match="Unknown player"):
        simulator.simulate_match(**(args | {"team2_bowlers": ["missing", *args["team2_bowlers"][1:]]}))
    with pytest.raises(ValueError, match="duplicate"):
        simulator.simulate_match(**(args | {"team1_batters": [args["team1_batters"][0]] * 7}))
    assert simulator.simulate_match(**args, n_sims=1)["n_sims"] == 100
    assert simulator._simulation_inputs(9999, 42) == (5000, 42)


def test_innings_strike_rotation_and_wide_chase():
    one_run = np.broadcast_to([0, 1, 1, 1, 1, 1, 1], (20, 7, 4, 4, 7))
    legal = np.ones((20, 15))
    dot_extras = np.ones((20, 8))
    no_ball = np.ones(6)
    wickets = [(1, 0)] * 20
    plan = list(range(5)) * 4
    first = _sample_innings((one_run, legal, dot_extras, no_ball, wickets), 7, 5, plan, 100, 42)
    assert np.all(first.batter_runs[:, :2] == 60)
    assert np.all(first.batter_balls[:, 2:] == 0)
    assert np.all(first.bowler_balls == 24)
    target = np.zeros(100)
    wides = legal.copy()
    wides[:, 0] = 0
    chase = _sample_innings((one_run, wides, dot_extras, no_ball, wickets), 7, 5, plan, 100, 42, target=target)
    assert np.all(chase.runs == 1)
    assert np.all(chase.over_scores == 1)
    assert not chase.batter_balls.any() and not chase.bowler_balls.any()
    no_balls = legal.copy()
    no_balls[:, :8] = 0
    two_off_no_ball = np.array([0, 0, 1, 1, 1, 1])
    chase = _sample_innings(
        (one_run, no_balls, dot_extras, two_off_no_ball, wickets), 7, 5, plan, 100, 42, target=target,
    )
    assert np.all(chase.runs == 3)
    assert np.all(chase.batter_runs[:, 0] == 2) and np.all(chase.batter_balls[:, 0] == 1)
    assert not chase.bowler_balls.any()
    wicket = np.broadcast_to([0, 0, 0, 0, 0, 0, 1], one_run.shape)
    all_out = _sample_innings((wicket, legal, dot_extras, no_ball, wickets), 7, 5, plan, 100, 42)
    assert np.all(all_out.wickets == 6)
    assert np.all(all_out.bowler_balls[:, 0] == 6) and not all_out.bowler_balls[:, 1:].any()
    assert np.all(all_out.batter_dismissed.sum(axis=1) == 6)


def test_paired_entry_point_curve(model):
    simulator, _ = model
    ids = _player_ids(simulator)
    venue = "M. Chinnaswamy Stadium, Bengaluru"
    opener = simulator.optimize_entry_point(ids["V Kohli"], venue, n_sims=1000)
    finisher = simulator.optimize_entry_point(ids["AD Russell"], venue, n_sims=1000)
    for result in (opener, finisher):
        assert result["era"] == "impact_sub"
        curve = result["curve"]
        assert tuple(row["entry_over"] for row in curve) == ENTRY_OVERS
        assert result["optimal_entry_over"] == max(curve, key=lambda row: row["expected_team_runs_added"])["entry_over"]
        assert result["optimal_window_label"] and result["insight"]
        for row in curve:
            assert row["phase"] == phase_for_over(row["entry_over"] - 1)
            assert row["runs_added_ci"][0] <= row["expected_team_runs_added"] <= row["runs_added_ci"][1]
            assert row["expected_batter_runs"] > 0
            assert row["expected_batter_sr"] == pytest.approx(100 * row["expected_batter_runs"] / row["expected_batter_balls"])
            assert 0 < row["expected_boundary_pct"] < 100
            assert 0 <= row["dismissal_prob"] <= 1
        assert curve[0]["expected_batter_balls"] > curve[-1]["expected_batter_balls"]
        json.dumps(result, allow_nan=False)
    assert opener["optimal_entry_over"] < finisher["optimal_entry_over"]
    assert opener["optimal_entry_over"] <= 5
    with pytest.raises(ValueError, match="Innings"):
        simulator.optimize_entry_point(ids["CH Gayle"], venue, innings=3)
