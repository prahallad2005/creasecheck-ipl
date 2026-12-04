"""Shared MVP formula, leaderboard, comparison and match impact contracts."""

from decimal import Decimal

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.db import DB_PATH, MODEL_DIR, query_one
from api.main import app
from models.mvp import _with_points

KOHLI, BUMRAH, NARINE = "ba607b88", "462411b3", "9d430b40"
GILL, JAISWAL, ABHISHEK = "b4b99816", "6c19c6e5", "f29185a1"
MVP = "/api/impact/mvp"
COMPARE = "/api/players/compare"

trained = pytest.mark.skipif(
    not DB_PATH.exists() or not (MODEL_DIR / "impact_match_phase.parquet").exists(),
    reason="Requires the IPL database and retrained impact tables",
)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def get(client, path, **params):
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def assert_points(row):
    assert Decimal(str(row["mvp_points"])) == sum(Decimal(str(row[k])) for k in ("bat_pts", "bowl_pts", "clutch_pts"))


def test_formula_uses_shared_scale_and_sums_rounded_components():
    score = _with_points(pd.DataFrame({
        "bat_raa": [12.32], "bowl_raa": [-3.62], "bat_wpa": [0.14], "bowl_wpa": [0.03],
        "bat_clutch": [0.042], "bowl_clutch": [-0.003],
    })).iloc[0].to_dict()
    assert score["bat_pts"] == 20.7
    assert score["bowl_pts"] == -1.8
    assert score["clutch_pts"] == 1.6
    assert score["mvp_points"] == 20.5
    assert_points(score)


@trained
@pytest.mark.parametrize("season,winner,role", [
    (2016, "David Warner", "Batter"),
    (2019, "Andre Russell", "All-rounder"),
    (2024, "Jasprit Bumrah", "Bowler"),
    (2025, "Jasprit Bumrah", "Bowler"),
    (2026, "Vaibhav Suryavanshi", "Batter"),
])
def test_season_leaders(client, season, winner, role):
    result = get(client, MVP, season=season)
    assert result["season_from"] == result["season_to"] == season
    assert result["min_matches"] == 5
    first, *rest = result["players"]
    assert first == result["leader"]
    assert (first["rank"], first["display_name"], first["role_tag"], first["is_season_mvp"]) == (1, winner, role, True)
    assert all(not p["is_season_mvp"] for p in rest)
    formula = result["formula"]
    for row in result["players"]:
        assert row["bat_pts"] == round(row["bat_raa"] + formula["bat_weight_wpa"] * row["bat_wpa"], 1)
        assert row["bowl_pts"] == round(row["bowl_raa"] + formula["bowl_weight_wpa"] * row["bowl_wpa"], 1)
        assert row["clutch_pts"] == round(formula["clutch_weight_wpa"] * row["clutch_wpa"], 1)
        assert_points(row)


@trained
def test_career_and_range_sort_keep_canonical_leader(client):
    career = get(client, MVP, limit=3)
    assert (career["season_from"], career["season_to"], career["min_matches"]) == (2008, 2026, 15)
    assert len(career["players"]) == 3
    assert not any(row["is_season_mvp"] for row in career["players"])
    ranged = get(client, MVP, season_from=2024, season_to=2026, sort="mvp_per_match", min_matches=6)
    assert (ranged["season_from"], ranged["season_to"], ranged["min_matches"]) == (2024, 2026, 6)
    assert ranged["leader"]["rank"] == 1
    values = [p["mvp_per_match"] for p in ranged["players"]]
    assert values == sorted(values, reverse=True)
    assert all(p["matches"] >= 6 for p in ranged["players"])


@trained
@pytest.mark.parametrize("phase", [None, "Powerplay"])
def test_all_rounder_match_count_is_a_union(client, phase):
    result = get(client, MVP, season=2024, limit=500, **({"phase": phase.lower()} if phase else {}))
    assert result["phase"] == phase
    narine = next(p for p in result["players"] if p["player_id"] == NARINE)
    counts = query_one("""
        SELECT count(DISTINCT match_id) FILTER (WHERE batter_id = ? AND is_batter_ball) AS bat,
               count(DISTINCT match_id) FILTER (WHERE bowler_id = ?) AS bowl,
               count(DISTINCT match_id) FILTER (WHERE (batter_id = ? AND is_batter_ball) OR bowler_id = ?) AS both
        FROM deliveries WHERE season = 2024 AND innings IN (1, 2) AND NOT is_super_over
          AND (? IS NULL OR phase = ?)
    """, [NARINE] * 4 + [phase, phase])
    assert narine["matches"] == counts["both"] < counts["bat"] + counts["bowl"]
    assert narine["mvp_per_match"] == round(narine["mvp_points"] / narine["matches"], 2)


