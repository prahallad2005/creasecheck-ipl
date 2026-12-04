"""API tests against the real unified DuckDB.

DuckDB-backed endpoints are always tested. Model-backed endpoints run live only
when `data/models/metrics.json` exists (written by `models.train_all`); before
training, the same endpoints are checked for a clean 503 instead.
"""

from __future__ import annotations

import json
import math
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from api.db import DB_PATH, METRICS_PATH
from api.main import app

pytestmark = pytest.mark.skipif(not DB_PATH.exists(), reason="data/unified/ipl.duckdb not built")

KOHLI = "ba607b88"
BUMRAH = "462411b3"
DHONI = "4a8a2e3b"
SKY = "271f83cd"
ROHIT = "740742ef"
CHAHAL = "57ee1fde"
ASHWIN = "495d42a5"
WANKHEDE = "Wankhede Stadium, Mumbai"
FINAL_2026 = "1535465"

models_trained = pytest.mark.skipif(not METRICS_PATH.exists(), reason="models not trained (metrics.json missing)")
models_untrained = pytest.mark.skipif(METRICS_PATH.exists(), reason="models are trained")


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def get_ok(client: TestClient, url: str, **params):
    r = client.get(url, params=params)
    assert r.status_code == 200, r.text
    assert_strict_json(r.text)
    return r.json()


def assert_strict_json(text: str) -> None:
    """The browser's JSON.parse rejects NaN/Infinity, so the API must never emit them."""

    def reject(token: str):
        raise AssertionError(f"non-strict JSON constant {token}")

    json.loads(text, parse_constant=reject)


# --------------------------------------------------------------------------- health & meta


def test_health(client):
    body = get_ok(client, "/api/health")
    assert body["status"] == "ok"
    assert body["database_ready"] is True
    assert body["models_ready"] is METRICS_PATH.exists()


def test_meta_filters(client):
    body = get_ok(client, "/api/meta/filters")
    assert set(body["phases"]) == {"Powerplay", "Middle", "Death"}
    assert "Left-arm Orthodox" in json.dumps(body["bowling_types"])
    seasons = body["seasons"]
    assert min(seasons) == 2008 and max(seasons) == 2026
    grounds = json.dumps(body["grounds"])
    assert WANKHEDE in grounds


def test_cors_allows_vite_dev_server(client):
    r = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"


# --------------------------------------------------------------------------- search


@pytest.mark.parametrize(
    "query,player_id",
    [("VK", KOHLI), ("kohli", KOHLI), ("kohly", KOHLI), ("MSD", DHONI), ("SKY", SKY), ("hitman", ROHIT),
     ("Bumrah", BUMRAH), ("jasprit bumrah", BUMRAH)],
)
def test_search_player_nicknames(client, query, player_id):
    body = get_ok(client, "/api/search", q=query)
    assert body["players"], f"no players for {query!r}"
    assert body["players"][0]["player_id"] == player_id


def test_search_abd(client):
    body = get_ok(client, "/api/search", q="ABD")
    assert "de Villiers" in body["players"][0]["full_name"] or "de Villiers" in json.dumps(body["players"][0])


@pytest.mark.parametrize("query,needle", [("chepauk", "Chidambaram"), ("kotla", "Delhi"), ("wankhede", "Wankhede")])
def test_search_ground_aliases(client, query, needle):
    body = get_ok(client, "/api/search", q=query)
    assert body["grounds"], f"no grounds for {query!r}"
    assert needle in body["grounds"][0]["venue_canonical"]


@pytest.mark.parametrize("query,needle", [("csk", "Chennai"), ("rcb", "Royal Challengers"), ("mi", "Mumbai")])
def test_search_team_aliases(client, query, needle):
    body = get_ok(client, "/api/search", q=query)
    assert any(needle in json.dumps(t) for t in body["teams"]), body["teams"]


def test_search_empty_query(client):
    body = get_ok(client, "/api/search", q="")
    assert body["players"] == [] and body["grounds"] == []


