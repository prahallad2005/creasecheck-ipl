"""Side-by-side player comparison with percentile "DNA" and archetype tags.

Summaries and splits respect the request's filters. DNA peer pools use the
selected seasons and phase. Qualification uses the length of the window, with
a smaller minimum for axes based on splits.

Percentile = share of the pool the player beats, ties counted as half, so it
always lies in [0, 100]. For "lower is better" metrics (economy, balls per
wicket) the comparison is flipped, so 100 always means best.
"""

from __future__ import annotations

import bisect
from collections import OrderedDict
from concurrent.futures import Future
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from threading import Lock
from typing import Any

from fastapi import HTTPException
import numpy as np
import pandas as pd
import pyarrow as pa

from models.impact_model import _rating
from models.mvp import FORMULA, min_mvp_matches
from models.player_names import display_name

from . import queries as q
from .db import DB_PATH, clean, dumps, placeholders, query, read_cursor, rnd
from .model_registry import ModelUnavailable, registry
from .peer_baselines import matched_player_splits, peer_projection, warm_peer_baselines

QUALIFY_BALLS = 250
SPLIT_MIN_BALLS = 60
ARCHETYPE_BAR = 75.0
MIN_IDS, MAX_IDS = 2, 4

_ResponseKey = tuple[tuple[str, ...], str, q.Filters]
_responses: OrderedDict[_ResponseKey, bytes] = OrderedDict()
_in_flight: dict[_ResponseKey, Future[bytes]] = {}
_response_lock = Lock()
_RESPONSE_CACHE_SIZE = 128

BAT_AXES = [
    ("scoring_pace", "Scoring pace", "Runs per 100 balls faced"),
    ("consistency", "Consistency", "Batting average (runs per dismissal)"),
    ("boundary_power", "Boundary power", "Fours and sixes per ball faced"),
    ("spin_mastery", "Spin mastery", "Strike rate against spin"),
    ("pace_mastery", "Pace mastery", "Strike rate against pace"),
    ("clutch_impact", "Clutch impact", "High-leverage win probability added per match"),
]
BOWL_AXES = [
    ("economy", "Economy", "Runs conceded per over (lower is better)"),
    ("strike_threat", "Strike threat", "Wickets per ball"),
    ("dot_pressure", "Dot pressure", "Share of legal balls with no runs off the bat"),
    ("death_control", "Death control", "Economy in overs 16-20 (lower is better)"),
    ("powerplay_impact", "Powerplay impact", "Average of powerplay economy and wicket-rate percentiles"),
    ("clutch_impact", "Clutch impact", "High-leverage win probability added per match"),
]
OVERALL_AXES = [
    ("mvp_per_match", "MVP per match", "MVP points per distinct match with a contribution"),
    ("total_mvp", "Total MVP", "Total CreaseCheck MVP points"),
    ("batting_value", "Batting value", "MVP points from batting RAA and WPA"),
    ("bowling_value", "Bowling value", "MVP points from bowling RAA and WPA"),
    ("clutch_impact", "Clutch impact", "High-leverage win probability added per match"),
    ("peak_impact", "Win impact", "Total win probability added per match"),
]
AXES = {"batting": BAT_AXES, "bowling": BOWL_AXES, "overall": OVERALL_AXES}


def _thresholds(season_from: int | None, season_to: int | None) -> tuple[int, int]:
    n_seasons = (season_to if season_to is not None else 2026) - (season_from if season_from is not None else 2008) + 1
    if n_seasons == 1:
        return 60, 20
    if 2 <= n_seasons <= 3:
        return 120, 35
    return QUALIFY_BALLS, SPLIT_MIN_BALLS

# (tag, metric key, minimum percentile); a metric key is a DNA axis or an aux_* split percentile.
BAT_ARCHETYPES = [
    ("Spin Destroyer", "spin_mastery", 80),
    ("Pace Neutralizer", "pace_mastery", 80),
    ("Death-Overs Finisher", "aux_death_sr", 80),
    ("Fast Powerplay Scorer", "aux_powerplay_sr", 80),
    ("High-Leverage Closer", "clutch_impact", 85),
    ("Consistent Accumulator", "consistency", 80),
    ("Boundary Merchant", "boundary_power", 85),
]
BOWL_ARCHETYPES = [
    ("Death-Overs Lock", "death_control", 80),
    ("Powerplay Strike Bowler", "aux_powerplay_wkt", 80),
    ("Middle-Overs Strangler", "aux_middle_econ", 80),
    ("Wicket-Taking Threat", "strike_threat", 80),
    ("Pressure Builder", "dot_pressure", 85),
    ("High-Leverage Closer", "clutch_impact", 85),
    ("Economy Anchor", "economy", 85),
]


