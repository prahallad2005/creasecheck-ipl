"""Leave-one-out IPL rates for player profile splits."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from models.common import BATTING_ORDER_CTES, ORDER_BRACKET_SQL

from .db import DB_PATH, read_cursor, rnd

if TYPE_CHECKING:
    from .queries import Filters

_PROJECTED_FIELDS = ("ground", "phase", "innings", "season_from", "season_to", "bowling_type", "bowling_category")
_DIMENSIONS = ("season", "phase", "order_bracket", "bowling_type", "bowling_category", "innings")
_CONTEXT = ["phase", "order_bracket", "season"]
_SPLIT = {
    "by_bowling_type": ("bowling_type", _CONTEXT),
    "by_bowling_category": ("bowling_category", _CONTEXT),
    "by_phase": ("phase", ["order_bracket", "season"]),
    "by_innings": ("innings", _CONTEXT),
    "by_season": ("season", []),
}


@dataclass(frozen=True)
class _PeerProjection:
    codes: np.ndarray
    values: np.ndarray
    totals: np.ndarray
    labels: list[tuple]
    players: dict[str, np.ndarray]
    seasons: np.ndarray
    phases: np.ndarray | None


@lru_cache(maxsize=8)
def _sufficient_statistics(filters: Filters) -> pd.DataFrame:
    bat_where, bat_params = filters.where("batting")
    bowl_where, bowl_params = filters.where("bowling")
    dimensions = ", ".join(_DIMENSIONS)
    with read_cursor(DB_PATH) as cursor:
        rows = cursor.sql(f"""
        WITH {BATTING_ORDER_CTES}, balls AS (
            SELECT match_id, innings, over_num, ball_in_over, season, phase, bowling_type, bowling_category,
                   venue_canonical, batter_id, bowler_id, batting_team, bowling_team, batter_hand,
                   batting_team_won, is_super_over, is_batter_ball, is_legal_ball, is_bowler_wicket,
                   player_out_id, runs_batter, runs_conceded, {ORDER_BRACKET_SQL} AS order_bracket
            FROM deliveries d JOIN batting_order o USING (match_id, innings)
            WHERE d.batter_id = o.player_id AND NOT is_super_over AND innings IN (1, 2)
        ), wide_wickets AS (
            SELECT match_id, innings, phase, over_num, ball_in_over, batter_id, bowler_id
            FROM deliveries
            WHERE NOT is_super_over AND innings IN (1, 2) AND NOT is_batter_ball
              AND is_bowler_wicket AND player_out_id = batter_id
        ), carried_candidates AS (
            SELECT w.match_id, w.innings,
                   arg_max((b.over_num, b.ball_in_over), ((b.phase = w.phase), b.over_num, b.ball_in_over)) AS ball
            FROM wide_wickets w JOIN deliveries b USING (match_id, innings, batter_id, bowler_id)
            WHERE NOT b.is_super_over AND b.is_batter_ball
            GROUP BY w.match_id, w.innings, w.over_num, w.ball_in_over
        ), carried AS (
            SELECT match_id, innings, ball[1] AS over_num, ball[2] AS ball_in_over, count(*) AS carried_outs
            FROM carried_candidates GROUP BY ALL
        ), totals AS (
            SELECT 'batting' AS role, batter_id AS player_id, {dimensions}, venue_canonical,
                   count(*) FILTER (WHERE is_batter_ball) AS balls,
                   sum(runs_batter) AS runs,
                   count(*) FILTER (WHERE is_batter_ball AND is_bowler_wicket AND player_out_id = batter_id)
                       + sum(coalesce(carried_outs, 0)) AS outs
            FROM balls LEFT JOIN carried USING (match_id, innings, over_num, ball_in_over)
            WHERE {bat_where}
            GROUP BY ALL
            UNION ALL
            SELECT 'bowling', bowler_id, {dimensions}, venue_canonical,
                   count(*) FILTER (WHERE is_legal_ball), sum(runs_conceded),
                   count(*) FILTER (WHERE is_bowler_wicket)
            FROM balls WHERE {bowl_where}
            GROUP BY ALL
        )
        SELECT * FROM totals
        """, params=bat_params + bowl_params).to_arrow_table()
    categories = ["role", "player_id", "phase", "order_bracket", "bowling_type", "bowling_category", "venue_canonical"]
    return rows.to_pandas(categories=categories)


def warm_peer_baselines() -> None:
    from .queries import Filters

    peer_projection(Filters(), "by_phase")
    peer_projection(Filters(), "by_bowling_type")


def peer_projection(filters: Filters, split: str) -> _PeerProjection:
    # Each projected cell contains one season. All splits except by_season
    # also include phase in the cell key, so these bounds can mask cells after
    # aggregation without changing any league comparison rates.
    fields = ("season_from", "season_to") if split == "by_season" else ("season_from", "season_to", "phase")
    return _projection(filters.without(*fields), split)


@lru_cache(maxsize=32)
def _projection(filters: Filters, split: str) -> _PeerProjection:
    """Cache league sums by comparison cell plus row locations by player."""
    frame = _sufficient_statistics(filters.without(*_PROJECTED_FIELDS))
    if filters.ground is not None:
        frame = frame[frame.venue_canonical == filters.ground]
    field, strata = _SPLIT[split]
    for key in ("phase", "innings", "bowling_type", "bowling_category"):
        if (value := getattr(filters, key)) is not None:
            frame = frame[frame[key] == value]
    keys = ["role", field, *strata]
    cells = frame.groupby(keys, observed=True, dropna=False, sort=False)
    codes = cells.ngroup().to_numpy(dtype=np.intp)
    values = frame[["balls", "runs", "outs"]].to_numpy(dtype=float).T
    totals = np.array([np.bincount(codes, weights=col, minlength=cells.ngroups) for col in values])
    keys_by_code = frame[keys].assign(code=codes).drop_duplicates("code").sort_values("code")
    labels = list(keys_by_code[["role", field]].itertuples(index=False, name=None))
    players = frame.groupby("player_id", sort=False).indices
    phases = keys_by_code.phase.to_numpy() if "phase" in keys else None
    return _PeerProjection(codes, values, totals, labels, players, keys_by_code.season.to_numpy(), phases)


def matched_player_splits(player_id: str, filters: Filters, split: str) -> dict:
    projection = peer_projection(filters, split)
    indexes = projection.players.get(player_id)
    if indexes is None:
        return {}
    cells, inverse = np.unique(projection.codes[indexes], return_inverse=True)
    own = np.array([np.bincount(inverse, weights=col[indexes]) for col in projection.values])
    rest = projection.totals[:, cells] - own
    groups: dict[tuple, list[int]] = {}
    supported = (own[0] > 0) & (rest[0] >= 2)
    seasons = projection.seasons[cells]
    if filters.season_from is not None:
        supported &= seasons >= filters.season_from
    if filters.season_to is not None:
        supported &= seasons <= filters.season_to
    if filters.phase is not None and projection.phases is not None:
        supported &= projection.phases[cells] == filters.phase
    for pos in np.flatnonzero(supported):
        groups.setdefault(projection.labels[cells[pos]], []).append(pos)

    result = {}
    for (role, label), positions in groups.items():
        n = own[0, positions]
        weights = n / n.sum()
        runs_per_ball, outs_per_ball = (rest[1:, positions] / rest[0, positions]) @ weights
        scale = 100 if role == "batting" else 6
        peer_rate = scale * runs_per_ball
        actual = scale * own[1, positions].sum() / n.sum()
        bpd = rnd(1 / outs_per_ball) if outs_per_ball > 0 else None
        rate_key = "sr" if role == "batting" else "econ"
        result[role, label] = {
            f"{'league' if split == 'by_season' else 'peer'}_{rate_key}": rnd(peer_rate),
            "peer_bpd" if role == "batting" else "peer_bpw": bpd,
            "peer_delta": rnd(actual - peer_rate),
            "peer_covered_balls": int(n.sum()),
        }
    return result


@lru_cache(maxsize=256)
def profile_peer_baselines(player_id: str, filters: Filters) -> dict:
    scopes = {
        "by_bowling_type": filters.without("bowling_type", "bowling_category"),
        "by_bowling_category": filters.without("bowling_type", "bowling_category"),
        "by_phase": filters.without("phase"),
        "by_innings": filters.without("innings"),
        "by_season": filters.without("season_from", "season_to"),
    }
    return {split: matched_player_splits(player_id, scope, split) for split, scope in scopes.items()}
