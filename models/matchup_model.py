"""Batter vs bowler / bowling-type ball-outcome model (ARCHITECTURE.md Section 3.2).

Each ball's outcome rate (runs, bowler dismissal, boundary, dot) is a product of
layers, each estimated with empirical-Bayes shrinkage toward the layer above:

    context(phase x innings x bowling_type x venue)
      x batter skill vs that bowling type   (shrunk to batter overall, then league)
      x bowler skill vs that batting hand   (shrunk to bowler overall, then type average)
      x direct head-to-head residual        (shrunk to 1)

Shrinkage uses Gamma-Poisson conjugacy on "observed vs expected" counts: a
layer's multiplier is (O + m) / (E + m), with the prior strength m fitted by
method of moments from how much the multipliers really vary across players. So a
6-ball head-to-head barely moves the estimate while 60+ balls carry real weight.

A small calibrated GLM stacker then learns how much to trust each layer. It is
fitted on 2022-2023 balls using layers estimated only from 2008-2021, so the
weights it learns are out-of-sample weights, then scored on 2024-2026.
"""

from __future__ import annotations

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression, PoissonRegressor
from sklearn.metrics import log_loss, mean_absolute_error, mean_squared_error

from models.common import (
    DEFAULT_DB,
    DEFAULT_MODEL_DIR,
    PHASES,
    TRAIN_LAST_SEASON,
    load_deliveries,
    player_lookup,
    rnd,
)

OUTCOMES = ("runs", "dis", "bnd", "dot")
# Var/mean of the per-ball outcome; runs per ball are over-dispersed relative
# to Poisson (0s and 4s/6s), which widens the effective noise in run ratios.
PHI = np.array([2.2, 1.0, 1.0, 1.0])
CONTEXT_HALF_LIFE = 3.0   # seasons; scoring conditions drift fast (Impact Player era)
PLAYER_HALF_LIFE = 6.0    # seasons; skill drifts slower
STACK_FIT_SEASONS = (2022, 2023)
WICKET_RUN_VALUE = 8.0    # runs a dismissal costs a batting side mid-innings, for edge scoring


def _ball_frame(db_path) -> pd.DataFrame:
    d = load_deliveries(db_path)
    d = d[d.is_batter_ball & (d.bowling_type != "Unknown")]
    return pd.DataFrame({
        "season": d.season.to_numpy(),
        "phase": d.phase.to_numpy(),
        "innings": d.innings.to_numpy(),
        "bowling_type": d.bowling_type.to_numpy(),
        "venue": d.venue_canonical.to_numpy(),
        "batter_id": d.batter_id.to_numpy(),
        "bowler_id": d.bowler_id.to_numpy(),
        "hand": d.batter_hand.to_numpy(),
        "runs": d.runs_batter.to_numpy(dtype=float),
        "dis": d.bowler_dismissal_of_batter.to_numpy(dtype=float),
        "bnd": d.is_boundary.to_numpy(dtype=float),
        "dot": (d.runs_batter == 0).to_numpy(dtype=float),
        "four": d.is_four.to_numpy(dtype=float),
        "six": d.is_six.to_numpy(dtype=float),
    })


def _eb_strength(O: np.ndarray, E: np.ndarray, phi: float, lo: float, hi: float) -> float:
    """Method-of-moments prior strength m for multipliers O/E ~ Gamma(m, m)."""
    ok = E > 1e-9
    O, E = O[ok], E[ok]
    if len(O) < 5:
        return hi
    ratio = O / E
    w = E / E.sum()
    mean = float(np.sum(w * ratio))
    var_obs = float(np.sum(w * (ratio - mean) ** 2))
    noise = float(np.sum(w * phi / E))
    tau2 = var_obs - noise
    if tau2 <= 1e-6:
        return hi
    return float(np.clip(1.0 / tau2, lo, hi))


