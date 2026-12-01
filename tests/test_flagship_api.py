"""Integration coverage for the four flagship models and their CLI commands."""

import importlib.util
import json
import sys

import pytest
from fastapi.testclient import TestClient

import cli
from api import db, main, model_registry

KOHLI = "ba607b88"
DHONI = "4a8a2e3b"
BUMRAH = "462411b3"
MI = "Mumbai Indians"
RCB = "Royal Challengers Bengaluru"
WANKHEDE = "Wankhede Stadium, Mumbai"
UNKNOWN = "unknown-player-id"

WP = "/api/models/win-prob-player-aware"
QUADRANTS = "/api/bowling/quadrants"
WAR = "/api/moneyball/war"
AGE_CURVES = "/api/moneyball/age-curves"
GAPS = "/api/moneyball/squad-gaps"
SUB = "/api/tactics/impact-sub"
SEASON = "/api/simulator/season"
LIVE = {"innings": 2, "over": 12.3, "runs": 114, "wickets": 4, "target": 204, "venue_canonical": WANKHEDE}


def strict_json(text):
    def reject(token):
        raise AssertionError(f"non-standard JSON constant {token}")

    return json.loads(text, parse_constant=reject)


def body(response, status=200):
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith("application/json")
    return strict_json(response.text)


@pytest.fixture(scope="module")
def client():
    artifacts = (
        "metrics.json", "player_aware_wp.joblib", "player_aware_wp_metrics.json", "bowler_analytics.parquet",
        "bowling_analytics_metrics.json", "left_right_partnerships.json", "ipl_war.parquet",
        "ipl_moneyball_metrics.json", "season_rosters.json", "impact_sub_history.json", "ball_simulator.joblib",
        "win_probability.joblib",
    )
    if not db.DB_PATH.is_file() or any(not (db.MODEL_DIR / name).is_file() for name in artifacts):
        pytest.skip("requires the IPL database and trained flagship artifacts")
    with TestClient(main.app) as client:
        yield client


@pytest.fixture(scope="module")
def squads(client):
    return body(client.get("/api/moneyball/squads"))["squads"]


@pytest.fixture(scope="module")
def squad_request(squads):
    return {"team_name": MI, "current_xi_ids": squads[MI]["xi_ids"], "venue_canonical": squads[MI]["home_venue"]}


@pytest.fixture(scope="module")
def sub_request(client, squads):
    batters = squads[RCB]["xi_ids"]
    bowlers = squads[MI]["bowling_options"]
    participants = set(batters + bowlers)
    subs = body(client.get(WAR, params={"role": "Batter"}))["players"]
    candidates = [player["player_id"] for player in subs if player["player_id"] not in participants][:2]
    return LIVE | {"batting_team_batters": batters, "bowling_team_bowlers": bowlers, "sub_candidates": candidates}


def test_player_aware_win_probability(client):
    neutral = body(client.post(WP, json=LIVE))
    assert neutral["player_aware_win_prob"] == neutral["context_win_prob"]
    result = body(client.post(WP, json=LIVE | {
        "venue_canonical": WANKHEDE.lower(), "striker_id": KOHLI, "non_striker_id": DHONI,
        "remaining_batter_ids": [KOHLI, DHONI], "remaining_bowler_ids": [BUMRAH],
    }))
    assert result["target"] == 204 and result["balls_remaining"] == 45
    assert result["context_win_prob"] == neutral["context_win_prob"]
    assert result["player_aware_win_prob"] == result["batting_win_prob"]
    assert result["batting_win_prob"] + result["bowling_win_prob"] == pytest.approx(1)
    assert result["player_skill_delta"] == pytest.approx(result["batting_win_prob"] - result["context_win_prob"])
    skills = result["skill_breakdown"]
    assert skills["striker"]["player_id"] == KOHLI
    assert skills["non_striker"]["player_id"] == DHONI
    assert [p["player_id"] for p in skills["remaining_bowlers"]] == [BUMRAH]


@pytest.mark.parametrize("params,status", [
    ({"venue_canonical": "unknown ground"}, 400), ({"striker_id": UNKNOWN}, 404),
    ({"non_striker_id": UNKNOWN}, 404), ({"remaining_batter_ids": [UNKNOWN]}, 404),
    ({"remaining_bowler_ids": [UNKNOWN]}, 404), ({"over": 12.6}, 422), ({"runs": -1}, 422),
])
def test_player_aware_rejects_invalid_input(client, params, status):
    assert body(client.post(WP, json=LIVE | params), status)["detail"]