class CompareError(ValueError):
    """Bad comparison request (HTTP 400)."""


def parse_ids(raw: str) -> list[str]:
    ids = [p.strip() for p in raw.split(",") if p.strip()]
    if len(ids) < MIN_IDS or len(ids) > MAX_IDS:
        raise CompareError(f"ids must list {MIN_IDS} to {MAX_IDS} comma-separated player ids (got {len(ids)})")
    if len(set(ids)) != len(ids):
        raise CompareError("ids must not repeat a player")
    return ids


def radar_axes(role: str) -> list[dict[str, str]]:
    return [{"key": k, "label": label, "description": desc} for k, label, desc in AXES[role]]


# --------------------------------------------------------------------------- peer pools


class _Pool:
    """Sorted values of one metric across qualified peers, oriented so higher is better."""

    def __init__(self, values: list[float]) -> None:
        self.values = sorted(values)

    def percentile(self, x: float | None) -> float | None:
        if x is None or not self.values:
            return None
        lo = bisect.bisect_left(self.values, x)
        hi = bisect.bisect_right(self.values, x)
        return rnd(100.0 * (lo + 0.5 * (hi - lo)) / len(self.values), 1)


def _ratio(num: Any, den: Any, scale: float = 1.0) -> float | None:
    return scale * num / den if num is not None and den else None


def _neg(x: float | None) -> float | None:
    return -x if x is not None else None


def _dna_totals(sql):
    with read_cursor(DB_PATH) as cursor:
        frame = cursor.sql(sql).to_arrow_table().to_pandas()
    columns = frame.columns.difference(["player_id", "season", "phase"])
    # Delivery counts fit exactly in float64, including DuckDB's HUGEINT sums.
    return frame.astype(dict.fromkeys(columns, "float64"))


@lru_cache(maxsize=1)
def _batting_dna_totals():
    return _dna_totals(f"""
        WITH f AS (SELECT * FROM deliveries WHERE {q.STD}),
        b AS (
            SELECT batter_id AS player_id, season, phase, 1 AS observed,
                   sum(runs_batter) AS runs, sum(CAST(is_batter_ball AS INT)) AS balls,
                   sum(CAST(is_four OR is_six AS INT)) AS boundaries,
                   sum(runs_batter) FILTER (WHERE bowling_category = 'Spin') AS spin_runs,
                   sum(CAST(is_batter_ball AS INT)) FILTER (WHERE bowling_category = 'Spin') AS spin_balls,
                   sum(runs_batter) FILTER (WHERE bowling_category = 'Pace') AS pace_runs,
                   sum(CAST(is_batter_ball AS INT)) FILTER (WHERE bowling_category = 'Pace') AS pace_balls,
                   sum(runs_batter) FILTER (WHERE phase = 'Death') AS death_runs,
                   sum(CAST(is_batter_ball AS INT)) FILTER (WHERE phase = 'Death') AS death_balls,
                   sum(runs_batter) FILTER (WHERE phase = 'Powerplay') AS pp_runs,
                   sum(CAST(is_batter_ball AS INT)) FILTER (WHERE phase = 'Powerplay') AS pp_balls
            FROM f GROUP BY batter_id, season, phase
        ),
        o AS (SELECT player_out_id AS player_id, season, phase, count(*) AS outs
              FROM f WHERE {q.OUT_ANY} GROUP BY player_out_id, season, phase)
        SELECT * FROM b FULL JOIN o USING (player_id, season, phase)
        """)


def _dna_scope(frame, lo, hi, phase):
    mask = frame.season.between(lo if lo is not None else 0, hi if hi is not None else 10_000)
    if phase:
        mask &= frame.phase.eq(phase)
    return frame[mask].drop(columns=["season", "phase"]).groupby("player_id").sum()


@lru_cache(maxsize=64)
def _batting_metrics(season_from=None, season_to=None, phase=None) -> dict[str, dict[str, Any]]:
    _, split_min = _thresholds(season_from, season_to)
    totals = _dna_scope(_batting_dna_totals(), season_from, season_to, phase)
    rows = totals[totals.observed > 0].reset_index().to_dict("records")
    out = {}
    for r in rows:
        def split_sr(runs: str, balls: str) -> float | None:
            return _ratio(r[runs], r[balls], 100) if (r[balls] or 0) >= split_min else None

        out[r["player_id"]] = {
            "balls": r["balls"] or 0,
            "scoring_pace": _ratio(r["runs"], r["balls"], 100),
            # No dismissals yet: average is undefined, so the player sits out this axis.
            "consistency": _ratio(r["runs"], r["outs"]),
            "boundary_power": _ratio(r["boundaries"], r["balls"], 100),
            "spin_mastery": split_sr("spin_runs", "spin_balls"),
            "pace_mastery": split_sr("pace_runs", "pace_balls"),
            "aux_death_sr": split_sr("death_runs", "death_balls"),
            "aux_powerplay_sr": split_sr("pp_runs", "pp_balls"),
        }
    return out


