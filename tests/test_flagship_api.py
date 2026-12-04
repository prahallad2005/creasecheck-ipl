"""Integration coverage for the four flagship models and their CLI commands."""

import hashlib
import importlib.util
import json
import sys
from copy import deepcopy
from time import perf_counter
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

import cli
from api import db, main, model_registry
from models.claim_verifier import FEATURED_SCHEMA_VERSION

KOHLI = "ba607b88"
DHONI = "4a8a2e3b"
DE_VILLIERS = "c4487b84"
BUMRAH = "462411b3"
MI = "Mumbai Indians"
CSK = "Chennai Super Kings"
RCB = "Royal Challengers Bengaluru"
SRH = "Sunrisers Hyderabad"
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
    assert skills["striker"]["display_name"] == "Virat Kohli"
    assert skills["non_striker"]["player_id"] == DHONI
    assert skills["non_striker"]["display_name"] == "MS Dhoni"
    assert [p["player_id"] for p in skills["remaining_bowlers"]] == [BUMRAH]
    assert skills["remaining_bowlers"][0]["display_name"] == "Jasprit Bumrah"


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
    assert profile["display_name"] == "Jasprit Bumrah"
    assert all(row["display_name"] for row in rows)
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


def test_moneyball_2027_availability_matches_the_auction_room(client, squad_request):
    retired = {
        "c03f1114",  # Dinesh Karthik
        "0a476045",  # Shikhar Dhawan
        "fe11caa6",  # Wriddhiman Saha
        "495d42a5",  # R Ashwin
        "98ae73b1",  # Piyush Chawla
        "6b19d823",  # Amit Mishra
    }
    auction = body(client.get(AUCTION_POOL))
    pool = {row["player_id"] for row in auction["lots"] + auction["reserve_lots"]}
    retained = {row["player_id"]: roster["team"] for roster in auction["franchises"] for row in roster["retained_core"]}
    war = body(client.get(WAR, params={"limit": 1000, "min_balls": 0}))["players"]
    legacy = {row["player_id"]: row for row in war if row["player_id"] in retired}
    assert legacy.keys() == retired
    assert all(row["is_retired_2027"] is True and row["in_2027_auction_pool"] is False for row in legacy.values())

    twins = body(client.get(f"{TWINS}/{BUMRAH}"))
    bundles = [row for bundle in twins["aggregate_bundles"] for row in bundle["players"]]
    gaps = body(client.post(GAPS, json=squad_request | {"budget_cr": 120, "limit": 100}))["recommendations"]
    assert gaps and retired.isdisjoint(row["player_id"] for row in gaps)
    assert all(row["player_id"] in pool or row["player_id"] in retained for row in gaps)
    assert all(row["is_retired_2027"] is False for row in gaps)
    swaps = body(client.post(ROSTER_EVAL, json={
        "team_name": squad_request["team_name"], "venue_canonical": squad_request["venue_canonical"],
        "xi_ids": squad_request["current_xi_ids"], "limit": 100,
    }))["suggested_swaps"]
    assert swaps and all(row["player_id"] in pool or row["player_id"] in retained for row in swaps)
    for row in war + [twins["target"]] + twins["twins"] + twins["cheaper_replacements"] + bundles + gaps + swaps:
        assert row["in_2027_auction_pool"] is (row["player_id"] in pool)
        assert row["retained_2027_team"] == retained.get(row["player_id"])
        assert type(row["is_retired_2027"]) is bool


def test_recent_players_outside_the_2027_pool_are_not_retired(client):
    rows = body(client.get(WAR, params={"limit": 1000, "min_balls": 0}))["players"]
    players = {row["display_name"]: row for row in rows}
    for name in ("Jake Fraser-McGurk", "Rahmanullah Gurbaz", "Maheesh Theekshana", "Devon Conway", "Adam Zampa"):
        row = players[name]
        assert row["last_season"] >= 2023
        assert (row["is_retired_2027"], row["retained_2027_team"], row["in_2027_auction_pool"]) == (False, None, False)
    for name in ("MS Dhoni", "Ajinkya Rahane", "Faf du Plessis", "Kane Williamson"):
        row = players[name]
        assert (row["is_retired_2027"], row["retained_2027_team"], row["in_2027_auction_pool"]) == (True, None, False)
    assert body(client.get(f"{TWINS}/{DE_VILLIERS}"))["target"]["is_retired_2027"] is True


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


@pytest.mark.parametrize("params", [{}, {"domestic_only": True}, {"max_cr": 8}])
def test_head_aggregate_bundles_use_active_2027_players(client, params):
    result = body(client.get(f"{TWINS}/12b610c2", params=params))
    assert result["target"]["display_name"] == "Travis Head"
    assert result["aggregate_bundles"] and result["domestic_aggregate_bundle"]
    for bundle in [*result["aggregate_bundles"], result["domestic_aggregate_bundle"]]:
        assert all(not row["is_retired_2027"] and (row["retained_2027_team"] or row["in_2027_auction_pool"])
                   for row in bundle["players"])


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