def test_bowling_quadrants_and_profile(client):
    quadrant = "All-Round Elite"
    params = {"quadrant": quadrant, "bowling_category": "Pace", "min_balls": 500, "limit": 5, "sort": "raw_econ"}
    result = body(client.get(QUADRANTS, params=params))
    rows = result["bowlers"]
    assert (result["sort"], result["quadrant"], result["min_balls"], result["total"]) == ("raw_econ", quadrant, 500, 5)
    assert all(r["bowler_quadrant"] == quadrant and r["bowling_category"] == "Pace" and r["balls"] >= 500 for r in rows)
    assert [r["raw_econ"] for r in rows] == sorted(r["raw_econ"] for r in rows)
    profile = body(client.get(f"/api/bowling/player/{BUMRAH}"))
    assert profile["player_id"] == BUMRAH and profile["balls"] > 500
    assert profile["spell_overs"] == strict_json(profile["spell_overs_json"])
    assert body(client.get(QUADRANTS, params={"sort": "bad-sort"}), 400)["detail"]
    assert "Unknown player" in body(client.get(f"/api/bowling/player/{UNKNOWN}"), 404)["detail"]
    assert "no bowling data" in body(client.get(f"/api/bowling/player/{DHONI}"), 404)["detail"]


def test_left_right_partnerships(client):
    result = body(client.get("/api/partnerships/left-right"))
    overall = result["overall"]
    assert overall["left_right"]["balls"] > 0
    assert overall["same_hand"]["balls"] == overall["rr"]["balls"] + overall["ll"]["balls"]


def test_moneyball_war_filters_and_order(client):
    params = {"role": "Bowler", "nationality": "overseas", "limit": 5, "active_since": 2024, "min_balls": 400}
    result = body(client.get(WAR, params=params))
    rows = result["players"]
    assert {key: value for key, value in result.items() if key != "players"} == {
        "sort": "recent_fair_cr", "nationality": "overseas", "role": "Bowler", "active_since": 2024, "total": 5,
    }
    assert len(rows) == result["total"]
    assert all(r["primary_role"] == "Bowler" and r["is_overseas"] and r["last_season"] >= 2024 and r["balls"] >= 400
               for r in rows)
    assert [r["recent_fair_cr"] for r in rows] == sorted((r["recent_fair_cr"] for r in rows), reverse=True)
    for param in ("sort", "role", "nationality", "stage"):
        assert body(client.get(WAR, params={param: "invalid"}), 400)["detail"]


@pytest.mark.parametrize("sort", ["win_now_fair_cr", "projected_3yr_war"])
def test_moneyball_war_age_filter_and_sorts(client, sort):
    rows = body(client.get(WAR, params={"sort": sort, "stage": "Ascending", "limit": 10}))["players"]
    assert len(rows) == 10
    assert all(row["career_stage"] == "Ascending" and row["age"] < 25 for row in rows)
    assert [row[sort] for row in rows] == sorted((row[sort] for row in rows), reverse=True)
    for row in rows:
        assert row["projected_3yr_war"] == pytest.approx(3 * row["recent_war_per_season"] * row["age_curve_multiplier"])
        assert row["win_now_fair_cr"] >= 0.30


def test_moneyball_age_curves(client):
    curves = body(client.get(AGE_CURVES))
    assert curves["ages"] == list(range(19, 41))
    for group, min_peak, max_peak in (("batter", 26, 30), ("pace", 24, 29), ("spin", 26, 32)):
        peak = curves["peak_ages"][group]
        assert min_peak <= peak <= max_peak
        values = curves[group]
        assert len(values) == len(curves["ages"])
        assert 0.68 <= min(values) < max(values) == 1
        assert values[curves["ages"].index(peak)] == 1
        assert values[-1] < values[-5]
    assert curves["spin"][-1] > curves["pace"][-1]
    assert "consecutive-season" in curves["method"]


def test_default_squads(squads):
    assert len(squads) == 10
    assert squads[MI]["home_venue"] == WANKHEDE
    assert BUMRAH in squads[MI]["xi_ids"]
    for team, squad in squads.items():
        assert squad["team"] == team and squad["venue_canonical"] == squad["home_venue"]
        assert len(set(squad["xi_ids"])) == 11
        assert set(squad["bowling_options"]) <= set(squad["xi_ids"])


