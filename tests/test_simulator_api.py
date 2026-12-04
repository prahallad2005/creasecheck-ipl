"""Era comparisons, pacing, simulation and optional Jev integration."""

import json
from time import perf_counter
from unittest.mock import Mock
from urllib.parse import quote

import numpy as np
import pytest
import requests
from fastapi.testclient import TestClient

import cli
from api.db import DB_PATH, MODEL_DIR, query_one
from api.main import app
from api.model_registry import registry
from models import jev_router
from models.ball_simulator import (
    BALLS_BUCKETS, ENTRY_OVERS, BallSimulatorModel, _sample_matchday_innings, _wpa_rating,
)

KOHLI = "ba607b88"
HYDERABAD = "Rajiv Gandhi International Stadium, Hyderabad"
GROUND_ROUTE = f"/api/grounds/{quote(HYDERABAD)}"
needs_db = pytest.mark.skipif(not DB_PATH.exists(), reason="IPL database not built")


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.fixture(scope="module")
def simulator_client(client, tmp_path_factory):
    files = ("ball_simulator.joblib", "batter_pacing.parquet")
    if all((MODEL_DIR / name).exists() for name in files):
        yield client
    else:
        directory = tmp_path_factory.mktemp("simulator-api")
        BallSimulatorModel().train(out_dir=directory)
        with pytest.MonkeyPatch.context() as patch:
            patch.setitem(registry._instances, "ball_sim", BallSimulatorModel.load(directory))
            yield client


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


@needs_db
def test_grounds_era_and_season_filters(client):
    pre = ok(client.get("/api/grounds", params={"era": "pre_impact"}))["grounds"]
    modern = ok(client.get("/api/grounds", params={"era": "impact_sub"}))["grounds"]
    assert all(row["last_season"] <= 2022 for row in pre)
    assert all(row["first_season"] >= 2023 for row in modern)
    before = next(row for row in pre if row["venue_canonical"] == HYDERABAD)
    after = next(row for row in modern if row["venue_canonical"] == HYDERABAD)
    assert before["overall_rpo"] < after["overall_rpo"]
    assert before["rpo_vs_league"] < 0 < after["rpo_vs_league"]
    assert before["recent_rpo_vs_league"] == after["recent_rpo_vs_league"]
    assert any(row["recent_rpo_vs_league"] is None for row in pre)

    filters = {"era": "impact_sub", "season_from": 2020, "season_to": 2024}
    filtered = ok(client.get("/api/grounds", params=filters))["grounds"]
    assert filtered and all(2023 <= row["first_season"] <= row["last_season"] <= 2024 for row in filtered)
    assert ok(client.get("/api/grounds", params={"era": "impact_sub", "season_to": 2022}))["grounds"] == []
    assert client.get("/api/grounds", params={"era": "bogus"}).status_code == 400
    assert client.get("/api/grounds", params={"season_from": 2024, "season_to": 2023}).status_code == 400


@needs_db
def test_ground_detail_compares_season_matched_scoring(client):
    detail = ok(client.get(GROUND_ROUTE))
    comparison = detail["era_comparison"]
    pre, modern = comparison["pre_impact"], comparison["impact_sub"]
    assert pre["seasons"] == "2008-2022" and modern["seasons"] == "2023-2026"
    assert pre["matches"] + modern["matches"] == detail["summary"]["matches"]
    assert comparison["rpo_shift"] == pytest.approx(modern["overall_rpo"] - pre["overall_rpo"])
    assert comparison["relative_pitch_shift"] == pytest.approx(modern["rpo_vs_league"] - pre["rpo_vs_league"])
    assert comparison["relative_pitch_shift"] > 0.3
    for row in (pre, modern):
        assert row["rpo_vs_league"] == pytest.approx(row["overall_rpo"] - row["league_rpo"], abs=0.011)
        assert row["pace_econ"] > 0 and row["spin_econ"] > 0
    by_season = {row["season"]: row for row in detail["season_trend"]}
    assert by_season[2019]["era_tag"] == "Pre-Impact Sub"
    assert by_season[2024]["era_tag"] == "Impact Sub Era"
    assert by_season[2019]["rpo_vs_league"] < 0 < by_season[2024]["rpo_vs_league"]
    league = query_one("""
        SELECT 6.0 * sum(runs_total) / count(*) FILTER (WHERE is_legal_ball) AS rpo
        FROM deliveries WHERE season = 2024 AND NOT is_super_over AND innings IN (1, 2)
    """)
    row = by_season[2024]
    assert row["league_rpo"] == pytest.approx(league["rpo"], abs=0.005)
    assert row["rpo_vs_league"] == pytest.approx(row["run_rate"] - row["league_rpo"], abs=0.011)
    assert row["first_innings_vs_league"] == pytest.approx(
        row["avg_first_innings_score"] - row["league_avg_first_innings"], abs=0.101,
    )
    assert row["pace_econ"] > 0 and row["spin_econ"] > 0
    filtered = ok(client.get(GROUND_ROUTE, params={"era": "impact_sub"}))
    assert filtered["era_comparison"] == comparison
    assert filtered["summary"]["matches"] == modern["matches"]
    assert all(row["season"] >= 2023 for row in filtered["season_trend"])
    assert client.get(GROUND_ROUTE, params={"era": "bogus"}).status_code == 400


