"""IPL player replacement value, auction prices, and venue-specific squad fit."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import numpy as np
import pandas as pd

from models.common import DEFAULT_DB, DEFAULT_MODEL_DIR, PHASES, ROOT, connect, load_matches, load_players
from models.win_probability import WinProbabilityModel

RECENT = 2023
PRIOR_BALLS = 420.0
CAREER_PRIOR_BALLS = 100.0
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
ROSTER_START = 2025
CORE_SLOTS, OVERSEAS_SLOTS, CORE_PURSE = 150, 40, 950.0
FLOOR, TOP_PRICE = 0.30, 24.0
SKILLS = ("pp_bat", "middle_bat", "death_bat", "pp_bowl", "middle_spin", "death_bowl")
GAP_NAMES = (
    "Powerplay Intent Gap", "Middle-Overs Batting Gap", "Death Batting Gap",
    "Powerplay Bowling Gap", "Spin Attack Gap", "Death Bowling Deficit",
)
FIT_NAMES = (
    "powerplay intent", "middle-overs scoring against spin", "death-overs hitting",
    "powerplay bowling", "middle-overs spin control", "death bowling",
)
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


def _appearances(db_path, season):
    with connect(db_path) as con:
        return con.execute(APPEARANCES_SQL, [season] * 3).df()


def _is_spin(series):
    return series.str.contains("spin", case=False, na=False)


def _roles(players):
    """Classify IPL primary role from actual IPL workload (falling back to profile metadata only for tiny samples)."""
    metadata = players.playing_role.fillna("").str.lower()
    bat = players.batting_balls
    bowl = players.bowling_balls
    total = (bat + bowl).clip(lower=1)
    secondary_share = np.minimum(bat, bowl) / total
    real_allrounder = (bat >= 150) & (bowl >= 150) & (secondary_share >= 0.15)
    real_bowler = (bowl >= 60) & (bowl > 2.0 * bat)
    real_batter = (bat >= 60) & (bat > 2.0 * bowl)
    fallback_allrounder = (bat + bowl < 150) & metadata.str.contains("allrounder")
    fallback_bowler = (bat + bowl < 60) & metadata.eq("bowler")
    return np.select(
        [real_allrounder, real_bowler, real_batter, bowl > bat, fallback_allrounder, fallback_bowler],
        ["All-Rounder", "Bowler", "Batter", "Bowler", "All-Rounder", "Bowler"],
        default="Batter",
    )


def _with_role(frame, role):
    if not role:
        return frame
    key = role.lower().strip().replace("-", "").replace(" ", "")
    roles = {"batter": "Batter", "batting": "Batter", "bowler": "Bowler", "bowling": "Bowler",
             "allrounder": "All-Rounder", "allrounders": "All-Rounder"}
    if key not in roles:
        raise ValueError("role must be Batter, Bowler or All-Rounder")
    return frame[frame.primary_role == roles[key]]


def _recent_war(war):
    recent = war.recent_batting_war + war.recent_bowling_war
    raw = recent / war.recent_seasons.clip(lower=1)
    qualified = war[(war.recent_seasons >= 2) & (war.recent_balls >= 150)]
    role_prior = war.primary_role.map(qualified.groupby("primary_role").war_per_season.median())
    role_prior = role_prior.fillna(qualified.war_per_season.median()).fillna(0.0)

    career_balls = war.balls - war.recent_balls
    career_seasons = war.seasons_active - war.recent_seasons
    career_war = (war.total_war - recent) / career_seasons.clip(lower=1)
    career_weight = career_balls / (career_balls + CAREER_PRIOR_BALLS)
    career_prior = role_prior + career_weight * (career_war - role_prior)
    prior = career_prior.where((career_balls >= 200) & (career_seasons > 0), role_prior)

    # Divide by seasons for the workload estimate and use balls for its reliability.
    weight = war.recent_balls / (war.recent_balls + PRIOR_BALLS)
    active = war.recent_seasons > 0
    war["raw_recent_war_per_season"] = raw.where(active, 0.0)
    war["prior_war_per_season"] = prior
    war["recent_war_per_season"] = (weight * raw + (1.0 - weight) * prior).where(active, 0.0)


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


def _aging_deltas(rows, birth_year, raa_column):
    """Estimate within-player rate changes and first-year selection by age."""
    valid = (rows.balls > 0) & rows.season.between(2008, AGE_AS_OF.year)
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
    available = rows[rows.season < AGE_AS_OF.year].groupby("age")[["balls", raa_column]].sum()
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
    # Convert absolute RAA losses to a relative index on a shared runs-per-ball scale.
    # The soft floor approaches 0.68 continuously even outside the charted ages.
    loss = (_age_distance(ages, peak) @ curvature) / 0.90
    return 0.68 + 0.32 * np.logaddexp(0, (0.32 - loss) / 0.045) / np.logaddexp(0, 0.32 / 0.045)


def _age_projections(war, data, dob, bowling_category):
    birth_year = dob.dt.year
    batting = data["batting_season"]
    bowling = data["bowling_season"]
    fits = {}
    for group, peak_range in PEAK_AGE_RANGES.items():
        rows, raa = (batting, "batting_raa") if group == "batter" else (
            bowling[bowling.bowling_category.str.lower().eq(group)], "bowling_raa"
        )
        fits[group] = _fit_age_curve(_aging_deltas(rows, birth_year, raa), peak_range)

    age = (AGE_AS_OF - war.player_id.map(dob)).dt.days / 365.2425
    war["age"] = age.round(1)
    war["career_stage"] = np.select(
        [war.age.lt(25), war.age.le(31), war.age.gt(31)], CAREER_STAGES, default="Unknown"
    )

    bowling_style = war.player_id.map(bowling_category).str.lower()
    bowling_led = war.primary_role.eq("Bowler") | (
        war.primary_role.eq("All-Rounder") & (war.recent_bowling_balls >= war.recent_batting_balls)
    )
    groups = bowling_style.where(bowling_led, "batter")
    war["age_curve_multiplier"] = 1.0
    for group, fit in fits.items():
        mask = age.notna() & groups.eq(group)
        performance = _age_performance(age[mask].to_numpy()[:, None] + np.arange(3), fit)
        war.loc[mask, "age_curve_multiplier"] = (performance.mean(axis=1) / performance[:, 0]).clip(0.72, 1.15)
    war["projected_3yr_war"] = 3.0 * war.recent_war_per_season * war.age_curve_multiplier
    return {
        "ages": CURVE_AGES.tolist(),
        **{group: _age_performance(CURVE_AGES, fit).round(5).tolist() for group, fit in fits.items()},
        "peak_ages": {group: fit[0] if fit is not None else None for group, fit in fits.items()},
        "method": (
            "Weighted consecutive-season delta method (2008-2026 IPL), adjusting for observed returner "
            "selection. Role-specific peak ranges and curvature regularization stabilize sparse ages."
        ),
    }


def _market_prices(frame, war_column):
    """Clear a league-wide core rotation market, including four overseas slots per XI."""
    demand = (frame[war_column].clip(lower=0) + 0.14) ** 0.73 * frame.scarcity_multiplier
    eligible = frame[frame.last_season >= RECENT].assign(demand=demand)
    eligible = eligible.sort_values(["demand", "player_id"], ascending=[False, True])
    overseas = eligible[eligible.is_overseas].head(OVERSEAS_SLOTS)
    core = pd.concat([eligible[~eligible.is_overseas], overseas]).nlargest(CORE_SLOTS, "demand")
    if core.empty:
        return pd.Series(FLOOR, index=frame.index), 0.0, 0
    target = min(CORE_PURSE, len(core) * TOP_PRICE)
    lo, hi = 0.0, TOP_PRICE / max(float(core.demand.min()), 1e-6)
    for _ in range(40):
        scale = (lo + hi) / 2
        total = (FLOOR + scale * core.demand).clip(upper=TOP_PRICE).sum()
        if total < target:
            lo = scale
        else:
            hi = scale
    prices = (FLOOR + scale * demand).clip(upper=TOP_PRICE)
    # Small-sample or negative WAR players retain their auction base price.
    prices[~prices.index.isin(core.index)] = (
        FLOOR + (prices - FLOOR) * (frame[war_column].clip(0, 0.75) / 0.75)
    )
    return prices.round(2), round(float(prices.loc[core.index].sum()), 2), int(core.is_overseas.sum())


def _win_calibration(db_path, model_dir):
    """Measure a half-win swing about 50% at the death and at innings break."""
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
                   count(*) FILTER (WHERE is_batter_ball AND is_wicket AND player_out_id = batter_id
                                    AND wicket_kind NOT IN ('retired hurt', 'retired out')) AS outs,
                   count(*) FILTER (WHERE is_legal_ball) AS bowl_balls,
                   sum(runs_conceded) AS bowl_runs, sum(is_bowler_wicket::INT) AS wickets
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
    for skill, phase in zip(SKILLS, PHASES * 2):
        batting = skill.endswith("_bat")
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
    ground_cols = ["bat_runs", "bowl_balls", "wickets"]
    by_venue = splits.groupby("venue")[ground_cols].sum()
    death = splits[splits.phase.eq("Death")].groupby("venue")[ground_cols].sum()
    spin_middle = splits[spin & splits.phase.eq("Middle")].groupby("venue")[ground_cols].sum()

    def relative(ground, metric):
        league = ground[metric].sum() / ground.bowl_balls.sum()
        return (ground[metric] + 600 * league) / (ground.bowl_balls + 600) / league

    venue_weights = {}
    for venue in by_venue.index:
        death_factor = float(relative(death, "bat_runs").get(venue, 1))
        spin_factor = float(relative(spin_middle, "wickets").get(venue, 1))
        pp_factor = float(relative(by_venue, "bat_runs").get(venue, 1))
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
    finisher = war.death_bat_balls > 0.43 * (war.pp_bat_balls + war.middle_bat_all_balls + war.death_bat_balls)
    return np.select(
        [bowling_specialist & _is_spin(war.bowling_type), bowling_specialist & death,
         bowling_specialist & war.bowling_type.str.contains("Pace", na=False), finisher,
         war.pp_bat_balls > war.death_bat_balls, war.primary_role.eq("All-Rounder")],
        ["Spin", "Death Bowler", "Pace", "Finisher", "Top Order", "Utility"], default="Middle Order",
    )


def _scarcity(war):
    keys = ["is_overseas", "primary_role", "specialty"]
    available = war[(war.last_season >= RECENT) & (war.balls >= 150)]
    supply = available.groupby(keys).size()
    counts = pd.Series(war.set_index(keys).index.map(supply)).fillna(0).to_numpy()
    empirical = np.clip((12 - counts) * 0.005, -0.06, 0.06)
    premium = np.select(
        [war.is_overseas & war.specialty.isin(["Top Order", "Middle Order"]),
         war.is_overseas, war.primary_role.eq("All-Rounder"),
         war.specialty.isin(["Finisher", "Pace", "Death Bowler"])],
        [.95, 1.0, 1.23, 1.22], default=1.08,
    )
    return np.clip(premium + empirical, 0.90, 1.30).round(3)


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
        war.full_name = war.full_name.fillna(war.name)
        country = war.country.fillna("").str.strip()
        war.country = country.mask(country.eq(""), "Unknown")
        war["nationality_known"] = ~war.country.str.lower().eq("unknown")
        war["is_overseas"] = war.nationality_known & ~war.country.str.lower().eq("india")

        for kind in ("batting", "bowling"):
            stats = data[kind][["player_id", "balls", f"{kind}_raa"]].rename(columns={"balls": f"{kind}_balls"})
            war = war.merge(stats, on="player_id", how="left")
            war[[f"{kind}_balls", f"{kind}_raa"]] = war[[f"{kind}_balls", f"{kind}_raa"]].fillna(0)
        war["balls"] = (war.batting_balls + war.bowling_balls).astype(int)
        war["primary_role"] = _roles(war)
        recent_rpw, innings_rpw, calibration_matches = _win_calibration(self.db_path, directory)
        seasons = pd.concat([data[k][["player_id", "season"]] for k in ("batting_season", "bowling_season")])
        seasons = seasons.drop_duplicates()
        war["seasons_active"] = war.player_id.map(seasons.groupby("player_id").size()).fillna(0).astype(int)
        war["recent_seasons"] = war.player_id.map(seasons[seasons.season >= RECENT].groupby("player_id").size())
        war["recent_seasons"] = war.recent_seasons.fillna(0).astype(int)
        replacement_levels = {}
        # Measure every player's batting against the unified batting replacement bar and every player's
        # bowling against the unified bowling replacement bar (stratified by domestic vs overseas only).
        # Using a separate, weaker bowling bar for all-rounders double-counted their value and inflated
        # part-time/bowling-allrounder WAR on top of the scarcity multiplier.
        for kind in ("batting", "bowling"):
            balls_col, raa_col = f"{kind}_balls", f"{kind}_raa"
            season_stats = data[f"{kind}_season"]
            recent = season_stats[season_stats.season >= RECENT].groupby("player_id")[["balls", raa_col]].sum()
            recent["rate"] = recent[raa_col] / recent.balls.clip(lower=1)
            qualified = war.join(recent[["balls", "rate"]].rename(columns={"balls": "qualification_balls"}),
                                 on="player_id")
            qualified = qualified[qualified.qualification_balls >= 150]
            war[f"recent_{balls_col}"] = war.player_id.map(recent.balls).fillna(0).astype(int)
            fallback = float(qualified.rate.quantile(.2))
            nat_rate = {}
            for overseas in (False, True):
                group = qualified[qualified.is_overseas == overseas]
                level = float(group.rate.quantile(.2)) if len(group) >= 10 else fallback
                nat_rate[overseas] = level
                replacement_levels[f"{kind}:{'overseas' if overseas else 'domestic'}"] = round(level, 5)
            level = np.array([nat_rate[os] for os in war.is_overseas])
            war[f"{kind}_replacement_raa_per_ball"] = level
            war[f"{kind}_rar"] = war[raa_col] - level * war[balls_col]
            war[f"{kind}_war"] = war[f"{kind}_rar"] / innings_rpw
            recent_raa = war.player_id.map(recent[raa_col]).fillna(0)
            war[f"recent_{kind}_war"] = (recent_raa - level * war[f"recent_{balls_col}"]) / innings_rpw
        war["recent_balls"] = war.recent_batting_balls + war.recent_bowling_balls
        war["total_war"] = war.batting_war + war.bowling_war
        war["war_per_season"] = war.total_war / war.seasons_active.clip(lower=1)
        _recent_war(war)
        dob = _player_dobs(players, PLAYER_META).set_axis(players.player_id)
        age_curves = _age_projections(war, data, dob, players.set_index("player_id").bowling_category)
        skills, venue_weights = _skill_profiles(self.db_path, war)
        war = war.merge(skills, on="player_id")
        war["specialty"] = _specialties(war)
        war["scarcity_multiplier"] = _scarcity(war)
        war["fair_auction_cr"], career_purse, _ = _market_prices(war, "war_per_season")
        war["win_now_fair_cr"], win_now_purse, _ = _market_prices(war, "recent_war_per_season")
        war["recent_fair_cr"], recent_purse, overseas = _market_prices(
            war.assign(auction_war=war.projected_3yr_war / 3), "auction_war"
        )
        self.war = war
        self.metrics = {
            "players": len(war), "recent_from": RECENT, "qualified_recent_balls": 150,
            "replacement_percentile": 0.20, "replacement_raa_per_ball": replacement_levels,
            "runs_per_win": round(innings_rpw, 4), "death_runs_per_win": round(recent_rpw, 4),
            "calibration_matches": calibration_matches,
            "run_calibration": "Half-win swing at 50% from venue-weighted win probability slopes at the innings break "
                               "(with unified domestic/overseas replacement bars per discipline).",
            "nationality_unknown": int((~war.nationality_known).sum()),
            "league_purse_cr": 1200, "target_core_purse_cr": CORE_PURSE, "core_slots": CORE_SLOTS,
            "max_core_overseas": OVERSEAS_SLOTS, "recent_core_overseas": overseas,
            "career_core_spend_cr": career_purse, "recent_core_spend_cr": recent_purse,
            "win_now_core_spend_cr": win_now_purse,
            "age_coverage": round(float(war.age.notna().mean()), 4),
            "age_curves": age_curves,
            "venue_weights": venue_weights,
        }
        war.to_parquet(directory / "ipl_war.parquet", index=False)
        (directory / "ipl_moneyball_metrics.json").write_text(json.dumps(self.metrics, indent=2) + "\n", encoding="utf-8")
        return self.metrics

    @classmethod
    def load(cls, model_dir: str | Path = DEFAULT_MODEL_DIR, db_path: str | Path = DEFAULT_DB) -> IPLMoneyballModel:
        model = cls()
        directory = Path(model_dir)
        model.db_path = Path(db_path)
        model.war = pd.read_parquet(directory / "ipl_war.parquet")
        model.metrics = json.loads((directory / "ipl_moneyball_metrics.json").read_text(encoding="utf-8"))
        return model

    def get_age_curves(self) -> dict:
        return deepcopy(self.metrics["age_curves"])

    def get_war_leaderboard(self, role=None, nationality="all", sort="recent_fair_cr", active_since=RECENT,
                            min_balls=150, limit=100, stage: str | None = None) -> list[dict]:
        frame = _with_role(self.war, role)
        nationality = nationality.strip().lower()
        if nationality == "india":
            frame = frame[~frame.is_overseas]
        elif nationality == "overseas":
            frame = frame[frame.is_overseas]
        elif nationality != "all":
            raise ValueError("nationality must be all, india or overseas")
        if sort not in {"recent_fair_cr", "fair_auction_cr", "total_war", "war_per_season", "recent_war_per_season",
                        "batting_war", "bowling_war", "win_now_fair_cr", "projected_3yr_war"} or sort not in frame:
            raise ValueError("Unknown WAR sort")
        if stage is not None:
            stage = stage.strip().capitalize()
            if stage not in CAREER_STAGES:
                raise ValueError("stage must be Ascending, Prime or Veteran")
            if "career_stage" not in frame:
                raise ValueError("Retrain the WAR model to filter by career stage")
            frame = frame[frame.career_stage == stage]
        if active_since is not None:
            frame = frame[frame.last_season >= active_since]
        frame = frame[frame.balls >= min_balls].sort_values([sort, "player_id"], ascending=[False, True])
        columns = list(self.war.columns[:self.war.columns.get_loc("pp_bat")]) + [
            "specialty", "scarcity_multiplier", "fair_auction_cr", "recent_fair_cr",
        ]
        if "win_now_fair_cr" in frame:
            columns.append("win_now_fair_cr")
        return json.loads(frame.head(max(0, limit))[columns].to_json(orient="records"))

    def get_default_squads(self) -> dict[str, dict]:
        if "_squads" in vars(self):
            return deepcopy(self._squads)
        matches = load_matches(self.db_path)
        latest = int(matches.season.max())
        current = matches[matches.season == latest]
        teams = sorted(set(current.team1) | set(current.team2))
        recent = matches[matches.season.between(max(latest - 1, ROSTER_START), latest)]
        with connect(self.db_path) as con:
            league_ids = set(p[0] for p in con.execute("SELECT match_id FROM match_stages WHERE NOT is_playoff").fetchall())
        recent = recent[recent.match_id.isin(league_ids)]
        appearances = _appearances(self.db_path, max(latest - 1, ROSTER_START))
        last_team = (appearances.sort_values(["season", "date", "match_id"])
                     .drop_duplicates("player_id", keep="last").set_index("player_id").team)
        squads = {}
        for team in teams:
            games = recent[(recent.team1 == team) | (recent.team2 == team)]
            home = games.groupby("venue_canonical").agg(games=("match_id", "count"), latest=("season", "max"))
            home = home.sort_values(["games", "latest"], ascending=False).index[0]
            rows = appearances[(appearances.team == team) & (appearances.player_id.map(last_team) == team)].copy()
            rows["appearance_weight"] = np.where(rows.season == latest, 1, 0.25)
            rows["recent_bowl"] = rows.bowling_balls * rows.appearance_weight
            rows = rows.groupby("player_id").agg(
                appearances=("appearance_weight", "sum"), batting_entry=("batting_entry", "median"),
                overs=("recent_bowl", "sum"),
            ).join(self.war.set_index("player_id")[["full_name", "primary_role", "is_overseas", "recent_war_per_season"]])
            rows["rated_bowler"] = rows.overs >= 24
            rows["score"] = rows.appearances + rows.recent_war_per_season.clip(-2, 3) * .7
            rows = rows.reset_index().sort_values(["score", "player_id"], ascending=[False, True])
            selected = []
            overseas = 0
            # Start with five proven bowling options, then select the most-used eligible players.
            for pool, size in ((rows[rows.rated_bowler], 5), (rows, 11)):
                for row in pool.itertuples(index=False):
                    if len(selected) >= size:
                        break
                    if row.player_id not in selected and (not row.is_overseas or overseas < 4):
                        selected.append(row.player_id)
                        overseas += int(row.is_overseas)
            xi = rows.set_index("player_id").loc[selected].reset_index()
            batters = xi.sort_values(["batting_entry", "score"], ascending=[True, False]).player_id.tolist()
            bowlers = xi.sort_values("overs", ascending=False)
            bowlers = bowlers.head(min(6, max(5, int(bowlers.rated_bowler.sum())))).player_id.tolist()
            records = rows.set_index("player_id").loc[batters].reset_index()
            squads[team] = {
                "team": team, "home_venue": home, "venue_canonical": home, "xi_ids": batters,
                "batting_order": batters, "bowling_options": bowlers,
                "reserves": rows[~rows.player_id.isin(selected)].player_id.tolist(),
                "key_xi": records[["player_id", "full_name", "primary_role"]].rename(
                    columns={"primary_role": "role"}
                ).to_dict("records"),
            }
        self._squads = squads
        return deepcopy(squads)

    @staticmethod
    def _squad_ratings(xi):
        balls = xi[[f"{key}_balls" for key in SKILLS]].to_numpy(dtype=float, copy=True)
        balls /= xi.recent_seasons.clip(lower=1).to_numpy()[:, None]
        # Scale skill by typical workload so a few cameos cannot dominate a department.
        exposure = np.divide(balls, balls.sum(axis=0), out=np.zeros_like(balls), where=balls.sum(axis=0) > 0)
        capacity = np.minimum(balls.sum(axis=0) / np.array([340, 180, 210, 340, 230, 270]), 1)
        return (xi[list(SKILLS)].to_numpy() * exposure).sum(axis=0) * capacity - (1 - capacity) * 0.2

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
        detected_gaps = [
            {"dimension": SKILLS[i], "gap": GAP_NAMES[i], "severity": round(float(max(0, shortages[i])), 4),
             "venue_weight": float(weights[i])}
            for i in order
        ]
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
        ]
        if not allowed_overseas:
            available = available[~available.is_overseas]
        available = _with_role(available, role_filter)
        candidates = []
        for candidate in available.itertuples():
            fits = np.array([getattr(candidate, key) for key in SKILLS])
            balls = np.array([getattr(candidate, f"{key}_balls") for key in SKILLS])
            remaining_strength = np.maximum(shortages[order], 0)
            contributions = np.maximum(fits[order] - ratings[order], 0) * (balls[order] / (balls[order] + 100))
            bonuses = 12 * contributions * remaining_strength
            fit_index = int(order[np.argmax(bonuses)]) if bonuses.any() else int(np.argmax(
                np.abs(fits) * balls / (balls + 100)
            ))
            marginal = float(candidate.recent_war_per_season + min(.75, bonuses.sum()))
            price = float(candidate.recent_fair_cr)
            reason = (f"{candidate.full_name} adds {FIT_NAMES[fit_index]} at this venue."
                      if bonuses.any() else f"{candidate.full_name} offers {candidate.specialty.lower()} depth "
                      "based on recent IPL performance.")
            candidates.append({
                "player_id": candidate.Index, "full_name": candidate.full_name, "country": candidate.country,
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
