"""Context-adjusted IPL ball outcomes, batter pacing and match simulation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cached_property
from operator import index
from pathlib import Path
from time import perf_counter

import joblib
import numpy as np
import pandas as pd
from scipy.optimize import minimize

from models.common import (
    BOWLING_TYPES,
    DEFAULT_DB,
    DEFAULT_MODEL_DIR,
    PHASES,
    PHASE_ID,
    TRAIN_LAST_SEASON,
    load_deliveries,
    phase_for_over,
    player_lookup,
)

OUTCOMES = ("0", "1", "2", "3", "4", "6", "W")
BALLS_BUCKETS = ("1-10", "11-20", "21-30", "31+")
OUTCOME_RUNS = np.array([0, 1, 2, 3, 4, 6, 0], dtype=np.int16)
BUCKET_COLUMNS = ("b1_10", "b11_20", "b21_30", "b31_plus")
CONTEXT_KEYS = (
    ("phase", "innings"),
    ("phase", "innings", "balls_faced_bucket", "wickets_bucket"),
    ("phase", "innings", "balls_faced_bucket", "wickets_bucket", "bowling_type"),
)
# Bounds are effective balls in the Dirichlet prior. Splits need more evidence
# than an overall player effect, particularly against an individual bowling type.
SKILL_LAYERS = (
    (("batter_id",), 120, 900),
    (("bowler_id", "bowling_type"), 160, 1200),
    (("batter_id", "bowling_type"), 300, 2400),
    (("batter_id", "balls_faced_bucket"), 180, 1500),
    (("bowler_id", "phase"), 250, 2000),
    (("bowler_id", "phase", "batter_hand"), 350, 2500),
)
VALIDATION_START = 2022
IMPACT_SUB_START = 2023
SIMULATION_ERAS = ("impact_sub", "pre_impact_sub", "all_time")
DEFAULT_ERA = SIMULATION_ERAS[0]
VENUE_HALF_LIFE = 2.0
VENUE_PRIOR_BALLS = 900
WICKET = len(OUTCOMES) - 1
NO_BALL = 8
WICKET_BUCKET_BY_COUNT = np.array([0, 0, 1, 1, 2, 2, 3, 3, 3, 3, 3], dtype=np.intp)
OVER_PHASES = tuple(phase_for_over(over) for over in range(20))
ENTRY_OVERS = (1, 3, 5, 7, 9, 11, 13, 15, 17)
PACING_SORTS = (
    "true_sr_delta", "true_avg_delta", "true_boundary_delta", "true_dot_delta",
    "nbsr", "sr_b1_10", "settling_jump_sr",
)


def _wickets_bucket(wickets):
    return np.searchsorted([2, 4, 6], wickets, side="right")


def _counts_to_probs(counts):
    return counts / counts.sum(axis=-1, keepdims=True)


def _balls_frame(deliveries: pd.DataFrame) -> pd.DataFrame:
    # load_deliveries is already ordered by over and delivery. Wides do not
    # advance this counter, whereas a no-ball faced by the batter does.
    faced = deliveries.is_batter_ball.astype(int)
    by_innings = [deliveries[key] for key in ("match_id", "innings", "batter_id")]
    faced_before = faced.groupby(by_innings, sort=False).cumsum() - faced
    balls = deliveries.loc[deliveries.is_batter_ball].copy()
    balls["balls_faced_before"] = faced_before.loc[balls.index]
    balls["balls_faced_bucket"] = np.minimum(balls.balls_faced_before // 10, 3)
    balls["wickets_bucket"] = _wickets_bucket(balls.team_wickets_before)
    wicket = balls.batter_out | (balls.is_wicket & ~balls.wicket_kind.isin(["retired hurt", "retired not out"]))
    runs = balls.runs_batter
    balls["outcome"] = np.select(
        [wicket, runs == 6, runs == 4, runs >= 3, runs == 2, runs == 1],
        [WICKET, 5, 4, 3, 2, 1],
    )
    return balls


def _key(frame, keys):
    if len(keys) == 1:
        return pd.Index(frame[keys[0]])
    return pd.MultiIndex.from_frame(frame[list(keys)])


def _lookup(table, frame, keys, fallback):
    values = table.reindex(_key(frame, keys)).to_numpy()
    return np.where(np.isnan(values), fallback, values)


def _grouped(frame, keys, values):
    return pd.DataFrame(values, index=_key(frame, keys)).groupby(
        level=list(range(len(keys))), sort=False, dropna=False,
    ).sum()


def _dirichlet_table(frame, keys, observed, parent, weight, strength, *, ratio=False):
    width = observed.shape[1]
    weighted = np.column_stack((observed, parent)) * weight[:, None]
    estimate_strength = isinstance(strength, tuple)
    if estimate_strength:
        squared_weight = weight[:, None] ** 2
        sampling_variance = squared_weight * parent * (1 - parent)
        weighted = np.column_stack((weighted, sampling_variance, squared_weight))
    totals = _grouped(frame, keys, weighted)
    count = totals.to_numpy()[:, :width]
    expected = totals.to_numpy()[:, width:2 * width]
    prior = _counts_to_probs(expected)
    if estimate_strength:
        # Excess Pearson variance estimates how much groups really differ
        # after multinomial sampling noise. Recency weights enter the noise
        # term squared because each outcome was observed once.
        n = count.sum(axis=1)
        sampling_variance = totals.to_numpy()[:, 2 * width:-1]
        dispersion = max(np.sum(((count - expected) ** 2 - sampling_variance) / expected), 1.0)
        signal_exposure = n - totals.to_numpy()[:, -1] / n
        strength = np.clip(np.sum(signal_exposure) * (width - 1) / dispersion - 1, *strength)
    posterior = _counts_to_probs(count + strength * prior)
    values = posterior / prior if ratio else posterior
    return pd.DataFrame(values, index=totals.index), float(strength)


def _fit_era_profiles(balls, observed, context):
    seasons = balls.season.to_numpy()
    profiles = {}
    for era, mask in zip(SIMULATION_ERAS, (
        seasons >= IMPACT_SUB_START, seasons < IMPACT_SUB_START, np.ones(len(seasons), dtype=bool),
    )):
        if not mask.any():
            continue
        frame, outcomes, expected = balls.loc[mask], observed[mask], context[mask]
        counts = outcomes.sum(axis=0)
        baseline = _counts_to_probs(counts + 1)
        multiplier = baseline / _counts_to_probs(expected.sum(axis=0) + 1)
        era_context = _counts_to_probs(expected * multiplier)
        # Center ground effects on the league in the seasons they actually
        # hosted, so a venue active only recently does not inherit league growth.
        season, _ = _dirichlet_table(
            frame, ("season",), outcomes, era_context, np.ones(len(frame)), 600, ratio=True,
        )
        season_context = _counts_to_probs(era_context * _lookup(season, frame, ("season",), 1))
        weight = 0.5 ** ((int(frame.season.max()) - frame.season.to_numpy()) / VENUE_HALF_LIFE)
        venue, _ = _dirichlet_table(
            frame, ("venue_canonical",), outcomes, season_context, weight, VENUE_PRIOR_BALLS, ratio=True,
        )
        profiles[era] = {"baseline": baseline, "multiplier": multiplier, "venue": venue}
    return profiles


def _era_context(layers, balls, context, era=None):
    profiles = layers["era_profiles"]
    if era is not None:
        profile = profiles.get(era, profiles["all_time"])
        venue = _lookup(profile["venue"], balls, ("venue_canonical",), 1)
        return _counts_to_probs(context * profile["multiplier"] * venue)
    result = np.empty_like(context)
    impact = balls.season.to_numpy() >= IMPACT_SUB_START
    for name, mask in (("impact_sub", impact), ("pre_impact_sub", ~impact)):
        if mask.any():
            result[mask] = _era_context(layers, balls.loc[mask], context[mask], name)
    return result


def _fit_layers(balls, skill_priors=None):
    years_ago = int(balls.season.max()) - balls.season.to_numpy()
    context_weight = 0.5 ** (years_ago / 3.0)
    player_weight = 0.5 ** (years_ago / 6.0)
    observed = np.eye(len(OUTCOMES))[balls.outcome.to_numpy()]
    league = _counts_to_probs(context_weight @ observed + 1)
    context = np.broadcast_to(league, observed.shape)
    context_tables = []
    for keys, strength in zip(CONTEXT_KEYS, (100, 140, 180)):
        table, _ = _dirichlet_table(balls, keys, observed, context, context_weight, strength)
        context_tables.append(table)
        context = _lookup(table, balls, keys, context)

    layers = {"league": league, "context": context_tables, "era_profiles": _fit_era_profiles(balls, observed, context)}
    conditional = _era_context(layers, balls, context)
    skill = []
    priors = []
    for i, (keys, lo, hi) in enumerate(SKILL_LAYERS):
        strength = (lo, hi) if skill_priors is None else skill_priors[i]
        table, concentration = _dirichlet_table(balls, keys, observed, conditional, player_weight, strength, ratio=True)
        skill.append(table)
        priors.append(concentration)
        conditional = _counts_to_probs(conditional * _lookup(table, balls, keys, 1))
    return layers | {"skill": skill, "skill_priors": priors}


def _components(layers, balls, era=None):
    context = layers["league"]
    for keys, table in zip(CONTEXT_KEYS, layers["context"]):
        context = _lookup(table, balls, keys, context)
    context = _era_context(layers, balls, context, era)
    shifts = np.stack([
        np.log(_lookup(table, balls, keys, 1))
        for (keys, _, _), table in zip(SKILL_LAYERS, layers["skill"])
    ], axis=-1)
    return context, shifts


def _predict(context, shifts, weights):
    return _counts_to_probs(context * np.exp(shifts @ weights))


def _fit_weights(balls):
    """Learn layer trust from future seasons within the training period."""
    early = balls[balls.season < VALIDATION_START]
    validation = balls[balls.season.between(VALIDATION_START, TRAIN_LAST_SEASON)]
    context, shifts = _components(_fit_layers(early), validation)
    selected = np.arange(len(validation)), validation.outcome.to_numpy()
    actual_shifts = shifts[selected]
    initial = np.ones(shifts.shape[-1])

    def objective(weights):
        probs = _predict(context, shifts, weights)
        penalty = 0.0001 * np.sum((weights - 1) ** 2)
        gradient = (np.einsum("ij,ijk->k", probs, shifts) - actual_shifts.sum(axis=0)) / len(probs)
        return -np.log(probs[selected]).mean() + penalty, gradient + 0.0002 * (weights - 1)

    result = minimize(objective, initial, jac=True, bounds=[(0, 1.5)] * len(initial), method="L-BFGS-B")
    if not result.success:
        raise RuntimeError(f"Could not fit ball outcome weights: {result.message}")
    return result.x


def _evaluate(balls, weights, layers):
    train = balls[balls.season <= TRAIN_LAST_SEASON]
    test = balls[balls.season > TRAIN_LAST_SEASON]
    context, shifts = _components(layers, test)
    prediction = _predict(context, shifts, weights)
    observed = np.eye(len(OUTCOMES))[test.outcome.to_numpy()]
    league = _counts_to_probs(np.bincount(train.outcome, minlength=len(OUTCOMES)) + 1)
    metrics = {
        "train_seasons": sorted(map(int, train.season.unique())),
        "test_seasons": sorted(map(int, test.season.unique())),
        "test_balls": len(test),
        "validation_seasons": sorted(map(int, train.loc[train.season >= VALIDATION_START, "season"].unique())),
        "skill_weights": dict(zip(("/".join(keys) for keys, _, _ in SKILL_LAYERS), weights.tolist())),
        "skill_prior_balls": dict(zip(("/".join(keys) for keys, _, _ in SKILL_LAYERS), layers["skill_priors"])),
    }
    for name, probs in (("league_baseline", league), ("context_only", context), ("model", prediction)):
        metrics[name] = {
            "multiclass_logloss": float(-np.mean(np.sum(observed * np.log(probs), axis=1))),
            "multiclass_brier": float(np.mean(np.sum((probs - observed) ** 2, axis=1))),
            "expected_runs_rmse": float(np.sqrt(np.mean((probs @ OUTCOME_RUNS - test.runs_batter) ** 2))),
        }
    metrics["improvement_vs_league_pct"] = {
        key: 100 * (base - metrics["model"][key]) / base for key, base in metrics["league_baseline"].items()
    }
    metrics["outcome_calibration"] = {
        outcome: {"predicted_mean_prob": float(p), "actual_frequency": float(y)}
        for outcome, p, y in zip(OUTCOMES, prediction.mean(axis=0), observed.mean(axis=0))
    }
    return metrics


def _pacing_expected(balls, exposure, values, *, by_settling=False):
    """Shrink ground rates, then match actual totals in each all-venue context."""
    context = ("era_bucket", "innings", "phase", "wickets_bucket")
    if by_settling:
        context += ("balls_faced_bucket",)
    ground = context + ("venue_canonical",)
    observations = np.column_stack((exposure, values))
    totals = _grouped(balls, context, observations)
    cells = _grouped(balls, ground, observations)
    ground_context = cells.index.droplevel(-1)
    parent = totals.reindex(ground_context).to_numpy(dtype=float)
    cell_counts = cells.to_numpy()[:, :1]
    parent_rates = np.divide(
        parent[:, 1:], parent[:, :1], out=np.zeros_like(parent[:, 1:]), where=parent[:, :1] > 0,
    )
    rates = (cells.to_numpy()[:, 1:] + 200 * parent_rates) / (cell_counts + 200)
    smoothed = pd.DataFrame(rates * cell_counts, index=ground_context).groupby(
        level=list(range(len(context))), sort=False,
    ).sum().reindex(totals.index).to_numpy()
    scale = np.divide(totals.to_numpy()[:, 1:], smoothed, out=np.ones_like(smoothed), where=smoothed > 0)
    rates *= pd.DataFrame(scale, index=totals.index).reindex(ground_context).to_numpy()
    return pd.DataFrame(rates, index=cells.index).reindex(_key(balls, ground)).to_numpy() * exposure[:, None]


def _rate(numerator, denominator, scale=1):
    return scale * numerator / denominator if denominator else None


def _pacing_table(balls, deliveries, players):
    innings_keys = ["match_id", "innings", "batter_id"]
    final_ball = balls.drop_duplicates(innings_keys, keep="last")
    dismissed = deliveries.loc[
        deliveries.is_wicket & ~deliveries.wicket_kind.isin(["retired hurt", "retired not out"]),
    ].assign(batter_id=lambda rows: rows.player_out_id).drop_duplicates(innings_keys)
    dismissal_keys = _key(dismissed, innings_keys)
    # The last ball faced supplies the batter's pacing bucket even when the
    # dismissal itself came at the non-striker's end or off a wide.
    last_faced_keys = _key(final_ball, innings_keys)
    dismissals = final_ball.index[last_faced_keys.isin(dismissal_keys)]
    recorded = balls.assign(
        exposure=1, dismissals=balls.index.isin(dismissals).astype(int),
        boundary=balls.is_boundary.astype(int), dot=(balls.runs_batter == 0).astype(int),
    )
    # A batter can be dismissed before facing a delivery. Count the dismissal
    # in the first bucket with zero exposure, including for context calibration.
    zero_ball = dismissed.loc[~dismissal_keys.isin(last_faced_keys)].assign(
        exposure=0, dismissals=1, runs_batter=0, boundary=0, dot=0, balls_faced_bucket=0,
    )
    zero_ball["wickets_bucket"] = _wickets_bucket(zero_ball.team_wickets_before)
    contexts = pd.concat([recorded, zero_ball], ignore_index=True)
    stat = contexts[innings_keys + [
        "balls_faced_bucket", "exposure", "runs_batter", "over_num", "phase", "dismissals", "boundary", "dot",
    ]].copy()
    exposure = stat.exposure.to_numpy()
    stat["boundary_runs"] = stat.runs_batter * stat.boundary
    stat[["xr", "xw", "xb", "xd"]] = _pacing_expected(
        contexts, exposure, stat[["runs_batter", "dismissals", "boundary", "dot"]].to_numpy(),
    )
    stat["xr_bucket"] = _pacing_expected(
        contexts, exposure, stat[["runs_batter"]].to_numpy(), by_settling=True,
    ).ravel()
    rows = []
    for player_id, d in stat.groupby("batter_id", sort=False):
        entry = d[d.exposure > 0].drop_duplicates(["match_id", "innings"])
        total = d.sum(numeric_only=True)
        n = int(total.exposure)
        runs, dis, boundaries, dots = (int(total[col]) for col in ("runs_batter", "dismissals", "boundary", "dot"))
        raw_avg = _rate(runs, dis)
        expected_avg = _rate(total.xr, total.xw)
        avg_delta = raw_avg - expected_avg if raw_avg is not None and expected_avg is not None else None
        boundary_delta = _rate(boundaries - total.xb, n, 100)
        dot_delta = _rate(dots - total.xd, n, 100)
        if not n:
            quadrant = "Below Par"
        elif boundary_delta >= 0:
            quadrant = "Elite Destroyer" if dot_delta <= 0 else "Power Hitter"
        elif dot_delta <= 0:
            quadrant = "Strike Rotator"
        elif avg_delta is not None and avg_delta >= 0:
            quadrant = "Anchor / Accumulator"
        else:
            quadrant = "Below Par"
        row = {
            **{key: players[player_id][key] for key in ("player_id", "full_name", "name", "batting_hand")},
            "innings": len(d.drop_duplicates(["match_id", "innings"])), "balls": n, "runs": runs, "dismissals": dis,
            "raw_sr": _rate(runs, n, 100), "expected_sr": _rate(total.xr, n, 100),
            "true_sr_delta": _rate(runs - total.xr, n, 100),
            "raw_avg": raw_avg, "expected_avg": expected_avg, "true_avg_delta": avg_delta,
            "raw_boundary_pct": _rate(boundaries, n, 100), "expected_boundary_pct": _rate(total.xb, n, 100),
            "true_boundary_delta": boundary_delta, "raw_dot_pct": _rate(dots, n, 100),
            "expected_dot_pct": _rate(total.xd, n, 100), "true_dot_delta": dot_delta,
            "nbsr": _rate(runs - total.boundary_runs, n - boundaries, 100),
            "balls_per_boundary": _rate(n, boundaries), "kimber_quadrant": quadrant,
            "median_entry_over": float(entry.over_num.median() + 1) if len(entry) else None,
            **{f"pct_{label}_entries": _rate(int((entry.phase == phase).sum()), len(entry), 100)
               for phase, label in zip(PHASES, ("pp", "mid", "death"))},
        }
        buckets = []
        for i, (bucket, suffix) in enumerate(zip(BALLS_BUCKETS, BUCKET_COLUMNS)):
            split = d[d.balls_faced_bucket == i]
            n_split, split_runs = int(split.exposure.sum()), int(split.runs_batter.sum())
            sr = _rate(split_runs, n_split, 100)
            expected = _rate(float(split.xr_bucket.sum()), n_split, 100)
            delta = sr - expected if n_split else None
            buckets.append({
                "bucket": bucket, "balls": n_split, "runs": split_runs,
                "dismissals": int(split.dismissals.sum()), "sr": sr,
                "expected_sr": expected, "true_sr_delta": delta,
                "boundary_pct": _rate(int(split.boundary.sum()), n_split, 100),
                "dot_pct": _rate(int(split["dot"].sum()), n_split, 100),
                "dismissal_pct": _rate(int(split.dismissals.sum()), n_split, 100),
            })
            row.update({f"sr_{suffix}": sr, f"true_sr_{suffix}": delta, f"balls_{suffix}": n_split})
        set_balls = buckets[1]["balls"] + buckets[2]["balls"]
        set_runs = buckets[1]["runs"] + buckets[2]["runs"]
        row["settling_jump_sr"] = 100 * set_runs / set_balls - row["sr_b1_10"] if set_balls else None
        row["buckets_json"] = json.dumps(buckets, allow_nan=False)
        rows.append(row)
    return pd.DataFrame(rows).sort_values("balls", ascending=False, ignore_index=True)


def _fit_extras(deliveries, balls):
    weight = 0.5 ** ((int(deliveries.season.max()) - deliveries.season.to_numpy()) / 4.0)
    extra_runs = deliveries.runs_extras.clip(1, 7).to_numpy()
    delivery = np.select([deliveries.is_wide, deliveries.is_noball], [extra_runs, extra_runs + 7])
    legal_dot = deliveries.is_legal_ball & (deliveries.runs_batter == 0) & ~deliveries.is_wicket
    legal_extra = deliveries.runs_extras.clip(0, 7).to_numpy()[legal_dot]
    distributions = {}
    for name, frame, events, weights, width in (
        ("delivery", deliveries, delivery, weight, 15),
        ("legal_dot", deliveries[legal_dot], legal_extra, weight[legal_dot], 8),
    ):
        observed = np.eye(width)[events]
        league = _counts_to_probs(weights @ observed + 0.01)
        keys = ("phase", "bowling_type")
        context, _ = _dirichlet_table(frame, keys, observed, np.broadcast_to(league, observed.shape), weights, 180)
        expected = _lookup(context, frame, keys, league)
        bowler_keys = ("bowler_id",)
        bowler, _ = _dirichlet_table(frame, bowler_keys, observed, expected, weights, 300, ratio=True)
        expected = _counts_to_probs(expected * _lookup(bowler, frame, bowler_keys, 1))
        phase_keys = ("bowler_id", "phase")
        phase, _ = _dirichlet_table(frame, phase_keys, observed, expected, weights, 450, ratio=True)
        distributions[name] = (league, context.to_dict("index"), bowler.to_dict("index"), phase.to_dict("index"))

    no_ball = balls.loc[balls.is_noball & (balls.outcome != WICKET), "outcome"]
    distributions["no_ball_hit"] = np.cumsum(_counts_to_probs(np.bincount(no_ball, minlength=WICKET) + 1))
    wickets = balls[(balls.outcome == WICKET) & balls.is_legal_ball]
    wicket_kinds = np.column_stack((wickets.is_bowler_wicket, wickets.player_out_id != wickets.batter_id))
    rates = (wicket_kinds.sum(axis=0) + 1) / (len(wickets) + 2)
    phase_sum = _grouped(wickets, ("phase",), np.column_stack((np.ones(len(wickets)), wicket_kinds)))
    distributions["wicket_credit"] = {
        phase: tuple((row.iloc[1:] + 100 * rates) / (row.iloc[0] + 100))
        for phase, row in phase_sum.iterrows()
    }
    return distributions


def _extras_cdf(tables, phase, bowling_type, bowler_id):
    league, context, bowler, split = tables
    probabilities = context.get((phase, bowling_type))
    probs = league.copy() if probabilities is None else np.fromiter(probabilities.values(), dtype=float)
    for adjustment in (bowler.get(bowler_id), split.get((bowler_id, phase))):
        if adjustment is not None:
            probs *= np.fromiter(adjustment.values(), dtype=float)
    cdf = np.cumsum(_counts_to_probs(probs))
    cdf[-1] = 1
    return cdf


def _grid_values(table, keys, axes, default):
    """Look up only the axes each layer depends on and broadcast the rest."""
    fields = [axes[key] for key in keys]
    shape = [1] * 5
    for axis, labels in fields:
        if axis is not None:
            shape[axis] = len(labels)
    cells = []
    for coord in np.ndindex(*shape):
        key = tuple(labels[coord[axis] if axis is not None else 0] for axis, labels in fields)
        cells.append(table.get(key[0] if len(key) == 1 else key, default))
    return np.asarray(cells).reshape(*shape, len(OUTCOMES))


def _entry_states(deliveries, balls):
    starts = deliveries.drop_duplicates(["match_id", "innings", "over_num"])
    # The surviving partner may already be set when the new batter walks in.
    faced = balls[["match_id", "innings", "batter_id", "balls_faced_before"]].rename(
        columns={"batter_id": "non_striker_id"},
    )
    prior = pd.merge_asof(
        starts[["match_id", "innings", "non_striker_id", "over_num", "team_wickets_before"]],
        faced, left_index=True, right_index=True, by=["match_id", "innings", "non_striker_id"],
        allow_exact_matches=False,
    )
    prior["partner_balls"] = prior.balls_faced_before.add(1).fillna(0)
    states = prior.groupby(["innings", "over_num"])[["team_wickets_before", "partner_balls"]].median()
    return {key: tuple(map(int, np.rint(row))) for key, row in states.iterrows()}


def _phase_usage(deliveries, player_key):
    legal = deliveries[deliveries.is_legal_ball]
    counts = pd.crosstab(legal[player_key], legal.phase).reindex(columns=PHASES, fill_value=0)
    phase_share = np.array([6, 9, 5]) / 20
    smoothed = (counts + 30 * phase_share).div(counts.sum(axis=1) + 30, axis=0)
    return {key: row for key, row in zip(smoothed.index, smoothed.to_numpy() / phase_share)}


@dataclass
class _Innings:
    runs: np.ndarray
    wickets: np.ndarray
    over_scores: np.ndarray
    over_active_frac: np.ndarray
    batter_runs: np.ndarray
    batter_balls: np.ndarray
    batter_boundaries: np.ndarray
    batter_dismissed: np.ndarray
    bowler_balls: np.ndarray
    bowler_runs: np.ndarray
    bowler_wickets: np.ndarray


def _sample_innings(
    tables, batting_size, bowling_size, plan, n_sims, seed, *, target=None,
    start_over=0, start_wickets=0, partner_balls=0,
):
    """Advance independent chase and all-out states, one delivery at a time."""
    outcome_cdf, delivery_cdf, dot_cdf, no_ball_cdf, wicket_credit = tables
    runs = np.zeros(n_sims, dtype=np.int16)
    wickets = np.full(n_sims, start_wickets, dtype=np.int8)
    over_scores = np.zeros((20, n_sims), dtype=np.int16)
    over_active_frac = np.zeros(20)
    batter_runs = np.zeros((n_sims, batting_size), dtype=np.int16)
    batter_balls = np.zeros_like(batter_runs)
    batter_boundaries = np.zeros_like(batter_runs)
    batter_dismissed = np.zeros(batter_runs.shape, dtype=bool)
    bowler_balls = np.zeros((n_sims, bowling_size), dtype=np.int16)
    bowler_runs = np.zeros_like(bowler_balls)
    bowler_wickets = np.zeros_like(bowler_balls)
    striker = np.full(n_sims, start_wickets + 1 if start_wickets else 0, dtype=np.int8)
    partner = np.full(n_sims, start_wickets if start_wickets else 1, dtype=np.int8)
    batter_balls[:, partner[0]] = partner_balls
    next_in = np.full(n_sims, start_wickets + 2, dtype=np.int8)
    free_hit = np.zeros(n_sims, dtype=bool)
    active = np.arange(n_sims)

    # Fixed by legal slot, attempt and trajectory. A wide or a chase that ends
    # early in one scenario cannot shift the other scenario's random draws.
    rng = np.random.default_rng(seed)
    random = rng.random(((20 - start_over) * 6, 4, 3, n_sims), dtype=np.float32)
    for over in range(start_over, 20):
        over_active_frac[over] = active.size / n_sims
        bowler = plan[over]
        over_cdf = outcome_cdf[over]
        over_delivery = delivery_cdf[over]
        over_dot = dot_cdf[over]
        credit, non_striker_wicket = wicket_credit[over]
        for ball in range(6):
            pending = active
            slot = (over - start_over) * 6 + ball
            attempt = 0
            while pending.size:
                if attempt < random.shape[1]:
                    draws = random[slot, attempt]
                else:
                    draws = np.random.default_rng([seed, slot, attempt]).random((3, n_sims))
                event_draw, outcome_draw, detail_draw = (draws[i, pending] for i in range(3))
                delivery = np.searchsorted(over_delivery, event_draw, side="right")
                legal = delivery == 0
                wide = (delivery > 0) & (delivery < NO_BALL)
                no_ball = delivery >= NO_BALL
                strike = striker[pending]
                age = np.minimum(batter_balls[pending, strike] // 10, 3)
                current_wickets = WICKET_BUCKET_BY_COUNT[wickets[pending]]
                cdf = over_cdf[strike, age, current_wickets]
                legal_draw = np.where(free_hit[pending], outcome_draw * cdf[:, WICKET - 1], outcome_draw)
                # Count crossed thresholds without an axis reduction for each
                # trajectory. The final CDF value is always 1.
                outcome = (legal_draw >= cdf[:, 0]).astype(np.int8)
                for threshold in range(1, WICKET):
                    outcome += legal_draw >= cdf[:, threshold]
                outcome[no_ball] = np.searchsorted(no_ball_cdf, outcome_draw[no_ball])
                bat_runs = np.where(wide, 0, OUTCOME_RUNS[outcome])
                count_bat = ~wide
                batter_runs[pending, strike] += bat_runs
                batter_balls[pending, strike] += count_bat
                batter_boundaries[pending, strike] += count_bat & ((outcome == 4) | (outcome == 5))
                dot = legal & (outcome == 0)
                byes = np.zeros(len(pending), dtype=np.int8)
                byes[dot] = np.searchsorted(over_dot, detail_draw[dot])
                extras = np.where(no_ball, delivery - 7, delivery)
                total = bat_runs + extras + byes
                runs[pending] += total
                bowler_runs[pending, bowler] += bat_runs + extras
                bowler_balls[pending, bowler] += legal
                free_hit[pending] = no_ball | (wide & free_hit[pending])

                out = legal & (outcome == WICKET)
                out_ids = pending[out]
                out_partner = detail_draw[out] >= 1 - non_striker_wicket
                striker_out = out_ids[~out_partner]
                partner_out = out_ids[out_partner]
                batter_dismissed[striker_out, striker[striker_out]] = True
                batter_dismissed[partner_out, partner[partner_out]] = True
                bowler_wickets[out_ids, bowler] += detail_draw[out] < credit
                wickets[out_ids] += 1
                striker[striker_out] = next_in[striker_out]
                partner[partner_out] = next_in[partner_out]
                next_in[out_ids] += 1

                odd = pending[(total - ~legal) % 2 != 0]
                striker[odd], partner[odd] = partner[odd], striker[odd]
                stopped = wickets[pending] >= batting_size - 1
                if target is not None:
                    stopped |= runs[pending] > target[pending]
                if stopped.any():
                    active = active[(wickets[active] < batting_size - 1)]
                    if target is not None:
                        active = active[runs[active] <= target[active]]
                pending = pending[~legal & ~stopped]
                attempt += 1
        striker[active], partner[active] = partner[active], striker[active]
        over_scores[over] = runs
    return _Innings(
        runs, wickets, over_scores, over_active_frac, batter_runs, batter_balls, batter_boundaries, batter_dismissed,
        bowler_balls, bowler_runs, bowler_wickets,
    )


# Cricsheet directory names are resolved against the loaded players table.
PRESETS = (
    (
        "mi-2020-csk-2023", "MI 2020 Dynasty vs CSK 2023 Champions", "Wankhede Stadium, Mumbai",
        ("MI 2020 Dynasty",
         "Q de Kock|RG Sharma|SA Yadav|Ishan Kishan|HH Pandya|KA Pollard|KH Pandya|JL Pattinson|RD Chahar|TA Boult|JJ Bumrah",
         "TA Boult|JJ Bumrah|RD Chahar|KH Pandya|JL Pattinson|KA Pollard"),
        ("CSK 2023 Champions",
         "RD Gaikwad|DP Conway|AM Rahane|S Dube|AT Rayudu|RA Jadeja|MS Dhoni|DL Chahar|M Theekshana|TU Deshpande|M Pathirana",
         "DL Chahar|RA Jadeja|M Theekshana|TU Deshpande|M Pathirana"),
    ),
    (
        "icons-modern", "All-Time IPL Icons XI vs Modern 2024-26 Powerhouse XI", "M. Chinnaswamy Stadium, Bengaluru",
        ("All-Time IPL Icons XI",
         "CH Gayle|V Kohli|SK Raina|AB de Villiers|SR Watson|MS Dhoni|KA Pollard|R Ashwin|YS Chahal|DW Steyn|SL Malinga",
         "DW Steyn|SL Malinga|YS Chahal|R Ashwin|SR Watson|KA Pollard"),
        ("Modern 2024-26 Powerhouse XI",
         "TM Head|Abhishek Sharma|SA Yadav|N Pooran|H Klaasen|HH Pandya|AR Patel|Rashid Khan|JJ Bumrah|Arshdeep Singh|M Pathirana",
         "JJ Bumrah|Arshdeep Singh|M Pathirana|Rashid Khan|AR Patel|HH Pandya"),
    ),
    (
        "spin-pace", "Spin Masters XI vs Pace Express XI", "M. A. Chidambaram Stadium, Chennai",
        ("Spin Masters XI",
         "JC Buttler|SP Narine|SV Samson|SA Yadav|N Pooran|RA Jadeja|Rashid Khan|R Ashwin|Kuldeep Yadav|CV Varun|YS Chahal",
         "SP Narine|RA Jadeja|Rashid Khan|R Ashwin|Kuldeep Yadav|CV Varun|YS Chahal"),
        ("Pace Express XI",
         "DA Warner|Q de Kock|V Kohli|AB de Villiers|HH Pandya|AD Russell|JC Archer|MA Starc|DW Steyn|SL Malinga|JJ Bumrah",
         "MA Starc|DW Steyn|SL Malinga|JJ Bumrah|JC Archer|AD Russell|HH Pandya"),
    ),
    (
        "rcb-kkr-legends", "RCB Legends XI vs KKR Legends XI", "Eden Gardens, Kolkata",
        ("RCB Legends XI",
         "CH Gayle|V Kohli|AB de Villiers|GJ Maxwell|KD Karthik|SR Watson|HV Patel|YS Chahal|Mohammed Siraj|DW Steyn|R Vinay Kumar",
         "Mohammed Siraj|DW Steyn|YS Chahal|HV Patel|R Vinay Kumar|SR Watson"),
        ("KKR Legends XI",
         "G Gambhir|RV Uthappa|JH Kallis|SS Iyer|YK Pathan|RK Singh|AD Russell|SP Narine|CV Varun|Kuldeep Yadav|UT Yadav",
         "UT Yadav|JH Kallis|SP Narine|CV Varun|Kuldeep Yadav|AD Russell"),
    ),
)


class BallSimulatorModel:
    def train(self, db_path: str | Path = DEFAULT_DB, out_dir: str | Path = DEFAULT_MODEL_DIR) -> dict:
        deliveries = load_deliveries(db_path)
        balls = _balls_frame(deliveries)
        self.weights = _fit_weights(balls)
        evaluation_layers = _fit_layers(balls[balls.season <= TRAIN_LAST_SEASON])
        self.metrics = _evaluate(balls, self.weights, evaluation_layers)
        # Update the counts for serving while keeping the learned priors and
        # log-ratio weights fixed at their pre-holdout values.
        self.layers = _fit_layers(balls, evaluation_layers["skill_priors"])
        self.metrics["serving_era_outcome_baselines"] = {
            era: dict(zip(OUTCOMES, profile["baseline"].tolist()))
            for era, profile in self.layers["era_profiles"].items()
        }
        self.__dict__.pop("_simulation_lookups", None)
        self.players = player_lookup(db_path)
        self.extras = _fit_extras(deliveries, balls)
        self.entry_states = _entry_states(deliveries, balls)
        self.phase_usage = _phase_usage(deliveries, "bowler_id")
        self.type_usage = _phase_usage(deliveries, "bowling_type")
        self.pacing = _pacing_table(balls, deliveries, self.players)

        output = Path(out_dir)
        output.mkdir(parents=True, exist_ok=True)
        joblib.dump(
            {key: value for key, value in vars(self).items() if key != "pacing"},
            output / "ball_simulator.joblib", compress=3,
        )
        self.pacing.to_parquet(output / "batter_pacing.parquet", index=False)
        (output / "ball_simulator_metrics.json").write_text(json.dumps(self.metrics, indent=2) + "\n", encoding="utf-8")
        return self.metrics

    @classmethod
    def load(cls, model_dir: str | Path = DEFAULT_MODEL_DIR) -> BallSimulatorModel:
        model = cls()
        directory = Path(model_dir)
        model.__dict__.update(joblib.load(directory / "ball_simulator.joblib"))
        if "era_profiles" not in model.layers:
            raise ValueError("The simulator artifact predates era profiles. Run `uv run python -m models.ball_simulator`.")
        model.pacing = pd.read_parquet(directory / "batter_pacing.parquet")
        return model

    def _batting_hand(self, player_id):
        return self.players.get(player_id, {}).get("batting_hand") or "Unknown"

    def _bowling_type(self, player_id):
        bowling_type = self.players.get(player_id, {}).get("bowling_type")
        return bowling_type if bowling_type in BOWLING_TYPES else "Right-arm Pace"

    @staticmethod
    def _validate_era(era):
        if era not in SIMULATION_ERAS:
            raise ValueError(f"Era must be one of: {', '.join(SIMULATION_ERAS)}")

    def predict_ball_probs(
        self, batter_id: str, bowler_id: str | None = None, venue_canonical: str | None = None,
        phase: str = "Middle", innings: int = 1, balls_faced_before: int = 0,
        wickets_down: int = 0, *, bowling_type: str | None = None, era: str = DEFAULT_ERA,
    ) -> dict[str, float]:
        self._validate_era(era)
        self._validate_players([batter_id], 1, 1, "batter")
        if bowler_id is not None:
            self._validate_players([bowler_id], 1, 1, "bowler")
        if phase not in PHASES or innings not in (1, 2):
            raise ValueError("Choose a valid phase and innings (1 or 2)")
        if balls_faced_before < 0 or not 0 <= wickets_down <= 10:
            raise ValueError("Balls faced must be nonnegative and wickets down must be 0–10")
        frame = pd.DataFrame([{
            "batter_id": batter_id, "bowler_id": bowler_id, "venue_canonical": venue_canonical,
            "phase": phase, "innings": innings, "balls_faced_bucket": min(index(balls_faced_before) // 10, 3),
            "wickets_bucket": _wickets_bucket(wickets_down), "batter_hand": self._batting_hand(batter_id),
            "bowling_type": bowling_type or self._bowling_type(bowler_id),
        }])
        context, shifts = _components(self.layers, frame, era)
        return dict(zip(OUTCOMES, _predict(context, shifts, self.weights)[0].tolist()))

    def get_player_pacing(self, player_id: str) -> dict | None:
        rows = self.pacing[self.pacing.player_id == player_id]
        return self._pacing_records(rows)[0] if len(rows) else None

    def get_pacing_leaderboard(
        self, sort: str = "true_sr_delta", quadrant: str | None = None,
        min_balls: int = 250, limit: int = 100,
    ) -> list[dict]:
        return self.get_pacing_leaderboard_page(sort, quadrant, min_balls, limit)["players"]

    def get_pacing_leaderboard_page(
        self, sort: str, quadrant: str | None, min_balls: int, limit: int,
    ) -> dict:
        if sort not in PACING_SORTS:
            raise ValueError(f"Sort must be one of {PACING_SORTS}")
        rows = self.pacing[self.pacing.balls >= min_balls]
        if quadrant:
            rows = rows[rows.kimber_quadrant == quadrant]
        ranked = rows.sort_values(sort, ascending=sort == "true_dot_delta").head(limit)
        return {"sort": sort, "quadrant": quadrant, "min_balls": min_balls,
                "total": len(rows), "players": self._pacing_records(ranked)}

    @staticmethod
    def _pacing_records(rows):
        return rows.astype(object).where(rows.notna(), None).to_dict("records")

    def get_presets(self) -> list[dict]:
        by_name = {}
        for player_id, player in self.players.items():
            by_name.setdefault(player["name"], []).append(player_id)
        presets = []
        for preset_id, title, venue, first, second in PRESETS:
            preset = {"id": preset_id, "name": title, "venue_canonical": venue}
            for label, (name, batting_xi, bowlers) in zip(("team1", "team2"), (first, second)):
                resolved = {}
                for player in batting_xi.split("|"):
                    ids = by_name.get(player, ())
                    if len(ids) != 1:
                        raise ValueError(f"Preset {title!r} requires a unique directory entry for {player!r}")
                    resolved[player] = ids[0]
                preset[f"{label}_name"] = name
                preset[f"{label}_batters"] = list(resolved.values())
                preset[f"{label}_bowlers"] = [resolved[b] for b in bowlers.split("|")]
            presets.append(preset)
        return presets

    def _validate_players(self, ids, minimum, maximum, label):
        if (not isinstance(ids, (list, tuple)) or not minimum <= len(ids) <= maximum
                or any(not isinstance(player_id, str) for player_id in ids)):
            raise ValueError(f"{label} must contain {minimum}–{maximum} player IDs")
        if len(set(ids)) != len(ids):
            raise ValueError(f"{label} contains duplicate player IDs")
        unknown = [player_id for player_id in ids if player_id not in self.players]
        if unknown:
            raise ValueError(f"Unknown player IDs in {label}: {', '.join(unknown)}")

    @staticmethod
    def _simulation_inputs(n_sims, seed):
        try:
            n_sims, seed = index(n_sims), index(seed)
        except TypeError as error:
            raise ValueError("n_sims and seed must be integers") from error
        if seed < 0:
            raise ValueError("seed must be nonnegative")
        return min(max(n_sims, 100), 5000), seed

    def _bowling_plan(self, bowler_ids, bowling_types):
        usage = np.array([
            self.phase_usage.get(bowler, self.type_usage.get(bowling_type, np.ones(3)))
            for bowler, bowling_type in zip(bowler_ids, bowling_types)
        ])
        quota = np.full(len(bowler_ids), 4)
        plan = []
        for over, phase in enumerate(OVER_PHASES):
            p = PHASE_ID[phase]
            future = usage[:, p:].max(axis=1)
            scores = usage[:, p] - 0.65 * future - 0.05 * (4 - quota)
            remaining = 19 - over
            for candidate in np.argsort(-scores, kind="stable"):
                if quota[candidate] == 0 or (plan and candidate == plan[-1]):
                    continue
                quota[candidate] -= 1
                # The selected bowler must sit out the first remaining over.
                # Capacities after that restriction must cover every open slot.
                capacity = np.full(len(bowler_ids), (remaining + 1) // 2)
                capacity[candidate] = remaining // 2
                if np.minimum(quota, capacity).sum() >= remaining:
                    plan.append(int(candidate))
                    break
                quota[candidate] += 1
            else:
                raise RuntimeError("Could not allocate a legal 20-over bowling plan")
        return plan

    @cached_property
    def _simulation_lookups(self):
        def arrays(table):
            return dict(zip(table.index, table.to_numpy()))

        era_lookups = {
            era: (profile["multiplier"], arrays(profile["venue"]))
            for era, profile in self.layers["era_profiles"].items()
        }
        return (
            [arrays(table) for table in self.layers["context"]],
            era_lookups,
            [arrays(table) for table in self.layers["skill"]],
        )

    def _simulation_tables(self, batters, bowlers, types, plan, venue, innings, era=DEFAULT_ERA):
        axes = {
            "phase": (0, PHASES), "bowler_id": (1, bowlers), "bowling_type": (1, types),
            "batter_id": (2, batters), "batter_hand": (2, [self._batting_hand(b) for b in batters]),
            "balls_faced_bucket": (3, range(len(BALLS_BUCKETS))), "wickets_bucket": (4, range(4)),
            "innings": (None, [innings]),
        }
        contexts, profiles, skills = self._simulation_lookups
        context = self.layers["league"]
        missing = np.full(len(OUTCOMES), np.nan)
        for keys, table in zip(CONTEXT_KEYS, contexts):
            values = _grid_values(table, keys, axes, missing)
            context = np.where(np.isnan(values), context, values)
        multiplier, venues = profiles[era]
        context *= multiplier * venues.get(venue, 1)
        shift = np.zeros(len(OUTCOMES))
        neutral = np.ones(len(OUTCOMES))
        for (keys, _, _), table, weight in zip(SKILL_LAYERS, skills, self.weights):
            shift = shift + weight * np.log(_grid_values(table, keys, axes, neutral))
        probs = _counts_to_probs(context * np.exp(shift))
        cdf = np.cumsum(probs[[PHASE_ID[p] for p in OVER_PHASES], plan], axis=-1).astype(np.float32)
        cdf[..., -1] = 1
        extras = [
            np.array([_extras_cdf(self.extras[kind], phase, types[b], bowlers[b])
                      for phase, b in zip(OVER_PHASES, plan)])
            for kind in ("delivery", "legal_dot")
        ]
        return cdf, *extras, self.extras["no_ball_hit"], [self.extras["wicket_credit"][p] for p in OVER_PHASES]

    def _team_projection(self, name, batters, bowlers, batting, bowling, win_prob):
        runs = batting.batter_runs.mean(axis=0)
        balls = batting.batter_balls.mean(axis=0)
        bat_projections = [{
            "player_id": player, "full_name": self.players[player]["full_name"],
            "avg_runs": float(runs[i]), "avg_balls": float(balls[i]),
            "projected_sr": float(100 * runs[i] / balls[i]) if balls[i] else None,
            "prob_30_plus": float((batting.batter_runs[:, i] >= 30).mean()),
            "prob_50_plus": float((batting.batter_runs[:, i] >= 50).mean()),
        } for i, player in enumerate(batters)]
        bowled = bowling.bowler_balls.mean(axis=0)
        conceded = bowling.bowler_runs.mean(axis=0)
        wickets = bowling.bowler_wickets.mean(axis=0)
        bowl_projections = [{
            "player_id": player, "full_name": self.players[player]["full_name"],
            "overs": float(bowled[i] / 6), "avg_runs": float(conceded[i]), "avg_wickets": float(wickets[i]),
            "projected_econ": float(6 * conceded[i] / bowled[i]) if bowled[i] else None,
        } for i, player in enumerate(bowlers)]
        percentiles = np.percentile(batting.runs, [10, 25, 50, 75, 90]).tolist()
        return {
            "name": name, "win_prob": win_prob, "avg_score": float(batting.runs.mean()),
            "avg_wickets": float(batting.wickets.mean()),
            **dict(zip(("p10_score", "p25_score", "median_score", "p75_score", "p90_score"), percentiles)),
            "batting_projections": bat_projections, "bowling_projections": bowl_projections,
        }

    def _player_win_impact(self, innings, rosters):
        """Point-biserial correlation between player output and their team's result."""
        first, second = innings
        outcome = np.sign(first.runs - second.runs)
        impacts = []
        for team, batting, bowling, (batters, bowlers) in zip(
            (1, 2), (first, second), (second, first), rosters,
        ):
            own_win = ((outcome if team == 1 else -outcome) + 1) / 2
            win = own_win - own_win.mean()
            win_norm = np.linalg.norm(win)
            for role, ids, values in (("batting", batters, batting.batter_runs),
                                      ("bowling", bowlers, bowling.bowler_wickets)):
                centered = values - values.mean(axis=0)
                norm = np.sqrt(np.square(centered).sum(axis=0)) * win_norm
                covariance = (win[:, None] * centered).sum(axis=0)
                corr = np.divide(covariance, norm, out=np.zeros(len(ids)), where=norm > 0).clip(-1, 1)
                for pid, correlation in zip(ids, corr):
                    impacts.append({"player_id": pid, "full_name": self.players[pid]["full_name"],
                                    "team": f"team{team}", "role": role, "win_correlation": float(correlation)})
        ranked = sorted(impacts, key=lambda player: -abs(player["win_correlation"]))
        strongest = {}
        for player in ranked:
            strongest.setdefault(player["player_id"], player)
        return list(strongest.values())[:6]

    def simulate_match(
        self, team1_name: str, team1_batters: list[str], team1_bowlers: list[str],
        team2_name: str, team2_batters: list[str], team2_bowlers: list[str],
        venue_canonical: str, n_sims: int = 2000, seed: int = 42, era: str = DEFAULT_ERA,
    ) -> dict:
        start = perf_counter()
        self._validate_era(era)
        for label, bats, bowls in (("team1", team1_batters, team1_bowlers),
                                   ("team2", team2_batters, team2_bowlers)):
            self._validate_players(bats, 7, 11, f"{label} batters")
            self._validate_players(bowls, 5, 7, f"{label} bowlers")
        n_sims, seed = self._simulation_inputs(n_sims, seed)
        types1, types2 = ([self._bowling_type(player) for player in roster]
                          for roster in (team1_bowlers, team2_bowlers))
        plan1 = self._bowling_plan(team1_bowlers, types1)
        plan2 = self._bowling_plan(team2_bowlers, types2)
        first = _sample_innings(
            self._simulation_tables(team1_batters, team2_bowlers, types2, plan2, venue_canonical, 1, era),
            len(team1_batters), len(team2_bowlers), plan2, n_sims, seed,
        )
        second = _sample_innings(
            self._simulation_tables(team2_batters, team1_bowlers, types1, plan1, venue_canonical, 2, era),
            len(team2_batters), len(team1_bowlers), plan1, n_sims, seed + 1, target=first.runs,
        )
        first_wins = float((first.runs > second.runs).mean())
        second_wins = float((second.runs > first.runs).mean())
        tie = float((first.runs == second.runs).mean())
        bands = range(20 * int(min(first.runs.min(), second.runs.min()) // 20),
                      20 * int(max(first.runs.max(), second.runs.max()) // 20) + 20, 20)
        histogram = [{
            "bin_label": f"{lo}-{lo + 19}", "bin_start": lo,
            "team1_pct": 100 * float(((first.runs >= lo) & (first.runs < lo + 20)).mean()),
            "team2_pct": 100 * float(((second.runs >= lo) & (second.runs < lo + 20)).mean()),
        } for lo in bands]
        progress = [{"over": over + 1} for over in range(20)]
        for label, inning in (("team1", first), ("team2", second)):
            means = inning.over_scores.mean(axis=1)
            percentiles = np.percentile(inning.over_scores, [10, 25, 50, 75, 90], axis=1).T
            for row, mean, bands, active_frac in zip(progress, means, percentiles, inning.over_active_frac):
                row.update({f"{label}_avg_runs": float(mean), f"{label}_mean": float(mean),
                            f"{label}_active_frac": float(active_frac)})
                row.update({f"{label}_p{p}": float(value) for p, value in zip((10, 25, 50, 75, 90), bands)})
        result = {
            "venue_canonical": venue_canonical, "n_sims": n_sims, "seed": seed, "era": era,
            "team1": self._team_projection(team1_name, team1_batters, team1_bowlers, first, second, first_wins),
            "team2": self._team_projection(team2_name, team2_batters, team2_bowlers, second, first, second_wins),
            "tie_prob": tie, "score_histogram": histogram, "over_progression": progress,
            "player_win_impact": self._player_win_impact(
                (first, second), ((team1_batters, team1_bowlers), (team2_batters, team2_bowlers)),
            ),
            "bowling_plans": {
                "team1": [self.players[team1_bowlers[i]]["full_name"] for i in plan1],
                "team2": [self.players[team2_bowlers[i]]["full_name"] for i in plan2],
            },
        }
        result["runtime_ms"] = 1000 * (perf_counter() - start)
        return result

    def optimize_entry_point(
        self, batter_id: str, venue_canonical: str, opposition_bowler_ids: list[str] | None = None,
        innings: int = 1, n_sims: int = 1000, seed: int = 42, era: str = DEFAULT_ERA,
    ) -> dict:
        self._validate_era(era)
        self._validate_players([batter_id], 1, 1, "batter")
        n_sims, seed = self._simulation_inputs(n_sims, seed)
        if innings not in (1, 2):
            raise ValueError("Innings must be 1 or 2")
        bowlers = [] if opposition_bowler_ids is None else opposition_bowler_ids
        self._validate_players(bowlers, 0, 11, "opposition bowlers")
        default_types = ["Right-arm Pace", "Leg-spin", "Left-arm Pace", "Left-arm Orthodox", "Right-arm Pace"]
        missing = max(0, 5 - len(bowlers))
        types = [self._bowling_type(player) for player in bowlers] + default_types[:missing]
        bowlers = [*bowlers, *([None] * missing)]
        plan = self._bowling_plan(bowlers, types)
        # One extra row carries the named batter's distribution. Substitute it
        # at the candidate's lineup slot while holding all teammates fixed.
        tables = self._simulation_tables([None, batter_id], bowlers, types, plan, venue_canonical, innings, era)
        cdf, *event_tables = tables
        replacement = np.repeat(cdf[:, :1], 11, axis=1)
        curve = []
        for entry in ENTRY_OVERS:
            start = entry - 1
            wickets, prior_balls = self.entry_states[innings, start]
            slot = wickets + 1 if wickets else 0
            named = replacement.copy()
            named[:, slot] = cdf[:, 1]
            state = {"start_over": start, "start_wickets": wickets, "partner_balls": prior_balls}
            with_batter = _sample_innings((named, *event_tables), 11, len(bowlers), plan, n_sims, seed, **state)
            average = _sample_innings((replacement, *event_tables), 11, len(bowlers), plan, n_sims, seed, **state)
            added = with_batter.runs - average.runs
            mean = float(added.mean())
            uncertainty = 1.96 * float(added.std(ddof=1)) / np.sqrt(n_sims)
            batter_runs = float(with_batter.batter_runs[:, slot].mean())
            batter_balls = float(with_batter.batter_balls[:, slot].mean())
            curve.append({
                "entry_over": entry, "phase": OVER_PHASES[start],
                "expected_team_runs_added": mean, "runs_added_ci": [float(mean - uncertainty), float(mean + uncertainty)],
                "expected_batter_runs": batter_runs, "expected_batter_balls": batter_balls,
                "expected_batter_sr": _rate(batter_runs, batter_balls, 100),
                "expected_boundary_pct": _rate(float(with_batter.batter_boundaries[:, slot].mean()), batter_balls, 100),
                "dismissal_prob": float(with_batter.batter_dismissed[:, slot].mean()),
            })
        best = max(curve, key=lambda row: row["expected_team_runs_added"])
        over = best["entry_over"]
        if over <= 6:
            window = "Overs 1–6 (Powerplay)"
        elif over <= 10:
            window = "Overs 7–10 (Early middle overs)"
        elif over <= 15:
            window = "Overs 11–15 (Middle-Death transition)"
        else:
            window = "Overs 16–20 (Death)"
        player = self.players[batter_id]
        added_runs = best["expected_team_runs_added"]
        direction = "more" if added_runs >= 0 else "fewer"
        return {
            "player_id": batter_id, "full_name": player["full_name"], "venue_canonical": venue_canonical,
            "innings": innings, "n_sims": n_sims, "seed": seed, "era": era, "curve": curve,
            "optimal_entry_over": over, "optimal_window_label": window,
            "insight": (f"With {player['full_name']} entering in over {over}, the team projects to score "
                        f"{abs(added_runs):.1f} {direction} runs than with a league-average batter."),
        }


if __name__ == "__main__":
    print(json.dumps(BallSimulatorModel().train(), indent=2))