@needs_db
def test_pacing_routes(simulator_client):
    client = simulator_client
    params = {"sort": "true_dot_delta", "quadrant": "Elite Destroyer", "min_balls": 250, "limit": 3}
    board = ok(client.get("/api/pacing/leaderboard", params=params))
    assert {key: board[key] for key in ("sort", "quadrant", "min_balls")} == {k: params[k] for k in params if k != "limit"}
    assert board["total"] > len(board["players"]) == 3
    players = board["players"]
    assert [p["true_dot_delta"] for p in players] == sorted(p["true_dot_delta"] for p in players)
    assert all(p["kimber_quadrant"] == "Elite Destroyer" and p["balls"] >= 250 for p in players)
    assert client.get("/api/pacing/leaderboard", params={"sort": "unknown"}).status_code == 400

    player = ok(client.get(f"/api/pacing/player/{KOHLI}"))
    assert player["player_id"] == KOHLI and player["full_name"] == "Virat Kohli"
    assert tuple(row["bucket"] for row in player["buckets"]) == BALLS_BUCKETS
    assert player["entry_point_profile"]["median_entry_over"] == player["median_entry_over"]
    for metric in ("true_sr_delta", "true_avg_delta", "true_boundary_delta", "true_dot_delta", "nbsr"):
        assert isinstance(player[metric], float)
    assert client.get("/api/pacing/player/no-such-player").status_code == 404


@needs_db
def test_simulator_match_route(simulator_client):
    client = simulator_client
    presets = ok(client.get("/api/simulator/presets"))["presets"]
    assert len(presets) == 4
    body = presets[0] | {"venue_canonical": HYDERABAD.lower(), "n_sims": 100, "seed": 13}
    result = ok(client.post("/api/simulator/match", json=body))
    assert result["venue_canonical"] == HYDERABAD and result["era"] == "impact_sub"
    assert result["n_sims"] == 100 and result["seed"] == 13
    assert result["team1"]["win_prob"] + result["team2"]["win_prob"] + result["tie_prob"] == pytest.approx(1)
    assert len(result["over_progression"]) == 20
    short_ground = ok(client.post("/api/simulator/match", json=body | {"venue_canonical": "M. A. Chidambaram Stadium"}))
    assert short_ground["venue_canonical"] == "M. A. Chidambaram Stadium, Chennai"
    assert short_ground["team1"]["batting_projections"][0]["display_name"]
    for change, status in (
        ({"venue_canonical": "Unknown venue"}, 400),
        ({"team2_bowlers": ["missing", *body["team2_bowlers"][1:]]}, 404),
        ({"team1_batters": body["team1_batters"][:6]}, 422),
        ({"n_sims": 5001}, 422),
        ({"era": "pre_impact"}, 422),
    ):
        assert client.post("/api/simulator/match", json=body | change).status_code == status