@lru_cache(maxsize=1)
def _bowling_dna_totals():
    return _dna_totals(f"""
        SELECT bowler_id AS player_id, season, phase,
               sum(CAST(is_legal_ball AS INT)) AS balls, sum({q.RUNS_CONCEDED}) AS runs,
               sum(CAST(is_bowler_wicket AS INT)) AS wickets,
               sum(CAST(is_legal_ball AND runs_batter = 0 AS INT)) AS dots,
               sum({q.RUNS_CONCEDED}) FILTER (WHERE phase = 'Death') AS death_runs,
               sum(CAST(is_legal_ball AS INT)) FILTER (WHERE phase = 'Death') AS death_balls,
               sum({q.RUNS_CONCEDED}) FILTER (WHERE phase = 'Powerplay') AS pp_runs,
               sum(CAST(is_legal_ball AS INT)) FILTER (WHERE phase = 'Powerplay') AS pp_balls,
               sum(CAST(is_bowler_wicket AS INT)) FILTER (WHERE phase = 'Powerplay') AS pp_wickets,
               sum({q.RUNS_CONCEDED}) FILTER (WHERE phase = 'Middle') AS mid_runs,
               sum(CAST(is_legal_ball AS INT)) FILTER (WHERE phase = 'Middle') AS mid_balls
        FROM deliveries WHERE {q.STD} GROUP BY bowler_id, season, phase
        """)


@lru_cache(maxsize=64)
def _bowling_metrics(season_from=None, season_to=None, phase=None) -> dict[str, dict[str, Any]]:
    _, split_min = _thresholds(season_from, season_to)
    totals = _dna_scope(_bowling_dna_totals(), season_from, season_to, phase)
    rows = totals.reset_index().to_dict("records")
    out = {}
    for r in rows:
        def enough(balls: str) -> bool:
            return (r[balls] or 0) >= split_min

        out[r["player_id"]] = {
            "balls": r["balls"] or 0,
            "economy": _neg(_ratio(r["runs"], r["balls"], 6)),
            "strike_threat": _ratio(r["wickets"], r["balls"]),
            "dot_pressure": _ratio(r["dots"], r["balls"], 100),
            "death_control": _neg(_ratio(r["death_runs"], r["death_balls"], 6)) if enough("death_balls") else None,
            "aux_powerplay_econ": _neg(_ratio(r["pp_runs"], r["pp_balls"], 6)) if enough("pp_balls") else None,
            "aux_powerplay_wkt": _ratio(r["pp_wickets"], r["pp_balls"]) if enough("pp_balls") else None,
            "aux_middle_econ": _neg(_ratio(r["mid_runs"], r["mid_balls"], 6)) if enough("mid_balls") else None,
        }
    return out




@lru_cache(maxsize=8)
def _impact_inputs(model, role, phase):
    suffix = "_phase" if phase else ""
    source = model.t[f"impact_{role}_season{suffix}"]
    if phase:
        source = source[source.phase.eq(phase)]
    columns = ["balls", "matches", "wpa_matches", "total_wpa", "clutch_wpa", "xr", f"{role}_raa"]
    columns += ["runs", "dismissals"] if role == "batting" else ["runs_conceded", "extras"]
    players, codes = np.unique(source.player_id.to_numpy(), return_inverse=True)
    return players, codes, source.season.to_numpy(), columns, source[columns].to_numpy(dtype=float).T


@lru_cache(maxsize=64)
def _role_impact(model, role, lo, hi, phase):
    if phase and not model.mvp.available:
        return {}
    qualify, _ = _thresholds(lo, hi)
    if lo is None and hi is None and phase is None:
        all_players = model._filtered(role, 1, lo, hi, phase).set_index("player_id")
    else:
        players, codes, years, columns, values = _impact_inputs(model, role, phase)
        mask = (years >= (0 if lo is None else lo)) & (years <= (10_000 if hi is None else hi))
        counts = {name: np.bincount(codes[mask], weights=series[mask], minlength=len(players))
                  for name, series in zip(columns, values)}
        count_table = pd.DataFrame(counts, index=players)
        all_players = count_table[count_table.balls >= 1].copy()
        (model._derive_batting if role == "batting" else model._derive_bowling)(all_players)
    qualified = all_players[all_players.balls >= qualify]
    columns = model._bat_rating_cols() if role == "batting" else model._bowl_rating_cols()
    all_players["impact_rating"] = pd.Series(_rating(qualified, columns), index=qualified.index)
    delta = "true_sr_delta" if role == "batting" else "true_econ_delta"
    columns = [delta, f"{role}_raa", "matches", "balls", "total_wpa", "clutch_wpa", "impact_rating"]
    return all_players[columns].to_dict("index")


