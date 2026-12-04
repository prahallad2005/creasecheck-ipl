"""IPL player replacement value, auction prices, and venue-specific squad fit."""

from __future__ import annotations

import json
from copy import deepcopy
from functools import cached_property, lru_cache
from itertools import combinations
from math import comb
from pathlib import Path

import numpy as np
import pandas as pd

from models.common import DEFAULT_DB, DEFAULT_MODEL_DIR, PHASES, ROOT, connect, load_matches, load_players
from models.ipl_2027_rosters import (
    AUCTION_CONTEXT, PLAYING_XI_OVERSEAS_LIMIT, SALARY_CAP_CR, SQUAD_LIMIT, SQUAD_OVERSEAS_LIMIT,
    SQUAD_SEASON, load_rosters, retained_keeper_overrides, retained_teams, retired_player_ids, roster_metadata,
    roster_player_id,
)
from models.player_names import display_name

RECENT = 2023
PRIOR_BALLS = 420.0
SEASON_WEIGHTS = {2023: 0.30, 2024: 0.55, 2025: 0.80, 2026: 1.00}
PRIOR_GRID = (300, 600, 900)
HOLDOUT_SEASONS = (2024, 2025, 2026)
NORMAL_80 = 1.2815515655
LATEST_SEASON = max(SEASON_WEIGHTS)
ACTIVE_FROM = LATEST_SEASON - 2
INACTIVITY = {0: 1.0, 1: 0.58, 2: 0.28}
REPLACEMENT_PERCENTILE = 0.30  # legacy metrics field
# Pooled within each discipline, with percentiles calibrated to the league's WAR mix.
REPLACEMENT_QUANTILES = {"batting": 0.40, "bowling": 0.27}
DEMAND_ELASTICITY = 1.75
AGE_AS_OF = pd.Timestamp("2026-04-01")
PLAYER_META = ROOT / "data" / "raw" / "player_meta.csv"
CURATED_DOBS = {
    "470f446b": "2011-03-27",  # Vaibhav Suryavanshi
    "b2b4f545": "2007-07-16",  # Ayush Mhatre
    "13fc5c6d": "1999-12-15",  # Digvesh Singh Rathi
    "7b679de5": "2006-04-26",  # Kartik Sharma
    "cc61ee8f": "1998-11-08",  # Gurjapneet Singh
    "50c09020": "2002-06-17",  # Ashok Sharma
}
CURVE_AGES = np.arange(19, 41)
PEAK_AGE_RANGES = {"batter": range(26, 31), "pace": range(24, 30), "spin": range(26, 33)}
CAREER_STAGES = ("Ascending", "Prime", "Veteran")
CORE_SLOTS, OVERSEAS_SLOTS, CORE_PURSE = 150, 40, 950.0
FLOOR, TOP_PRICE = 0.30, 24.5
PRICE_KNEE = 18.0
SKILLS = ("pp_bat", "middle_bat", "death_bat", "pp_bowl", "middle_spin", "death_bowl")
GAP_NAMES = (
    "Powerplay Intent Gap", "Middle-Overs Batting Gap", "Death Batting Gap",
    "Powerplay Bowling Gap", "Spin Attack Gap", "Death Bowling Deficit",
)
FIT_NAMES = (
    "powerplay intent", "middle-overs scoring against spin", "death-overs hitting",
    "powerplay bowling", "middle-overs spin control", "death bowling",
)
SKILL_LABELS = (
    "Powerplay Batting", "Middle-Overs Batting", "Death Batting",
    "Powerplay Bowling", "Middle-Overs Spin", "Death Bowling",
)
SKILL_SHORT_LABELS = ("PP Bat", "Middle Bat", "Death Bat", "PP Bowl", "Middle Spin", "Death Bowl")
PHASE_CAPACITY = np.array([340, 180, 210, 340, 230, 270])
DNA_COLUMNS = tuple(f"dna_{skill}" for skill in SKILLS)
STYLE_COLUMNS = (
    "bat_pp_share", "bat_middle_share", "bat_death_share", "bat_boundary_pct", "bat_dot_pct", "bat_strike_rate",
    "bowl_pp_share", "bowl_middle_share", "bowl_death_share", "bowl_dot_pct", "bowl_wicket_rate", "bowl_economy",
    "spin_share",
)
SUMMARY_COLUMNS = (
    "player_id", "full_name", "display_name", "short_name", "country", "is_overseas", "primary_role", "specialty", "archetype",
    "value_tier", "age", "career_stage", "trajectory", "recent_fair_cr", "win_now_fair_cr",
    "recent_war_per_season", "win_now_war", "projected_3yr_war", "last_season", "availability_factor",
    "age_phase", "form_trend", "war_lo", "war_hi", "fair_cr_lo", "fair_cr_hi",
)
AVAILABILITY_COLUMNS = ("retained_2027_team", "in_2027_auction_pool", "is_retired_2027")
APPEARANCES_SQL = """
WITH events AS (
    SELECT match_id, season, date, innings, over_num, ball_in_over, batting_team AS team,
           batter_id AS player_id, 0 AS kind, is_batter_ball::INT AS balls, runs_batter AS runs,
           0 AS wickets
    FROM deliveries WHERE season >= ? AND innings <= 2 AND NOT is_super_over
    UNION ALL
    SELECT match_id, season, date, innings, over_num, ball_in_over, batting_team,
           non_striker_id, 1, 0, 0, 0
    FROM deliveries WHERE season >= ? AND innings <= 2 AND NOT is_super_over
    UNION ALL
    SELECT match_id, season, date, innings, over_num, ball_in_over, bowling_team,
           bowler_id, 2, is_legal_ball::INT, 0, is_bowler_wicket::INT
    FROM deliveries WHERE season >= ? AND innings <= 2 AND NOT is_super_over
)
SELECT match_id, season, date, team, player_id,
       min(over_num * 100 + ball_in_over * 2 + kind) FILTER (WHERE kind < 2) AS batting_entry,
       min(innings * 10000 + over_num * 100 + ball_in_over) AS first_appearance,
       coalesce(sum(balls) FILTER (WHERE kind < 2), 0) AS batting_balls,
       coalesce(sum(balls) FILTER (WHERE kind = 2), 0) AS bowling_balls,
       sum(runs) AS runs, sum(wickets) AS wickets
FROM events WHERE player_id IS NOT NULL AND player_id <> ''
GROUP BY match_id, season, date, team, player_id
"""


def _appearances(db_path, season, *, exact=False):
    from api.db import read_cursor

    condition = "season IN (SELECT unnest(?))" if isinstance(season, list) else "season = ?"
    sql = APPEARANCES_SQL.replace("season >= ?", condition) if exact else APPEARANCES_SQL
    with read_cursor(db_path) as con:
        return con.execute(sql, [season] * 3).df()


def war_highlights(model_dir=DEFAULT_MODEL_DIR):
    path = Path(model_dir) / "ipl_war.parquet"
    return deepcopy(_war_highlights(path, path.stat().st_mtime_ns))


@lru_cache(maxsize=2)
def _war_highlights(path, _modified):
    fields = ["player_id", "full_name", "name", "archetype", "value_tier", "recent_fair_cr",
              "recent_war_per_season", "season_war_json"]
    frame = pd.read_parquet(path, columns=[*fields, "last_season", "recent_balls", "value_score"])
    active = frame[frame.last_season.ge(RECENT)]
    war = active.nlargest(5, "recent_war_per_season")
    value = active[active.recent_balls.ge(120) & active.value_score.gt(0)].copy()
    value["bargain_tier"] = value.value_tier.eq("High-Value Bargain")
    bargains = value.sort_values(["bargain_tier", "value_score", "player_id"], ascending=[False, False, True]).head(5)

    def pack(rows):
        packed = json.loads(rows[fields].to_json(orient="records"))
        for row in packed:
            row["display_name"] = display_name(row["player_id"], row["full_name"], row.pop("name"))
            row["season_war_series"] = json.loads(row.pop("season_war_json") or "[]")[-3:]
        return packed

    return {"top_war": pack(war), "bargains": pack(bargains)}


def _is_spin(series):
    return series.str.contains("spin|orthodox", case=False, na=False)


def _roles(players):
    """Use recent workload where available, with career workload for historical players."""
    use_recent = players.recent_batting_balls + players.recent_bowling_balls > 0
    bat = players.recent_batting_balls.where(use_recent, players.batting_balls)
    bowl = players.recent_bowling_balls.where(use_recent, players.bowling_balls)
    secondary = np.minimum(bat, bowl)
    allrounder = (secondary >= 100) & (secondary >= 0.18 * (bat + bowl))
    return np.select(
        [allrounder, (bowl > bat) | ((bat + bowl == 0) & players.playing_role.str.lower().eq("bowler"))],
        ["All-Rounder", "Bowler"], default="Batter",
    )


def _lineup_role(player):
    role = player["primary_role"]
    position = player["batting_position"]
    # Workload-based WAR roles can label a bowling all-rounder a Bowler even
    # when their recorded batting deployment makes them part of the depth.
    if (role == "Bowler" and "allrounder" in str(player["playing_role"]).casefold()
            and 1 <= position <= 8 and player["recent_batting_balls"] >= 60):
        return "All-Rounder"
    return role


def _natural_batting_position(player):
    role = _lineup_role(player)
    slot = player["batting_position"]
    if not pd.notna(slot) or slot < 1:
        slot = 2 if player["archetype"] == "Powerplay Enforcer" else {"Batter": 5, "All-Rounder": 7, "Bowler": 11}[role]
    return max(8, slot) if role == "Bowler" else slot


def _sort_batting_order(players, rows):
    return sorted(players, key=lambda pid: (
        _lineup_role(rows[pid]) == "Bowler", _natural_batting_position(rows[pid]), -rows[pid]["recent_batting_war"],
    ))


def _with_role(frame, role):
    if not role:
        return frame
    key = role.lower().strip().replace("-", "").replace(" ", "")
    roles = {"batter": "Batter", "batting": "Batter", "bowler": "Bowler", "bowling": "Bowler",
             "allrounder": "All-Rounder", "allrounders": "All-Rounder"}
    if key not in roles:
        raise ValueError("role must be Batter, Bowler or All-Rounder")
    return frame[frame.primary_role == roles[key]]


def _qualified_active(frame):
    return (frame.last_season >= ACTIVE_FROM) & (frame.recent_balls >= 120)


def _display_names(war):
    war["display_name"] = [display_name(pid, full, name)
                           for pid, full, name in zip(war.player_id, war.full_name, war.name)]
    preferred_short = {"9418198b": "Prabhsimran"}
    used, names = set(v.casefold() for v in preferred_short.values()), dict(preferred_short)
    for row in war.sort_values(["matches", "player_id"], ascending=[False, True]).itertuples():
        if row.player_id in names:
            continue
        parts = str(row.display_name or "").split() or [row.player_id]
        first, last = parts[0], parts[-1]
        if len(parts) == 1 or (first.isupper() and len(first) <= 3):
            label = row.display_name or row.player_id
        else:
            label = f"{first[0]}. {last}"
        broadcast = f"{first} {last[0]}."
        candidates = (label, row.display_name, broadcast if len(label) > 14 else first, first, last)
        short = next((name for name in candidates if name and len(name) <= 14 and name.casefold() not in used), None)
        if short is None:
            suffix = 2
            short = first[:14]
            while short.casefold() in used:
                token = f" {suffix}"
                short = first[:14 - len(token)].rstrip() + token
                suffix += 1
        used.add(short.casefold())
        names[row.player_id] = short
    war["short_name"] = war.player_id.map(names)


def _replacement_level(rows, kind, as_of):
    eligible = rows.season.between(as_of - 3, as_of) & rows.balls.ge(30 if kind == "batting" else 60)
    pool = rows.loc[eligible].groupby("player_id")[["balls", "raa"]].sum()
    return float((pool.raa / pool.balls).quantile(REPLACEMENT_QUANTILES[kind])) if len(pool) else 0.0


def _discipline_war(war, rows, kind, runs_per_win, active_runs_per_win, as_of):
    rows = rows.rename(columns={f"{kind}_raa": "raa"}).copy()
    level = _replacement_level(rows, kind, as_of)
    war[f"{kind}_replacement_raa_per_ball"] = level
    war[f"{kind}_rar"] = war[f"{kind}_raa"] - level * war[f"{kind}_balls"]
    war[f"{kind}_war"] = war[f"{kind}_rar"] / runs_per_win
    rows["war"] = (rows.raa - level * rows.balls) / active_runs_per_win
    war[f"recent_{kind}_war"] = war.player_id.map(
        rows.loc[rows.season.ge(as_of - 3)].groupby("player_id").war.sum()
    ).fillna(0)
    return rows, level


