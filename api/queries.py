"""SQL for player, ground and match endpoints, computed live from `deliveries`.

Everything excludes Super Overs (``NOT is_super_over AND innings IN (1, 2)``).
Definitions follow the pipeline's pre-aggregates so numbers agree across the app:

* Batting balls are balls faced (wides excluded); dots are balls faced with no
  bat runs; dismissals count every way the player was out (run-outs at the
  non-striker's end included, retired hurt / retired not out excluded). When a
  split is "against" a kind of bowling, only bowler-credited dismissals of the
  striker count, because a run-out isn't something the bowler type caused.
* Bowling balls are legal deliveries; runs conceded exclude byes, leg byes and
  penalties; wickets are bowler-credited.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any

from models.common import IMPACT_SUB_START
from models.player_names import display_name, match_award_display_name

from .db import query, query_one, rnd
from .peer_baselines import profile_peer_baselines

BOWLING_TYPES = [
    "Right-arm Pace",
    "Left-arm Pace",
    "Off-spin",
    "Leg-spin",
    "Left-arm Orthodox",
    "Left-arm Wrist-spin",
    "Unknown",
]
BOWLING_CATEGORIES = ["Pace", "Spin", "Unknown"]
PHASES = ["Powerplay", "Middle", "Death"]
STAGES = ("league", "playoffs", "final")
BATTER_HANDS = ("Right-hand", "Left-hand")
RESULTS = ("won", "lost")

STD = "NOT is_super_over AND innings IN (1, 2)"
RUNS_CONCEDED = "runs_conceded"     # runs charged to the bowler, as the pipeline works them out (pipeline/ingest.py)
OUT_ANY = "player_out_id IS NOT NULL AND coalesce(wicket_kind, '') NOT IN ('retired hurt', 'retired not out')"


# Profile and ground pages run several independent queries; each uses its own
# cursor, so running them side by side cuts page latency roughly 3x.
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="creasecheck-q")


class BadRequest(ValueError):
    """A filter value the API can't interpret (mapped to HTTP 400)."""


def normalize_choice(value: str, name: str, choices: tuple[str, ...]) -> str:
    normalized = value.strip().lower()
    for choice in choices:
        if normalized == choice.lower():
            return choice
    raise BadRequest(f"Unknown {name} '{value}'. Expected one of: {', '.join(choices)}")


def stage_predicate(match_id: str, stage: str) -> str:
    if stage == "league":
        return f"{match_id} NOT IN (SELECT match_id FROM match_stages WHERE is_playoff)"
    condition = "is_playoff" if stage == "playoffs" else "stage = 'Final'"
    return f"{match_id} IN (SELECT match_id FROM match_stages WHERE {condition})"


# --------------------------------------------------------------------------- filters


@dataclass(frozen=True)
class Filters:
    ground: str | None = None
    bowling_type: str | None = None
    bowling_category: str | None = None
    innings: int | None = None
    phase: str | None = None
    season_from: int | None = None
    season_to: int | None = None
    team: str | None = None
    opposition: str | None = None
    stage: str | None = None
    result: str | None = None
    batter_hand: str | None = None
    over_from: int | None = None
    over_to: int | None = None

    @classmethod
    def build(cls, **kw: Any) -> "Filters":
        vals = {k: (v.strip() if isinstance(v, str) else v) for k, v in kw.items()}
        vals = {k: (None if v == "" else v) for k, v in vals.items()}
        bt = vals.get("bowling_type")
        if bt is not None:
            match = next((b for b in BOWLING_TYPES if b.lower() == bt.lower()), None)
            if match is None:
                raise BadRequest(f"Unknown bowling_type '{bt}'. Expected one of: {', '.join(BOWLING_TYPES)}")
            vals["bowling_type"] = match
        bc = vals.get("bowling_category")
        if bc is not None:
            match = next((b for b in BOWLING_CATEGORIES if b.lower() == bc.lower()), None)
            if match is None:
                raise BadRequest(f"Unknown bowling_category '{bc}'. Expected Pace, Spin or Unknown")
            vals["bowling_category"] = match
        ph = vals.get("phase")
        if ph is not None:
            vals["phase"] = normalize_phase(ph)
        inn = vals.get("innings")
        if inn is not None and inn not in (1, 2):
            raise BadRequest("innings must be 1 or 2")
        sf, st = vals.get("season_from"), vals.get("season_to")
        if sf is not None and st is not None and sf > st:
            raise BadRequest("season_from must be <= season_to")
        for name, choices in (("stage", STAGES), ("result", RESULTS), ("batter_hand", BATTER_HANDS)):
            if vals.get(name) is not None:
                vals[name] = normalize_choice(vals[name], name, choices)
        start, end = vals.get("over_from"), vals.get("over_to")
        for name, over in (("over_from", start), ("over_to", end)):
            if over is not None and not 1 <= over <= 20:
                raise BadRequest(f"{name} must be between 1 and 20")
        if start is not None and end is not None and start > end:
            raise BadRequest("over_from must be <= over_to")
        return cls(**vals)

    def active(self) -> bool:
        return any(v is not None for v in self.__dict__.values())

    def without(self, *names: str) -> "Filters":
        return replace(self, **{n: None for n in names})

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}

    @property
    def vs_bowling(self) -> bool:
        return self.bowling_type is not None or self.bowling_category is not None

    def where(self, role: str = "batting") -> tuple[str, list[Any]]:
        bowling = role == "bowling"
        parts, params = [STD], []
        for col, val, op in (
            ("venue_canonical", self.ground, "="),
            ("bowling_type", self.bowling_type, "="),
            ("bowling_category", self.bowling_category, "="),
            ("innings", self.innings, "="),
            ("phase", self.phase, "="),
            ("season", self.season_from, ">="),
            ("season", self.season_to, "<="),
            ("bowling_team" if bowling else "batting_team", self.team, "="),
            ("batting_team" if bowling else "bowling_team", self.opposition, "="),
            ("batter_hand", self.batter_hand, "="),
            ("over_num", self.over_from - 1 if self.over_from is not None else None, ">="),
            ("over_num", self.over_to - 1 if self.over_to is not None else None, "<="),
            ("batting_team_won", (self.result == "won") != bowling if self.result else None, "="),
        ):
            if val is not None:
                parts.append(f"{col} {op} ?")
                params.append(val)
        if self.stage is not None:
            parts.append(stage_predicate("match_id", self.stage))
        return " AND ".join(parts), params


