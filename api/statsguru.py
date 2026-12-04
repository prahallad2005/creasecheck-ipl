"""Delivery filters, innings-level statistics, and bounded result pages for Statsguru."""

from __future__ import annotations

import csv
from io import StringIO
from typing import Any

from models.player_names import display_name

from .db import query, query_one
from .queries import OUT_ANY, BadRequest, Filters, normalize_choice

GROUPS = {
    "batting": ("player", "season", "ground", "opposition", "team", "phase", "over",
                "bowling_type", "stage", "innings", "match_innings"),
    "bowling": ("player", "season", "ground", "opposition", "team", "phase", "over",
                "bowling_type", "stage", "innings", "match_innings"),
    "partnerships": ("pair", "season", "ground", "opposition", "team", "phase", "match_innings"),
    "team": ("team", "season", "ground", "opposition", "phase", "over", "stage", "innings", "match_innings"),
}
DIMENSIONS = {
    "season": "season", "ground": "venue_canonical", "opposition": "opposition",
    "team": "team", "phase": "phase", "over": "over_num + 1",
    "bowling_type": "bowling_type", "stage": "stage", "innings": "innings",
}
METRICS = {
    "batting": ("matches", "innings", "runs", "balls", "dismissals", "not_outs", "average",
                "strike_rate", "fours", "sixes", "fifties", "hundreds", "high_score", "boundaries", "boundary_pct", "dot_pct"),
    "bowling": ("matches", "innings", "balls", "overs", "maidens", "runs_conceded", "wickets", "economy",
                "average", "strike_rate", "three_w", "four_w", "best_figures", "boundaries", "dot_pct", "boundary_pct"),
    "partnerships": ("innings", "runs", "balls", "run_rate", "fours", "sixes", "fifty_plus",
                     "hundred_plus", "highest", "dot_pct", "boundary_pct"),
    "team": ("matches", "innings", "wins", "win_pct", "runs", "balls", "wickets", "avg_total",
             "run_rate", "fours", "sixes", "boundary_pct", "dot_pct", "highest_total", "lowest_total"),
}
MATCH_FIELDS = ("match_id", "date", "season", "stage", "venue_canonical")
MATCH_PLAYER_FIELDS = (*MATCH_FIELDS, "player_id", "player_name", "team", "opposition", "innings")
MATCH_METRICS = {
    "batting": ("runs", "balls", "not_out", "strike_rate", "fours", "sixes", "dot_pct"),
    "bowling": ("overs", "balls", "maidens", "runs_conceded", "wickets", "economy",
                "dots", "fours_conceded", "sixes_conceded"),
}
DEFAULT_SORT = {"batting": "runs", "bowling": "wickets", "partnerships": "runs", "team": "runs"}