def _history_estimate(rows, profiles, kind, as_of):
    """Recent per-ball skill and conditional workload use separate exposure windows."""
    history = rows.loc[rows.season.le(as_of) & rows.balls.gt(0)].copy()
    history["debut"] = history.groupby("player_id").season.transform("min")
    recent = history[history.season.ge(as_of - 3)].copy()
    weights = np.array(list(SEASON_WEIGHTS.values()))
    recent["weight"] = weights[(recent.season - (as_of - 3)).to_numpy(dtype=int)]
    recent["weighted_balls"] = recent.balls * recent.weight
    recent["weighted_raa"] = recent.raa * recent.weight

    totals = recent.groupby("player_id").agg(
        sample=("weighted_balls", "sum"), raa=("weighted_raa", "sum"),
        seasons=("season", "size"), last=("season", "max"),
    ).reindex(profiles.index).fillna(0)
    career_balls = rows.loc[rows.season.le(as_of)].groupby("player_id").balls.sum()
    debutant = totals.seasons.le(1) | career_balls.reindex(totals.index).fillna(0).lt(200)
    peers = recent.join(profiles.rename("peer"), on="player_id")
    # Include all entrants, irrespective of whether they ever returned for a second season.
    starts = peers[peers.season.eq(peers.debut)]
    established = peers[peers.season.gt(peers.debut)]
    prior = pd.Series(0.0, index=totals.index)
    for mask, group in ((debutant, starts), (~debutant, established)):
        group_totals = group.groupby("peer")[["weighted_raa", "weighted_balls"]].sum()
        overall_rate = group.weighted_raa.sum() / max(group.weighted_balls.sum(), 1)
        rates = (group_totals.weighted_raa + 300 * overall_rate) / (group_totals.weighted_balls + 300)
        prior.loc[mask] = profiles[mask].map(rates).fillna(overall_rate)
    totals["prior"] = prior
    totals["observed"] = totals.raa.div(totals["sample"].where(totals["sample"].gt(0))).fillna(prior)

    volume = recent[recent.season.ge(as_of - 2)].join(profiles.rename("peer"), on="player_id")
    # Soften the influence of a low-volume year using that player's prior seasons.
    prior_median = volume.groupby("player_id").balls.transform("median")
    volume["conditional_balls"] = np.maximum(volume.balls, .5 * prior_median)
    volume["weighted_workload"] = volume.conditional_balls * volume.weight
    typical = volume.groupby("peer").balls.median()
    samples = volume.groupby("player_id").agg(
        workload=("weighted_workload", "sum"), weight=("weight", "sum"), n=("season", "size"),
    ).reindex(profiles.index).fillna(0)
    workload = samples.workload / samples.weight.clip(lower=1e-9)
    peer_workload = profiles.map(typical).fillna(0)
    totals["workload"] = workload.where(samples.n.ge(2), .85 * workload + .15 * peer_workload).where(samples.n.gt(0), 0)
    volume["volume_error_sq"] = (volume.balls - volume.player_id.map(totals.workload)) ** 2
    variance = volume.groupby("player_id").volume_error_sq.sum().reindex(totals.index).fillna(0)
    totals["workload_var"] = (variance + (.30 * totals.workload) ** 2) / samples.n.add(1)

    latest = recent.loc[recent.season.eq(as_of)].set_index("player_id")
    previous = recent.loc[recent.season.lt(as_of)].groupby("player_id")[["weighted_raa", "weighted_balls"]].sum()
    totals["latest_balls"] = latest.balls.reindex(totals.index).fillna(0)
    totals["latest_raa"] = latest.raa.reindex(totals.index).fillna(0)
    totals["previous_balls"] = previous.weighted_balls.reindex(totals.index).fillna(0)
    totals["previous_raa"] = previous.weighted_raa.reindex(totals.index).fillna(0)
    return totals


def _prior_profiles(war, data, as_of):
    batting = data["batting_season"]
    bowling = data["bowling_season"]
    counts = []
    for rows in (batting, bowling):
        counts.append(war.player_id.map(
            rows.loc[rows.season.between(as_of - 3, as_of)].groupby("player_id").balls.sum()
        ).fillna(0))
    roles = _roles(war.assign(recent_batting_balls=counts[0], recent_bowling_balls=counts[1],
                              batting_balls=counts[0], bowling_balls=counts[1]))
    return pd.Series(roles, index=war.player_id)


def _posterior(history, k):
    sample = history["sample"]
    return (history.raa + k * history.prior) / (sample + k)


def _skill_backtest(war, data):
    backtest, snapshots = {}, {}
    for kind in ("batting", "bowling"):
        rows = data[f"{kind}_season"].rename(columns={f"{kind}_raa": "raa"})
        snapshots[kind] = {}
        for year in HOLDOUT_SEASONS:
            profiles = _prior_profiles(war, data, year - 1)
            snapshots[kind][year] = _history_estimate(rows, profiles, kind, year - 1)
        grid = {}
        for k in PRIOR_GRID:
            reports, errors, counts = {}, [], []
            for year, history in snapshots[kind].items():
                actual = rows.loc[rows.season.eq(year) & rows.balls.ge(30 if kind == "batting" else 60)]
                actual = actual.set_index("player_id").join(history[["sample"]])
                actual = actual.loc[actual["sample"].gt(0)]
                observed = actual.raa / actual.balls
                estimate = _posterior(history, k).reindex(actual.index)
                mae = float((estimate - observed).abs().mean())
                rank = float(estimate.rank().corr(observed.rank()))
                reports[str(year)] = {"mae": round(mae, 6), "spearman": round(rank, 6), "players": len(actual)}
                errors.append(mae)
                counts.append(len(actual))
            grid[str(k)] = {
                "mae": round(float(np.average(errors, weights=counts)), 6),
                "spearman": round(float(np.average([item["spearman"] for item in reports.values()], weights=counts)), 6),
                "seasons": reports,
            }
        best = min(PRIOR_GRID, key=lambda k: (grid[str(k)]["mae"], -grid[str(k)]["spearman"]))
        backtest[kind] = {"selected_k": best, "grid": grid}
    return backtest, snapshots


def _player_dobs(players, path):
    curated = pd.to_datetime(players.player_id.map(CURATED_DOBS))
    try:
        meta = pd.read_csv(path, usecols=["cricsheet_id", "cricinfo_id", "dob"], dtype="string")
    except FileNotFoundError:
        return curated
    meta["dob"] = pd.to_datetime(meta.dob.str.strip(), format="%Y-%m-%d", errors="coerce")
    meta = meta.dropna(subset=["dob"])
    matches = []
    for id_column, player_ids in (("cricsheet_id", players.player_id), ("cricinfo_id", players.cricinfo_id)):
        keys = meta[id_column].str.strip().replace("", pd.NA)
        lookup = meta.assign(key=keys).dropna(subset=["key"]).drop_duplicates("key").set_index("key").dob
        matches.append(player_ids.astype("string").str.strip().map(lookup))
    return matches[0].fillna(matches[1]).fillna(curated)


def _aging_deltas(rows, birth_year, raa_column, as_of=LATEST_SEASON):
    """Estimate within-player rate changes and first-year selection by age."""
    valid = (rows.balls > 0) & rows.season.between(2008, as_of)
    rows = rows.loc[valid, ["player_id", "season", "balls", raa_column]].sort_values("season")
    rows["age"] = rows.season - rows.player_id.map(birth_year)
    rows["rate"] = rows[raa_column] / rows.balls
    following = rows.groupby("player_id")[["season", "balls", "rate"]].shift(-1)
    rows["returns"] = following.season.eq(rows.season + 1)
    rows["pair_balls"] = np.minimum(rows.balls, following.balls)
    rows["weighted_delta"] = rows.pair_balls * (following.rate - rows.rate)
    rows = rows[rows.age.between(CURVE_AGES[0], CURVE_AGES[-1] - 1)]
    pairs = rows[rows.returns]
    deltas = pairs.groupby("age")[["pair_balls", "weighted_delta", "balls", raa_column]].sum()

    # Compare returning players' first-year rate with everyone who could have returned.
    # This estimates selection on observed performance. Attrition can still affect the fit.
    available = rows[rows.season < as_of].groupby("age")[["balls", raa_column]].sum()
    selection = deltas[raa_column] / deltas.balls - available[raa_column] / available.balls
    deltas["rate_delta"] = deltas.weighted_delta / deltas.pair_balls + selection.reindex(deltas.index)
    return deltas.dropna(subset=["rate_delta"])


def _age_distance(ages, peak):
    return np.stack([np.maximum(peak - ages, 0), np.maximum(ages - peak, 0)], axis=-1) ** 2 / 10


def _fit_age_curve(deltas, peak_range):
    """Fit two joined quadratics with a shared peak and separate growth and decline."""
    if len(deltas) < 2:
        return None
    ages = deltas.index.to_numpy()
    weights = deltas.pair_balls.to_numpy() / deltas.pair_balls.sum()
    changes = deltas.rate_delta.to_numpy()
    ridge = 0.12
    prior_curvature = np.array([0.025, 0.035])
    fits = []
    for peak in peak_range:
        design = _age_distance(ages, peak) - _age_distance(ages + 1, peak)
        # Integer-age transitions lie on one side of the peak, so each leg fits independently.
        curvature = (design.T @ (weights * changes) + ridge * prior_curvature) / (
            weights @ (design ** 2) + ridge
        )
        curvature = np.maximum(curvature, 0.007)
        error = weights @ (design @ curvature - changes) ** 2 + ridge * sum((curvature - prior_curvature) ** 2)
        fits.append((error, peak, curvature))
    _, peak, curvature = min(fits, key=lambda fit: fit[0])
    return peak, curvature


def _age_performance(ages, fit):
    if fit is None:
        return np.ones_like(ages, dtype=float)
    peak, curvature = fit
    loss = _age_distance(np.clip(ages, CURVE_AGES[0], CURVE_AGES[-1]), peak) @ curvature
    return np.exp(-0.76 * loss)


def _age_survival(appearances, birth_year, player_ids, as_of):
    """Probability of playing next year, from everyone who played this year."""
    rows = appearances[appearances.player_id.isin(player_ids)].sort_values("season")
    following = rows.groupby("player_id").season.shift(-1)
    returned = following.eq(rows.season + 1).to_numpy()
    age = (rows.season - rows.player_id.map(birth_year)).to_numpy(dtype=float)
    qualified = rows.season.between(2008, as_of - 1).to_numpy()
    weights = np.nan_to_num(np.maximum(0, 1 - np.abs(age[qualified, None] - CURVE_AGES) / 3))
    base = returned[qualified].mean() if qualified.any() else 0.7
    rate = (weights.T @ returned[qualified] + 12 * base) / (weights.sum(axis=0) + 12)
    return rate, base


def _aging_models(data, dob, groups, as_of):
    birth_year = dob.dt.year
    appearances = pd.concat([
        data[kind][["player_id", "season"]] for kind in ("batting_season", "bowling_season")
    ]).drop_duplicates()
    appearances = appearances[appearances.season.le(as_of)]
    fits, survival, return_base = {}, {}, {}
    for group, peak_range in PEAK_AGE_RANGES.items():
        kind = "batting" if group == "batter" else "bowling"
        rows = data[f"{kind}_season"]
        if kind == "bowling":
            rows = rows[rows.bowling_category.str.lower().eq(group)]
        fits[group] = _fit_age_curve(_aging_deltas(rows, birth_year, f"{kind}_raa", as_of), peak_range)
        ids = groups.index[groups.eq(group)]
        survival[group], return_base[group] = _age_survival(appearances, birth_year, ids, as_of)
    gap_rows = appearances.sort_values("season")
    gaps = gap_rows.groupby("player_id").season.shift(-1) - gap_rows.season
    # Chance of resuming after one or two missed seasons, among all players eligible to do so.
    reentry = {0: 1.0}
    for gap in (1, 2):
        eligible = gap_rows.season.le(as_of - gap - 1) & (gaps.gt(gap) | gaps.isna())
        reentry[gap] = float(gaps.loc[eligible].eq(gap + 1).mean()) if eligible.any() else 0.0
    return fits, survival, return_base, reentry


def _forecast_context(war, data, dob, bowling_category, profiles, as_of):
    bowling_led = profiles.eq("Bowler")
    bowling = data["bowling_season"]
    batting = data["batting_season"]
    recent_volumes = []
    for rows in (batting, bowling):
        recent_volumes.append(rows.loc[rows.season.between(as_of - 3, as_of)].groupby("player_id").balls.sum())
    bowling_led |= profiles.eq("All-Rounder") & recent_volumes[1].reindex(
        war.player_id, fill_value=0
    ).ge(recent_volumes[0].reindex(war.player_id, fill_value=0))
    groups = pd.Series(
        np.where(bowling_led, np.where(bowling_category.reindex(war.player_id).str.lower().eq("spin"),
                                      "spin", "pace"), "batter"), index=war.player_id,
    )
    fits, survival, return_base, reentry = _aging_models(data, dob, groups, as_of)
    age = (AGE_AS_OF.replace(year=as_of) - war.player_id.map(dob)).dt.days / 365.2425
    future = np.arange(1, 4)
    rates = np.ones((len(war), 3))
    probabilities = np.empty_like(rates)
    for group, fit in fits.items():
        mask = groups.eq(group).to_numpy()
        current = age[mask].to_numpy()[:, None]
        ages = current + future
        rates[mask] = np.where(np.isfinite(current),
                               _age_performance(ages, fit) / _age_performance(current, fit), 1.0)
        probabilities[mask] = np.where(np.isfinite(current),
                                       np.interp(ages - 1, CURVE_AGES, survival[group]), return_base[group])
    last = pd.concat([
        data[kind].loc[data[kind].season.le(as_of)].groupby("player_id").season.max()
        for kind in ("batting_season", "bowling_season")
    ], axis=1).max(axis=1)
    gap = as_of - war.player_id.map(last)
    # For players who missed a season, the first step is an observed reentry rate.
    probabilities[:, 0] = np.where(gap.eq(0), probabilities[:, 0], gap.map(reentry).fillna(0))
    returns = probabilities.cumprod(axis=1)
    curves = {
        "ages": CURVE_AGES.tolist(),
        **{group: _age_performance(CURVE_AGES, fit).round(5).tolist() for group, fit in fits.items()},
        "peak_ages": {group: fit[0] if fit is not None else None for group, fit in fits.items()},
        "return_probabilities": {group: values.round(5).tolist() for group, values in survival.items()},
        "method": "Weighted consecutive-season IPL rate changes and historical age-specific return rates.",
    }
    return age, rates, returns, curves


def _forecast_parts(war, histories, levels, ks, runs_per_win):
    expected, conditional_var, raw, prior = np.zeros((4, len(war)))
    for kind, history in histories.items():
        k = ks[kind]
        level = levels[kind]
        workload = history.workload.to_numpy()
        posterior = _posterior(history, k).to_numpy()
        run_value = (posterior - level) / runs_per_win
        conditional = run_value * workload
        # Estimate rate error from seasonal holdout MAE and future workload dispersion.
        rate_se = ks[f"{kind}_mae"] * np.sqrt(2) * np.sqrt((k + 400) / (k + history["sample"].to_numpy()))
        conditional_var += ((rate_se * workload / runs_per_win) ** 2
                            + run_value ** 2 * history.workload_var.to_numpy())
        expected += conditional
        raw += (history.observed.to_numpy() - level) * workload / runs_per_win
        prior += (history.prior.to_numpy() - level) * workload / runs_per_win
    return expected, conditional_var, raw, prior


def _interval_sd(expected, variance, rates, returns):
    """Nested annual return indicators share covariance across forecast years."""
    means = expected[:, None] * rates
    covariance = np.minimum(returns[:, :, None], returns[:, None, :]) - returns[:, :, None] * returns[:, None, :]
    survival_var = (means[:, :, None] * means[:, None, :] * covariance).sum(axis=(1, 2))
    both_play = np.minimum(returns[:, :, None], returns[:, None, :])
    skill_and_workload_var = variance * (rates[:, :, None] * rates[:, None, :] * both_play).sum(axis=(1, 2))
    return np.sqrt(np.maximum(0, survival_var + skill_and_workload_var)) / rates.shape[1]