def test_squad_gaps_and_validation(client, squad_request):
    result = body(client.post(GAPS, json=squad_request | {"budget_cr": 7, "role_filter": "Bowler", "limit": 3}))
    assert result["team"] == MI and result["venue_canonical"] == WANKHEDE
    assert len(result["detected_gaps"]) == len(result["recommendations"]) == 3
    for row in result["recommendations"]:
        assert row["player_id"] not in squad_request["current_xi_ids"]
        assert row["primary_role"] == "Bowler" and 0 < row["fair_auction_cr"] <= 7
    xi = squad_request["current_xi_ids"]
    for changes, status in (({"venue_canonical": "unknown ground"}, 400), ({"role_filter": "invalid"}, 400),
                            ({"current_xi_ids": [*xi[:-1], UNKNOWN]}, 404), ({"current_xi_ids": xi[:6]}, 422),
                            ({"current_xi_ids": xi + xi[:5]}, 422)):
        assert body(client.post(GAPS, json=squad_request | changes), status)["detail"]
    extra_player = next(player_id for player_id in (KOHLI, DHONI) if player_id not in xi)
    assert "up to 11" in body(client.post(GAPS, json=squad_request | {"current_xi_ids": [*xi, extra_player]}), 400)["detail"]


def test_impact_sub_history(client, squads):
    result = body(client.get(f"{SUB}/history"))
    assert {row["team"] for row in result} == set(squads)
    for row in result:
        assert 0 < row["impact_sub_matches"] <= row["matches_2023_26"]
        assert row["most_used_subs"]


def test_live_impact_sub(client, sub_request):
    result = body(client.post(SUB, json=sub_request | {"side": "batting", "n_sims": 100}))
    assert result["side"] == "batting" and result["n_sims"] == 100
    assert {p["player_id"] for p in result["recommendations"]} == set(sub_request["sub_candidates"])
    for row in result["recommendations"]:
        assert row["side"] == "batting" and row["replaced_player_id"] == sub_request["batting_team_batters"][-1]
        assert row["wp_gain_vs_no_sub"] == pytest.approx(row["expected_win_prob"] - result["no_sub_win_prob"], abs=1e-6)


@pytest.mark.parametrize("changes,status", [
    ({"venue_canonical": "unknown ground"}, 400), ({"sub_candidates": [UNKNOWN]}, 404),
    ({"batting_team_batters": [UNKNOWN] * 7}, 404), ({"bowling_team_bowlers": [UNKNOWN] * 5}, 404),
    ({"target": None}, 400), ({"sub_candidates": []}, 422), ({"sub_candidates": [KOHLI] * 9}, 422),
    ({"n_sims": 2001}, 422),
])
def test_impact_sub_rejects_invalid_input(client, sub_request, changes, status):
    assert body(client.post(SUB, json=sub_request | changes), status)["detail"]


def test_season_baseline_and_bumrah_injury(client):
    baseline = body(client.post(SEASON, json={}))
    assert baseline["n_seasons"] == 300 and baseline["era"] == "impact_sub" and baseline["seed"] == 42
    assert baseline["league_matches"] == 70 and baseline["playoff_matches"] == 4
    assert baseline["overrides_applied"] is None and len(baseline["standings"]) == 10
    assert sum(row["title_prob"] for row in baseline["standings"]) == pytest.approx(1)
    assert sum(row["playoff_prob"] for row in baseline["standings"]) == pytest.approx(4)

    result = body(client.post(SEASON, json={"overrides": {"team": MI, "remove_player_id": BUMRAH}}))
    applied = result["overrides_applied"]
    assert applied["team"] == MI and applied["remove_player_id"] == BUMRAH and applied["replacement_from_reserves"]
    mumbai = next(row for row in result["standings"] if row["team"] == MI)
    players = {p["player_id"] for p in mumbai["key_xi"]}
    assert BUMRAH not in players and applied["replacement_player_id"] in players
    comparison = next(row for row in result["baseline_comparison"] if row["team"] == MI)
    before = next(row for row in baseline["standings"] if row["team"] == MI)
    assert comparison["avg_wins_delta"] == pytest.approx(mumbai["avg_wins"] - before["avg_wins"], abs=1e-6)
    assert comparison["avg_wins_delta"] < 0


@pytest.mark.parametrize("payload,status", [
    ({"overrides": {"team": MI, "remove_player_id": UNKNOWN}}, 404),
    ({"overrides": {"team": MI, "remove_player_id": BUMRAH, "replacement_player_id": UNKNOWN}}, 404),
    ({"overrides": {"team": "unknown franchise", "remove_player_id": BUMRAH}}, 400),
    ({"overrides": {"team": MI, "remove_player_id": BUMRAH, "replacement_player_id": BUMRAH}}, 400),
    ({"n_seasons": 99}, 422), ({"n_seasons": 2001}, 422),
])
def test_season_rejects_invalid_input(client, payload, status):
    assert body(client.post(SEASON, json=payload), status)["detail"]