def normalize_phase(value: str) -> str:
    aliases = {"powerplay": "Powerplay", "pp": "Powerplay", "power play": "Powerplay",
               "middle": "Middle", "middle overs": "Middle", "death": "Death", "death overs": "Death"}
    hit = aliases.get(value.strip().lower())
    if hit is None:
        raise BadRequest(f"Unknown phase '{value}'. Expected Powerplay, Middle or Death")
    return hit


# --------------------------------------------------------------------------- core aggregates


@dataclass
class Dim:
    expr: str
    alias: str


@dataclass
class AggSpec:
    filters: Filters = field(default_factory=Filters)
    dims: list[Dim] = field(default_factory=list)
    player_id: str | None = None  # restrict to one batter (batting) / bowler (bowling)
    opponent_id: str | None = None  # restrict to one bowler (batting) / batter (bowling)
    bowler_credit_only: bool = False
    include_total: bool = False


def _group_players(dim_names: list[str], include_total: bool) -> str:
    if include_total and dim_names:
        columns = ", ".join(["player_id", *dim_names])
        return f"GROUP BY GROUPING SETS (({columns}), (player_id))"
    return "GROUP BY ALL"


def batting_sql(spec: AggSpec, *, filter_role: str = "batting", source: str = "deliveries") -> tuple[str, list[Any]]:
    """Batting aggregate per (player_id, *dims) with derived rates."""
    where, params = spec.filters.where(role=filter_role)
    # Narrowing `f` to the player's own rows up front keeps it small; the
    # inner clauses below still apply the exact per-CTE condition.
    if spec.player_id:
        where += " AND (batter_id = ? OR player_out_id = ?)"
        params += [spec.player_id, spec.player_id]
    if spec.opponent_id:
        where += " AND bowler_id = ?"
        params.append(spec.opponent_id)
    dim_sel = "".join(f", {d.expr} AS {d.alias}" for d in spec.dims)
    dim_names = [d.alias for d in spec.dims]
    join_cols = ", ".join(["player_id", *dim_names])
    group = _group_players(dim_names, spec.include_total)
    b_where, b_params = [], []
    if spec.player_id:
        b_where.append("batter_id = ?")
        b_params.append(spec.player_id)
    if spec.opponent_id:
        b_where.append("bowler_id = ?")
        b_params.append(spec.opponent_id)
    b_clause = (" WHERE " + " AND ".join(b_where)) if b_where else ""
    credit_only = spec.bowler_credit_only or spec.filters.vs_bowling or spec.opponent_id is not None or any(
        d.alias in ("bowling_type", "bowling_category", "bowler_id") for d in spec.dims
    )
    if credit_only:
        outs_cte = ""
        outs_col = "b.credited_outs"
        join = ""
    else:
        o_where, o_params = [OUT_ANY], []
        if spec.player_id:
            o_where.append("player_out_id = ?")
            o_params.append(spec.player_id)
        outs_cte = f""",
        o AS (SELECT player_out_id AS player_id{dim_sel}, count(*) AS outs
              FROM f WHERE {' AND '.join(o_where)} {group})"""
        b_params += o_params
        outs_col = "coalesce(o.outs, 0)"
        if spec.include_total and dim_names:
            matching = " AND ".join(f"b.{dim} IS NOT DISTINCT FROM o.{dim}" for dim in dim_names)
            join = f" LEFT JOIN o ON b.player_id = o.player_id AND {matching}"
        else:
            join = f" LEFT JOIN o USING ({join_cols})"
    sql = f"""
    WITH f AS NOT MATERIALIZED (SELECT * FROM {source} WHERE {where}),
    b AS (
        SELECT batter_id AS player_id{dim_sel},
               count(DISTINCT match_id) AS innings,
               sum(runs_batter) AS runs,
               sum(CAST(is_batter_ball AS INT)) AS balls,
               sum(CAST(is_four AS INT)) AS fours,
               sum(CAST(is_six AS INT)) AS sixes,
               sum(CAST(is_batter_ball AND runs_batter = 0 AS INT)) AS dots,
               sum(CAST(is_bowler_wicket AND player_out_id = batter_id AS INT)) AS credited_outs
        FROM f{b_clause} {group}
    ){outs_cte}
    SELECT b.player_id{''.join(f', b.{n}' for n in dim_names)},
           b.innings, b.runs, b.balls, {outs_col} AS dismissals, b.fours, b.sixes, b.dots,
           round(b.runs::DOUBLE / nullif({outs_col}, 0), 2) AS average,
           round(100.0 * b.runs / nullif(b.balls, 0), 2) AS strike_rate,
           round(100.0 * (b.fours + b.sixes) / nullif(b.balls, 0), 2) AS boundary_pct,
           round(100.0 * b.dots / nullif(b.balls, 0), 2) AS dot_pct,
           round(b.balls::DOUBLE / nullif({outs_col}, 0), 2) AS balls_per_dismissal
    FROM b{join}
    """
    return sql, params + b_params