def test_roster_replacement_applies_prompt_constraints(client, squads):
    squad = squads[CSK]
    request = {"team_name": CSK, "xi_ids": squad["xi_ids"], "venue_canonical": squad["home_venue"], "limit": 1}
    constraints = {"nationality": "overseas", "role": "Bowler", "specialty": "death", "max_cr": 6}
    result = body(client.post(ROSTER_EVAL, json=request | {"replacement": constraints}))
    target = next(row for row in result["xi_players"] if row["player_id"] == result["swap_slot_player_id"])
    assert target["display_name"] == "Jamie Overton"
    candidate, = result["suggested_swaps"]
    assert candidate["display_name"] == "Matheesha Pathirana"
    assert candidate["is_overseas"] and candidate["specialty"] == "Death Bowler"
    assert candidate["recent_fair_cr"] <= 6

    constraints |= {"max_cr": 4.7}
    win_now = body(client.post(ROSTER_EVAL, json=request | {"replacement": constraints | {"lens": "1yr"}}))
    assert win_now["suggested_swaps"][0]["player_id"] == candidate["player_id"]
    auction = body(client.post(ROSTER_EVAL, json=request | {"replacement": constraints}))
    assert auction["suggested_swaps"][0]["player_id"] != candidate["player_id"]

    explicit = squad["xi_ids"][0]
    empty = body(client.post(ROSTER_EVAL, json=request | {"replacement": constraints | {"remove_player_id": explicit, "max_cr": 0}}))
    assert empty["swap_slot_player_id"] == explicit
    assert empty["suggested_swaps"] == []

    swapped = [candidate["player_id"] if pid == target["player_id"] else pid for pid in squad["xi_ids"]]
    updated = body(client.post(ROSTER_EVAL, json=request | {"xi_ids": swapped}))
    assert updated["projection"]["projected_wins"] == pytest.approx(candidate["projected_wins_if_swapped"])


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
    assert (data["squad_season"], data["roster_context"]) == (2027, "IPL 2027 Mini-Auction")
    assert (data["purse_cr"], data["overseas_limit"], data["squad_overseas_limit"], data["squad_target"]) == (130, 4, 8, 25)
    assert data["increment_ladder"][-1]["up_to_cr"] is None
    assert all(step["increment_cr"] > 0 for step in data["increment_ladder"])
    franchises = data["franchises"]
    assert len(franchises) == 10 and {row["team"] for row in franchises} == set(squads)
    retained = set()
    for row in franchises:
        core = row["retained_core"]
        squad = squads[row["team"]]
        assert len(core) == row["retained_count"] and row["home_venue"] == squad["home_venue"]
        ids = {player["player_id"] for player in core}
        assert ids == set(squad["xi_ids"] + squad["reserves"]) and len(ids) == len(core)
        assert row["key_xi_ids"] == squad["xi_ids"]
        if row["short_name"] == "PBKS":
            assert "dbe50b21" in row["key_xi_ids"]
        assert not ids & retained
        retained.update(ids)
        assert row["remaining_purse_cr"] == row["purse_remaining_cr"] == squad["purse_remaining_cr"]
        assert row["remaining_purse_cr"] == pytest.approx(
            130 - sum(player["retention_charge_cr"] for player in core) - row["cap_adjustment_cr"],
        )
        assert row["slots_remaining"] == 25 - len(ids)
        assert row["overseas_count"] == sum(player["is_overseas"] for player in core)
        assert row["overseas_slots_remaining"] == 8 - row["overseas_count"]
        assert row["purse_remaining_cr"] >= row["slots_remaining"] * data["reserve_price_cr"]
        assert set(row["gap_weights"]) == DIMENSIONS and all(weight > 0 for weight in row["gap_weights"].values())
    lots = data["lots"]
    draftable = lots + data["reserve_lots"]
    assert len({row["player_id"] for row in draftable}) == len(draftable)
    assert retained.isdisjoint(row["player_id"] for row in draftable)
    assert len(lots) == 87
    assert list(dict.fromkeys(row["set_name"] for row in lots)) == [
        "Marquee", "Powerplay Batters", "Middle & Finishers", "Fast Bowlers", "Spinners", "All-Rounders",
    ]
    assert {"Travis Head", "Trent Boult", "Mitchell Starc", "Matheesha Pathirana", "Deepak Chahar", "Lockie Ferguson",
            "Shimron Hetmyer", "Wanindu Hasaranga", "Anrich Nortje", "Abishek Porel", "Nitish Rana"} <= {
        row["display_name"] for row in lots if row["set_name"] == "Marquee"
    }
    assert sum(not row["is_overseas"] and row["base_price_cr"] == data["reserve_price_cr"] for row in draftable) >= sum(
        row["slots_remaining"] for row in franchises
    )
    assert all(0.30 <= row["base_price_cr"] <= row["fair_cr"] and row["win_now_cr"] >= 0.30 for row in lots)
    assert all(set(row["dna"]) == DIMENSIONS and 0 <= row["bowling_overs_cap"] <= 4 for row in lots)


def test_team_power_tiers(client, squads):
    result = body(client.get(POWER_TIERS))
    assert result == body(client.get(POWER_TIERS, params={"era": "impact_sub"}))
    assert (result["mode"], result["window_label"], result["season_from"], result["season_to"]) == (
        "era", "Impact Sub 2023–26", 2023, 2026,
    )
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
    assert (all_time["era"], all_time["mode"], all_time["window_label"], all_time["season_from"], all_time["season_to"]) == (
        "all_time", "era", "All-Time (20+ matches)", 2008, 2026,
    )
    for era in (result, all_time):
        assert era["season"] is era["cycle"] is era["champion"] is None
        assert all(not row["is_champion"] and row["prev_net_rpo"] is None for row in era["teams"])
    assert body(client.get(POWER_TIERS, params={"era": "unknown"}), 422)["detail"]


def test_team_power_tiers_season_and_phase_deltas(client):
    result = body(client.get(POWER_TIERS, params={"season": 2026, "cycle": "ignored", "era": "all_time"}))
    assert (result["mode"], result["season"], result["cycle"], result["window_label"]) == ("season", 2026, None, "IPL 2026")
    assert result["season_from"] == result["season_to"] == 2026
    assert result["available_seasons"] == list(range(2026, 2007, -1))
    assert result["champion"] == RCB
    assert [row["team"] for row in result["teams"] if row["is_champion"]] == [RCB]
    assert sum(row["matches"] for row in result["teams"]) == 2 * db.query_one(
        "SELECT count(*) AS total FROM matches WHERE season = 2026"
    )["total"]

    previous = body(client.get(POWER_TIERS, params={"season": 2025}))
    by_team = {row["team"]: row for row in previous["teams"]}
    for row in result["teams"]:
        prior = by_team[row["team"]]
        assert row["prev_net_rpo"] == prior["net_rpo"]
        overall = round(row["net_rpo"] - prior["net_rpo"], 4)
        assert row["yoy_net_rpo_delta"] == row["yoy_delta_by_phase"]["overall"] == overall
        assert set(row["yoy_delta_by_phase"]) == {"overall", "powerplay", "middle", "death"}
        for phase in ("powerplay", "middle", "death"):
            bat, bowl = f"{phase}_rpo", f"{phase}_econ"
            assert row["yoy_delta_by_phase"][phase] == round((row[bat] - row[bowl]) - (prior[bat] - prior[bowl]), 4)


def test_team_power_tiers_accepts_latest_in_one_request(client):
    latest = body(client.get(POWER_TIERS, params={"season": "latest"}))
    assert latest["mode"] == "season" and latest["season"] == latest["available_seasons"][0] == 2026
    assert latest == body(client.get(POWER_TIERS, params={"season": 2026}))


def test_war_response_is_gzipped(client):
    params = {"limit": 500}
    compressed = client.get(WAR, params=params, headers={"Accept-Encoding": "gzip"})
    plain = client.get(WAR, params=params, headers={"Accept-Encoding": "identity"})
    assert body(compressed) == body(plain)
    assert "content-encoding" not in plain.headers
    assert compressed.headers["content-encoding"] == "gzip"
    assert int(compressed.headers["content-length"]) < .25 * len(plain.content)


def test_squads_cache_resets_with_the_registry(monkeypatch):
    registry = model_registry.ModelRegistry()
    get_serving_squads = Mock(return_value={MI: {"team": MI}})
    monkeypatch.setattr(registry, "_load", Mock(return_value=Mock(get_serving_squads=get_serving_squads)))
    cached = registry.moneyball_squads_response()
    assert json.loads(cached) == {"squads": {MI: {"team": MI}}}
    assert registry.moneyball_squads_response() is cached
    get_serving_squads.assert_called_once_with()
    registry.reset()
    assert registry.moneyball_squads_response() == cached
    assert get_serving_squads.call_count == 2