@lru_cache(maxsize=64)
def _role_dna(role, lo, hi, phase):
    get_metrics = _batting_metrics if role == "batting" else _bowling_metrics
    metrics = get_metrics(lo, hi, phase)
    qualify, _ = _thresholds(lo, hi)
    keys = {key for row in metrics.values() for key in row if key != "balls"}
    qualified = [m for m in metrics.values() if m["balls"] >= qualify]
    pools = {k: _Pool([m[k] for m in qualified if m[k] is not None]) for k in keys}
    return metrics, pools


def dna(role: str, player_id: str, metrics: dict, pools: dict, qualify: int) -> dict[str, Any]:
    values = metrics.get(player_id, {})
    scores = {key: pools[key].percentile(values.get(key)) if key in pools else None for key, _, _ in AXES[role]}
    aux = {key: pool.percentile(values.get(key)) for key, pool in pools.items() if key.startswith("aux_")}
    raw = dict(values)
    if role == "bowling":
        parts = [aux.get("aux_powerplay_econ"), aux.get("aux_powerplay_wkt")]
        scores["powerplay_impact"] = rnd(sum(parts) / 2, 1) if None not in parts else None
        raw["economy"] = _neg(raw.get("economy"))
        raw["death_control"] = _neg(raw.get("death_control"))
        raw["powerplay_impact"] = _neg(raw.get("aux_powerplay_econ"))
    balls = values.get("balls", 0)
    return {"scores": scores, "aux": aux, "balls": balls, "qualified": balls >= qualify,
            "values": {k: rnd(raw.get(k), 6) for k in scores}, "qualify": qualify}


def _overall_values(row):
    return {
        "mvp_per_match": row["mvp_per_match"], "total_mvp": row["mvp_points"],
        "batting_value": row["bat_pts"], "bowling_value": row["bowl_pts"],
        "clutch_impact": _ratio(row["clutch_wpa"], row["matches"]),
        "peak_impact": _ratio(row["total_wpa"], row["matches"]),
    }


BASIS_LABELS = {
    **{k: desc[0].lower() + desc[1:] for k, _, desc in BAT_AXES + BOWL_AXES if k != "powerplay_impact"},
    "aux_death_sr": "strike rate in overs 16-20",
    "aux_powerplay_sr": "strike rate in overs 1-6",
    "aux_powerplay_wkt": "wickets per ball in overs 1-6",
    "aux_middle_econ": "economy in overs 7-15 (lower is better)",
}


def _ordinal(pct: float) -> str:
    # Below 100 never rounds up to "100th": that would claim the player beat the whole pool.
    n = min(int(round(pct)), 99) if pct < 100 else 100
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def archetypes(role: str, d: dict[str, Any]) -> list[dict[str, Any]]:
    if d["balls"] == 0:
        return [{"tag": f"No {role} record", "basis": None, "percentile": None,
                 "reason": f"No balls {'faced' if role == 'batting' else 'bowled'} in the IPL"}]
    values = {**d["scores"], **d["aux"]}
    rules = BAT_ARCHETYPES if role == "batting" else BOWL_ARCHETYPES
    earned = [
        {"tag": tag, "basis": key, "percentile": values[key],
         "reason": f"{_ordinal(values[key])} percentile for {BASIS_LABELS.get(key, key)} among IPL peers"}
        for tag, key, bar in rules
        if values.get(key) is not None and values[key] >= max(bar, ARCHETYPE_BAR)
    ]
    earned.sort(key=lambda a: -a["percentile"])
    seen: set[str] = set()
    unique = [a for a in earned if not (a["tag"] in seen or seen.add(a["tag"]))]
    if unique:
        return unique[:3]
    reason = (f"No trait reaches the {ARCHETYPE_BAR:.0f}th percentile among IPL {role} peers"
              if d["qualified"] else f"Fewer than {d['qualify']} balls in the selected scope")
    return [{"tag": "Squad Contributor" if d["qualified"] else "Limited Sample", "basis": None,
             "percentile": None, "reason": reason}]


# --------------------------------------------------------------------------- profiles


def _impact_rows(ids: list[str], role_data: dict) -> dict:
    result = {pid: {"batting": None, "bowling": None} for pid in ids}
    for kind, delta in (("batting", "true_sr_delta"), ("bowling", "true_econ_delta")):
        fields = {delta: delta, "raa": kind + "_raa"}
        fields.update({key: key for key in ("total_wpa", "clutch_wpa", "impact_rating")})
        for pid in ids:
            if row := role_data[kind].get(pid):
                result[pid][kind] = {key: rnd(row[col], 4) for key, col in fields.items()}
    return result


