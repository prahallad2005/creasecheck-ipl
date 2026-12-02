"""Integration coverage for the four flagship models and their CLI commands."""

import hashlib
import importlib.util
import json
import sys
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

import cli
from api import db, main, model_registry

KOHLI = "ba607b88"
DHONI = "4a8a2e3b"
DE_VILLIERS = "c4487b84"
BUMRAH = "462411b3"
MI = "Mumbai Indians"
CSK = "Chennai Super Kings"
RCB = "Royal Challengers Bengaluru"
WANKHEDE = "Wankhede Stadium, Mumbai"
UNKNOWN = "unknown-player-id"

WP = "/api/models/win-prob-player-aware"
QUADRANTS = "/api/bowling/quadrants"
WAR = "/api/moneyball/war"
AGE_CURVES = "/api/moneyball/age-curves"
TWINS = "/api/moneyball/twins"
ROSTER_EVAL = "/api/moneyball/roster-eval"
AUCTION_POOL = "/api/moneyball/auction-pool"
FEATURED = "/api/fact-check/featured"
POWER_TIERS = "/api/teams/power-tiers"
DIMENSIONS = {"pp_bat", "middle_bat", "death_bat", "pp_bowl", "middle_spin", "death_bowl"}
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


@pytest.mark.parametrize("sort", ["value_score", "trajectory_delta"])
def test_scouting_leaderboard_filters(client, sort):
    params = {"sort": sort, "tier": "Core Starter", "archetype": "Powerplay Enforcer", "max_cr": 15}
    rows = body(client.get(WAR, params=params))["players"]
    assert rows and [row[sort] for row in rows] == sorted((row[sort] for row in rows), reverse=True)
    for row in rows:
        assert row["archetype"] == params["archetype"] and row["value_tier"] == params["tier"]
        assert row["recent_fair_cr"] <= params["max_cr"]
        assert 0 <= row["availability_factor"] <= 1
        assert [point["season"] for point in row["season_war_series"]] == list(range(2022, 2027))
        assert "season_war_json" not in row
    assert body(client.get(WAR, params={"max_cr": -1}), 422)["detail"]


def test_statistical_twins(client):
    result = body(client.get(f"{TWINS}/{BUMRAH}", params={"limit": 3}))
    target = result["target"]
    assert target["player_id"] == BUMRAH and target["primary_role"] == "Bowler"
    assert set(target["dna"]) == DIMENSIONS
    assert len(result["twins"]) == len(result["cheaper_replacements"]) == 3
    sims = [row["similarity_pct"] for row in result["twins"]]
    assert sims == sorted(sims, reverse=True)
    for row in result["twins"] + result["cheaper_replacements"]:
        assert row["player_id"] != BUMRAH and row["primary_role"] == target["primary_role"]
        assert 0 <= row["similarity_pct"] <= 100 and row["last_season"] >= 2024
        assert set(row["dna"]) == DIMENSIONS and all(0 <= pct <= 100 for pct in row["dna"].values())
        assert 2 <= len(row["shared_traits"]) <= 3
        assert len(row["season_war_series"]) == 5
        assert row["savings_cr"] == pytest.approx(target["recent_fair_cr"] - row["recent_fair_cr"])
    assert target["archetype"] == "Death Specialist" and result["target_qualified"]
    assert result["twins"] == result["style_twins"] and max(sims) < 55
    assert all(row["below_style_threshold"] and row["similarity_pct"] < 55
               and row["recent_fair_cr"] < target["recent_fair_cr"] for row in result["cheaper_replacements"])
    cheap = body(client.get(f"{TWINS}/{BUMRAH}", params={"cheaper_only": True, "limit": 3}))
    assert cheap["twins"] == [] and cheap["cheaper_replacements"] == result["cheaper_replacements"]
    assert result["aggregate_bundles"] and result["domestic_aggregate_bundle"]["overseas_added"] == 0
    assert "Unknown player" in body(client.get(f"{TWINS}/{UNKNOWN}"), 404)["detail"]
    assert body(client.get(f"{TWINS}/{BUMRAH}", params={"limit": 0}), 422)["detail"]