def test_player_display_names_in_search_list_and_detail(client):
    kohli, taruwar = get_ok(client, "/api/search", q="Kohli")["players"][:2]
    assert (kohli["display_name"], kohli["recent_team"], kohli["primary_role"]) == (
        "Virat Kohli", "Royal Challengers Bengaluru", "Batter",
    )
    assert taruwar["display_name"] == "Taruwar Kohli" and taruwar["recent_team"] != kohli["recent_team"]
    profile = get_ok(client, f"/api/players/{BUMRAH}")["player"]
    assert profile["display_name"] == "Jasprit Bumrah"
    bowlers = get_ok(client, "/api/players", role="bowling", sort="wickets", limit=100)["players"]
    assert next(row for row in bowlers if row["player_id"] == BUMRAH)["display_name"] == profile["display_name"]


# --------------------------------------------------------------------------- leaderboards


def test_batting_leaderboard_default(client):
    body = get_ok(client, "/api/players", role="batting", limit=10)
    rows = body["players"]
    assert len(rows) == 10 and body["total"] >= 10
    assert rows[0]["player_id"] == KOHLI
    assert [r["runs"] for r in rows] == sorted((r["runs"] for r in rows), reverse=True)
    assert rows[0]["rank"] == 1


def test_bowling_leaderboard_economy_sort(client):
    body = get_ok(client, "/api/players", role="bowling", sort="economy", min_balls=1200, limit=20)
    econ = [r["economy"] for r in body["players"]]
    assert econ == sorted(econ)
    assert all(r["balls"] >= 1200 for r in body["players"])


def test_bowling_leaderboard_wickets(client):
    body = get_ok(client, "/api/players", role="bowling", limit=25)
    ids = [r["player_id"] for r in body["players"]]
    assert BUMRAH in ids


def test_leaderboard_filter_combination(client):
    body = get_ok(client, "/api/players", role="batting", bowling_category="Spin", phase="Middle",
                  season_from=2018, season_to=2026, min_balls=200, limit=15)
    assert body["filters"]["bowling_category"] == "Spin"
    assert body["filters"]["phase"] == "Middle"
    assert body["players"], "expected batters for spin/middle/2018+"
    assert all(r["balls"] >= 200 for r in body["players"])


def test_leaderboard_ground_alias_filter(client):
    body = get_ok(client, "/api/players", role="batting", ground="wankhede stadium, mumbai", min_balls=200, limit=5)
    assert body["filters"]["ground"] == WANKHEDE
    assert body["players"]


@pytest.mark.parametrize(
    "params",
    [{"innings": 3}, {"phase": "Overtime"}, {"sort": "nonsense"}, {"season_from": 2020, "season_to": 2010},
     {"role": "keeping"}, {"ground": "Lord's"}],
)
def test_leaderboard_bad_params_400(client, params):
    r = client.get("/api/players", params=params)
    assert r.status_code == 400, r.text
    assert r.json()["detail"]


def test_leaderboard_validation_422(client):
    r = client.get("/api/players", params={"limit": 0})
    assert r.status_code == 422


# --------------------------------------------------------------------------- player profiles


def test_kohli_profile(client):
    body = get_ok(client, f"/api/players/{KOHLI}")
    assert body["player"]["player_id"] == KOHLI
    overall = body["batting_summary"]["overall"]
    assert overall["runs"] > 8000
    assert body["batting_summary"]["filtered"] is None
    splits = body["splits"]
    for key in ("by_ground", "by_bowling_type", "by_innings", "by_phase", "by_season", "top_matchups"):
        assert key in splits
    assert {r["phase"] for r in splits["by_phase"] if r["role"] == "batting"} == {"Powerplay", "Middle", "Death"}
    assert splits["top_matchups"]["bowlers_faced"]
    # per-ground runs must add up to the career total
    bat_ground_runs = sum(r["runs"] for r in splits["by_ground"] if r["role"] == "batting")
    assert bat_ground_runs == overall["runs"]


def test_kohli_profile_filtered(client):
    body = get_ok(client, f"/api/players/{KOHLI}", bowling_category="Spin", phase="Middle")
    filt = body["batting_summary"]["filtered"]
    assert filt is not None
    assert 0 < filt["runs"] < body["batting_summary"]["overall"]["runs"]
    assert body["filters"]["phase"] == "Middle"


def test_bumrah_profile(client):
    body = get_ok(client, f"/api/players/{BUMRAH}")
    bowl = body["bowling_summary"]["overall"]
    assert bowl["wickets"] > 150
    assert 6.0 < bowl["economy"] < 8.5
    assert body["splits"]["top_matchups"]["batters_bowled_to"]