@needs_db
def test_simulator_custom_bowling_plans(simulator_client):
    client = simulator_client
    body = ok(client.get("/api/simulator/presets"))["presets"][0] | {"n_sims": 100}
    plans = {team: body[f"{team}_bowlers"][:5] * 4 for team in ("team1", "team2")}
    result = ok(client.post("/api/simulator/match", json=body | {"bowling_plan_ids": plans}))
    assert result["resolved_plan_ids"] == plans
    plan = plans["team1"]
    five_overs = plan.copy()
    five_overs[1] = five_overs[3]
    for invalid, message in (
        ([plan[0], plan[0], *plan[2:5], plan[1], *plan[6:]], "consecutive"),
        (five_overs, "at most 4"),
        (plan[:-1], "exactly 20"),
        (["unknown", *plan[1:]], "unknown bowling option"),
    ):
        response = client.post("/api/simulator/match", json=body | {"bowling_plan_ids": {"team1": invalid}})
        assert response.status_code == 400 and message in response.json()["detail"]
    assert client.post("/api/simulator/match", json=body | {"bowling_plan_ids": {"team3": plan}}).status_code == 400


@needs_db
def test_simulator_batting_order_preserves_and_remaps_forecast(simulator_client):
    client = simulator_client
    preset = ok(client.get("/api/simulator/presets"))["presets"][0]
    body = preset | {"n_sims": 101, "seed": 42}

    def forecast(**options):
        result = ok(client.post("/api/simulator/match", json=body | options))
        result.pop("runtime_ms")
        return result

    default = forecast()
    assert forecast(batting_first="team1") == default
    assert default["team1"]["avg_score"] == 189.7128712871287
    assert default["team2"]["avg_score"] == 168.69306930693068
    assert default["team1"]["win_prob"] == 0.5445544554455446
    assert "order_splits" not in default

    team1_first = forecast(n_sims=100)
    team2_first = forecast(batting_first="team2", seed=44)
    assert not team2_first["team_stats"]["team2"]["target_limited"]
    assert team2_first["team_stats"]["team1"]["target_limited"]
    mixed = forecast(batting_first="random", n_sims=201)
    assert mixed["order_splits"] == {
        "team1_bat_first_win_prob": team1_first["team1"]["win_prob"], "n_team1_bat_first": 100,
        "team2_bat_first_win_prob": team2_first["team2"]["win_prob"], "n_team2_bat_first": 101,
    }
    for team in ("team1", "team2"):
        for metric in ("win_prob", "avg_score", "avg_wickets"):
            expected = (100 * team1_first[team][metric] + 101 * team2_first[team][metric]) / 201
            assert mixed[team][metric] == pytest.approx(expected)
        assert mixed["team_stats"][team]["target_limited"]
        assert sum(row[f"{team}_pct"] for row in mixed["score_histogram"]) == pytest.approx(100)
        assert mixed["over_progression"][-1][f"{team}_avg_runs"] == mixed[team]["avg_score"]


@needs_db
def test_simulator_forecast_richer_statistics(simulator_client):
    client = simulator_client
    preset = ok(client.get("/api/simulator/presets"))["presets"][0]
    result = ok(client.post("/api/simulator/match", json=preset | {"n_sims": 203, "batting_first": "random"}))
    phases = result["phase_stats"]
    assert set(phases) == {"powerplay", "middle", "death"}
    assert phases["powerplay"]["eligible_sims"] >= phases["middle"]["eligible_sims"] >= phases["death"]["eligible_sims"]
    for phase in phases.values():
        comparison = [phase[key] for key in ("team1_outscored_pct", "team2_outscored_pct", "tied_pct")]
        if phase["eligible_sims"]:
            assert sum(comparison) == pytest.approx(100)
        else:
            assert comparison == [None, None, None]
    for team in ("team1", "team2"):
        stats = result["team_stats"][team]
        assert sum(row[team]["avg_runs"] for row in phases.values()) == pytest.approx(stats["avg_score"])
        assert sum(row[team]["avg_wickets"] for row in phases.values()) == pytest.approx(stats["avg_wickets"])
        assert stats["avg_boundaries"] == pytest.approx(stats["avg_fours"] + stats["avg_sixes"])
        assert 0 <= stats["dot_pct"] <= 100 and stats["avg_run_rate"] > 0
        batting = result[team]["batting_projections"]
        bowling = result[team]["bowling_projections"]
        assert sum(row["avg_runs"] for row in batting) + stats["avg_extras"] == pytest.approx(stats["avg_score"])
        assert sum(row["dismissal_prob"] for row in batting) == pytest.approx(stats["avg_wickets"])
        for row in batting:
            expected = 100 * (row["projected_fours"] + row["projected_sixes"]) / row["avg_balls"] if row["avg_balls"] else None
            assert row["boundary_pct"] == pytest.approx(expected) if expected is not None else row["boundary_pct"] is None
        for row in bowling:
            assert 0 <= row["p_3plus_wickets"] <= row["p_2plus_wickets"] <= 1
            assert row["dot_pct"] is None if not row["overs"] else 0 <= row["dot_pct"] <= 100
    close = result["close_finishes"]
    assert close["tie_pct"] == 100 * result["tie_prob"]
    assert {"narrow_defense_pct", "narrow_chase_pct", "tie_pct", "blowout_pct"} == set(close["definitions"])
    assert sum(close[key] for key in close["definitions"]) <= 100


