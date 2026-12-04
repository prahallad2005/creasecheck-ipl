"""Tests for the franchise, comparison and batch fact-check endpoints, against the real DuckDB."""

from __future__ import annotations

import json
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from api.batch_claims import fact_check_batch, split_segments
from api.db import DB_PATH, METRICS_PATH
from api.main import app

pytestmark = pytest.mark.skipif(not DB_PATH.exists(), reason="data/unified/ipl.duckdb not built")

KOHLI = "ba607b88"
ABD = "c4487b84"
ROHIT = "740742ef"
BUMRAH = "462411b3"
NARINE = "9d430b40"
RASHID = "5f547c8b"

models_trained = pytest.mark.skipif(not METRICS_PATH.exists(), reason="models not trained (metrics.json missing)")
models_untrained = pytest.mark.skipif(METRICS_PATH.exists(), reason="models are trained")


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def assert_strict_json(text: str) -> None:
    def reject(token: str):
        raise AssertionError(f"non-strict JSON constant {token}")

    json.loads(text, parse_constant=reject)


def get_ok(client: TestClient, url: str, **params):
    r = client.get(url, params=params)
    assert r.status_code == 200, r.text
    assert_strict_json(r.text)
    return r.json()


# --------------------------------------------------------------------------- teams

SUMMARY_KEYS = {
    "team", "seasons_played", "first_season", "last_season", "matches", "wins", "losses", "ties", "no_results",
    "win_pct", "chase_win_pct", "defend_win_pct", "toss_field_pct", "avg_first_innings", "batting_rpo",
    "bowling_econ", "powerplay_rpo", "middle_rpo", "death_rpo", "powerplay_econ", "middle_econ", "death_econ",
    "pace_econ", "spin_econ", "titles", "finals",
}


def test_teams_list(client):
    body = get_ok(client, "/api/teams")
    teams = body["teams"]
    assert body["total"] == len(teams) >= 10
    names = {t["team"] for t in teams}
    assert {"Chennai Super Kings", "Mumbai Indians", "Royal Challengers Bengaluru"} <= names
    assert [t["matches"] for t in teams] == sorted((t["matches"] for t in teams), reverse=True)
    for t in teams:
        assert SUMMARY_KEYS <= set(t)
        assert t["wins"] + t["losses"] + t["ties"] + t["no_results"] == t["matches"]
        assert t["win_pct"] is None or 0 <= t["win_pct"] <= 100
        assert t["titles"] <= t["finals"] <= t["seasons_played"]
    # one title per season across the league
    assert sum(t["titles"] for t in teams) == sum(1 for _ in get_ok(client, "/api/meta/filters")["seasons"])


def test_mumbai_titles_and_win_pct(client):
    mi = next(t for t in get_ok(client, "/api/teams")["teams"] if t["team"] == "Mumbai Indians")
    assert mi["titles"] == 5
    assert mi["win_pct"] == round(100 * mi["wins"] / (mi["wins"] + mi["losses"]), 1)


def test_team_detail_by_abbreviation(client):
    body = get_ok(client, "/api/teams/CSK")
    assert body["summary"]["team"] == "Chennai Super Kings"
    assert body["summary"]["titles"] == 5
    trend = body["season_trend"]
    assert trend and sum(s["matches"] for s in trend) == body["summary"]["matches"]
    assert [p["phase"] for p in body["phase_profile"]] == ["Powerplay", "Middle", "Death"]
    for p in body["phase_profile"]:
        assert p["batting_rpo"] > 0 and p["league_batting_rpo"] > 0 and p["league_bowling_econ"] > 0
    cats = {c["bowling_category"]: c for c in body["bowling_attack"]}
    assert set(cats) == {"Pace", "Spin"}
    assert abs(sum(c["wicket_share"] for c in cats.values()) - 100) < 0.2
    h2h = body["head_to_head"]
    assert [r["matches"] for r in h2h] == sorted((r["matches"] for r in h2h), reverse=True)
    assert "Mumbai Indians" in {r["opponent"] for r in h2h}
    assert sum(r["matches"] for r in h2h) == body["summary"]["matches"]
    assert len(body["top_batters"]) == 10 and len(body["top_bowlers"]) == 10
    assert body["top_batters"][0]["full_name"] == "Mahendra Singh Dhoni"
    runs = [b["runs"] for b in body["top_batters"]]
    assert runs == sorted(runs, reverse=True)
    wickets = [b["wickets"] for b in body["top_bowlers"]]
    assert wickets == sorted(wickets, reverse=True)