def _forecast(war, data, dob, bowling_category, backtest, snapshots, runs_per_win, as_of):
    ks = {kind: report["selected_k"] for kind, report in backtest.items()}
    ks.update({f"{kind}_mae": report["grid"][str(ks[kind])]["mae"] for kind, report in backtest.items()})
    rows = {kind: data[f"{kind}_season"].rename(columns={f"{kind}_raa": "raa"}) for kind in ("batting", "bowling")}
    coverage = {}
    residuals = []
    for year in HOLDOUT_SEASONS:
        profile = _prior_profiles(war, data, year - 1)
        _, rates, returns, _ = _forecast_context(war, data, dob, bowling_category, profile, year - 1)
        # Select k and estimate rate error only from folds whose outcomes were already available.
        historical_ks = {}
        for kind, report in backtest.items():
            past = [str(previous) for previous in HOLDOUT_SEASONS if previous < year]
            k = min(PRIOR_GRID, key=lambda candidate: sum(
                report["grid"][str(candidate)]["seasons"][fold]["mae"] for fold in past
            )) if past else 600
            prior_folds = [report["grid"][str(k)]["seasons"][fold]["mae"] for fold in past]
            if prior_folds:
                rate_mae = float(np.mean(prior_folds))
            else:
                training = rows[kind].loc[rows[kind].season.between(year - 4, year - 1) & rows[kind].balls.ge(60)]
                rate = training.raa / training.balls
                rate_mae = float((rate - rate.median()).abs().median())
            historical_ks.update({kind: k, f"{kind}_mae": rate_mae})
        histories = {kind: snapshots[kind][year] for kind in rows}
        levels = {kind: _replacement_level(table, kind, year - 1) for kind, table in rows.items()}
        expected, variance, _, _ = _forecast_parts(war, histories, levels, historical_ks, runs_per_win)
        mean = expected * rates[:, 0] * returns[:, 0]
        sd = _interval_sd(expected, variance, rates[:, :1], returns[:, :1])
        actual = np.zeros(len(war))
        for kind, table in rows.items():
            observed = table.loc[table.season.eq(year)].set_index("player_id")
            actual += war.player_id.map(
                (observed.raa - levels[kind] * observed.balls) / runs_per_win
            ).fillna(0).to_numpy()
        test = (sum(history["sample"].to_numpy() for history in histories.values()) >= 120) & (sd > 0)
        scores = np.abs(actual[test] - mean[test]) / sd[test]
        # Residual calibration uses earlier holdouts only and includes players who failed to return.
        multiplier = float(np.quantile(np.concatenate(residuals), .8)) if residuals else NORMAL_80
        coverage[str(year)] = {"coverage": round(float((scores <= multiplier).mean()), 4), "players": int(test.sum())}
        residuals.append(scores)
    coverage["pooled"] = round(sum(fold["coverage"] * fold["players"] for fold in coverage.values()) /
                               sum(fold["players"] for fold in coverage.values()), 4)
    coverage["interval_multiplier"] = float(np.quantile(np.concatenate(residuals), .8))
    backtest["interval_80"] = coverage

    profiles = war.set_index("player_id").primary_role
    histories = {kind: _history_estimate(table, profiles, kind, as_of) for kind, table in rows.items()}
    levels = {kind: _replacement_level(table, kind, as_of) for kind, table in rows.items()}
    age, rates, returns, curves = _forecast_context(war, data, dob, bowling_category, profiles, as_of)
    expected, variance, raw, prior = _forecast_parts(war, histories, levels, ks, runs_per_win)
    factors = rates * returns
    annual = expected[:, None] * factors
    war["win_now_war"] = war["recent_war_per_season"] = annual[:, 0]
    war["projected_3yr_war"] = annual.sum(axis=1)
    war["age_curve_multiplier"] = np.divide(factors.mean(axis=1), factors[:, 0],
                                           out=np.ones(len(war)), where=factors[:, 0] > 0)
    war["availability_factor"] = returns[:, 0]
    war["raw_recent_war_per_season"] = raw * factors[:, 0]
    war["prior_war_per_season"] = prior * factors[:, 0]
    war["age"] = age.round(1)
    war["career_stage"] = np.select(
        [war.age.lt(25), war.age.le(31), war.age.gt(31)], CAREER_STAGES, default="Unknown",
    )
    war["age_phase"] = np.select(
        [age.lt(24), age.lt(32), age.lt(36), age.ge(36)],
        ["Rising", "Prime", "Veteran", "Late Career"], default="Unknown",
    )
    spread = coverage["interval_multiplier"] * _interval_sd(expected, variance, rates, returns)
    war["war_lo"] = annual.mean(axis=1) - spread
    war["war_hi"] = annual.mean(axis=1) + spread

    for kind, history in histories.items():
        war[f"{kind}_posterior_raa_per_ball"] = _posterior(history, ks[kind]).to_numpy()
        war[f"{kind}_posterior_war_per_100"] = 100 * (war[f"{kind}_posterior_raa_per_ball"] - levels[kind]) / runs_per_win
        war[f"{kind}_expected_balls"] = history.workload.to_numpy()
        war[f"{kind}_year1_war"] = (war[f"{kind}_posterior_war_per_100"] / 100 *
                                   history.workload.to_numpy() * factors[:, 0])
    war["bat_weighted_balls"] = histories["batting"]["sample"].to_numpy()
    war["bowl_weighted_balls"] = histories["bowling"]["sample"].to_numpy()
    war["weighted_recent_balls"] = war.bat_weighted_balls + war.bowl_weighted_balls
    latest = sum(history.latest_balls.to_numpy() for history in histories.values())
    previous = sum(history.previous_balls.to_numpy() for history in histories.values())
    delta, uncertainty_sq = np.zeros((2, len(war)))
    for kind, history in histories.items():
        n, before = history.latest_balls.to_numpy(), history.previous_balls.to_numpy()
        current_rate = history.latest_raa.to_numpy() / np.maximum(n, 1)
        before_rate = np.divide(history.previous_raa.to_numpy(), before, out=current_rate.copy(), where=before > 0)
        weight = n / np.maximum(latest, 1)
        delta += weight * (current_rate - before_rate)
        event_sd = ks[f"{kind}_mae"] * np.sqrt(300)
        uncertainty_sq += (weight * event_sd) ** 2 * (1 / np.maximum(n, 1) + 1 / np.maximum(before, 1))
    trend_gate = (latest >= 120) & (previous > 0)
    threshold = NORMAL_80 * np.sqrt(uncertainty_sq)
    war["latest_season_balls"] = latest.astype(int)
    war["form_rate_delta"] = delta
    war["form_trend"] = np.select([trend_gate & (delta > threshold), trend_gate & (delta < -threshold)],
                                 ["Hot", "Cold"], default="Steady")
    war["trajectory"] = war.form_trend
    workload = war.batting_expected_balls + war.bowling_expected_balls
    war["annual_forecast_json"] = [
        json.dumps([{"season": int(as_of + offset), "expected_war": round(float(value), 5),
                     "return_probability": round(float(probability), 5),
                     "expected_balls_if_returning": round(float(balls), 2)}
                    for offset, value, probability in zip((1, 2, 3), values, probs)], separators=(",", ":"))
        for values, probs, balls in zip(annual, returns, workload)
    ]
    return curves


def _price_curve(raw):
    span = TOP_PRICE - PRICE_KNEE
    return np.where(raw <= PRICE_KNEE, raw, PRICE_KNEE - span * np.expm1(-np.maximum(raw - PRICE_KNEE, 0) / span))


def _market_prices(frame, war_column):
    """Clear a league-wide core rotation market under a common price curve."""
    demand = (frame[war_column].clip(lower=0) + 0.25) ** DEMAND_ELASTICITY
    eligible = frame[_qualified_active(frame)].assign(demand=demand)
    eligible = eligible.sort_values(["demand", "player_id"], ascending=[False, True])
    overseas = eligible[eligible.is_overseas].head(OVERSEAS_SLOTS)
    core = pd.concat([eligible[~eligible.is_overseas], overseas]).nlargest(CORE_SLOTS, "demand")
    if core.empty:
        return pd.Series(FLOOR, index=frame.index), 0.0, 0, 0.0
    target = min(CORE_PURSE, len(core) * (TOP_PRICE - 1e-6))
    lo, hi = 0.0, TOP_PRICE / max(float(core.demand.min()), 1e-6)
    while _price_curve(FLOOR + hi * core.demand).sum() < target:
        hi *= 2
    for _ in range(42):
        scale = (lo + hi) / 2
        total = _price_curve(FLOOR + scale * core.demand).sum()
        if total < target:
            lo = scale
        else:
            hi = scale
    prices = pd.Series(_price_curve(FLOOR + scale * demand), index=frame.index)
    noncore = ~prices.index.isin(core.index)
    marginal = max(float(prices.loc[core.index].min()) - FLOOR, 1e-9)
    outside_value = prices.loc[noncore] - FLOOR
    prices.loc[noncore] = (
        FLOOR - marginal * np.expm1(-outside_value / marginal) * (frame.loc[noncore, war_column].clip(0, .75) / .75)
    )
    if war_column != "war_per_season":
        discount = (LATEST_SEASON - frame.last_season).map(INACTIVITY).fillna(0)
        prices.loc[noncore] = FLOOR + (prices.loc[noncore] - FLOOR) * discount[noncore]
    return prices.round(4), round(float(prices.loc[core.index].sum()), 4), int(core.is_overseas.sum()), scale


def _win_calibration(db_path, model_dir):
    """Measure a half-win swing about 50% at the death and at innings break."""
    from models.win_probability import WinProbabilityModel

    model = WinProbabilityModel.load(model_dir)
    matches = load_matches(db_path)
    matches = matches[(matches.season >= RECENT) & matches.result_type.isin(["runs", "wickets"])]
    venues = matches.venue_canonical.value_counts()
    slopes = []
    for venue, games in venues.items():
        context = model._live_venue(venue)
        target = int(round(context[1])) + 1
        scores = np.arange(max(0, target - 90), target + 35)
        for innings, balls_left, wickets in ((1, 0, 6), (2, 21, 5)):
            probabilities = model.batting_win_prob(
                innings, np.full(len(scores), balls_left), scores, wickets, *context,
                target=target if innings == 2 else None,
            )
            center = int(np.argmin(abs(probabilities - 0.5)))
            if 5 <= center < len(scores) - 5:
                slopes.append((innings, games, (probabilities[center + 5] - probabilities[center - 5]) / 10))
    slopes = np.asarray(slopes)
    rates = {}
    for innings in (1, 2):
        rows = slopes[slopes[:, 0] == innings]
        rates[innings] = float(0.5 / np.average(rows[:, 2], weights=rows[:, 1]))
    return rates[2], rates[1], int(matches.shape[0])


