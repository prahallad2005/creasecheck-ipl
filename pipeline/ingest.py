"""Build the CreaseCheck unified IPL directory from Cricsheet.

Run with ``uv run python -m pipeline.ingest [--force]``.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd
import requests

from pipeline.canonicalize import canonical_team, canonical_venue, normalize_season
from pipeline.enrich import (
    PlayerRegistry,
    bowling_category_for,
    normalize_batting_hand,
    normalize_bowling_style,
)

log = logging.getLogger("pipeline.ingest")

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
UNIFIED_DIR = ROOT / "data" / "unified"
STATS_DIR = UNIFIED_DIR / "player_stats"

SOURCES = {
    "ipl_json.zip": "https://cricsheet.org/downloads/ipl_json.zip",
    "people.csv": "https://cricsheet.org/register/people.csv",
    "player_meta.csv": "https://raw.githubusercontent.com/mavaali/cricket-mcp/main/data/player_meta.csv",
}

# Dismissals not credited to the bowler.
NON_BOWLER_WICKETS = {"run out", "retired hurt", "retired out", "obstructing the field", "retired not out"}
# Not a dismissal at all: the batter may return, and the team has not lost a wicket.
NOT_DISMISSALS = {"retired hurt", "retired not out"}
EXTRAS_PRIORITY = ("wides", "noballs", "byes", "legbyes", "penalty")

MATCH_COLUMNS = [
    "match_id", "season", "date", "venue_raw", "venue_canonical", "city", "team1", "team2",
    "toss_winner", "toss_decision", "winner", "result_type", "result_margin", "player_of_match",
    "innings1_team", "innings1_runs", "innings1_wickets", "innings2_team", "innings2_runs",
    "innings2_wickets", "is_super_over",
]
PLAYER_COLUMNS = [
    "player_id", "name", "full_name", "unique_name", "cricinfo_id", "country", "playing_role",
    "batting_hand", "bowling_style_raw", "bowling_category", "bowling_type", "first_season",
    "last_season", "matches_played", "total_runs", "total_balls_faced", "total_wickets",
    "total_balls_bowled",
]
DELIVERY_COLUMNS = [
    "match_id", "season", "date", "venue_canonical", "innings", "is_super_over", "over_num",
    "ball_in_over", "legal_ball_num", "phase", "batting_team", "bowling_team", "batter",
    "batter_id", "batter_hand", "non_striker", "non_striker_id", "bowler", "bowler_id",
    "bowling_category", "bowling_type", "runs_batter", "runs_extras", "runs_total",
    "runs_conceded", "extras_type", "is_wide", "is_noball", "is_legal_ball", "is_batter_ball",
    "is_four", "is_six", "is_dot", "is_wicket", "is_bowler_wicket", "wicket_kind", "player_out",
    "player_out_id", "team_runs_before", "team_wickets_before", "target_runs",
    "runs_required_before", "balls_remaining_before", "batting_team_won",
]

STAT_TABLES = {
    "player_stats_by_ground": "by_ground",
    "player_stats_by_bowling_type": "by_bowling_type",
    "player_stats_by_innings": "by_innings",
    "player_stats_by_phase": "by_phase",
    "batter_vs_bowler": "batter_vs_bowler",
}


# --------------------------------------------------------------------------- download

def download_sources(raw_dir: Path = RAW_DIR, force: bool = False) -> dict[str, Path]:
    raw_dir.mkdir(parents=True, exist_ok=True)
    paths = {}
    for fname, url in SOURCES.items():
        dest = raw_dir / fname
        paths[fname] = dest
        if dest.exists() and dest.stat().st_size > 0 and not force:
            log.info("cached %s (%d bytes)", fname, dest.stat().st_size)
            continue
        log.info("downloading %s", url)
        tmp = dest.with_suffix(dest.suffix + ".part")
        with requests.get(url, stream=True, timeout=120, headers={"User-Agent": "creasecheck-pipeline"}) as r:
            r.raise_for_status()
            with open(tmp, "wb") as fh:
                # iter_content decodes Content-Encoding (GitHub raw serves gzip); r.raw would not.
                for chunk in r.iter_content(chunk_size=1 << 20):
                    fh.write(chunk)
        tmp.replace(dest)
    return paths


# --------------------------------------------------------------------------- parsing

def _phase(over_num: int) -> str:
    if over_num <= 5:
        return "Powerplay"
    if over_num <= 14:
        return "Middle"
    return "Death"


def _extras_type(extras: dict) -> str | None:
    for k in EXTRAS_PRIORITY:
        if k in extras:
            return k
    return None


def parse_match(match_id: str, data: dict) -> tuple[dict, list[dict], dict[str, str], dict[str, list[str]]]:
    """Parse one Cricsheet match into (match row, delivery rows, registry, players by team)."""
    info = data["info"]
    match_date = info["dates"][0]
    season = normalize_season(info["season"], match_date)
    venue_raw = info.get("venue")
    venue_canon, city, matched = canonical_venue(venue_raw, info.get("city"))
    if not matched:
        log.warning("venue without canonical rule: %r (%s)", venue_raw, info.get("city"))
    registry = info.get("registry", {}).get("people", {})
    teams = [canonical_team(t) for t in info["teams"]]
    outcome = info.get("outcome", {})
    winner = canonical_team(outcome.get("winner") or outcome.get("eliminator"))
    result = outcome.get("result")
    by = outcome.get("by", {})
    if result == "no result":
        result_type, margin, winner = "no result", None, None
    elif result == "tie":
        result_type, margin = "tie", None
    elif "runs" in by:
        result_type, margin = "runs", int(by["runs"])
    elif "wickets" in by:
        result_type, margin = "wickets", int(by["wickets"])
    else:
        result_type, margin = (result or "unknown"), None

    toss = info.get("toss", {})
    pom = info.get("player_of_match") or []

    rows: list[dict] = []
    innings_summary: dict[int, dict] = {}
    has_super_over = False
    innings1_runs = None
    for idx, inn in enumerate(data.get("innings", []), start=1):
        is_super = bool(inn.get("super_over")) or idx > 2
        has_super_over |= is_super
        batting_team = canonical_team(inn["team"])
        bowling_team = next((t for t in teams if t != batting_team), None)
        target = inn.get("target") or {}
        target_runs = None
        max_balls = 120
        if idx == 2 and not is_super:
            target_runs = target.get("runs") or (innings1_runs + 1 if innings1_runs is not None else None)
            if target.get("overs"):
                ov = float(target["overs"])
                max_balls = int(ov) * 6 + round((ov - int(ov)) * 10)
        elif is_super:
            max_balls = 6
            if target.get("runs"):
                target_runs = target["runs"]
        if is_super:
            batting_team_won = None
        elif winner is None or result_type == "tie":
            batting_team_won = None
        else:
            batting_team_won = batting_team == winner

        runs, wkts, legal = 0, 0, 0
        for ov in inn.get("overs", []):
            over_num = int(ov["over"])
            for ball_idx, d in enumerate(ov.get("deliveries", []), start=1):
                extras = d.get("extras", {})
                is_wide = "wides" in extras
                is_noball = "noballs" in extras
                is_legal = not is_wide and not is_noball
                r = d["runs"]
                wickets = d.get("wickets", [])
                first_w = wickets[0] if wickets else {}
                kinds = [w["kind"] for w in wickets]
                is_bowler_wicket = any(k not in NON_BOWLER_WICKETS for k in kinds)
                team_wkts_here = sum(1 for k in kinds if k not in NOT_DISMISSALS)
                legal_before = legal
                if is_legal:
                    legal += 1
                player_out = first_w.get("player_out")
                row = {
                    "match_id": match_id,
                    "season": season,
                    "date": match_date,
                    "venue_canonical": venue_canon,
                    "innings": idx,
                    "is_super_over": is_super,
                    "over_num": over_num,
                    "ball_in_over": ball_idx,
                    "legal_ball_num": legal,
                    "phase": _phase(over_num),
                    "batting_team": batting_team,
                    "bowling_team": bowling_team,
                    "batter": d["batter"],
                    "batter_id": registry.get(d["batter"]),
                    "non_striker": d["non_striker"],
                    "non_striker_id": registry.get(d["non_striker"]),
                    "bowler": d["bowler"],
                    "bowler_id": registry.get(d["bowler"]),
                    "runs_batter": int(r["batter"]),
                    "runs_extras": int(r["extras"]),
                    "runs_total": int(r["total"]),
                    "extras_type": _extras_type(extras),
                    "is_wide": is_wide,
                    "is_noball": is_noball,
                    "is_legal_ball": is_legal,
                    "is_batter_ball": not is_wide,
                    "is_four": r["batter"] == 4,
                    "is_six": r["batter"] == 6,
                    "is_dot": is_legal and r["total"] == 0,
                    "is_wicket": bool(wickets),
                    "is_bowler_wicket": is_bowler_wicket,
                    "wicket_kind": first_w.get("kind"),
                    "player_out": player_out,
                    "player_out_id": registry.get(player_out) if player_out else None,
                    "team_runs_before": runs,
                    "team_wickets_before": wkts,
                    "target_runs": target_runs,
                    "runs_required_before": (target_runs - runs) if target_runs is not None else None,
                    "balls_remaining_before": max(max_balls - legal_before, 0),
                    "batting_team_won": batting_team_won,
                    # Runs charged to the bowler: off the bat, plus the wides and no-balls as the scorer
                    # recorded them. Byes, leg byes and penalty runs are not his, including byes run off
                    # a no-ball, which the scorers have entered separately since the 2017 law change.
                    # Every bowling figure (CSVs, API, models) reads this one column.
                    "runs_conceded":int(r["batter"]) + int(extras.get("wides", 0)) + int(extras.get("noballs", 0)),
                }
                rows.append(row)
                runs += int(r["total"])
                wkts += team_wkts_here
        if not is_super:
            innings_summary[idx] = {"team": batting_team, "runs": runs, "wickets": wkts}
            if idx == 1:
                innings1_runs = runs

    i1, i2 = innings_summary.get(1), innings_summary.get(2)
    # For a match abandoned before innings 1 was batted, fall back to the toss outcome.
    innings1_team = i1["team"] if i1 else None
    match_row = {
        "match_id": match_id,
        "season": season,
        "date": match_date,
        "venue_raw": venue_raw,
        "venue_canonical": venue_canon,
        "city": city,
        "team1": teams[0],
        "team2": teams[1],
        "toss_winner": canonical_team(toss.get("winner")),
        "toss_decision": toss.get("decision"),
        "winner": winner,
        "result_type": result_type,
        "result_margin": margin,
        "player_of_match": ", ".join(pom) if pom else None,
        "innings1_team": innings1_team,
        "innings1_runs": i1["runs"] if i1 else None,
        "innings1_wickets": i1["wickets"] if i1 else None,
        "innings2_team": i2["team"] if i2 else None,
        "innings2_runs": i2["runs"] if i2 else None,
        "innings2_wickets": i2["wickets"] if i2 else None,
        "is_super_over": has_super_over,
    }
    players_by_team = {canonical_team(t): names for t, names in info.get("players", {}).items()}
    stage = (info.get("event") or {}).get("stage")
    match_row["_stage"] = stage
    return match_row, rows, registry, players_by_team


def parse_archive(zip_path: Path, *, match_lineups: list[dict] | None = None):
    matches, deliveries = [], []
    appearances: dict[str, list[tuple[str, int, str]]] = defaultdict(list)  # id -> [(match, season, date)]
    names: dict[str, list[tuple[str, str]]] = defaultdict(list)  # id -> [(date, name)]
    with zipfile.ZipFile(zip_path) as z:
        files = sorted(n for n in z.namelist() if n.endswith(".json"))
        for n in files:
            match_id = Path(n).stem
            data = json.loads(z.read(n))
            m, rows, registry, players_by_team = parse_match(match_id, data)
            matches.append(m)
            deliveries.extend(rows)
            seen: dict[str, str] = {}
            for team, team_players in players_by_team.items():
                for position, name in enumerate(team_players, 1):
                    if registry.get(name):
                        pid = registry[name]
                        seen[pid] = name
                        if match_lineups is not None:
                            match_lineups.append(dict(match_id=match_id, team=team, player_id=pid, position=position))
            for row in rows:
                for role in ("batter", "non_striker", "bowler"):
                    pid = row[f"{role}_id"]
                    if pid:
                        seen.setdefault(pid, row[role])
            for pid, name in seen.items():
                appearances[pid].append((match_id, m["season"], m["date"]))
                names[pid].append((m["date"], name))
    log.info("parsed %d matches, %d deliveries", len(matches), len(deliveries))
    return matches, deliveries, appearances, names


# --------------------------------------------------------------------------- tables

def build_players(deliveries: pd.DataFrame, appearances, names, registry: PlayerRegistry) -> pd.DataFrame:
    std = deliveries[~deliveries["is_super_over"]]
    bat = std.groupby("batter_id").agg(total_runs=("runs_batter", "sum"), total_balls_faced=("is_batter_ball", "sum"))
    bowl = std.groupby("bowler_id").agg(total_wickets=("is_bowler_wicket", "sum"), total_balls_bowled=("is_legal_ball", "sum"))
    ids = set(names) | set(appearances)
    rows = []
    for pid in sorted(ids):
        name = max(names[pid])[1] if names.get(pid) else pid
        meta = registry.lookup(pid, name)
        cat, btype = normalize_bowling_style(meta.bowling_style_raw)
        apps = {a[0]: a for a in appearances.get(pid, [])}
        seasons = [a[1] for a in apps.values()]
        rows.append({
            "player_id": pid,
            "name": name,
            "full_name": meta.full_name or name,
            "unique_name": meta.unique_name or name,
            "cricinfo_id": meta.cricinfo_id,
            "country": meta.country,
            "playing_role": meta.playing_role,
            "batting_hand": normalize_batting_hand(meta.batting_style_raw),
            "bowling_style_raw": meta.bowling_style_raw,
            "bowling_category": cat,
            "bowling_type": btype,
            "first_season": min(seasons) if seasons else None,
            "last_season": max(seasons) if seasons else None,
            "matches_played": len(apps),
            "total_runs": int(bat["total_runs"].get(pid, 0)),
            "total_balls_faced": int(bat["total_balls_faced"].get(pid, 0)),
            "total_wickets": int(bowl["total_wickets"].get(pid, 0)),
            "total_balls_bowled": int(bowl["total_balls_bowled"].get(pid, 0)),
        })
    df = pd.DataFrame(rows, columns=PLAYER_COLUMNS)
    for c in ("first_season", "last_season"):
        df[c] = df[c].astype("Int64")
    return df


def attach_styles(deliveries: pd.DataFrame, players: pd.DataFrame) -> pd.DataFrame:
    p = players.set_index("player_id")
    deliveries["batter_hand"] = deliveries["batter_id"].map(p["batting_hand"]).fillna("Unknown")
    deliveries["bowling_type"] = deliveries["bowler_id"].map(p["bowling_type"]).fillna("Unknown")
    deliveries["bowling_category"] = deliveries["bowling_type"].map(bowling_category_for)
    return deliveries


def finalize_deliveries(df: pd.DataFrame) -> pd.DataFrame:
    df["date"] = pd.to_datetime(df["date"]).dt.date
    for c in ("target_runs", "runs_required_before"):
        df[c] = df[c].astype("Int64")
    df["batting_team_won"] = df["batting_team_won"].astype("boolean")
    return df[DELIVERY_COLUMNS]


def finalize_matches(matches: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(matches, columns=MATCH_COLUMNS)
    df["date"] = pd.to_datetime(df["date"]).dt.date
    for c in ("result_margin", "innings1_runs", "innings1_wickets", "innings2_runs", "innings2_wickets"):
        df[c] = df[c].astype("Int64")
    return df.sort_values(["date", "match_id"]).reset_index(drop=True)


# --------------------------------------------------------------------------- aggregates

def _batting_bowling_split(dim_expr: str, dim_name: str, count_cols: dict[str, str]) -> str:
    """SQL producing batting + bowling rows per (player, role, dimension).

    Batting innings count every innings the player was at the crease (striker,
    non-striker or dismissed), and dismissals include run-outs at the
    non-striker's end. Bowling runs exclude byes / leg byes / penalties, balls
    are legal deliveries, and wickets are bowler-credited only.
    """
    counts = ", ".join(f"{expr} AS {name}" for name, expr in count_cols.items())
    count_names = ", ".join(f"a.{n}" for n in count_cols)
    return f"""
    WITH std AS (
        SELECT *, {dim_expr} AS dim FROM _d WHERE NOT is_super_over AND innings IN (1, 2)
    ),
    bat_balls AS (
        SELECT batter_id AS player_id, dim, match_id, innings,
               runs_batter AS runs, CAST(is_batter_ball AS INT) AS balls,
               CAST(is_four AS INT) AS fours, CAST(is_six AS INT) AS sixes,
               CAST(is_batter_ball AND runs_batter = 0 AS INT) AS dots, 0 AS outs
        FROM std
        UNION ALL
        SELECT non_striker_id, dim, match_id, innings, 0, 0, 0, 0, 0, 0 FROM std
        UNION ALL
        SELECT player_out_id, dim, match_id, innings, 0, 0, 0, 0, 0, 1 FROM std
        WHERE player_out_id IS NOT NULL AND wicket_kind NOT IN ('retired hurt', 'retired not out')
    ),
    bat AS (
        SELECT player_id, 'batting' AS role, dim, {counts},
               sum(runs) AS runs, sum(balls) AS balls, sum(outs) AS dismissals_or_wickets,
               sum(fours) AS fours, sum(sixes) AS sixes, sum(dots) AS dots
        FROM bat_balls WHERE player_id IS NOT NULL GROUP BY player_id, dim
    ),
    bowl AS (
        SELECT bowler_id AS player_id, 'bowling' AS role, dim, {counts},
               sum(runs_conceded) AS runs, sum(CAST(is_legal_ball AS INT)) AS balls,
               sum(CAST(is_bowler_wicket AS INT)) AS dismissals_or_wickets,
               sum(CAST(is_four AS INT)) AS fours, sum(CAST(is_six AS INT)) AS sixes,
               sum(CAST(is_legal_ball AND runs_conceded = 0 AS INT)) AS dots
        FROM std WHERE bowler_id IS NOT NULL GROUP BY bowler_id, dim
    ),
    allrows AS (SELECT * FROM bat UNION ALL SELECT * FROM bowl)
    SELECT a.player_id, p.full_name, p.name, a.role, a.dim AS {dim_name}, {count_names},
           a.runs, a.balls, a.dismissals_or_wickets, a.fours, a.sixes, a.dots,
           round(a.runs::DOUBLE / nullif(a.dismissals_or_wickets, 0), 2) AS average,
           CASE WHEN a.role = 'batting' THEN round(100.0 * a.runs / nullif(a.balls, 0), 2)
                ELSE round(a.balls::DOUBLE / nullif(a.dismissals_or_wickets, 0), 2) END AS strike_rate,
           CASE WHEN a.role = 'bowling' THEN round(6.0 * a.runs / nullif(a.balls, 0), 2) END AS economy,
           round(100.0 * (a.fours + a.sixes) / nullif(a.balls, 0), 2) AS boundary_pct,
           round(100.0 * a.dots / nullif(a.balls, 0), 2) AS dot_pct
    FROM allrows a LEFT JOIN players p USING (player_id)
    ORDER BY a.player_id, a.role, a.dim
    """


def build_aggregates(con: duckdb.DuckDBPyConnection) -> None:
    matches = "count(DISTINCT match_id)"
    innings = "count(DISTINCT match_id || '-' || innings)"
    splits = {
        "player_stats_by_ground": ("venue_canonical", "venue_canonical", {"matches": matches, "innings": innings}),
        "player_stats_by_innings": ("innings", "innings_num", {"matches": matches}),
        "player_stats_by_phase": ("phase", "phase", {"innings": innings}),
    }
    for table, (expr, name, counts) in splits.items():
        con.execute(f"CREATE OR REPLACE TABLE {table} AS {_batting_bowling_split(expr, name, counts)}")

    con.execute("""
    CREATE OR REPLACE TABLE player_stats_by_bowling_type AS
    WITH s AS (
        SELECT batter_id AS player_id, bowling_category, bowling_type,
               count(DISTINCT match_id || '-' || innings) AS innings,
               sum(runs_batter) AS runs, sum(CAST(is_batter_ball AS INT)) AS balls,
               sum(CAST(is_bowler_wicket AND player_out_id = batter_id AS INT)) AS dismissals,
               sum(CAST(is_four AS INT)) AS fours, sum(CAST(is_six AS INT)) AS sixes,
               sum(CAST(is_batter_ball AND runs_batter = 0 AS INT)) AS dots
        FROM _d WHERE NOT is_super_over AND innings IN (1, 2) AND batter_id IS NOT NULL
        GROUP BY ALL
    )
    SELECT s.player_id, p.full_name, p.name, s.bowling_category, s.bowling_type, s.innings,
           s.runs, s.balls, s.dismissals, s.fours, s.sixes, s.dots,
           round(s.runs::DOUBLE / nullif(s.dismissals, 0), 2) AS average,
           round(100.0 * s.runs / nullif(s.balls, 0), 2) AS strike_rate,
           round(100.0 * (s.fours + s.sixes) / nullif(s.balls, 0), 2) AS boundary_pct,
           round(100.0 * s.dots / nullif(s.balls, 0), 2) AS dot_pct,
           round(s.balls::DOUBLE / nullif(s.dismissals, 0), 2) AS balls_per_dismissal
    FROM s LEFT JOIN players p USING (player_id)
    ORDER BY s.player_id, s.bowling_category, s.bowling_type
    """)

    con.execute("""
    CREATE OR REPLACE TABLE batter_vs_bowler AS
    WITH s AS (
        SELECT batter_id, bowler_id, any_value(bowling_type) AS bowling_type,
               any_value(bowling_category) AS bowling_category,
               count(DISTINCT match_id || '-' || innings) AS innings,
               sum(runs_batter) AS runs, sum(CAST(is_batter_ball AS INT)) AS balls,
               sum(CAST(is_bowler_wicket AND player_out_id = batter_id AS INT)) AS dismissals,
               sum(CAST(is_four AS INT)) AS fours, sum(CAST(is_six AS INT)) AS sixes,
               sum(CAST(is_batter_ball AND runs_batter = 0 AS INT)) AS dots
        FROM _d WHERE NOT is_super_over AND innings IN (1, 2)
             AND batter_id IS NOT NULL AND bowler_id IS NOT NULL
        GROUP BY batter_id, bowler_id
    )
    SELECT s.batter_id, bp.full_name AS batter_name, s.bowler_id, wp.full_name AS bowler_name,
           s.bowling_type, s.bowling_category, s.innings, s.runs, s.balls, s.dismissals,
           s.fours, s.sixes, s.dots,
           round(s.runs::DOUBLE / nullif(s.dismissals, 0), 2) AS average,
           round(100.0 * s.runs / nullif(s.balls, 0), 2) AS strike_rate,
           round(100.0 * s.dots / nullif(s.balls, 0), 2) AS dot_pct,
           round(100.0 * (s.fours + s.sixes) / nullif(s.balls, 0), 2) AS boundary_pct
    FROM s LEFT JOIN players bp ON bp.player_id = s.batter_id
           LEFT JOIN players wp ON wp.player_id = s.bowler_id
    ORDER BY s.batter_id, s.bowler_id
    """)


# --------------------------------------------------------------------------- export

def finalize_match_stages(matches: list[dict]) -> pd.DataFrame:
    rows = [
        {
            "match_id": m["match_id"],
            "stage": m.get("_stage") or "League",
            "is_playoff": bool(m.get("_stage")),
        }
        for m in matches
    ]
    return pd.DataFrame(rows, columns=["match_id", "stage", "is_playoff"]).sort_values("match_id").reset_index(drop=True)


def write_outputs(matches: pd.DataFrame, players: pd.DataFrame, deliveries_full: pd.DataFrame,
                  unified_dir: Path = UNIFIED_DIR, match_stages: pd.DataFrame | None = None,
                  match_lineups: pd.DataFrame | None = None) -> duckdb.DuckDBPyConnection:
    unified_dir.mkdir(parents=True, exist_ok=True)
    stats_dir = unified_dir / "player_stats"
    stats_dir.mkdir(parents=True, exist_ok=True)
    db_path = unified_dir / "ipl.duckdb"
    tmp_db = unified_dir / "ipl.duckdb.tmp"
    for p in (tmp_db, Path(str(tmp_db) + ".wal")):
        p.unlink(missing_ok=True)

    con = duckdb.connect(str(tmp_db))
    con.register("matches_df", matches)
    con.register("players_df", players)
    con.register("deliveries_df", deliveries_full)
    con.execute("CREATE TABLE matches AS SELECT * FROM matches_df")
    con.execute("CREATE TABLE players AS SELECT * FROM players_df")
    con.execute("CREATE TEMP TABLE _d AS SELECT * FROM deliveries_df")
    cols = ", ".join(DELIVERY_COLUMNS)
    con.execute(f"CREATE TABLE deliveries AS SELECT {cols} FROM _d ORDER BY match_id, innings, over_num, ball_in_over")
    if match_stages is not None:
        con.register("match_stages_df", match_stages)
        con.execute("CREATE TABLE match_stages AS SELECT * FROM match_stages_df")
        con.unregister("match_stages_df")
    if match_lineups is not None:
        con.register("match_lineups_df", match_lineups)
        con.execute("CREATE TABLE match_lineups AS SELECT * FROM match_lineups_df")
        con.unregister("match_lineups_df")
    build_aggregates(con)
    con.execute("DROP TABLE _d")
    for t in ("matches_df", "players_df", "deliveries_df"):
        con.unregister(t)

    def posix(p: Path) -> str:
        return p.as_posix().replace("'", "''")

    for t in ("matches", "players", "deliveries") + (("match_stages",) if match_stages is not None else ()):
        con.execute(f"COPY {t} TO '{posix(unified_dir / (t + '.parquet'))}' (FORMAT parquet, COMPRESSION zstd)")
    for table, stem in STAT_TABLES.items():
        con.execute(f"COPY {table} TO '{posix(stats_dir / (stem + '.parquet'))}' (FORMAT parquet, COMPRESSION zstd)")
        con.execute(f"COPY {table} TO '{posix(stats_dir / (stem + '.csv'))}' (HEADER, DELIMITER ',')")
    con.execute("CHECKPOINT")
    con.close()
    db_path.unlink(missing_ok=True)
    Path(str(db_path) + ".wal").unlink(missing_ok=True)
    tmp_db.replace(db_path)
    return duckdb.connect(str(db_path), read_only=True)


def compute_manifest(con: duckdb.DuckDBPyConnection) -> dict:
    q = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    std = "NOT is_super_over"
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "total_matches": q("SELECT count(*) FROM matches"),
        "total_deliveries": q("SELECT count(*) FROM deliveries"),
        "seasons": [r[0] for r in con.execute("SELECT DISTINCT season FROM matches ORDER BY 1").fetchall()],
        "total_players": q("SELECT count(*) FROM players"),
        "total_grounds": q("SELECT count(DISTINCT venue_canonical) FROM matches"),
        "bowling_style_delivery_coverage_pct": round(q(
            f"SELECT 100.0 * avg(CAST(bowling_type <> 'Unknown' AS INT)) FROM deliveries WHERE is_legal_ball AND {std}"), 2),
        "bowling_style_bowler_coverage_pct": round(q(
            "SELECT 100.0 * avg(CAST(bowling_type <> 'Unknown' AS INT)) FROM players WHERE total_balls_bowled > 0"), 2),
        "batting_hand_delivery_coverage_pct": round(q(
            f"SELECT 100.0 * avg(CAST(batter_hand <> 'Unknown' AS INT)) FROM deliveries WHERE {std}"), 2),
        "first_match_date": str(q("SELECT min(date) FROM matches")),
        "last_match_date": str(q("SELECT max(date) FROM matches")),
        "sources": SOURCES,
    }


def report_unmapped(con: duckdb.DuckDBPyConnection, limit: int = 25) -> None:
    rows = con.execute(f"""
        SELECT p.player_id, p.name, p.full_name, p.bowling_style_raw, count(*) AS legal_balls
        FROM deliveries d JOIN players p ON p.player_id = d.bowler_id
        WHERE d.is_legal_ball AND d.bowling_type = 'Unknown'
        GROUP BY ALL ORDER BY legal_balls DESC LIMIT {limit}""").fetchall()
    for r in rows:
        log.info("unmapped bowler: %s", r)
    rows = con.execute(f"""
        SELECT p.player_id, p.name, p.full_name, count(*) AS balls
        FROM deliveries d JOIN players p ON p.player_id = d.batter_id
        WHERE d.batter_hand = 'Unknown'
        GROUP BY ALL ORDER BY balls DESC LIMIT {limit}""").fetchall()
    for r in rows:
        log.info("unmapped batter: %s", r)


def run(force: bool = False, raw_dir: Path = RAW_DIR, unified_dir: Path = UNIFIED_DIR) -> dict:
    paths = download_sources(raw_dir, force=force)
    registry = PlayerRegistry(paths["people.csv"], paths["player_meta.csv"])
    lineups: list[dict] = []
    matches, deliveries, appearances, names = parse_archive(paths["ipl_json.zip"], match_lineups=lineups)
    deliveries_df = pd.DataFrame(deliveries)
    players = build_players(deliveries_df, appearances, names, registry)
    deliveries_df = finalize_deliveries(attach_styles(deliveries_df, players))
    matches_df = finalize_matches(matches)
    match_stages_df = finalize_match_stages(matches)
    con = write_outputs(matches_df, players, deliveries_df, unified_dir, match_stages=match_stages_df,
                        match_lineups=pd.DataFrame(lineups, columns=["match_id", "team", "player_id", "position"]))
    manifest = compute_manifest(con)
    report_unmapped(con)
    con.close()
    (unified_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    log.info("manifest: %s", json.dumps(manifest))
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--force", action="store_true", help="re-download raw sources even if cached")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run(force=args.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
