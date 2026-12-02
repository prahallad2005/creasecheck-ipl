"""Side-by-side player comparison with percentile "DNA" and archetype tags.

Summaries and splits respect the request's filters. DNA and archetypes are
career-wide on purpose: a percentile needs a peer pool of the same shape, and
a filtered pool (one ground, one phase) thins out until a handful of balls
decides a player's rank. The pool is every player with at least
``QUALIFY_BALLS`` balls in the role, and a split metric (vs spin, at the death)
also needs ``SPLIT_MIN_BALLS`` balls in that split to enter the pool. A player
below the bar is still placed against the pool, flagged ``qualified: false``.

Percentile = share of the pool the player beats, ties counted as half, so it
always lies in [0, 100]. For "lower is better" metrics (economy, balls per
wicket) the comparison is flipped, so 100 always means best.
"""

from __future__ import annotations

import bisect
from functools import lru_cache
from typing import Any

import duckdb

from . import queries as q
from .db import METRICS_PATH, MODEL_DIR, placeholders, query, rnd
from .model_registry import ModelUnavailable

QUALIFY_BALLS = 250
SPLIT_MIN_BALLS = 60
ARCHETYPE_BAR = 75.0
MIN_IDS, MAX_IDS = 2, 4

BAT_AXES = [
    ("scoring_pace", "Scoring pace", "Career strike rate"),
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
    axes = BAT_AXES if role == "batting" else BOWL_AXES
    return [{"key": k, "label": label, "description": desc} for k, label, desc in axes]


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


@lru_cache(maxsize=1)
def _batting_metrics() -> dict[str, dict[str, Any]]:
    """Career batting metric values per player (higher is better for every key)."""
    rows = query(
        f"""
        WITH f AS (SELECT * FROM deliveries WHERE {q.STD}),
        b AS (
            SELECT batter_id AS player_id,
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
            FROM f GROUP BY batter_id
        ),
        o AS (SELECT player_out_id AS player_id, count(*) AS outs FROM f WHERE {q.OUT_ANY} GROUP BY 1)
        SELECT b.*, coalesce(o.outs, 0) AS outs FROM b LEFT JOIN o USING (player_id)
        """
    )
    out = {}
    for r in rows:
        def split_sr(runs: str, balls: str) -> float | None:
            return _ratio(r[runs], r[balls], 100) if (r[balls] or 0) >= SPLIT_MIN_BALLS else None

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
def _bowling_metrics() -> dict[str, dict[str, Any]]:
    """Career bowling metric values per player, oriented so higher is better."""
    rows = query(
        f"""
        SELECT bowler_id AS player_id,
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
        FROM deliveries WHERE {q.STD} GROUP BY bowler_id
        """
    )
    out = {}
    for r in rows:
        def enough(balls: str) -> bool:
            return (r[balls] or 0) >= SPLIT_MIN_BALLS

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




def _career_impact(role: str, columns: list[str], player_ids: list[str] | None = None) -> list[dict[str, Any]]:
    path = MODEL_DIR / f"impact_{role}.parquet"
    if not METRICS_PATH.exists() or not path.exists():
        raise ModelUnavailable("Career impact data is not available")
    sql = f"SELECT {', '.join(columns)} FROM read_parquet(?)"
    params = [str(path)]
    if player_ids is not None:
        sql += f" WHERE player_id IN ({placeholders(player_ids)})"
        params += player_ids
    try:
        return query(sql, params)
    except duckdb.Error as exc:
        raise ModelUnavailable("Career impact data could not be read") from exc


@lru_cache(maxsize=4)
def _clutch_pool(role: str) -> tuple[_Pool, dict[str, float]]:
    """Use the same career parquet as Impact without loading the full model."""
    rows = _career_impact(role, ["player_id", "matches", "balls", "clutch_wpa"])
    values = {}
    for row in rows:
        clutch = rnd(row["clutch_wpa"], 4)
        if row["matches"] and clutch is not None:
            values[row["player_id"]] = clutch / row["matches"]
    eligible = [values[row["player_id"]] for row in rows
                if row["balls"] >= QUALIFY_BALLS and row["player_id"] in values]
    return _Pool(eligible), values


@lru_cache(maxsize=2)
def _pools(role: str) -> dict[str, _Pool]:
    metrics = _batting_metrics() if role == "batting" else _bowling_metrics()
    qualified = [m for m in metrics.values() if m["balls"] >= QUALIFY_BALLS]
    keys = [k for k in next(iter(metrics.values())) if k != "balls"]
    return {k: _Pool([m[k] for m in qualified if m[k] is not None]) for k in keys}


def dna(role: str, player_id: str) -> dict[str, Any]:
    metrics = (_batting_metrics() if role == "batting" else _bowling_metrics()).get(player_id)
    pools = _pools(role)
    axes = BAT_AXES if role == "batting" else BOWL_AXES
    scores: dict[str, float | None] = {k: None for k, _, _ in axes}
    aux: dict[str, float | None] = {}
    if metrics:
        for k, pool in pools.items():
            pct = pool.percentile(metrics.get(k))
            if k.startswith("aux_"):
                aux[k] = pct
            elif k in scores:
                scores[k] = pct
        if role == "bowling":
            parts = [aux.get("aux_powerplay_econ"), aux.get("aux_powerplay_wkt")]
            scores["powerplay_impact"] = rnd(sum(parts) / 2, 1) if None not in parts else None
    try:
        pool, values = _clutch_pool(role)
        scores["clutch_impact"] = pool.percentile(values.get(player_id))
    except ModelUnavailable:
        pass
    balls = metrics["balls"] if metrics else 0
    return {
        "scores": scores,
        "aux": aux,
        "balls": balls,
        "qualified": balls >= QUALIFY_BALLS,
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
              if d["qualified"] else f"Fewer than {QUALIFY_BALLS} career balls, too few to type")
    return [{"tag": "Squad Contributor" if d["qualified"] else "Limited Sample", "basis": None,
             "percentile": None, "reason": reason}]


# --------------------------------------------------------------------------- profiles


def _impact_rows(player_ids: list[str]) -> dict[str, dict[str, Any] | None]:
    result = {pid: {"batting": None, "bowling": None} for pid in player_ids}
    try:
        for kind, fields in (
            ("batting", {"true_sr_delta": "true_sr_delta", "raa": "batting_raa"}),
            ("bowling", {"true_econ_delta": "true_econ_delta", "raa": "bowling_raa"}),
        ):
            fields.update({key: key for key in ("total_wpa", "clutch_wpa", "impact_rating")})
            for row in _career_impact(kind, ["player_id", *fields.values()], player_ids):
                result[row["player_id"]][kind] = {key: rnd(row[col], 4) for key, col in fields.items()}
    except ModelUnavailable:
        return dict.fromkeys(player_ids)
    return result


class _PlayerScope:
    def __init__(self, filters: q.Filters, player_ids: list[str]):
        self.filters = filters
        self.ids = player_ids

    @property
    def vs_bowling(self):
        return self.filters.vs_bowling

    def where(self, role: str = "batting"):
        where, params = self.filters.where(role)
        ids = placeholders(self.ids)
        if role == "bowling":
            return f"{where} AND bowler_id IN ({ids})", params + self.ids
        return f"{where} AND (batter_id IN ({ids}) OR player_out_id IN ({ids}))", params + self.ids + self.ids


def _batch_rows(role: str, ids: list[str], filters: q.Filters, *dims: str) -> dict[str, list[dict[str, Any]]]:
    spec = q.AggSpec(filters=_PlayerScope(filters, ids), dims=[q.Dim(dim, dim) for dim in dims])
    aggregate = q.batting_sql if role == "batting" else q.bowling_sql
    rows = q._rows(aggregate(spec), f"WHERE player_id IN ({placeholders(ids)}) ORDER BY balls DESC", ids)
    results = {pid: [] for pid in ids}
    for row in rows:
        results[row.pop("player_id")].append(row)
    return results


def _split_rows(rows: list[dict[str, Any]], role: str) -> list[dict[str, Any]]:
    for row in rows:
        row.update(role=role, matches=row["innings"])
        if role == "batting":
            row["dismissals_or_wickets"] = row["dismissals"]
        else:
            row.update(runs=row["runs_conceded"], dismissals_or_wickets=row["wickets"])
    return rows


def _season_rows(bat: list[dict], bowl: list[dict]) -> list[dict[str, Any]]:
    b = {r["season"]: r for r in bat}
    w = {r["season"]: r for r in bowl}
    return [
        {"season": season, "runs": b.get(season, {}).get("runs", 0),
         "strike_rate": b.get(season, {}).get("strike_rate"),
         "wickets": w.get(season, {}).get("wickets", 0), "economy": w.get(season, {}).get("economy")}
        for season in sorted(b.keys() | w.keys())
    ]


def compare(players: list[dict[str, Any]], role: str, f: q.Filters) -> dict[str, Any]:
    """Compare profiles in request order, sharing each aggregation across the requested IDs."""
    if role not in ("batting", "bowling"):
        raise CompareError("role must be 'batting' or 'bowling'")
    ids = [player["player_id"] for player in players]
    jobs = {
        "bat": ("batting", f),
        "bowl": ("bowling", f),
        "by_phase": (role, f.without("phase"), "phase"),
        "bat_by_season": ("batting", f, "season"),
        "bowl_by_season": ("bowling", f, "season"),
    }
    if role == "batting":
        jobs["by_bowling_type"] = (
            role, f.without("bowling_type", "bowling_category"), "bowling_category", "bowling_type",
        )
    futures = {key: q._POOL.submit(_batch_rows, job_role, ids, filters, *dims)
               for key, (job_role, filters, *dims) in jobs.items()}
    impact = _impact_rows(ids)
    career_dna = {pid: dna(role, pid) for pid in ids}
    res = {key: future.result() for key, future in futures.items()}
    order = {phase: i for i, phase in enumerate(q.PHASES)}
    profiles = []
    for pid, meta in zip(ids, players):
        phase = _split_rows(res["by_phase"][pid], role)
        phase.sort(key=lambda row: order.get(row["phase"], 9))
        d = career_dna[pid]
        tags = archetypes(role, d)
        profiles.append({
            "player": meta,
            "batting_summary": next(iter(res["bat"][pid]), None),
            "bowling_summary": next(iter(res["bowl"][pid]), None),
            "impact": impact[pid],
            "dna": d["scores"],
            "dna_qualified": d["qualified"],
            "dna_balls": d["balls"],
            "archetypes": [tag["tag"] for tag in tags],
            "archetype_details": tags,
            "by_phase": phase,
            "by_bowling_type": _split_rows(res.get("by_bowling_type", {}).get(pid, []), "batting"),
            "by_season": _season_rows(res["bat_by_season"][pid], res["bowl_by_season"][pid]),
        })
    try:
        _clutch_pool(role)
        clutch_available = True
    except ModelUnavailable:
        clutch_available = False
    return {
        "role": role,
        "filters": f.as_dict(),
        "dna_basis": {"scope": "career", "qualify_balls": QUALIFY_BALLS,
                      "split_min_balls": SPLIT_MIN_BALLS, "clutch_available": clutch_available},
        "players": profiles,
        "radar_axes": radar_axes(role),
    }