def test_team_detail_by_full_name(client):
    body = get_ok(client, f"/api/teams/{quote('Mumbai Indians')}")
    assert body["summary"]["team"] == "Mumbai Indians"
    assert get_ok(client, "/api/teams/mumbai indians")["summary"]["team"] == "Mumbai Indians"
    assert get_ok(client, "/api/teams/rcb")["summary"]["team"] == "Royal Challengers Bengaluru"
    assert get_ok(client, f"/api/teams/{quote('Kings XI Punjab')}")["summary"]["team"] == "Punjab Kings"


def test_head_to_head_is_symmetric(client):
    csk = {r["opponent"]: r for r in get_ok(client, "/api/teams/CSK")["head_to_head"]}["Mumbai Indians"]
    mi = {r["opponent"]: r for r in get_ok(client, "/api/teams/MI")["head_to_head"]}["Chennai Super Kings"]
    assert csk["matches"] == mi["matches"]
    assert (csk["wins"], csk["losses"], csk["ties"]) == (mi["losses"], mi["wins"], mi["ties"])


def test_unknown_team_404(client):
    r = client.get("/api/teams/Atlantis Avengers")
    assert r.status_code == 404
    assert "Unknown team" in r.json()["detail"]


# --------------------------------------------------------------------------- compare


def _assert_dna(players, keys, require_clutch: bool):
    for p in players:
        assert set(p["dna"]) == set(keys)
        for k, v in p["dna"].items():
            if k == "clutch_impact" and not require_clutch:
                continue
            assert v is not None, (p["player"]["full_name"], k)
            assert 0 <= v <= 100
        assert 1 <= len(p["archetypes"]) <= 3
        assert all(isinstance(a, str) and a for a in p["archetypes"])


def test_compare_batters(client):
    body = get_ok(client, "/api/players/compare", ids=f"{KOHLI},{ABD},{ROHIT}")
    assert body["role"] == "batting"
    assert [p["player"]["player_id"] for p in body["players"]] == [KOHLI, ABD, ROHIT]
    keys = ["scoring_pace", "consistency", "boundary_power", "spin_mastery", "pace_mastery", "clutch_impact"]
    assert [a["key"] for a in body["radar_axes"]] == keys
    _assert_dna(body["players"], keys, require_clutch=METRICS_PATH.exists())
    kohli, abd, _ = body["players"]
    assert kohli["batting_summary"]["runs"] > 8000
    assert abd["dna"]["scoring_pace"] > kohli["dna"]["scoring_pace"]
    assert [r["phase"] for r in kohli["by_phase"]] == ["Powerplay", "Middle", "Death"]
    assert {r["bowling_type"] for r in kohli["by_bowling_type"]} >= {"Right-arm Pace", "Off-spin", "Leg-spin"}
    assert kohli["by_season"][0]["season"] == 2008
    assert {"season", "runs", "strike_rate", "wickets", "economy"} <= set(kohli["by_season"][0])


def test_compare_returns_broadcast_names(client):
    body = get_ok(client, "/api/players/compare", ids="b4b99816,6c19c6e5,f29185a1")
    jaiswal = body["players"][1]["player"]
    assert jaiswal["full_name"] == "Yashasvi Bhupendra Kumar Jaiswal"
    assert jaiswal["display_name"] == "Yashasvi Jaiswal"