def _add_peers(rows, pid, filters, split, key):
    matched = matched_player_splits(pid, filters, split)
    for row in rows:
        row.update(matched.get((row["role"], row[key]), {}))
    return rows


@lru_cache(maxsize=1)
def _delivery_index():
    """Pack the Compare columns once and locate each player's delivery rows."""
    with read_cursor(DB_PATH) as cursor:
        rows = cursor.sql(f"""
            SELECT match_id, season, phase, innings, venue_canonical, over_num, is_super_over,
                   batter_id, bowler_id, player_out_id, wicket_kind, batting_team, bowling_team,
                   batter_hand, bowling_type, bowling_category, batting_team_won, is_bowler_wicket,
                   is_batter_ball, is_legal_ball, is_four, is_six, runs_batter, runs_conceded,
                   {q.OUT_ANY} AS dismissal, coalesce(is_bowler_wicket AND player_out_id = batter_id, false) AS bowler_credit,
                   is_batter_ball AND runs_batter = 0 AS bat_dots, is_legal_ball AND runs_batter = 0 AS bowl_dots
            FROM deliveries WHERE {q.STD}
        """).to_arrow_table()
    compact = {name: values.combine_chunks() for name, values in zip(rows.column_names, rows.columns)}
    for name, values in compact.items():
        if pa.types.is_string(values.type) or pa.types.is_large_string(values.type):
            compact[name] = values.dictionary_encode()
    by_player = {}
    for field in ("batter_id", "bowler_id", "player_out_id"):
        values = compact[field]
        codes = values.indices.fill_null(-1).to_numpy()
        order = np.argsort(codes, kind="stable")
        ends = np.searchsorted(codes, np.arange(len(values.dictionary) + 1), sorter=order)
        for pid, start, stop in zip(values.dictionary.to_pylist(), ends, ends[1:]):
            by_player.setdefault(pid, []).append(order[start:stop])
    return pa.table(compact), {pid: np.unique(np.concatenate(indexes)) for pid, indexes in by_player.items()}


_SPLIT_FIELDS = ("ground", "innings", "phase", "bowling_type", "bowling_category", "season_from", "season_to")
_BAT_COUNTS = {"runs": "runs_batter", "balls": "is_batter_ball", "fours": "is_four", "sixes": "is_six", "dots": "bat_dots"}
_BOWL_COUNTS = {"runs_conceded": "runs_conceded", "balls": "is_legal_ball", "wickets": "is_bowler_wicket",
                "fours": "is_four", "sixes": "is_six", "dots": "bowl_dots"}


def _scoped_delivery_rows(ids):
    archive, by_player = _delivery_index()
    indexes = [by_player[pid] for pid in ids if pid in by_player]
    positions = np.unique(np.concatenate(indexes)) if indexes else np.empty(0, dtype=np.intp)
    return archive.take(positions)


def _slice_rows(rows, filters):
    mask = np.ones(len(rows), dtype=bool)
    for field, column in (("ground", "venue_canonical"), ("innings", "innings"), ("phase", "phase"),
                          ("bowling_type", "bowling_type"), ("bowling_category", "bowling_category")):
        if (value := getattr(filters, field)) is not None:
            mask &= rows[column].eq(value).fillna(False).to_numpy()
    if filters.season_from is not None:
        mask &= rows.season.ge(filters.season_from)
    if filters.season_to is not None:
        mask &= rows.season.le(filters.season_to)
    return rows[mask]


def _compare_rate(numerator, denominator):
    # Round the binary quotient as DuckDB does, including exact half-way values.
    if not denominator:
        return None
    value = Decimal.from_float(numerator / denominator)
    return float(value.quantize(Decimal("0.01"), ROUND_HALF_UP))