def test_twins_domestic_only_and_inactive_target(client):
    result = body(client.get(f"{TWINS}/{BUMRAH}", params={"domestic_only": True}))
    assert result["target_qualified"]
    assert result["twins"] and result["cheaper_replacements"] and result["aggregate_bundles"]
    assert all(not row["is_overseas"] for row in result["twins"] + result["cheaper_replacements"])
    for bundle in result["aggregate_bundles"]:
        assert bundle["overseas_added"] == 0 and all(not row["is_overseas"] for row in bundle["players"])
        assert bundle["slots_used"] == len(bundle["players"])
        assert bundle["total_cost_cr"] < result["target"]["recent_fair_cr"]
        assert set(bundle["phase_coverage"]) == {"pp", "middle", "death"}
    inactive = body(client.get(f"{TWINS}/{DE_VILLIERS}"))
    assert inactive["target"]["player_id"] == DE_VILLIERS and inactive["target_qualified"] is False
    assert inactive["twins"] == inactive["aggregate_bundles"] == inactive["cheaper_replacements"] == []


def test_roster_evaluation_and_swaps(client, squads):
    squad = squads[CSK]
    request = {"team_name": CSK, "xi_ids": squad["xi_ids"], "venue_canonical": squad["home_venue"]}
    baseline = body(client.post(ROSTER_EVAL, json=request))
    xi = baseline["xi_players"]
    assert [row["player_id"] for row in xi] == squad["xi_ids"]
    assert baseline["xi_spend_cr"] == pytest.approx(sum(row["recent_fair_cr"] for row in xi))
    assert baseline["remaining_cap_cr"] == pytest.approx(120 - baseline["xi_spend_cr"])
    assert baseline["xi_cap_target_cr"] == 95
    assert baseline["overseas_count"] == sum(row["is_overseas"] for row in xi)
    assert baseline["overseas_compliant"] and baseline["cap_compliant"]
    assert set(row["dimension"] for row in baseline["balance_matrix"]) == DIMENSIONS
    assert len(baseline["detected_gaps"]) == 3
    for row in baseline["balance_matrix"]:
        assert 0 <= row["percentile"] <= 100 and row["gap_severity"] >= 0
        status = "strength" if row["percentile"] >= 65 else "gap" if row["percentile"] < 35 else "average"
        assert row["status"] == status
    assert baseline["projection"]["wins_delta"] == baseline["projection"]["playoff_prob_delta"] == 0
    assert baseline["projection"]["xi_total_war"] == pytest.approx(
        sum(row["recent_war_per_season"] for row in xi), abs=0.00005,
    )

    depth = min((row for row in xi if not row["is_overseas"]), key=lambda row: row["recent_war_per_season"])
    original_id = depth["player_id"]
    recommendations = body(client.post(ROSTER_EVAL, json=request | {"swap_slot_player_id": original_id}))
    candidate = next(row for row in recommendations["suggested_swaps"] if row["player_id"] == BUMRAH)
    assert candidate["net_cap_delta_cr"] == pytest.approx(candidate["recent_fair_cr"] - depth["recent_fair_cr"])
    upgraded_ids = [BUMRAH if player_id == original_id else player_id for player_id in squad["xi_ids"]]
    upgraded = body(client.post(ROSTER_EVAL, json=request | {
        "xi_ids": upgraded_ids, "swap_slot_player_id": BUMRAH, "cap_cr": baseline["xi_spend_cr"], "limit": 100,
    }))
    assert not upgraded["cap_compliant"]
    assert upgraded["projection"]["projected_wins"] == pytest.approx(candidate["projected_wins_if_swapped"])
    assert 0.8 <= upgraded["projection"]["wins_delta"] <= 1.0
    assert 0.09 <= upgraded["projection"]["playoff_prob_delta"] <= 0.12
    downgrade = next(row for row in upgraded["suggested_swaps"] if row["player_id"] == original_id)
    assert downgrade["marginal_wins_added"] < 0
    assert downgrade["projected_wins_if_swapped"] == pytest.approx(baseline["projection"]["projected_wins"])

    full_cap = body(client.post(ROSTER_EVAL, json=request | {"cap_cr": baseline["xi_spend_cr"],
                                                           "swap_slot_player_id": original_id}))
    assert full_cap["remaining_cap_cr"] == 0 and full_cap["cap_compliant"]
    assert all(row["net_cap_delta_cr"] <= 0 for row in full_cap["suggested_swaps"])