def test_compare_bowlers(client):
    body = get_ok(client, "/api/players/compare", ids=f"{BUMRAH},{NARINE},{RASHID}", role="bowling")
    assert body["role"] == "bowling"
    keys = ["economy", "strike_threat", "dot_pressure", "death_control", "powerplay_impact", "clutch_impact"]
    assert [a["key"] for a in body["radar_axes"]] == keys
    _assert_dna(body["players"], keys, require_clutch=METRICS_PATH.exists())
    bumrah = body["players"][0]
    assert bumrah["bowling_summary"]["wickets"] > 150
    assert bumrah["dna"]["death_control"] >= 80
    assert "Death-Overs Lock" in bumrah["archetypes"]
    assert all(p["by_bowling_type"] == [] for p in body["players"])


def test_compare_respects_filters(client):
    full = get_ok(client, "/api/players/compare", ids=f"{KOHLI},{ROHIT}")
    death = get_ok(client, "/api/players/compare", ids=f"{KOHLI},{ROHIT}", phase="death", season_from=2016)
    assert death["filters"] == {"phase": "Death", "season_from": 2016}
    for a, b in zip(full["players"], death["players"]):
        assert b["batting_summary"]["balls"] < a["batting_summary"]["balls"]
        assert min(s["season"] for s in b["by_season"]) >= 2016
        assert a["dna"] != b["dna"]
        assert b["dna_balls"] == b["batting_summary"]["balls"]


@models_trained
def test_compare_impact_present(client):
    body = get_ok(client, "/api/players/compare", ids=f"{KOHLI},{BUMRAH}")
    kohli, bumrah = body["players"]
    assert kohli["impact"]["batting"]["impact_rating"] is not None
    assert bumrah["impact"]["bowling"]["true_econ_delta"] is not None


@pytest.mark.parametrize(
    "params, status",
    [
        ({"ids": KOHLI}, 400),
        ({"ids": f"{KOHLI},{KOHLI}"}, 400),
        ({"ids": f"{KOHLI},{ABD},{ROHIT},{BUMRAH},{NARINE}"}, 400),
        ({"ids": f"{KOHLI},{ABD}", "role": "keeping"}, 400),
        ({"ids": f"{KOHLI},{ABD}", "phase": "tea"}, 400),
        ({"ids": f"{KOHLI},nope1234"}, 404),
    ],
)
def test_compare_validation(client, params, status):
    r = client.get("/api/players/compare", params=params)
    assert r.status_code == status, r.text
    assert r.json()["detail"]


def test_player_profile_route_still_works(client):
    assert get_ok(client, f"/api/players/{KOHLI}")["player"]["player_id"] == KOHLI


# --------------------------------------------------------------------------- batch fact-check

PASSAGE = """What a night at the M. Chinnaswamy Stadium! Virat Kohli struggles against left-arm spin in the middle overs.
The crowd is on its feet; Jasprit Bumrah is the best death bowler in the IPL.
- Teams love chasing at the Chinnaswamy
* Lovely weather here, folks.
1. M.S. Dhoni is the most clutch finisher in IPL history"""


def test_split_segments_keeps_abbreviations():
    segs = split_segments(PASSAGE + "\nKohli vs. Bumrah at St. Xavier ground. Ok. The run rate is 9.5 an over? Sure!")
    assert segs == [
        "What a night at the M. Chinnaswamy Stadium",
        "Virat Kohli struggles against left-arm spin in the middle overs",
        "The crowd is on its feet",
        "Jasprit Bumrah is the best death bowler in the IPL",
        "Teams love chasing at the Chinnaswamy",
        "Lovely weather here, folks",
        "M.S. Dhoni is the most clutch finisher in IPL history",
        "Kohli vs. Bumrah at St. Xavier ground",
        "The run rate is 9.5 an over",
    ]


def test_split_segments_dedupes():
    text = "\n".join([f"Virat Kohli scored runs in season number {i}" for i in range(20)] + ["VIRAT KOHLI scored runs in season number 1"])
    assert len(split_segments(text)) == 20