def test_bowler_runs_on_the_page_match_the_published_csv(client):
    """One definition of the runs a bowler concedes, wherever it is shown. Archer (11 runs) and Varun
    Chakravarthy (8) have the most byes run off their no-balls, which are not theirs, so they are where
    the player page and the CSV would part if either counted them."""
    import csv

    published: dict[str, int] = {}
    with open(DB_PATH.parent / "player_stats" / "by_innings.csv", newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["role"] == "bowling":
                published[row["player_id"]] = published.get(row["player_id"], 0) + int(float(row["runs"]))
    for pid in ("5574750c", "5b7ab5a9", BUMRAH, CHAHAL, ASHWIN):
        bowl = get_ok(client, f"/api/players/{pid}")["bowling_summary"]["overall"]
        assert bowl["runs_conceded"] == published[pid], pid


def test_unknown_player_404(client):
    r = client.get("/api/players/zzzzzzzz")
    assert r.status_code == 404
    assert "zzzzzzzz" in r.json()["detail"]


# --------------------------------------------------------------------------- grounds


def test_grounds_list(client):
    body = get_ok(client, "/api/grounds")
    assert body["total"] == len(body["grounds"]) >= 30
    top = body["grounds"][0]
    assert top["venue_canonical"] == WANKHEDE
    for key in ("matches", "avg_first_innings", "avg_first_innings_score", "chase_win_pct", "toss_field_pct"):
        assert key in top
    assert 140 < top["avg_first_innings"] < 200


def test_wankhede_detail(client):
    body = get_ok(client, f"/api/grounds/{quote(WANKHEDE)}")
    assert body["ground"]["venue_canonical"] == WANKHEDE
    assert body["summary"]["matches"] >= 100
    assert body["phase_scoring"]
    assert {r["phase"] for r in body["phase_scoring"]} == {"Powerplay", "Middle", "Death"}
    assert body["top_batters"] and body["top_bowlers"]
    assert body["pace_vs_spin"]


def test_ground_detail_case_insensitive(client):
    body = get_ok(client, f"/api/grounds/{quote(WANKHEDE.lower())}")
    assert body["summary"]["matches"] >= 100


def test_unknown_ground_404(client):
    r = client.get("/api/grounds/Lord's Cricket Ground")
    assert r.status_code == 404


# --------------------------------------------------------------------------- matchups (history; prediction when trained)


def test_matchup_batter_vs_bowler(client):
    body = get_ok(client, "/api/matchups", batter_id=KOHLI, bowler_id=BUMRAH)
    h2h = body["head_to_head"]
    assert h2h["balls"] > 0
    assert body["batter"]["player_id"] == KOHLI
    assert body["batter"]["display_name"] == "Virat Kohli"
    assert body["opponent"]["type"] == "bowler"
    assert body["opponent"]["display_name"] == "Jasprit Bumrah"
    assert body["model_status"] in ("ok", "unavailable")
    assert "by_phase" in body and "breakdown" in body


def test_matchup_observed_comparison_uses_exact_filter_slice(client):
    params = {"batter_id": KOHLI, "bowler_id": BUMRAH}
    overall = get_ok(client, "/api/matchup", **params, phase="All", innings="Both")
    assert overall["context"] == {"venue_canonical": None, "phase": None, "innings": None}
    assert overall["observed_filtered"] == overall["observed_career"] == overall["head_to_head"]
    specific = get_ok(client, "/api/matchups", **params, phase="Death", innings=2, venue_canonical=WANKHEDE)
    observed = specific["observed_filtered"]
    assert specific["observed_career"] == overall["observed_career"]
    assert observed == specific["head_to_head_in_context"]
    assert (observed["balls"], observed["runs"], observed["dismissals"], observed["strike_rate"]) == (8, 14, 0, 175)
    if specific["model_status"] == "ok":
        assert "Virat Kohli" in specific["summary"] and "Jasprit Bumrah" in specific["summary"]


def test_grounds_return_broadcast_names_for_both_leaderboards(client):
    ground = get_ok(client, "/api/grounds/" + quote(WANKHEDE, safe=""))
    assert all(row["display_name"] for row in ground["top_batters"] + ground["top_bowlers"])
    assert next(row for row in ground["top_bowlers"] if row["player_id"] == BUMRAH)["display_name"] == "Jasprit Bumrah"


@pytest.mark.parametrize(("registered", "broadcast"), [
    ("Christopher Henry Gayle", "Chris Gayle"), ("Mahendra Singh Dhoni", "MS Dhoni"),
    ("Abraham Benjamin de Villiers", "AB de Villiers"), ("Separamadu Lasith Malinga", "Lasith Malinga"),
    ("Rashid Khan Arman", "Rashid Khan"), ("Joseph Charles Buttler", "Jos Buttler"),
    ("David Andrew Warner", "David Warner"), ("Jasprit Jasbirsingh Bumrah", "Jasprit Bumrah"),
    ("Kannaur Lokesh Rahul", "KL Rahul"), ("Suryakumar Ashok Yadav", "Suryakumar Yadav"),
    ("Naveen-ul-Haq Murid", "Naveen-ul-Haq"), ("Pathum Nissanka Silva", "Pathum Nissanka"),
    ("Piyush Pramod Chawla", "Piyush Chawla"),
])
def test_broadcast_name_for_registered_name_alone(registered, broadcast):
    from models.player_names import display_name

    assert display_name(None, registered) == broadcast


def test_matchup_vs_bowling_type_in_context(client):
    body = get_ok(client, "/api/matchups", batter_id=KOHLI, bowling_type="Left-arm Orthodox",
                  phase="Middle", venue_canonical=WANKHEDE)
    assert body["opponent"]["type"] == "bowling_type"
    assert body["head_to_head_in_context"]["balls"] <= body["head_to_head"]["balls"]


def test_matchup_errors(client):
    assert client.get("/api/matchups", params={"batter_id": "zzzzzzzz", "bowler_id": BUMRAH}).status_code == 404
    assert client.get("/api/matchups", params={"batter_id": KOHLI, "phase": "Overtime"}).status_code == 400
    assert client.get("/api/matchups").status_code == 422


# --------------------------------------------------------------------------- recent matches


def test_recent_matches(client):
    body = get_ok(client, "/api/matches/recent", limit=10)
    rows = body["matches"]
    assert len(rows) == 10
    assert rows[0]["match_id"] == FINAL_2026
    assert rows[0]["is_final"] is True
    dates = [r["date"] for r in rows]
    assert dates == sorted(dates, reverse=True)


def test_recent_matches_close_only(client):
    body = get_ok(client, "/api/matches/recent", limit=20, close_only=True)
    rows = body["matches"]
    assert rows
    assert all(r["is_thriller"] for r in rows)
    scores = [r["closeness_score"] for r in rows]
    assert scores == sorted(scores)


def test_recent_matches_by_season(client):
    body = get_ok(client, "/api/matches/recent", limit=500, season=2008)
    assert body["matches"] and all(r["season"] == 2008 for r in body["matches"])


def test_win_curve_unknown_match_404(client):
    assert client.get("/api/matches/0000000/win-curve").status_code == 404


# --------------------------------------------------------------------------- request validation


@pytest.mark.parametrize(
    "payload",
    [
        {"innings": 2, "over": 15.0, "runs": 120, "wickets": 3, "venue_canonical": WANKHEDE},  # chase without target
        {"innings": 1, "over": 15.7, "runs": 120, "wickets": 3, "venue_canonical": WANKHEDE},  # 7 balls in an over
        {"innings": 3, "over": 10.0, "runs": 80, "wickets": 2, "venue_canonical": WANKHEDE},
        {"innings": 1, "over": 10.0, "runs": 80, "wickets": 11, "venue_canonical": WANKHEDE},
    ],
)
def test_win_prob_validation_422(client, payload):
    r = client.post("/api/models/win-prob", json=payload)
    assert r.status_code == 422, r.text
    assert isinstance(r.json()["detail"], str)


def test_fact_check_validation_422(client):
    assert client.post("/api/fact-check", json={"claim": "x"}).status_code == 422


def test_recommend_bowler_validation_422(client):
    r = client.post("/api/tactics/recommend-bowler", json={
        "striker_id": KOHLI, "bowler_ids": [], "venue_canonical": WANKHEDE,
        "innings": 1, "over": 16.0, "runs": 140, "wickets": 3,
    })
    assert r.status_code == 422


# --------------------------------------------------------------------------- before training: clean 503s


@models_untrained
@pytest.mark.parametrize(
    "method,url,payload",
    [
        ("get", "/api/models/metrics", None),
        ("get", "/api/fact-check/featured", None),
        ("post", "/api/fact-check", {"claim": "Virat Kohli struggles against left-arm spin"}),
        ("get", "/api/impact/eras", None),
        ("get", "/api/impact/leaderboard", None),
        ("get", f"/api/impact/player/{KOHLI}", None),
        ("post", "/api/models/win-prob",
         {"innings": 1, "over": 10.0, "runs": 85, "wickets": 2, "venue_canonical": WANKHEDE}),
        ("get", f"/api/matches/{FINAL_2026}/win-curve", None),
    ],
)
def test_model_endpoints_503_before_training(client, method, url, payload):
    r = client.post(url, json=payload) if method == "post" else client.get(url)
    assert r.status_code == 503, r.text
    body = r.json()
    assert body["models_ready"] is False
    assert "train" in body["detail"].lower()


@models_untrained
def test_matchup_falls_back_to_history_before_training(client):
    body = get_ok(client, "/api/matchups", batter_id=KOHLI, bowler_id=BUMRAH)
    assert body["model_status"] == "unavailable"
    assert body["predicted"] is None
    assert body["historical"]["balls"] == body["head_to_head_in_context"]["balls"]


# --------------------------------------------------------------------------- after training: live models


def finite(x) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)