def test_models_ready_requires_metrics_and_both_core_artifacts(tmp_path, monkeypatch):
    monkeypatch.setattr(model_registry, "MODEL_DIR", tmp_path)
    monkeypatch.setattr(model_registry, "METRICS_PATH", tmp_path / "metrics.json")
    assert model_registry.models_ready() is False
    (tmp_path / "metrics.json").write_text("{}", encoding="utf-8")
    assert model_registry.models_ready() is False
    assert body(TestClient(main.app).get("/api/health"))["models_ready"] is False
    (tmp_path / "win_probability.joblib").touch()
    assert model_registry.models_ready() is False
    (tmp_path / "matchup_model.joblib").touch()
    assert model_registry.models_ready() is True


def test_flagship_model_metrics(client):
    metrics = body(client.get("/api/models/metrics"))
    assert {"win_probability", "matchup", "impact", "ball_simulator", "featured_claims"} <= metrics.keys()
    assert metrics["player_aware_wp"]["player_aware"]
    assert metrics["bowling_analytics"]["bowlers"] > 0
    assert metrics["ipl_moneyball"]["players"] > 0
    assert metrics["season_simulator"]["league_fixtures"] == 70


def test_built_frontend_cannot_handle_unknown_api_paths(tmp_path, monkeypatch):
    dist = tmp_path / "web" / "dist"
    (dist / "api").mkdir(parents=True)
    (dist / "index.html").write_text("<html>CreaseCheck fixture</html>", encoding="utf-8")
    (dist / "api" / "does-not-exist").write_text("static content", encoding="utf-8")
    monkeypatch.setattr(db, "ROOT", tmp_path)
    spec = importlib.util.spec_from_file_location("api._flagship_spa_test", main.__file__)
    spa = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, spa)
    spec.loader.exec_module(spa)

    with TestClient(spa.app) as client:
        assert "CreaseCheck fixture" in client.get("/").text
        assert "models_ready" in body(client.get("/api/health"))
        assert "/api/{path}" not in body(client.get("/openapi.json"))["paths"]
        for method in ("GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            assert body(client.request(method, "/api/does-not-exist"), 404) == {"detail": "Not Found"}
        wrong_method = client.post("/api/health")
        assert body(wrong_method, 405) == {"detail": "Method Not Allowed"}
        assert wrong_method.headers["Allow"] == "GET"


def test_war_cli(client, capsys):
    args = ["war", "--role", "Bowler", "--nationality", "india", "--limit", "3"]
    assert cli.main(args + ["--json"]) == 0
    result = strict_json(capsys.readouterr().out)
    assert result == body(client.get(WAR, params={"role": "Bowler", "nationality": "india", "limit": 3}))
    assert cli.main(args + ["--no-color"]) == 0
    output = capsys.readouterr().out
    assert "Career WAR" in output and "Fair price (cr)" in output and "\x1b" not in output
    assert result["players"][0]["full_name"] in output


def test_season_cli(client, capsys):
    assert cli.main(["season", "--seasons", "100", "--era", "all_time", "--json"]) == 0
    baseline = strict_json(capsys.readouterr().out)
    assert baseline["era"] == "all_time" and baseline["n_seasons"] == 100 and baseline["overrides_applied"] is None
    injury = ["season", "--seasons", "100", "--remove-team", MI, "--remove-player", "Bumrah"]
    assert cli.main(injury + ["--json"]) == 0
    result = strict_json(capsys.readouterr().out)
    applied = result["overrides_applied"]
    assert applied["remove_player_id"] == BUMRAH and applied["replacement_from_reserves"]
    explicit = injury + ["--replace-with", applied["replacement_player_id"]]
    assert cli.main(explicit + ["--json"]) == 0
    replaced = strict_json(capsys.readouterr().out)
    assert replaced["baseline_comparison"] == result["baseline_comparison"]
    assert not replaced["overrides_applied"]["replacement_from_reserves"]
    assert cli.main(explicit + ["--no-color"]) == 0
    output = capsys.readouterr().out
    assert "Title %" in output and "Bumrah" in output and "\x1b" not in output
    assert cli.main(["season", "--remove-player", "Bumrah"]) == 2
    out, err = capsys.readouterr()
    assert not out and "require both --remove-team and --remove-player" in err