def _shrink_rates(df: pd.DataFrame, keys: list[str], parent: np.ndarray, weight: np.ndarray):
    """Hierarchical shrinkage of context rates; returns (rate per row, table, k per outcome)."""
    tmp = df[keys].copy()
    tmp["_w"] = weight
    for j, o in enumerate(OUTCOMES):
        tmp[f"_o{j}"] = df[o].to_numpy() * weight
        tmp[f"_p{j}"] = parent[:, j] * weight
    g = tmp.groupby(keys, sort=False)
    agg = g[["_w"] + [f"_o{j}" for j in range(4)] + [f"_p{j}" for j in range(4)]].sum()
    n = agg["_w"].to_numpy()
    rates = np.zeros((len(agg), 4))
    ks = []
    for j in range(4):
        O = agg[f"_o{j}"].to_numpy()
        P = agg[f"_p{j}"].to_numpy()
        # Expected counts under the parent give the same Gamma-Poisson form.
        m = _eb_strength(O, P, PHI[j], lo=5.0, hi=5000.0)
        ks.append(m)
        prate = P / np.maximum(n, 1e-9)
        rates[:, j] = prate * (O + m) / (P + m)
    table = pd.DataFrame(rates, index=agg.index, columns=list(OUTCOMES))
    row_rates = table.reindex(pd.MultiIndex.from_frame(df[keys]) if len(keys) > 1 else df[keys[0]]).to_numpy()
    return row_rates, table, ks


def _factor(df: pd.DataFrame, keys: list[str], expected: np.ndarray, weight: np.ndarray,
            lo: float, hi: float):
    """Shrunk observed/expected multiplier per group (prior mean 1)."""
    tmp = df[keys].copy()
    for j in range(4):
        tmp[f"_o{j}"] = df[OUTCOMES[j]].to_numpy() * weight
        tmp[f"_e{j}"] = expected[:, j] * weight
    agg = tmp.groupby(keys, sort=False)[[f"_o{j}" for j in range(4)] + [f"_e{j}" for j in range(4)]].sum()
    fac = np.zeros((len(agg), 4))
    Es = np.zeros((len(agg), 4))
    Os = np.zeros((len(agg), 4))
    ms = []
    for j in range(4):
        O = agg[f"_o{j}"].to_numpy()
        E = agg[f"_e{j}"].to_numpy()
        m = _eb_strength(O, E, PHI[j], lo, hi)
        ms.append(m)
        fac[:, j] = (O + m) / (E + m)
        Es[:, j], Os[:, j] = E, O
    table = pd.DataFrame(fac, index=agg.index, columns=list(OUTCOMES))
    idx = pd.MultiIndex.from_frame(df[keys]) if len(keys) > 1 else pd.Index(df[keys[0]])
    row = table.reindex(idx).to_numpy()
    row = np.where(np.isnan(row), 1.0, row)
    return row, table, pd.DataFrame(Es, index=agg.index, columns=list(OUTCOMES)), \
        pd.DataFrame(Os, index=agg.index, columns=list(OUTCOMES)), ms


class _Layers:
    """Empirical-Bayes layers fitted on one slice of seasons."""

    def fit(self, df: pd.DataFrame, ref_season: int) -> "_Layers":
        wc = 0.5 ** ((ref_season - df.season.to_numpy()) / CONTEXT_HALF_LIFE)
        wp = 0.5 ** ((ref_season - df.season.to_numpy()) / PLAYER_HALF_LIFE)
        league = np.array([np.average(df[o], weights=wc) for o in OUTCOMES])
        self.league = league
        base = np.tile(league, (len(df), 1))
        r1, self.ctx1, _ = _shrink_rates(df, ["phase", "innings"], base, wc)
        r2, self.ctx2, _ = _shrink_rates(df, ["phase", "innings", "bowling_type"], r1, wc)
        r3, self.ctx3, self.ctx_k = _shrink_rates(df, ["phase", "innings", "bowling_type", "venue"], r2, wc)
        ctx = r3

        fb, self.f_b, self.E_b, self.O_b, self.m_b = _factor(df, ["batter_id"], ctx, wp, 20.0, 2000.0)
        rel_bt, self.f_bt_rel, self.E_bt, self.O_bt, self.m_bt = _factor(
            df, ["batter_id", "bowling_type"], ctx * fb, wp, 20.0, 2000.0)
        fbt = fb * rel_bt
        gw, self.g_w, self.E_w, self.O_w, self.m_w = _factor(df, ["bowler_id"], ctx * fbt, wp, 20.0, 2000.0)
        rel_bh, self.g_bh_rel, self.E_bh, self.O_bh, self.m_bh = _factor(
            df, ["bowler_id", "hand"], ctx * fbt * gw, wp, 20.0, 2000.0)
        gbh = gw * rel_bh
        _, self.h, self.E_h, self.O_h, self.m_h = _factor(
            df, ["batter_id", "bowler_id"], ctx * fbt * gbh, wp, 10.0, 5000.0)
        return self

    # --- lookups (vectorised over a frame of balls)
    def _lookup(self, table: pd.DataFrame, keys: pd.DataFrame | pd.Series) -> np.ndarray:
        idx = pd.MultiIndex.from_frame(keys) if isinstance(keys, pd.DataFrame) else pd.Index(keys)
        v = table.reindex(idx).to_numpy()
        return v

    def components(self, df: pd.DataFrame, use_bowler: bool = True) -> dict[str, np.ndarray]:
        c3 = self._lookup(self.ctx3, df[["phase", "innings", "bowling_type", "venue"]])
        c2 = self._lookup(self.ctx2, df[["phase", "innings", "bowling_type"]])
        c1 = self._lookup(self.ctx1, df[["phase", "innings"]])
        ctx = np.where(np.isnan(c3), c2, c3)
        ctx = np.where(np.isnan(ctx), c1, ctx)
        ctx = np.where(np.isnan(ctx), self.league, ctx)
        fb = np.nan_to_num(self._lookup(self.f_b, df["batter_id"]), nan=1.0)
        rel = np.nan_to_num(self._lookup(self.f_bt_rel, df[["batter_id", "bowling_type"]]), nan=1.0)
        out = {"ctx": ctx, "fbt": fb * rel}
        if use_bowler:
            gw = np.nan_to_num(self._lookup(self.g_w, df["bowler_id"]), nan=1.0)
            gr = np.nan_to_num(self._lookup(self.g_bh_rel, df[["bowler_id", "hand"]]), nan=1.0)
            h = np.nan_to_num(self._lookup(self.h, df[["batter_id", "bowler_id"]]), nan=1.0)
            out["gbh"], out["h"] = gw * gr, h
        else:
            ones = np.ones_like(ctx)
            out["gbh"], out["h"] = ones, ones
        return out


