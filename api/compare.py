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

from . import queries as q
from .db import query, rnd
from .model_registry import ModelUnavailable, registry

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
    ("Powerplay Enforcer", "aux_powerplay_sr", 80),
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


_CLUTCH: dict[str, dict[str, float]] = {}


def _clutch_values(role: str) -> dict[str, float] | None:
    """Clutch WPA per match for qualified players, or None when the impact model isn't trained.

    Only a success is cached, so a server started before training picks the model up later.
    """
    if role in _CLUTCH:
        return _CLUTCH[role]
    try:
        rows = registry.call("impact", "get_leaderboard", role=role, sort="clutch_wpa",
                             min_balls=QUALIFY_BALLS, limit=100_000)
    except ModelUnavailable:
        return None
    _CLUTCH[role] = {
        r["player_id"]: r["clutch_wpa"] / r["matches"]
        for r in rows
        if r.get("clutch_wpa") is not None and r.get("matches")
    }
    return _CLUTCH[role]


@lru_cache(maxsize=2)
def _pools(role: str) -> dict[str, _Pool]:
    metrics = _batting_metrics() if role == "batting" else _bowling_metrics()
    qualified = [m for m in metrics.values() if m["balls"] >= QUALIFY_BALLS]
    keys = [k for k in next(iter(metrics.values())) if k != "balls"]
    return {k: _Pool([m[k] for m in qualified if m[k] is not None]) for k in keys}


def _player_clutch(role: str, player_id: str) -> float | None:
    """A player's clutch WPA per match, read even when they fall below the pool's ball bar."""
    pool = _clutch_values(role)
    if pool is None:
        return None
    if player_id in pool:
        return pool[player_id]
    try:
        info = registry.call("impact", "get_player_impact", player_id)
    except (ModelUnavailable, LookupError):
        return None
    row = info.get(role) or {}
    return _ratio(row.get("clutch_wpa"), row.get("matches"))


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
    clutch = _clutch_values(role)
    if clutch:
        scores["clutch_impact"] = _Pool(list(clutch.values())).percentile(_player_clutch(role, player_id))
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


def _impact(player_id: str) -> dict[str, Any] | None:
    try:
        info = registry.call("impact", "get_player_impact", player_id)
    except ModelUnavailable:
        return None
    except LookupError:
        return {"batting": None, "bowling": None}
    bat, bowl = info.get("batting"), info.get("bowling")
    return {
        "batting": None if not bat else {
            "true_sr_delta": bat.get("true_sr_delta"), "raa": bat.get("batting_raa"),
            "total_wpa": bat.get("total_wpa"), "clutch_wpa": bat.get("clutch_wpa"),
            "impact_rating": bat.get("impact_rating"),
        },
        "bowling": None if not bowl else {
            "true_econ_delta": bowl.get("true_econ_delta"), "raa": bowl.get("bowling_raa"),
            "total_wpa": bowl.get("total_wpa"), "clutch_wpa": bowl.get("clutch_wpa"),
            "impact_rating": bowl.get("impact_rating"),
        },
    }


def _by_season(player_id: str, f: q.Filters) -> list[dict[str, Any]]:
    return [
        {"season": r["season"], "runs": r["runs"], "strike_rate": r["strike_rate"],
         "wickets": r["wickets"], "economy": r["economy"]}
        for r in q._season_trend(player_id, f)
    ]


def _profile(player_id: str, meta: dict[str, Any], role: str, f: q.Filters) -> dict[str, Any]:
    jobs = {
        "bat": lambda: q._batting_summary(player_id, f),
        "bowl": lambda: q._bowling_summary(player_id, f),
        "impact": lambda: _impact(player_id),
        "by_phase": lambda: q._split(player_id, f.without("phase"), [q.Dim("phase", "phase")], (role,)),
        "by_bowling_type": lambda: q._split(
            player_id, f.without("bowling_type", "bowling_category"),
            [q.Dim("bowling_category", "bowling_category"), q.Dim("bowling_type", "bowling_type")], ("batting",),
        ) if role == "batting" else [],
        "by_season": lambda: _by_season(player_id, f),
        "dna": lambda: dna(role, player_id),
    }
    futures = {k: q._POOL.submit(fn) for k, fn in jobs.items()}
    res = {k: fut.result() for k, fut in futures.items()}
    order = {p: i for i, p in enumerate(q.PHASES)}
    res["by_phase"].sort(key=lambda r: order.get(r["phase"], 9))
    d = res["dna"]
    tags = archetypes(role, d)
    return {
        "player": meta,
        "batting_summary": res["bat"],
        "bowling_summary": res["bowl"],
        "impact": res["impact"],
        "dna": d["scores"],
        "dna_qualified": d["qualified"],
        "dna_balls": d["balls"],
        "archetypes": [a["tag"] for a in tags],
        "archetype_details": tags,
        "by_phase": res["by_phase"],
        "by_bowling_type": res["by_bowling_type"],
        "by_season": res["by_season"],
    }


def compare(players: list[dict[str, Any]], role: str, f: q.Filters) -> dict[str, Any]:
    """``players`` are ``players`` table rows in the requested order."""
    if role not in ("batting", "bowling"):
        raise CompareError("role must be 'batting' or 'bowling'")
    profiles = [_profile(m["player_id"], m, role, f) for m in players]
    return {
        "role": role,
        "filters": f.as_dict(),
        "dna_basis": {
            "scope": "career",
            "qualify_balls": QUALIFY_BALLS,
            "split_min_balls": SPLIT_MIN_BALLS,
            "clutch_available": _clutch_values(role) is not None,
        },
        "players": profiles,
        "radar_axes": radar_axes(role),
    }
