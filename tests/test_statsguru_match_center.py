"""Integration coverage for player filters, Statsguru, and the match center."""

import csv
from io import StringIO

import pytest
from fastapi.testclient import TestClient

from api import db, main

STATS = "/api/statsguru/query"
EXPORT = "/api/statsguru/export.csv"
MATCHES = "/api/matches"
KOHLI = "ba607b88"
BUMRAH = "462411b3"
RCB = "Royal Challengers Bengaluru"
MI = "Mumbai Indians"
WANKHEDE = "Wankhede Stadium, Mumbai"
REGULATION = "NOT is_super_over AND innings IN (1, 2)"


@pytest.fixture(scope="module")
def client():
    if not db.DB_PATH.is_file():
        pytest.skip("requires the unified IPL database")
    with TestClient(main.app) as client:
        yield client


def get(client, path, **params):
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("role", ["batting", "bowling"])
@pytest.mark.parametrize("kind", ["team", "opposition", "playoffs", "final", "won", "lost", "hand", "overs"])
def test_extended_player_filters(client, role, kind):
    batting = role == "batting"
    identifier = KOHLI if batting else BUMRAH
    player_field = "batter_id" if batting else "bowler_id"
    run_field = "runs" if batting else "runs_conceded"
    runs = "runs_batter" if batting else "runs_conceded"
    ball_field = "is_batter_ball" if batting else "is_legal_ball"
    team_field, opposition_field = ("batting_team", "bowling_team") if batting else ("bowling_team", "batting_team")
    cases = {
        "team": ({"team": RCB if batting else MI}, f"{team_field} = ?", [RCB if batting else MI]),
        "opposition": ({"opposition": MI if batting else RCB}, f"{opposition_field} = ?", [MI if batting else RCB]),
        "playoffs": ({"stage": "pLAYOFFS"}, "match_id IN (SELECT match_id FROM match_stages WHERE is_playoff)", []),
        "final": ({"stage": "final"}, "match_id IN (SELECT match_id FROM match_stages WHERE stage = 'Final')", []),
        "won": ({"result": "WON"}, "batting_team_won = ?", [batting]),
        "lost": ({"result": "lost"}, "batting_team_won = ?", [not batting]),
        "hand": ({"batter_hand": "left-HAND"}, "batter_hand = 'Left-hand'", []),
        "overs": ({"over_from": 16, "over_to": 20}, "over_num BETWEEN 15 AND 19", []),
    }
    if batting and kind == "hand":
        identifier = db.query_one("SELECT player_id FROM players WHERE name = 'S Dhawan'")["player_id"]
    params, predicate, values = cases[kind]
    expected = db.query_one(f"""
        SELECT sum({runs}) AS runs, count(*) FILTER (WHERE {ball_field}) AS balls
        FROM deliveries WHERE {REGULATION} AND {player_field} = ? AND {predicate}
    """, [identifier, *values])
    assert expected["balls"] > 0
    players = get(client, "/api/players", role=role, sort="balls", min_balls=0, limit=500, **params)
    row = next(row for row in players["players"] if row["player_id"] == identifier)
    profile = get(client, f"/api/players/{identifier}", **params)
    filtered = profile[f"{role}_summary"]["filtered"]
    assert filtered[run_field] == row[run_field] == expected["runs"]
    assert filtered["balls"] == row["balls"] == expected["balls"]
    assert profile["filters"] == players["filters"]
    if kind in ("team", "opposition", "won", "lost"):
        matchups = profile["splits"]["top_matchups"]["bowlers_faced" if batting else "batters_bowled_to"]
        expected_matchups = db.query(f"""
            SELECT {"bowler_id" if batting else "batter_id"} AS opponent_id,
                   count(*) FILTER (WHERE is_batter_ball) AS balls
            FROM deliveries WHERE {REGULATION} AND {player_field} = ? AND {predicate}
            GROUP BY 1
        """, [identifier, *values])
        balls_by_id = {row["opponent_id"]: row["balls"] for row in expected_matchups}
        assert matchups and all(row["balls"] == balls_by_id[row["opponent_id"]] for row in matchups)