def test_roster_validation(client, squads):
    squad = squads[MI]
    xi = squad["xi_ids"]
    request = {"team_name": MI, "xi_ids": xi, "venue_canonical": squad["home_venue"]}
    for params, status in (
        ({"xi_ids": xi[:6]}, 422), ({"xi_ids": [*xi[:-1], xi[0]]}, 422), ({"cap_cr": -1}, 422),
        ({"xi_ids": [*xi[:-1], UNKNOWN]}, 404), ({"swap_slot_player_id": UNKNOWN}, 404),
        ({"swap_slot_player_id": KOHLI}, 400), ({"venue_canonical": "unknown ground"}, 400),
        ({"team_name": "unknown franchise"}, 400),
    ):
        assert body(client.post(ROSTER_EVAL, json=request | params), status)["detail"]


def test_roster_impact_sub_and_overseas_repair(client, squads):
    squad = squads[MI]
    request = {"team_name": "MI", "xi_ids": squad["xi_ids"], "venue_canonical": squad["home_venue"]}
    result = body(client.post(ROSTER_EVAL, json=request | {"impact_sub_id": KOHLI}))
    assert result["team"] == MI
    assert result["impact_sub_player"]["player_id"] == KOHLI
    assert KOHLI not in [row["player_id"] for row in result["xi_players"]]
    assert KOHLI in [row["player_id"] for row in result["post_sub_xi_players"]]
    assert len(result["post_sub_xi_players"]) == 11
    flags = {"has_keeper", "has_20_overs", "overseas_compliant", "cap_compliant"}
    assert all(isinstance(result["validity"][flag], bool) for flag in flags)
    assert isinstance(result["validity"]["bowling_options_count"], int)
    assert body(client.post(ROSTER_EVAL, json=request | {"impact_sub_id": UNKNOWN}), 404)["detail"]

    xi = result["xi_players"]
    overseas = body(client.get(WAR, params={"nationality": "overseas"}))["players"]
    additions = iter(row["player_id"] for row in overseas if row["player_id"] not in squad["xi_ids"])
    needed = 5 - result["overseas_count"]
    repair_xi = []
    for row in xi:
        if needed and not row["is_overseas"]:
            repair_xi.append(next(additions))
            needed -= 1
        else:
            repair_xi.append(row["player_id"])
    repair = body(client.post(ROSTER_EVAL, json=request | {"xi_ids": repair_xi}))
    assert repair["overseas_count"] == 5 and not repair["validity"]["overseas_compliant"]
    assert repair["suggested_swaps"] and all(not row["is_overseas"] for row in repair["suggested_swaps"])
    fixed_xi = [repair["suggested_swaps"][0]["player_id"] if pid == repair["swap_slot_player_id"] else pid
                for pid in repair_xi]
    fixed = body(client.post(ROSTER_EVAL, json=request | {"xi_ids": fixed_xi}))
    assert fixed["overseas_count"] == 4 and fixed["validity"]["overseas_compliant"]


