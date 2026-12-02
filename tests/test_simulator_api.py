"""Era comparisons, pacing, simulation and optional Jev integration."""

import json
from unittest.mock import Mock
from urllib.parse import quote

import pytest
import requests
from fastapi.testclient import TestClient

import cli
from api.db import DB_PATH, MODEL_DIR, query_one
from api.main import app
from api.model_registry import registry
from models import jev_router
from models.ball_simulator import BALLS_BUCKETS, ENTRY_OVERS, BallSimulatorModel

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
    for change, status in (
        ({"venue_canonical": "Unknown venue"}, 400),
        ({"team2_bowlers": ["missing", *body["team2_bowlers"][1:]]}, 404),
        ({"team1_batters": body["team1_batters"][:6]}, 422),
        ({"n_sims": 5001}, 422),
        ({"era": "pre_impact"}, 422),
    ):
        assert client.post("/api/simulator/match", json=body | change).status_code == status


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
