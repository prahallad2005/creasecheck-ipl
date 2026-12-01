"""Contract tests for the unified directory built by ``uv run python -m pipeline.ingest``.

These read the generated outputs in ``data/unified/``; run the pipeline first.
Column lists mirror ARCHITECTURE.md Section 2, which the web, api and models
modules build against, so any drift here breaks them.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from pipeline.canonicalize import canonical_team, canonical_venue, normalize_season
from pipeline.enrich import BOWLING_TYPES, normalize_batting_hand, normalize_bowling_style
from pipeline.ingest import DELIVERY_COLUMNS, MATCH_COLUMNS, PLAYER_COLUMNS

ROOT = Path(__file__).resolve().parents[1]
UNIFIED = ROOT / "data" / "unified"
STATS = UNIFIED / "player_stats"
DB_PATH = UNIFIED / "ipl.duckdb"

SPLIT_TAIL = [
    "runs", "balls", "dismissals_or_wickets", "fours", "sixes", "dots",
    "average", "strike_rate", "economy", "boundary_pct", "dot_pct",
]
STAT_COLUMNS = {
    "player_stats_by_ground": [
        "player_id", "full_name", "name", "role", "venue_canonical", "matches", "innings",
        *SPLIT_TAIL,
    ],
    "player_stats_by_bowling_type": [
        "player_id", "full_name", "name", "bowling_category", "bowling_type", "innings",
        "runs", "balls", "dismissals", "fours", "sixes", "dots", "average", "strike_rate",
        "boundary_pct", "dot_pct", "balls_per_dismissal",
    ],
    "player_stats_by_innings": [
        "player_id", "full_name", "name", "role", "innings_num", "matches", *SPLIT_TAIL,
    ],
    "player_stats_by_phase": [
        "player_id", "full_name", "name", "role", "phase", "innings", *SPLIT_TAIL,
    ],
    "batter_vs_bowler": [
        "batter_id", "batter_name", "bowler_id", "bowler_name", "bowling_type",
        "bowling_category", "innings", "runs", "balls", "dismissals", "fours", "sixes",
        "dots", "average", "strike_rate", "dot_pct", "boundary_pct",
    ],
}
STAT_FILES = {
    "player_stats_by_ground": "by_ground",
    "player_stats_by_bowling_type": "by_bowling_type",
    "player_stats_by_innings": "by_innings",
    "player_stats_by_phase": "by_phase",
    "batter_vs_bowler": "batter_vs_bowler",
}
TABLE_COLUMNS = {
    "matches": MATCH_COLUMNS,
    "players": PLAYER_COLUMNS,
    "deliveries": DELIVERY_COLUMNS,
    "match_stages": ["match_id", "stage", "is_playoff"],
    **STAT_COLUMNS,
}
COVERAGE_THRESHOLD = 97.0


@pytest.fixture(scope="module")
def con():
    if not DB_PATH.exists():
        pytest.skip("data/unified/ipl.duckdb missing: run `uv run python -m pipeline.ingest`")
    c = duckdb.connect(str(DB_PATH), read_only=True)
    yield c
    c.close()


def scalar(con, sql: str, *params):
    return con.execute(sql, list(params)).fetchone()[0]


# --- schema & row counts ---------------------------------------------------------

def test_duckdb_has_exactly_the_contract_tables(con):
    tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
    assert tables == set(TABLE_COLUMNS)


@pytest.mark.parametrize("table", list(TABLE_COLUMNS))
def test_duckdb_table_columns_and_rows(con, table):
    cols = [r[0] for r in con.execute(f"DESCRIBE {table}").fetchall()]
    assert cols == TABLE_COLUMNS[table]
    assert scalar(con, f"SELECT count(*) FROM {table}") > 0


@pytest.mark.parametrize("table", ["matches", "players", "deliveries"])
def test_unified_parquet_matches_duckdb(con, table):
    path = UNIFIED / f"{table}.parquet"
    assert path.exists()
    df = pd.read_parquet(path)
    assert list(df.columns) == TABLE_COLUMNS[table]
    assert len(df) == scalar(con, f"SELECT count(*) FROM {table}") > 0


@pytest.mark.parametrize("table", list(STAT_FILES))
@pytest.mark.parametrize("ext", ["parquet", "csv"])
def test_player_stats_files(con, table, ext):
    path = STATS / f"{STAT_FILES[table]}.{ext}"
    assert path.exists()
    df = pd.read_parquet(path) if ext == "parquet" else pd.read_csv(path)
    assert list(df.columns) == STAT_COLUMNS[table]
    assert len(df) == scalar(con, f"SELECT count(*) FROM {table}") > 0


def test_manifest_matches_database(con):
    m = json.loads((UNIFIED / "manifest.json").read_text(encoding="utf-8"))
    for key in (
        "generated_at", "total_matches", "total_deliveries", "seasons", "total_players",
        "total_grounds", "bowling_style_delivery_coverage_pct",
        "bowling_style_bowler_coverage_pct", "batting_hand_delivery_coverage_pct",
    ):
        assert key in m, key
    assert m["total_matches"] == scalar(con, "SELECT count(*) FROM matches")
    assert m["total_deliveries"] == scalar(con, "SELECT count(*) FROM deliveries")
    assert m["total_players"] == scalar(con, "SELECT count(*) FROM players")
    assert m["total_grounds"] == scalar(con, "SELECT count(DISTINCT venue_canonical) FROM matches")
    assert m["seasons"][0] == 2008 and m["seasons"] == sorted(m["seasons"])


# --- canonicalization ------------------------------------------------------------

def test_seasons_are_integers(con):
    seasons = [r[0] for r in con.execute("SELECT DISTINCT season FROM matches ORDER BY 1").fetchall()]
    assert all(isinstance(s, int) for s in seasons)
    assert seasons[0] == 2008 and 2020 in seasons and 2010 in seasons


@pytest.mark.parametrize("old", ["Delhi Daredevils", "Kings XI Punjab",
                                 "Royal Challengers Bangalore", "Rising Pune Supergiants",
                                 "Pune Warriors India"])
def test_no_legacy_team_names(con, old):
    cols = ["team1", "team2", "toss_winner", "winner"]
    for c in cols:
        assert scalar(con, f"SELECT count(*) FROM matches WHERE {c} = ?", old) == 0
    for c in ["batting_team", "bowling_team"]:
        assert scalar(con, f"SELECT count(*) FROM deliveries WHERE {c} = ?", old) == 0


@pytest.mark.parametrize("needle", ["chinnaswamy", "wankhede", "eden", "chidambaram",
                                    "jaitley", "modi", "rajiv gandhi", "sawai", "bindra",
                                    "maharashtra", "dubai", "sharjah"])
def test_one_canonical_name_per_ground(con, needle):
    names = [r[0] for r in con.execute(
        "SELECT DISTINCT venue_canonical FROM matches WHERE lower(venue_canonical) LIKE ?",
        [f"%{needle}%"]).fetchall()]
    assert len(names) == 1, names


def test_legacy_venue_names_are_merged(con):
    for legacy in ["kotla", "sardar patel", "subrata roy", "bangalore"]:
        assert scalar(
            con, "SELECT count(*) FROM matches WHERE lower(venue_canonical) LIKE ?",
            f"%{legacy}%") == 0, legacy


def test_venue_canonical_consistent_everywhere(con):
    assert scalar(con, """
        SELECT count(*) FROM deliveries d JOIN matches m USING (match_id)
        WHERE d.venue_canonical <> m.venue_canonical""") == 0
    assert scalar(con, """
        SELECT count(*) FROM (SELECT DISTINCT venue_canonical FROM player_stats_by_ground)
        WHERE venue_canonical NOT IN (SELECT venue_canonical FROM matches)""") == 0


# --- enrichment & coverage -------------------------------------------------------

def test_bowling_type_coverage_by_legal_deliveries(con):
    pct = scalar(con, """
        SELECT 100.0 * avg(CASE WHEN bowling_type <> 'Unknown' THEN 1 ELSE 0 END)
        FROM deliveries WHERE is_legal_ball AND NOT is_super_over""")
    assert pct >= COVERAGE_THRESHOLD


def test_batting_hand_coverage_by_deliveries(con):
    pct = scalar(con, """
        SELECT 100.0 * avg(CASE WHEN batter_hand <> 'Unknown' THEN 1 ELSE 0 END)
        FROM deliveries WHERE NOT is_super_over""")
    assert pct >= COVERAGE_THRESHOLD


@pytest.mark.parametrize("table", ["players", "deliveries", "player_stats_by_bowling_type",
                                   "batter_vs_bowler"])
def test_bowling_types_in_enum(con, table):
    types = {r[0] for r in con.execute(f"SELECT DISTINCT bowling_type FROM {table}").fetchall()}
    assert types <= set(BOWLING_TYPES)
    cats = {r[0] for r in con.execute(f"SELECT DISTINCT bowling_category FROM {table}").fetchall()}
    assert cats <= {"Pace", "Spin", "Unknown"}


def test_bowling_category_agrees_with_type(con):
    assert scalar(con, """
        SELECT count(*) FROM players WHERE
          (bowling_type IN ('Right-arm Pace','Left-arm Pace') AND bowling_category <> 'Pace') OR
          (bowling_type IN ('Off-spin','Leg-spin','Left-arm Orthodox','Left-arm Wrist-spin')
             AND bowling_category <> 'Spin') OR
          (bowling_type = 'Unknown' AND bowling_category <> 'Unknown')""") == 0


@pytest.mark.parametrize("name,hand,btype", [
    ("JJ Bumrah", "Right-hand", "Right-arm Pace"),
    ("TA Boult", "Right-hand", "Left-arm Pace"),
    ("R Ashwin", "Right-hand", "Off-spin"),
    ("YS Chahal", "Right-hand", "Leg-spin"),
    ("RA Jadeja", "Left-hand", "Left-arm Orthodox"),
    ("Kuldeep Yadav", "Left-hand", "Left-arm Wrist-spin"),
    ("DA Warner", "Left-hand", None),
])
def test_known_player_styles(con, name, hand, btype):
    row = con.execute("SELECT batting_hand, bowling_type FROM players WHERE name = ?",
                      [name]).fetchone()
    assert row is not None, name
    assert row[0] == hand
    if btype:
        assert row[1] == btype


# --- delivery semantics ----------------------------------------------------------

def test_wides_and_noballs_are_not_legal(con):
    assert scalar(con, """SELECT count(*) FROM deliveries
                          WHERE extras_type IN ('wides','noballs') AND is_legal_ball""") == 0
    assert scalar(con, """SELECT count(*) FROM deliveries
                          WHERE extras_type = 'wides' AND is_batter_ball""") == 0
    assert scalar(con, """SELECT count(*) FROM deliveries
                          WHERE extras_type = 'noballs' AND NOT is_batter_ball""") == 0


def test_runs_conceded_is_the_bowlers_share(con):
    # Off the bat on a fair ball; on a wide or no-ball, the bat plus the wides and no-balls as scored.
    # Byes and leg byes are never the bowler's, including those run off a no-ball (entered apart from the
    # no-ball itself since the 2017 law change), and nor are penalty runs.
    assert scalar(con, """SELECT count(*) FROM deliveries
                          WHERE NOT is_wide AND NOT is_noball AND runs_conceded <> runs_batter""") == 0
    assert scalar(con, """SELECT count(*) FROM deliveries WHERE (is_wide OR is_noball)
                          AND NOT runs_conceded BETWEEN runs_batter + 1 AND runs_total""") == 0
    std = "NOT is_super_over AND innings IN (1, 2)"
    conceded = scalar(con, f"SELECT sum(runs_conceded) FROM deliveries WHERE {std}")
    as_scored = scalar(con, f"""SELECT sum(CASE WHEN is_wide OR is_noball THEN runs_total ELSE runs_batter END)
                                FROM deliveries WHERE {std}""")
    assert 60 <= as_scored - conceded < 100          # 63 byes and leg byes off no-balls, 5 penalty runs
    # every published bowling table adds up to the same runs
    for table in ("player_stats_by_ground", "player_stats_by_innings", "player_stats_by_phase"):
        assert scalar(con, f"SELECT sum(runs) FROM {table} WHERE role = 'bowling'") == conceded, table


def test_legal_ball_num_counts_only_legal_balls(con):
    # legal_ball_num is the running count of legal balls including the current one,
    # so an illegal delivery repeats the previous number.
    bad = scalar(con, """
        WITH x AS (
          SELECT legal_ball_num,
                 sum(CASE WHEN is_legal_ball THEN 1 ELSE 0 END) OVER (
                   PARTITION BY match_id, innings ORDER BY over_num, ball_in_over
                   ROWS UNBOUNDED PRECEDING) AS expected
          FROM deliveries)
        SELECT count(*) FROM x WHERE legal_ball_num <> expected""")
    assert bad == 0


def test_team_state_before_ball(con):
    # team_runs_before on each ball equals cumulative runs_total of the earlier balls.
    bad = scalar(con, """
        WITH x AS (
          SELECT team_runs_before,
                 coalesce(sum(runs_total) OVER (
                   PARTITION BY match_id, innings ORDER BY over_num, ball_in_over
                   ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS expected
          FROM deliveries)
        SELECT count(*) FROM x WHERE team_runs_before <> expected""")
    assert bad == 0
    assert scalar(con, """SELECT count(*) FROM deliveries
                          WHERE over_num = 0 AND ball_in_over = 1
                            AND (team_runs_before <> 0 OR team_wickets_before <> 0)""") == 0
    assert scalar(con, "SELECT max(team_wickets_before) FROM deliveries") <= 10


def test_chase_fields(con):
    assert scalar(con, """SELECT count(*) FROM deliveries
                          WHERE innings = 2 AND target_runs IS NULL""") == 0
    assert scalar(con, """SELECT count(*) FROM deliveries
                          WHERE innings = 1 AND (target_runs IS NOT NULL
                                OR runs_required_before IS NOT NULL)""") == 0
    assert scalar(con, """SELECT count(*) FROM deliveries WHERE innings = 2
                          AND runs_required_before <> target_runs - team_runs_before""") == 0
    assert scalar(con, """SELECT count(*) FROM deliveries
                          WHERE balls_remaining_before < 0
                             OR (NOT is_super_over AND balls_remaining_before > 120)""") == 0
    # Innings 1 target for a normal match is first-innings total + 1 (DLS matches differ).
    share = scalar(con, """
        WITH t AS (SELECT match_id, sum(runs_total) AS r FROM deliveries
                   WHERE innings = 1 GROUP BY 1),
             c AS (SELECT DISTINCT match_id, target_runs FROM deliveries WHERE innings = 2)
        SELECT avg(CASE WHEN c.target_runs = t.r + 1 THEN 1.0 ELSE 0 END)
        FROM c JOIN t USING (match_id)""")
    assert share > 0.95


def test_batting_team_won(con):
    assert scalar(con, """
        SELECT count(*) FROM deliveries d JOIN matches m USING (match_id)
        WHERE m.result_type IN ('runs','wickets') AND NOT d.is_super_over
          AND d.batting_team_won IS DISTINCT FROM (d.batting_team = m.winner)""") == 0
    assert scalar(con, """
        SELECT count(*) FROM deliveries d JOIN matches m USING (match_id)
        WHERE m.result_type IN ('tie','no result') AND d.batting_team_won IS NOT NULL""") == 0


def test_run_outs_are_not_bowler_wickets(con):
    assert scalar(con, """SELECT count(*) FROM deliveries
                          WHERE wicket_kind IN ('run out','retired hurt','retired out',
                                                'obstructing the field')
                            AND is_bowler_wicket""") == 0
    assert scalar(con, """SELECT count(*) FROM deliveries
                          WHERE wicket_kind IN ('bowled','caught','lbw','stumped')
                            AND NOT is_bowler_wicket""") == 0


def test_super_overs_flagged_and_excluded(con):
    assert scalar(con, "SELECT count(*) FROM deliveries WHERE is_super_over") > 0
    assert scalar(con, """SELECT count(*) FROM deliveries
                          WHERE is_super_over <> (innings > 2)""") == 0
    assert {r[0] for r in con.execute(
        "SELECT DISTINCT innings_num FROM player_stats_by_innings").fetchall()} == {1, 2}
    # Kohli's career batting runs across phases equal his non-super-over delivery total.
    phase_runs = scalar(con, """SELECT sum(runs) FROM player_stats_by_phase
                                WHERE name = 'V Kohli' AND role = 'batting'""")
    total = scalar(con, """SELECT sum(runs_batter) FROM deliveries
                           WHERE batter = 'V Kohli' AND NOT is_super_over""")
    assert phase_runs == total


def test_phases(con):
    assert scalar(con, """SELECT count(*) FROM deliveries WHERE
        (over_num <= 5 AND phase <> 'Powerplay') OR
        (over_num BETWEEN 6 AND 14 AND phase <> 'Middle') OR
        (over_num >= 15 AND phase <> 'Death')""") == 0


# --- sanity checks on well-known IPL stats ----------------------------------------

def test_kohli_runs(con):
    assert scalar(con, "SELECT total_runs FROM players WHERE name = 'V Kohli'") > 7500
    assert scalar(con, """SELECT sum(runs_batter) FROM deliveries d JOIN matches m
                          USING (match_id) WHERE d.batter = 'V Kohli'
                          AND m.season = 2016 AND NOT d.is_super_over""") == 973


def test_bumrah_wickets(con):
    assert scalar(con, "SELECT total_wickets FROM players WHERE name = 'JJ Bumrah'") > 150


def test_stat_tables_agree_with_players(con):
    kohli = scalar(con, """SELECT sum(runs) FROM player_stats_by_ground
                           WHERE name = 'V Kohli' AND role = 'batting'""")
    assert kohli == scalar(con, "SELECT total_runs FROM players WHERE name = 'V Kohli'")
    bumrah = scalar(con, """SELECT sum(dismissals_or_wickets) FROM player_stats_by_innings
                            WHERE name = 'JJ Bumrah' AND role = 'bowling'""")
    assert bumrah == scalar(con, "SELECT total_wickets FROM players WHERE name = 'JJ Bumrah'")


# --- unit tests for the normalizers ----------------------------------------------

@pytest.mark.parametrize("label,expected", [
    ("2007/08", 2008), ("2009/10", 2010), ("2020/21", 2020), ("2024", 2024), (2019, 2019),
])
def test_normalize_season(label, expected):
    assert normalize_season(label) == expected


def test_canonical_team():
    assert canonical_team("Delhi Daredevils") == "Delhi Capitals"
    assert canonical_team("Kings XI Punjab") == "Punjab Kings"
    assert canonical_team("Royal Challengers Bangalore") == "Royal Challengers Bengaluru"
    assert canonical_team("Deccan Chargers") == "Deccan Chargers"
    assert canonical_team("Gujarat Lions") == "Gujarat Lions"


@pytest.mark.parametrize("raw,city,expected", [
    ("M Chinnaswamy Stadium", "Bangalore", "M. Chinnaswamy Stadium, Bengaluru"),
    ("M.Chinnaswamy Stadium", None, "M. Chinnaswamy Stadium, Bengaluru"),
    ("Feroz Shah Kotla", "Delhi", "Arun Jaitley Stadium, Delhi"),
    ("Sardar Patel Stadium, Motera", "Ahmedabad", "Narendra Modi Stadium, Ahmedabad"),
    ("Subrata Roy Sahara Stadium", "Pune", "Maharashtra Cricket Association Stadium, Pune"),
    ("Punjab Cricket Association IS Bindra Stadium, Mohali, Chandigarh", "Chandigarh",
     "Punjab Cricket Association IS Bindra Stadium, Mohali"),
])
def test_canonical_venue(raw, city, expected):
    assert canonical_venue(raw, city)[0] == expected


@pytest.mark.parametrize("raw,expected", [
    ("Right arm Fast", ("Pace", "Right-arm Pace")),
    ("Left arm Medium fast", ("Pace", "Left-arm Pace")),
    ("Right arm Offbreak", ("Spin", "Off-spin")),
    ("Legbreak Googly", ("Spin", "Leg-spin")),
    ("Slow Left arm Orthodox", ("Spin", "Left-arm Orthodox")),
    ("Left arm Wrist spin", ("Spin", "Left-arm Wrist-spin")),
    ("Right arm Medium, Right arm Offbreak", ("Pace", "Right-arm Pace")),
    (None, ("Unknown", "Unknown")),
])
def test_normalize_bowling_style(raw, expected):
    assert normalize_bowling_style(raw) == expected


def test_normalize_batting_hand():
    assert normalize_batting_hand("Left hand Bat") == "Left-hand"
    assert normalize_batting_hand("Right-hand bat") == "Right-hand"
    assert normalize_batting_hand("Right arm Medium") == "Unknown"
    assert normalize_batting_hand(None) == "Unknown"