PRESETS = [
    {
        "id": "playoff-death-vs-pace", "title": "Death-overs hitters vs pace in playoffs",
        "description": "Batting strike rates against pace in overs 16–20 in the 2018–2026 playoffs.",
        "params": {"stage": "playoffs", "over_from": 16, "over_to": 20, "bowling_category": "Pace",
                   "season_from": 2018, "season_to": 2026, "min_balls": 30, "sort": "strike_rate"},
    },
    {
        "id": "middle-spin-vs-left", "title": "Middle-overs spin against left-handers",
        "description": "Wicket leaders among spinners bowling to left-handers in the middle overs from 2022 to 2026.",
        "params": {"discipline": "bowling", "bowling_category": "Spin", "batter_hand": "Left-hand",
                   "phase": "Middle", "season_from": 2022, "season_to": 2026, "min_balls": 60},
    },
    {
        "id": "impact-era-over-rates", "title": "Over-by-over scoring in the Impact Player era",
        "description": "Compare the run rate in each over across the 2023–2026 seasons.",
        "params": {"discipline": "team", "group_by": "over", "over_from": 1, "over_to": 20,
                   "season_from": 2023, "season_to": 2026, "sort": "key", "order": "asc"},
    },
    {
        "id": "winning-chasers", "title": "Best chasers in IPL wins",
        "description": "Runs scored by batters in successful chases from 2023 to 2026.",
        "params": {"innings": 2, "result": "won", "season_from": 2023, "season_to": 2026, "min_balls": 60},
    },
    {
        "id": "highest-playoff-innings", "title": "Highest individual innings in playoffs and finals",
        "description": "Rank individual scores from all IPL playoffs, including finals.",
        "params": {"group_by": "match_innings", "stage": "playoffs"},
    },
    {
        "id": "top-partnerships", "title": "Best IPL batting partnerships",
        "description": "All-time IPL pairs ranked by runs with at least 200 legal balls together.",
        "params": {"discipline": "partnerships", "group_by": "pair", "min_balls": 200},
    },
    {
        "id": "team-scoring-by-season", "title": "Team scoring by season",
        "description": "How team batting totals and run rates changed from 2008 to 2026.",
        "params": {"discipline": "team", "group_by": "season", "season_from": 2008, "season_to": 2026,
                   "sort": "key", "order": "asc"},
    },
    {
        "id": "chepauk-economy", "title": "Best economy at Chepauk",
        "description": "The most economical bowlers with at least 60 legal deliveries at Chepauk.",
        "params": {"discipline": "bowling", "ground": "M. A. Chidambaram Stadium, Chennai",
                   "min_balls": 60, "sort": "economy", "order": "asc"},
    },
]

AGGREGATES = {
    "batting": """
        count(DISTINCT match_id) AS matches, count(*) AS innings,
        coalesce(sum(runs), 0) AS runs, coalesce(sum(balls), 0) AS balls,
        coalesce(sum(dismissals), 0) AS dismissals, count(*) - coalesce(sum(dismissals), 0) AS not_outs,
        round(sum(runs)::DOUBLE / nullif(sum(dismissals), 0), 2) AS average,
        round(100.0 * sum(runs) / nullif(sum(balls), 0), 2) AS strike_rate,
        coalesce(sum(fours), 0) AS fours, coalesce(sum(sixes), 0) AS sixes,
        count(*) FILTER (WHERE u.runs BETWEEN 50 AND 99) AS fifties,
        count(*) FILTER (WHERE u.runs >= 100) AS hundreds, max(u.runs) AS high_score,
        coalesce(sum(fours + sixes), 0) AS boundaries,
        round(100.0 * sum(fours + sixes) / nullif(sum(balls), 0), 2) AS boundary_pct,
        round(100.0 * sum(dots) / nullif(sum(balls), 0), 2) AS dot_pct
    """,
    "bowling": """
        count(DISTINCT match_id) AS matches, count(*) AS innings, coalesce(sum(balls), 0) AS balls,
        coalesce(sum(balls) // 6 + sum(balls) % 6 / 10.0, 0) AS overs, coalesce(sum(maidens), 0) AS maidens,
        coalesce(sum(runs_conceded), 0) AS runs_conceded, coalesce(sum(wickets), 0) AS wickets,
        round(6.0 * sum(runs_conceded) / nullif(sum(balls), 0), 2) AS economy,
        round(sum(runs_conceded)::DOUBLE / nullif(sum(wickets), 0), 2) AS average,
        round(sum(balls)::DOUBLE / nullif(sum(wickets), 0), 2) AS strike_rate,
        count(*) FILTER (WHERE u.wickets >= 3) AS three_w,
        count(*) FILTER (WHERE u.wickets >= 4) AS four_w,
        first(u.wickets || '/' || u.runs_conceded ORDER BY u.wickets DESC, u.runs_conceded) AS best_figures,
        coalesce(sum(fours + sixes), 0) AS boundaries,
        round(100.0 * sum(dots) / nullif(sum(balls), 0), 2) AS dot_pct,
        round(100.0 * sum(fours + sixes) / nullif(sum(balls), 0), 2) AS boundary_pct
    """,
    "partnerships": """
        count(*) AS innings, coalesce(sum(runs), 0) AS runs, coalesce(sum(balls), 0) AS balls,
        round(6.0 * sum(runs) / nullif(sum(balls), 0), 2) AS run_rate,
        coalesce(sum(fours), 0) AS fours, coalesce(sum(sixes), 0) AS sixes,
        count(*) FILTER (WHERE u.runs >= 50) AS fifty_plus,
        count(*) FILTER (WHERE u.runs >= 100) AS hundred_plus, max(u.runs) AS highest,
        round(100.0 * sum(dots) / nullif(sum(balls), 0), 2) AS dot_pct,
        round(100.0 * sum(fours + sixes) / nullif(sum(balls), 0), 2) AS boundary_pct
    """,
    "team": """
        count(DISTINCT match_id) AS matches, count(*) AS innings, count(*) FILTER (WHERE won) AS wins,
        round(100.0 * wins / nullif(innings, 0), 2) AS win_pct,
        coalesce(sum(runs), 0) AS runs, coalesce(sum(balls), 0) AS balls,
        coalesce(sum(wickets), 0) AS wickets, round(avg(u.runs), 2) AS avg_total,
        round(6.0 * sum(runs) / nullif(sum(balls), 0), 2) AS run_rate,
        coalesce(sum(fours), 0) AS fours, coalesce(sum(sixes), 0) AS sixes,
        round(100.0 * sum(fours + sixes) / nullif(sum(balls), 0), 2) AS boundary_pct,
        round(100.0 * sum(dots) / nullif(sum(balls), 0), 2) AS dot_pct,
        max(u.runs) AS highest_total, min(u.runs) AS lowest_total
    """,
}