def _skill_profiles(db_path, players):
    """Context-center phase scoring and wicket rates, then shrink sparse splits."""
    with connect(db_path) as con:
        splits = con.execute("""
            SELECT season, venue_canonical AS venue, innings, phase, bowling_category AS style,
                   batter_id, bowler_id,
                   count(*) FILTER (WHERE is_batter_ball) AS bat_balls,
                   sum(runs_batter) AS bat_runs,
                   count(*) FILTER (WHERE is_batter_ball AND (is_four OR is_six)) AS boundaries,
                   count(*) FILTER (WHERE is_batter_ball AND runs_batter = 0) AS bat_dots,
                   count(*) FILTER (WHERE is_batter_ball AND is_wicket AND player_out_id = batter_id
                                    AND wicket_kind NOT IN ('retired hurt', 'retired out')) AS outs,
                   count(*) FILTER (WHERE is_legal_ball) AS bowl_balls,
                   sum(runs_conceded) AS bowl_runs, sum(is_bowler_wicket::INT) AS wickets,
                   count(*) FILTER (WHERE is_legal_ball AND runs_conceded = 0) AS bowl_dots
            FROM deliveries WHERE season >= ? AND innings <= 2 AND NOT is_super_over
            GROUP BY ALL
        """, [RECENT]).df()
    splits["bat_value"] = splits.bat_runs - 5 * splits.outs
    splits["bowl_value"] = 7 * splits.wickets - splits.bowl_runs
    cols = ["bat_value", "bat_balls", "bowl_value", "bowl_balls"]
    contexts = ["season", "innings", "phase", "style"]
    pooled = splits.groupby(contexts, dropna=False)[cols].transform("sum")
    local = splits.groupby([*contexts, "venue"], dropna=False)[cols].transform("sum")
    spin = splits["style"].eq("Spin")
    result = players[["player_id"]].set_index("player_id")
    phase_skills = [*zip(SKILLS, PHASES * 2), ("middle_bat_all", "Middle"), ("middle_bowl_all", "Middle")]
    for skill, phase in phase_skills:
        batting = skill in ("pp_bat", "middle_bat", "death_bat", "middle_bat_all")
        value, balls, id_col = ("bat_value", "bat_balls", "batter_id") if batting else (
            "bowl_value", "bowl_balls", "bowler_id")
        expected = (
            local[value] + 300 * pooled[value] / pooled[balls].clip(lower=1)
        ) / (local[balls] + 300)
        mask = splits.phase.eq(phase)
        if skill in ("middle_bat", "middle_spin"):
            mask &= spin
        rows = splits.loc[mask, [id_col, balls]].copy()
        rows["delta"] = (splits[value] - expected * splits[balls])[mask]
        totals = rows.groupby(id_col)[[balls, "delta"]].sum()
        # Exposure approximates which players a XI is likely to use in this phase.
        result[skill] = totals.delta / (totals[balls] + 65)
        result[f"{skill}_balls"] = totals[balls]
    middle = splits[splits.phase.eq("Middle")]
    result["middle_bat_all_balls"] = middle.groupby("batter_id").bat_balls.sum()
    result["middle_bowl_all_balls"] = middle.groupby("bowler_id").bowl_balls.sum()
    style_stats = splits[["season", "phase", "style", "batter_id", "bowler_id", "bat_balls", "bat_runs",
                          "boundaries", "bat_dots", "bowl_balls", "bowl_runs", "wickets", "bowl_dots"]].copy()
    style_stats["spin_balls"] = style_stats.bowl_balls.where(spin, 0)
    stats = ["bat_balls", "bat_runs", "boundaries", "bat_dots", "bowl_balls", "bowl_runs",
             "wickets", "bowl_dots", "spin_balls"]
    style_stats[stats] = style_stats[stats].mul(style_stats.season.map(SEASON_WEIGHTS), axis=0)
    for prefix, id_column, rates in (
        ("bat", "batter_id", {"boundary_pct": "boundaries", "dot_pct": "bat_dots", "strike_rate": "bat_runs"}),
        ("bowl", "bowler_id", {"dot_pct": "bowl_dots", "wicket_rate": "wickets", "economy": "bowl_runs"}),
    ):
        balls_col = f"{prefix}_balls"
        totals = style_stats.groupby(id_column)[stats].sum()
        phases = style_stats.groupby([id_column, "phase"])[balls_col].sum().unstack(fill_value=0)
        for label, phase in zip(("pp", "middle", "death"), PHASES):
            result[f"{prefix}_{label}_share"] = phases[phase] / totals[balls_col].replace(0, np.nan)
        for label, numerator in rates.items():
            scale = 6 if label == "economy" else 100
            result[f"{prefix}_{label}"] = scale * totals[numerator] / totals[balls_col].replace(0, np.nan)
    result["spin_share"] = totals.spin_balls / totals.bowl_balls.replace(0, np.nan)
    bat_totals = style_stats.groupby("batter_id")[stats].sum()
    outs = splits.outs.mul(splits.season.map(SEASON_WEIGHTS)).groupby(splits.batter_id).sum()
    result["bat_survival"] = -outs / bat_totals.bat_balls.replace(0, np.nan)

    for mask, key, id_col, numerator, denominator in (
        (splits.phase.eq("Powerplay"), "pp_scoring", "batter_id", "bat_runs", "bat_balls"),
        (splits.phase.eq("Powerplay"), "pp_boundaries", "batter_id", "boundaries", "bat_balls"),
        (spin, "spin_economy", "bowler_id", "bowl_runs", "bowl_balls"),
        (spin, "spin_wickets", "bowler_id", "wickets", "bowl_balls"),
    ):
        rows = splits.loc[mask, [*contexts, id_col, numerator, denominator]].copy()
        pool = rows.groupby(contexts, dropna=False)[[numerator, denominator]].transform("sum")
        exposure = rows.season.map(SEASON_WEIGHTS)
        expected = pool[numerator] / pool[denominator].clip(lower=1)
        residual = ((rows[numerator] - expected * rows[denominator]) * exposure).groupby(rows[id_col]).sum()
        balls = (rows[denominator] * exposure).groupby(rows[id_col]).sum()
        result[key] = residual / (balls + 120)
    appearances = _appearances(db_path, RECENT)
    batting_order = appearances.dropna(subset=["batting_entry"]).copy()
    batting_order["entry"] = batting_order.groupby(["match_id", "team"]).batting_entry.rank(method="first")
    result["batting_position"] = batting_order.groupby("player_id").entry.median()

    ground_cols = ["bat_runs", "bowl_balls", "wickets"]
    by_venue = splits.groupby("venue")[ground_cols].sum()
    powerplay = splits[splits.phase.eq("Powerplay")].groupby("venue")[ground_cols].sum()
    death = splits[splits.phase.eq("Death")].groupby("venue")[ground_cols].sum()
    spin_middle = splits[spin & splits.phase.eq("Middle")].groupby("venue")[ground_cols].sum()

    def relative(ground, metric):
        league = ground[metric].sum() / ground.bowl_balls.sum()
        return (ground[metric] + 600 * league) / (ground.bowl_balls + 600) / league

    venue_weights = {}
    for venue in by_venue.index:
        death_factor = float(relative(death, "bat_runs").get(venue, 1))
        spin_factor = float(relative(spin_middle, "wickets").get(venue, 1))
        pp_factor = float(relative(powerplay, "bat_runs").get(venue, 1))
        venue_weights[venue] = np.clip(
            [pp_factor, spin_factor, death_factor, 1, spin_factor ** 2, death_factor ** 2], .85, 1.35,
        ).round(3).tolist()
    return result.fillna(0).reset_index(), venue_weights


def _specialties(war):
    bowling_specialist = war.primary_role.eq("Bowler") | (
        war.primary_role.eq("All-Rounder") & (war.bowling_balls > war.batting_balls)
    )
    death = war.death_bowl_balls > 0.31 * (
        war.pp_bowl_balls + war.middle_bowl_all_balls + war.death_bowl_balls
    )
    bat_balls = war.pp_bat_balls + war.middle_bat_all_balls + war.death_bat_balls
    finisher = ~bowling_specialist & (war.death_bat_balls >= 30) & (war.death_bat_balls > 0.43 * bat_balls)
    return np.select(
        [bowling_specialist & _is_spin(war.bowling_type), bowling_specialist & death,
         bowling_specialist & war.bowling_type.str.contains("Pace", na=False), bowling_specialist, finisher,
         war.pp_bat_balls > war.death_bat_balls, war.primary_role.eq("All-Rounder")],
        ["Spin", "Death Bowler", "Pace", "Bowler", "Finisher", "Top Order", "Utility"], default="Middle Order",
    )


def _assign_archetypes(war):
    qualified = war.recent_balls.ge(200)
    batting = war.recent_batting_balls.ge(war.recent_bowling_balls)
    spin = _is_spin(war.bowling_type) | war.spin_share.ge(.70)
    weighted = war[["bat_weighted_balls", "bowl_weighted_balls"]]
    two_way = qualified & weighted.min(axis=1).ge(.20 * weighted.sum(axis=1))
    two_way &= war.batting_posterior_war_per_100.gt(0) & war.bowling_posterior_war_per_100.gt(0)
    if (two_way & _qualified_active(war)).sum() < 8:
        two_way[:] = False
    war["archetype"] = "Limited Sample"
    war.loc[two_way, "archetype"] = "Two-Way"

    batters = qualified & ~two_way & batting
    pace = qualified & ~two_way & ~batting & ~spin
    spinners = qualified & ~two_way & ~batting & spin
    active = _qualified_active(war)

    def percentile(column, pool):
        reference = np.sort(war.loc[pool & active, column].to_numpy())
        return np.searchsorted(reference, war[column], side="right") / max(len(reference), 1)

    def assign(pool, tests, fallback, neighbors):
        labels = np.select([mask for mask, _ in tests], [name for _, name in tests], default=fallback)
        war.loc[pool, "archetype"] = labels[pool]
        counts = war.loc[pool & active, "archetype"].value_counts()
        for label, alternatives in neighbors.items():
            if counts.get(label, 0) < 8:
                target = next((name for name in alternatives if counts.get(name, 0) >= 8), fallback)
                war.loc[pool & war.archetype.eq(label), "archetype"] = target

    top = war.batting_position.between(1, 3)
    pp = top & (percentile("pp_scoring", batters) >= .65) & (percentile("pp_boundaries", batters) >= .65)
    finish = percentile("bat_death_share", batters) >= .65
    engine = (percentile("bat_middle_share", batters) >= .60) & (percentile("middle_bat", batters) >= .60)
    survival = percentile("bat_survival", batters)
    tempo = percentile("bat_strike_rate", batters)
    anchor = war.batting_position.between(1, 6) & (survival >= .55) & (tempo >= .20) & (tempo <= .75)
    assign(batters, [(pp, "Powerplay Enforcer"), (engine, "Middle-Overs Engine"),
                     (anchor & top, "Anchor"), (finish, "Finisher"), (anchor, "Anchor")], "Anchor", {
        "Powerplay Enforcer": ("Anchor",), "Finisher": ("Middle-Overs Engine", "Anchor"),
        "Middle-Overs Engine": ("Anchor",), "Anchor": ("Middle-Overs Engine",),
    })
    death_share = war.bowl_death_share
    death_specialist = (percentile("bowl_death_share", pace) >= .70) | (
        death_share.ge(.30) & (percentile("death_bowl", pace) >= .75)
    )
    assign(pace, [
        (death_specialist, "Death Specialist"),
        (percentile("bowl_pp_share", pace) >= .60, "New-Ball Pace"),
    ], "Middle-Overs Pace", {
        "Death Specialist": ("Middle-Overs Pace", "New-Ball Pace"),
        "New-Ball Pace": ("Middle-Overs Pace",), "Middle-Overs Pace": ("New-Ball Pace",),
    })
    # Two spin roles form a partition. High wicket-rate bowls that are also economical
    # go to the stronger of their two relative signals.
    wickets = percentile("spin_wickets", spinners)
    economy = percentile("spin_economy", spinners)
    wicket_taker = (wickets >= .55) & ((economy > .50) | (wickets >= .75))
    assign(spinners, [(wicket_taker, "Wicket-Taking Spin")], "Control Spin", {
        "Wicket-Taking Spin": ("Control Spin",), "Control Spin": ("Wicket-Taking Spin",),
    })


def _scouting_metadata(war):
    qualified = _qualified_active(war)
    _assign_archetypes(war)
    war["war_percentile"] = 0.0
    war.loc[qualified, "war_percentile"] = (
        100 * war.loc[qualified, "recent_war_per_season"].rank(pct=True)
    ).round(2)
    war["value_score"] = 10 * war.projected_3yr_war / war.recent_fair_cr
    ranked = war[qualified].sort_values(
        ["recent_fair_cr", "projected_3yr_war", "player_id"], ascending=[False, False, True],
    )
    war["value_tier"] = "Depth"
    specialists = qualified & war.war_percentile.ge(40) & war.recent_war_per_season.gt(0)
    bargains = qualified & war.war_percentile.ge(57) & (
        war.value_score.ge(2.5) | (war.form_trend.eq("Hot") & war.recent_fair_cr.le(8))
    )
    war.loc[specialists, "value_tier"] = "Role Specialist"
    war.loc[bargains, "value_tier"] = "High-Value Bargain"
    war.loc[ranked.index[12:57], "value_tier"] = "Core Starter"
    war.loc[ranked.index[:12], "value_tier"] = "Cornerstone"
    for skill in SKILLS:
        balls = war[f"{skill}_balls"]
        in_pool = qualified & balls.ge(60)
        # Blend probability of being used in this phase and runs saved/added within it.
        performance = war[skill] + 0.15 * balls / (balls + 140)
        percentile = np.searchsorted(np.sort(performance[in_pool]), performance, side="right")
        war[f"dna_{skill}"] = np.where(
            balls.ge(20), 100 * percentile / max(1, int(in_pool.sum())), 0,
        ).round(2)


@lru_cache(maxsize=64)
def _bundle_combinations(count, size):
    total = comb(count, size)
    return np.fromiter((i for group in combinations(range(count), size) for i in group),
                       dtype=np.int16, count=total * size).reshape(total, size)


def _phase_ratings(skill_total, balls):
    mean = np.divide(skill_total, balls, out=np.zeros_like(skill_total), where=balls > 0)
    capacity = np.minimum(balls / PHASE_CAPACITY, 1)
    return mean * capacity - (1 - capacity) * 0.2


def _gap_summary(order, strengths, weights):
    return [
        {"dimension": SKILLS[i], "gap": GAP_NAMES[i], "severity": round(float(max(0, strengths[i])), 4),
         "venue_weight": float(weights[i])}
        for i in order
    ]


def _logistic(scores):
    return 1 / (1 + np.exp(-np.clip(scores, -60, 60)))


def _probability_intercept(wins, slope, average):
    low, high = -10., 10.
    for _ in range(24):
        mid = (low + high) / 2
        if _logistic(mid + slope * (wins - 7)).mean() < average:
            low = mid
        else:
            high = mid
    return (low + high) / 2