def test_batch_scorecard_math_and_cap():
    verdicts = ["CONFIRMED", "CONFIRMED", "PARTIALLY TRUE", "BUSTED", "UNPROVEN", "SMALL SAMPLE"]

    def fake_verify(sentence: str) -> dict:
        i = int(sentence.rsplit(" ", 1)[1])
        if i % 3 == 2:
            return {"claim": sentence, "verdict": "SMALL SAMPLE", "parsed_intent": {"claim_type": "unsupported"}}
        return {"claim": sentence, "verdict": verdicts[i % len(verdicts)], "parsed_intent": {"claim_type": "x"}}

    text = "\n".join(f"Commentary segment number {i}" for i in range(15))
    body = fact_check_batch(text, fake_verify)
    assert body["total_segments"] == 12 and len(body["segments_over_cap"]) == 3
    # i in 0..11, unsupported when i % 3 == 2 -> 2, 5, 8, 11
    assert body["skipped_segments"] == 4 and body["tested_claims"] == 8
    # tested i: 0 1 3 4 6 7 9 10 -> CONFIRMED, CONFIRMED, BUSTED, UNPROVEN, CONFIRMED, CONFIRMED, BUSTED, UNPROVEN
    assert body["counts"] == {"CONFIRMED": 4, "PARTIALLY TRUE": 0, "BUSTED": 2, "UNPROVEN": 2, "SMALL SAMPLE": 0}
    assert body["decided_claims"] == 6
    assert body["accuracy_score"] == round(100 * 4 / 6, 1)
    assert [r["tested"] for r in body["results"]] == [True] * 8 + [False] * 4

    def nothing_testable(s: str) -> dict:
        return {"claim": s, "verdict": "SMALL SAMPLE", "parsed_intent": {"claim_type": "unsupported"}}

    empty = fact_check_batch("Lovely weather here, folks", nothing_testable)
    assert empty["decided_claims"] == 0 and empty["accuracy_score"] is None


def test_batch_validation_422(client):
    assert client.post("/api/fact-check/batch", json={"text": "   "}).status_code == 422
    assert client.post("/api/fact-check/batch", json={"text": "x" * 4001}).status_code == 422


@models_untrained
def test_batch_503_before_training(client):
    r = client.post("/api/fact-check/batch", json={"text": PASSAGE})
    assert r.status_code == 503


@models_trained
def test_batch_fact_check_scorecard(client):
    r = client.post("/api/fact-check/batch", json={"text": PASSAGE})
    assert r.status_code == 200, r.text
    assert_strict_json(r.text)
    body = r.json()
    assert body["total_segments"] == 7
    assert body["tested_claims"] + body["skipped_segments"] == body["total_segments"]
    counts = body["counts"]
    assert set(counts) == {"CONFIRMED", "PARTIALLY TRUE", "BUSTED", "UNPROVEN", "SMALL SAMPLE"}
    assert sum(counts.values()) == body["tested_claims"]
    decided = counts["CONFIRMED"] + counts["PARTIALLY TRUE"] + counts["BUSTED"]
    assert body["decided_claims"] == decided
    expected = round(100 * (counts["CONFIRMED"] + 0.5 * counts["PARTIALLY TRUE"]) / decided, 1) if decided else None
    assert body["accuracy_score"] == expected

    tested = [x for x in body["results"] if x["tested"]]
    assert len(tested) == body["tested_claims"]
    # testable claims come first, each group in original order
    flags = [x["tested"] for x in body["results"]]
    assert flags == sorted(flags, reverse=True)
    assert [x["segment_index"] for x in tested] == sorted(x["segment_index"] for x in tested)
    tested_claims = {x["claim"] for x in tested}
    assert "Virat Kohli struggles against left-arm spin in the middle overs" in tested_claims
    assert "Jasprit Bumrah is the best death bowler in the IPL" in tested_claims
    for x in tested:
        assert x["parsed_intent"]["claim_type"] != "unsupported"
        assert x["verdict"] in counts
    assert "Lovely weather here, folks" in body["untested"]
    assert "The crowd is on its feet" in body["untested"]
    assert len(body["untested"]) == body["skipped_segments"]