@pytest.mark.parametrize("params", [
    {"stage": "knockout"}, {"result": "tie"}, {"batter_hand": "ambidextrous"},
    {"over_from": 0}, {"over_to": 21}, {"over_from": 18, "over_to": 12},
])
def test_invalid_shared_filters(client, params):
    for path in ("/api/players", f"/api/players/{KOHLI}", STATS, EXPORT):
        response = client.get(path, params=params)
        assert response.status_code == 400 and response.json()["detail"], response.text


def test_filter_metadata(client):
    metadata = get(client, "/api/meta/filters")
    expected = db.query("SELECT team1 AS team FROM matches UNION SELECT team2 FROM matches ORDER BY 1")
    assert metadata["teams"] == [row["team"] for row in expected]
    assert metadata["stages"] == ["league", "playoffs", "final"]
    assert metadata["batter_hands"] == ["Right-hand", "Left-hand"]


def test_statsguru_presets(client):
    presets = get(client, "/api/statsguru/presets")
    assert len(presets) == len({preset["id"] for preset in presets}) == 8
    for preset in presets:
        assert preset["title"] and preset["description"] and preset["params"]
        result = get(client, STATS, **preset["params"])
        assert result["rows"] and result["total_rows"] >= len(result["rows"])


@pytest.mark.parametrize("discipline,group,sort", [
    ("batting", "player", "strike_rate"),
    ("batting", "season", "key"),
    ("batting", "ground", "runs"),
    ("batting", "stage", "fifties"),
    ("batting", "match_innings", "runs"),
    ("bowling", "player", "economy"),
    ("bowling", "opposition", "wickets"),
    ("bowling", "phase", "maidens"),
    ("bowling", "match_innings", "runs_conceded"),
    ("partnerships", "pair", "runs"),
    ("partnerships", "phase", "run_rate"),
    ("partnerships", "team", "highest"),
    ("partnerships", "match_innings", "balls"),
    ("team", "team", "wins"),
    ("team", "over", "key"),
    ("team", "innings", "win_pct"),
    ("team", "match_innings", "runs"),
])
def test_statsguru_groupings(client, discipline, group, sort):
    result = get(client, STATS, discipline=discipline, group_by=group, sort=sort, order="asc",
                 season_from=2024, season_to=2026, min_balls=6, limit=3)
    assert (result["discipline"], result["group_by"], result["sort"], result["order"]) == (discipline, group, sort, "asc")
    rows = result["rows"]
    assert 1 <= len(rows) <= 3
    assert result["total_rows"] >= len(rows)
    assert all(row["balls"] >= 6 for row in rows)
    values = [row[sort] for row in rows if row[sort] is not None]
    assert values == sorted(values)
    hint = result["chart_hint"]
    assert hint["x_key"] == "label"
    if group == "match_innings":
        assert hint["type"] == "none"
        assert all({"match_id", "date", "season", "stage", "venue_canonical", "team", "opposition",
                    "innings", "result"} <= row.keys() for row in rows)
        assert all(row["result"] in ("Won", "Lost", "NR/Tie") for row in rows)
    else:
        assert hint["type"] == ("line" if group in ("over", "season") else "bar")
        assert all(row["label"] and row["key"] is not None and hint["y_key"] in row for row in rows)


def test_statsguru_batting_summary_and_thresholds(client):
    expected = db.query_one(f"""
        SELECT count(DISTINCT match_id) AS matches, sum(runs_batter) AS runs,
               count(*) FILTER (WHERE is_batter_ball) AS balls,
               count(*) FILTER (WHERE is_bowler_wicket) AS dismissals
        FROM deliveries WHERE {REGULATION} AND season BETWEEN 2018 AND 2026 AND over_num >= 15
             AND bowling_category = 'Pace' AND match_id IN (SELECT match_id FROM match_stages WHERE is_playoff)
    """)
    params = {"season_from": 2018, "season_to": 2026, "stage": "playoffs", "bowling_category": "pace",
              "over_from": 16}
    result = get(client, STATS, **params, min_balls=30, min_innings=2, limit=1)
    assert result["total_rows"] > len(result["rows"]) == 1
    assert result["rows"][0]["balls"] >= 30 and result["rows"][0]["innings"] >= 2
    summary = result["summary"]
    assert {key: summary[key] for key in expected} == expected
    assert summary["average"] == pytest.approx(expected["runs"] / expected["dismissals"], abs=0.005)
    assert summary["strike_rate"] == pytest.approx(100 * expected["runs"] / expected["balls"], abs=0.005)
    empty = get(client, STATS, **params, min_balls=99999)
    assert empty["total_rows"] == 0 and empty["rows"] == [] and empty["summary"] == summary
    assert get(client, STATS, player_id="nonexistent")["summary"]["runs"] == 0