@trained
@pytest.mark.parametrize("params", [
    {"season": 2024, "season_from": 2023}, {"season_from": 2025, "season_to": 2024},
    {"phase": "tea"}, {"sort": "wickets"},
])
def test_invalid_mvp_filters(client, params):
    assert client.get(MVP, params=params).status_code == 400


@trained
@pytest.mark.parametrize("match_id,scored", [
    ("335987", True), ("1370353", False), ("392190", True),
])
def test_match_impact_normal_rain_and_super_over(client, match_id, scored):
    result = get(client, f"/api/matches/{match_id}/impact")
    assert result["match_id"] == match_id
    assert result["wpa_scored"] is scored
    assert result["top_batter"] and result["top_bowler"]
    players = result["players"]
    assert len(players) == len({p["player_id"] for p in players})
    assert players[0]["display_name"] in result["headline_insight"]
    assert [p["rank"] for p in players] == list(range(1, len(players) + 1))
    assert [p["mvp_points"] for p in players] == sorted((p["mvp_points"] for p in players), reverse=True)
    for row in players:
        assert_points(row)
        assert sum(p["raa"] for p in row["phases"]) == pytest.approx(row["total_raa"], abs=4e-8)
        assert sum(p["wpa"] for p in row["phases"]) == pytest.approx(row["total_wpa"], abs=4e-8)
        for p in row["phases"]:
            assert_points(p)
    if not scored:
        assert all(p["total_wpa"] == p["clutch_wpa"] == 0 for p in players)
        assert any(p["total_raa"] != 0 for p in players)
    if match_id == "392190":
        assert sum(p["wpa"] for p in players[0]["phases"]) == pytest.approx(players[0]["total_wpa"], abs=4e-8)
        assert result["top_batter"]["summary"] == "42 (21)"  # Excludes Yusuf Pathan's Super Over runs.


@trained
@pytest.mark.parametrize("match_id,player,summary", [
    ("1473442", "Rahul Tewatia", "6 (2)"),
    ("1473444", "Heinrich Klaasen", "26 (17)"),
])
def test_match_mvp_counts_dismissals_at_the_non_strikers_end(client, match_id, player, summary):
    impact = get(client, f"/api/matches/{match_id}/impact")
    performance = next(row for row in impact["players"] if row["display_name"] == player)
    scorecard = get(client, f"/api/matches/{match_id}/scorecard")
    batting = next(row for innings in scorecard["innings"] for row in innings["batting"]
                   if row["player_id"] == performance["player_id"])
    assert not batting["not_out"]
    assert summary == performance["bat_summary"] == f'{batting["runs"]} ({batting["balls"]})'


@trained
def test_mvp_lookup_keeps_career_ranks_outside_the_display_limit(client):
    endpoint = "/api/impact/mvp"
    career = get(client, endpoint, limit=500)
    for pid in ("ba607b88", "740742ef"):
        expected = next(p for p in career["players"] if p["player_id"] == pid)
        limited = get(client, endpoint, limit=1, player_id=pid, sort="mvp_per_match")
        assert limited["selected_player"] == expected
        assert limited["players"][0]["player_id"] != pid


@trained
def test_2026_death_spotlight_explains_the_last_ball_win(client):
    result = get(client, "/api/impact/mvp", season=2026, phase="Death")
    leader = result["leader"]
    assert leader["display_name"] == "Rasikh Salam"
    assert (leader["bat_balls"], leader["runs"], leader["bat_pts"]) == (2, 3, 43.3)
    assert leader["bat_wpa"] == pytest.approx(0.713275, abs=1e-6)
    assert result["spotlight_match_id"] == "1529297"
    assert result["spotlight_finish_runs"] == 2