@models_trained
def test_model_metrics(client):
    body = get_ok(client, "/api/models/metrics")
    assert isinstance(body, dict) and body


@models_trained
def test_win_prob_first_innings(client):
    body = client.post("/api/models/win-prob", json={
        "innings": 1, "over": 10.0, "runs": 85, "wickets": 2, "venue_canonical": WANKHEDE,
    })
    assert body.status_code == 200, body.text
    p = body.json()
    assert 0 <= p["batting_win_prob"] <= 1
    assert abs(p["batting_win_prob"] + p["bowling_win_prob"] - 1) < 1e-6
    assert finite(p["current_run_rate"])


@models_trained
def test_win_prob_chase_monotonic_in_wickets(client):
    def prob(wkts):
        r = client.post("/api/models/win-prob", json={
            "innings": 2, "over": 15.0, "runs": 140, "wickets": wkts, "venue_canonical": WANKHEDE, "target": 190,
        })
        assert r.status_code == 200, r.text
        return r.json()["batting_win_prob"]

    assert prob(2) >= prob(8)


@models_trained
def test_win_curve(client):
    body = get_ok(client, f"/api/matches/{FINAL_2026}/win-curve")
    assert body["match_id"] == FINAL_2026
    points = body["points"]
    assert points and all(0 <= pt["team1_win_prob"] <= 1 for pt in points)
    assert {pt["innings"] for pt in points} == {1, 2}


