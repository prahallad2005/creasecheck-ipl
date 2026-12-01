"""Shared paths, data loading and cricket helpers for the models package.

The database is always opened read-only: the API, tests and training can then
read it at the same time without Windows file-lock errors.
"""

from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "unified" / "ipl.duckdb"
DEFAULT_MODEL_DIR = ROOT / "data" / "models"

TRAIN_LAST_SEASON = 2023
PHASES = ("Powerplay", "Middle", "Death")
PHASE_ID = {"Powerplay": 0, "Middle": 1, "Death": 2}
BOWLING_TYPES = (
    "Right-arm Pace",
    "Left-arm Pace",
    "Off-spin",
    "Leg-spin",
    "Left-arm Orthodox",
    "Left-arm Wrist-spin",
)
ERA_BUCKETS = ((2008, 2012), (2013, 2017), (2018, 2022), (2023, 2026))


def connect(db_path: str | Path | None = None) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(str(db_path or DEFAULT_DB), read_only=True)
    mem_limit = os.environ.get("CREASECHECK_DUCKDB_MEM")
    if mem_limit:
        con.execute(f"SET memory_limit='{mem_limit}'")
        con.execute("SET threads=2")
    return con


def era_bucket(season: int) -> str:
    for lo, hi in ERA_BUCKETS:
        if lo <= season <= hi:
            return f"{lo}-{hi}"
    return f"{ERA_BUCKETS[-1][0]}-{ERA_BUCKETS[-1][1]}" if season > 2026 else "2008-2012"


def era_bucket_series(season: pd.Series) -> pd.Series:
    bins = [0] + [hi for _, hi in ERA_BUCKETS[:-1]] + [10_000]
    labels = [f"{lo}-{hi}" for lo, hi in ERA_BUCKETS]
    return pd.cut(season, bins=bins, labels=labels).astype(str)


def phase_for_over(over_num: int) -> str:
    if over_num < 6:
        return "Powerplay"
    if over_num < 15:
        return "Middle"
    return "Death"


def overs_to_balls(over: float) -> int:
    """Cricket notation: 15.3 means 15 overs and 3 balls (93 legal balls)."""
    whole = int(math.floor(over + 1e-9))
    part = int(round((over - whole) * 10))
    part = min(max(part, 0), 5)
    return min(max(whole * 6 + part, 0), 120)


@lru_cache(maxsize=4)
def _load_deliveries_cached(db_path: str) -> pd.DataFrame:
    with connect(db_path) as con:
        df = con.execute(
            """
            SELECT * FROM deliveries
            WHERE innings IN (1, 2) AND NOT is_super_over
            ORDER BY date, match_id, innings, over_num, ball_in_over
            """
        ).df()
    for col in ("season", "innings", "over_num", "ball_in_over", "legal_ball_num",
                "runs_batter", "runs_extras", "runs_total", "runs_conceded", "team_runs_before",
                "team_wickets_before", "balls_remaining_before"):
        df[col] = df[col].astype("int64")
    df["balls_remaining_before"] = df["balls_remaining_before"].clip(0, 120)
    df["bowler_runs"] = df["runs_conceded"]      # byes run off a no-ball are not the bowler's
    df["batter_out"] = df["is_wicket"] & (df["player_out_id"] == df["batter_id"]) & ~df[
        "wicket_kind"
    ].isin(["retired hurt", "retired out"])
    df["bowler_dismissal_of_batter"] = df["is_bowler_wicket"] & (df["player_out_id"] == df["batter_id"])
    df["is_boundary"] = df["is_four"] | df["is_six"]
    df["era_bucket"] = era_bucket_series(df["season"])
    return df


def load_deliveries(db_path: str | Path | None = None) -> pd.DataFrame:
    """Standard innings 1/2 deliveries (no super overs), ordered ball by ball.

    Returns the cached frame itself; callers must copy before mutating.
    """
    return _load_deliveries_cached(str(Path(db_path or DEFAULT_DB).resolve()))


@lru_cache(maxsize=4)
def _load_table_cached(db_path: str, table: str) -> pd.DataFrame:
    with connect(db_path) as con:
        return con.execute(f"SELECT * FROM {table}").df()


def load_matches(db_path: str | Path | None = None) -> pd.DataFrame:
    return _load_table_cached(str(Path(db_path or DEFAULT_DB).resolve()), "matches")


def load_players(db_path: str | Path | None = None) -> pd.DataFrame:
    return _load_table_cached(str(Path(db_path or DEFAULT_DB).resolve()), "players")


def clean_match_ids(db_path: str | Path | None = None) -> set[str]:
    """Matches played as full 20-over contests with the plain target (innings1 + 1).

    Rain-shortened games and Duckworth-Lewis targets break the meaning of
    balls_remaining, so win-probability training skips them.

    A first innings of 119 balls followed by the plain target is still a full contest: the umpires
    miscounted one over as five balls (matches 335987 and 501202). A game cut short by rain loses whole
    overs, or has its target adjusted, so 119 with the plain target cannot be one.
    """
    d = load_deliveries(db_path)
    m = load_matches(db_path)
    inn = d.groupby(["match_id", "innings"]).agg(
        legal=("is_legal_ball", "sum"),
        wkts=("is_wicket", "sum"),
        target=("target_runs", "max"),
    ).reset_index()
    i1 = inn[inn.innings == 1].set_index("match_id")
    i2 = inn[inn.innings == 2].set_index("match_id")
    ok1 = (i1.legal >= 119) | (i1.wkts >= 10)
    runs1 = m.set_index("match_id")["innings1_runs"]
    ok2 = (i2.target == runs1.reindex(i2.index) + 1)
    good = set(ok1[ok1].index) & set(ok2[ok2].index)
    return good


def player_lookup(db_path: str | Path | None = None) -> dict[str, dict]:
    p = load_players(db_path)
    return {
        r.player_id: {
            "player_id": r.player_id,
            "full_name": r.full_name or r.name,
            "name": r.name,
            "batting_hand": r.batting_hand,
            "bowling_type": r.bowling_type,
            "bowling_category": r.bowling_category,
        }
        for r in p.itertuples(index=False)
    }


def rnd(x, nd: int = 3):
    if x is None:
        return None
    try:
        if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
            return None
        if pd.isna(x):
            return None
    except (TypeError, ValueError):
        pass
    return round(float(x), nd)