def _units(
    discipline: str, group: str | None, filters: Filters, player_id: str | None,
    *, credit_only: bool, vs_bowler_id: str | None, vs_batter_id: str | None,
    left_arm_spin: bool, decided_only: bool,
) -> tuple[str, list[Any]]:
    """Aggregate to one player, pair, or team contribution per innings and split."""
    bowling = discipline == "bowling"
    where, params = filters.where(role="bowling" if bowling else "batting")
    for field, value in (("bowler_id", vs_bowler_id), ("batter_id", vs_batter_id)):
        if value:
            where += f" AND {field} = ?"
            params.append(value)
    if left_arm_spin:
        where += " AND bowling_type IN ('Left-arm Orthodox', 'Left-arm Wrist-spin')"
    if decided_only:
        where += " AND match_id IN (SELECT match_id FROM matches WHERE winner IS NOT NULL)"
    if player_id is not None and discipline != "batting":
        if bowling:
            player_clause = "bowler_id = ?"
        elif discipline == "partnerships":
            player_clause = "? IN (batter_id, non_striker_id)"
        else:
            player_clause = """(match_id, innings) IN (
                SELECT match_id, innings FROM deliveries WHERE NOT is_super_over
                AND ? IN (batter_id, non_striker_id)
            )"""
        where += f" AND {player_clause}"
        params.append(player_id)

    match_detail = group == "match_innings"
    with_stage = match_detail or group == "stage"
    stage = ", coalesce(s.stage, 'League') AS stage" if with_stage else ""
    stage_join = " LEFT JOIN match_stages s USING (match_id)" if with_stage else ""
    team, opposition = ("bowling_team", "batting_team") if bowling else ("batting_team", "bowling_team")
    won = "NOT batting_team_won" if bowling else "batting_team_won"
    ctes = f"""
        WITH source AS NOT MATERIALIZED (SELECT * FROM deliveries WHERE {where}),
        filtered AS NOT MATERIALIZED (
            SELECT d.*, {team} AS team, {opposition} AS opposition, {won} AS won{stage}
            FROM source d{stage_join}
        )
    """
    keys = ["match_id", "innings AS innings_num"]
    if match_detail:
        keys.extend(("date", "season", "stage", "venue_canonical", "team", "opposition", "won"))
    if group in DIMENSIONS:
        keys.append(f"{DIMENSIONS[group]} AS bucket")
    if discipline == "batting":
        # A non-striker dismissal belongs to the player out. Whole-innings rows
        # also include players who reached the crease without facing a delivery.
        slice_fields = ("batter_hand", "phase", "over_from", "over_to")
        partial = group in ("phase", "over") or any(getattr(filters, f) is not None for f in slice_fields)
        out = "is_bowler_wicket AND player_out_id IS NOT NULL" if credit_only else OUT_ANY
        if player_id is not None:
            ctes += ", selected AS NOT MATERIALIZED (SELECT * FROM filtered WHERE ? IN (batter_id, non_striker_id, player_out_id))"
            params.append(player_id)
        second_actor = "NULL"
        if not credit_only:
            same_hand = ""
            if filters.batter_hand is not None:
                same_hand = "AND player_out_id IN (SELECT player_id FROM players WHERE batting_hand = ?)"
                params.append(filters.batter_hand)
            second_actor = f"CASE WHEN ({OUT_ANY}) AND player_out_id <> batter_id {same_hand} THEN player_out_id END"
            if not partial:
                second_actor = f"coalesce({second_actor}, non_striker_id)"
        bat_source = "selected" if player_id is not None else "filtered"
        ctes += f"""
            , actors AS NOT MATERIALIZED (
                SELECT *, unnest([batter_id, {second_actor}]) AS actor_id FROM {bat_source}
            )
        """
        keys.append("actor_id AS player_id")
        actor_where = "actor_id = ?" if player_id is not None else "actor_id IS NOT NULL"
        if player_id is not None:
            params.append(player_id)
        return ctes + f"""
            , units AS (
                SELECT {', '.join(keys)},
                       sum(CASE WHEN actor_id = batter_id THEN runs_batter ELSE 0 END) AS runs,
                       count(*) FILTER (WHERE actor_id = batter_id AND is_batter_ball) AS balls,
                       count(*) FILTER (WHERE actor_id = batter_id AND is_four) AS fours,
                       count(*) FILTER (WHERE actor_id = batter_id AND is_six) AS sixes,
                       count(*) FILTER (WHERE actor_id = batter_id AND is_batter_ball AND runs_batter = 0) AS dots,
                       count(*) FILTER (WHERE actor_id = player_out_id AND ({out})) AS dismissals
                FROM actors WHERE {actor_where} GROUP BY ALL
            )
        """, params

    if bowling:
        keys.append("bowler_id AS player_id")
        over_keys = ", ".join(keys)
        innings_keys = ", ".join(k.rsplit(" AS ", 1)[-1] for k in keys)
        maidens = "balls = 6 AND runs_conceded = 0"
        over_join = ""
        if filters.batter_hand is not None:
            # A wide or no-ball against the other hand still spoils a maiden.
            over_join = """
                LEFT JOIN (
                    SELECT DISTINCT match_id, innings AS innings_num, bowler_id AS player_id, over_num
                    FROM deliveries WHERE NOT is_super_over AND batter_hand IS DISTINCT FROM ? AND runs_conceded <> 0
                ) omitted USING (match_id, innings_num, player_id, over_num)
            """
            maidens += " AND omitted.player_id IS NULL"
            params.append(filters.batter_hand)
        return ctes + f"""
            , bowled_overs AS (
                SELECT {over_keys}, over_num,
                       count(*) FILTER (WHERE is_legal_ball) AS balls,
                       sum(runs_conceded) AS runs_conceded, count(*) FILTER (WHERE is_bowler_wicket) AS wickets,
                       count(*) FILTER (WHERE is_legal_ball AND runs_batter = 0) AS dots,
                       count(*) FILTER (WHERE is_four) AS fours, count(*) FILTER (WHERE is_six) AS sixes
                FROM filtered GROUP BY ALL
            ), units AS (
                SELECT {innings_keys}, sum(balls) AS balls, sum(runs_conceded) AS runs_conceded,
                       sum(wickets) AS wickets, sum(dots) AS dots, sum(fours) AS fours, sum(sixes) AS sixes,
                       count(*) FILTER (WHERE {maidens}) AS maidens
                FROM bowled_overs{over_join} GROUP BY ALL
            )
        """, params

    if discipline == "partnerships":
        keys.extend(("least(batter_id, non_striker_id) AS player1_id",
                     "greatest(batter_id, non_striker_id) AS player2_id"))
    else:
        if not match_detail:
            keys.append("won")
    return ctes + f"""
        , units AS (
            SELECT {', '.join(keys)}, sum(runs_total) AS runs,
                   count(*) FILTER (WHERE is_legal_ball) AS balls,
                   count(*) FILTER (WHERE is_four) AS fours, count(*) FILTER (WHERE is_six) AS sixes,
                   count(*) FILTER (WHERE is_dot) AS dots,
                   count(*) FILTER (WHERE {OUT_ANY}) AS wickets
            FROM filtered GROUP BY ALL
        )
    """, params