@models_trained
def test_matchup_prediction(client):
    body = get_ok(client, "/api/matchups", batter_id=KOHLI, bowler_id=BUMRAH)
    assert body["model_status"] == "ok"
    pred = body["predicted"]
    assert finite(pred["expected_strike_rate"])
    assert 0 < pred["dismissal_prob_per_ball"] < 1


@models_trained
def test_fact_check_claim(client):
    r = client.post("/api/fact-check", json={"claim": "Virat Kohli struggles against left-arm spin in the middle overs"})
    assert r.status_code == 200, r.text
    assert_strict_json(r.text)
    body = r.json()
    assert body["verdict"] == "PARTIALLY TRUE"
    assert body["comparator_label"] == "Matched IPL peers"
    assert body["statistics"]["sample_size"] == 791
    assert body["primary_metric"]["actual"] == pytest.approx(114.5)
    assert body["comparison_lenses"][0]["secondary"]["actual"] == pytest.approx(65.9)
    assert {c["label"] for c in body["context_breakdown"]["subtype_chips"]} == {
        "Left-arm Orthodox", "Left-arm Wrist-spin",
    }
    assert body["context_breakdown"]["cells"]


@models_trained
def test_left_right_claim_matches_partnership_endpoint(client):
    summary = get_ok(client, "/api/partnerships/left-right")
    for style in ("Spin", "Pace"):
        matched = summary["by_bowling_category"][style]
        response = client.post("/api/fact-check", json={"claim": f"Left-right pairs score faster against {style.lower()}"})
        assert response.status_code == 200, response.text
        r = response.json()
        assert r["comparator_label"] == "Matched same-hand pairs"
        assert r["primary_metric"]["actual"] == pytest.approx(matched["matched_left_right_sr"], abs=0.05)
        assert r["primary_metric"]["baseline"] == pytest.approx(matched["matched_baseline_sr"], abs=0.05)
        assert r["statistics"]["covered_n"] == matched["matched_left_right_balls"]
        assert r["statistics"]["p_value"] == pytest.approx(matched["p_value"], abs=0.00005)


