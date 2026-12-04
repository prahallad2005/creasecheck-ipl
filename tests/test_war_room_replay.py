"""Verify recorded starts against ball-by-ball IPL data."""

import pytest
from fastapi.testclient import TestClient

from api.db import query, query_one
from api.main import app


client = TestClient(app)


@pytest.mark.parametrize(("match_id", "innings", "runs", "wickets", "target", "crease", "bowler", "result"), [
    ("1535463", 1, 238, 7, None, ("Ravindra Jadeja", "Nandre Burger"), "Sakib Hussain", "Rajasthan Royals won by 47 runs"),
    ("1529281", 2, 139, 7, 156, ("Mohammed Shami", "Himmat Singh"), "Kartik Tyagi", "Match tied — Kolkata Knight Riders won the Super Over"),
])
def test_replay_start_of_twentieth_over(match_id, innings, runs, wickets, target, crease, bowler, result):
    response = client.get(f"/api/matches/{match_id}/war-room-state", params={"innings": innings, "over": 20})
    assert response.status_code == 200
    state = response.json()
    assert (state["runs"], state["wickets"], state["target"]) == (runs, wickets, target)
    assert (state["over"], state["over_start"], state["legal_balls_bowled"], state["legal_balls_remaining"]) == (20, 19, 114, 6)
    assert state["season"] == 2026
    assert state["real_result_summary"] == result
    assert state["simulation_supported"] and state["simulation_unavailable_reason"] is None

    first = query_one("""
        SELECT batter_id, non_striker_id, bowler_id FROM deliveries
        WHERE match_id = ? AND innings = ? AND over_num = 19 AND NOT is_super_over ORDER BY ball_in_over LIMIT 1
    """, [match_id, innings])
    assert (state["striker_id"], state["non_striker_id"], state["actual_over_bowler_id"]) == tuple(first.values())
    players = state["players"]
    assert tuple(players[pid]["display_name"] for pid in first.values()) == (*crease, bowler)
    prior = query("""
        SELECT bowler_id, count(*) FILTER (WHERE is_legal_ball) AS used FROM deliveries
        WHERE match_id = ? AND innings = ? AND over_num < 19 AND NOT is_super_over GROUP BY bowler_id
    """, [match_id, innings])
    quotas = {row["bowler_id"]: row["used"] for row in prior}
    assert sum(quotas.values()) == 114
    attack = {row["player_id"]: row for row in state["bowlers"]}
    assert attack[first["bowler_id"]]["overs_left"] >= 1
    assert attack[first["bowler_id"]]["eligible_this_over"] is True
    assert attack[state["previous_over_bowler_id"]]["eligible_this_over"] is False
    assert all(attack[pid]["legal_balls_used"] == used for pid, used in quotas.items())
    unavailable = set(state["dismissed_ids"]) | {first["batter_id"], first["non_striker_id"]}
    assert set(state["available_batter_ids"]) == set(state["batting_xi"]) - unavailable
    assert set(state["batting_xi"] + state["bowling_xi"] + list(attack)) <= players.keys()
    assert first["bowler_id"] in state["bowling_xi"]
    assert len(state["batting_match_player_ids"]) == len(state["bowling_xi"]) == 12

    scenario = {key: state[key] for key in ("innings", "runs", "wickets", "target", "venue_canonical", "striker_id", "non_striker_id")}
    played = client.post("/api/tactics/simulate-over", json={**scenario, "over": state["over_start"],
        "bowler_id": first["bowler_id"], "next_batter_ids": state["available_batter_ids"], "n_sims": 10, "seed": 42})
    assert played.status_code == 200
    replay = played.json()
    assert replay["bowler_id"] == first["bowler_id"]
    assert replay["end_state"]["innings_complete"]
    assert replay["balls"][0]["striker_name"] == crease[0]


def test_first_over_has_no_previous_bowler_or_quota_use():
    response = client.get("/api/matches/1535463/war-room-state?innings=1&over=1")
    assert response.status_code == 200
    state = response.json()
    assert state["over_start"] == state["legal_balls_bowled"] == state["runs"] == state["wickets"] == 0
    assert state["legal_balls_remaining"] == 120
    assert state["previous_over_bowler_id"] is None
    assert all(row["legal_balls_used"] == 0 and row["overs_left"] == 4 for row in state["bowlers"])


@pytest.mark.parametrize(("match_id", "query_string", "code"), [
    ("unknown", "innings=1&over=20", 404),
    ("1529281", "innings=3&over=1", 422),
    ("1535463", "innings=1&over=21", 422),
    ("1535463", "innings=1&over=0", 422),
    ("1535463", "innings=1", 422),
])
def test_invalid_replay_state(match_id, query_string, code):
    assert client.get(f"/api/matches/{match_id}/war-room-state?{query_string}").status_code == code


def test_unplayed_regulation_over_returns_not_found():
    match = query_one("""
        SELECT match_id FROM deliveries WHERE innings = 2 AND NOT is_super_over
        GROUP BY match_id HAVING max(over_num) < 19 ORDER BY match_id LIMIT 1
    """)
    assert client.get(f"/api/matches/{match['match_id']}/war-room-state?innings=2&over=20").status_code == 404


def test_cross_era_scenarios_allow_opposing_versions_of_the_same_player():
    response = client.post("/api/tactics/simulate-over", json={
        "innings": 2, "over": 16, "runs": 135, "wickets": 5, "target": 180, "venue_canonical": "Wankhede Stadium, Mumbai",
        "striker_id": "dbe50b21", "non_striker_id": "740742ef", "bowler_id": "dbe50b21",
        "allow_shared_players": True, "n_sims": 10, "seed": 42,
    })
    assert response.status_code == 200
    assert response.json()["balls"][0]["striker_name"] == response.json()["balls"][0]["bowler_name"] == "Hardik Pandya"