def test_team_detail_loads_current_moneyball_roster(client, squads):
    detail = body(client.get("/api/teams/MI"))
    assert detail["current_squad_season"] == 2027
    assert detail["roster_context"] == "IPL 2027 Pre-Auction"
    assert (detail["purse_remaining_cr"], detail["slots_remaining"], detail["overseas_slots_remaining"]) == (30.25, 9, 2)
    assert len(detail["current_squad"]) == detail["retained_count"] == 16
    assert detail["notable_trades"] == ["Arshdeep Singh ← PBKS", "Hardik Pandya → PBKS"]
    assert {"Trent Boult", "Deepak Chahar"} <= set(detail["notable_releases"])
    assert set(squads[MI]["xi_ids"]) <= {player["player_id"] for player in detail["current_squad"]}
    bumrah = next(player for player in detail["current_squad"] if player["player_id"] == BUMRAH)
    assert bumrah["display_name"] == "Jasprit Bumrah"
    assert bumrah["primary_role"] == "Bowler" and bumrah["is_overseas"] is False
    assert {"archetype", "recent_fair_cr", "projected_3yr_war"} <= bumrah.keys()
    shares = [row["wicket_share"] for row in detail["bowling_attack"]]
    assert all(isinstance(share, int) for share in shares)
    assert sum(shares) == 100


def test_2027_squads_account_for_all_releases_and_wicketkeepers(client, squads):
    from models.ipl_2027_rosters import load_rosters

    all_releases, keepers = [], {}
    for team, roster in load_rosters().items():
        detail = body(client.get(f"/api/teams/{roster['short_name']}"))
        releases = {row["name"] for row in roster["released"]}
        assert releases == set(detail["notable_releases"]) == set(squads[team]["notable_releases"])
        all_releases.extend(detail["notable_releases"])
        assert all(type(row["is_wicketkeeper"]) is bool for row in detail["current_squad"])
        keepers.update((row["player_id"], team) for row in detail["current_squad"] if row["is_wicketkeeper"])
    assert len(all_releases) == len(set(all_releases)) == 89
    auction = body(client.get(AUCTION_POOL))
    lots = auction["lots"] + auction["reserve_lots"]
    release_names = {row["display_name"] for row in lots if row.get("released_by")}
    assert release_names and release_names <= set(all_releases)
    assert keepers["a4cc73aa"] == CSK  # Sanju Samson
    expected_names = {
        "KL Rahul", "Rishabh Pant", "Jos Buttler", "Heinrich Klaasen", "Nicholas Pooran", "Dhruv Jurel",
        "Phil Salt", "Jitesh Sharma", "Ishan Kishan", "Quinton de Kock", "Ryan Rickelton", "Prabhsimran Singh",
    }
    assert expected_names <= {
        player["name"] for roster in load_rosters().values() for player in roster["retained"]
        if player["player_id"] in keepers
    }


def test_2027_franchise_rosters_and_search_assignments(client, squads):
    purses_and_sizes = {
        "CSK": (28.05, 19, 2), "DC": (39.50, 16, 4), "GT": (8.75, 22, 2), "KKR": (41.65, 17, 3),
        "LSG": (47.45, 18, 3), "MI": (30.25, 16, 2), "PBKS": (18.60, 19, 2), "RR": (27.05, 19, 3),
        "RCB": (14.15, 20, 1), "SRH": (40.15, 18, 3),
    }
    seen = set()
    for team, squad in squads.items():
        short_name = main.tm.SHORT_NAMES[team]
        purse, count, overseas_slots = purses_and_sizes[short_name]
        assert squad["purse_remaining_cr"] == purse and squad["retained_count"] == count
        assert squad["slots_remaining"] == 25 - count and squad["overseas_slots_remaining"] == overseas_slots
        assert squad["mentor"] == ("MS Dhoni" if short_name == "CSK" else None)
        xi = squad["key_xi"]
        ids = [row["player_id"] for row in xi] + squad["reserves"]
        assert len(xi) == 11 and len(set(ids)) == count and not seen.intersection(ids)
        assert squad["captain_id"] in squad["xi_ids"]
        assert any(row["is_keeper"] for row in xi) and sum(row["is_overseas"] for row in xi) <= 4
        assert len(set(squad["bowling_options"]) & set(squad["xi_ids"])) >= 5
        assert squad["reserves"] == [row["player_id"] for row in squad["reserve_players"]]
        assert all(1 <= row["natural_batting_position"] <= 11 for row in squad["reserve_players"])
        seen.update(ids)

    for name, pid, short_name in (
        ("Arshdeep Singh", "244048f6", "MI"), ("Hardik Pandya", "dbe50b21", "PBKS"),
        ("Rishabh Pant", "919a3be2", "DC"), ("Kuldeep Yadav", "8d2c70ad", "LSG"),
        ("Sanju Samson", "a4cc73aa", "CSK"), ("Ravindra Jadeja", "fe93fd9d", "RR"),
        ("Harshal Patel", "f986ca1a", "GT"), ("Nathan Ellis", "9eb1455b", "SRH"),
        ("Mohsin Khan", "c33d8116", "LSG"), ("Ravi Bishnoi", "df064e1a", "RR"),
    ):
        players = body(client.get("/api/search", params={"q": name}))["players"]
        row = next(player for player in players if player["player_id"] == pid)
        team = main.tm.ABBREVIATIONS[short_name.lower()]
        assert row["recent_team"] == team and pid in squads[team]["xi_ids"]


def test_twins_can_apply_replacement_budget(client):
    result = body(client.get(f"{TWINS}/{BUMRAH}", params={"cheaper_only": True, "max_cr": 8}))
    assert result["cheaper_replacements"]
    assert all(player["recent_fair_cr"] <= 8 for player in result["cheaper_replacements"])
    assert all(bundle["total_cost_cr"] <= 8 for bundle in result["aggregate_bundles"])


@pytest.mark.parametrize("season,without_previous", [(2008, None), (2018, {CSK, "Rajasthan Royals"})])
def test_team_power_tiers_missing_previous_season(client, season, without_previous):
    result = body(client.get(POWER_TIERS, params={"season": season}))
    assert result["teams"]
    missing = {row["team"] for row in result["teams"] if row["prev_net_rpo"] is None}
    assert missing == (without_previous if without_previous is not None else {row["team"] for row in result["teams"]})
    for row in result["teams"]:
        if row["team"] in missing:
            assert row["yoy_net_rpo_delta"] is None
            assert set(row["yoy_delta_by_phase"].values()) == {None}