def bowling_sql(spec: AggSpec, *, source: str = "deliveries") -> tuple[str, list[Any]]:
    """Bowling aggregate per (player_id, *dims) with derived rates."""
    where, params = spec.filters.where(role="bowling")
    dim_sel = "".join(f", {d.expr} AS {d.alias}" for d in spec.dims)
    dim_names = [d.alias for d in spec.dims]
    group = _group_players(dim_names, spec.include_total)
    w, p = [], []
    if spec.player_id:
        w.append("bowler_id = ?")
        p.append(spec.player_id)
    if spec.opponent_id:
        w.append("batter_id = ?")
        p.append(spec.opponent_id)
    clause = (" WHERE " + " AND ".join(w)) if w else ""
    sql = f"""
    WITH f AS NOT MATERIALIZED (SELECT * FROM {source} WHERE {where}),
    a AS (
        SELECT bowler_id AS player_id{dim_sel},
               count(DISTINCT match_id) AS innings,
               sum(CAST(is_legal_ball AS INT)) AS balls,
               sum({RUNS_CONCEDED}) AS runs_conceded,
               sum(CAST(is_bowler_wicket AS INT)) AS wickets,
               sum(CAST(is_four AS INT)) AS fours,
               sum(CAST(is_six AS INT)) AS sixes,
               sum(CAST(is_legal_ball AND runs_batter = 0 AS INT)) AS dots
        FROM f{clause} {group}
    )
    SELECT a.player_id{''.join(f', a.{n}' for n in dim_names)},
           a.innings, a.balls,
           (a.balls // 6) + (a.balls % 6) / 10.0 AS overs,
           a.runs_conceded, a.wickets, a.fours, a.sixes, a.dots,
           round(a.runs_conceded::DOUBLE / nullif(a.wickets, 0), 2) AS average,
           round(6.0 * a.runs_conceded / nullif(a.balls, 0), 2) AS economy,
           round(a.balls::DOUBLE / nullif(a.wickets, 0), 2) AS strike_rate,
           round(100.0 * a.dots / nullif(a.balls, 0), 2) AS dot_pct,
           round(100.0 * (a.fours + a.sixes) / nullif(a.balls, 0), 2) AS boundary_pct
    FROM a
    """
    return sql, params + p


def _rows(sql_params: tuple[str, list[Any]], tail: str = "", extra: list[Any] | None = None) -> list[dict[str, Any]]:
    sql, params = sql_params
    rows = query(f"SELECT * FROM ({sql}) t {tail}", params + (extra or []))
    for r in rows:
        if "overs" in r:
            r["overs"] = rnd(r["overs"], 1)
    return rows


# --------------------------------------------------------------------------- leaderboard

BAT_SORTS = {
    "runs": "runs DESC",
    "strike_rate": "strike_rate DESC NULLS LAST",
    "average": "average DESC NULLS LAST",
    "boundary_pct": "boundary_pct DESC NULLS LAST",
    "dot_pct": "dot_pct ASC NULLS LAST",
    "balls": "balls DESC",
    "sixes": "sixes DESC",
}
BOWL_SORTS = {
    "wickets": "wickets DESC, economy ASC NULLS LAST",
    "economy": "economy ASC NULLS LAST",
    "strike_rate": "strike_rate ASC NULLS LAST",
    "average": "average ASC NULLS LAST",
    "dot_pct": "dot_pct DESC NULLS LAST",
    "boundary_pct": "boundary_pct ASC NULLS LAST",
    "balls": "balls DESC",
}


def leaderboard(role: str, sort: str | None, min_balls: int, filters: Filters, limit: int) -> dict[str, Any]:
    if role not in ("batting", "bowling"):
        raise BadRequest("role must be 'batting' or 'bowling'")
    sorts = BAT_SORTS if role == "batting" else BOWL_SORTS
    default = "runs" if role == "batting" else "wickets"
    requested = (sort or default).strip().lower()
    if requested not in BAT_SORTS and requested not in BOWL_SORTS and requested not in ("runs", "wickets"):
        raise BadRequest(f"Unknown sort '{sort}'. Expected one of: runs, wickets, strike_rate, economy, average, boundary_pct, dot_pct")
    # A sort that only makes sense for the other role (e.g. economy for batters)
    # falls back to the role's default instead of failing a UI that just toggled role.
    applied = requested if requested in sorts else default
    spec = AggSpec(filters=filters)
    inner_sql, params = batting_sql(spec) if role == "batting" else bowling_sql(spec)
    sql = f"""
    SELECT p.full_name, p.name, p.batting_hand, p.bowling_type, p.bowling_category, p.country,
           t.innings AS matches, t.*, count(*) OVER () AS total
    FROM ({inner_sql}) t JOIN players p ON p.player_id = t.player_id
    WHERE t.balls >= ?
    ORDER BY {sorts[applied]}, t.balls DESC, t.player_id
    LIMIT ?
    """
    rows = query(sql, params + [min_balls, limit])
    total = rows[0]["total"] if rows else 0
    for i, r in enumerate(rows, 1):
        r.pop("total", None)
        r["rank"] = i
        r["display_name"] = display_name(r["player_id"], r["full_name"], r["name"])
        if "overs" in r:
            r["overs"] = rnd(r["overs"], 1)
    return {
        "role": role,
        "sort": applied,
        "sort_requested": requested,
        "min_balls": min_balls,
        "filters": filters.as_dict(),
        "total": total,
        "players": rows,
    }


# --------------------------------------------------------------------------- player profile


def player_meta(player_id: str) -> dict[str, Any] | None:
    player = query_one("SELECT * FROM players WHERE player_id = ?", [player_id])
    if player is not None:
        player["display_name"] = display_name(player_id, player["full_name"], player["name"])
    return player


def _batting_summary(pid: str, f: Filters) -> dict[str, Any] | None:
    rows = _rows(batting_sql(AggSpec(filters=f, player_id=pid)))
    if not rows:
        # Possible when the player was only ever dismissed as non-striker in this split.
        return None
    r = rows[0]
    r.pop("player_id", None)
    return r


def _bowling_summary(pid: str, f: Filters) -> dict[str, Any] | None:
    rows = _rows(bowling_sql(AggSpec(filters=f, player_id=pid)))
    if not rows:
        return None
    r = rows[0]
    r.pop("player_id", None)
    return r