def test_auction_pool(client, squads):
    data = body(client.get(AUCTION_POOL))
    assert (data["purse_cr"], data["xi_target_cr"], data["overseas_limit"], data["squad_target"]) == (120, 95, 4, 15)
    assert data["increment_ladder"][-1]["up_to_cr"] is None
    assert all(step["increment_cr"] > 0 for step in data["increment_ladder"])
    franchises = data["franchises"]
    assert len(franchises) == 10 and {row["team"] for row in franchises} == set(squads)
    retained = set()
    for row in franchises:
        core = row["retained_core"]
        assert len(core) == 4 and row["home_venue"] == squads[row["team"]]["home_venue"]
        ids = {player["player_id"] for player in core}
        assert ids <= set(squads[row["team"]]["xi_ids"]) and len(ids) == 4
        assert not ids & retained
        retained.update(ids)
        assert row["remaining_purse_cr"] == pytest.approx(120 - sum(player["retention_charge_cr"] for player in core))
        assert row["overseas_count"] == sum(player["is_overseas"] for player in core)
        assert set(row["gap_weights"]) == DIMENSIONS and all(weight > 0 for weight in row["gap_weights"].values())
    lots = data["lots"]
    assert len({row["player_id"] for row in lots}) == len(lots) >= 50
    assert retained.isdisjoint(row["player_id"] for row in lots)
    assert list(dict.fromkeys(row["set_name"] for row in lots)) == [
        "Marquee", "Powerplay Batters", "Middle & Finishers", "Fast Bowlers", "Spinners", "All-Rounders",
    ]
    assert all(0.30 <= row["base_price_cr"] <= row["fair_cr"] and row["win_now_cr"] >= 0.30 for row in lots)
    assert all(set(row["dna"]) == DIMENSIONS and 0 <= row["bowling_overs_cap"] <= 4 for row in lots)


def test_team_power_tiers(client, squads):
    result = body(client.get(POWER_TIERS))
    rows = result["teams"]
    assert result["era"] == "impact_sub" and result["total"] == len(rows) == 10
    assert {row["team"] for row in rows} == set(squads)
    assert len({row["short_name"] for row in rows}) == len(rows)
    assert result["league_avg_rpo"] == result["league_avg_econ"]
    for row in rows:
        assert 0 <= row["wins"] <= row["matches"]
        assert row["win_pct"] is None or 0 <= row["win_pct"] <= 100
        assert row["short_name"] == main.tm.SHORT_NAMES[row["team"]]
        assert row["color"] == main.tm.TEAM_COLORS[row["short_name"]]
        assert row["batting_rating"] == pytest.approx(row["batting_rpo"] - result["league_avg_rpo"], abs=0.0002)
        assert row["bowling_rating"] == pytest.approx(result["league_avg_econ"] - row["bowling_econ"], abs=0.0002)
        assert row["net_rpo"] == pytest.approx(row["batting_rpo"] - row["bowling_econ"], abs=0.0002)
        assert row["tier"] == {
            (True, True): "Contender", (True, False): "Explosive Batting",
            (False, True): "Bowling Fortress", (False, False): "Rebuilding",
        }[row["batting_rating"] >= 0, row["bowling_rating"] >= 0]
        assert all(row[key] > 0 for key in (
            "powerplay_rpo", "powerplay_econ", "middle_rpo", "middle_econ", "death_rpo", "death_econ",
        ))
    all_time = body(client.get(POWER_TIERS, params={"era": "all_time"}))
    assert all_time["total"] > result["total"] and all(row["matches"] >= 20 for row in all_time["teams"])
    assert body(client.get(POWER_TIERS, params={"era": "unknown"}), 422)["detail"]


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


def test_custom_season_xi(client, squads):
    xi = [KOHLI if pid == squads[MI]["xi_ids"][1] else pid for pid in squads[MI]["xi_ids"]]
    request = {"n_seasons": 100, "overrides": {"team": "MI", "custom_xi_ids": xi}}
    result = body(client.post(SEASON, json=request))
    assert result["overrides_applied"] == {"team": MI, "custom_xi_ids": xi}
    assert len(result["standings"]) == 10 and len(result["baseline_comparison"]) == 10
    changed = next(row for row in result["standings"] if row["team"] == MI)
    assert [player["player_id"] for player in changed["key_xi"]] == xi
    for custom, status in ((xi[:-1], 400), (xi[:-1] + [xi[0]], 400), (xi[:-1] + [UNKNOWN], 404)):
        bad = request | {"overrides": {"team": "MI", "custom_xi_ids": custom}}
        assert body(client.post(SEASON, json=bad), status)["detail"]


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