@needs_db
def test_matchday_reconciles_scores_ratings_and_probability(simulator_client):
    client = simulator_client
    request = ok(client.get("/api/simulator/presets"))["presets"][0] | {"seed": 42, "batting_first": "team1"}
    plan = request["team1_bowlers"][:5] * 4
    request["team1_bowlers"].append(KOHLI)
    request["bowling_plan_ids"] = {"team1": plan}
    route = "/api/simulator/matchday"
    result = ok(client.post(route, json=request))
    start = perf_counter()
    assert ok(client.post(route, json=request)) == result
    assert perf_counter() - start < 1
    assert result["toss"] is None and result["batting_first_team"] == "team1"
    assert result["resolved_plan_ids"]["team1"] == plan
    assert 2 <= len(result["momentum"]) == len(result["overs"]) <= 40
    momentum = result["momentum"]
    actual = {"team1": 1.0, "team2": 0.0, "tie": 0.5}[result["result"]["winner"]]
    assert momentum[-1]["team1_wp_after"] == actual
    assert result["turning_points"] == sorted(result["turning_points"], key=lambda row: -abs(row["team1_wp_swing"]))
    assert [abs(row["team1_wp_swing"]) for row in result["turning_points"]] == sorted(
        (abs(row["team1_wp_swing"]) for row in momentum), reverse=True,
    )[:3]
    for previous, row in zip(momentum, momentum[1:]):
        if previous["innings"] == row["innings"]:
            assert row["team1_wp_before"] == previous["team1_wp_after"]
        assert row["team1_wp_swing"] == row["team1_wp_after"] - row["team1_wp_before"]

    participants = {}
    for team, other in (("team1", "team2"), ("team2", "team1")):
        card = result["scorecards"][team]
        bowling = result["scorecards"][other]["bowling"]
        overs = [row for row in result["overs"] if row["batting_team"] == team]
        balls = [ball for row in overs for ball in row["balls"]]
        assert sum(row["runs"] for row in card["batting"]) + card["extras"] == card["total_runs"]
        assert sum(ball["runs"] for ball in balls) == sum(row["runs"] for row in overs) == card["total_runs"]
        assert sum(ball["extras"] for ball in balls) == card["extras"]
        assert sum(ball["legal"] for ball in balls) == sum(row["balls"] for row in bowling) == card["legal_balls"]
        assert sum(row["deliveries_bowled"] for row in bowling) == len(balls)
        assert sum(row["out"] for row in card["batting"]) == card["wickets"]
        assert sum(row["wickets"] for row in bowling) == sum(ball["bowler_wicket"] for ball in balls)
        dots = sum(ball["legal"] and ball["runs"] == 0 for ball in balls)
        assert sum(row["dots"] for row in bowling) == dots
        assert result["team_stats"][team]["dot_pct"] == pytest.approx(100 * dots / card["legal_balls"])
        assert all(ball["commentary"].startswith(ball["ball_label"] + " ") for ball in balls)
        assert all(ball["runs"] == ball["bat_runs"] + ball["extras"] for ball in balls)
        assert all(ball["bat_runs"] == 0 for ball in balls if ball["outcome_chip"] == "·")
        assert all(ball["outcome_chip"] in {"Wd", "Nb"} for ball in balls if not ball["legal"])
        bowler_wickets = {ball["dismissed_player_id"] for ball in balls if ball["bowler_wicket"]}
        bowling_by_id = {row["player_id"]: row for row in card["bowling"]}
        for row in card["batting"]:
            pid = row["player_id"]
            counterpart = bowling_by_id.get(pid, {})
            if pid in bowler_wickets:
                assert row["dismissal_text"].startswith("b ")
            else:
                assert row["dismissal_text"] == ("run out" if row["out"] else "not out" if row["did_bat"] else "did not bat")
            if row["balls"] or counterpart.get("deliveries_bowled"):
                assert 1 <= row["rating"] <= 10
                assert row["wpa"] == pytest.approx((row["batting_wpa"] or 0) + (counterpart.get("bowling_wpa") or 0))
                participants[team, pid] = row
            else:
                assert row["rating"] is None and row["wpa"] is None
    unused_bowler = next(row for row in result["scorecards"]["team1"]["bowling"] if row["player_id"] == KOHLI)
    assert unused_bowler["balls"] == unused_bowler["deliveries_bowled"] == 0
    assert unused_bowler["rating"] is None and unused_bowler["wpa"] is None
    assert unused_bowler["bowling_wpa"] is None
    motm = result["player_of_the_match"]
    assert motm["wpa"] == max(row["wpa"] for row in participants.values())
    assert participants[motm["team"], motm["player_id"]]["rating"] == motm["rating"]

    reverse = ok(client.post(route, json=request | {"batting_first": "team2"}))
    assert reverse["momentum"][0]["batting_team"] == "team2"
    random = ok(client.post(route, json=request | {"batting_first": "random"}))
    toss = random["toss"]
    assert (toss["winner"] == random["batting_first_team"]) == (toss["decision"] == "bat")


