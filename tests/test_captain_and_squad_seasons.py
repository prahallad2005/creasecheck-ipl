"""Captain controls, historical squads, and season-aware simulation entry points."""

from collections import Counter
from itertools import pairwise

import numpy as np
import pytest
from fastapi.testclient import TestClient

from api import main
from api.db import DB_PATH, MODEL_DIR
from models.ball_simulator import OUTCOMES

KOHLI = "ba607b88"
PATIDAR = "c740ea83"
RUSSELL = "bbd41817"
KRUNAL = "5b8c830e"
BUMRAH = "462411b3"
SANTNER = "e4a0deae"
ARSHDEEP = "244048f6"
WANKHEDE = "Wankhede Stadium, Mumbai"
OVER = "/api/tactics/simulate-over"
INNINGS = "/api/tactics/simulate-innings"
SEASON = "/api/simulator/season"
SQUADS = "/api/simulator/squads"
LIVE = {"innings": 2, "over": 16, "runs": 152, "wickets": 5, "target": 200, "venue_canonical": WANKHEDE,
        "striker_id": KOHLI, "non_striker_id": PATIDAR, "next_batter_ids": [RUSSELL, KRUNAL], "seed": 42}


@pytest.fixture(scope="module")
def client():
    files = ("ball_simulator.joblib", "season_rosters.json", "player_aware_wp.joblib")
    if not DB_PATH.exists() or any(not (MODEL_DIR / name).exists() for name in files):
        pytest.skip("requires the IPL database and trained simulation models")
    with TestClient(main.app) as client:
        yield client