@pytest.fixture
def precomputed_artifacts(monkeypatch, tmp_path):
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"last_match_date": "2026-05-31"}), encoding="utf-8")
    rosters = model_dir / "season_rosters.json"
    rosters.write_bytes((json.dumps({"squads": {CSK: {"xi_ids": [DHONI]}}}, indent=2) + "\n").encode("utf-8"))
    metadata = {
        "schema_version": 1, "data_through": "2026-05-31",
        "rosters_sha256": hashlib.sha256(rosters.read_bytes()).hexdigest(),
    }
    claims = [{"claim": f"Claim {i}", "verdict": "true"} for i in range(12)]
    simulation = {"n_seasons": 300, "era": "impact_sub", "seed": 42, "standings": []}
    (model_dir / "featured_claims.json").write_text(json.dumps(metadata | {"claims": claims}), encoding="utf-8")
    (model_dir / "season_baseline.json").write_text(json.dumps(metadata | {"simulation": simulation}), encoding="utf-8")
    monkeypatch.setattr(model_registry, "MODEL_DIR", model_dir)
    monkeypatch.setattr(model_registry, "MANIFEST_PATH", manifest)
    monkeypatch.setattr(main, "registry", model_registry.ModelRegistry())
    return model_dir, manifest, claims, simulation


def test_valid_http_artifacts_never_load_models(precomputed_artifacts, monkeypatch):
    from models.claim_verifier import ClaimVerifier
    from models.season_simulator import SeasonAndImpactSubModel

    model_dir, _, claims, simulation = precomputed_artifacts
    claims_constructor = Mock(side_effect=AssertionError("Featured claims constructed ClaimVerifier"))
    season_constructor = Mock(side_effect=AssertionError("Baseline constructed SeasonAndImpactSubModel"))
    monkeypatch.setattr(ClaimVerifier, "__init__", claims_constructor)
    monkeypatch.setattr(SeasonAndImpactSubModel, "__init__", season_constructor)
    with TestClient(main.app) as client:
        assert body(client.get(FEATURED)) == claims
        assert body(client.post(SEASON, json={})) == simulation
        assert body(client.post(SEASON, json={"n_seasons": 300, "era": "impact_sub", "seed": 42})) == simulation
        rosters = model_dir / "season_rosters.json"
        rosters.write_bytes(rosters.read_bytes().replace(b"\n", b"\r\n"))
        assert body(client.get(FEATURED)) == claims
        assert body(client.post(SEASON, json={})) == simulation
    claims_constructor.assert_not_called()
    season_constructor.assert_not_called()


@pytest.mark.parametrize("endpoint,filename,change", [
    (FEATURED, "featured_claims.json", {"schema_version": 0}),
    (FEATURED, "featured_claims.json", {"schema_version": True}),
    (FEATURED, "featured_claims.json", {"data_through": "1900-01-01"}),
    (FEATURED, "featured_claims.json", {"rosters_sha256": "wrong-hash"}),
    (FEATURED, "featured_claims.json", None),
    (FEATURED, "manifest.json", {"last_match_date": "2026-06-01"}),
    (FEATURED, "season_rosters.json", {"squads": {MI: {"xi_ids": [BUMRAH]}}}),
    (SEASON, "season_baseline.json", {"schema_version": 0}),
    (SEASON, "season_baseline.json", {"data_through": "1900-01-01"}),
    (SEASON, "season_baseline.json", {"rosters_sha256": "wrong-hash"}),
    (SEASON, "season_baseline.json", None),
    (SEASON, "manifest.json", {"last_match_date": "2026-06-01"}),
    (SEASON, "season_rosters.json", {"squads": {MI: {"xi_ids": [BUMRAH]}}}),
])
def test_http_artifacts_fall_back_after_cache_becomes_stale(precomputed_artifacts, monkeypatch, endpoint,
                                                            filename, change):
    model_dir, manifest, claims, simulation = precomputed_artifacts
    is_featured = endpoint == FEATURED
    fallback = [{"source": "live"}] if is_featured else {"source": "live"}
    live = Mock(return_value=fallback)
    model = Mock(get_featured_claims=live) if is_featured else Mock(simulate_season=live)
    load = Mock(return_value=model)
    monkeypatch.setattr(main.registry, "_load", load)

    with TestClient(main.app) as client:
        def request():
            return client.get(FEATURED) if is_featured else client.post(SEASON, json={})

        assert body(request()) == (claims if is_featured else simulation)
        load.assert_not_called()
        path = manifest if filename == manifest.name else model_dir / filename
        if change is None:
            path.unlink()
        else:
            path.write_text(json.dumps(db.read_json(path) | change), encoding="utf-8")
        assert body(request()) == fallback

    load.assert_called_once_with("claims" if is_featured else "season")
    live.assert_called_once()


