"""Context-adjusted IPL ball outcomes, batter pacing and match simulation."""

from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, fields
from functools import cached_property, lru_cache
from itertools import product
from operator import index, itemgetter
from pathlib import Path
from time import perf_counter

import joblib
import numpy as np
import pandas as pd
from scipy.ndimage import gaussian_filter
from scipy.optimize import minimize
from scipy.special import expit

from models.common import (
    BOWLING_TYPES,
    DEFAULT_DB,
    DEFAULT_MODEL_DIR,
    PHASES,
    PHASE_ID,
    TRAIN_LAST_SEASON,
    clean_match_ids,
    load_deliveries,
    load_players,
    overs_to_balls,
    phase_for_over,
    player_lookup,
)
from models.player_names import player_label

OUTCOMES = ("0", "1", "2", "3", "4", "6", "W")
BALLS_BUCKETS = ("1-10", "11-20", "21-30", "31+")
OUTCOME_RUNS = np.array([0, 1, 2, 3, 4, 6, 0], dtype=np.int16)
# Recent IPL slots 9–11 score around one run per ball. Use this profile for
# sparse specialists, whose learned batter multipliers revert to league skill.
TAIL_BATTING_PRIOR = np.array([.385, .325, .055, .005, .075, .045, .11])
TAIL_PRIOR_BALLS = 360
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
PHASE_END_OVERS = (5, 14, 19)
PHASE_KEYS = ("powerplay", "middle", "death")
TEAM_KEYS = ("team1", "team2")
ENTRY_OVERS = (1, 3, 5, 7, 9, 11, 13, 15, 17)
CHASE_RATE_BINS = 61  # half a run per over, up to 30
CHASE_MATCHUP_WEIGHT = 0.35
CHASE_INTENT_BOUNDARY_LOG_WEIGHT = 0.16
CHASE_INTENT_WICKET_LOG_WEIGHT = 0.06


@lru_cache(maxsize=4)
def _chase_pressure_probabilities(db_path):
    """Estimate legal-ball outcomes given the scoreboard before the delivery."""
    deliveries = load_deliveries(db_path)
    chase = deliveries.loc[
        (deliveries.innings == 2) & deliveries.is_legal_ball
        & deliveries.match_id.isin(clean_match_ids(db_path))
        & (deliveries.balls_remaining_before > 0) & (deliveries.runs_required_before > 0)
        & (deliveries.team_wickets_before < 10)
    ]
    balls = chase.balls_remaining_before.to_numpy()
    down = chase.team_wickets_before.to_numpy()
    rate = np.rint(12 * chase.runs_required_before.to_numpy() / balls).astype(int).clip(0, CHASE_RATE_BINS - 1)
    runs = chase.runs_batter.to_numpy()
    wicket = chase.is_wicket & ~chase.wicket_kind.isin(["retired hurt", "retired not out"])
    outcomes = np.select(
        [wicket, runs == 6, runs == 4, runs >= 3, runs == 2, runs == 1],
        [WICKET, 5, 4, 3, 2, 1],
    )
    counts = np.zeros((121, 10, CHASE_RATE_BINS, len(OUTCOMES)))
    np.add.at(counts, (balls, down, rate, outcomes), 1)
    # Smooth across nearby states. A weak phase prior handles combinations
    # with no comparable deliveries, such as a required rate above 30 in the powerplay.
    smooth = gaussian_filter(counts, (2, 0.65, 1.4, 0), mode="nearest")
    by_phase = _counts_to_probs(np.stack([counts[lo:hi].sum(axis=(0, 1, 2)) + 1
                                          for lo, hi in ((0, 31), (31, 85), (85, 121))]))
    phase = np.select([np.arange(121) <= 30, np.arange(121) <= 84], [0, 1], default=2)
    smooth += 0.02 * by_phase[phase, None, None, :]
    # Repeated single-ball estimates still undershot historical chase conversion
    # under pressure. Calibrate the remaining-innings rollouts by increasing both
    # boundary and dismissal odds when batters need to take more risks.
    required_rate = np.arange(CHASE_RATE_BINS) / 2
    intent = np.clip((required_rate - 9) / 3, 0, 1) * np.clip((25 - required_rate) / 8, 0, 1)
    smooth[..., 4:6] *= np.exp(CHASE_INTENT_BOUNDARY_LOG_WEIGHT * intent[None, None, :, None])
    smooth[..., WICKET] *= np.exp(CHASE_INTENT_WICKET_LOG_WEIGHT * intent[None, None, :])
    return _counts_to_probs(smooth)