def _stack_X(comp: dict[str, np.ndarray], j: int) -> np.ndarray:
    c = np.clip(comp["ctx"][:, j], 1e-4, None)
    first = np.log(c) if j == 0 else np.log(np.clip(c, 1e-4, 1 - 1e-4) / (1 - np.clip(c, 1e-4, 1 - 1e-4)))
    return np.column_stack([
        first,
        np.log(np.clip(comp["fbt"][:, j], 0.05, 20)),
        np.log(np.clip(comp["gbh"][:, j], 0.05, 20)),
        np.log(np.clip(comp["h"][:, j], 0.05, 20)),
    ])


class MatchupPredictor:
    def __init__(self) -> None:
        self.layers: _Layers | None = None
        self.stackers: dict = {}
        self.h2h: dict = {}
        self.vs_type: dict = {}
        self.players: dict = {}
        self.metrics: dict = {}

    # ----------------------------------------------------------------- training
    def _fit_stackers(self, comp: dict, df: pd.DataFrame) -> dict:
        st = {}
        for j, o in enumerate(OUTCOMES):
            X = _stack_X(comp, j)
            y = df[o].to_numpy()
            if j == 0:
                mdl = PoissonRegressor(alpha=1e-6, max_iter=500)
                mdl.fit(X, y)
            else:
                mdl = LogisticRegression(C=10.0, max_iter=1000)
                mdl.fit(X, y.astype(int))
            st[o] = mdl
        return st

    def _predict_with(self, comp: dict, stackers: dict) -> np.ndarray:
        out = np.zeros((comp["ctx"].shape[0], 4))
        for j, o in enumerate(OUTCOMES):
            X = _stack_X(comp, j)
            out[:, j] = stackers[o].predict(X) if j == 0 else stackers[o].predict_proba(X)[:, 1]
        return out

    def train(self, db_path: str | Path = DEFAULT_DB, out_dir: str | Path = DEFAULT_MODEL_DIR) -> dict:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        balls = _ball_frame(db_path)

        # Stage A: layers from 2008-2021, stacker learns trust weights on 2022-2023
        lo_fit = balls[balls.season < STACK_FIT_SEASONS[0]]
        st_fit = balls[balls.season.between(*STACK_FIT_SEASONS)]
        layers_a = _Layers().fit(lo_fit, STACK_FIT_SEASONS[0] - 1)
        self.stackers = self._fit_stackers(layers_a.components(st_fit), st_fit)

        # Stage B: layers from <= 2023, score unseen 2024-2026 balls
        train = balls[balls.season <= TRAIN_LAST_SEASON]
        test = balls[balls.season > TRAIN_LAST_SEASON]
        layers_b = _Layers().fit(train, TRAIN_LAST_SEASON)
        comp = layers_b.components(test)
        pred_stack = self._predict_with(comp, self.stackers)
        pred_eb = comp["ctx"] * comp["fbt"] * comp["gbh"] * comp["h"]
        pred_ctx = comp["ctx"]
        league_naive = np.array([train[o].mean() for o in OUTCOMES])
        pred_naive = np.tile(league_naive, (len(test), 1))
        metrics = {
            "train_seasons": sorted(int(s) for s in train.season.unique()),
            "test_seasons": sorted(int(s) for s in test.season.unique()),
            "stacker_fit_seasons": list(STACK_FIT_SEASONS),
            "test_balls": int(len(test)),
            "train_balls": int(len(train)),
        }
        for name, pred in (("league_baseline", pred_naive), ("context_only", pred_ctx),
                           ("empirical_bayes", pred_eb), ("model", pred_stack)):
            mm = {}
            y = test["runs"].to_numpy()
            mm["runs_rmse"] = round(float(np.sqrt(mean_squared_error(y, pred[:, 0]))), 5)
            mm["runs_mae"] = round(float(mean_absolute_error(y, pred[:, 0])), 5)
            for j, o in ((1, "dismissal"), (2, "boundary"), (3, "dot")):
                p = np.clip(pred[:, j], 1e-4, 1 - 1e-4)
                mm[f"{o}_logloss"] = round(float(log_loss(test[OUTCOMES[j]].to_numpy(), p)), 5)
            metrics[name] = mm
        base, mdl = metrics["league_baseline"], metrics["model"]
        metrics["improvement_vs_league_pct"] = {
            k: round(100 * (base[k] - mdl[k]) / base[k], 3) for k in base
        }
        # player-level check: does the model's strike rate for a batter-vs-type
        # pair track what really happened in 2024-26 better than the league rate?
        t = test.assign(pred_runs=pred_stack[:, 0], ctx_runs=pred_ctx[:, 0])
        g = t.groupby(["batter_id", "bowling_type"]).agg(
            n=("runs", "size"), act=("runs", "mean"), pr=("pred_runs", "mean"), cx=("ctx_runs", "mean"))
        g = g[g.n >= 60]
        metrics["pair_level_sr_mae"] = {
            "pairs_with_60_plus_balls": int(len(g)),
            "model": round(float(100 * np.mean(np.abs(g.act - g.pr))), 2),
            "context_only": round(float(100 * np.mean(np.abs(g.act - g.cx))), 2),
        }

        # Stage C: final layers on every season with the out-of-sample stacker
        self.layers = _Layers().fit(balls, int(balls.season.max()))
        metrics["prior_strength"] = {
            "batter_overall_m": [round(x, 1) for x in self.layers.m_b],
            "batter_vs_type_m": [round(x, 1) for x in self.layers.m_bt],
            "bowler_overall_m": [round(x, 1) for x in self.layers.m_w],
            "bowler_vs_hand_m": [round(x, 1) for x in self.layers.m_bh],
            "head_to_head_m": [round(x, 1) for x in self.layers.m_h],
            "order": list(OUTCOMES),
        }
        metrics["stacker_coefficients"] = {
            o: [round(float(c), 3) for c in np.ravel(self.stackers[o].coef_)] for o in OUTCOMES
        }
        self._build_raw(balls)
        self.players = player_lookup(db_path)
        self.metrics = metrics
        self.save(out)
        return metrics

    def _build_raw(self, balls: pd.DataFrame) -> None:
        agg = {"balls": ("runs", "size"), "runs": ("runs", "sum"), "dismissals": ("dis", "sum"),
               "fours": ("four", "sum"), "sixes": ("six", "sum"), "dots": ("dot", "sum")}
        h = balls.groupby(["batter_id", "bowler_id"]).agg(**agg)
        self.h2h = {k: tuple(int(x) for x in v) for k, v in zip(h.index, h.to_numpy())}
        t = balls.groupby(["batter_id", "bowling_type"]).agg(**agg)
        self.vs_type = {k: tuple(int(x) for x in v) for k, v in zip(t.index, t.to_numpy())}

    # -------------------------------------------------------------- persistence
    def save(self, out_dir: str | Path) -> None:
        out = Path(out_dir)
        joblib.dump({"layers": self.layers, "stackers": self.stackers, "h2h": self.h2h,
                     "vs_type": self.vs_type, "players": self.players}, out / "matchup_model.joblib",
                    compress=3)
        (out / "matchup_metrics.json").write_text(json.dumps(self.metrics, indent=2))

    @classmethod
    def load(cls, model_dir: str | Path = DEFAULT_MODEL_DIR) -> "MatchupPredictor":
        d = Path(model_dir)
        blob = joblib.load(d / "matchup_model.joblib")
        m = cls()
        m.layers, m.stackers = blob["layers"], blob["stackers"]
        m.h2h, m.vs_type, m.players = blob["h2h"], blob["vs_type"], blob["players"]
        mp = d / "matchup_metrics.json"
        m.metrics = json.loads(mp.read_text()) if mp.exists() else {}
        return m

    # -------------------------------------------------------------- inference
    def _rates(self, batter_id: str, bowler_id: str | None, bowling_type: str, hand: str,
               venue: str | None, phase: str, innings: int) -> tuple[np.ndarray, dict, np.ndarray]:
        row = pd.DataFrame([{
            "phase": phase, "innings": innings, "bowling_type": bowling_type,
            "venue": venue or "__none__", "batter_id": batter_id,
            "bowler_id": bowler_id or "__none__", "hand": hand,
        }])
        comp = self.layers.components(row, use_bowler=bowler_id is not None)
        pred = self._predict_with(comp, self.stackers)[0]
        return pred, {k: v[0] for k, v in comp.items()}, comp["ctx"][0]

    def _strength(self, table_E: pd.DataFrame, table_O: pd.DataFrame, key, m: list[float]):
        try:
            E = table_E.loc[key].to_numpy(dtype=float)
            O = table_O.loc[key].to_numpy(dtype=float)
        except KeyError:
            E = np.zeros(4)
            O = np.zeros(4)
        return E, O, np.asarray(m)

    def predict_matchup(self, batter_id: str, bowler_id: str | None = None, bowling_type: str | None = None,
                        venue_canonical: str | None = None, phase: str = "Middle", innings: int = 1) -> dict:
        if batter_id not in self.players:
            raise KeyError(f"unknown batter_id {batter_id}")
        if phase not in PHASES:
            raise ValueError(f"phase must be one of {PHASES}")
        if innings not in (1, 2):
            raise ValueError("innings must be 1 or 2")
        if bowler_id is None and bowling_type is None:
            raise ValueError("pass bowler_id or bowling_type")
        bat = self.players[batter_id]
        hand = bat["batting_hand"] if bat["batting_hand"] in ("Right-hand", "Left-hand") else "Right-hand"
        if bowler_id is not None:
            if bowler_id not in self.players:
                raise KeyError(f"unknown bowler_id {bowler_id}")
            bw = self.players[bowler_id]
            btype = bw["bowling_type"] if bw["bowling_type"] != "Unknown" else (bowling_type or "Right-arm Pace")
            opponent = {"type": "bowler", "id": bowler_id, "label": bw["full_name"], "bowling_type": btype,
                        "bowling_category": bw["bowling_category"]}
            raw = self.h2h.get((batter_id, bowler_id))
        else:
            btype = bowling_type
            opponent = {"type": "bowling_type", "id": btype, "label": btype, "bowling_type": btype,
                        "bowling_category": "Spin" if "spin" in btype.lower() or "Orthodox" in btype else "Pace"}
            raw = self.vs_type.get((batter_id, btype))

        pred, comp, ctx = self._rates(batter_id, bowler_id, btype, hand, venue_canonical, phase, innings)
        rpb, pdis, pbnd, pdot = (float(x) for x in pred)
        pdis = float(np.clip(pdis, 1e-3, 0.5))
        pbnd = float(np.clip(pbnd, 1e-3, 0.6))
        pdot = float(np.clip(pdot, 1e-3, 1 - pbnd))

        L = self.layers
        if bowler_id is not None:
            E, O, m = self._strength(L.E_h, L.O_h, (batter_id, bowler_id), L.m_h)
            E_p, O_p, m_p = self._strength(L.E_bt, L.O_bt, (batter_id, btype), L.m_bt)
            E_q, O_q, m_q = self._strength(L.E_bh, L.O_bh, (bowler_id, hand), L.m_bh)
            rel_var = PHI[0] * (1 / (O[0] + m[0]) + 1 / (O_p[0] + m_p[0]) + 1 / (O_q[0] + m_q[0]))
            hi_n, med_n = 60, 24
        else:
            E, O, m = self._strength(L.E_bt, L.O_bt, (batter_id, btype), L.m_bt)
            E_p, O_p, m_p = self._strength(L.E_b, L.O_b, batter_id, L.m_b)
            rel_var = PHI[0] * (1 / (O[0] + m[0]) + 1 / (O_p[0] + m_p[0]))
            hi_n, med_n = 300, 100
        shrink_w = float(np.mean(E / (E + m)))
        sd = rpb * np.sqrt(rel_var)
        ci = [round(100 * max(rpb - 1.96 * sd, 0), 1), round(100 * (rpb + 1.96 * sd), 1)]

        balls = raw[0] if raw else 0
        reliability = "Prior Only" if balls == 0 else "High" if balls >= hi_n else "Medium" if balls >= med_n else "Low"
        value = rpb - WICKET_RUN_VALUE * pdis
        ctx_value = ctx[0] - WICKET_RUN_VALUE * ctx[1]
        score = float(np.clip((value - ctx_value) / max(ctx[0], 1e-6), -1, 1))
        label = ("Strong Batter Edge" if score > 0.15 else "Slight Batter Edge" if score > 0.05 else
                 "Strong Bowler Edge" if score < -0.15 else "Slight Bowler Edge" if score < -0.05 else
                 "Even Contest")

        if raw:
            b, r, dis, f4, s6, dots = raw
            historical = {
                "balls": b, "runs": r, "dismissals": dis,
                "strike_rate": rnd(100 * r / b, 1) if b else None,
                "average": rnd(r / dis, 1) if dis else None,
                "dot_pct": rnd(100 * dots / b, 1) if b else None,
                "boundary_pct": rnd(100 * (f4 + s6) / b, 1) if b else None,
                "fours": f4, "sixes": s6,
            }
        else:
            historical = {"balls": 0, "runs": 0, "dismissals": 0, "strike_rate": None, "average": None,
                          "dot_pct": None, "boundary_pct": None, "fours": 0, "sixes": 0}

        lg = self.layers.ctx1.loc[(phase, innings)].to_numpy() if (phase, innings) in self.layers.ctx1.index \
            else self.layers.league
        return {
            "batter": {"player_id": batter_id, "full_name": bat["full_name"], "batting_hand": bat["batting_hand"]},
            "opponent": opponent,
            "context": {"venue_canonical": venue_canonical, "phase": phase, "innings": innings},
            "historical": historical,
            "predicted": {
                "expected_runs_per_ball": round(rpb, 3),
                "expected_strike_rate": round(100 * rpb, 1),
                "expected_strike_rate_ci": ci,
                "dismissal_prob_per_ball": round(pdis, 4),
                "expected_balls_per_dismissal": round(1 / pdis, 1),
                "boundary_prob": round(pbnd, 4),
                "dot_prob": round(pdot, 4),
                "advantage_label": label,
                "advantage_score": round(score, 3),
                "sample_reliability": reliability,
                "shrinkage_weight": round(shrink_w, 3),
            },
            "context_baseline": {
                "strike_rate": round(100 * ctx[0], 1), "dismissal_prob": round(float(ctx[1]), 4),
                "boundary_pct": round(100 * ctx[2], 1), "dot_pct": round(100 * ctx[3], 1),
            },
            "league_baseline": {
                "strike_rate": round(100 * lg[0], 1), "dismissal_prob": round(float(lg[1]), 4),
                "boundary_pct": round(100 * lg[2], 1), "dot_pct": round(100 * lg[3], 1),
            },
        }

    def ball_rates(self, batter_id: str, bowler_id: str, venue: str | None, phase: str, innings: int) -> dict:
        """Per-ball runs / dismissal rates for simulation (War Room)."""
        bat = self.players.get(batter_id, {})
        bw = self.players.get(bowler_id, {})
        hand = bat.get("batting_hand") if bat.get("batting_hand") in ("Right-hand", "Left-hand") else "Right-hand"
        btype = bw.get("bowling_type") if bw.get("bowling_type") not in (None, "Unknown") else "Right-arm Pace"
        known_bat = batter_id in self.players
        pred, _, _ = self._rates(batter_id if known_bat else "__none__", bowler_id, btype, hand, venue, phase, innings)
        return {"runs": float(pred[0]), "dis": float(np.clip(pred[1], 1e-3, 0.5)),
                "bnd": float(pred[2]), "dot": float(pred[3])}