def test_statsguru_bowling_summary_and_best_figures(client):
    expected = db.query_one(f"""
        WITH overs AS (
            SELECT match_id, innings, over_num, sum(runs_conceded) AS runs,
                   count(*) FILTER (WHERE is_legal_ball) AS balls,
                   count(*) FILTER (WHERE is_bowler_wicket) AS wickets
            FROM deliveries WHERE {REGULATION} AND bowler_id = ? AND bowling_team = ?
                AND NOT batting_team_won AND venue_canonical = ?
            GROUP BY 1, 2, 3
        )
        SELECT count(DISTINCT match_id) AS matches, sum(balls) AS balls, sum(runs) AS runs_conceded,
               sum(wickets) AS wickets, count(*) FILTER (WHERE balls = 6 AND runs = 0) AS maidens
        FROM overs
    """, [BUMRAH, MI, WANKHEDE])
    params = {"discipline": "bowling", "player_id": BUMRAH, "team": MI, "result": "won", "ground": WANKHEDE}
    result = get(client, STATS, **params)
    row = result["rows"][0]
    assert row["player_id"] == BUMRAH and row["sub_label"]
    assert {key: row[key] for key in expected} == expected
    assert row["economy"] == pytest.approx(6 * expected["runs_conceded"] / expected["balls"], abs=0.005)
    detail = get(client, STATS, **params, group_by="match_innings", limit=250)["rows"]
    best = min(detail, key=lambda row: (-row["wickets"], row["runs_conceded"]))
    assert row["best_figures"] == f"{best['wickets']}/{best['runs_conceded']}"
    assert len(detail) == row["innings"] == len({row["match_id"] for row in detail})
    assert all(row["result"] == "Won" and row["team"] == MI for row in detail)


def test_statsguru_match_innings_and_partnership_accuracy(client):
    batting = get(client, STATS, group_by="match_innings", limit=1)["rows"][0]
    assert (batting["runs"], batting["balls"], batting["not_out"]) == (175, 66, True)
    assert batting["player_name"].endswith("Gayle")
    assert get(client, STATS, group_by="match_innings", min_innings=2)["total_rows"] == 0
    partnership = get(client, STATS, discipline="partnerships", group_by="match_innings", limit=1)["rows"][0]
    ids = (partnership["player1_id"], partnership["player2_id"])
    assert partnership["highest"] == partnership["runs"] == 229
    assert ids == tuple(sorted(ids)) and KOHLI in ids
    pairs = get(client, STATS, discipline="partnerships", group_by="player", player_id=KOHLI, min_balls=200)
    assert pairs["group_by"] == "pair" and pairs["rows"]
    assert all(row["key"] == f"{row['player1_id']}|{row['player2_id']}" for row in pairs["rows"])
    assert all(KOHLI in (row["player1_id"], row["player2_id"]) for row in pairs["rows"])


def test_statsguru_team_over_rates_and_totals(client):
    rows = get(client, STATS, discipline="team", group_by="over", sort="key", order="asc",
               season_from=2023, over_from=16, over_to=20)["rows"]
    expected = db.query(f"""
        SELECT over_num + 1 AS key, sum(runs_total) AS runs, count(*) FILTER (WHERE is_legal_ball) AS balls,
               count(DISTINCT match_id) AS matches
        FROM deliveries WHERE {REGULATION} AND season >= 2023 AND over_num >= 15 GROUP BY 1 ORDER BY 1
    """)
    assert [row["key"] for row in rows] == list(range(16, 21))
    assert [{key: row[key] for key in expected[0]} for row in rows] == expected
    assert all(row["run_rate"] == pytest.approx(6 * row["runs"] / row["balls"], abs=0.005) for row in rows)