def _grouped_rows(discipline: str, group: str) -> tuple[str, tuple[str, ...]]:
    stats = METRICS[discipline]
    aggregates = AGGREGATES[discipline]
    if group == "player":
        sub_label = "p.batting_hand" if discipline == "batting" else "p.bowling_type"
        return f"""
            SELECT a.player_id AS key, coalesce(p.full_name, p.name, a.player_id) AS label,
                   a.player_id, {sub_label} AS sub_label, a.* EXCLUDE (player_id),
                   p.name AS scorecard_name
            FROM (SELECT player_id, {aggregates} FROM units u GROUP BY u.player_id) a
            LEFT JOIN players p USING (player_id)
        """, ("key", "label", "player_id", "sub_label", *stats)
    if group == "pair":
        return f"""
            SELECT player1_id || '|' || player2_id AS key,
                   coalesce(p1.full_name, p1.name, player1_id) || ' & ' ||
                   coalesce(p2.full_name, p2.name, player2_id) AS label, a.*,
                   p1.name AS scorecard_name1, p2.name AS scorecard_name2
            FROM (SELECT player1_id, player2_id, {aggregates} FROM units u GROUP BY 1, 2) a
            LEFT JOIN players p1 ON p1.player_id = a.player1_id
            LEFT JOIN players p2 ON p2.player_id = a.player2_id
        """, ("key", "label", "player1_id", "player2_id", *stats)
    label = {"over": "'Over ' || bucket", "innings": "'Innings ' || bucket"}.get(group, "bucket::VARCHAR")
    pair_fields = ", NULL::VARCHAR AS player1_id, NULL::VARCHAR AS player2_id" if discipline == "partnerships" else ""
    pair_header = ("player1_id", "player2_id") if pair_fields else ()
    return f"""
        SELECT bucket AS key, coalesce({label}, 'Unknown') AS label{pair_fields}, {aggregates}
        FROM units u GROUP BY bucket
    """, ("key", "label", *pair_header, *stats)