@pytest.mark.parametrize("start,end,label", [
    (2025, 2026, "2025–26 Mega Cycle"),
    (2022, 2024, "2022–24 Mega Cycle"),
    (2018, 2021, "2018–21 Mega Cycle"),
    (2014, 2017, "2014–17 Mega Cycle"),
    (2011, 2013, "2011–13 Mega Cycle"),
    (2008, 2010, "2008–10 Inaugural Cycle"),
])
def test_team_power_tiers_auction_cycle(client, start, end, label):
    key = f"{start}-{end}"
    result = body(client.get(POWER_TIERS, params={"cycle": key, "era": "all_time"}))
    assert (result["mode"], result["season"], result["cycle"], result["champion"]) == ("cycle", None, key, None)
    assert (result["season_from"], result["season_to"], result["window_label"]) == (start, end, label)
    assert len(result["cycles"]) == 6
    assert {"key": key, "label": label, "season_from": start, "season_to": end} in result["cycles"]
    assert sum(row["matches"] for row in result["teams"]) == 2 * db.query_one(
        "SELECT count(*) AS total FROM matches WHERE season BETWEEN ? AND ?", [start, end]
    )["total"]
    assert all(not row["is_champion"] and row["yoy_net_rpo_delta"] is None for row in result["teams"])
    assert len({row["short_name"] for row in result["teams"]}) == result["total"]
    assert all(row["color"] != "#64748b" for row in result["teams"])


@pytest.mark.parametrize("params", [{"season": 2007}, {"season": 2027}, {"season": "invalid"}, {"cycle": "2023-2026"}])
def test_team_power_tiers_rejects_invalid_windows(client, params):
    assert body(client.get(POWER_TIERS, params=params), 400)["detail"]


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
    all_starters = {pid for squad in squads.values() for pid in squad["xi_ids"]}
    for team, squad in squads.items():
        assert squad["team"] == team and squad["venue_canonical"] == squad["home_venue"]
        assert len(set(squad["xi_ids"])) == 11
        assert set(squad["bowling_options"]) <= set(squad["xi_ids"])
        assert all_starters.isdisjoint(squad["reserves"])
        assert [row["player_id"] for row in squad["reserve_players"]] == squad["reserves"]
    de_kock = next(row for row in squads[MI]["reserve_players"] if row["display_name"] == "Quinton de Kock")
    assert de_kock["natural_batting_position"] in (1, 2)


def test_squad_xi_and_reserves_use_broadcast_names(squads):
    names = {player["display_name"] for squad in squads.values() for key in ("key_xi", "reserve_players")
             for player in squad[key]}
    assert {"Nitish Kumar Reddy", "Arshad Khan", "Sam Curran", "Quinton de Kock", "Smaran Ravichandran",
            "Raj Bawa", "Jasprit Bumrah", "Rinku Singh"} <= names
    assert names.isdisjoint({"Kaki Kumar Reddy", "Mohd Khan", "Samuel Curran", "Q de Kock", "R Smaran",
                             "RA Bawa", "JJ Bumrah", "RK Singh", "BCJ Cutting"})


def test_wankhede_chase_wicket_chances_reflect_bowling_context(client):
    hardik, boult, santner = "dbe50b21", "a818c1be", "e4a0deae"
    state = LIVE | {"over": 16, "runs": 152, "wickets": 5, "target": 200, "striker_id": KOHLI,
                    "non_striker_id": "c740ea83", "bowler_ids": [BUMRAH, boult, hardik, santner]}
    rows = body(client.post("/api/tactics/recommend-bowler", json=state))["recommendations"]
    assert rows[0]["bowler_id"] == BUMRAH
    by_id = {row["bowler_id"]: row for row in rows}
    assert by_id[BUMRAH]["expected_over_runs"] < by_id[hardik]["expected_over_runs"]
    assert by_id[BUMRAH]["wicket_prob_per_ball"] > by_id[hardik]["wicket_prob_per_ball"]
    for row in rows:
        assert row["expected_wicket_prob"] == pytest.approx(1 - (1 - row["wicket_prob_per_ball"]) ** 6, abs=.00051)


def test_csk_current_squad_exposes_dhoni_as_mentor(client, squads):
    detail = body(client.get("/api/teams/CSK"))
    players = {row["player_id"]: row for row in detail["current_squad"]}
    assert detail["mentor"] == "MS Dhoni"
    assert DHONI not in players
    edwards = next(row for row in players.values() if row["display_name"] == "Jack Edwards")
    assert edwards["squad_status"] == "Reserve" and edwards["has_ipl_history"] is False
    for keeper_id in ("a4cc73aa", "cf59b3f0", "7b679de5"):  # Sanju Samson, Urvil Patel, Kartik Sharma
        assert players[keeper_id]["is_wicketkeeper"] is True
        assert any(row["player_id"] == keeper_id and row["is_keeper"]
                   for row in squads[CSK]["key_xi"] + squads[CSK]["reserve_players"])
    assert {pid for pid, row in players.items() if row["squad_status"] == "XI"} == set(squads[CSK]["xi_ids"])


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
        assert row["without_sub_matches"] + row["impact_sub_matches"] + row["unknown_sub_usage_matches"] == row["matches_2023_26"]
        assert 0 <= row["wins_without_sub"] <= row["decided_without_sub_matches"] <= row["without_sub_matches"]
        assert row["win_pct_without_sub"] is None
        assert row["without_sub_win_pct_status"] == "small_sample"


def test_live_impact_sub(client, sub_request):
    result = body(client.post(SUB, json=sub_request | {"side": "batting", "n_sims": 100}))
    assert result["side"] == "batting" and result["n_sims"] == 100
    assert {p["player_id"] for p in result["recommendations"]} == set(sub_request["sub_candidates"])
    for row in result["recommendations"]:
        assert row["side"] == "batting" and row["replaced_player_id"] in sub_request["batting_team_batters"][6:]
        assert row["wp_gain_vs_no_sub"] == pytest.approx(row["expected_win_prob"] - result["no_sub_win_prob"], abs=1e-6)