@pytest.mark.parametrize("params", [
    {"discipline": "fielding"}, {"discipline": "bowling", "group_by": "pair"},
    {"discipline": "team", "group_by": "player"}, {"discipline": "partnerships", "group_by": "stage"},
    {"sort": "economy"}, {"sort": "runs desc"}, {"order": "up"}, {"innings": 3},
    {"season_from": 2026, "season_to": 2024}, {"min_balls": -1}, {"min_innings": -2},
])
def test_statsguru_validation(client, params):
    for path in (STATS, EXPORT):
        response = client.get(path, params=params)
        assert response.status_code == 400 and response.json()["detail"], response.text


def test_statsguru_csv(client):
    params = {"discipline": "batting", "group_by": "match_innings", "stage": "final", "limit": 3}
    response = client.get(EXPORT, params=params)
    assert response.status_code == 200 and response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == 'attachment; filename="creasecheck-statsguru-batting-match_innings.csv"'
    reader = csv.DictReader(StringIO(response.text))
    rows = list(reader)
    expected = get(client, STATS, **params)["rows"]
    assert reader.fieldnames == list(expected[0])
    assert [row["player_name"] for row in rows] == [row["player_name"] for row in expected]
    assert [int(row["runs"]) for row in rows] == [row["runs"] for row in expected]
    empty = csv.DictReader(StringIO(client.get(EXPORT, params=params | {"min_balls": 9999}).text))
    assert empty.fieldnames == reader.fieldnames and list(empty) == []
    assert len(get(client, STATS, limit=10000)["rows"]) == 250
    export = client.get(EXPORT, params={"group_by": "match_innings", "limit": 10000})
    assert export.status_code == 200 and len(list(csv.DictReader(StringIO(export.text)))) == 1000


def test_match_archive_filters_and_pagination(client):
    matches = get(client, MATCHES)
    total = db.query_one("SELECT count(*) AS total FROM matches")["total"]
    assert (matches["total"], matches["limit"], matches["offset"], len(matches["matches"])) == (total, 40, 0, 40)
    keys = [(row["date"], row["match_id"]) for row in matches["matches"]]
    assert keys == sorted(keys, reverse=True)
    seasons = get(client, MATCHES, season_from=2024, season_to=2025, season=2025, team=MI, limit=2)
    second = get(client, MATCHES, season=2025, team=MI, limit=2, offset=2)
    assert seasons["total"] == second["total"] > 2
    assert not {m["match_id"] for m in seasons["matches"]} & {m["match_id"] for m in second["matches"]}
    assert all(m["season"] == 2025 and MI in (m["team1"], m["team2"]) for m in seasons["matches"] + second["matches"])
    assert get(client, MATCHES, offset=total)["matches"] == []
    assert get(client, MATCHES, limit=500)["limit"] == 100
    finals = get(client, MATCHES, stage="FINAL")
    assert finals["total"] == 19 and all(m["stage"] == "Final" and m["is_playoff"] for m in finals["matches"])
    assert all(not m["is_playoff"] for m in get(client, MATCHES, stage="league")["matches"])
    assert all(m["is_playoff"] for m in get(client, MATCHES, stage="playoffs")["matches"])
    ground = get(client, MATCHES, ground=WANKHEDE.lower())
    assert ground["matches"] and all(m["venue_canonical"] == WANKHEDE for m in ground["matches"])
    final = finals["matches"][0]
    for term in (final["date"], final["player_of_match"], final["city"].lower(), final["team1"].lower()):
        hits = get(client, MATCHES, stage="final", search=term)
        assert final["match_id"] in [match["match_id"] for match in hits["matches"]]
    assert get(client, MATCHES, search="%")["matches"] == []
    assert client.get(MATCHES, params={"stage": "invalid"}).status_code == 400