def _profile_counts(rows, ids, role, dims, credited):
    batting = role == "batting"
    side, fields = ("batter_id", _BAT_COUNTS) if batting else ("bowler_id", _BOWL_COUNTS)
    result = {pid: [] for pid in ids}
    if rows.empty:
        return result
    # Encode the requested dimensions and player slot into one small group index.
    split = np.zeros(len(rows), dtype=np.intp)
    width = 1
    dimensions = {}
    for dim in reversed(dims):
        codes, labels = pd.factorize(rows[dim], use_na_sentinel=False)
        split += codes * width
        dimensions[dim] = (labels, width)
        width *= len(labels)
    slots = pd.Index(ids)
    players = slots.get_indexer(rows[side])
    included = players >= 0
    group = players[included] * width + split[included]
    size = len(ids) * width
    match = rows.match_id.cat.codes.to_numpy(dtype=np.intp)[included]
    stride = len(rows.match_id.cat.categories)
    appearances = np.unique(group[match >= 0] * stride + match[match >= 0])
    counts = {key: np.bincount(group, weights=rows[col].to_numpy()[included], minlength=size)
              for key, col in fields.items()}
    counts["innings"] = np.bincount(appearances // stride, minlength=size)
    if batting:
        if credited:
            outs = np.bincount(group, weights=rows.bowler_credit.to_numpy()[included], minlength=size)
        else:
            dismissed = slots.get_indexer(rows.player_out_id)
            dismissed_here = rows.dismissal.to_numpy() & (dismissed >= 0)
            dismissed_groups = dismissed[dismissed_here] * width + split[dismissed_here]
            outs = np.bincount(dismissed_groups, minlength=size)
        counts["dismissals"] = outs
    present = np.flatnonzero(np.bincount(group, minlength=size))
    for code in present[np.argsort(-counts["balls"][present], kind="stable")]:
        pid = ids[code // width]
        within = code % width
        row = {dim: labels[within // shift % len(labels)] for dim, (labels, shift) in dimensions.items()}
        row.update({key: int(totals[code]) for key, totals in counts.items()})
        balls, fours, sixes, dots = (row[key] for key in ("balls", "fours", "sixes", "dots"))
        if batting:
            runs, outs = row["runs"], row["dismissals"]
            row.update(average=_compare_rate(runs, outs), strike_rate=_compare_rate(100 * runs, balls),
                       boundary_pct=_compare_rate(100 * (fours + sixes), balls),
                       dot_pct=_compare_rate(100 * dots, balls), balls_per_dismissal=_compare_rate(balls, outs))
        else:
            runs, wickets = row["runs_conceded"], row["wickets"]
            row.update(overs=balls // 6 + (balls % 6) / 10, average=_compare_rate(runs, wickets),
                       economy=_compare_rate(6 * runs, balls), strike_rate=_compare_rate(balls, wickets),
                       dot_pct=_compare_rate(100 * dots, balls), boundary_pct=_compare_rate(100 * (fours + sixes), balls))
        result[pid].append(clean(row))
    return result


def _scoped_rows(ids, jobs):
    if any(set(filters.as_dict()).difference(_SPLIT_FIELDS) for _, filters, *_ in jobs.values()):
        return _scoped_rows_sql(ids, jobs)
    columns = ["match_id", "season", "phase", "innings", "venue_canonical", "batter_id", "bowler_id", "player_out_id",
               "bowling_type", "bowling_category", "dismissal", "bowler_credit",
               *dict.fromkeys([*_BAT_COUNTS.values(), *_BOWL_COUNTS.values()])]
    frame = _scoped_delivery_rows(ids).select(columns).to_pandas(use_threads=False, split_blocks=True)
    result = {}
    filtered = {}
    for key, (role, filters, *dims) in jobs.items():
        if filters not in filtered:
            filtered[filters] = _slice_rows(frame, filters)
        rows = filtered[filters]
        credited = filters.vs_bowling or "bowling_type" in dims
        groups = result[key] = _profile_counts(rows, ids, role, dims, credited)
        if dims == ["season"]:
            totals = _profile_counts(rows, ids, role, [], credited)
            for pid in ids:
                groups[pid] += [{"season": None, **row} for row in totals[pid]]
    return result


def _scoped_rows_sql(ids, jobs):
    # Each aggregate sees the same bounded set of deliveries, with its own
    # phase and style filters and the established dismissal rules.
    deliveries = _scoped_delivery_rows(ids)
    slots = placeholders(ids)
    params = []
    selects = []
    for key, (role, selected, *dims) in jobs.items():
        spec = q.AggSpec(filters=selected, dims=[q.Dim(dim, dim) for dim in dims], include_total=dims == ["season"])
        aggregate = q.batting_sql if role == "batting" else q.bowling_sql
        sql, values = aggregate(spec, source="scoped")
        selects.append(f"(SELECT list(t ORDER BY balls DESC) FROM ({sql}) t WHERE player_id IN ({slots})) AS {key}")
        params.extend([*values, *ids])
    with read_cursor(DB_PATH) as cursor:
        cursor.register("compared_deliveries", deliveries)
        batches = cursor.execute(f"""
            WITH scoped AS MATERIALIZED (SELECT * FROM compared_deliveries)
            SELECT {', '.join(selects)}
        """, params).fetchone()
    result = {}
    for key, rows in zip(jobs, batches):
        groups = result[key] = {pid: [] for pid in ids}
        for row in rows or ():
            row = clean(row)
            if "overs" in row:
                row["overs"] = rnd(row["overs"], 1)
            groups[row.pop("player_id")].append(row)
    return result


def _split_rows(rows: list[dict[str, Any]], role: str) -> list[dict[str, Any]]:
    for row in rows:
        row.update(role=role, matches=row["innings"])
        if role == "batting":
            row["dismissals_or_wickets"] = row["dismissals"]
        else:
            row.update(runs=row["runs_conceded"], dismissals_or_wickets=row["wickets"])
    return rows


def _season_rows(bat: list[dict], bowl: list[dict]) -> list[dict[str, Any]]:
    b = {r["season"]: r for r in bat if r["season"] is not None}
    w = {r["season"]: r for r in bowl if r["season"] is not None}
    return [
        {"season": season, "runs": b.get(season, {}).get("runs", 0),
         "strike_rate": b.get(season, {}).get("strike_rate"),
         "wickets": w.get(season, {}).get("wickets", 0), "economy": w.get(season, {}).get("economy")}
        for season in sorted(b.keys() | w.keys())
    ]


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next(({key: value for key, value in row.items() if key != "season"}
                 for row in rows if row["season"] is None), None)


@lru_cache(maxsize=64)
def _mvp_summary(index, start, end, phase):
    window = index.window(start, end, phase).set_index("player_id").round(8)
    ranked = index.ranked(start, end, phase, min_mvp_matches(start, end))
    ranks = ranked.set_index("player_id")[["rank", "is_season_mvp"]].to_dict("index")
    return window, ranks


def warm_compare() -> None:
    _delivery_index()
    warm_peer_baselines()
    model = registry.get("impact")
    if model.mvp.available:
        _ = model.mvp.career_phases
    for phase in (None, *q.PHASES):
        for role in ("batting", "bowling"):
            _role_dna(role, None, None, phase)
            _role_impact(model, role, None, None, phase)
            if model.mvp.available:
                _impact_inputs(model, role, phase)
        if model.mvp.available:
            _mvp_summary(model.mvp, *model.mvp.seasons, phase)
            model.mvp._seasons_breakdown(phase)


def compare_response(ids: tuple[str, ...], role: str, filters: q.Filters) -> bytes:
    """Share one response build for concurrent requests with the same scope."""
    key = (ids, role, filters)
    with _response_lock:
        if key in _responses:
            _responses.move_to_end(key)
            return _responses[key]
        pending = _in_flight.get(key)
        if pending is None:
            pending = _in_flight[key] = Future()
            build = True
        else:
            build = False
    if not build:
        return pending.result()

    try:
        rows = query("SELECT * FROM players WHERE player_id IN (SELECT unnest(?))", [list(ids)])
        by_id = {row["player_id"]: row for row in rows}
        players = []
        for pid in ids:
            if (row := by_id.get(pid)) is None:
                raise HTTPException(404, detail=f"Unknown player id '{pid}'")
            row["display_name"] = display_name(pid, row["full_name"], row["name"])
            players.append(row)
        content = dumps(compare(players, role, filters))
    except BaseException as exc:
        with _response_lock:
            del _in_flight[key]
        pending.set_exception(exc)
        raise

    with _response_lock:
        _responses[key] = content
        if len(_responses) > _RESPONSE_CACHE_SIZE:
            _responses.popitem(last=False)
        del _in_flight[key]
    pending.set_result(content)
    return content


def compare(players: list[dict[str, Any]], role: str, f: q.Filters) -> dict[str, Any]:
    """Compare profiles in request order, sharing each aggregation across the requested IDs."""
    if role not in AXES:
        raise CompareError("role must be 'batting', 'bowling' or 'overall'")
    ids = [player["player_id"] for player in players]
    lo, hi, phase = f.season_from, f.season_to, f.phase
    qualify, split_min = _thresholds(lo, hi)
    jobs = {
        "bat_by_season": ("batting", f, "season"),
        "bowl_by_season": ("bowling", f, "season"),
    }
    phase_scope = f.without("phase")
    style_scope = f.without("bowling_type", "bowling_category")
    if role != "overall":
        jobs["by_phase"] = (role, phase_scope, "phase")
    if role == "batting":
        jobs["by_bowling_type"] = ("batting", style_scope, "bowling_category", "bowling_type")
    scoped = q._POOL.submit(_scoped_rows, ids, jobs)
    projections = [q._POOL.submit(peer_projection, filters, split) for split, filters in
                   (("by_phase", phase_scope), ("by_bowling_type", style_scope)) if split in jobs]
    role_dna = q._POOL.submit(_role_dna, role, lo, hi, phase) if role != "overall" else None

    index = None
    impact = dict.fromkeys(ids)
    role_data = {}
    start, end = lo if lo is not None else 2008, hi if hi is not None else 2026
    try:
        model = registry.get("impact")
        start, end = model.mvp.bounds(lo, hi)
        role_data = {kind: _role_impact(model, kind, lo, hi, phase) for kind in ("batting", "bowling")}
        impact = _impact_rows(ids, role_data)
        if model.mvp.available:
            index = model.mvp
    except ModelUnavailable:
        pass

    minimum = min_mvp_matches(start, end)
    mvp_rows, ranks, seasons, phases = {}, {}, {}, {}
    if index is not None:
        window, ranks = _mvp_summary(index, start, end, phase)
        if role != "overall":
            window = window[window.index.isin(ids)]
        mvp_rows = window.to_dict("index")
        seasons, phases = index.breakdown(start, end, phase, ids)

    clutch_available = False
    if role == "overall":
        values = {pid: _overall_values(row) for pid, row in mvp_rows.items()}
        qualified = [v for pid, v in values.items() if pid in ranks]
        pools = {key: _Pool([v[key] for v in qualified if v[key] is not None]) for key, _, _ in OVERALL_AXES}
        clutch_available = index is not None
    else:
        values, pools = role_dna.result()
        impact_for_role = role_data.get(role, {})
        clutch = {pid: row["clutch_wpa"] / row["matches"] for pid, row in impact_for_role.items() if row["matches"]}
        qualified_clutch = [v for pid, v in clutch.items() if impact_for_role[pid]["balls"] >= qualify]
        if clutch:
            values = {pid: {**row, "clutch_impact": clutch.get(pid)} for pid, row in values.items()}
            pools = {**pools, "clutch_impact": _Pool(qualified_clutch)}
            clutch_available = True

    res = scoped.result()
    for future in projections:
        future.result()
    order = {phase: i for i, phase in enumerate(q.PHASES)}
    profiles = []
    for pid, meta in zip(ids, players):
        phase_rows = _split_rows(res.get("by_phase", {}).get(pid, []), role)
        phase_rows.sort(key=lambda row: order.get(row["phase"], 9))
        style_rows = _split_rows(res.get("by_bowling_type", {}).get(pid, []), "batting")
        if phase_rows:
            _add_peers(phase_rows, pid, phase_scope, "by_phase", "phase")
        if style_rows:
            _add_peers(style_rows, pid, style_scope, "by_bowling_type", "bowling_type")
        window_mvp = mvp_rows.get(pid)
        ranking = ranks.get(pid, {})
        if role == "overall":
            d = dna(role, pid, values, pools, qualify)
            d.update(qualified=pid in ranks, balls=0 if window_mvp is None
                     else window_mvp["bat_balls"] + window_mvp["bowl_balls"])
            tags = ([{"tag": window_mvp["role_tag"], "basis": None, "percentile": None,
                      "reason": "Role based on balls faced and bowled in this scope."}] if window_mvp else [])
        else:
            d = dna(role, pid, values, pools, qualify)
            tags = archetypes(role, d)
        by_season = {row["season"]: row for row in _season_rows(res["bat_by_season"][pid], res["bowl_by_season"][pid])}
        for row in seasons.get(pid, []):
            point = by_season.setdefault(row["season"], {"season": row["season"], "runs": 0, "wickets": 0,
                                                         "strike_rate": None, "economy": None})
            point.update({key: val for key, val in row.items() if key not in ("runs", "wickets")})
        profiles.append({
            "player": meta,
            "batting_summary": _summary(res["bat_by_season"][pid]),
            "bowling_summary": _summary(res["bowl_by_season"][pid]),
            "impact": impact[pid],
            "mvp": None if window_mvp is None else {
                **window_mvp, "mvp_rank": ranking.get("rank"), "mvp_pool_size": len(ranks),
                "is_season_mvp": ranking.get("is_season_mvp", False),
            },
            "impact_by_phase": phases.get(pid, []),
            "dna": d["scores"],
            "dna_values": d["values"],
            "dna_qualified": d["qualified"],
            "dna_balls": d["balls"],
            "archetypes": [tag["tag"] for tag in tags],
            "archetype_details": tags,
            "by_phase": phase_rows,
            "by_bowling_type": style_rows,
            "by_season": [by_season[year] for year in sorted(by_season)],
        })
    return {
        "role": role, "filters": f.as_dict(),
        "season_from": start, "season_to": end, "phase": phase,
        "formula": FORMULA if index is not None else None,
        "dna_basis": {"scope": "career" if lo is None and hi is None and phase is None else "window",
                      "qualify_balls": qualify, "split_min_balls": split_min,
                      "qualify_matches": minimum, "clutch_available": clutch_available},
        "players": profiles, "radar_axes": radar_axes(role),
    }