@pytest.mark.parametrize("team,opponent", [
    (CSK, RCB), (SRH, MI), (RCB, CSK), (MI, SRH), ("Delhi Capitals", MI),
    ("Gujarat Titans", MI), ("Kolkata Knight Riders", MI), ("Lucknow Super Giants", MI),
    ("Punjab Kings", MI), ("Rajasthan Royals", MI),
])
@pytest.mark.parametrize("side", ["batting", "bowling"])
def test_2027_impact_sub_skips_unknown_candidates(client, squads, team, opponent, side):
    batting, bowling = (squads[team], squads[opponent]) if side == "batting" else (squads[opponent], squads[team])
    reserves = squads[team]["reserve_players"]
    candidates = [row["player_id"] for row in reserves if row.get("has_ipl_history", True)][:5]
    inactive = next((row["player_id"] for row in reserves if row["player_id"].startswith("ipl2027:")),
                    "ipl2027:jack-edwards")
    assert candidates
    response = body(client.post(SUB, json={
        "innings": 2, "over": 16.0, "runs": 138, "wickets": 4, "target": 176,
        "venue_canonical": squads[team]["home_venue"], "side": side, "n_sims": 100,
        "batting_team_batters": batting["batting_order"], "bowling_team_bowlers": bowling["bowling_options"],
        "bowling_team_xi": bowling["xi_ids"], "batting_captain_id": batting["captain_id"],
        "bowling_captain_id": bowling["captain_id"], "sub_candidates": [inactive, UNKNOWN, *candidates],
    }))
    assert response["side"] == side
    evaluated = response["recommendations"] + response["ineligible_candidates"]
    assert {row["player_id"] for row in evaluated} == {*candidates, inactive}
    assert {"player_id": inactive, "reason": "No IPL appearances yet"} in response["ineligible_candidates"]


def test_impact_sub_reports_an_unmodeled_only_bench(client, sub_request):
    candidate = "ipl2027:jack-edwards"
    response = body(client.post(SUB, json=sub_request | {"sub_candidates": [candidate]}))
    assert response["recommendations"] == []
    assert response["ineligible_candidates"] == [{"player_id": candidate, "reason": "No IPL appearances yet"}]


@pytest.mark.parametrize("batting_team,bowling_team", [
    (CSK, RCB), ("Gujarat Titans", "Kolkata Knight Riders"), ("Punjab Kings", SRH),
])
def test_impact_sub_auto_evaluates_reserves_for_their_own_side(client, squads, batting_team, bowling_team):
    batting, bowling = squads[batting_team], squads[bowling_team]
    candidates = {"batting": batting["reserves"], "bowling": bowling["reserves"]}
    if bowling_team == RCB:
        assert len(candidates["bowling"]) >= 9
    response = body(client.post(SUB, json=LIVE | {
        "over": 8, "runs": 65, "wickets": 1, "n_sims": 100,
        "batting_team_batters": batting["batting_order"], "bowling_team_bowlers": bowling["bowling_options"],
        "bowling_team_xi": bowling["xi_ids"], "batting_captain_id": batting["captain_id"],
        "bowling_captain_id": bowling["captain_id"],
        "batting_sub_candidates": candidates["batting"], "bowling_sub_candidates": candidates["bowling"],
    }))
    recommendations = response["recommendations"]
    skipped = {row["player_id"]: row["reason"] for row in response["ineligible_candidates"]}
    assert {row["side"] for row in recommendations} == {"batting", "bowling"}
    assert all(row["player_id"] in candidates[row["side"]] for row in recommendations)
    assert {row["player_id"] for row in recommendations} | skipped.keys() == set(candidates["batting"] + candidates["bowling"])
    assert {pid for pid, reason in skipped.items() if reason == "No IPL appearances yet"} == {
        pid for ids in candidates.values() for pid in ids if pid.startswith("ipl2027:")
    }


@pytest.mark.parametrize("side,candidate", [("batting", "4d7f517e"), ("bowling", "bf74b130")])
def test_impact_sub_single_side_list_never_falls_back_to_other_side(client, sub_request, side, candidate):
    response = body(client.post(SUB, json=sub_request | {f"{side}_sub_candidates": [candidate], "n_sims": 100}))
    assert response["recommendations"] == []
    assert [row["player_id"] for row in response["ineligible_candidates"]] == [candidate]


def test_impact_sub_accepts_nine_legacy_candidates(client, squads, sub_request):
    reserves = squads[RCB]["reserves"]
    assert len(reserves) >= 9
    result = body(client.post(SUB, json=sub_request | {"sub_candidates": reserves, "side": "batting", "n_sims": 100}))
    assert {row["player_id"] for row in result["recommendations"] + result["ineligible_candidates"]} == set(reserves)


def test_impact_sub_uses_live_wp_and_keeps_active_contributors(client, squads):
    mi, rcb = squads[MI], squads[RCB]
    iyer = next(row["player_id"] for row in rcb["reserve_players"] if row["display_name"] == "Venkatesh Iyer")
    reserve_bowler = next(row["player_id"] for row in mi["reserve_players"] if row["role"] == "Bowler")
    live = LIVE | {"over": 8.0, "runs": 65, "wickets": 1}
    state = body(client.post("/api/models/win-prob", json=live))
    war_room = body(client.post("/api/tactics/recommend-bowler", json=live | {
        "striker_id": KOHLI, "non_striker_id": rcb["batting_order"][0], "bowler_ids": mi["bowling_options"],
    }))
    for side in ("batting", "bowling"):
        assert war_room["match_state"][f"current_{side}_win_prob"] == state[f"{side}_win_prob"]
    assert len({row["expected_wicket_prob"] for row in war_room["recommendations"]}) > 2
    for row in war_room["recommendations"]:
        assert row["expected_wicket_prob"] == pytest.approx(1 - (1 - row["wicket_prob_per_ball"]) ** 6, abs=.00051)
        assert row["display_name"] in row["tactical_rationale"]
    assert any("Jasprit Bumrah" in row["tactical_rationale"] and "Virat Kohli" in row["tactical_rationale"]
               for row in war_room["recommendations"])

    request = live | {"batting_team_batters": rcb["batting_order"], "bowling_team_bowlers": mi["bowling_options"],
                      "bowling_team_xi": mi["xi_ids"], "n_sims": 100}
    batting = body(client.post(SUB, json=request | {"side": "batting", "sub_candidates": [iyer]}))
    bowling = body(client.post(SUB, json=request | {"side": "bowling", "sub_candidates": [reserve_bowler]}))
    for side, result in (("batting", batting), ("bowling", bowling)):
        row, = result["recommendations"]
        assert row["baseline_win_prob"] == result["baseline_win_prob"] == state[f"{side}_win_prob"]
        assert result["no_sub_win_prob_by_side"] == {
            key: state[f"{key}_win_prob"] for key in ("batting", "bowling")
        }
        assert row["sim_delta_wp"] == pytest.approx(row["sim_with_sub_wp"] - row["sim_baseline_wp"], abs=2e-6)
        expected = min(1, max(0, row["baseline_win_prob"] + row["sim_delta_wp"]))
        assert row["with_sub_win_prob"] == pytest.approx(expected, abs=1e-6)
    incoming = batting["recommendations"][0]
    assert incoming["natural_batting_position"] == 4 and incoming["simulated_batting_position"] == 4
    assert incoming["replaced_player_id"] in rcb["batting_order"][3:]
    outgoing = bowling["recommendations"][0]["replaced_player_id"]
    assert outgoing not in {*mi["bowling_options"], mi["captain_id"]}
    assert next(row for row in mi["key_xi"] if row["player_id"] == outgoing)["role"] == "Batter"
    late = body(client.post(SUB, json=request | {"side": "batting", "sub_candidates": [iyer], "wickets": 5}))
    assert late["recommendations"][0]["simulated_batting_position"] == 8
    final_pair = body(client.post(SUB, json=request | {"side": "batting", "sub_candidates": [iyer], "wickets": 9}))
    assert final_pair["recommendations"] == []