@pytest.fixture
def offline_jev(monkeypatch):
    for key in ("TYPESAFE_API_KEY", "JEV_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    post = Mock(side_effect=AssertionError("Deterministic Jev made a network request"))
    monkeypatch.setattr(main.jev_router._SESSION, "post", post)
    yield
    post.assert_not_called()


@pytest.mark.parametrize(("endpoint", "request_json", "expected"), [
    ("route", {"text": "Compare Kohli and Bumrah", "context": {}},
     {"status": "resolved", "destination": "compare", "route_query": {"ids": f"{KOHLI},{BUMRAH}"}}),
    ("statsguru", {"text": "Death overs bowling economy, minimum 100 balls", "filters": {"limit": 10}},
     {"status": "resolved", "params": {
         "limit": 10, "phase": "Death", "over_from": 16, "over_to": 20, "min_balls": 100,
         "discipline": "bowling", "group_by": "player", "sort": "economy", "order": "asc",
     }}),
    ("scenario", {"text": "Find twins for Bumrah"},
     {"status": "resolved", "action": "find_twins", "draft": {"strategy": "balanced", "player_id": BUMRAH}}),
])
def test_jev_deterministic_route_schemas(client, offline_jev, endpoint, request_json, expected):
    data = body(client.post(f"/api/jev/{endpoint}", json=request_json))
    assert all(data[key] == value for key, value in expected.items())
    assert data["target_hash"].startswith("#/") and data["chips"]
    assert all({"key", "label", "value", "confidence", "uncertain", "alternatives"} <= chip.keys()
               for chip in data["chips"])
    decision = data["decision"]
    assert (decision["source"], decision["reason"], decision["schema_version"]) == ("rules", "no_api_key", "jev-v2")
    assert decision["answers"] == [] and decision["cache_hit"] is False


def test_jev_transcript_triage_and_fact_check_telemetry(client, offline_jev):
    claim = "Virat Kohli struggles against left-arm spin in the middle overs"
    filler = "What a crowd today!"
    lines = [claim, filler] * 10
    url = "/api/jev/triage-transcript"
    data = body(client.post(url, json={"lines": lines}))
    assert data["decision"]["schema_version"] == "jev-v2" and data["decision"]["source"] == "rules"
    assert data["lines"] == [
        {"index": index, "text": line, "is_testable": line == claim, "is_sarcastic": False}
        for index, line in enumerate(lines)
    ]
    assert body(client.post(url, json={"lines": lines + [filler]}), 422)["detail"]
    assert body(client.post("/api/fact-check", json={"claim": claim}))["decision"]["source"] == "rules"
    batch = body(client.post("/api/fact-check/batch", json={"text": f"{claim}\n{filler}"}))
    assert batch["decision"]["source"] == "rules"
    assert [row["is_testable"] for row in batch["triage"]] == [True, False]
    assert batch["results"][0]["decision"]["source"] == "rules"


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
    assert cli.main(["season", "--json"]) == 0
    default = strict_json(capsys.readouterr().out)
    assert default["n_seasons"] == 300 and default["overrides_applied"] is None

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