def test_matchday_free_hit_run_out_and_winning_wide(monkeypatch):
    draws = np.full((120, 4, 3), [0.1, 0.5, 0.99], dtype=np.float32)
    draws[0, 0, 0] = 0.9
    draws[0, 1, 0] = 0.7
    monkeypatch.setattr(np.random, "default_rng", Mock(return_value=Mock(random=Mock(return_value=draws))))
    outcome = np.broadcast_to([0, 0, 0, 0, 0, 0.25, 1.0], (20, 11, 4, 4, 7))
    delivery = np.tile([0.6, 0.8, *([0.8] * 6), *([1.0] * 7)], (20, 1))
    byes = np.ones((20, 8))
    tables = outcome, delivery, byes, np.ones(6), [(0.85, 0.1)] * 20
    events = _sample_matchday_innings(tables, 11, [0] * 20, 42)
    no_ball, wide, six, non_striker_out = events[:4]
    assert no_ball.no_ball and no_ball.legal_balls == 0
    assert wide.wide and wide.free_hit and wide.legal_balls == 0
    assert six.legal and six.free_hit and six.bat_runs == 6
    assert non_striker_out.dismissed == non_striker_out.partner and not non_striker_out.credited_wicket
    assert non_striker_out.runs == 0 and non_striker_out.legal
    chase = _sample_matchday_innings(tables, 11, [0] * 20, 42, target=2)
    assert len(chase) == 2 and chase[-1].wide and chase[-1].score == 2 and chase[-1].legal_balls == 0