def result(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest.fixture
def force_delivery(client, monkeypatch):
    ball = main.registry.get("ball_sim")

    def force(outcomes):
        def tables(batters, *_args):
            indices = np.array([OUTCOMES.index(outcomes.get(pid, "0")) for pid in batters])
            cdf = np.broadcast_to(np.arange(len(OUTCOMES)) >= indices[:, None], (20, 4, 4, len(batters), len(OUTCOMES)))
            cdf = cdf.transpose(0, 3, 1, 2, 4).astype(np.float32)
            return cdf, np.ones((20, 1)), np.ones((20, 1)), np.ones(len(OUTCOMES)), [(1.0, 0.0)] * 20

        monkeypatch.setattr(ball, "_simulation_tables", tables)
        monkeypatch.setattr(ball, "_scenario_chase_pressure", lambda *_args, **_kwargs: None)

    return force


def test_over_replay_consumes_exact_dugout_and_rotates_strike(client, force_delivery):
    force_delivery({KOHLI: "W", RUSSELL: "1", PATIDAR: "4"})
    request = LIVE | {"bowler_id": BUMRAH}
    replay = result(client.post(OVER, json=request))
    assert replay == result(client.post(OVER, json=request))
    assert [ball["ball_label"] for ball in replay["balls"]] == [f"16.{i}" for i in range(1, 7)]
    assert [ball["outcome"] for ball in replay["balls"]] == ["W", "1", "4", "4", "4", "4"]
    assert [ball["striker_name"] for ball in replay["balls"][:3]] == ["Virat Kohli", "Andre Russell", "Rajat Patidar"]
    assert all(ball["is_legal"] and ball["bowler_name"] == "Jasprit Bumrah" for ball in replay["balls"])
    assert replay["end_state"] == {"over": 17.0, "runs": 169, "wickets": 6, "striker_id": RUSSELL,
                                  "non_striker_id": PATIDAR, "next_batter_ids": [KRUNAL],
                                  "innings_complete": False, "result_summary": "169/6 after 17.0 overs"}
    distribution = replay["distribution"]
    assert replay["n_sims"] == 500
    assert distribution["p10_runs"] == distribution["median_runs"] == distribution["p90_runs"] == 17
    assert distribution["runs_histogram"] == [{"runs": 17, "count": 500}]
    assert distribution["wicket_prob"] == 1 and distribution["boundary_pct"] == pytest.approx(4 / 6)
    assert distribution["mean_batting_wp_after"] == pytest.approx(replay["balls"][-1]["batting_win_prob_after"], abs=0.0001)


@pytest.mark.parametrize("wickets,runs,outcome,score,wickets_after", [(5, 198, "4", 202, 5), (9, 152, "W", 152, 10)])
def test_over_stops_on_chase_or_all_out(client, force_delivery, wickets, runs, outcome, score, wickets_after):
    force_delivery({KOHLI: outcome})
    data = result(client.post(OVER, json=LIVE | {"bowler_id": BUMRAH, "over": 16.3, "n_sims": 25, "wickets": wickets,
                                               "runs": runs, "next_batter_ids": []}))
    ball, = data["balls"]
    assert ball["ball_label"] == "16.4" and ball["outcome"] == outcome
    assert data["end_state"]["innings_complete"] and data["end_state"]["over"] == 16.4
    assert data["end_state"]["runs"] == score and data["end_state"]["wickets"] == wickets_after
    assert data["distribution"]["chase_completed_prob"] == (outcome == "4")


def test_over_sample_and_distribution_use_only_remaining_legal_balls(client, force_delivery):
    force_delivery({KOHLI: "0"})
    data = result(client.post(OVER, json=LIVE | {"bowler_id": BUMRAH, "over": 16.4, "n_sims": 12}))
    assert [ball["ball_label"] for ball in data["balls"]] == ["16.5", "16.6"]
    assert data["end_state"]["over"] == 17 and data["end_state"]["striker_id"] == PATIDAR
    assert data["distribution"]["dot_pct"] == 1 and data["distribution"]["mean_runs"] == 0


@pytest.mark.parametrize("short", [False, True])
def test_innings_quota_rotation_and_relief(client, force_delivery, short):
    force_delivery({KOHLI: "1"})
    quotas = {BUMRAH: 4, SANTNER: 1 if short else 3, ARSHDEEP: 0}
    request = LIVE | {"innings": 1, "target": None, "over": 15.4, "n_sims": 30, "last_bowler_id": SANTNER,
                      "next_bowler_id": BUMRAH,
                      "bowler_quotas": [{"player_id": pid, "overs_left": count} for pid, count in quotas.items()]}
    data = result(client.post(INNINGS, json=request))
    sample = data["sample_overs"]
    assert [over["over_num"] for over in sample] == [16, 17, 18, 19, 20]
    assert sum(ball["is_legal"] for ball in sample[0]["balls"]) == 2
    assert sample[0]["bowler_id"] == BUMRAH
    assert all(a["bowler_name"] != b["bowler_name"] for a, b in pairwise(sample))
    counts = Counter(over["bowler_id"] for over in sample)
    assert all(counts[pid] <= limit for pid, limit in quotas.items())
    assert counts[None] == int(short) and bool(data["quota_note"]) == short
    assert data["p10_score"] <= data["median_score"] <= data["p90_score"]
    assert sum(row["count"] for row in data["score_distribution"]) == 30
    assert data["chase_win_prob"] is None
    result(client.post(INNINGS, json=request | {"next_bowler_id": SANTNER}), 400)
    result(client.post(INNINGS, json=request | {"next_bowler_id": ARSHDEEP}), 400)


def test_tactical_odds_and_recommendations_respond_to_captain(client):
    match = {key: value for key, value in LIVE.items() if key not in {"seed", "next_batter_ids"}}
    body = match | {"remaining_batter_ids": [RUSSELL, KRUNAL], "bowler_overs_left": {BUMRAH: 2, SANTNER: 1, ARSHDEEP: 0},
                    "next_bowler_id": BUMRAH}
    route = "/api/models/win-prob-player-aware"
    baseline = result(client.post(route, json=body))
    context = result(client.post("/api/models/win-prob", json=match))
    assert baseline["context_win_prob"] == context["batting_win_prob"]
    assert [b["player_id"] for b in baseline["skill_breakdown"]["remaining_bowlers"]] == [BUMRAH, SANTNER]
    for change in ({"striker_id": RUSSELL, "remaining_batter_ids": [KOHLI, KRUNAL]},
                   {"remaining_batter_ids": [KRUNAL, "1abb78f8"]}, {"next_bowler_id": SANTNER},
                   {"bowler_overs_left": {BUMRAH: 0, SANTNER: 2, ARSHDEEP: 0}, "next_bowler_id": SANTNER}):
        changed = result(client.post(route, json=body | change))
        assert changed["context_win_prob"] == baseline["context_win_prob"]
        assert changed["player_aware_win_prob"] != baseline["player_aware_win_prob"]
    recs = result(client.post("/api/tactics/recommend-bowler", json=match | {
        "bowler_ids": [BUMRAH, SANTNER, ARSHDEEP], "last_bowler_id": BUMRAH, "bowler_overs_left": body["bowler_overs_left"],
    }))
    assert [row["bowler_id"] for row in recs["recommendations"]] == [SANTNER]


@pytest.mark.parametrize("pid", [KOHLI, PATIDAR, RUSSELL])
@pytest.mark.parametrize("route", [OVER, INNINGS])
def test_captain_rejects_batting_and_bowling_overlap(client, pid, route):
    # Kohli bowling to Kohli, the non-striker, and a player in the batting queue.
    bowling = {"bowler_id": pid} if route == OVER else {
        "bowler_quotas": [{"player_id": BUMRAH, "overs_left": 1}, {"player_id": pid, "overs_left": 1}],
        "next_bowler_id": BUMRAH,
    }
    response = client.post(route, json=LIVE | bowling)
    assert response.status_code in (400, 422)
    assert "both the batting and bowling sides" in response.json()["detail"]


@pytest.mark.parametrize("weaker", ["1abb78f8", "9caf69a1"])
def test_next_death_bowler_materially_changes_player_aware_odds(client, weaker):
    match = {key: value for key, value in LIVE.items() if key not in {"seed", "next_batter_ids"}}
    state = match | {"remaining_batter_ids": [RUSSELL, KRUNAL],
                     "bowler_overs_left": {BUMRAH: 2, "1abb78f8": 2, "9caf69a1": 2}}
    endpoint = "/api/models/win-prob-player-aware"
    bumrah = result(client.post(endpoint, json=state | {"next_bowler_id": BUMRAH}))
    other = result(client.post(endpoint, json=state | {"next_bowler_id": weaker}))
    assert other["context_win_prob"] == bumrah["context_win_prob"]
    assert 0.015 <= other["player_aware_win_prob"] - bumrah["player_aware_win_prob"] <= 0.06


@pytest.mark.parametrize("year,count", [("2008", 8), ("2016", 8), ("2020", 8), ("2024", 10), ("2026", 10), ("2027", 10)])
def test_simulator_squads_are_season_specific_and_valid(client, year, count):
    data = result(client.get(SQUADS, params={"season": year}))
    assert data["season"] == year and data["is_pre_auction"] == (year == "2027")
    assert data["available_seasons"] == [str(year) for year in range(2008, 2028)]
    assert data["teams_count"] == len(data["squads"]) == count
    known = main.registry.get("ball_sim").players
    for squad in data["squads"].values():
        assert squad["xi_ids"] == squad["batting_order"] == [row["player_id"] for row in squad["key_xi"]]
        assert len(set(squad["xi_ids"])) == 11 and set(squad["xi_ids"]) <= known.keys()
        assert 5 <= len(squad["bowling_options"]) <= 6 and set(squad["bowling_options"]) <= set(squad["xi_ids"])
        assert squad["reserves"] and not set(squad["reserves"]).intersection(squad["xi_ids"])
    if year == "2026":
        assert data == result(client.get(SQUADS))
        assert data["label"] == "IPL 2026 Complete Squads"
        assert all(squad["purse_remaining_cr"] is None for squad in data["squads"].values())
        assert all(any(player["is_keeper"] for player in squad["key_xi"]) for squad in data["squads"].values())
    elif year == "2027":
        assert data["squads"] == result(client.get("/api/moneyball/squads"))["squads"]
    elif year == "2008":
        assert "Deccan Chargers" in data["squads"] and "Gujarat Titans" not in data["squads"]
    elif year == "2016":
        assert {"Rising Pune Supergiant", "Gujarat Lions"} <= data["squads"].keys()


@pytest.mark.parametrize("year,teams,league", [("2020", 8, 56), ("2012", 9, 72), ("2026", 10, 70), ("2027", 10, 70)])
def test_simulator_season_forecast_save_and_replay(client, year, teams, league):
    forecast = result(client.post(SEASON, json={"squad_season": year}))
    save = result(client.post("/api/simulator/season-save/init", json={"squad_season": year}))
    assert forecast["squad_season"] == save["squad_season"] == int(year)
    assert forecast["league_matches"] == league and forecast["playoff_matches"] == 4
    assert len(forecast["standings"]) == len(save["standings"]) == teams
    assert len(save["fixtures"]) == league + 4
    home_counts = Counter(row["home"] for row in save["fixtures"][:league])
    assert home_counts == Counter(row["away"] for row in save["fixtures"][:league])
    assert set(home_counts.values()) == {league // teams}
    assert all(len(probs) == teams and sum(probs) == pytest.approx(1) for probs in forecast["position_probs"].values())
    advanced = result(client.post(f"{SEASON}/save/advance", json={"save": save, "count": 1}))
    replay = result(client.post(f"{SEASON}/save/fixture", json={"save": advanced, "fixture_index": 0}))
    assert advanced["next_fixture_index"] == 1 and replay["team1_name"] == save["fixtures"][0]["home"]
    if year == "2012":
        complete = result(client.post(f"{SEASON}/save/advance", json={"save": save, "count": 76}))
        assert complete["champion"] and complete["next_fixture_index"] == 76
        assert len(complete["awards"]["team_of_tournament"]) == 11
        assert result(client.post(f"{SEASON}/save/fixture", json={"save": complete, "fixture_index": 75}))["stage"] == "Final"


def test_save_custom_xi_defaults_to_preauction_and_accepts_explicit_year(client):
    team = "Mumbai Indians"
    for year, payload in [("2027", {}), ("2020", {"squad_season": "2020"})]:
        squads = result(client.get(SQUADS, params={"season": year}))["squads"]
        overrides = {"team": team, "custom_xi_ids": squads[team]["xi_ids"]}
        save = result(client.post("/api/simulator/season-save/init", json=payload | {"overrides": overrides}))
        assert save["overrides_applied"] == overrides and save["squad_season"] == int(year)


@pytest.mark.parametrize("year_a,team_a,year_b,team_b", [
    ("2020", "Mumbai Indians", "2018", "Chennai Super Kings"),
    ("2016", "Royal Challengers Bengaluru", "2024", "Sunrisers Hyderabad"),
    ("2024", "Kolkata Knight Riders", "2020", "Mumbai Indians"),
    ("2023", "Chennai Super Kings", "2022", "Gujarat Titans"),
    ("2026", "Mumbai Indians", "2026", "Royal Challengers Bengaluru"),
])
def test_dream_matchups_play_using_selected_seasons(client, year_a, team_a, year_b, team_b):
    a = result(client.get(SQUADS, params={"season": year_a}))["squads"][team_a]
    b = result(client.get(SQUADS, params={"season": year_b}))["squads"][team_b]
    match = result(client.post("/api/simulator/matchday", json={
        "team1_name": f"{team_a} {year_a}", "team1_batters": a["batting_order"], "team1_bowlers": a["bowling_options"],
        "team2_name": f"{team_b} {year_b}", "team2_batters": b["batting_order"], "team2_bowlers": b["bowling_options"],
        "venue_canonical": a["home_venue"], "seed": 42,
    }))
    assert match["overs"] and match["momentum"]
    assert [p["player_id"] for p in match["scorecards"]["team1"]["batting"]] == a["batting_order"]
    assert [p["player_id"] for p in match["scorecards"]["team2"]["batting"]] == b["batting_order"]