@trained
def test_match_mvp_lede_compares_the_model_to_the_official_award(client):
    agreed = get(client, "/api/matches/335987/impact")
    assert agreed["player_of_match"] == "Shane Watson"
    assert agreed["headline_insight"].startswith("Model agrees with the judges. Shane Watson")
    differs = get(client, "/api/matches/1473444/impact")
    assert differs["player_of_match"] == "Shardul Thakur"
    assert differs["headline_insight"].startswith("Model pick differs from the judges. Nicholas Pooran")
    assert "official Player of the Match Shardul Thakur (" in differs["headline_insight"]
    assert "WPA" not in differs["headline_insight"]
    losing_side = get(client, "/api/matches/1529281/impact")
    assert losing_side["headline_insight"] == (
        "Model MVP on the losing side. Mohsin Khan (5/23) led with 95.4 MVP points, "
        "ahead of official Player of the Match Rinku Singh (45.6)."
    )


@trained
def test_no_result_and_unknown_matches(client):
    no_result = query_one("SELECT match_id FROM matches WHERE result_type = 'no result' ORDER BY match_id LIMIT 1")
    match = get(client, f"/api/matches/{no_result['match_id']}/impact")
    assert not match["wpa_scored"]
    assert match["headline_insight"]
    assert client.get("/api/matches/unknown/impact").status_code == 404


@trained
def test_compare_single_season_dna_and_matched_peers(client):
    result = get(client, COMPARE, ids=f"{GILL},{JAISWAL},{ABHISHEK}", season_from=2025, season_to=2025)
    assert result["dna_basis"]["qualify_balls"] == 60
    assert result["dna_basis"]["split_min_balls"] == 20
    for player in result["players"]:
        assert player["dna_qualified"]
        assert all(v is not None for v in player["dna"].values())
        assert player["impact"]["batting"]["impact_rating"] is not None
        assert any("peer_sr" in p for p in player["by_phase"])
        assert any("peer_sr" in p for p in player["by_bowling_type"])
        point, = player["by_season"]
        assert point["season"] == 2025
        assert point["league_sr"] > 0
        assert point["mvp_points"] == player["mvp"]["mvp_points"]


@trained
def test_overall_compare_filters_and_uses_the_same_mvp_rank(client):
    ids = f"{BUMRAH},{NARINE},{KOHLI}"
    result = get(client, COMPARE, ids=ids, role="overall", season_from=2024, season_to=2024)
    bumrah, narine, kohli = result["players"]
    assert len(result["radar_axes"]) == 6
    assert all(all(v is not None for v in player["dna"].values()) for player in result["players"])
    assert bumrah["dna"]["bowling_value"] > kohli["dna"]["bowling_value"]
    assert kohli["dna"]["batting_value"] > bumrah["dna"]["batting_value"]
    assert narine["mvp"]["role_tag"] == "All-rounder"
    assert all([p["phase"] for p in r["impact_by_phase"]] == ["Powerplay", "Middle", "Death"] for r in result["players"])
    assert bumrah["mvp"]["is_season_mvp"]

    death = get(client, COMPARE, ids=ids, role="overall", season_from=2024, season_to=2024, phase="death")
    board = get(client, MVP, season=2024, phase="Death", limit=500)
    assert death["phase"] == "Death"
    ranking = {r["player_id"]: r for r in board["players"]}
    for p, all_phases in zip(death["players"], result["players"]):
        expected = ranking.get(p["player"]["player_id"])
        assert p["mvp"]["mvp_rank"] == (expected["rank"] if expected else None)
        assert p["mvp"]["mvp_pool_size"] == len(ranking)
        if expected:
            assert p["mvp"]["mvp_points"] == expected["mvp_points"]
        else:
            assert p["mvp"]["matches"] < board["min_matches"]
        assert p["mvp"]["mvp_points"] == p["impact_by_phase"][-1]["mvp_points"]
        assert p["mvp"]["mvp_points"] != all_phases["mvp"]["mvp_points"]


@trained
@pytest.mark.parametrize("start,end,balls,split", [(2024, 2026, 120, 35), (2008, 2026, 250, 60)])
def test_compare_longer_window_thresholds(client, start, end, balls, split):
    result = get(client, COMPARE, ids=f"{BUMRAH},{NARINE}", role="bowling", season_from=start, season_to=end)
    assert (result["dna_basis"]["qualify_balls"], result["dna_basis"]["split_min_balls"]) == (balls, split)
    assert all(p["dna_qualified"] for p in result["players"])