class IPLMoneyballModel:
    """Fit and query IPL replacement-adjusted player value."""

    def train(self, db_path: str | Path = DEFAULT_DB, out_dir: str | Path = DEFAULT_MODEL_DIR) -> dict:
        self.db_path = Path(db_path)
        directory = Path(out_dir)
        directory.mkdir(parents=True, exist_ok=True)
        data = {kind: pd.read_parquet(directory / f"impact_{kind}.parquet")
                for kind in ("batting", "bowling", "batting_season", "bowling_season")}
        players = load_players(self.db_path)
        columns = ["player_id", "name", "full_name", "country", "batting_hand", "bowling_type",
                   "playing_role", "first_season", "last_season", "matches_played"]
        war = players[columns].rename(columns={"matches_played": "matches"}).copy()
        _display_names(war)
        country = war.country.fillna("").str.strip()
        war.country = country.mask(country.eq(""), "Unknown")
        war["nationality_known"] = ~war.country.str.lower().eq("unknown")
        war["is_overseas"] = war.nationality_known & ~war.country.str.lower().eq("india")

        for kind in ("batting", "bowling"):
            stats = data[kind][["player_id", "balls", f"{kind}_raa"]].rename(columns={"balls": f"{kind}_balls"})
            war = war.merge(stats, on="player_id", how="left")
            war[[f"{kind}_balls", f"{kind}_raa"]] = war[[f"{kind}_balls", f"{kind}_raa"]].fillna(0)
        war["balls"] = (war.batting_balls + war.bowling_balls).astype(int)
        for kind in ("batting", "bowling"):
            stats = data[f"{kind}_season"]
            volumes = stats[stats.season >= RECENT].groupby("player_id").balls.sum()
            war[f"recent_{kind}_balls"] = war.player_id.map(volumes).fillna(0).astype(int)
        war["primary_role"] = _roles(war)
        recent_rpw, innings_rpw, calibration_matches = _win_calibration(self.db_path, directory)
        seasons = pd.concat([data[k][["player_id", "season"]] for k in ("batting_season", "bowling_season")])
        seasons = seasons.drop_duplicates()
        war["seasons_active"] = war.player_id.map(seasons.groupby("player_id").size()).fillna(0).astype(int)
        war["recent_seasons"] = war.player_id.map(seasons[seasons.season >= RECENT].groupby("player_id").size())
        war["recent_seasons"] = war.recent_seasons.fillna(0).astype(int)
        # Active deployment mixes the innings-break baseline with the greater leverage
        # of a run in the final overs. Career WAR keeps the innings-level scale.
        active_rpw = 0.65 * innings_rpw + 0.35 * recent_rpw
        latest = int(seasons.season.max())
        replacement_levels, season_values = {}, []
        for kind in ("batting", "bowling"):
            values, level = _discipline_war(war, data[f"{kind}_season"], kind, innings_rpw, active_rpw, latest)
            season_values.append(values[["player_id", "season", "war", "balls"]])
            for nationality in ("domestic", "overseas"):
                replacement_levels[f"{kind}:{nationality}"] = round(level, 5)
        war["recent_balls"] = war.recent_batting_balls + war.recent_bowling_balls
        war["total_war"] = war.batting_war + war.bowling_war
        war["war_per_season"] = war.total_war / war.seasons_active.clip(lower=1)
        annual = pd.concat(season_values).groupby(["player_id", "season"], as_index=False).sum()
        years = np.arange(latest - 4, latest + 1)
        matrices = [
            annual.pivot(index="player_id", columns="season", values=key)
            .reindex(index=war.player_id, columns=years).fillna(0).to_numpy()
            for key in ("war", "balls")
        ]
        annual_wars = matrices[0]
        war["trajectory_delta"] = (annual_wars[:, -2:].mean(axis=1) - annual_wars[:, 1:3].mean(axis=1)).round(4)
        war["season_war_json"] = [
            json.dumps([{"season": int(year), "war": round(float(value), 4), "balls": int(balls)}
                        for year, value, balls in zip(years, values, workload)], separators=(",", ":"))
            for values, workload in zip(*matrices)
        ]
        dob = _player_dobs(players, PLAYER_META).set_axis(players.player_id)
        backtest, snapshots = _skill_backtest(war, data)
        age_curves = _forecast(war, data, dob, players.set_index("player_id").bowling_category,
                               backtest, snapshots, active_rpw, latest)
        skills, venue_weights = _skill_profiles(self.db_path, war)
        war = war.merge(skills, on="player_id")
        war["specialty"] = _specialties(war)
        war["scarcity_multiplier"] = 1.0
        war["fair_auction_cr"], career_purse, _, _ = _market_prices(war, "war_per_season")
        war["win_now_fair_cr"], win_now_purse, win_now_overseas, _ = _market_prices(war, "win_now_war")
        war["recent_fair_cr"], recent_purse, overseas, recent_scale = _market_prices(
            war.assign(auction_war=war.projected_3yr_war / 3), "auction_war"
        )
        def price_at(war_value):
            return _price_curve(FLOOR + recent_scale * (war_value.clip(lower=0) + .25) ** DEMAND_ELASTICITY)

        market_value = price_at(war.projected_3yr_war / 3) - FLOOR
        market_share = (war.recent_fair_cr - FLOOR) / market_value.clip(min=1e-9)
        war["fair_cr_lo"] = (FLOOR + market_share * (price_at(war.war_lo) - FLOOR)).round(4)
        war["fair_cr_hi"] = (FLOOR + market_share * (price_at(war.war_hi) - FLOOR)).round(4)
        _scouting_metadata(war)
        self.war = war
        self.__dict__.pop("_scouting", None)
        self.__dict__.pop("_squads", None)
        self.__dict__.pop("_league_context", None)
        self.__dict__.pop("_auction_reserve_ids", None)
        self.__dict__.pop("_auction_pool_ids", None)
        self._aggregate_bundles.cache_clear()
        self.metrics = {
            "players": len(war), "recent_from": RECENT, "qualified_recent_balls": 150,
            "replacement_percentile": REPLACEMENT_PERCENTILE, "replacement_quantiles": REPLACEMENT_QUANTILES,
            "replacement_raa_per_ball": replacement_levels,
            "season_weights": SEASON_WEIGHTS, "availability_window_start": ACTIVE_FROM,
            "runs_per_win": round(innings_rpw, 4), "death_runs_per_win": round(recent_rpw, 4),
            "active_runs_per_win": round(active_rpw, 4),
            "calibration_matches": calibration_matches,
            "run_calibration": "Half-win swing at 50% from venue-weighted win probability slopes. "
                               "Active WAR blends innings-break (65%) and death-overs (35%) run values.",
            "nationality_unknown": int((~war.nationality_known).sum()),
            "league_purse_cr": 1200, "target_core_purse_cr": CORE_PURSE, "core_slots": CORE_SLOTS,
            "max_core_overseas": OVERSEAS_SLOTS, "recent_core_overseas": overseas,
            "career_core_spend_cr": career_purse, "recent_core_spend_cr": recent_purse,
            "win_now_core_spend_cr": win_now_purse, "win_now_core_overseas": win_now_overseas,
            "backtest": backtest,
            "k_bat": backtest["batting"]["selected_k"], "k_bowl": backtest["bowling"]["selected_k"],
            "active_war_split": {},
            "active_archetype_counts": {
                label: int(count) for label, count in war.loc[_qualified_active(war), "archetype"].value_counts().items()
            },
            "age_coverage": round(float(war.age.notna().mean()), 4),
            "age_curves": age_curves,
            "venue_weights": venue_weights,
        }
        active = war.loc[_qualified_active(war)]
        split = {kind: float(active[f"{kind}_year1_war"].sum()) for kind in ("batting", "bowling")}
        if sum(split.values()) > 0:
            self.metrics["active_war_split"] = {kind: round(value / sum(split.values()), 5)
                                                 for kind, value in split.items()}
        squads = self.get_default_squads()
        self.metrics["roster_baselines"] = {team: squad["xi_ids"] for team, squad in squads.items()}
        self.metrics["roster_home_venues"] = {team: squad["home_venue"] for team, squad in squads.items()}
        # A known IPL ground can lack Impact Player-era samples.
        self.metrics["venue_weights"].update({
            venue: [1.0] * len(SKILLS) for venue in load_matches(self.db_path).venue_canonical.dropna().unique()
            if venue not in venue_weights
        })
        war.to_parquet(directory / "ipl_war.parquet", index=False)
        (directory / "ipl_moneyball_metrics.json").write_text(json.dumps(self.metrics, indent=2) + "\n", encoding="utf-8")
        return self.metrics

    @classmethod
    def load(cls, model_dir: str | Path = DEFAULT_MODEL_DIR, db_path: str | Path = DEFAULT_DB) -> IPLMoneyballModel:
        model = cls()
        directory = Path(model_dir)
        model.db_path = Path(db_path)
        model.war = pd.read_parquet(directory / "ipl_war.parquet")
        _display_names(model.war)
        if "form_trend" not in model.war and "trajectory" in model.war:
            trend = model.war.trajectory.map({"Rising": "Hot", "Declining": "Cold"}).fillna("Steady")
            model.war["form_trend"] = model.war["trajectory"] = trend
        model.metrics = json.loads((directory / "ipl_moneyball_metrics.json").read_text(encoding="utf-8"))
        return model

    def get_age_curves(self) -> dict:
        return deepcopy(self.metrics["age_curves"])

    @cached_property
    def _auction_reserve_ids(self) -> tuple[str, ...]:
        rosters = load_rosters().values()
        unavailable = set(retained_teams()) | retired_player_ids()
        unavailable.update(roster_player_id(player) for roster in rosters for player in roster["released"])
        reserve_count = sum(SQUAD_LIMIT - len(roster["retained"]) for roster in rosters)
        eligible = self.war.loc[
            self.war.last_season.ge(ACTIVE_FROM) & self.war.country.str.casefold().eq("india")
            & ~self.war.player_id.isin(unavailable)
        ].nlargest(reserve_count, "recent_war_per_season")
        return tuple(eligible.player_id)

    @cached_property
    def _auction_pool_ids(self) -> frozenset[str]:
        releases = {
            roster_player_id(player) for roster in load_rosters().values() for player in roster["released"]
        }
        return frozenset(releases.union(self._auction_reserve_ids) - retired_player_ids())

    def _availability_2027(self, player_id: str, last_season: int | None) -> dict:
        team = retained_teams().get(player_id)
        in_pool = player_id in self._auction_pool_ids
        retired = player_id in retired_player_ids() or (
            team is None and not in_pool and last_season is not None and last_season < RECENT
        )
        return {"retained_2027_team": team, "in_2027_auction_pool": in_pool, "is_retired_2027": retired}

    def get_war_leaderboard(self, role=None, nationality="all", sort="recent_fair_cr", active_since=RECENT,
                            min_balls=150, limit=100, stage: str | None = None, max_cr: float | None = None,
                            archetype: str | None = None, tier: str | None = None) -> list[dict]:
        frame = _with_role(self.war, role)
        nationality = nationality.strip().lower()
        if nationality == "india":
            frame = frame[~frame.is_overseas]
        elif nationality == "overseas":
            frame = frame[frame.is_overseas]
        elif nationality != "all":
            raise ValueError("nationality must be all, india or overseas")
        if sort not in {"recent_fair_cr", "fair_auction_cr", "total_war", "war_per_season", "recent_war_per_season",
                        "batting_war", "bowling_war", "win_now_fair_cr", "projected_3yr_war",
                        "value_score", "trajectory_delta"} or sort not in frame:
            raise ValueError("Unknown WAR sort")
        if stage is not None:
            stage = stage.strip().capitalize()
            if stage not in CAREER_STAGES:
                raise ValueError("stage must be Ascending, Prime or Veteran")
            if "career_stage" not in frame:
                raise ValueError("Retrain the WAR model to filter by career stage")
            frame = frame[frame.career_stage == stage]
        for column, value in (("archetype", archetype), ("value_tier", tier)):
            if value is not None:
                if column not in frame:
                    raise ValueError(f"Retrain the WAR model to filter by {column}")
                frame = frame[frame[column].str.casefold() == value.strip().casefold()]
        if max_cr is not None:
            if not np.isfinite(max_cr) or max_cr < 0:
                raise ValueError("max_cr must be a finite nonnegative price")
            frame = frame[frame.recent_fair_cr <= max_cr]
        if active_since is not None:
            frame = frame[frame.last_season >= active_since]
        frame = frame[frame.balls >= min_balls].sort_values([sort, "player_id"], ascending=[False, True])
        columns = list(self.war.columns[:self.war.columns.get_loc("pp_bat")]) + [
            "specialty", "scarcity_multiplier", "fair_auction_cr", "recent_fair_cr",
        ]
        if "win_now_fair_cr" in frame:
            columns.append("win_now_fair_cr")
        columns.extend(column for column in (
            "archetype", "value_tier", "trajectory", "war_percentile", "value_score", "fair_cr_lo", "fair_cr_hi",
            "display_name", "short_name", "age_phase", "form_trend", "war_lo", "war_hi",
        ) if column in frame and column not in columns)
        rows = json.loads(frame.head(max(0, limit))[columns].to_json(orient="records"))
        keeper_overrides = retained_keeper_overrides()
        for row in rows:
            row["is_keeper"] = keeper_overrides.get(row["player_id"], "keeper" in (row.get("playing_role") or "").casefold())
            row.update(self._availability_2027(row["player_id"], row["last_season"]))
            row["retired_2027"] = row["is_retired_2027"]
            if "season_war_json" in row:
                row["season_war_series"] = json.loads(row.pop("season_war_json"))
            if "annual_forecast_json" in row:
                row["annual_forecast"] = json.loads(row.pop("annual_forecast_json"))
        return rows

    def get_default_squads(self) -> dict[str, dict]:
        if "_squads" in vars(self):
            return deepcopy(self._squads)
        columns = ["player_id", "full_name", "display_name", "primary_role", "playing_role", "batting_position",
                   "archetype", "recent_batting_balls", "recent_batting_war", "recent_bowling_balls"]
        rows = self.war[columns].set_index("player_id").to_dict("index")
        squads = {}
        for team, roster in load_rosters().items():
            def lineup_player(player):
                pid = roster_player_id(player)
                row = rows.get(pid)
                if row is None:
                    role = player["role"]
                    return {
                        "player_id": pid, "full_name": player["name"], "display_name": player["name"],
                        "role": "Batter" if role == "Wicketkeeper" else role,
                        "natural_batting_position": player["natural_batting_position"],
                        "is_keeper": role == "Wicketkeeper", "is_overseas": player["is_overseas"],
                        "has_ipl_history": False,
                    }
                return {
                    "player_id": pid, "full_name": row["display_name"], "display_name": row["display_name"],
                    "role": _lineup_role(row), "natural_batting_position": round(_natural_batting_position(row)),
                    "is_keeper": player.get("is_wicketkeeper", "keeper" in str(row["playing_role"]).casefold()),
                    "is_overseas": player["is_overseas"], "has_ipl_history": True,
                }

            players = {roster_player_id(player): lineup_player(player) for player in roster["retained"]}
            batters = _sort_batting_order(roster["xi_ids"], rows)
            xi = [players[pid] for pid in batters]
            bowlers = sorted(batters, key=lambda pid: -rows[pid]["recent_bowling_balls"])
            bowlers = [pid for pid in bowlers if rows[pid]["recent_bowling_balls"] >= 24][:6]
            reserves = [pid for pid in players if pid not in batters]
            if (sum(row["is_overseas"] for row in xi) > PLAYING_XI_OVERSEAS_LIMIT or len(bowlers) < 5
                    or not any(row["is_keeper"] for row in xi) or any(row["role"] == "Bowler" for row in xi[:7])):
                raise ValueError(f"Illegal projected IPL 2027 XI for {team}")
            home = roster["home_venue"]
            squads[team] = roster_metadata(team) | {
                "team": team, "home_venue": home, "venue_canonical": home, "xi_ids": batters,
                "batting_order": batters, "bowling_options": bowlers, "reserves": reserves,
                "key_xi": xi, "reserve_players": [players[pid] for pid in reserves],
            }
        self._squads = squads
        return deepcopy(squads)

    def get_current_squad(self, team: str) -> dict:
        roster = self.get_default_squads().get(team)
        if roster is None:
            return {}
        ids = roster["xi_ids"] + roster["reserves"]
        fields = ["player_id", "full_name", "archetype", "recent_fair_cr", "projected_3yr_war", "last_season"]
        stats = self.war.loc[self.war.player_id.isin(ids), fields]
        stats_by_id = {row["player_id"]: row for row in json.loads(stats.to_json(orient="records"))}
        charges = {roster_player_id(player): player["salary_cr"]
                   for player in load_rosters()[team]["retained"]}
        xi = set(roster["xi_ids"])
        squad = [
            player | {"full_name": player["display_name"], "archetype": None, "recent_fair_cr": None,
                      "projected_3yr_war": None, "last_season": None}
            | stats_by_id.get(player["player_id"], {}) | {
                "squad_status": "XI" if player["player_id"] in xi else "Reserve", "primary_role": player["role"],
                "captain": player["player_id"] == roster["captain_id"],
                "retention_charge_cr": charges.get(player["player_id"]),
            }
            for player in roster["key_xi"] + roster["reserve_players"]
        ]
        squad.sort(key=lambda row: not row["captain"])
        return roster_metadata(team) | {"season": SQUAD_SEASON, "current_squad": squad}

    @staticmethod
    def _squad_ratings(xi):
        balls = xi[[f"{key}_balls" for key in SKILLS]].to_numpy(dtype=float, copy=True)
        balls /= xi.recent_seasons.clip(lower=1).to_numpy()[:, None]
        return _phase_ratings((xi[list(SKILLS)].to_numpy() * balls).sum(axis=0), balls.sum(axis=0))

    @cached_property
    def _scouting(self):
        frame = self.war
        if not set(DNA_COLUMNS).issubset(frame):
            raise ValueError("Retrain the WAR model to use scouting and roster evaluation")
        qualified = _qualified_active(frame).to_numpy()
        roles = frame.primary_role.to_numpy()
        spin = (_is_spin(frame.bowling_type) | frame.spin_share.ge(.70)).to_numpy()
        dna = frame[list(DNA_COLUMNS)].to_numpy(dtype=float)
        style = frame[list(STYLE_COLUMNS)].to_numpy(dtype=np.float32)
        recent_balls = frame.recent_balls.to_numpy()
        active = frame.last_season.to_numpy() >= ACTIVE_FROM
        candidates = active & (recent_balls >= 400)

        ball_cols = [f"{key}_balls" for key in SKILLS]
        balls = frame[ball_cols].to_numpy(dtype=float, copy=True)
        balls /= frame.recent_seasons.clip(lower=1).to_numpy()[:, None]
        phase_shares = style[:, [0, 1, 2, 6, 7, 8]]
        volume = frame.reindex(columns=["batting_expected_balls", "bowling_expected_balls"])
        volume = volume.fillna(frame[["recent_batting_balls", "recent_bowling_balls"]].set_axis(volume.columns, axis=1))
        returns = frame.availability_factor.to_numpy()
        capacity = phase_shares * np.repeat(volume.to_numpy() * returns[:, None], 3, axis=1)
        war_by_discipline = frame.reindex(columns=["batting_year1_war", "bowling_year1_war"])
        war_by_discipline = war_by_discipline.fillna(
            frame[["recent_batting_war", "recent_bowling_war"]].set_axis(war_by_discipline.columns, axis=1)
        ).to_numpy()
        rate = np.divide(np.repeat(war_by_discipline, 3, axis=1), np.repeat(
            capacity.reshape(len(frame), 2, 3).sum(axis=2), 3, axis=1
        ), out=np.zeros_like(capacity), where=capacity > 0)
        phase_skill = frame[list(SKILLS)].to_numpy(dtype=float, copy=True)
        weighted_skill = phase_skill * balls
        if "middle_bat_all" in frame:
            phase_skill[:, [1, 4]] = frame[["middle_bat_all", "middle_bowl_all"]].to_numpy(dtype=float)
        for axes in (slice(0, 3), slice(3, 6)):
            phase_total = capacity[:, axes].sum(axis=1)
            average = (phase_skill[:, axes] * capacity[:, axes]).sum(axis=1) / np.maximum(phase_total, 1)
            rate[:, axes] += (phase_skill[:, axes] - average[:, None]) / self.metrics["active_runs_per_win"]
        player_cols = list(SUMMARY_COLUMNS) + ["season_war_json", "annual_forecast_json"]
        public = json.loads(frame.reindex(columns=player_cols).to_json(orient="records"))
        keeper_overrides = retained_keeper_overrides()
        keepers = np.array([
            keeper_overrides.get(pid, bool(keeper))
            for pid, keeper in zip(frame.player_id, frame.playing_role.str.contains("keeper", case=False, na=False))
        ], dtype=bool)
        for row, is_keeper in zip(public, keepers):
            row["is_keeper"] = bool(is_keeper)
            row.update(self._availability_2027(row["player_id"], row["last_season"]))
            row["retired_2027"] = row["is_retired_2027"]
        available = np.array([
            not row["is_retired_2027"] and (row["retained_2027_team"] is not None or row["in_2027_auction_pool"])
            for row in public
        ], dtype=bool)
        return {
            "ids": {player_id: i for i, player_id in enumerate(frame.player_id)},
            "players": public, "active": qualified, "available_2027": available,
            "roles": roles, "dna": dna, "style": style, "spin": spin,
            "phase_skill": phase_skill, "twins_pool": candidates, "target_pool": active & (recent_balls >= 200),
            "price": frame.recent_fair_cr.to_numpy(), "overseas": frame.is_overseas.to_numpy(),
            "availability": returns, "keeper": keepers,
            "can_bowl": frame.recent_bowling_balls.ge(24).to_numpy(),
            "war": frame.recent_war_per_season.to_numpy(), "balls": balls, "weighted_skill": weighted_skill,
            "phase_capacity": capacity.astype(np.float32), "phase_war_rate": rate.astype(np.float32),
        }

    def _scouting_player(self, index, include_dna=False):
        scouting = self._scouting
        row = scouting["players"][index].copy()
        row["season_war_series"] = json.loads(row.pop("season_war_json") or "[]")
        forecasts = row.pop("annual_forecast_json")
        if forecasts:
            row["annual_forecast"] = json.loads(forecasts)
        if include_dna:
            row["dna"] = dict(zip(SKILLS, scouting["dna"][index].tolist()))
        return row

    def _shared_traits(self, target, twin):
        role = self._scouting["roles"][target]
        a, b = self._scouting["style"][[target, twin]]
        traits = []
        for columns, labels in (
            (range(3), ("Powerplay batting share", "Middle-overs batting share", "Death-overs batting share")),
            (range(6, 9), ("New-ball bowling share", "Middle-overs bowling share", "Death-overs bowling share")),
        ):
            batting = columns.start == 0
            if (batting and role == "Bowler") or (not batting and role == "Batter"):
                continue
            for col, label in zip(columns, labels):
                traits.append((2 * min(a[col], b[col]) - abs(a[col] - b[col]), label))
        if role != "Bowler":
            traits.extend([
                (0.7 - abs(a[3] - b[3]) / 15, "Boundary-hitting rate"),
                (0.65 - abs(a[4] - b[4]) / 20, "Batting dot-ball rate"),
                (0.68 - abs(a[5] - b[5]) / 40, "Scoring tempo"),
            ])
        if role != "Batter":
            traits.extend([
                (1.6 * min(a[12] * a[7], b[12] * b[7]), "Middle-overs spin dominance"),
                (0.7 - abs(a[9] - b[9]) / 20, "Bowling dot-ball control"),
                (0.67 - abs(a[10] - b[10]) / 4, "Wickets per ball"),
                (0.65 - abs(a[11] - b[11]) / 3, "Bowling economy"),
            ])
        return [label for _, label in sorted(traits, reverse=True)[:3]]

    def _style_distances(self, target, pool):
        x = self._scouting
        role = x["roles"][target]
        deployment = [0, 1, 2] if role == "Batter" else [6, 7, 8, 12]
        events = [3, 4, 5] if role == "Batter" else [9, 10, 11]
        phases = slice(0, 3) if role == "Batter" else slice(3, 6)
        if role == "All-Rounder":
            deployment = [0, 1, 2, 6, 7, 8, 12]
            events = [3, 4, 5, 9, 10, 11]
            phases = slice(None)
        distance = np.zeros(len(pool))
        for features, weight in ((x["style"][:, deployment], .50), (x["style"][:, events], .30),
                                 (x["phase_skill"][:, phases], .20)):
            axes = features[pool]
            scale = np.maximum(axes.std(axis=0), .03)
            distance += weight * np.mean(((axes - features[target]) / scale) ** 2, axis=1)
        return np.sqrt(distance)

    @lru_cache(maxsize=256)
    def _aggregate_bundles(self, target, domestic_only, max_cr=None):
        x = self._scouting
        target_price = x["price"][target]
        affordable = x["twins_pool"] & (x["price"] + FLOOR < target_price)
        if max_cr is not None:
            affordable &= x["price"] + FLOOR <= max_cr
        role = x["roles"][target]
        if role == "Bowler":
            affordable &= x["can_bowl"] & (x["spin"] == x["spin"][target])
        if domestic_only:
            affordable &= ~x["overseas"]
        ids = np.flatnonzero(affordable & x["available_2027"])
        capacity = x["phase_capacity"]
        rates = x["phase_war_rate"]
        demand = capacity[target].copy()
        if role == "Batter":
            demand[3:] = 0
        elif role == "Bowler":
            demand[:3] = 0
        axes = np.flatnonzero(demand > 0)
        if not len(axes) or ids.size < 2:
            return []
        efficiency = np.minimum(capacity[ids][:, axes], demand[axes]) * rates[ids][:, axes]
        efficiency /= x["price"][ids, None]
        supplier_order = np.argsort(-efficiency, axis=0, kind="stable")
        top = np.take_along_axis(efficiency, supplier_order, axis=0)[:15]
        pool = ids[np.unique(supplier_order[:15][top > 0])]
        if len(pool) < 2:
            return []
        phase_capacity = capacity[pool][:, axes]
        phase_rate = rates[pool][:, axes]
        prices = x["price"][pool]
        overseas = x["overseas"][pool]
        war = x["war"][target]
        total_demand = demand[axes].sum()

        def candidates_for_size(size):
            combinations = _bundle_combinations(len(pool), size)
            cost = prices[combinations].sum(axis=1)
            valid = cost < target_price - 1e-9
            if max_cr is not None:
                valid &= cost <= max_cr + 1e-9
            members, cost = combinations[valid], cost[valid]
            if len(members) == 0:
                return []
            remaining = np.broadcast_to(demand[axes], (len(members), len(axes))).copy()
            combined = np.zeros(len(members))
            for phase in range(len(axes)):
                phase_rates = phase_rate[members, phase]
                order = np.argsort(-phase_rates, axis=1)
                for slot in range(size):
                    member = members[np.arange(len(members)), order[:, slot]]
                    allocated = np.minimum(remaining[:, phase], phase_capacity[member, phase])
                    remaining[:, phase] -= allocated
                    combined += allocated * phase_rate[member, phase]
            coverage = 1 - remaining.sum(axis=1) / total_demand
            score = .60 * combined / max(war, .25) + .25 * coverage + .15 * (1 - cost / target_price)
            domestic = ~overseas[members].any(axis=1)
            top_ids = np.argsort(-score, kind="stable")[:3].tolist()
            if domestic.any() and not domestic_only:
                top_ids.append(int(np.argmax(np.where(domestic, score, -np.inf))))
            result = []
            for j in dict.fromkeys(top_ids):
                covered = np.zeros(6)
                covered[axes] = demand[axes] - remaining[j]
                target_by_phase = demand.reshape(2, 3).sum(axis=0)
                coverage_pct = 100 * covered.reshape(2, 3).sum(axis=0) / np.maximum(target_by_phase, 1e-9)
                ids = pool[members[j]]
                result.append((score[j], domestic[j], {
                    "players": [self._scouting_player(i) for i in ids],
                    "total_cost_cr": round(float(cost[j]), 4), "savings_cr": round(float(target_price - cost[j]), 4),
                    "slots_used": size, "overseas_added": int(overseas[members[j]].sum()),
                    "phase_coverage": {key: round(float(value), 2)
                                       for key, value in zip(("pp", "middle", "death"), coverage_pct)},
                    "combined_war": round(float(combined[j]), 4),
                    "war_retained_pct": round(float(100 * combined[j] / war), 2) if war > 0 else 0.0,
                    "label": "Domestic Bundle" if domestic[j] else f"{size}-Player Bundle",
                }))
            return result

        ranked = sorted(candidates_for_size(2) + candidates_for_size(3), key=lambda item: -item[0])
        top = ranked[:3]
        if not domestic_only:
            domestic = next((item for item in ranked[3:] if item[1]), None)
            if domestic is not None:
                top.append(domestic)
            elif not any(item[1] for item in top):
                domestic_bundles = self._aggregate_bundles(target, True, max_cr)
                if domestic_bundles:
                    return [item[2] for item in top] + domestic_bundles[:1]
        return [item[2] for item in top]

    def get_statistical_twins(self, player_id: str, limit: int = 5, cheaper_only: bool = False,
                              domestic_only: bool = False, max_cr: float | None = None) -> dict:
        if max_cr is not None and (not np.isfinite(max_cr) or max_cr < 0):
            raise ValueError("max_cr must be a finite nonnegative price")
        x = self._scouting
        if player_id not in x["ids"]:
            raise KeyError(f"Unknown player ID '{player_id}'")
        target = x["ids"][player_id]
        target_row = self._scouting_player(target, include_dna=True)
        result = {"target": target_row, "target_qualified": bool(x["target_pool"][target]),
                  "twins": [], "style_twins": [], "cheaper_replacements": [], "aggregate_bundles": []}
        if not result["target_qualified"]:
            return result
        role = x["roles"][target]
        compatible = x["twins_pool"] & (x["roles"] == role)
        if role == "Bowler":
            compatible &= x["spin"] == x["spin"][target]
        compatible[target] = False
        pool = np.flatnonzero(compatible)
        bundles = deepcopy(self._aggregate_bundles(target, domestic_only, max_cr))
        result["aggregate_bundles"] = bundles
        domestic_bundle = next((bundle for bundle in bundles if bundle["overseas_added"] == 0), None)
        if domestic_bundle is None and not domestic_only:
            domestic_bundle = next(iter(deepcopy(self._aggregate_bundles(target, True, max_cr))), None)
        if domestic_bundle is not None:
            result["domestic_aggregate_bundle"] = domestic_bundle
        if not len(pool):
            return result
        distance = self._style_distances(target, pool)
        similarity = np.zeros(len(x["war"]))
        p95 = max(float(np.quantile(distance, .95)), 1e-9)
        similarity[pool] = (1 - distance / p95).clip(0, 1)
        prices = x["price"]
        savings = prices[target] - prices
        if domestic_only:
            compatible &= ~x["overseas"]
        if max_cr is not None:
            compatible &= prices <= max_cr
        cheaper = compatible & (savings > 0)
        similar_cheaper = cheaper & (similarity >= .55)
        target_war = x["war"][target]
        retained = x["war"] / target_war if target_war > 0 else np.zeros(len(prices))
        replacement_score = .50 * retained.clip(0, 1) + .30 * similarity + .20 * savings / prices[target]
        deployment = x["phase_capacity"]
        shares = deployment / deployment.sum(axis=1, keepdims=True).clip(min=1e-9)
        overlap = np.minimum(shares, shares[target]).sum(axis=1)

        def shortlist(mask, scores, count=limit):
            candidates = np.flatnonzero(mask)
            rank = np.argsort(-scores[candidates], kind="stable")[:max(0, count)]
            return [twin_row(i) for i in candidates[rank]]

        def twin_row(index):
            row = self._scouting_player(index, include_dna=True)
            age_delta = None if row["age"] is None or target_row["age"] is None else round(
                row["age"] - target_row["age"], 1,
            )
            return row | {
                "similarity_pct": round(float(100 * similarity[index]), 2),
                "below_style_threshold": bool(similarity[index] < .55),
                "retained_war_pct": round(float(100 * retained[index]), 2),
                "phase_overlap_pct": round(float(100 * overlap[index]), 2),
                "savings_cr": round(float(savings[index]), 4), "age_delta": age_delta,
                "shared_traits": self._shared_traits(target, index),
            }

        style_twins = shortlist(compatible, similarity)
        replacements = shortlist(similar_cheaper, replacement_score)
        if len(replacements) < min(3, limit):
            replacements.extend(shortlist(cheaper & ~similar_cheaper, replacement_score, limit - len(replacements)))
        result.update(
            twins=shortlist(similar_cheaper, similarity) if cheaper_only else style_twins,
            style_twins=style_twins,
            cheaper_replacements=replacements,
        )
        return result

    def get_auction_pool(self, limit: int = 100) -> dict:
        """Serve official starting squads and a playable pre-auction release pool."""
        from api.teams import TEAM_COLORS

        x = self._scouting
        batting = self.war.set_index("player_id")[
            ["primary_role", "playing_role", "batting_position", "archetype", "recent_batting_balls", "recent_batting_war"]
        ].to_dict("index")

        def player(record):
            pid = roster_player_id(record)
            index = x["ids"].get(pid)
            if index is None:
                role = record["role"]
                primary_role = "Batter" if role == "Wicketkeeper" else role
                return {
                    "player_id": pid, "display_name": record["name"], "short_name": record["name"],
                    "country": record["country"], "is_overseas": record["is_overseas"],
                    "primary_role": primary_role, "has_ipl_history": False, "lineup_role": primary_role,
                    "natural_batting_position": record["natural_batting_position"], "recent_batting_war": 0.0,
                    "archetype": primary_role, "age": None, "age_phase": None, "form_trend": None,
                    "projected_3yr_war": 0.0, "is_keeper": role == "Wicketkeeper",
                    "fair_cr": FLOOR, "win_now_cr": FLOOR, "recent_war": 0.0,
                    "bowling_overs_cap": 4 if role in {"Bowler", "All-Rounder"} else 0,
                    "dna": dict.fromkeys(SKILLS, 0.0),
                }
            row = x["players"][index]
            fields = ("player_id", "display_name", "short_name", "country", "primary_role",
                      "archetype", "age", "age_phase", "form_trend", "projected_3yr_war", "is_keeper")
            return {field: row[field] for field in fields} | {
                "has_ipl_history": True, "is_overseas": record["is_overseas"],
                "lineup_role": _lineup_role(batting[pid]),
                "natural_batting_position": float(_natural_batting_position(batting[pid])),
                "recent_batting_war": float(batting[pid]["recent_batting_war"]),
                "is_keeper": record.get("is_wicketkeeper", row["is_keeper"]),
                "fair_cr": row["recent_fair_cr"], "win_now_cr": row["win_now_fair_cr"],
                "recent_war": row["recent_war_per_season"], "bowling_overs_cap": 4 if x["can_bowl"][index] else 0,
                "dna": dict(zip(SKILLS, x["dna"][index].tolist())),
            }

        franchises, releases = [], []
        squads = self.get_default_squads()
        for team, roster in load_rosters().items():
            metadata = roster_metadata(team)
            core = [player(record) | {"retention_charge_cr": record["salary_cr"]} for record in roster["retained"]]
            releases.extend(player(record) | {"released_by": team} for record in roster["released"]
                            if roster_player_id(record) in self._auction_pool_ids)
            ids = [x["ids"][row["player_id"]] for row in core if row["has_ipl_history"]]
            venue = roster["home_venue"]
            league = self._league_context(venue)
            ratings = _phase_ratings(x["weighted_skill"][ids].sum(axis=0), x["balls"][ids].sum(axis=0))
            gaps = np.maximum(np.median(league["ratings"], axis=0) - ratings, 0)
            weights = 1 + 5 * gaps * league["weights"]
            short_name = roster["short_name"]
            franchises.append(metadata | {
                "team": team, "short_name": short_name, "home_venue": venue, "color": TEAM_COLORS[short_name],
                "retained_core": core, "key_xi_ids": squads[team]["xi_ids"],
                "remaining_purse_cr": metadata["purse_remaining_cr"],
                "cap_adjustment_cr": roster["cap_adjustment_cr"],
                "overseas_count": SQUAD_OVERSEAS_LIMIT - metadata["overseas_slots_remaining"],
                "gap_weights": dict(zip(SKILLS, (weights / weights.mean()).round(4).tolist())),
            })

        marquee = {
            "Travis Head", "Trent Boult", "Mitchell Starc", "Matheesha Pathirana", "Deepak Chahar", "Lockie Ferguson",
            "Shimron Hetmyer", "Wanindu Hasaranga", "Anrich Nortje", "Abishek Porel", "Nitish Rana", "Jacob Bethell",
        }

        def set_name(lot):
            if lot["display_name"] in marquee:
                return "Marquee"
            index = x["ids"].get(lot["player_id"])
            if lot["primary_role"] == "Bowler":
                return "Spinners" if index is not None and x["spin"][index] else "Fast Bowlers"
            if lot["primary_role"] == "All-Rounder":
                return "All-Rounders"
            return "Powerplay Batters" if index is not None and x["style"][index, 0] >= .40 else "Middle & Finishers"

        sets = ("Marquee", "Powerplay Batters", "Middle & Finishers", "Fast Bowlers", "Spinners", "All-Rounders")
        lots = []
        for lot in releases:
            base = next(bid for bid in (2.0, 1.5, 1.0, .75, .5, FLOOR) if bid <= max(FLOOR, lot["fair_cr"] * .40))
            lots.append(lot | {"set_name": set_name(lot), "base_price_cr": base})
        lots.sort(key=lambda lot: (sets.index(lot["set_name"]), -lot["fair_cr"], lot["player_id"]))

        # Domestic reserves and domestic releases at the price floor cover every
        # league-wide vacancy even when teams spend all of their bidding headroom.
        reserve_lots = [player({"player_id": pid, "is_overseas": False}) | {
            "set_name": "Reserve Players", "base_price_cr": FLOOR, "released_by": None,
        } for pid in self._auction_reserve_ids]
        return {
            "squad_season": SQUAD_SEASON, "roster_context": AUCTION_CONTEXT, "purse_cr": SALARY_CAP_CR,
            "xi_target_cr": 95.0, "overseas_limit": PLAYING_XI_OVERSEAS_LIMIT,
            "squad_overseas_limit": SQUAD_OVERSEAS_LIMIT, "squad_target": SQUAD_LIMIT, "reserve_price_cr": FLOOR,
            "increment_ladder": [{"up_to_cr": ceiling, "increment_cr": step}
                                 for ceiling, step in ((1, .05), (2, .10), (5, .20), (None, .25))],
            "franchises": franchises, "lots": lots[:max(0, limit)], "reserve_lots": reserve_lots,
        }

    @cached_property
    def _league_context(self):
        return lru_cache(maxsize=32)(self._build_league_context)

    def _build_league_context(self, venue, baseline_xis=()):
        x = self._scouting
        squads = dict(baseline_xis) if baseline_xis else {
            team: squad["xi_ids"] for team, squad in self.get_default_squads().items()
        }
        teams = list(squads)
        indexes = np.array([[x["ids"][i] for i in squads[team]] for team in teams])
        war = x["war"][indexes].sum(axis=1)
        ratings = _phase_ratings(x["weighted_skill"][indexes].sum(axis=1), x["balls"][indexes].sum(axis=1))
        weights = np.array(self.metrics["venue_weights"][venue])
        strengths = self._roster_strength(war, ratings, weights)
        # Every pair has complementary win probabilities, including when the league
        # distribution is skewed. Remove each team's match against itself.
        baseline_wins = 14 * (_logistic(strengths[:, None] - strengths).sum(axis=1) - 0.5) / (len(teams) - 1)
        return {
            "teams": teams, "squads": squads, "war": war, "ratings": ratings, "weights": weights, "strengths": strengths,
            "baseline_wins": baseline_wins,
            "playoff_intercept": _probability_intercept(baseline_wins, 0.52, 0.40),
            "title_intercept": _probability_intercept(baseline_wins, 0.44, 0.10),
        }

    @staticmethod
    def _roster_strength(war, ratings, weights):
        # WAR drives the matchup. Phase coverage adds a bounded venue-specific adjustment.
        return 0.24 * (war + 0.85 * np.sum(ratings.clip(-0.30, 0.30) * weights, axis=-1))

    @staticmethod
    def _replacement_fit(scouting, index, constraints):
        row = scouting["players"][index]
        nationality = constraints.get("nationality")
        if nationality and row["is_overseas"] != (nationality == "overseas"):
            return None
        role, specialty = constraints.get("role"), constraints.get("specialty")
        actual_role = row["primary_role"]
        if role and actual_role != role and not (specialty and role == "Bowler" and actual_role == "All-Rounder"):
            return None
        if not specialty:
            return (0, 0.0)
        phase = {"powerplay": 0, "middle": 1, "death": 2}[specialty]
        bowling = role == "Bowler" or (role != "Batter" and actual_role != "Batter")
        share = scouting["style"][index, phase + (6 if bowling else 0)]
        if specialty == "death" and bowling:
            specialist = row["archetype"] == "Death Specialist" or row["specialty"] == "Death Bowler"
            strong_dna = share >= 0.25 and scouting["dna"][index, 5] >= 75
            return (int(specialist), share) if specialist or strong_dna else None
        return (0, share) if share >= 0.30 else None

    def evaluate_roster(self, team_name: str, xi_ids: list[str], venue_canonical: str,
                        cap_cr: float = 120.0, swap_slot_player_id: str | None = None, limit: int = 8,
                        impact_sub_id: str | None = None, *, baseline_xis=(), replacement: dict | None = None) -> dict:
        from api.teams import ABBREVIATIONS

        if len(xi_ids) > 11 or len(set(xi_ids)) != len(xi_ids):
            raise ValueError("Supply up to 11 distinct XI player IDs")
        if not np.isfinite(cap_cr) or cap_cr < 0:
            raise ValueError("cap_cr must be a finite nonnegative price")
        x = self._scouting
        try:
            indexes = np.array([x["ids"][i] for i in xi_ids], dtype=int)
            slot = x["ids"][swap_slot_player_id] if swap_slot_player_id is not None else None
            sub = x["ids"][impact_sub_id] if impact_sub_id is not None else None
        except KeyError as exc:
            raise KeyError(f"Unknown player ID {exc}") from exc
        if slot is not None and swap_slot_player_id not in xi_ids:
            raise ValueError("swap_slot_player_id must be in xi_ids")
        if sub is not None and impact_sub_id in xi_ids:
            raise ValueError("impact_sub_id must be outside the starting XI")
        spend = float(x["price"][indexes].sum())
        overseas = int(x["overseas"][indexes].sum())
        if slot is None and len(xi_ids) == 11:
            overseas_pool = indexes[x["overseas"][indexes]]
            if overseas > 4:
                slot = overseas_pool[np.argmin(x["war"][overseas_pool])]
            elif spend > cap_cr:
                low_war = indexes[x["war"][indexes] <= np.median(x["war"][indexes])]
                slot = low_war[np.argmax(x["price"][low_war])]
            else:
                slot = indexes[np.argmin(x["war"][indexes])]
        impact_slot = slot
        matches_target = True
        if replacement:
            named_slot = x["ids"].get(replacement.get("remove_player_id"))
            has_profile = any(replacement.get(key) for key in ("nationality", "role", "specialty"))
            if named_slot is not None and named_slot in indexes:
                slot = named_slot
            elif has_profile or replacement.get("remove_player_id"):
                matching = [(fit, i) for i in indexes if has_profile
                            if (fit := self._replacement_fit(x, i, replacement)) is not None]
                matches_target = bool(matching)
                slot = max(matching, key=lambda match: match[0])[1] if matches_target else None
        swap_slot_player_id = x["players"][slot]["player_id"] if slot is not None else None
        retained = indexes if slot is None else indexes[indexes != slot]
        post_sub = indexes if sub is None else np.append(indexes[indexes != impact_slot] if impact_slot is not None else indexes, sub)
        sub_overseas = int(sub is not None and x["overseas"][sub])

        def lineup_validity(starting_xi, finishing_xi):
            starting_overseas = x["overseas"][starting_xi].sum(axis=-1)
            finishing_overseas = x["overseas"][finishing_xi].sum(axis=-1)
            bowling_options = x["can_bowl"][finishing_xi].sum(axis=-1)
            return {
                "has_keeper": x["keeper"][starting_xi].any(axis=-1) & x["keeper"][finishing_xi].any(axis=-1),
                "has_20_overs": bowling_options >= 5,
                "bowling_options_count": bowling_options,
                "overseas_compliant": (starting_overseas <= 4) & (finishing_overseas <= 4)
                & ((sub_overseas == 0) | (starting_overseas < 4)),
                "cap_compliant": x["price"][starting_xi].sum(axis=-1) <= cap_cr + 1e-9,
            }

        validity = {flag: value.item() for flag, value in lineup_validity(indexes, post_sub).items()}
        provisional = len(indexes) < 11
        venue = next((v for v in self.metrics["venue_weights"] if v.casefold() == venue_canonical.strip().casefold()), None)
        if venue is None:
            raise ValueError(f"Unknown ground '{venue_canonical}'")
        league = self._league_context(venue, baseline_xis)
        team_key = team_name.strip().casefold()
        team_key = ABBREVIATIONS.get(team_key, team_key).casefold()
        team = next((t for t in league["teams"] if t.casefold() == team_key), None)
        if team is None:
            raise ValueError(f"Unknown IPL franchise '{team_name}'")
        team_index = league["teams"].index(team)
        opponents = np.delete(league["strengths"], team_index)
        reference = league["ratings"]
        weights = league["weights"]
        median = np.median(reference, axis=0)
        xi_war = x["war"][indexes].sum()
        base_balls = x["balls"][indexes].sum(axis=0)
        base_skill = x["weighted_skill"][indexes].sum(axis=0)
        ratings = _phase_ratings(base_skill, base_balls)
        shortage = np.maximum((median - ratings) * weights, 0)
        percentiles = 100 * ((reference < ratings).mean(axis=0) + 0.5 * (reference == ratings).mean(axis=0))
        order = np.argsort(-shortage, kind="stable")[:3]

        def wins(war, balance):
            strength = self._roster_strength(war, balance, weights)
            return 14 * _logistic(strength[..., None] - opponents).mean(axis=-1)

        def playoff(wins_value):
            return _logistic(league["playoff_intercept"] + 0.52 * (wins_value - 7))

        def title(wins_value):
            return _logistic(league["title_intercept"] + 0.44 * (wins_value - 7))

        projected_wins = wins(xi_war, ratings)
        baseline_wins = league["baseline_wins"][team_index]
        projected_playoff = playoff(projected_wins)
        projected_title = title(projected_wins)
        baseline_playoff, baseline_title = playoff(baseline_wins), title(baseline_wins)
        net_prices = x["price"] - (x["price"][slot] if slot is not None else 0)
        eligible = x["active"] & x["available_2027"]
        eligible[indexes] = False
        if sub is not None:
            eligible[sub] = False
        candidates = np.flatnonzero(eligible)
        if replacement:
            price_key = "win_now_fair_cr" if replacement.get("lens") == "1yr" else "recent_fair_cr"
            max_cr = replacement.get("max_cr")
            candidates = np.array([
                i for i in candidates if matches_target and self._replacement_fit(x, i, replacement) is not None
                and (max_cr is None or (x["players"][i][price_key] is not None and x["players"][i][price_key] <= max_cr))
            ], dtype=int)
        swapped_xis = np.column_stack((np.broadcast_to(retained, (len(candidates), len(retained))), candidates))
        if sub is None:
            swapped_post_sub = swapped_xis
        elif slot is not None and slot == impact_slot:
            swapped_post_sub = np.broadcast_to(post_sub, (len(candidates), len(post_sub)))
        else:
            finishing = post_sub[post_sub != slot] if slot is not None else post_sub
            swapped_post_sub = np.column_stack((np.broadcast_to(finishing, (len(candidates), len(finishing))), candidates))
        swapped_validity = lineup_validity(swapped_xis, swapped_post_sub)
        valid_swaps = swapped_validity["cap_compliant"] & swapped_validity["overseas_compliant"]
        # An Impact Sub can strengthen the bowling attack, but keep the starting XI's existing options up to five.
        starting_bowling_floor = min(5, int(x["can_bowl"][indexes].sum()))
        valid_swaps &= x["can_bowl"][swapped_xis].sum(axis=-1) >= starting_bowling_floor
        valid_swaps &= swapped_validity["bowling_options_count"] >= min(5, validity["bowling_options_count"])
        removing_only_keeper = slot is not None and x["keeper"][slot] and not x["keeper"][retained].any()
        repairs = np.zeros(len(candidates), dtype=int)
        for flag, required in (("has_keeper", validity["has_keeper"] or removing_only_keeper),
                               ("has_20_overs", validity["has_20_overs"])):
            if required:
                valid_swaps &= swapped_validity[flag]
            else:
                repairs += swapped_validity[flag]
        candidates, repairs = candidates[valid_swaps], repairs[valid_swaps]
        new_balls = base_balls + x["balls"][candidates]
        new_skill = base_skill + x["weighted_skill"][candidates]
        new_war = xi_war + x["war"][candidates]
        if slot is not None:
            new_balls -= x["balls"][slot]
            new_skill -= x["weighted_skill"][slot]
            new_war -= x["war"][slot]
        new_ratings = _phase_ratings(new_skill, new_balls)
        new_wins = wins(new_war, new_ratings)
        gap_improvement = np.minimum(np.maximum((new_ratings - ratings) * weights, 0), shortage)
        marginal = new_wins - projected_wins
        priority = marginal + 0.4 * gap_improvement.sum(axis=1)
        new_playoff = playoff(new_wins)
        swaps = []
        for j in np.lexsort((-priority, -repairs))[:limit]:
            i = candidates[j]
            row = x["players"][i]
            phase_shares = x["style"][i, [0, 1, 2, 6, 7, 8]]
            eligible = (phase_shares >= 0.18) & (x["weighted_skill"][i] > 0)
            if row["primary_role"] == "Bowler":
                eligible[:3] = False
            elif row["primary_role"] == "Batter":
                eligible[3:] = False
            gains = np.where(eligible, gap_improvement[j], 0.0)
            own_gains = np.where(eligible, np.maximum((new_ratings[j] - ratings) * weights, 0.0), 0.0)
            if gains.max() > 0:
                fit = f"Improves {FIT_NAMES[int(gains.argmax())]} at this venue."
            elif own_gains.max() > 0:
                fit = f"Improves {FIT_NAMES[int(own_gains.argmax())]} at this venue."
            else:
                fit = f"Adds {row['specialty'].lower()} coverage."
            swaps.append({key: row[key] for key in (*SUMMARY_COLUMNS, "is_keeper", *AVAILABILITY_COLUMNS)} | {
                "marginal_wins_added": round(float(marginal[j]), 4),
                "projected_wins_if_swapped": round(float(new_wins[j]), 4),
                "playoff_prob_delta_if_swapped": round(float(new_playoff[j] - projected_playoff), 4)
                if len(indexes) + int(slot is None) == 11 else None,
                "net_cap_delta_cr": round(float(net_prices[i]), 4), "fit_reason": fit,
            })

        projection = {
            "projected_wins": projected_wins, "baseline_wins": baseline_wins, "wins_delta": projected_wins - baseline_wins,
            "playoff_prob": projected_playoff, "baseline_playoff_prob": baseline_playoff,
            "playoff_prob_delta": projected_playoff - baseline_playoff,
            "title_prob": projected_title, "baseline_title_prob": baseline_title,
            "title_prob_delta": projected_title - baseline_title,
            "xi_total_war": xi_war, "baseline_xi_war": league["war"][team_index],
        }
        projection = {key: round(float(value), 4) for key, value in projection.items()}
        projection["is_provisional"] = provisional
        if provisional:
            projection.update(playoff_prob=None, playoff_prob_delta=None, title_prob=None, title_prob_delta=None)
        if sub is None and set(xi_ids) == set(league["squads"][team]):
            projection.update(projected_wins=projection["baseline_wins"], wins_delta=0.0,
                              playoff_prob=projection["baseline_playoff_prob"], playoff_prob_delta=0.0,
                              title_prob=projection["baseline_title_prob"], title_prob_delta=0.0)
        return {
            "team": team, "venue_canonical": venue, "xi_spend_cr": round(spend, 4), "cap_cr": cap_cr,
            "xi_cap_target_cr": max(0, round(cap_cr - 25, 2)), "remaining_cap_cr": round(cap_cr - spend, 4),
            "overseas_count": overseas, "overseas_limit": 4, "cap_compliant": validity["cap_compliant"],
            "overseas_compliant": validity["overseas_compliant"], "swap_slot_player_id": swap_slot_player_id,
            "validity": validity, "impact_sub_id": impact_sub_id,
            "impact_sub_player": self._scouting_player(sub) if sub is not None else None,
            "xi_players": [self._scouting_player(i) for i in indexes],
            "post_sub_xi_players": [self._scouting_player(i) for i in post_sub] if sub is not None else None,
            "balance_matrix": [
                {"dimension": key, "label": SKILL_LABELS[i], "short_label": SKILL_SHORT_LABELS[i],
                 "team_score": round(float(ratings[i]), 4), "league_median": round(float(median[i]), 4),
                 "percentile": round(float(percentiles[i]), 2), "gap_severity": round(float(shortage[i]), 4),
                 "venue_weight": float(weights[i]),
                 "status": "strength" if percentiles[i] >= 65 else "gap" if percentiles[i] < 35 else "average"}
                for i, key in enumerate(SKILLS)
            ],
            "projection": projection,
            "detected_gaps": _gap_summary(order, shortage, weights),
            "suggested_swaps": swaps,
        }

    def optimize_squad_gaps(self, team_name: str, current_xi_ids: list[str], venue_canonical: str,
                            budget_cr: float = 25.0, max_overseas_add: int = 2,
                            role_filter: str | None = None, limit: int = 15) -> dict:
        if not np.isfinite(budget_cr) or budget_cr < 0 or max_overseas_add < 0:
            raise ValueError("Auction budget and overseas allowance must be nonnegative")
        players = self.war.set_index("player_id")
        if len(current_xi_ids) != len(set(current_xi_ids)) or len(current_xi_ids) > 11:
            raise ValueError("Supply up to 11 distinct XI player IDs")
        missing = set(current_xi_ids) - set(players.index)
        if missing:
            raise ValueError(f"Unknown XI player IDs: {', '.join(sorted(missing))}")
        xi = players.loc[current_xi_ids]
        overseas_count = int(xi.is_overseas.sum())
        allowed_overseas = max(0, min(max_overseas_add, 4 - overseas_count))
        reference = np.asarray([self._squad_ratings(players.loc[squad["xi_ids"]])
                                for squad in self.get_default_squads().values()])
        ratings = self._squad_ratings(xi)
        weights = np.asarray(self.metrics["venue_weights"].get(venue_canonical, [1] * len(SKILLS)))
        shortages = (np.median(reference, axis=0) - ratings) * weights
        order = np.argsort(-shortages, kind="stable")[:3]
        detected_gaps = _gap_summary(order, shortages, weights)
        if overseas_count > 4:
            detected_gaps = [
                {"dimension": "overseas", "gap": "Overseas Cap Exceeded", "severity": overseas_count - 4,
                 "venue_weight": 1.0},
                *detected_gaps[:2],
            ]
            order = order[:2]
        available = players[
            (players.last_season >= RECENT) & (players.recent_balls > 0)
            & (players.recent_fair_cr <= budget_cr) & ~players.index.isin(current_xi_ids)
            & players.index.isin(set(retained_teams()) | self._auction_pool_ids)
            & ~players.index.isin(retired_player_ids())
        ]
        if not allowed_overseas:
            available = available[~available.is_overseas]
        available = _with_role(available, role_filter)
        candidates = []
        for candidate in available.itertuples():
            fits = np.array([getattr(candidate, key) for key in SKILLS])
            balls = np.array([getattr(candidate, f"{key}_balls") for key in SKILLS])
            shares = np.array([getattr(candidate, key) for key in (
                "bat_pp_share", "bat_middle_share", "bat_death_share",
                "bowl_pp_share", "bowl_middle_share", "bowl_death_share",
            )])
            eligible = (shares >= 0.18) & (fits > 0) & (balls > 0)
            if candidate.primary_role == "Bowler":
                eligible[:3] = False
            elif candidate.primary_role == "Batter":
                eligible[3:] = False
            remaining_strength = np.maximum(shortages[order], 0)
            contributions = np.maximum(fits[order] - ratings[order], 0) * (balls[order] / (balls[order] + 100))
            bonuses = 12 * contributions * remaining_strength
            eligible_bonuses = np.where(eligible[order], bonuses, 0.0)
            own_strength = np.where(eligible, fits * balls / (balls + 100), 0.0)
            marginal = float(candidate.recent_war_per_season + min(.75, bonuses.sum()))
            price = float(candidate.recent_fair_cr)
            label = display_name(candidate.Index, candidate.full_name, candidate.name)
            if eligible_bonuses.max() > 0:
                reason = f"{label} adds {FIT_NAMES[int(order[np.argmax(eligible_bonuses)])]} at this venue."
            elif own_strength.max() > 0:
                reason = f"{label} adds {FIT_NAMES[int(np.argmax(own_strength))]} at this venue."
            else:
                reason = (f"{label} offers {candidate.specialty.lower()} depth "
                          "based on recent IPL performance.")
            candidates.append({
                "player_id": candidate.Index, "full_name": candidate.full_name, "country": candidate.country,
                **self._availability_2027(candidate.Index, candidate.last_season),
                "primary_role": candidate.primary_role, "specialty": candidate.specialty,
                "is_overseas": bool(candidate.is_overseas), "marginal_wins_added": round(marginal, 4),
                "recent_war_per_season": round(candidate.recent_war_per_season, 4), "fair_auction_cr": price,
                "wins_per_10cr": round(10 * marginal / price, 4), "fit_reason": reason,
            })
        candidates.sort(key=lambda row: (-row["marginal_wins_added"], row["fair_auction_cr"], row["player_id"]))
        shortlist = []
        overseas_left = allowed_overseas
        for player in candidates:
            if len(shortlist) >= limit:
                break
            if player["is_overseas"] and overseas_left == 0:
                continue
            shortlist.append(player)
            overseas_left -= int(player["is_overseas"])
        return {
            "team": team_name, "venue_canonical": venue_canonical, "budget_cr": budget_cr,
            "overseas_count": overseas_count, "overseas_slots_available": allowed_overseas,
            "detected_gaps": detected_gaps, "recommendations": shortlist,
        }


if __name__ == "__main__":
    metrics = IPLMoneyballModel().train()
    print(json.dumps({key: value for key, value in metrics.items() if key != "venue_weights"}, indent=2))