@models_trained
def test_player_peer_par_matches_spin_claim(client):
    splits = get_ok(client, f"/api/players/{SKY}")["splits"]
    response = client.post("/api/fact-check", json={"claim": "Suryakumar Yadav dominates spin"})
    assert response.status_code == 200, response.text
    claim = response.json()
    spin = splits["bowling_category_peers"]["Spin"]
    assert spin["peer_sr"] == pytest.approx(claim["primary_metric"]["baseline"], abs=0.05)
    assert spin["peer_bpd"] == pytest.approx(claim["comparison_lenses"][0]["secondary"]["baseline"], abs=0.051)
    assert spin["peer_covered_balls"] == claim["statistics"]["covered_n"]
    assert all("peer_delta" in row for row in splits["by_phase"] if row["role"] == "batting")
    assert all("peer_sr" in row for row in splits["by_innings"] if row["role"] == "batting")
    assert all("league_sr" in row for row in splits["by_season"] if row["balls"])


@models_trained
def test_ground_matched_spin_gap_matches_fact_checker(client):
    venue = "M. A. Chidambaram Stadium, Chennai"
    ground = get_ok(client, f"/api/grounds/{quote(venue)}")
    r = client.post("/api/fact-check", json={"claim": "Chepauk is a spinners' paradise"})
    assert r.status_code == 200, r.text
    claim = r.json()
    assert claim["verdict"] == "PARTIALLY TRUE"
    assert ground["spin_vs_pace_did_rpo"] == pytest.approx(claim["primary_metric"]["actual"], abs=0.01)
    assert claim["primary_metric"]["actual"] == pytest.approx(-0.20)
    assert "7.30 vs 8.52" in claim["verdict_line"] and "0.20 runs per over" in claim["verdict_line"]
    assert ground["spin_economy"] < ground["pace_economy"]


@models_trained
def test_fact_check_featured(client):
    body = get_ok(client, "/api/fact-check/featured")
    assert isinstance(body, list) and len(body) == 12
    sky = next(r for r in body if r["claim"] == "Suryakumar Yadav dominates spin")
    assert sky["verdict"] == "PARTIALLY TRUE"
    assert len(sky["comparison_lenses"]) == 2
    assert sky["context_breakdown"]["cells"]


@models_trained
def test_impact_leaderboard(client):
    body = get_ok(client, "/api/impact/leaderboard", role="batting", sort="total_wpa", limit=10)
    rows = body["players"]
    assert rows and len(rows) <= 10
    wpa = [r["total_wpa"] for r in rows]
    assert wpa == sorted(wpa, reverse=True)
    bowl = get_ok(client, "/api/impact/leaderboard", role="bowling", sort="impact_rating", limit=10)
    assert bowl["players"]
    assert client.get("/api/impact/leaderboard", params={"sort": "nonsense"}).status_code == 400


@models_trained
def test_impact_player(client):
    body = get_ok(client, f"/api/impact/player/{KOHLI}")
    assert body["player_id"] == KOHLI
    assert body["batting"] is not None
    assert client.get("/api/impact/player/zzzzzzzz").status_code == 404


@models_trained
def test_impact_eras(client):
    body = get_ok(client, "/api/impact/eras")
    seasons = [r["season"] for r in body]
    assert 2008 in seasons and 2026 in seasons


@models_trained
def test_recommend_bowler(client):
    r = client.post("/api/tactics/recommend-bowler", json={
        "striker_id": KOHLI, "non_striker_id": ROHIT, "bowler_ids": [BUMRAH, CHAHAL, ASHWIN],
        "venue_canonical": WANKHEDE, "innings": 2, "over": 16.0, "runs": 145, "wickets": 4, "target": 185,
    })
    assert r.status_code == 200, r.text
    assert_strict_json(r.text)
    body = r.json()
    assert body["match_state"]["target"] == 185