@pytest.mark.parametrize("changes,status", [
    ({"venue_canonical": "unknown ground"}, 400), ({"sub_candidates": [UNKNOWN]}, 404),
    ({"batting_team_batters": [UNKNOWN] * 7}, 404), ({"bowling_team_bowlers": [UNKNOWN] * 5}, 404),
    ({"target": None}, 400), ({"sub_candidates": []}, 422), ({"sub_candidates": [KOHLI] * 16}, 422),
    ({"batting_sub_candidates": [KOHLI] * 16}, 422), ({"bowling_sub_candidates": [KOHLI] * 16}, 422),
    ({"side": "batting", "bowling_sub_candidates": [KOHLI]}, 422),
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
    _check_bracket_probabilities(result)
    changed = next(row for row in result["standings"] if row["team"] == MI)
    assert {player["player_id"] for player in changed["key_xi"]} == set(xi)
    assert next(i for i, player in enumerate(changed["key_xi"]) if player["player_id"] == BUMRAH) >= 7
    for custom, status in ((xi[:-1], 400), (xi[:-1] + [xi[0]], 400), (xi[:-1] + [UNKNOWN], 404)):
        bad = request | {"overrides": {"team": "MI", "custom_xi_ids": custom}}
        assert body(client.post(SEASON, json=bad), status)["detail"]


def test_season_baseline_and_bumrah_injury(client):
    baseline = body(client.post(SEASON, json={}))
    assert baseline["n_seasons"] == 300 and baseline["era"] == "impact_sub" and baseline["seed"] == 42
    assert baseline["league_matches"] == 70 and baseline["playoff_matches"] == 4
    assert baseline["squad_season"] == 2026 and baseline["roster_context"] == "IPL 2026 Complete Squads"
    assert baseline["overrides_applied"] is None and len(baseline["standings"]) == 10
    assert sum(row["title_prob"] for row in baseline["standings"]) == pytest.approx(1)
    assert sum(row["playoff_prob"] for row in baseline["standings"]) == pytest.approx(4)
    _check_bracket_probabilities(baseline)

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


def _check_bracket_probabilities(result):
    positions = result["position_probs"]
    standings = {row["team"]: row for row in result["standings"]}
    assert positions.keys() == standings.keys()
    for team, probs in positions.items():
        assert len(probs) == 10 and sum(probs) == pytest.approx(1)
        assert sum(probs[:2]) == pytest.approx(standings[team]["top2_prob"])
        assert sum(probs[:4]) == pytest.approx(standings[team]["playoff_prob"])
    assert [sum(column) for column in zip(*positions.values())] == pytest.approx([1.0] * 10)
    bracket = result["bracket_odds"]
    assert set(bracket) == {"q1", "eliminator", "q2", "final", "champion"}
    for rows in bracket.values():
        assert len(rows) == 4 and len({row["team"] for row in rows}) == 4
        assert rows == sorted(rows, key=lambda row: (-row["prob"], row["team"]))
        assert all(0 <= row["prob"] <= 1 for row in rows)
    for stage, metric in (("q1", "top2_prob"), ("final", "final_prob"), ("champion", "title_prob")):
        assert all(row["prob"] == standings[row["team"]][metric] for row in bracket[stage])
    assert all(row["prob"] == pytest.approx(sum(positions[row["team"]][2:4])) for row in bracket["eliminator"])


def test_real_cached_season_bracket_never_loads_models(monkeypatch):
    # This test isolates the bundled artifact route from unrelated startup warmups.
    monkeypatch.setattr(main, "_warm_analytics", AsyncMock())
    registry = model_registry.ModelRegistry()
    monkeypatch.setattr(main, "registry", registry)
    load = Mock(side_effect=AssertionError("The bundled season baseline loaded a model"))
    monkeypatch.setattr(registry, "_load", load)
    with TestClient(main.app) as client:
        result = body(client.post(SEASON, json={}))
        _check_bracket_probabilities(result)
    load.assert_not_called()


def test_season_save_lifecycle_and_replay(client, squads):
    routes = f"{SEASON}/save"
    initial = body(client.post(f"{routes}/init", json={"user_team": "mi"}))
    assert initial["schema_version"] == 1 and initial["user_team"] == MI
    assert initial["next_fixture_index"] == 0 and initial["completed_fixtures"] == []
    assert [row["fixture_index"] for row in initial["fixtures"]] == list(range(74))
    assert all(row["home"] is None and row["away"] is None for row in initial["fixtures"][-4:])
    assert [row["stage"] for row in initial["fixtures"][-4:]] == ["Qualifier 1", "Eliminator", "Qualifier 2", "Final"]
    assert body(client.post(f"{routes}/fixture", json={"save": initial, "fixture_index": 0}), 400)["detail"]

    after_one = body(client.post(f"{routes}/advance", json={"save": initial}))
    assert after_one["next_fixture_index"] == len(after_one["completed_fixtures"]) == 1
    assert sum(row["P"] for row in after_one["standings"]) == 2
    complete = body(client.post(f"{routes}/advance", json={"save": after_one, "count": 73}))
    start = perf_counter()
    one_click = body(client.post(f"{routes}/advance", json={"save": initial, "count": 74}))
    elapsed = perf_counter() - start
    assert elapsed < 3, f"Full Season Save advance took {elapsed:.3f} s"
    assert one_click == complete
    assert complete["next_fixture_index"] == len(complete["completed_fixtures"]) == 74
    assert body(client.post(f"{routes}/advance", json={"save": complete, "count": 5})) == complete

    standings = complete["standings"]
    assert set(row["team"] for row in standings) == set(squads)
    for row in standings:
        assert row["T"] == 0
        assert row["P"] == row["W"] + row["L"] + row["NR"] == 14
        assert row["Pts"] == 2 * row["W"] + row["NR"]
        assert len(row["form"]) == 5 and set(row["form"]) <= {"W", "L", "NR"}
        assert row["NRR"] == pytest.approx(6 * (row["runs_for"] / row["balls_for"] - row["runs_against"] / row["balls_against"]))
    assert sum(row["Pts"] for row in standings) == 140
    assert [row["qualified"] for row in standings] == [True] * 4 + [False] * 6
    bracket = complete["playoffs"]
    a, b, c, d = (row["team"] for row in standings[:4])
    assert (bracket["q1"]["home"], bracket["q1"]["away"]) == (a, b)
    assert (bracket["eliminator"]["home"], bracket["eliminator"]["away"]) == (c, d)
    assert {bracket["q2"]["home"], bracket["q1"]["winner"]} == {a, b}
    assert bracket["q2"]["away"] == bracket["eliminator"]["winner"]
    assert (bracket["final"]["home"], bracket["final"]["away"]) == (bracket["q1"]["winner"], bracket["q2"]["winner"])
    assert complete["champion"] == bracket["final"]["winner"]

    awards = complete["awards"]
    for kind, metric in (("orange_cap", "runs"), ("purple_cap", "wickets"), ("mvp", "mvp_score")):
        assert len(awards[kind]) == 10
        assert [row[metric] for row in awards[kind]] == sorted((row[metric] for row in awards[kind]), reverse=True)
        assert awards[kind][0]["rank"] == 1
        assert awards[kind][0]["joint_leader"] == (awards[kind][1]["rank"] == 1)
    xi = awards["team_of_tournament"]
    assert len(xi) == len({row["player_id"] for row in xi}) == 11
    assert [row["batting_position"] for row in xi] == list(range(1, 12))
    assert sum(row["is_keeper"] for row in xi) == 1 and sum(row["can_bowl"] for row in xi) >= 5
    assert sum(row["is_overseas"] for row in xi) <= 4

    rained_out = next(row for row in complete["completed_fixtures"] if row["no_result"])
    assert sum(row["NR"] for row in standings) == 2 * sum(row["no_result"] for row in complete["completed_fixtures"])
    for fixture in (0, rained_out["fixture_index"], 73):
        summary = complete["completed_fixtures"][fixture]
        assert "overs" not in summary and "scorecards" not in summary
        replay = body(client.post(f"{routes}/fixture", json={"save": complete, "fixture_index": fixture}))
        assert replay["team1_name"] == summary["home"] and replay["team2_name"] == summary["away"]
        assert replay["result"]["team1_score_str"] == summary["home_score"]
        assert replay["result"]["team2_score_str"] == summary["away_score"]
        if summary["no_result"]:
            assert replay["result"]["winner"] == "no_result" and replay["scorecards"] is None
        else:
            assert replay["player_of_the_match"]["full_name"] == summary["motm_name"]
            assert replay["player_of_the_match"]["rating"] == summary["motm_rating"]
            assert replay["overs"] and replay["momentum"] and replay["scorecards"]


@pytest.mark.parametrize("seed", [2026, 2028, 99, 42, 100])
def test_season_tournament_xi_balances_roles_and_represents_cap_races(client, seed):
    routes = f"{SEASON}/save"
    initial = body(client.post(f"{routes}/init", json={"seed": seed}))
    save = body(client.post(f"{routes}/advance", json={"save": initial, "count": 74}))
    awards = save["awards"]
    xi = awards["team_of_tournament"]
    selected = {row["player_id"] for row in xi}

    assert len(xi) == len(selected) == 11
    assert sum(row["role"] == "Batter" for row in xi) >= 4
    assert sum(row["role"] == "Bowler" for row in xi) <= 5
    assert sum(row["is_overseas"] for row in xi) <= 4
    assert sum(row["is_keeper"] for row in xi) == 1
    assert sum(row["can_bowl"] for row in xi) >= 5
    assert [row["batting_position"] for row in xi] == list(range(1, 12))
    assert all(row["role"] != "Bowler" for row in xi[:6])
    assert all(row["role"] != "Batter" for row in xi[6:])

    def batting_order(row):
        total = save["player_totals"][f'{row["team"]}:{row["player_id"]}']
        innings = total["batting_innings"]
        return total["batting_slots"] / innings if innings else 12, -total["runs"], row["player_id"]

    assert xi[:6] == sorted(xi[:6], key=batting_order)
    assert xi[6:] == sorted(xi[6:], key=batting_order)

    orange_top_five = awards["orange_cap"][:5]
    purple_top_five = awards["purple_cap"][:5]
    assert any(row["rank"] == 1 and row["player_id"] in selected for row in orange_top_five)
    assert sum(row["player_id"] in selected for row in orange_top_five) >= 3
    assert sum(row["player_id"] in selected for row in purple_top_five) >= 2


def test_season_save_replays_a_custom_xi(client, squads):
    league = f"{SEASON}/save"
    xi = squads[MI]["xi_ids"].copy()
    xi[0], xi[1] = xi[1], xi[0]
    override = {"team": MI, "custom_xi_ids": xi}
    initial = body(client.post(f"{league}/init", json={"overrides": override}))
    assert initial["overrides_applied"] == override
    fixture = next(row for row in initial["fixtures"] if row["home"] == MI or row["away"] == MI)
    i = fixture["fixture_index"]
    advanced = body(client.post(f"{league}/advance", json={"save": initial, "count": i + 1}))
    replay = body(client.post(f"{league}/fixture", json={"save": advanced, "fixture_index": i}))
    team = "team1" if fixture["home"] == MI else "team2"
    assert [row["player_id"] for row in replay["scorecards"][team]["batting"]] == xi
    broken = initial | {"schema_version": 99}
    assert body(client.post(f"{league}/advance", json={"save": broken}), 400)["detail"]
    assert body(client.post(f"{league}/init", json={"user_team": "unknown"}), 400)["detail"]


def test_season_save_replay_discloses_seeded_playoff_tiebreak(client, monkeypatch):
    season = main.registry.get("season")
    initial = season.init_season_save(2026, squad_season="2027")
    state = season.advance_season_save(initial, 70)
    mock_match = {"result": {"winner": "tie", "winner_name": None}}
    monkeypatch.setattr(season.ball_model, "_play_matchday", lambda *args, **kwargs: deepcopy(mock_match))
    fixture = state["fixtures"][70]
    first = season._save_match(state, fixture, season.squads, {}, full=True)
    assert first == season._save_match(state, fixture, season.squads, {}, full=True)
    assert first["result"]["winner"] == "tie"
    assert first["playoff_tiebreak"]["winner_name"] in {fixture["home"], fixture["away"]}
    assert first["playoff_tiebreak"]["method"] == "strength_weighted_super_over"
    legacy = season._save_match(state | {"simulation_version": 3}, fixture, season.squads, {}, full=True)
    assert legacy["playoff_tiebreak"]["method"] == "seeded_coin_flip"


def test_season_save_league_super_over_and_no_result(client, monkeypatch):
    season = main.registry.get("season")
    routes = f"{SEASON}/save"
    initial = body(client.post(f"{routes}/init", json={"seed": 2026, "squad_season": "2027"}))
    fixture = initial["fixtures"][0]
    score = {"wickets": 6, "total_runs": 174, "legal_balls": 120}
    match = {
        "no_result": False, "player_of_the_match": None, "scorecards": {"team1": score, "team2": score},
        "result": {"winner": "tie", "winner_name": None, "margin_type": "tie",
                   "margin_text": "Match tied", "team1_score_str": "174/6", "team2_score_str": "174/6"},
    }
    monkeypatch.setattr(season.ball_model, "_play_matchday", lambda *args, **kwargs: deepcopy(match))
    monkeypatch.setattr(season, "_save_book_players", lambda *args: None)
    monkeypatch.setattr(season, "no_result_rate", 0)
    advanced = body(client.post(f"{routes}/advance", json={"save": initial}))
    completed, = advanced["completed_fixtures"]
    assert completed["tiebreak"] and "won the Super Over" in completed["margin_text"]
    assert completed["home_score"] == completed["away_score"] == "174/6"
    replay = body(client.post(f"{routes}/fixture", json={"save": advanced, "fixture_index": 0}))
    assert replay["result"]["winner_name"] == completed["winner"]
    assert replay["result"]["margin_type"] == "super_over"
    sides = {row["team"]: row for row in advanced["standings"] if row["P"]}
    assert sides[completed["winner"]]["Pts"] == 2
    assert sorted((row["Pts"], row["form"][0]) for row in sides.values()) == [(0, "L"), (2, "W")]

    monkeypatch.setattr(season, "no_result_rate", 1)
    rained_out = body(client.post(f"{routes}/advance", json={"save": initial}))
    assert rained_out["completed_fixtures"][0]["no_result"]
    sides = [row for row in rained_out["standings"] if row["team"] in {fixture["home"], fixture["away"]}]
    assert all((row["Pts"], row["T"], row["NR"], row["form"]) == (1, 0, 1, ["NR"]) for row in sides)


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
        "schema_version": FEATURED_SCHEMA_VERSION, "data_through": "2026-05-31",
        "rosters_sha256": hashlib.sha256(rosters.read_bytes()).hexdigest(),
    }
    claims = [{"claim": f"Claim {i}", "verdict": "true"} for i in range(12)]
    simulation = {"n_seasons": 300, "era": "impact_sub", "seed": 42, "squad_season": 2026, "standings": [],
                  "position_probs": {}, "bracket_odds": {}}
    (model_dir / "featured_claims.json").write_text(json.dumps(metadata | {"claims": claims}), encoding="utf-8")
    (model_dir / "season_baseline.json").write_text(
        json.dumps(metadata | {"schema_version": 3, "simulation": simulation}), encoding="utf-8",
    )
    monkeypatch.setattr(model_registry, "MODEL_DIR", model_dir)
    monkeypatch.setattr(model_registry, "MANIFEST_PATH", manifest)
    monkeypatch.setattr(main, "registry", model_registry.ModelRegistry())
    return model_dir, manifest, claims, simulation


def test_valid_http_artifacts_never_load_models(precomputed_artifacts, monkeypatch):
    monkeypatch.setattr(main, "_warm_analytics", AsyncMock())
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
    (SEASON, "season_baseline.json", {"schema_version": 1}),
    (SEASON, "season_baseline.json", {"data_through": "1900-01-01"}),
    (SEASON, "season_baseline.json", {"rosters_sha256": "wrong-hash"}),
    (SEASON, "season_baseline.json", None),
    (SEASON, "manifest.json", {"last_match_date": "2026-06-01"}),
    (SEASON, "season_rosters.json", {"squads": {MI: {"xi_ids": [BUMRAH]}}}),
])
def test_http_artifacts_fall_back_after_cache_becomes_stale(precomputed_artifacts, monkeypatch, endpoint,
                                                            filename, change):
    monkeypatch.setattr(main, "_warm_analytics", AsyncMock())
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