def _split(pid: str, f: Filters, dims: list[Dim], roles: tuple[str, ...]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for role in roles:
        spec = AggSpec(filters=f, dims=dims, player_id=pid)
        rows = _rows(batting_sql(spec) if role == "batting" else bowling_sql(spec), "ORDER BY balls DESC")
        for r in rows:
            r.pop("player_id", None)
            r["role"] = role
            if role == "batting":
                r["dismissals_or_wickets"] = r["dismissals"]
            else:
                r["runs"] = r["runs_conceded"]
                r["dismissals_or_wickets"] = r["wickets"]
            r["matches"] = r["innings"]
        out.extend(rows)
    return out


def _season_trend(pid: str, f: Filters) -> list[dict[str, Any]]:
    dims = [Dim("season", "season")]
    bat = {r["season"]: r for r in _rows(batting_sql(AggSpec(filters=f, dims=dims, player_id=pid)))}
    bowl = {r["season"]: r for r in _rows(bowling_sql(AggSpec(filters=f, dims=dims, player_id=pid)))}
    trend = []
    for season in sorted(set(bat) | set(bowl)):
        b, w = bat.get(season), bowl.get(season)
        trend.append({
            "season": season,
            "innings": b["innings"] if b else 0,
            "runs": b["runs"] if b else 0,
            "balls": b["balls"] if b else 0,
            "dismissals": b["dismissals"] if b else 0,
            "average": b["average"] if b else None,
            "strike_rate": b["strike_rate"] if b else None,
            "boundary_pct": b["boundary_pct"] if b else None,
            "bowling_innings": w["innings"] if w else 0,
            "bowling_balls": w["balls"] if w else 0,
            "overs": w["overs"] if w else 0,
            "runs_conceded": w["runs_conceded"] if w else 0,
            "wickets": w["wickets"] if w else 0,
            "economy": w["economy"] if w else None,
            "bowling_average": w["average"] if w else None,
            "bowling_strike_rate": w["strike_rate"] if w else None,
        })
    return trend


def _top_matchups(pid: str, f: Filters, limit: int = 10) -> dict[str, list[dict[str, Any]]]:
    faced_sql, faced_params = batting_sql(
        AggSpec(filters=f, dims=[Dim("bowler_id", "bowler_id")], player_id=pid, bowler_credit_only=True)
    )
    faced = query(
        f"""SELECT t.*, p.full_name AS bowler_name, p.name AS bowler_short_name,
                   p.bowling_type, p.bowling_category
            FROM ({faced_sql}) t JOIN players p ON p.player_id = t.bowler_id
            ORDER BY t.balls DESC, t.runs DESC LIMIT ?""",
        faced_params + [limit],
    )
    for r in faced:
        r["role"] = "batting"
        r["batter_id"] = pid
        r["opponent_id"], r["opponent_name"] = r["bowler_id"], r["bowler_name"]
        r["display_name"] = display_name(r["bowler_id"], r["bowler_name"], r["bowler_short_name"])
        r["opponent_display_name"] = r["display_name"]
    bowled_sql, bowled_params = batting_sql(
        AggSpec(filters=f, dims=[Dim("bowler_id", "bowler_id")], bowler_credit_only=True, opponent_id=pid),
        filter_role="bowling",
    )
    bowled = query(
        f"""SELECT t.*, t.player_id AS batter_id, p.full_name AS batter_name, p.name AS batter_short_name,
                   p.batting_hand
            FROM ({bowled_sql}) t JOIN players p ON p.player_id = t.player_id
            ORDER BY t.balls DESC, t.dismissals DESC LIMIT ?""",
        bowled_params + [limit],
    )
    for r in bowled:
        r.pop("player_id", None)
        r["role"] = "bowling"
        r["opponent_id"], r["opponent_name"] = r["batter_id"], r["batter_name"]
        r["display_name"] = display_name(r["batter_id"], r["batter_name"], r["batter_short_name"])
        r["opponent_display_name"] = r["display_name"]
    for r in faced:
        r.pop("player_id", None)
    return {"bowlers_faced": faced, "batters_bowled_to": bowled}


@lru_cache(maxsize=256)
def player_profile(player_id: str, f: Filters) -> dict[str, Any] | None:
    """Full profile; cached because the database is read-only for the server's lifetime."""
    meta = player_meta(player_id)
    if meta is None:
        return None
    overall = Filters()
    filtered = f.active()
    jobs = {
        "bat_overall": lambda: _batting_summary(player_id, overall),
        "bowl_overall": lambda: _bowling_summary(player_id, overall),
        "bat_filtered": lambda: _batting_summary(player_id, f) if filtered else None,
        "bowl_filtered": lambda: _bowling_summary(player_id, f) if filtered else None,
        "by_ground": lambda: _split(player_id, f.without("ground"), [Dim("venue_canonical", "venue_canonical")], ("batting", "bowling")),
        "by_bowling_type": lambda: _split(
            player_id,
            f.without("bowling_type", "bowling_category"),
            [Dim("bowling_category", "bowling_category"), Dim("bowling_type", "bowling_type")],
            ("batting",),
        ),
        "by_innings": lambda: _split(player_id, f.without("innings"), [Dim("innings", "innings_num")], ("batting", "bowling")),
        "by_phase": lambda: _split(player_id, f.without("phase"), [Dim("phase", "phase")], ("batting", "bowling")),
        "by_season": lambda: _season_trend(player_id, f.without("season_from", "season_to")),
        "top_matchups": lambda: _top_matchups(player_id, f),
        "peer_baselines": lambda: profile_peer_baselines(player_id, f),
    }
    futures = {k: _POOL.submit(fn) for k, fn in jobs.items()}
    res = {k: fut.result() for k, fut in futures.items()}
    phase_order = {p: i for i, p in enumerate(PHASES)}
    peers = res["peer_baselines"]
    for split, field in (("by_bowling_type", "bowling_type"), ("by_phase", "phase"), ("by_innings", "innings_num")):
        for row in res[split]:
            row.update(peers[split].get((row["role"], row[field]), {}))
    for row in res["by_season"]:
        season = row["season"]
        for role, key, hazard in (("batting", "league_sr", "peer_bpd"), ("bowling", "league_econ", "peer_bpw")):
            peer = peers["by_season"].get((role, season), {})
            row.update({field: peer[field] for field in (key, hazard) if field in peer})
    by_category = {label: values for (role, label), values in peers["by_bowling_category"].items() if role == "batting"}
    res["by_phase"].sort(key=lambda r: (r["role"], phase_order.get(r["phase"], 9)))
    res["by_innings"].sort(key=lambda r: (r["role"], r["innings_num"]))
    return {
        "player": meta,
        "filters": f.as_dict(),
        "batting_summary": {"overall": res["bat_overall"], "filtered": res["bat_filtered"]},
        "bowling_summary": {"overall": res["bowl_overall"], "filtered": res["bowl_filtered"]},
        "splits": {k: res[k] for k in ("by_ground", "by_bowling_type", "by_innings", "by_phase", "by_season", "top_matchups")}
        | {"bowling_category_peers": by_category},
    }


# --------------------------------------------------------------------------- grounds


GROUND_SEASONS = "season >= coalesce(?, season) AND season <= coalesce(?, season)"


def _ground_seasons(
    era: str, season_from: int | None = None, season_to: int | None = None,
) -> tuple[int | None, int | None]:
    if era not in ("all", "pre_impact", "impact_sub"):
        raise BadRequest("era must be all, pre_impact or impact_sub")
    Filters.build(season_from=season_from, season_to=season_to)
    if era == "pre_impact":
        season_to = min(season_to, IMPACT_SUB_START - 1) if season_to is not None else IMPACT_SUB_START - 1
    elif era == "impact_sub":
        season_from = max(season_from, IMPACT_SUB_START) if season_from is not None else IMPACT_SUB_START
    return season_from, season_to


@lru_cache(maxsize=1)
def _ground_season_scoring() -> tuple[dict[str, dict[int, dict[str, Any]]], dict[int, float | None]]:
    rows = query(
        f"""
        WITH venue_season AS (
            SELECT venue_canonical, season, sum(runs_total) AS runs,
                   count(*) FILTER (WHERE is_legal_ball) AS balls,
                   6.0 * sum({RUNS_CONCEDED}) FILTER (WHERE bowling_category = 'Pace')
                       / nullif(count(*) FILTER (WHERE bowling_category = 'Pace' AND is_legal_ball), 0) AS pace_econ,
                   6.0 * sum({RUNS_CONCEDED}) FILTER (WHERE bowling_category = 'Spin')
                       / nullif(count(*) FILTER (WHERE bowling_category = 'Spin' AND is_legal_ball), 0) AS spin_econ
            FROM deliveries WHERE {STD} GROUP BY venue_canonical, season
        )
        SELECT *, 6.0 * sum(runs) OVER by_season / nullif(sum(balls) OVER by_season, 0) AS league_rpo
        FROM venue_season WINDOW by_season AS (PARTITION BY season)
        """
    )
    by_venue: dict[str, dict[int, dict[str, Any]]] = {}
    league_by_season = {}
    for row in rows:
        by_venue.setdefault(row["venue_canonical"], {})[row["season"]] = row
        league_by_season[row["season"]] = rnd(row["league_rpo"])
    return by_venue, league_by_season


def _ground_rates(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    balls = sum(row["balls"] for row in rows)
    if not balls:
        return dict.fromkeys(("overall_rpo", "league_rpo", "rpo_vs_league"))
    actual = 6.0 * sum(row["runs"] for row in rows) / balls
    # Weight each season's league rate by the legal balls this venue hosted.
    matched_league = sum(row["balls"] * row["league_rpo"] for row in rows if row["balls"]) / balls
    return {"overall_rpo": rnd(actual), "league_rpo": rnd(matched_league), "rpo_vs_league": rnd(actual - matched_league)}


def _select_ground_scoring(
    scoring: dict[int, dict[str, Any]], start: int | None, end: int | None,
) -> list[dict[str, Any]]:
    return [row for season, row in scoring.items()
            if (start is None or season >= start) and (end is None or season <= end)]


@lru_cache(maxsize=1)
def _ground_style_cells() -> list[dict[str, Any]]:
    return query(f"""
        WITH cells AS (
            SELECT venue_canonical, season, phase, bowling_category,
                   count(*) FILTER (WHERE is_legal_ball) AS balls, sum({RUNS_CONCEDED}) AS runs,
                   count(*) FILTER (WHERE is_bowler_wicket) AS wickets,
                   count(DISTINCT match_id) FILTER (WHERE is_legal_ball) AS matches
            FROM deliveries WHERE {STD} AND bowling_category IN ('Spin', 'Pace')
            GROUP BY ALL
        )
        SELECT *, sum(balls) OVER cell - balls AS away_balls,
                  sum(runs) OVER cell - runs AS away_runs,
                  sum(matches) OVER cell - matches AS away_matches
        FROM cells WINDOW cell AS (PARTITION BY season, phase, bowling_category)
    """)


def _ground_style_profiles(start: int | None, end: int | None):
    raw: dict[str, dict] = {}
    cells: dict[str, dict] = {}
    for row in _ground_style_cells():
        season = row["season"]
        if (start is not None and season < start) or (end is not None and season > end):
            continue
        venue, style = row["venue_canonical"], row["bowling_category"]
        totals = raw.setdefault(venue, {}).setdefault(style, {"balls": 0, "runs": 0, "wickets": 0})
        for key in totals:
            totals[key] += row[key]
        if row["matches"] >= 2 and row["away_matches"] >= 2:
            cells.setdefault(venue, {}).setdefault((season, row["phase"]), {})[style] = row

    changes = {}
    for venue, venue_cells in cells.items():
        weight_sum = shift_sum = 0.0
        for pair in venue_cells.values():
            if len(pair) != 2:
                continue
            spin, pace = pair["Spin"], pair["Pace"]
            weight = 1 / (1 / spin["balls"] + 1 / pace["balls"])
            here = spin["runs"] / spin["balls"] - pace["runs"] / pace["balls"]
            away = spin["away_runs"] / spin["away_balls"] - pace["away_runs"] / pace["away_balls"]
            weight_sum += weight
            shift_sum += weight * (here - away)
        if weight_sum:
            changes[venue] = rnd(6 * shift_sum / weight_sum)
    return raw, changes


@lru_cache(maxsize=32)
def grounds_list(
    era: str = "all", season_from: int | None = None, season_to: int | None = None,
) -> list[dict[str, Any]]:
    start, end = _ground_seasons(era, season_from, season_to)
    venues = query(
        f"""
        SELECT venue_canonical, mode(city) AS city, count(*) AS matches,
               min(season) AS first_season, max(season) AS last_season,
               round(avg(innings1_runs) FILTER (WHERE result_type <> 'no result'), 1) AS avg_first_innings,
               round(avg(innings2_runs) FILTER (WHERE result_type <> 'no result'), 1) AS avg_second_innings,
               round(100.0 * count(*) FILTER (WHERE winner = innings2_team AND result_type IN ('runs', 'wickets'))
                     / nullif(count(*) FILTER (WHERE result_type IN ('runs', 'wickets')), 0), 1) AS chase_win_pct,
               round(100.0 * count(*) FILTER (WHERE toss_decision = 'field') / count(*), 1) AS toss_field_pct,
               round(100.0 * count(*) FILTER (WHERE winner = toss_winner AND result_type IN ('runs', 'wickets'))
                     / nullif(count(*) FILTER (WHERE result_type IN ('runs', 'wickets')), 0), 1) AS toss_winner_win_pct,
               max(innings1_runs) AS highest_first_innings
        FROM matches WHERE {GROUND_SEASONS} GROUP BY venue_canonical
        """,
        [start, end],
    )
    by_venue, style_changes = _ground_style_profiles(start, end)
    scoring, _ = _ground_season_scoring()
    for v in venues:
        v.update(_pace_spin_fields(by_venue.get(v["venue_canonical"], {})))
        v["spin_vs_pace_did_rpo"] = style_changes.get(v["venue_canonical"])
        seasons = scoring.get(v["venue_canonical"], {})
        rates = _ground_rates(_select_ground_scoring(seasons, start, end))
        recent = _ground_rates(_select_ground_scoring(seasons, IMPACT_SUB_START, 2026))
        v["overall_rpo"] = rates["overall_rpo"]
        v["rpo_vs_league"] = rates["rpo_vs_league"]
        v["recent_rpo_vs_league"] = recent["rpo_vs_league"]
        v["avg_first_innings_score"] = v["avg_first_innings"]
        v["avg_second_innings_score"] = v["avg_second_innings"]
        v["bat_first_win_pct"] = rnd(100 - v["chase_win_pct"], 1) if v["chase_win_pct"] is not None else None
    venues.sort(key=lambda r: (-r["matches"], r["venue_canonical"]))
    return venues


def _pace_spin_fields(cats: dict[str, dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    total_wk = sum(c["wickets"] for c in cats.values()) or 0
    for key, label in (("Pace", "pace"), ("Spin", "spin")):
        c = cats.get(key)
        balls = c["balls"] if c else 0
        out[f"{label}_economy"] = rnd(6.0 * c["runs"] / balls) if c and balls else None
        out[f"{label}_strike_rate"] = rnd(balls / c["wickets"]) if c and c["wickets"] else None
        out[f"{label}_wicket_share"] = rnd(100.0 * c["wickets"] / total_wk, 1) if c and total_wk else None
    return out


def _ground_era_comparison(venue: str, scoring: dict[int, dict[str, Any]]) -> dict[str, Any]:
    comparison = {}
    for era, label in (("pre_impact", "2008-2022"), ("impact_sub", "2023-2026")):
        row = next((item for item in grounds_list(era) if item["venue_canonical"] == venue), None)
        if row is None:
            comparison[era] = None
            continue
        rates = _ground_rates(_select_ground_scoring(scoring, *_ground_seasons(era)))
        comparison[era] = {
            "seasons": label, **{key: row[key] for key in ("matches", "avg_first_innings", "chase_win_pct")},
            **rates, "pace_econ": row["pace_economy"], "spin_econ": row["spin_economy"],
        }
    pre, impact = comparison["pre_impact"], comparison["impact_sub"]
    for shift, key in (("rpo_shift", "overall_rpo"), ("relative_pitch_shift", "rpo_vs_league")):
        comparison[shift] = rnd(impact[key] - pre[key]) if pre and impact and None not in (pre[key], impact[key]) else None
    return comparison


@lru_cache(maxsize=64)
def ground_detail(venue: str, era: str = "all") -> dict[str, Any] | None:
    start, end = _ground_seasons(era)
    lowered = venue.strip().lower()
    rows = grounds_list() if era == "all" else grounds_list(era)
    summary = next((g for g in rows if g["venue_canonical"].lower() == lowered), None)
    if summary is None:
        return None
    venue = summary["venue_canonical"]
    summary = dict(summary)
    match_where = f"venue_canonical = ? AND {GROUND_SEASONS}"
    match_params = [venue, start, end]
    f = Filters(ground=venue, season_from=start, season_to=end)
    delivery_where, delivery_params = f.where()
    by_venue, league_rpo = _ground_season_scoring()
    scoring = by_venue.get(venue, {})
    hi = query_one(
        f"""SELECT runs, team, season, match_id FROM (
               SELECT innings1_runs AS runs, innings1_team AS team, season, match_id FROM matches WHERE {match_where}
               UNION ALL
               SELECT innings2_runs, innings2_team, season, match_id FROM matches WHERE {match_where})
           WHERE runs IS NOT NULL ORDER BY runs DESC LIMIT 1""",
        match_params * 2,
    )
    summary["highest_total"] = hi
    season_trend = query(
        f"""
        WITH m AS (
            SELECT season, count(*) AS matches,
                   avg(innings1_runs) FILTER (WHERE result_type <> 'no result') AS first_innings,
                   round(avg(innings2_runs) FILTER (WHERE result_type <> 'no result'), 1) AS avg_second_innings_score,
                   round(100.0 * count(*) FILTER (WHERE winner = innings2_team AND result_type IN ('runs', 'wickets'))
                         / nullif(count(*) FILTER (WHERE result_type IN ('runs', 'wickets')), 0), 1) AS chase_win_pct
            FROM matches WHERE {match_where} GROUP BY season
        ), league AS (
            SELECT season, avg(innings1_runs) FILTER (WHERE result_type <> 'no result') AS first_innings
            FROM matches GROUP BY season
        )
        SELECT m.season, m.matches, round(m.first_innings, 1) AS avg_first_innings_score,
               m.avg_second_innings_score, m.chase_win_pct,
               round(league.first_innings, 1) AS league_avg_first_innings,
               round(m.first_innings - league.first_innings, 1) AS first_innings_vs_league
        FROM m JOIN league USING (season) ORDER BY m.season
        """,
        match_params,
    )
    for row in season_trend:
        season = row["season"]
        point = scoring.get(season, {})
        rates = _ground_rates([point] if point else [])
        row.update(
            run_rate=rates["overall_rpo"], league_rpo=league_rpo.get(season), rpo_vs_league=rates["rpo_vs_league"],
            pace_econ=rnd(point.get("pace_econ")), spin_econ=rnd(point.get("spin_econ")),
            era_tag="Pre-Impact Sub" if season < IMPACT_SUB_START else "Impact Sub Era",
        )
    phase_rows = query(
        f"""
        SELECT phase, innings,
               count(DISTINCT match_id) AS innings_count,
               sum(CAST(is_legal_ball AS INT)) AS balls,
               sum(runs_total) AS runs,
               sum(CAST(is_wicket AS INT)) AS wickets,
               round(6.0 * sum(runs_total) / nullif(sum(CAST(is_legal_ball AS INT)), 0), 2) AS run_rate,
               round(sum(runs_total)::DOUBLE / nullif(count(DISTINCT match_id), 0), 1) AS avg_runs,
               round(sum(CAST(is_wicket AS INT))::DOUBLE / nullif(count(DISTINCT match_id), 0), 2) AS wickets_per_match,
               round(100.0 * sum(CAST(is_four OR is_six AS INT)) / nullif(sum(CAST(is_batter_ball AS INT)), 0), 2) AS boundary_pct,
               round(100.0 * sum(CAST(is_dot AS INT)) / nullif(sum(CAST(is_legal_ball AS INT)), 0), 2) AS dot_pct
        FROM deliveries WHERE {delivery_where}
        GROUP BY phase, innings
        """,
        delivery_params,
    )
    order = {p: i for i, p in enumerate(PHASES)}
    phase_rows.sort(key=lambda r: (order.get(r["phase"], 9), r["innings"]))
    cats = query(
        f"""
        SELECT bowling_category,
               sum(CAST(is_legal_ball AS INT)) AS balls, sum({RUNS_CONCEDED}) AS runs,
               sum(CAST(is_bowler_wicket AS INT)) AS wickets,
               sum(CAST(is_legal_ball AND runs_batter = 0 AS INT)) AS dots,
               sum(CAST(is_four OR is_six AS INT)) AS boundaries
        FROM deliveries WHERE {delivery_where} AND bowling_category IN ('Pace', 'Spin')
        GROUP BY bowling_category ORDER BY bowling_category
        """,
        delivery_params,
    )
    tot_balls = sum(c["balls"] for c in cats) or 0
    tot_wk = sum(c["wickets"] for c in cats) or 0
    pace_vs_spin = []
    for c in cats:
        b = c["balls"]
        pace_vs_spin.append({
            "bowling_category": c["bowling_category"],
            "balls": b,
            "overs": rnd(b // 6 + (b % 6) / 10, 1),
            "runs": c["runs"],
            "wickets": c["wickets"],
            "economy": rnd(6.0 * c["runs"] / b) if b else None,
            "strike_rate": rnd(b / c["wickets"]) if c["wickets"] else None,
            "average": rnd(c["runs"] / c["wickets"]) if c["wickets"] else None,
            "dot_pct": rnd(100.0 * c["dots"] / b) if b else None,
            "boundary_pct": rnd(100.0 * c["boundaries"] / b) if b else None,
            "share_of_overs_pct": rnd(100.0 * b / tot_balls, 1) if tot_balls else None,
            "wicket_share_pct": rnd(100.0 * c["wickets"] / tot_wk, 1) if tot_wk else None,
        })
    min_balls = 100 if summary["matches"] >= 20 else 30
    bsql, bparams = batting_sql(AggSpec(filters=f))
    top_batters = query(
        f"""SELECT p.full_name, p.name, p.batting_hand, t.innings AS matches, t.*
            FROM ({bsql}) t JOIN players p ON p.player_id = t.player_id
            WHERE t.balls >= ? ORDER BY t.runs DESC, t.strike_rate DESC LIMIT 10""",
        bparams + [min_balls],
    )
    wsql, wparams = bowling_sql(AggSpec(filters=f))
    top_bowlers = query(
        f"""SELECT p.full_name, p.name, p.bowling_type, p.bowling_category, t.innings AS matches, t.*
            FROM ({wsql}) t JOIN players p ON p.player_id = t.player_id
            WHERE t.balls >= ? ORDER BY t.wickets DESC, t.economy ASC LIMIT 10""",
        wparams + [min_balls],
    )
    for r in top_batters + top_bowlers:
        r["display_name"] = display_name(r["player_id"], r["full_name"], r["name"])
    for r in top_bowlers:
        r["overs"] = rnd(r["overs"], 1)
    return {
        **summary,
        "ground": summary,
        "summary": summary,
        "min_balls_for_leaders": min_balls,
        "season_trend": season_trend,
        "phase_breakdown": phase_rows,
        "phase_scoring": phase_rows,
        "pace_vs_spin": pace_vs_spin,
        "top_batters": top_batters,
        "top_bowlers": top_bowlers,
        "era_comparison": _ground_era_comparison(venue, scoring),
    }


# --------------------------------------------------------------------------- matchups (historical)


def matchup_history(
    batter_id: str,
    bowler_id: str | None,
    bowling_type: str | None,
    venue: str | None,
    phase: str | None,
    innings: int | None,
) -> dict[str, Any]:
    """Head-to-head numbers for a batter against one bowler or one bowling type."""
    opp = Filters(bowling_type=bowling_type if not bowler_id else None)

    def agg(f: Filters, dims: list[Dim] | None = None, tail: str = "") -> list[dict[str, Any]]:
        spec = AggSpec(filters=f, dims=dims or [], player_id=batter_id, opponent_id=bowler_id, bowler_credit_only=True)
        rows = _rows(batting_sql(spec), tail)
        for r in rows:
            r.pop("player_id", None)
        return rows

    empty = {"innings": 0, "runs": 0, "balls": 0, "dismissals": 0, "fours": 0, "sixes": 0, "dots": 0,
             "average": None, "strike_rate": None, "boundary_pct": None, "dot_pct": None, "balls_per_dismissal": None}
    overall = (agg(opp) or [dict(empty)])[0]
    ctx = replace(opp, ground=venue, phase=phase, innings=innings)
    in_context = (agg(ctx) or [dict(empty)])[0] if ctx != opp else overall
    order = {p: i for i, p in enumerate(PHASES)}
    by_phase = agg(replace(opp, ground=venue, innings=innings), [Dim("phase", "phase")])
    by_phase.sort(key=lambda r: order.get(r["phase"], 9))
    by_ground = agg(replace(opp, phase=phase, innings=innings), [Dim("venue_canonical", "venue_canonical")], "ORDER BY balls DESC LIMIT 12")
    by_innings = agg(replace(opp, ground=venue, phase=phase), [Dim("innings", "innings_num")], "ORDER BY innings_num")
    return {"overall": overall, "in_context": in_context, "by_phase": by_phase, "by_ground": by_ground, "by_innings": by_innings}


@lru_cache(maxsize=1)
def league_batting_baseline() -> dict[str, Any]:
    r = query_one(
        f"""SELECT round(100.0 * sum(runs_batter) / sum(CAST(is_batter_ball AS INT)), 2) AS strike_rate,
                   round(sum(CAST(is_bowler_wicket AND player_out_id = batter_id AS INT))::DOUBLE
                         / sum(CAST(is_batter_ball AS INT)), 4) AS dismissal_prob,
                   round(100.0 * sum(CAST(is_four OR is_six AS INT)) / sum(CAST(is_batter_ball AS INT)), 2) AS boundary_pct,
                   round(100.0 * sum(CAST(is_batter_ball AND runs_batter = 0 AS INT)) / sum(CAST(is_batter_ball AS INT)), 2) AS dot_pct
            FROM deliveries WHERE {STD}"""
    )
    return r or {}


# --------------------------------------------------------------------------- matches


@lru_cache(maxsize=1)
def _all_matches() -> list[dict[str, Any]]:
    rows = query(
        f"""
        WITH chase AS (
            SELECT match_id, max(legal_ball_num) AS legal_balls
            FROM deliveries WHERE {STD} AND innings = 2 GROUP BY match_id
        ), finals AS (
            SELECT season, max(date) AS final_date FROM matches GROUP BY season
        )
        SELECT m.match_id, m.season, m.date, m.venue_canonical, m.city, m.team1, m.team2,
               m.toss_winner, m.toss_decision, m.winner, m.result_type, m.result_margin, m.player_of_match,
               m.innings1_team, m.innings1_runs, m.innings1_wickets,
               m.innings2_team, m.innings2_runs, m.innings2_wickets, m.is_super_over,
               CASE WHEN m.result_type = 'wickets' THEN greatest(120 - c.legal_balls, 0) END AS balls_remaining,
               (m.date = f.final_date) AS is_final
        FROM matches m LEFT JOIN chase c USING (match_id) LEFT JOIN finals f USING (season)
        ORDER BY m.date DESC, m.match_id DESC
        """
    )
    for r in rows:
        r["player_of_match"] = r["player_of_match_display_name"] = match_award_display_name(r["player_of_match"])
        score = None
        if r["result_type"] == "tie" or r["is_super_over"]:
            score = 0.0
        elif r["result_type"] == "runs" and r["result_margin"] is not None:
            score = float(r["result_margin"])
        elif r["result_type"] == "wickets" and r["result_margin"] is not None and r["balls_remaining"] is not None:
            score = float(r["balls_remaining"] + r["result_margin"])
        r["closeness_score"] = score
        r["is_thriller"] = score is not None and score <= 8
        r["tag"] = (
            "Final" if r["is_final"]
            else "Super Over" if r["is_super_over"]
            else "Tie" if r["result_type"] == "tie"
            else "Thriller" if r["is_thriller"]
            else None
        )
    return rows


def recent_matches(limit: int, season: int | None, close_only: bool) -> dict[str, Any]:
    rows = _all_matches()
    if season is not None:
        rows = [r for r in rows if r["season"] == season]
    if close_only:
        rows = [r for r in rows if r["is_thriller"]]
        # rows are already newest-first; a stable sort keeps that order within equal closeness
        rows = sorted(rows, key=lambda r: r["closeness_score"])
    return {"total": len(rows), "matches": [dict(r) for r in rows[:limit]]}


def match_exists(match_id: str) -> bool:
    return query_one("SELECT 1 AS ok FROM matches WHERE match_id = ?", [match_id]) is not None


# --------------------------------------------------------------------------- meta


@lru_cache(maxsize=1)
def meta_filters() -> dict[str, Any]:
    grounds = [g["venue_canonical"] for g in grounds_list()]
    present = {r["bowling_type"] for r in query("SELECT DISTINCT bowling_type FROM deliveries WHERE bowling_type IS NOT NULL")}
    bowling_types = [b for b in BOWLING_TYPES if b in present and b != "Unknown"]
    bowling_types += sorted(present - set(BOWLING_TYPES))
    if "Unknown" in present:
        bowling_types.append("Unknown")
    cats_present = {r["bowling_category"] for r in query("SELECT DISTINCT bowling_category FROM deliveries WHERE bowling_category IS NOT NULL")}
    cats = [c for c in BOWLING_CATEGORIES if c in cats_present]
    seasons = [r["season"] for r in query("SELECT DISTINCT season FROM matches ORDER BY season")]
    teams = [r["team"] for r in query(
        "SELECT DISTINCT team FROM (SELECT team1 AS team FROM matches UNION SELECT team2 FROM matches) WHERE team IS NOT NULL ORDER BY team"
    )]
    return {
        "grounds": grounds,
        "bowling_types": bowling_types,
        "bowling_categories": cats,
        "phases": list(PHASES),
        "seasons": seasons,
        "teams": teams,
        "stages": list(STAGES),
        "batter_hands": list(BATTER_HANDS),
    }