def _match_rows(discipline: str) -> tuple[str, tuple[str, ...]]:
    result = "CASE WHEN won THEN 'Won' WHEN NOT won THEN 'Lost' ELSE 'NR/Tie' END AS result"
    match_fields = ", ".join(MATCH_FIELDS)
    if discipline in MATCH_METRICS:
        stats = (
            """runs, balls, dismissals = 0 AS not_out, round(100.0 * runs / nullif(balls, 0), 2) AS strike_rate,
               fours, sixes, round(100.0 * dots / nullif(balls, 0), 2) AS dot_pct"""
            if discipline == "batting" else
            """(balls // 6) + (balls % 6) / 10.0 AS overs, balls, maidens, runs_conceded, wickets,
               round(6.0 * runs_conceded / nullif(balls, 0), 2) AS economy,
               dots, fours AS fours_conceded, sixes AS sixes_conceded"""
        )
        return f"""
            SELECT {match_fields}, player_id, coalesce(p.full_name, p.name, player_id) AS player_name,
                   team, opposition, innings_num AS innings, {stats}, {result}, p.name AS scorecard_name
            FROM units u LEFT JOIN players p USING (player_id)
        """, (*MATCH_PLAYER_FIELDS, *MATCH_METRICS[discipline], "result")
    if discipline == "partnerships":
        label = """coalesce(p1.full_name, p1.name, a.player1_id) || ' & ' ||
                   coalesce(p2.full_name, p2.name, a.player2_id)"""
        return f"""
            SELECT concat_ws('|', match_id, innings_num, a.player1_id, a.player2_id) AS key,
                   {label} AS label, a.*, p1.name AS scorecard_name1, p2.name AS scorecard_name2
            FROM (
                SELECT {match_fields}, team, opposition, innings_num, player1_id, player2_id,
                       {result}, {AGGREGATES[discipline]}
                FROM units u GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11
            ) a LEFT JOIN players p1 ON p1.player_id = a.player1_id
                LEFT JOIN players p2 ON p2.player_id = a.player2_id
        """, ("key", "label", *MATCH_FIELDS, "team", "opposition", "innings_num", "player1_id", "player2_id", "result",
              *METRICS[discipline])
    return f"""
        SELECT concat_ws('|', match_id, innings_num) AS key, team || ' vs ' || opposition AS label,
               {match_fields}, team, opposition, innings_num, {result}, {AGGREGATES[discipline]}
        FROM units u GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11
    """, ("key", "label", *MATCH_FIELDS, "team", "opposition", "innings_num", "result", *METRICS[discipline])