@needs_db
def test_legacy_season_save_replays_and_rates_winning_wide_bowler(client):
    route = "/api/simulator/season/save"
    initial = ok(client.post(f"{route}/init", json={"seed": 5059}))
    initial.pop("simulation_version")
    save = ok(client.post(f"{route}/advance", json={"save": initial}))
    match = ok(client.post(f"{route}/fixture", json={"save": save, "fixture_index": 0}))

    final_over = match["overs"][-1]
    final_ball = final_over["balls"][-1]
    assert final_over["innings"] == 2 and final_over["bowler_name"] == "Sakib Hussain"
    assert (final_ball["ball_label"], final_ball["outcome_chip"], final_ball["legal"]) == ("15.1", "Wd", False)
    assert match["result"]["winner"] == final_over["batting_team"]
    defending = "team2" if final_over["batting_team"] == "team1" else "team1"
    card = match["scorecards"][defending]
    sakib = next(row for row in card["bowling"] if row["full_name"] == "Sakib Hussain")
    assert (sakib["balls"], sakib["deliveries_bowled"], sakib["runs"]) == (0, 1, 1)
    assert 1 <= sakib["rating"] <= 10
    last_swing = match["momentum"][-1]["team1_wp_swing"]
    defending_swing = last_swing if defending == "team1" else -last_swing
    assert defending_swing < 0
    assert sakib["wpa"] == sakib["bowling_wpa"] == pytest.approx(defending_swing)
    team_name = match[f"{defending}_name"]
    total = save["player_totals"][f'{team_name}:{sakib["player_id"]}']
    assert total["matches"] == total["bowling_innings"] == 1 and total["balls_bowled"] == 0
    assert total["rating_sum"] == sakib["rating"] and total["total_wpa"] == sakib["wpa"]


def test_wpa_ratings_use_historical_midranks_and_logistic_fallback():
    history = np.array([-0.2, 0.0, 0.0, 0.4], dtype=np.float32)
    assert [_wpa_rating(wpa, history) for wpa in (-1.0, -0.2, 0.0, 0.4, 1.0)] == [1.0, 2.1, 5.5, 8.9, 10.0]
    assert _wpa_rating(0, np.empty(0)) == 5.5
    assert _wpa_rating(-0.14, np.empty(0)) < 5.5 < _wpa_rating(0.14, np.empty(0))


@needs_db
def test_simulator_entry_point_route(simulator_client):
    client = simulator_client
    body = {"batter_id": KOHLI, "venue_canonical": HYDERABAD, "era": "pre_impact_sub", "n_sims": 100, "innings": 2}
    result = ok(client.post("/api/simulator/entry-point", json=body))
    assert result["player_id"] == KOHLI and result["era"] == "pre_impact_sub" and result["innings"] == 2
    assert tuple(row["entry_over"] for row in result["curve"]) == ENTRY_OVERS
    assert result["optimal_entry_over"] in ENTRY_OVERS
    assert client.post("/api/simulator/entry-point", json=body | {"opposition_bowler_ids": ["missing"]}).status_code == 404
    assert client.post("/api/simulator/entry-point", json=body | {"batter_id": "missing"}).status_code == 404
    assert client.post("/api/simulator/entry-point", json=body | {"n_sims": 3001}).status_code == 422


def test_model_metrics_expose_simulator_calibration(client):
    metrics = ok(client.get("/api/models/metrics"))["ball_simulator"]
    baselines = metrics["serving_era_outcome_baselines"]
    assert set(baselines) == {"impact_sub", "pre_impact_sub", "all_time"}
    assert baselines["pre_impact_sub"]["6"] < baselines["all_time"]["6"] < baselines["impact_sub"]["6"]