class _ChasePressure:
    def __init__(self, pressure, tables, neutral):
        self.pressure = pressure
        # Apply only the residual matchup effect. The archive table already
        # includes the league's wickets-in-hand and chase-pressure effects.
        named = np.diff(tables[0], axis=-1, prepend=0.0)
        prior = np.diff(neutral[0], axis=-1, prepend=0.0)
        ratio = np.divide(named, prior, out=np.ones_like(named, dtype=float), where=prior > 0)
        self.matchup = np.power(ratio, CHASE_MATCHUP_WEIGHT)

    def cdf(self, slot, runs_needed, wickets, striker, age):
        br = 120 - slot
        rate = np.minimum(np.rint(12 * runs_needed / br).astype(int), CHASE_RATE_BINS - 1)
        probs = self.pressure[br, wickets, rate] * self.matchup[slot // 6, striker, age, WICKET_BUCKET_BY_COUNT[wickets]]
        result = np.cumsum(_counts_to_probs(probs), axis=-1)
        result[..., -1] = 1.0
        return result


@lru_cache(maxsize=2)
def _ball_simulator_artifact(path, _modified):
    return joblib.load(path)


def warm_ball_simulator_artifact(model_dir=DEFAULT_MODEL_DIR):
    path = Path(model_dir) / "ball_simulator.joblib"
    return _ball_simulator_artifact(path, path.stat().st_mtime_ns)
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
    labels_by_axis = [[] for _ in range(5)]
    for axis, labels in fields:
        if axis is not None:
            labels_by_axis[axis].append(labels)
    coordinates = [list(zip(*labels)) if labels else [()] for labels in labels_by_axis]
    constants = tuple(labels[0] for axis, labels in fields if axis is None)
    positions = {}
    offset = 0
    for axis, labels in enumerate(labels_by_axis):
        positions[axis] = iter(range(offset, offset + len(labels)))
        offset += len(labels)
    constants_positions = iter(range(offset, offset + len(constants)))
    key_for = itemgetter(*(next(constants_positions if axis is None else positions[axis]) for axis, _ in fields))
    cells = []
    for chunks in product(*coordinates):
        values = (*chunks[0], *chunks[1], *chunks[2], *chunks[3], *chunks[4], *constants)
        cells.append(table.get(key_for(values), default))
    shape = [len(axis) for axis in coordinates]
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
    batter_fours: np.ndarray
    batter_sixes: np.ndarray
    batter_dismissed: np.ndarray
    bowler_balls: np.ndarray
    bowler_runs: np.ndarray
    bowler_wickets: np.ndarray
    bowler_dots: np.ndarray
    phase_wickets: np.ndarray

    @property
    def batter_boundaries(self):
        return self.batter_fours + self.batter_sixes

    @property
    def legal_balls(self):
        return self.bowler_balls.sum(axis=1)

    @property
    def extras(self):
        return self.runs - self.batter_runs.sum(axis=1)


def _join_innings(left, right):
    n_left, n_right = len(left.runs), len(right.runs)
    values = {}
    for field in fields(left):
        a, b = getattr(left, field.name), getattr(right, field.name)
        if field.name == "over_active_frac":
            values[field.name] = (n_left * a + n_right * b) / (n_left + n_right)
        else:
            axis = 1 if field.name in ("over_scores", "phase_wickets") else 0
            values[field.name] = np.concatenate((a, b), axis=axis)
    return _Innings(**values)


def _sample_innings(
    tables, batting_size, bowling_size, plan, n_sims, seed, *, target=None,
    start_over=0, start_wickets=0, partner_balls=0, entry_comparison=None,
    live_start=None, chase_pressure=None,
):
    """Advance independent chase and all-out states, one delivery at a time."""
    outcome_cdf, delivery_cdf, dot_cdf, no_ball_cdf, wicket_credit = tables
    draw_count = n_sims
    entry_batches = {}
    if entry_comparison is not None:
        entry_states, named_cdf = entry_comparison
        batch_size = 2 * draw_count
        n_sims = batch_size * len(entry_states)
        starts, start_wickets, partner_balls = np.repeat(np.asarray(entry_states).T, batch_size, axis=1)
        entry_slot = np.where(start_wickets, start_wickets + 1, 0)
        named_side = np.arange(n_sims) % batch_size < draw_count
        for index, (over, _, _) in enumerate(entry_states):
            entry_batches[over] = np.arange(index * batch_size, (index + 1) * batch_size)
    start_ball, start_runs = live_start if live_start is not None else (start_over * 6, 0)
    start_over = start_ball // 6
    runs = np.full(n_sims, start_runs, dtype=int if live_start is not None else np.int16)
    wickets = np.full(n_sims, start_wickets, dtype=np.int8)
    over_scores = np.zeros((20, n_sims), dtype=np.int16)
    over_active_frac = np.zeros(20)
    phase_wickets = np.zeros((3, n_sims), dtype=np.uint8)
    batter_runs = np.zeros((n_sims, batting_size), dtype=np.int16)
    batter_balls = np.zeros_like(batter_runs)
    batter_fours = np.zeros(batter_runs.shape, dtype=np.uint8)
    batter_sixes = np.zeros_like(batter_fours)
    batter_dismissed = np.zeros(batter_runs.shape, dtype=bool)
    bowler_balls = np.zeros((n_sims, bowling_size), dtype=np.int16)
    bowler_runs = np.zeros_like(bowler_balls)
    bowler_wickets = np.zeros_like(bowler_balls)
    bowler_dots = np.zeros(bowler_balls.shape, dtype=np.uint8)
    if live_start is None:
        striker = np.full(n_sims, np.where(start_wickets, start_wickets + 1, 0), dtype=np.int8)
        partner = np.full(n_sims, np.where(start_wickets, start_wickets, 1), dtype=np.int8)
    else:
        striker = wickets.copy()
        partner = wickets + 1
    batter_balls[np.arange(n_sims), partner] = partner_balls
    next_in = np.full(n_sims, start_wickets + 2, dtype=np.int8)
    free_hit = np.zeros(n_sims, dtype=bool)
    active = np.arange(n_sims) if entry_comparison is None else np.empty(0, dtype=np.intp)

    # Fixed by legal slot, attempt and trajectory. A wide or a chase that ends
    # early in one scenario cannot shift the other scenario's random draws.
    rng = np.random.default_rng(seed)
    random = rng.random(((20 - start_over) * 6, 4, 3, draw_count), dtype=np.float32)
    for over in range(start_over, 20):
        if over in entry_batches:
            active = np.concatenate((active, entry_batches[over]))
        over_active_frac[over] = active.size / n_sims
        bowler = plan[over]
        over_cdf = outcome_cdf[over]
        over_delivery = delivery_cdf[over]
        over_dot = dot_cdf[over]
        credit, non_striker_wicket = wicket_credit[over]
        for ball in range(max(0, start_ball - over * 6), 6):
            pending = active
            slot = (over - start_over) * 6 + ball
            attempt = 0
            while pending.size:
                if entry_comparison is None:
                    draws = (random[slot, attempt] if attempt < random.shape[1]
                             else np.random.default_rng([seed, slot, attempt]).random((3, draw_count)))
                    event_draw, outcome_draw, detail_draw = draws[:, pending]
                else:
                    slots = slot - starts[pending] * 6
                    indices = pending % draw_count
                    if attempt < random.shape[1]:
                        event_draw, outcome_draw, detail_draw = random[slots, attempt, :, indices].T
                    else:
                        draws = np.empty((3, len(pending)))
                        for local_slot in np.unique(slots):
                            mask = slots == local_slot
                            extra = np.random.default_rng([seed, local_slot, attempt]).random((3, draw_count))
                            draws[:, mask] = extra[:, indices[mask]]
                        event_draw, outcome_draw, detail_draw = draws
                delivery = np.searchsorted(over_delivery, event_draw, side="right")
                legal = delivery == 0
                wide = (delivery > 0) & (delivery < NO_BALL)
                no_ball = delivery >= NO_BALL
                strike = striker[pending]
                age = np.minimum(batter_balls[pending, strike] // 10, 3)
                current_wickets = WICKET_BUCKET_BY_COUNT[wickets[pending]]
                if chase_pressure is not None:
                    need = target[pending] + 1 - runs[pending]
                    cdf = chase_pressure.cdf(over * 6 + ball, need, wickets[pending], strike, age)
                else:
                    cdf = over_cdf[strike, age, current_wickets]
                if entry_comparison is not None:
                    named = named_side[pending] & (strike == entry_slot[pending])
                    cdf[named] = named_cdf[over, age[named], current_wickets[named]]
                legal_draw = np.where(free_hit[pending], outcome_draw * cdf[:, WICKET - 1], outcome_draw)
                # Count crossed thresholds without an axis reduction for each
                # trajectory. The final CDF value is always 1.
                outcome = (legal_draw >= cdf[:, 0]).astype(np.int8)
                for threshold in range(1, WICKET):
                    outcome += legal_draw >= cdf[:, threshold]
                outcome[no_ball] = np.searchsorted(no_ball_cdf, outcome_draw[no_ball])
                bat_runs = np.where(wide, 0, OUTCOME_RUNS[outcome])
                extras = np.where(no_ball, delivery - 7, delivery)
                dot = legal & (outcome == 0)
                byes = np.zeros(len(pending), dtype=np.int8)
                byes[dot] = np.searchsorted(over_dot, detail_draw[dot])
                if live_start is not None and target is not None:
                    needed = target[pending] + 1 - runs[pending]
                    extras = np.minimum(extras, needed)
                    bat_runs = np.where((bat_runs == 4) | (bat_runs == 6), bat_runs,
                                        np.minimum(bat_runs, needed - extras))
                    bat_runs[extras == needed] = 0
                    byes = np.minimum(byes, np.maximum(needed - extras - bat_runs, 0))
                count_bat = ~wide
                batter_balls[pending, strike] += count_bat
                if entry_comparison is None:
                    batter_runs[pending, strike] += bat_runs
                    batter_fours[pending, strike] += count_bat & (outcome == 4)
                    batter_sixes[pending, strike] += count_bat & (outcome == 5)
                else:
                    hitters = pending[named]
                    positions = strike[named]
                    batter_runs[hitters, positions] += bat_runs[named]
                    batter_fours[hitters, positions] += count_bat[named] & (outcome[named] == 4)
                    batter_sixes[hitters, positions] += count_bat[named] & (outcome[named] == 5)
                total = bat_runs + extras + byes
                runs[pending] += total
                if entry_comparison is None:
                    bowler_runs[pending, bowler] += bat_runs + extras
                    bowler_balls[pending, bowler] += legal
                    bowler_dots[pending, bowler] += legal & (total == 0)
                free_hit[pending] = no_ball | (wide & free_hit[pending])

                out = legal & (outcome == WICKET)
                out_ids = pending[out]
                out_partner = detail_draw[out] >= 1 - non_striker_wicket
                striker_out = out_ids[~out_partner]
                partner_out = out_ids[out_partner]
                batter_dismissed[striker_out, striker[striker_out]] = True
                batter_dismissed[partner_out, partner[partner_out]] = True
                if entry_comparison is None:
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
        if over in PHASE_END_OVERS:
            phase_wickets[PHASE_END_OVERS.index(over)] = wickets
    return _Innings(
        runs, wickets, over_scores, over_active_frac, batter_runs, batter_balls, batter_fours, batter_sixes,
        batter_dismissed, bowler_balls, bowler_runs, bowler_wickets, bowler_dots, phase_wickets,
    )


def _match_stats(innings, chases):
    teams, phases = {}, {}
    totals = [inning.legal_balls for inning in innings]
    for key, inning, legal, chasing in zip(TEAM_KEYS, innings, totals, chases):
        fours, sixes = inning.batter_fours.sum(), inning.batter_sixes.sum()
        n = len(inning.runs)
        teams[key] = {
            "avg_score": float(inning.runs.mean()),
            "avg_run_rate": _rate(int(inning.runs.sum()), int(legal.sum()), 6),
            "avg_wickets": float(inning.wickets.mean()),
            "avg_fours": int(fours) / n, "avg_sixes": int(sixes) / n,
            "avg_boundaries": int(fours + sixes) / n,
            "dot_pct": _rate(int(inning.bowler_dots.sum()), int(legal.sum()), 100),
            "avg_extras": float(inning.extras.mean()), "target_limited": chasing,
        }
    for i, (phase, end) in enumerate(zip(PHASE_KEYS, PHASE_END_OVERS)):
        row, phase_runs, completed = {}, [], []
        start_ball = 0 if i == 0 else 6 * (PHASE_END_OVERS[i - 1] + 1)
        phase_length = 6 * (end + 1) - start_ball
        for key, inning, legal in zip(TEAM_KEYS, innings, totals):
            prior_runs = 0 if i == 0 else inning.over_scores[PHASE_END_OVERS[i - 1]]
            prior_wickets = 0 if i == 0 else inning.phase_wickets[i - 1]
            runs = inning.over_scores[end] - prior_runs
            wickets = inning.phase_wickets[i] - prior_wickets
            balls = np.clip(legal - start_ball, 0, phase_length)
            # An innings can enter a phase and finish on an illegal delivery.
            reached = (balls > 0) | (runs > 0)
            phase_runs.append(runs)
            completed.append(balls == phase_length)
            row[key] = {
                "avg_runs": float(runs.mean()), "avg_wickets": float(wickets.mean()),
                "rpo": _rate(int(runs.sum()), int(balls.sum()), 6), "reach_pct": 100 * float(reached.mean()),
            }
        eligible = completed[0] & completed[1]
        difference = (phase_runs[0] - phase_runs[1])[eligible]
        row.update({
            "eligible_sims": int(eligible.sum()),
            "team1_outscored_pct": 100 * float((difference > 0).mean()) if difference.size else None,
            "team2_outscored_pct": 100 * float((difference < 0).mean()) if difference.size else None,
            "tied_pct": 100 * float((difference == 0).mean()) if difference.size else None,
        })
        phases[phase] = row
    return teams, phases


def _close_finishes(first, second, chase_legal_balls):
    margin = first - second
    balls_left = 120 - chase_legal_balls
    return {
        "narrow_defense_pct": 100 * float(((margin >= 1) & (margin <= 5)).mean()),
        "narrow_chase_pct": 100 * float(((margin < 0) & (balls_left <= 6)).mean()),
        "tie_pct": 100 * float((margin == 0).mean()),
        "blowout_pct": 100 * float(((margin >= 30) | ((margin < 0) & (balls_left >= 30))).mean()),
        "definitions": {
            "narrow_defense_pct": "The team batting first wins by 1 to 5 runs.",
            "narrow_chase_pct": "The chasing team wins with 6 or fewer legal balls remaining.",
            "tie_pct": "Both teams finish with the same score.",
            "blowout_pct": "A win by 30 or more runs or a successful chase with at least 30 legal balls remaining.",
        },
    }


@dataclass(slots=True)
class _Delivery:
    over: int
    bowler: int
    striker: int
    partner: int
    legal_balls: int
    legal: bool
    wide: bool
    no_ball: bool
    free_hit: bool
    bat_runs: int
    charged_extras: int
    byes: int
    dismissed: int | None
    credited_wicket: bool
    score: int
    wickets: int

    @property
    def runs(self):
        return self.bat_runs + self.charged_extras + self.byes


def _sample_matchday_innings(tables, batting_size, plan, seed, target=None, *,
                             start_ball=0, stop_ball=120, score=0, wickets=0,
                             capture_state=False, prepared=None, chase_cdf=None):
    """Record one trajectory using the forecast's legal-slot and attempt draws."""
    outcomes, deliveries, dots, no_ball_hits, wicket_credit = tables
    draws = np.random.default_rng(seed).random((stop_ball - start_ball, 4, 3), dtype=np.float32).tolist()
    events = []
    legal_balls = start_ball
    striker, partner = wickets, wickets + 1
    faced = [0] * batting_size
    free_hit = False
    delivery_cdfs, dot_cdfs, no_ball_cdf = prepared or (deliveries.tolist(), dots.tolist(), list(no_ball_hits))
    for slot, slot_draws in enumerate(draws, start_ball):
        over, ball = divmod(slot, 6)
        bowler = plan[over]
        credit, non_striker_wicket = wicket_credit[over]
        attempt = 0
        while True:
            if attempt < len(slot_draws):
                event_draw, outcome_draw, detail = slot_draws[attempt]
                outcome_draw = np.float32(outcome_draw)
            else:
                event_draw, outcome_draw, detail = np.random.default_rng([seed, slot, attempt]).random(3)
            delivery = bisect_right(delivery_cdfs[over], event_draw)
            legal = delivery == 0
            wide = 0 < delivery < NO_BALL
            no_ball = delivery >= NO_BALL
            byes, bat_runs = 0, 0
            dismissed, credited = None, False
            extras = delivery - 7 if no_ball else delivery
            if not wide:
                age = min(faced[striker] // 10, 3)
                if no_ball:
                    outcome = bisect_left(no_ball_cdf, outcome_draw)
                else:
                    if chase_cdf is None:
                        cdf = outcomes[over, striker, age, WICKET_BUCKET_BY_COUNT[wickets]]
                    else:
                        cdf = chase_cdf(slot, target - score, wickets, striker, age)
                    hit_draw = outcome_draw
                    if free_hit:
                        hit_draw *= cdf[WICKET - 1]
                    outcome = bisect_right(cdf, hit_draw, hi=WICKET - int(free_hit))
                bat_runs = int(OUTCOME_RUNS[outcome])
                if legal and outcome == 0:
                    byes = bisect_left(dot_cdfs[over], detail)
                if legal and outcome == WICKET:
                    at_partner = detail >= 1 - non_striker_wicket
                    dismissed = partner if at_partner else striker
                    credited = not at_partner and bool(detail < credit)

            if target is not None and score + bat_runs + extras + byes >= target:
                needed = target - score
                # Allow a scoring boundary to take the innings past its target.
                # Otherwise the match ends as soon as the winning run is counted.
                if wide or extras >= needed:
                    extras, bat_runs, byes = needed, 0, 0
                elif bat_runs not in (4, 6):
                    bat_runs = min(bat_runs, needed - extras)
                    byes = min(byes, needed - extras - bat_runs)

            total = bat_runs + extras + byes
            legal_balls += legal
            score += total
            wickets += dismissed is not None
            events.append(_Delivery(
                over, bowler, striker, partner, legal_balls, legal, wide, no_ball, free_hit,
                bat_runs, extras, byes, dismissed, credited, score, wickets,
            ))
            if wickets == batting_size - 1 or (target is not None and score >= target):
                if capture_state and dismissed is not None:
                    striker, partner = (None, partner) if dismissed == striker else (striker, None)
                return (events, striker, partner) if capture_state else events

            faced[striker] += not wide
            free_hit = no_ball or (wide and free_hit)
            if dismissed is not None:
                if dismissed == striker:
                    striker = wickets + 1
                else:
                    partner = wickets + 1
            if (total - (not legal)) % 2:
                striker, partner = partner, striker
            if legal:
                if ball == 5:
                    striker, partner = partner, striker
                break
            attempt += 1
    return (events, striker, partner) if capture_state else events


@lru_cache(maxsize=4)
def _historical_match_wpa(model_dir):
    path = Path(model_dir) / "impact_match_performances.parquet"
    if not path.is_file():
        return np.empty(0, dtype=np.float32)
    roles = pd.read_parquet(path, columns=["match_id", "player_id", "wpa_added", "balls"])
    totals = roles.groupby(["match_id", "player_id"], sort=False).agg(
        wpa=("wpa_added", "sum"), balls=("balls", "sum"),
    )
    values = totals.loc[totals.balls > 0, "wpa"].to_numpy(dtype=np.float32)
    values = np.sort(values[np.isfinite(values)])
    values.flags.writeable = False
    return values


def _wpa_rating(wpa, historical):
    if len(historical):
        value = np.float32(wpa)
        percentile = (bisect_left(historical, value) + bisect_right(historical, value)) / (2 * len(historical))
    else:
        percentile = float(expit(wpa / 0.14))
    return round(1.0 + 9.0 * percentile, 1)


def _scorecard_overs(balls):
    overs, remainder = divmod(balls, 6)
    return f"{overs}.{remainder}"


def _matchday_probabilities(wp_model, venue, innings, target, chase_result):
    era_par, venue_par, venue_chase = wp_model._live_venue(venue)
    curves = []
    for number, events in enumerate(innings, 1):
        balls = [120, *(120 - ball.legal_balls for ball in events)]
        runs = [0, *(ball.score for ball in events)]
        wickets = [0, *(ball.wickets for ball in events)]
        curve = wp_model.batting_win_prob(number, balls, runs, wickets, era_par, venue_par,
                                          venue_chase, target if number == 2 else None)
        curves.append(curve)
    curves[1][-1] = chase_result
    return curves


@dataclass(slots=True)
class _BatterBox:
    runs: int = 0
    balls: int = 0
    fours: int = 0
    sixes: int = 0
    wpa: float = 0.0
    dismissal: _Delivery | None = None
    did_bat: bool = False


@dataclass(slots=True)
class _BowlerBox:
    deliveries_bowled: int = 0
    balls: int = 0
    runs: int = 0
    wickets: int = 0
    dots: int = 0
    maidens: int = 0
    wpa: float = 0.0


@dataclass(slots=True)
class _BoxScore:
    batting: list[_BatterBox]
    bowling: list[_BowlerBox]
    runs_at_over: list[int]
    wickets_at_over: list[int]


def _matchday_box_scores(events, curve, batting_size, bowling_size):
    batting = [_BatterBox() for _ in range(batting_size)]
    bowling = [_BowlerBox() for _ in range(bowling_size)]
    score_at_over = [0] * 20
    wickets_at_over = [0] * 20
    over_runs = 0
    for event, wpa in zip(events, np.diff(curve).tolist()):
        runs = event.bat_runs
        charged = runs + event.charged_extras
        bowler = bowling[event.bowler]
        striker = batting[event.striker]
        striker.did_bat = batting[event.partner].did_bat = True
        if not event.wide:
            striker.runs += runs
            striker.balls += 1
            striker.fours += runs == 4
            striker.sixes += runs == 6
            striker.wpa += wpa
        if event.dismissed is not None:
            batting[event.dismissed].dismissal = event
        # As in ImpactModel, the bowler owns every delivery's opposite WPA.
        bowler.deliveries_bowled += 1
        bowler.balls += event.legal
        bowler.runs += charged
        bowler.wickets += event.credited_wicket
        bowler.dots += event.legal and event.runs == 0
        bowler.wpa -= wpa
        over_runs += charged
        if event.legal and event.legal_balls % 6 == 0:
            bowler.maidens += over_runs == 0
            over_runs = 0
        score_at_over[event.over] = event.score
        wickets_at_over[event.over] = event.wickets
    last = events[-1]
    score_at_over[last.over + 1:] = [last.score] * (19 - last.over)
    wickets_at_over[last.over + 1:] = [last.wickets] * (19 - last.over)
    return _BoxScore(batting, bowling, score_at_over, wickets_at_over)


def _one_innings(events, box):
    def column(rows, key):
        return np.asarray([[getattr(row, key) for row in rows]])

    last = events[-1]
    return _Innings(
        np.asarray([last.score]), np.asarray([last.wickets]), np.asarray(box.runs_at_over)[:, None],
        np.asarray([over <= last.over for over in range(20)]),
        column(box.batting, "runs"), column(box.batting, "balls"),
        column(box.batting, "fours"), column(box.batting, "sixes"),
        np.asarray([[row.dismissal is not None for row in box.batting]]),
        column(box.bowling, "balls"), column(box.bowling, "runs"),
        column(box.bowling, "wickets"), column(box.bowling, "dots"),
        np.asarray([box.wickets_at_over[over] for over in PHASE_END_OVERS])[:, None],
    )


def _matchday_result(names, batters, first_side, innings):
    first, chase = (events[-1] for events in innings)
    last = [first, chase] if first_side == 0 else [chase, first]
    diff = first.score - chase.score
    if not diff:
        winner, winner_name, margin, kind = "tie", None, "Match tied", "tie"
    else:
        winning_side = first_side if diff > 0 else 1 - first_side
        winner, winner_name = TEAM_KEYS[winning_side], names[winning_side]
        if diff > 0:
            margin, kind = f"{diff} {'run' if diff == 1 else 'runs'}", "runs"
        else:
            wickets = len(batters[winning_side]) - 1 - chase.wickets
            left = 120 - chase.legal_balls
            margin = f"{wickets} {'wicket' if wickets == 1 else 'wickets'} ({left} {'ball' if left == 1 else 'balls'} left)"
            kind = "wickets"
        margin = f"{winner_name} won by {margin}"
    return {
        "winner": winner, "winner_name": winner_name, "margin_text": margin, "margin_type": kind,
        **{f"{key}_score_str": f"{end.score}/{end.wickets} ({_scorecard_overs(end.legal_balls)})"
           for key, end in zip(TEAM_KEYS, last)},
    }


def _matchday_over_log(players, names, batters, bowlers, first_side, innings, curves, target):
    overs, momentum, key_notes = [], [], []
    for number, (events, curve) in enumerate(zip(innings, curves), 1):
        side = first_side if number == 1 else 1 - first_side
        team = TEAM_KEYS[side]
        if side == 1:
            curve = 1 - curve
        start = 0
        while start < len(events):
            initial = events[start]
            over = initial.over
            bowler_id = bowlers[1 - side][initial.bowler]
            bowler_name = players[bowler_id]["full_name"]
            short_bowler = players[bowler_id].get("name") or bowler_name
            balls, end = [], start
            note, note_swing = None, -1.0
            while end < len(events) and events[end].over == over:
                ball = events[end]
                batter_id = batters[side][ball.striker]
                batter = players[batter_id]["full_name"]
                label = f"{over}.{ball.legal_balls - over * 6 + (not ball.legal)}"
                dismissed_id = batters[side][ball.dismissed] if ball.dismissed is not None else None
                if dismissed_id is not None:
                    dismissed = players[dismissed_id]["full_name"]
                    description = f"OUT, {dismissed}"
                    if not ball.credited_wicket:
                        description += ", run out"
                    chip, candidate = "W", description
                elif ball.wide or ball.no_ball:
                    chip, candidate = ("Wd", None) if ball.wide else ("Nb", None)
                    unit = "wide" if ball.wide else "run"
                    description = f"{ball.runs} {unit}{'s' if ball.runs != 1 else ''}"
                    if ball.no_ball:
                        description = f"no-ball, {description}"
                    if ball.bat_runs:
                        description += f", {ball.bat_runs} off the bat"
                    if ball.bat_runs == 6:
                        candidate = f"{batter} hit six off a no-ball"
                elif ball.byes:
                    description = f"{ball.byes} {'bye or leg bye' if ball.byes == 1 else 'byes or leg byes'}"
                    chip, candidate = "·", None
                elif ball.bat_runs:
                    description = f"{ball.bat_runs} {'run' if ball.bat_runs == 1 else 'runs'}"
                    chip = str(ball.bat_runs)
                    candidate = f"{batter} hit six" if ball.bat_runs == 6 else None
                else:
                    chip, description, candidate = "·", "dot ball", None
                if ball.free_hit:
                    description += " (free hit)"
                score = f"{ball.score}/{ball.wickets}"
                commentary = f"{label} {short_bowler} to {batter}, {description}. {names[side]} {score}"
                if number == 2 and ball.score < target and end < len(events) - 1:
                    commentary += f", need {target - ball.score} off {120 - ball.legal_balls}"
                balls.append({
                    "ball_label": label, "outcome_chip": chip, "commentary": commentary + ".",
                    "batter_id": batter_id, "partner_id": batters[side][ball.partner],
                    "dismissed_player_id": dismissed_id, "legal": ball.legal,
                    "free_hit": ball.free_hit, "runs": ball.runs, "bat_runs": ball.bat_runs,
                    "extras": ball.charged_extras + ball.byes, "bowler_wicket": ball.credited_wicket,
                })
                swing = abs(curve[end + 1] - curve[end])
                if candidate is not None and swing > note_swing:
                    note, note_swing = candidate, swing
                end += 1
            last = events[end - 1]
            prior_score = events[start - 1].score if start else 0
            prior_wickets = events[start - 1].wickets if start else 0
            common = {"innings": number, "over": over + 1, "bowler_name": bowler_name,
                      "runs": last.score - prior_score, "wickets": last.wickets - prior_wickets}
            overs.append({**common, "batting_team": team, "score_str": f"{last.score}/{last.wickets}",
                          "balls": balls})
            before, after = float(curve[start]), float(curve[end])
            momentum.append({
                **common, "batting_team": team, "bowler_id": bowler_id,
                "score_after": last.score, "wickets_after": last.wickets,
                "team1_wp_before": before, "team1_wp_after": after, "team1_wp_swing": after - before,
            })
            key_notes.append(note)
            start = end
    turning_points = []
    ranked = sorted(range(len(momentum)), key=lambda i: -abs(momentum[i]["team1_wp_swing"]))[:3]
    for i in ranked:
        over = momentum[i]
        swing = over["team1_wp_swing"]
        headline = (f"{names[int(swing < 0)]} gained {100 * abs(swing):.1f} percentage points"
                    if swing else "Win probability held steady")
        turning_points.append({
            **over, "headline": headline,
            "note": key_notes[i] or f"{over['runs']} runs, {over['wickets']} wickets in the over",
        })
    return overs, momentum, turning_points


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
        self._simulation_grid.cache_clear()
        self._simulation_extra_cdfs.cache_clear()
        self.players = player_lookup(db_path)
        self._use_broadcast_names()
        self.extras = _fit_extras(deliveries, balls)
        self.entry_states = _entry_states(deliveries, balls)
        self.phase_usage = _phase_usage(deliveries, "bowler_id")
        self.type_usage = _phase_usage(deliveries, "bowling_type")
        self.pacing = _pacing_table(balls, deliveries, self.players)
        self.tail_batting_weights = self._tail_batting_weights(db_path)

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
    def load(cls, model_dir: str | Path = DEFAULT_MODEL_DIR, db_path: str | Path = DEFAULT_DB) -> BallSimulatorModel:
        model = cls()
        directory = Path(model_dir)
        model.__dict__.update(deepcopy(warm_ball_simulator_artifact(directory)))
        model.model_dir = directory
        model.db_path = Path(db_path).resolve()
        if "era_profiles" not in model.layers:
            raise ValueError("The simulator artifact predates era profiles. Run `uv run python -m models.ball_simulator`.")
        model._use_broadcast_names()
        model.pacing = pd.read_parquet(directory / "batter_pacing.parquet")
        model.pacing["full_name"] = model.pacing.player_id.map(
            {pid: player["full_name"] for pid, player in model.players.items()}
        ).fillna(model.pacing["full_name"])
        if "tail_batting_weights" not in vars(model):
            model.tail_batting_weights = model._tail_batting_weights(db_path)
        return model

    def _tail_batting_weights(self, db_path):
        pacing = self.pacing.set_index("player_id")
        bowlers = load_players(db_path).set_index("player_id").playing_role.str.casefold().eq("bowler")
        # Some debutants have no listed role. Their bowling usage and late
        # batting entries provide evidence that they belong in the tail.
        for pid in self.phase_usage.keys() & bowlers.index:
            if pid not in pacing.index or (pd.isna(pacing.loc[pid, "median_entry_over"])
                    or pacing.loc[pid, "median_entry_over"] >= 14 and pacing.loc[pid, "balls"] < 60):
                bowlers.loc[pid] = True
        balls = pacing.balls.reindex(bowlers[bowlers].index, fill_value=0)
        return (TAIL_PRIOR_BALLS / (TAIL_PRIOR_BALLS + balls)).to_dict()

    def _shrink_tail_batting(self, probs, batters, *, batter_axis):
        weights = np.array([self.tail_batting_weights.get(pid, 0) for pid in batters])
        shape = [1] * probs.ndim
        shape[batter_axis] = len(batters)
        weights = weights.reshape(shape)
        return (1 - weights) * probs + weights * TAIL_BATTING_PRIOR

    def _use_broadcast_names(self) -> None:
        for pid, player in self.players.items():
            player["full_name"] = player_label(self.players, pid)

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
        probs = self._shrink_tail_batting(_predict(context, shifts, self.weights), [batter_id], batter_axis=0)
        return dict(zip(OUTCOMES, probs[0].tolist()))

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
        records = rows.astype(object).where(rows.notna(), None).to_dict("records")
        for row in records:
            row["display_name"] = row["full_name"]
        return records

    @lru_cache(maxsize=4)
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

    def _known_player_ids(self, ids):
        return [pid for pid in ids if not pid.startswith("ipl2027:") and pid in self.players]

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

    def _resolve_bowling_plan(self, bowlers, types, plan, team):
        if plan is None:
            return self._bowling_plan(bowlers, types)
        if not isinstance(plan, (list, tuple)) or len(plan) != 20:
            raise ValueError(f"{team} bowling plan must contain exactly 20 player IDs")
        if any(not isinstance(pid, str) or pid not in bowlers for pid in plan):
            raise ValueError(f"{team} bowling plan contains an unknown bowling option")
        if max(Counter(plan).values()) > 4:
            raise ValueError(f"{team} bowling plan allows at most 4 overs per bowler")
        if any(a == b for a, b in zip(plan, plan[1:])):
            raise ValueError(f"{team} bowling plan cannot assign consecutive overs to the same bowler")
        return [bowlers.index(pid) for pid in plan]

    def _match_rosters(self, batters, bowlers, plans, batting_first, era):
        self._validate_era(era)
        if batting_first not in (*TEAM_KEYS, "random"):
            raise ValueError("batting_first must be team1, team2, or random")
        types, resolved = [], []
        for team, bats, bowls, plan in zip(TEAM_KEYS, batters, bowlers, plans):
            self._validate_players(bats, 7, 11, f"{team} batters")
            self._validate_players(bowls, 5, 7, f"{team} bowlers")
            types.append([self._bowling_type(player) for player in bowls])
            resolved.append(self._resolve_bowling_plan(bowls, types[-1], plan, team))
        return types, resolved

    @staticmethod
    def _resolved_plan_ids(bowlers, plans):
        return {key: [roster[i] for i in plan] for key, roster, plan in zip(TEAM_KEYS, bowlers, plans)}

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

    def _simulation_tables(self, batters, bowlers, types, plan, venue, innings, era=DEFAULT_ERA, *, tail_prior=True):
        batters, bowlers, types, plan = map(tuple, (batters, bowlers, types, plan))
        context, skill = self._simulation_components(batters, bowlers, types, plan, innings)
        multiplier, venues = self._simulation_lookups[1][era]
        probs = _counts_to_probs((context * (multiplier * venues.get(venue, 1))) * skill)
        if tail_prior:
            probs = self._shrink_tail_batting(probs, batters, batter_axis=1)
        cdf = np.cumsum(probs, axis=-1).astype(np.float32)
        cdf[..., -1] = 1
        overs = [self._simulation_extra_cdfs(phase, types[b], bowlers[b]) for phase, b in zip(OVER_PHASES, plan)]
        delivery, dots = map(np.stack, zip(*overs))
        return cdf, delivery, dots, self.extras["no_ball_hit"], [self.extras["wicket_credit"][p] for p in OVER_PHASES]

    @lru_cache(maxsize=96)
    def _simulation_components(self, batters, bowlers, types, plan, innings):
        axes = {
            "phase": (0, tuple(PHASES)), "bowler_id": (1, bowlers), "bowling_type": (1, types),
            "batter_id": (2, batters), "batter_hand": (2, tuple(self._batting_hand(b) for b in batters)),
            "balls_faced_bucket": (3, range(len(BALLS_BUCKETS))), "wickets_bucket": (4, range(4)),
            "innings": (None, (innings,)),
        }
        context = self.layers["league"]
        for i, keys in enumerate(CONTEXT_KEYS):
            values = self._simulation_grid(False, i, tuple(axes[key] for key in keys))
            context = np.where(np.isnan(values), context, values)
        shift = np.zeros(len(OUTCOMES))
        for i, (keys, _, _) in enumerate(SKILL_LAYERS):
            shift = shift + self._simulation_grid(True, i, tuple(axes[key] for key in keys))
        phases = [PHASE_ID[phase] for phase in OVER_PHASES]
        return context[phases, plan], np.exp(shift[phases, plan])

    @lru_cache(maxsize=256)
    def _simulation_grid(self, is_skill, i, labels):
        # Each layer only sees a subset of the innings axes. A change of
        # opponent or venue can reuse grids for all layers it leaves intact.
        contexts, _, skills = self._simulation_lookups
        keys = SKILL_LAYERS[i][0] if is_skill else CONTEXT_KEYS[i]
        table = skills[i] if is_skill else contexts[i]
        fallback = np.full(len(OUTCOMES), 1 if is_skill else np.nan, dtype=float)
        grid = _grid_values(table, keys, dict(zip(keys, labels)), fallback)
        return self.weights[i] * np.log(grid) if is_skill else grid

    @lru_cache(maxsize=64)
    def _match_tables(self, batters, bowlers, types, plan, venue, innings, era):
        return self._simulation_tables(batters, bowlers, types, plan, venue, innings, era)

    @lru_cache(maxsize=1024)
    def _simulation_extra_cdfs(self, phase, bowling_type, bowler):
        return tuple(_extras_cdf(self.extras[kind], phase, bowling_type, bowler)
                     for kind in ("delivery", "legal_dot"))

    @cached_property
    def _matchday_win_model(self):
        from models.win_probability import WinProbabilityModel

        return WinProbabilityModel.load(getattr(self, "model_dir", DEFAULT_MODEL_DIR))

    def _captain_plan(self, start, quotas, first, last):
        remaining = 20 - start
        ids = list(quotas)
        caps = list(quotas.values())
        if first is not None and (first == last or not quotas.get(first)):
            raise ValueError("Next bowler needs an over left and must sit out after bowling the previous over")
        previous = ids.index(last) if last in ids else None

        def capacity(count, barred):
            return sum(min(quota, (count + int(i != barred)) // 2) for i, quota in enumerate(caps))

        # Add only the unassigned capacity needed for a legal rotation. Named
        # bowlers always keep the exact ceilings supplied by the captain.
        forced = ids.index(first) if first is not None else None
        if forced is not None:
            caps[forced] -= 1
        open_overs = remaining - int(forced is not None)
        shortage = max(0, open_overs - capacity(open_overs, forced if forced is not None else previous))
        if forced is not None:
            caps[forced] += 1
        unassigned = shortage
        while unassigned:
            quota = min(unassigned, 4, (open_overs + 1) // 2)
            ids.append(None)
            caps.append(quota)
            unassigned -= quota

        types = [self._bowling_type(pid) for pid in ids]
        usage = np.array([self.phase_usage.get(pid, self.type_usage.get(kind, np.ones(3)))
                          for pid, kind in zip(ids, types)])
        plan = [0] * start
        for over in range(start, 20):
            phase = PHASE_ID[OVER_PHASES[over]]
            scores = usage[:, phase] - 0.65 * usage[:, phase:].max(axis=1)
            order = [forced] if over == start and forced is not None else sorted(
                range(len(ids)), key=lambda i: (ids[i] is None, -scores[i]))
            for i in order:
                if i == previous or not caps[i]:
                    continue
                caps[i] -= 1
                if capacity(19 - over, i) >= 19 - over:
                    plan.append(i)
                    previous = i
                    break
                caps[i] += 1
            else:
                raise RuntimeError("Could not complete the tactical bowling rotation")
        return ids, types, plan, shortage

    def _scenario_samples(self, innings, over, runs, wickets, target, venue_canonical, era,
                          striker_id, non_striker_id, next_batter_ids, n_sims, seed, *,
                          bowler_id=None, bowler_quotas=None, next_bowler_id=None, last_bowler_id=None,
                          allow_shared_players=False):
        self._validate_era(era)
        start = overs_to_balls(over)
        if start >= 120 or wickets >= 10 or (innings == 2 and runs >= target):
            raise ValueError("The innings is already complete")
        target = target if innings == 2 else None
        batters = [striker_id, non_striker_id, *next_batter_ids]
        self._validate_players(batters, 2, 11 - wickets, "batting order")
        # Unknown future batting slots use league-average players and stay out of
        # the editable dugout returned to the captain.
        bats = [None] * wickets + batters + [None] * (11 - wickets - len(batters))
        if bowler_id is not None:
            self._validate_players([bowler_id], 1, 1, "bowler")
            if not allow_shared_players and bowler_id in batters:
                raise ValueError("A player cannot be on both the batting and bowling sides")
            bowls, types, plan = [bowler_id], [self._bowling_type(bowler_id)], [0] * 20
            stop, shortage = (start // 6 + 1) * 6, 0
        else:
            quotas = {row["player_id"]: row["overs_left"] for row in bowler_quotas}
            if len(quotas) != len(bowler_quotas):
                raise ValueError("Bowler quotas must contain distinct players")
            self._validate_players(list(quotas), 0, 11, "bowler quotas")
            if not allow_shared_players and set(batters).intersection([*quotas, next_bowler_id, last_bowler_id]):
                raise ValueError("A player cannot be on both the batting and bowling sides")
            bowls, types, plan, shortage = self._captain_plan(start // 6, quotas, next_bowler_id, last_bowler_id)
            stop = 120

        tables = self._simulation_tables(bats, bowls, types, plan, venue_canonical, innings, era)
        pressure = self._scenario_chase_pressure(tables) if target is not None else None
        chase_cdf = lru_cache(maxsize=4096)(pressure.cdf) if pressure is not None else None
        prepared = tables[1].tolist(), tables[2].tolist(), list(tables[3])
        batch_chase = target is not None and bowler_id is None
        seeds = np.random.SeedSequence(seed).generate_state(2 if batch_chase else n_sims + 1).tolist()
        kwargs = dict(start_ball=start, stop_ball=stop, score=runs, wickets=wickets, prepared=prepared,
                      chase_cdf=chase_cdf)
        sample, strike, partner = _sample_matchday_innings(tables, 11, plan, seeds[0], target,
                                                            capture_state=True, **kwargs)
        delivery_count = dot_count = boundary_count = 0
        if batch_chase:
            forecast = _sample_innings(
                tables, 11, len(bowls), plan, n_sims, seeds[1], target=np.full(n_sims, target - 1),
                start_wickets=wickets, live_start=(start, runs), chase_pressure=pressure,
            )
            scores, down = forecast.runs, forecast.wickets
        else:
            final = np.empty((n_sims, 3), dtype=int)
            for i, draw in enumerate(seeds[1:]):
                events = _sample_matchday_innings(tables, 11, plan, draw, target, **kwargs)
                end = events[-1]
                final[i] = end.score, end.wickets, end.legal_balls
                if bowler_id is not None:
                    delivery_count += sum(event.legal for event in events)
                    dot_count += sum(event.legal and event.runs == 0 for event in events)
                    boundary_count += sum(event.legal and event.bat_runs in (4, 6) for event in events)
            scores, down, balls = final.T

        wp = self._matchday_win_model
        context = wp._live_venue(venue_canonical)

        def odds(score, wickets, legal_balls):
            values = wp.batting_win_prob(innings, 120 - np.asarray(legal_balls), score, wickets, *context, target)
            if target is not None:
                tied = (np.asarray(score) == target - 1) & ((np.asarray(wickets) == 10) | (np.asarray(legal_balls) == 120))
                values = np.where(tied, 0.5, values)
            return values

        curve = odds([event.score for event in sample], [event.wickets for event in sample],
                     [event.legal_balls for event in sample])
        replay = []
        for event, probability in zip(sample, curve):
            def batter_name(slot):
                pid = bats[slot]
                return player_label(self.players, pid) if pid is not None else "Unassigned batter"

            pid = bowls[event.bowler]
            bowler_name = (player_label(self.players, pid) if pid is not None else
                           f"Relief bowler {event.bowler - bowls.index(None) + 1}")
            striker_name = batter_name(event.striker)
            outcome = ("W" if event.dismissed is not None else "WD" if event.wide else "NB" if event.no_ball
                       else str(event.bat_runs))
            unit = "wide" if event.wide else "run"
            detail = f"{event.runs} {unit}{'s' if event.runs != 1 else ''}"
            if event.dismissed is not None:
                detail = f"{batter_name(event.dismissed)} is out" + (f", {detail}" if event.wide else "")
            replay.append({
                "ball_label": f"{event.over}.{(event.legal_balls - 1) % 6 + 1 if event.legal else event.legal_balls % 6 + 1}",
                "striker_name": striker_name, "bowler_name": bowler_name, "outcome": outcome,
                "runs": event.runs, "is_legal": event.legal, "is_wicket": event.dismissed is not None, "score_after": event.score,
                "wickets_after": event.wickets, "batting_win_prob_after": round(float(probability), 4),
                "commentary": f"{bowler_name} to {striker_name}, {detail}.",
            })

        last = sample[-1]
        complete = last.legal_balls == 120 or last.wickets == 10 or (target is not None and last.score >= target)
        if target is None or not complete:
            summary = f"{last.score}/{last.wickets} after {_scorecard_overs(last.legal_balls)} overs"
        elif last.score >= target:
            summary = f"Chase won by {10 - last.wickets} wickets"
        elif last.score == target - 1:
            summary = "Scores level. Super Over required."
        else:
            summary = f"Chase lost by {target - 1 - last.score} runs"

        def objective(values, name):
            low, middle, high = np.percentile(values, [10, 50, 90])
            return {f"mean_{name}": float(np.mean(values)), f"median_{name}": float(middle),
                    f"p10_{name}": float(low), f"p90_{name}": float(high)}

        def histogram(values, key):
            return [{key: int(value), "count": int(count)} for value, count in sorted(Counter(values).items())]

        if bowler_id is not None:
            probabilities = odds(scores, down, balls)
            batting_odds = objective(probabilities, "batting_wp_after")
            del batting_odds["median_batting_wp_after"]
            return {
                "n_sims": n_sims, "bowler_id": bowler_id, "balls": replay,
                "batting_win_prob_before": round(float(odds(runs, wickets, start)[0]), 4),
                "end_state": {"over": float(_scorecard_overs(last.legal_balls)), "runs": last.score,
                              "wickets": last.wickets, "striker_id": bats[strike] if strike is not None else None,
                              "non_striker_id": bats[partner] if partner is not None else None,
                              "next_batter_ids": [pid for pid in bats[last.wickets + 2:] if pid is not None],
                              "innings_complete": complete, "result_summary": summary},
                "distribution": {**objective(scores - runs, "runs"), **batting_odds,
                                 "wicket_prob": float(np.mean(down > wickets)),
                                 "dot_pct": dot_count / max(1, delivery_count),
                                 "boundary_pct": boundary_count / max(1, delivery_count),
                                 "chase_completed_prob": float(np.mean(scores >= target)) if target else None,
                                 "runs_histogram": histogram(scores - runs, "runs")},
            }

        sample_overs = []
        for over_num in dict.fromkeys(event.over for event in sample):
            deliveries = [ball for event, ball in zip(sample, replay) if event.over == over_num]
            finish = deliveries[-1]
            sample_overs.append({"over_num": over_num + 1, "bowler_id": bowls[plan[over_num]],
                                 "bowler_name": finish["bowler_name"], "runs": sum(b["runs"] for b in deliveries),
                                 "wickets": sum(b["is_wicket"] for b in deliveries), "score_after": finish["score_after"],
                                 "batting_wp_after": finish["batting_win_prob_after"], "balls": deliveries})
        return {"n_sims": n_sims, **objective(scores, "score"), "all_out_prob": float(np.mean(down == 10)),
                "chase_win_prob": float(np.mean(scores >= target)) if target else None,
                "mean_wickets": float(np.mean(down)), "score_distribution": histogram(scores, "score"),
                "sample_overs": sample_overs, "sample_result_summary": summary,
                "quota_note": (f"Relief bowlers covered {shortage} unassigned {'over' if shortage == 1 else 'overs'} to complete a legal rotation."
                               if shortage else None)}

    def _scenario_chase_pressure(self, tables):
        neutral = self._simulation_tables(
            [None], [None], [self._bowling_type(None)], [0] * 20, None, 2, "all_time",
        )
        pressure = _chase_pressure_probabilities(str(getattr(self, "db_path", DEFAULT_DB)))
        return _ChasePressure(pressure, tables, neutral)

    def simulate_over(self, **kwargs):
        return self._scenario_samples(**kwargs)

    def simulate_innings(self, **kwargs):
        return self._scenario_samples(**kwargs)

    def _team_projection(self, name, batters, bowlers, batting, bowling, win_prob):
        runs = batting.batter_runs.mean(axis=0)
        balls = batting.batter_balls.mean(axis=0)
        bat_projections = [{
            "player_id": player, "full_name": self.players[player]["full_name"],
            "display_name": self.players[player]["full_name"],
            "avg_runs": float(runs[i]), "avg_balls": float(balls[i]),
            "projected_sr": float(100 * runs[i] / balls[i]) if balls[i] else None,
            "prob_30_plus": float((batting.batter_runs[:, i] >= 30).mean()),
            "prob_50_plus": float((batting.batter_runs[:, i] >= 50).mean()),
            "projected_fours": float(batting.batter_fours[:, i].mean()),
            "projected_sixes": float(batting.batter_sixes[:, i].mean()),
            "boundary_pct": _rate(int(batting.batter_fours[:, i].sum() + batting.batter_sixes[:, i].sum()),
                                  int(batting.batter_balls[:, i].sum()), 100),
            "dismissal_prob": float(batting.batter_dismissed[:, i].mean()),
        } for i, player in enumerate(batters)]
        bowled = bowling.bowler_balls.mean(axis=0)
        conceded = bowling.bowler_runs.mean(axis=0)
        wickets = bowling.bowler_wickets.mean(axis=0)
        bowl_projections = [{
            "player_id": player, "full_name": self.players[player]["full_name"],
            "display_name": self.players[player]["full_name"],
            "overs": float(bowled[i] / 6), "avg_runs": float(conceded[i]), "avg_wickets": float(wickets[i]),
            "projected_econ": float(6 * conceded[i] / bowled[i]) if bowled[i] else None,
            "p_2plus_wickets": float((bowling.bowler_wickets[:, i] >= 2).mean()),
            "p_3plus_wickets": float((bowling.bowler_wickets[:, i] >= 3).mean()),
            "dot_pct": _rate(int(bowling.bowler_dots[:, i].sum()), int(bowling.bowler_balls[:, i].sum()), 100),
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
                                    "display_name": self.players[pid]["full_name"],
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
        batting_first: str = "team1", team1_bowling_plan: list[str] | None = None,
        team2_bowling_plan: list[str] | None = None,
    ) -> dict:
        start = perf_counter()
        n_sims, seed = self._simulation_inputs(n_sims, seed)
        batters = (team1_batters, team2_batters)
        bowlers = (team1_bowlers, team2_bowlers)
        types, plans = self._match_rosters(
            batters, bowlers, (team1_bowling_plan, team2_bowling_plan), batting_first, era,
        )

        def simulate_order(first_side, n, rng_seed):
            def sample(side, innings, target=None):
                other = 1 - side
                tables = self._match_tables(
                    tuple(batters[side]), tuple(bowlers[other]), tuple(types[other]), tuple(plans[other]),
                    venue_canonical, innings, era,
                )
                return _sample_innings(tables, len(batters[side]), len(bowlers[other]), plans[other],
                                       n, rng_seed + innings - 1, target=target)

            first = sample(first_side, 1)
            return first, sample(1 - first_side, 2, target=first.runs)

        order_splits = {}
        if batting_first == "random":
            n_first = n_sims // 2
            n_second = n_sims - n_first
            a_first, b_chase = simulate_order(0, n_first, seed)
            b_first, a_chase = simulate_order(1, n_second, seed + 2)
            first = _join_innings(a_first, a_chase)
            second = _join_innings(b_chase, b_first)
            order_splits["order_splits"] = {
                "team1_bat_first_win_prob": float((a_first.runs > b_chase.runs).mean()),
                "team2_bat_first_win_prob": float((b_first.runs > a_chase.runs).mean()),
                "n_team1_bat_first": n_first, "n_team2_bat_first": n_second,
            }
            close = _close_finishes(np.concatenate((a_first.runs, b_first.runs)),
                                    np.concatenate((b_chase.runs, a_chase.runs)),
                                    np.concatenate((b_chase.legal_balls, a_chase.legal_balls)))
            chases = (True, True)
        else:
            chases = (batting_first == "team2", batting_first == "team1")
            defending, chasing = simulate_order(TEAM_KEYS.index(batting_first), n_sims, seed)
            first, second = (defending, chasing) if batting_first == "team1" else (chasing, defending)
            close = _close_finishes(defending.runs, chasing.runs, chasing.legal_balls)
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
        resolved = self._resolved_plan_ids(bowlers, plans)
        team_stats, phase_stats = _match_stats((first, second), chases)
        result = {
            "venue_canonical": venue_canonical, "n_sims": n_sims, "seed": seed, "era": era,
            "team1": self._team_projection(team1_name, team1_batters, team1_bowlers, first, second, first_wins),
            "team2": self._team_projection(team2_name, team2_batters, team2_bowlers, second, first, second_wins),
            "tie_prob": tie, "score_histogram": histogram, "over_progression": progress,
            "player_win_impact": self._player_win_impact(
                (first, second), ((team1_batters, team1_bowlers), (team2_batters, team2_bowlers)),
            ),
            "bowling_plans": {key: [self.players[pid]["full_name"] for pid in plan] for key, plan in resolved.items()},
            "resolved_plan_ids": resolved, "team_stats": team_stats, "phase_stats": phase_stats,
            "close_finishes": close, **order_splits,
        }
        result["runtime_ms"] = 1000 * (perf_counter() - start)
        return result

    def simulate_matchday(
        self, team1_name: str, team1_batters: list[str], team1_bowlers: list[str],
        team2_name: str, team2_batters: list[str], team2_bowlers: list[str],
        venue_canonical: str, seed: int = 42, era: str = DEFAULT_ERA, batting_first: str = "team1",
        team1_bowling_plan: list[str] | None = None, team2_bowling_plan: list[str] | None = None,
        wp_model=None,
    ) -> dict:
        """Play and score a single match, including all recorded delivery events."""
        _, seed = self._simulation_inputs(100, seed)
        names = (team1_name, team2_name)
        batters = (team1_batters, team2_batters)
        bowlers = (team1_bowlers, team2_bowlers)
        types, plans = self._match_rosters(
            batters, bowlers, (team1_bowling_plan, team2_bowling_plan), batting_first, era,
        )
        if wp_model is None:
            wp_model = self._matchday_win_model

        def tables(side, innings):
            other = 1 - side
            return self._match_tables(tuple(batters[side]), tuple(bowlers[other]), tuple(types[other]),
                                      tuple(plans[other]), venue_canonical, innings, era)

        return self._play_matchday(names, batters, bowlers, plans, venue_canonical,
                                   seed, era, batting_first, wp_model, tables)

    def _play_matchday(self, names, batters, bowlers, plans, venue, seed, era, batting_first,
                       wp_model, tables, *, full=True):
        toss = None
        if batting_first == "random":
            toss_side, bowls = map(int, np.random.default_rng([seed, 2]).integers(2, size=2))
            toss = {"winner": TEAM_KEYS[toss_side], "decision": "bowl" if bowls else "bat"}
            first_side = toss_side ^ bowls
        else:
            first_side = TEAM_KEYS.index(batting_first)
        chasing_side = 1 - first_side
        first = _sample_matchday_innings(tables(first_side, 1), len(batters[first_side]),
                                         plans[chasing_side], seed)
        target = first[-1].score + 1
        chase = _sample_matchday_innings(tables(chasing_side, 2), len(batters[chasing_side]),
                                         plans[first_side], seed + 1, target)
        innings = (first, chase)
        result = _matchday_result(names, batters, first_side, innings)
        win = result["winner"]
        chase_result = 0.5 if win == "tie" else float(win == TEAM_KEYS[chasing_side])
        curves = _matchday_probabilities(wp_model, venue, innings, target, chase_result)
        boxes = [_matchday_box_scores(events, curve, len(batters[side]), len(bowlers[1 - side]))
                 for side, events, curve in zip((first_side, chasing_side), innings, curves)]
        scorecards, motm = self._matchday_scorecards(batters, bowlers, first_side, innings, boxes)
        recap = {
            "seed": seed, "match_number": seed, "batting_first_team": TEAM_KEYS[first_side], "toss": toss,
            "team1_name": names[0], "team2_name": names[1], "venue_canonical": venue, "era": era,
            "no_result": False, "result": result, "scorecards": scorecards, "player_of_the_match": motm,
        }
        if full:
            stats = [_one_innings(events, box) for events, box in zip(innings, boxes)]
            ordered_stats = stats if first_side == 0 else stats[::-1]
            teams, phases = _match_stats(ordered_stats, (first_side == 1, first_side == 0))
            overs, momentum, turning_points = _matchday_over_log(
                self.players, names, batters, bowlers, first_side, innings, curves, target,
            )
            recap.update({
                "team_stats": teams, "phase_stats": phases, "overs": overs, "momentum": momentum,
                "turning_points": turning_points, "resolved_plan_ids": self._resolved_plan_ids(bowlers, plans),
                "close_finishes": _close_finishes(stats[0].runs, stats[1].runs, stats[1].legal_balls),
            })
        return recap

    def _matchday_scorecards(self, batters, bowlers, first_side, innings, boxes):
        players = self.players
        historical = _historical_match_wpa(getattr(self, "model_dir", DEFAULT_MODEL_DIR))
        cards, candidates = {}, []
        for side, team in enumerate(TEAM_KEYS):
            i = int(side != first_side)
            batting = boxes[i].batting
            bowling = boxes[1 - i].bowling
            opposition = bowlers[1 - side]
            bat_lines, bowl_lines = [], []
            match_wpa = {}
            for pid, row in zip(batters[side], batting):
                match_wpa[pid] = (row.balls, row.wpa)
            for pid, row in zip(bowlers[side], bowling):
                deliveries, wpa = match_wpa.get(pid, (0, 0.0))
                match_wpa[pid] = (deliveries + row.deliveries_bowled, wpa + row.wpa)
            ratings = {pid: (_wpa_rating(wpa, historical), wpa) if deliveries else (None, None)
                       for pid, (deliveries, wpa) in match_wpa.items()}

            batting_summaries, bowling_summaries = {}, {}
            for pid, row in zip(batters[side], batting):
                rating, total_wpa = ratings[pid]
                out = row.dismissal
                if out is None:
                    dismissal = "not out" if row.did_bat else "did not bat"
                elif out.credited_wicket:
                    bowler = players[opposition[out.bowler]]["full_name"]
                    dismissal = f"b {bowler}"
                else:
                    dismissal = "run out"
                bat_lines.append({
                    "player_id": pid, "full_name": players[pid]["full_name"], "runs": row.runs, "balls": row.balls,
                    "display_name": players[pid]["full_name"],
                    "fours": row.fours, "sixes": row.sixes, "sr": _rate(row.runs, row.balls, 100),
                    "out": out is not None, "dismissal_text": dismissal, "did_bat": row.did_bat,
                    "rating": rating, "wpa": total_wpa, "batting_wpa": row.wpa if row.balls else None,
                })
                if row.balls:
                    batting_summaries[pid] = f"{row.runs}{'*' if out is None else ''} ({row.balls})"
            for pid, row in zip(bowlers[side], bowling):
                rating, total_wpa = ratings[pid]
                overs = _scorecard_overs(row.balls)
                bowl_lines.append({
                    "player_id": pid, "full_name": players[pid]["full_name"], "overs_str": overs,
                    "display_name": players[pid]["full_name"],
                    "balls": row.balls, "deliveries_bowled": row.deliveries_bowled, "runs": row.runs,
                    "wickets": row.wickets, "econ": _rate(row.runs, row.balls, 6),
                    "dots": row.dots, "maidens": row.maidens, "rating": rating, "wpa": total_wpa,
                    "bowling_wpa": row.wpa if row.deliveries_bowled else None,
                })
                if row.deliveries_bowled:
                    figure = overs.removesuffix(".0")
                    bowling_summaries[pid] = f"{figure}-{row.maidens}-{row.runs}-{row.wickets}"
            for pid, (rating, wpa) in ratings.items():
                if wpa is None:
                    continue
                lines = [summaries[pid] for summaries in (batting_summaries, bowling_summaries) if pid in summaries]
                candidates.append({
                    "player_id": pid, "full_name": players[pid]["full_name"], "team": team,
                    "display_name": players[pid]["full_name"],
                    "rating": rating, "wpa": wpa, "summary_line": f"{' & '.join(lines)} · {wpa:+.2f} WPA",
                })
            last = innings[i][-1]
            cards[team] = {
                "batting": bat_lines, "bowling": bowl_lines, "extras": last.score - sum(row["runs"] for row in bat_lines),
                "total_runs": last.score, "wickets": last.wickets, "legal_balls": last.legal_balls,
                "overs_str": _scorecard_overs(last.legal_balls),
            }
        candidates.sort(key=lambda row: -row["wpa"])
        best = candidates[0]
        ties = [{key: row[key] for key in ("player_id", "full_name", "display_name", "team")}
                for row in candidates[1:] if row["wpa"] == best["wpa"]]
        return cards, {**best, "tied_with": ties}

    def optimize_entry_point(
        self, batter_id: str, venue_canonical: str, opposition_bowler_ids: list[str] | None = None,
        innings: int = 1, n_sims: int = 400, seed: int = 42, era: str = DEFAULT_ERA,
    ) -> dict:
        self._validate_era(era)
        self._validate_players([batter_id], 1, 1, "batter")
        n_sims, seed = self._simulation_inputs(n_sims, seed)
        if innings not in (1, 2):
            raise ValueError("Innings must be 1 or 2")
        bowlers = [] if opposition_bowler_ids is None else opposition_bowler_ids
        self._validate_players(bowlers, 0, 11, "opposition bowlers")
        return deepcopy(self._entry_point_cached(batter_id, venue_canonical, tuple(bowlers), innings, n_sims, seed, era))

    @lru_cache(maxsize=32)
    def _entry_point_cached(self, batter_id, venue_canonical, bowlers, innings, n_sims, seed, era):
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
        entry_states = [(entry - 1, *self.entry_states[innings, entry - 1]) for entry in ENTRY_OVERS]
        paired = _sample_innings((replacement, *event_tables), 11, len(bowlers), plan, n_sims, seed,
                                  entry_comparison=(entry_states, cdf[:, 1]))
        curve = []
        for index, (start, wickets, _) in enumerate(entry_states):
            slot = wickets + 1 if wickets else 0
            offset = index * 2 * n_sims
            featured = slice(offset, offset + n_sims)
            baseline = slice(offset + n_sims, offset + 2 * n_sims)
            added = paired.runs[featured] - paired.runs[baseline]
            mean = float(added.mean())
            uncertainty = 1.96 * float(added.std(ddof=1)) / np.sqrt(n_sims)
            batter_runs = float(paired.batter_runs[featured, slot].mean())
            batter_balls = float(paired.batter_balls[featured, slot].mean())
            curve.append({
                "entry_over": start + 1, "phase": OVER_PHASES[start],
                "expected_team_runs_added": mean, "runs_added_ci": [float(mean - uncertainty), float(mean + uncertainty)],
                "expected_batter_runs": batter_runs, "expected_batter_balls": batter_balls,
                "expected_batter_sr": _rate(batter_runs, batter_balls, 100),
                "expected_boundary_pct": _rate(float(paired.batter_boundaries[featured, slot].mean()), batter_balls, 100),
                "dismissal_prob": float(paired.batter_dismissed[featured, slot].mean()),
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
            "display_name": player["full_name"],
            "innings": innings, "n_sims": n_sims, "seed": seed, "era": era, "curve": curve,
            "optimal_entry_over": over, "optimal_window_label": window,
            "insight": (f"With {player['full_name']} entering in over {over}, the team projects to score "
                        f"{abs(added_runs):.1f} {direction} runs than with a league-average batter."),
        }


if __name__ == "__main__":
    print(json.dumps(BallSimulatorModel().train(), indent=2))