def test_compound_transcript_triage_matches_batch_segmentation(client, offline_jev):
    lines = [
        "Good evening and welcome to a packed M. Chinnaswamy Stadium! Teams love chasing at the Chinnaswamy, so the toss could be crucial tonight.",
        "Virat Kohli struggles against left-arm spin in the middle overs, and the opposition know it.",
        "Suryakumar Yadav dominates spin, he just walks across and sweeps everything.",
        "What a noise from the crowd here.",
        "Left-handers struggle against off-spin; expect an early change of bowling.",
        "And at the other end, Jasprit Bumrah is the best death bowler in the IPL.",
    ]
    triage = body(client.post("/api/jev/triage-transcript", json={"lines": lines}))["lines"]
    batch = body(client.post("/api/fact-check/batch", json={"text": "\n".join(lines)}))
    assert batch["triage"] == triage
    assert len(triage) == batch["input_segments"] == batch["total_segments"] == len(batch["results"]) == 9
    assert [(item["text"], item["is_testable"]) for item in triage] == [
        ("Good evening and welcome to a packed M. Chinnaswamy Stadium!", False),
        ("Teams love chasing at the Chinnaswamy", True),
        ("the toss could be crucial tonight.", False),
        (lines[1], True), (lines[2], True), (lines[3], False),
        ("Left-handers struggle against off-spin", True), ("expect an early change of bowling.", False),
        (lines[5], True),
    ]
    for item in batch["results"]:
        assert item["segment_text"] == triage[item["segment_index"]]["text"]
    unmatched = next(item for item in batch["results"] if item["segment_index"] == 0)
    assert unmatched["unmatched"] is True and unmatched["tested"] is False
    assert unmatched["verdict"] == "SMALL SAMPLE"
    chasing = next(item for item in batch["results"] if item["segment_index"] == 1)
    assert chasing["tested"] and chasing["parsed_intent"]["claim_type"] == "ground_chasing_bias"
    assert chasing["primary_metric"]["actual"] == pytest.approx(56.0)
    assert chasing["primary_metric"]["baseline"] == pytest.approx(55.2)


@pytest.mark.parametrize("join", ["so", "and", "but", "while"])
def test_transcript_splits_two_verifiable_clauses(client, offline_jev, join):
    line = f"Teams love chasing at the Chinnaswamy, {join} Kohli struggles against left-arm spin."
    result = body(client.post("/api/fact-check/batch", json={"text": line}))
    assert [row["parsed_intent"]["claim_type"] for row in result["results"]] == [
        "ground_chasing_bias", "player_vs_bowling_type",
    ]


def test_claim_bust_explains_the_meaningful_gap_and_uses_broadcast_names(client, offline_jev):
    result = body(client.post("/api/fact-check", json={"claim": "Is Kohli slow in the death overs?"}))
    assert result["verdict"] == "BUSTED"
    assert "5% or larger slowdown" in result["verdict_reason"]
    assert "Virat Kohli" in result["headline"]
    assert any(row["label"] == "Virat Kohli" for row in result["comparison_chart"])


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