def test_jev_disabled_does_not_call_http(client, monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    post = Mock()
    monkeypatch.setattr(jev_router._SESSION, "post", post)
    assert not jev_router.jev_enabled()
    assert jev_router.route_claim_with_jev("Great chase that was", ["chase"]) is None
    post.assert_not_called()
    assert ok(client.get("/api/health"))["jev_enabled"] is False


@pytest.mark.parametrize("wrapped", [True, False])
def test_jev_routes_sarcasm_in_one_request(client, monkeypatch, wrapped):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setenv("JEV_API_KEY", "test-key")
    monkeypatch.setenv("JEV_BASE_URL", "https://jev.example.test/systemone")
    monkeypatch.setenv("JEV_MODEL", "jev-test")
    expected = {
        "is_testable_claim": 0.98, "claim_type": "chase", "claim_type_confidence": 0.91,
        "hypothesis": "negative", "hypothesis_confidence": 0.87, "is_superlative": 0.1, "is_sarcastic": 0.99,
    }
    answers = {
        "is_testable_claim": {"type": "noul", "noul": 0.98},
        "claim_type": {"type": "choice", "choice": "chase", "confidence": 0.91,
                       "probabilities": {"chase": 0.91, "unsupported": 0.09}},
        "hypothesis": {"type": "choice", "choice": "negative", "confidence": 0.87,
                       "probabilities": {"positive": 0.08, "negative": 0.87, "null": 0.05}},
        "is_superlative": {"type": "noul", "noul": 0.1},
        "is_sarcastic": {"type": "noul", "noul": 0.99},
        "wording_strength": {"type": "score", "score": 4.0, "confidence": 0.9},
    }
    post = Mock(return_value=Mock(
        status_code=200, json=Mock(return_value={"answers": answers} if wrapped else expected),
    ))
    monkeypatch.setattr(jev_router._SESSION, "post", post)
    jev_router._CACHE.clear()
    claim = "Brilliant at chasing, if the target is 40."
    result = jev_router.route_claim_with_jev(claim, ["chase"])
    if wrapped:
        decision = result.pop("decision")
        assert result == expected
        assert (decision["source"], decision["schema_version"]) == ("jev", "jev-v2")
    else:
        assert result is None
    assert ok(client.get("/api/health"))["jev_enabled"] is True
    post.assert_called_once()
    assert post.call_args.args == ("https://jev.example.test/systemone",)
    request = post.call_args.kwargs
    assert request["headers"]["Authorization"] == "Bearer test-key" and request["timeout"] == (0.6, 1.5)
    assert request["allow_redirects"] is False
    assert request["json"]["model"] == "jev-test" and request["json"]["state"] == claim
    questions = request["json"]["questions"]
    assert {name for name, question in questions.items() if question["type"] == "noul"} == {
        "is_testable_claim", "is_superlative", "is_sarcastic",
    }
    assert set(questions["claim_type"]["criteria"]) == {"chase", "unsupported"}
    assert set(questions["hypothesis"]["criteria"]) == {"positive", "negative", "null"}
    assert questions["wording_strength"]["type"] == "score"


def test_jev_failure_leaves_local_routing_available(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
    post = Mock(side_effect=requests.Timeout)
    monkeypatch.setattr(jev_router._SESSION, "post", post)
    assert jev_router.route_claim_with_jev("Some claim", ["chase"], timeout=0.4) is None
    post.assert_called_once()
    assert post.call_args.kwargs["timeout"] == (0.4, 0.4)
    post.side_effect = None
    post.return_value.status_code = 200
    post.return_value.json.side_effect = ValueError("broken JSON")
    assert jev_router.route_claim_with_jev("Some claim", ["chase"]) is None


@needs_db
def test_pacing_cli(simulator_client, capsys):
    assert cli.main(["pacing", "Virat Kohli", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["player_id"] == KOHLI
    assert cli.main(["pacing", KOHLI, "--no-color"]) == 0
    output = capsys.readouterr().out
    assert all(label in output for label in ("True SR", "True Avg", "True Boundary", "True Dot", "NBSR", "Quadrant"))
    assert all(bucket in output for bucket in BALLS_BUCKETS)
    assert "\x1b" not in output
    assert cli.main(["pacing", "zzzzqq"]) == 2


@needs_db
def test_simulate_cli(simulator_client, capsys):
    assert cli.main(["simulate", "--list-presets", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["presets"]) == 4
    assert cli.main(["simulate", "--preset", "0", "--venue", HYDERABAD, "--era", "all_time", "--sims", "100", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["venue_canonical"] == HYDERABAD and result["era"] == "all_time" and result["n_sims"] == 100
    assert cli.main(["simulate", "--sims", "100", "--no-color"]) == 0
    output = capsys.readouterr().out
    assert all(label in output for label in ("Win %", "SCORE DISTRIBUTIONS", "PROJECTED BATTERS", "PROJECTED BOWLERS"))
    assert "\x1b" not in output
    assert cli.main(["simulate", "--preset", "20"]) == 2
    assert cli.main(["simulate", "--venue", "zzzzqq"]) == 2