def _chart(discipline: str, group: str, sort: str) -> dict[str, str]:
    default_y = {"batting": "runs", "bowling": "wickets", "partnerships": "runs", "team": "run_rate"}
    y_key = sort if sort in METRICS[discipline] and sort != "best_figures" else default_y[discipline]
    chart_type = "line" if group in ("season", "over") else "bar"
    if group == "match_innings":
        chart_type = "none"
        y_key = DEFAULT_SORT[discipline]
    return {"type": chart_type, "x_key": "label", "y_key": y_key,
            "y_label": y_key.replace("_pct", " %").replace("_", " ").title()}


def run_query(
    filters: Filters, *, discipline: str = "batting", group_by: str | None = None,
    player_id: str | None = None, min_balls: int = 0, min_innings: int = 0, sort: str | None = None,
    order: str = "desc", limit: int = 100, export: bool = False,
    vs_bowler_id: str | None = None, vs_batter_id: str | None = None, left_arm_spin: bool = False,
    min_matches: int = 0, decided_only: bool = False,
) -> dict[str, Any]:
    discipline = normalize_choice(discipline, "discipline", tuple(GROUPS))
    group = GROUPS[discipline][0] if group_by is None else group_by.strip().lower()
    if discipline == "partnerships" and group == "player":
        group = "pair"
    group = normalize_choice(group, f"group_by for {discipline}", GROUPS[discipline])
    order = normalize_choice(order, "order", ("asc", "desc"))
    if min_balls < 0 or min_innings < 0 or min_matches < 0:
        raise BadRequest("Minimum balls, innings and matches must be nonnegative")
    limit = max(1, min(limit, 1000 if export else 250))
    player_id = (player_id.strip() or None) if player_id is not None else None

    match_detail = group == "match_innings"
    rows_sql, fields = _match_rows(discipline) if match_detail else _grouped_rows(discipline, group)
    sort = normalize_choice(sort if sort is not None else DEFAULT_SORT[discipline], "sort", fields)
    # A detail row represents one player's innings even when the ordinal in
    # its output is 2. Apply the threshold to the count, not the ordinal.
    innings_count = "1" if match_detail else "r.innings"
    matches_count = "1" if match_detail else "r.matches" if discipline != "partnerships" else "r.innings"
    tie_break = "match_id, innings, player_id" if match_detail and discipline in MATCH_METRICS else "key"
    ordering = f'"{sort}" {order} NULLS LAST'
    name_join = ""
    name_params = []
    if sort == "best_figures":
        ordering = (f"split_part(best_figures, '/', 1)::INT {order} NULLS LAST, "
                    f"split_part(best_figures, '/', 2)::INT {'asc' if order == 'desc' else 'desc'} NULLS LAST")
    pair_names = discipline == "partnerships" and group in ("pair", "match_innings")
    if sort == "player_name" or (sort == "label" and (group == "player" or pair_names)):
        # Apply the visible name order before the result limit.
        players = query("SELECT player_id, full_name, name FROM players")
        names = {p["player_id"]: display_name(p["player_id"], p["full_name"], p["name"]) for p in players}
        name_join = "CROSS JOIN (SELECT map(?, ?) AS broadcast_names)"
        name_params = [list(names), list(names.values())]
        if pair_names:
            name_order = """coalesce(broadcast_names[r.player1_id], r.player1_id) || ' & ' ||
                            coalesce(broadcast_names[r.player2_id], r.player2_id)"""
        else:
            name_order = f'coalesce(broadcast_names[r.player_id], r."{sort}")'
        ordering = f"({name_order}) {order} NULLS LAST"
    credit_only = filters.vs_bowling or group == "bowling_type" or bool(vs_bowler_id) or left_arm_spin
    split = dict(vs_bowler_id=vs_bowler_id, vs_batter_id=vs_batter_id, left_arm_spin=left_arm_spin, decided_only=decided_only)
    units_sql, params = _units(discipline, group, filters, player_id, credit_only=credit_only, **split)
    rows = query(f"""
        {units_sql}, results AS ({rows_sql})
        SELECT r.*, count(*) OVER () AS total_rows FROM results r {name_join}
        WHERE balls >= ? AND {innings_count} >= ? AND {matches_count} >= ?
        ORDER BY {ordering}, {tie_break} LIMIT ?
    """, [*params, *name_params, min_balls, min_innings, min_matches, limit])
    total_rows = rows[0]["total_rows"] if rows else 0
    for row in rows:
        del row["total_rows"]
        scorecard_name = row.pop("scorecard_name", None)
        scorecard_name1 = row.pop("scorecard_name1", None)
        scorecard_name2 = row.pop("scorecard_name2", None)
        if row.get("player_id"):
            name_field = "player_name" if match_detail else "label"
            row[name_field] = row["display_name"] = display_name(row["player_id"], row[name_field], scorecard_name)
        elif row.get("player1_id") and row.get("player2_id"):
            name1, name2 = row["label"].split(" & ", 1)
            row["label"] = row["display_name"] = " & ".join((
                display_name(row["player1_id"], name1, scorecard_name1),
                display_name(row["player2_id"], name2, scorecard_name2),
            ))

    if export:
        if group in ("player", "pair") or (match_detail and discipline != "team"):
            fields = (*fields, "display_name")
        output = StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
        return {"discipline": discipline, "group_by": group, "csv": output.getvalue()}

    summary_sql, summary_params = _units(discipline, None, filters, player_id, credit_only=credit_only, **split)
    summary = query_one(f"{summary_sql} SELECT {AGGREGATES[discipline]} FROM units u", summary_params)
    response_filters = filters.as_dict() | {"min_balls": min_balls, "min_innings": min_innings}
    response_filters.update({key: value for key, value in (split | {"min_matches": min_matches}).items() if value})
    if player_id is not None:
        response_filters["player_id"] = player_id
    return {
        "discipline": discipline, "group_by": group, "sort": sort, "order": order,
        "filters": response_filters, "total_rows": total_rows, "summary": summary,
        "chart_hint": _chart(discipline, group, sort), "rows": rows,
    }
