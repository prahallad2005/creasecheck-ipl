"""Regression coverage for scoped comparisons and the simulator's fast paths."""

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.model_registry import registry


client = TestClient(app)


@pytest.mark.parametrize(("claim", "ids", "phase", "style", "innings", "role"), [
    ("MS Dhoni is a better finisher than Kieron Pollard in the death overs", ["4a8a2e3b", "a757b0d8"], "Death", None, None, "batting"),
    ("Kohli is better than Rohit in chases", ["ba607b88", "740742ef"], None, None, 2, "batting"),
    ("Bumrah is better than Malinga in the death overs", ["462411b3", "a12e1d51"], "Death", None, None, "bowling"),
    ("AB de Villiers is better against spin than Kohli", ["c4487b84", "ba607b88"], None, "Spin", None, "batting"),
])
def test_comparison_directly_tests_named_players(claim, ids, phase, style, innings, role):
    response = client.post("/api/fact-check", json={"claim": claim})
    assert response.status_code == 200, response.text
    result = response.json()
    intent = result["parsed_intent"]
    assert intent["claim_type"] == "player_comparison"
    entities = intent["entities"]
    assert [entities["player_id"], entities["opponent_player_id"]] == ids
    assert (entities["phase"], entities["bowling_type"], entities["innings"], entities["role"]) == (
        phase, style, innings, role)
    first, second, peer = result["comparison_chart"]
    assert [first["label"], second["label"]] == [entities["display_name"], entities["opponent_display_name"]]
    assert peer["label"] == "Matched peer par"
    assert result["primary_metric"]["baseline"] == second["value"]
    assert result["comparison_lenses"][0]["sample"] > 30
    assert result["statistics"]["interval_target"] == "gap"
    assert result["statistics"]["comparison_matches"] > 1


def test_wankhede_leaderboard_lowers_default_minimum_and_keeps_scope():
    claim = "top 5 death bowlers at Wankhede since 2023"
    route = client.post("/api/jev/route", json={"text": claim}).json()
    assert route["route_tab"] == "fact-check"
    response = client.post("/api/fact-check", json={"claim": "best death bowler at Wankhede since 2023"})
    assert response.status_code == 200, response.text
    result = response.json()
    board = result["leaderboard"]
    assert board["metric_key"] == "economy" and board["rows"]
    query = board["statsguru_query"]
    assert (query["ground"], query["phase"], query["season_from"]) == ("Wankhede Stadium, Mumbai", "Death", 2023)
    assert board["min_sample"] in {100, 60, 30, 12}
    assert f"at least {board['min_sample']} balls" in result["explanation"]
    assert all(row["balls"] >= board["min_sample"] for row in board["rows"])


def test_comparison_keeps_ground_playoffs_and_unicode_season_range():
    claim = "Dhoni is better than Pollard at Wankhede in death overs in the 2018–2022 playoffs while chasing"
    response = client.post("/api/fact-check", json={"claim": claim})
    assert response.status_code == 200, response.text
    intent = response.json()["parsed_intent"]
    assert intent["claim_type"] == "player_comparison"
    entities = intent["entities"]
    assert (entities["ground"], entities["phase"], entities["stage"], entities["seasons"], entities["innings"]) == (
        "Wankhede Stadium, Mumbai", "Death", "Playoffs", [2018, 2022], 2)


@pytest.mark.parametrize(("claim", "metric", "filters"), [
    ("who has the best economy in powerplay since 2023", "economy", {"phase": "Powerplay", "season_from": 2023}),
    ("who scores fastest against spin in middle overs", "strike_rate", {"bowling_category": "Spin", "phase": "Middle"}),
    ("who has the most runs while chasing", "runs", {"innings": 2}),
    ("who has the best strike rate in IPL finals", "strike_rate", {"stage": "final"}),
    ("who has the highest average against pace", "average", {"bowling_category": "Pace"}),
    ("which team chases best at Chinnaswamy", "chase_win_pct", {"innings": 2, "ground": "M. Chinnaswamy Stadium, Bengaluru"}),
    ("who took the most wickets in 2024", "wickets", {"season_from": 2024, "season_to": 2024}),
    ("most sixes in death overs", "sixes", {"phase": "Death"}),
    ("highest strike rate vs Bumrah", "strike_rate", {"vs_bowler_id": "462411b3"}),
    ("most wickets in powerplay", "wickets", {"phase": "Powerplay"}),
    ("best batter against Rashid Khan", "strike_rate", {"vs_bowler_id": "5f547c8b"}),
])
def test_open_questions_keep_filters(claim, metric, filters):
    response = client.post("/api/fact-check", json={"claim": claim})
    assert response.status_code == 200, response.text
    board = response.json()["leaderboard"]
    assert board["metric_key"] == metric and board["rows"]
    assert filters.items() <= board["statsguru_query"].items()


def test_home_moneyball_highlights():
    response = client.get("/api/moneyball/highlights")
    assert response.status_code == 200, response.text
    highlights = response.json()
    top, bargains = highlights["top_war"], highlights["bargains"]
    assert len(top) == 5 and len(bargains) == 5
    assert bargains[0]["value_tier"] == "High-Value Bargain"
    assert len({row["player_id"] for row in bargains}) == 5
    assert [row["recent_war_per_season"] for row in top] == sorted(
        (row["recent_war_per_season"] for row in top), reverse=True)
    assert len(response.content) < 4500


def test_batch_player_briefs_keep_id_order_and_bowling_workload():
    ids = ["462411b3", "4a8a2e3b", "462411b3"]
    response = client.get("/api/players/brief", params={"ids": ",".join(ids)})
    assert response.status_code == 200, response.text
    bowl, bat = response.json()["players"]
    assert [bowl["player_id"], bat["player_id"]] == ids[:2]
    assert bowl["display_name"] == "Jasprit Bumrah"
    assert bowl["career_bowl_balls"] > bowl["recent_bowl_balls"] > 0
    assert bat["recent_bowl_balls"] == 0


def test_squad_cache_skips_historical_lookup_and_guards_serving_data(monkeypatch):
    season = registry.get("season")
    original = season.get_simulator_squads("2016")
    lookups = season._simulator_squads.cache_info()
    monkeypatch.setattr(season, "_exact_season_appearances", lambda *_: pytest.fail("repeated squad lookup"))
    modified = season.get_simulator_squads(2016)
    modified["squads"].clear()
    assert season.get_simulator_squads("2016") == original
    assert season._simulator_squads.cache_info().hits == lookups.hits + 2


def test_entry_point_cache_uses_request_values_and_protects_results():
    model = registry.get("ball_sim")
    settings = ("bbd41817", "Wankhede Stadium, Mumbai", ["462411b3", "a818c1be"])
    first = model.optimize_entry_point(*settings, seed=613)
    hits = model._entry_point_cached.cache_info().hits
    second = model.optimize_entry_point(*settings, seed=613)
    assert first == second and first["n_sims"] == 400
    second["curve"].clear()
    assert model.optimize_entry_point(*settings, seed=613)["curve"] == first["curve"]
    assert model._entry_point_cached.cache_info().hits == hits + 2