@pytest.mark.parametrize("match_id", ["1535465", "392190", "1527685", "598027"])
def test_scorecard_invariants(client, match_id):
    result = get(client, f"{MATCHES}/{match_id}/scorecard")
    actual = result["match"]
    expected = db.query_one("SELECT * FROM matches WHERE match_id = ?", [match_id])
    assert all(actual[key] == expected[key] for key in expected if key != "venue_raw")
    assert actual["result_text"]
    assert result["has_super_over"] == expected["is_super_over"]
    assert [entry["over"] for entry in result["worm"]] == list(range(1, 21))
    for number in (1, 2):
        innings = next((inn for inn in result["innings"] if inn["innings_num"] == number), None)
        if innings is None:
            assert expected[f"innings{number}_runs"] is None
            assert all(point[f"inn{number}_runs"] is None for point in result["worm"])
            continue
        assert innings["runs"] == expected[f"innings{number}_runs"]
        assert innings["wickets"] == expected[f"innings{number}_wickets"]
        assert sum(batter["runs"] for batter in innings["batting"]) + innings["extras"]["total"] == innings["runs"]
        assert sum(value for key, value in innings["extras"].items() if key != "total") == innings["extras"]["total"]
        assert innings["wickets"] == len(innings["fall_of_wickets"])
        assert [w["wicket_num"] for w in innings["fall_of_wickets"]] == list(range(1, innings["wickets"] + 1))
        assert sum(bowler["legal_balls"] for bowler in innings["bowling"]) == innings["legal_balls"]
        assert sum(p["runs"] for p in innings["phases"]) == innings["runs"]
        assert sum(p["wickets"] for p in innings["phases"]) == innings["wickets"]
        assert sum(p["runs"] for p in innings["partnerships"]) == innings["runs"]
        assert sum(p["balls"] for p in innings["partnerships"]) == innings["legal_balls"]
        over_rows = innings["overs_summary"]
        assert over_rows[-1]["cumulative_runs"] == innings["runs"]
        assert over_rows[-1]["cumulative_wickets"] == innings["wickets"]
        assert len(over_rows) == sum(point[f"inn{number}_over_runs"] is not None for point in result["worm"])
        assert sum(len(over["wicket_batters"]) for over in over_rows) == innings["wickets"]
        for over in over_rows:
            point = result["worm"][over["over"] - 1]
            assert point[f"inn{number}_runs"] == over["cumulative_runs"]
            assert point[f"inn{number}_over_runs"] == over["runs"]
        whole, partial = divmod(innings["legal_balls"], 6)
        assert innings["overs"] == f"{whole}.{partial}"
    if expected["is_super_over"]:
        assert actual["result_text"].startswith("Super Over")
        assert [inning["innings_num"] for inning in result["super_over_summary"]] == [3, 4]


def test_match_scorecard_injury_extras_and_not_found(client):
    match = db.query_one("""
        SELECT match_id, innings, player_out_id FROM deliveries
        WHERE wicket_kind = 'retired hurt' AND NOT is_super_over ORDER BY date DESC LIMIT 1
    """)
    path = f"{MATCHES}/{match['match_id']}/scorecard"
    inning = get(client, path)["innings"][match["innings"] - 1]
    assert match["player_out_id"] not in {w["batter_id"] for w in inning["fall_of_wickets"]}
    assert next(row for row in inning["batting"] if row["player_id"] == match["player_out_id"])["not_out"]
    extras = db.query_one("""
        SELECT match_id, innings FROM deliveries WHERE is_noball AND runs_extras > runs_conceded - runs_batter
        AND NOT is_super_over LIMIT 1
    """)
    match_id, innings = extras["match_id"], extras["innings"]
    assert get(client, f"{MATCHES}/{match_id}/scorecard")["innings"][innings - 1]["extras"]["unclassified"] > 0
    response = client.get(f"{MATCHES}/nonexistent/scorecard")
    assert response.status_code == 404 and "Unknown match" in response.json()["detail"]
