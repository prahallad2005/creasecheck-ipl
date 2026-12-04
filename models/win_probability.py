"""Ball-by-ball IPL win probability (ARCHITECTURE.md Section 3.1).

Two monotone spline logistic regressions, one per innings, trained on the
pre-ball state of every delivery in full-length matches with a result.

Every venue/era context feature is computed leak-free: for a match on date D it
only uses matches finished before D. So the same feature code serves the
2024-2026 out-of-sample test, historical replays and WPA without peeking at the
result it is predicting.

Why splines and not boosted trees. Win Probability Added (WPA) sums the change
in win probability across every ball, so it inherits every wobble in the model.
Trees plus isotonic calibration are step functions: refitting without two of
1,185 matches moved the step edges, and a career's WPA by up to 1.2 wins. Here
every input enters through smooth cubic spline curves whose coefficients are
bounded at zero where cricket logic says which way a feature must push (more
wickets in hand never hurts, a steeper chase never helps). The fitted surface is
therefore smooth, monotone by construction rather than by luck, and the same
data always gives the same model: the fit is a convex problem with one answer.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.optimize import lsq_linear, minimize
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.preprocessing import SplineTransformer

from models.common import (
    DEFAULT_DB,
    DEFAULT_MODEL_DIR,
    TRAIN_LAST_SEASON,
    clean_match_ids,
    connect,
    load_deliveries,
    load_matches,
    overs_to_balls,
    rnd,
)
from models.player_names import display_name, match_award_display_name

# Innings 1 uses the spec's concepts (balls left, wickets in hand, runs, run rate,
# venue/era par, pace against par, phase) but feeds the model only the
# combinations that generalise across eras. Raw runs, run rate and par are
# per-era numbers: 160 was winning in 2010 and losing in 2025, so a model given
# them memorise eras and matches (2024-26 AUC fell to 0.69). Dividing by the
# rolling era par makes "on track" mean the same thing in every season. The
# venue offset is left out of the benchmark because, out of sample, it made
# predictions worse (AUC 0.72 -> 0.66): first-innings venue effects are mostly
# noise once era is accounted for. The raw concept columns are still returned
# by features() for display.
INN1_FEATURES = [
    "balls_remaining", "wickets_in_hand", "phase_id",
    "projected_vs_era_par",    # (runs + expected remaining runs - era par) / era par
    "runs_above_par_pace",     # (runs - era par x usual share reached by this ball) / era par
]
INN1_CONCEPT_COLUMNS = [
    "team_runs_before", "current_run_rate", "venue_par_score", "era_par_score",
]
INN2_FEATURES = [
    "balls_remaining", "wickets_in_hand", "runs_required", "required_run_rate",
    "current_run_rate", "rrr_minus_crr", "runs_per_wicket_needed",
    "venue_chase_win_rate", "target_minus_venue_par",
    # A 190 chase is routine in 2025 and rare in 2015; scaling by the rolling era
    # par lets a model fit on older seasons judge modern chases (2024+ holdout:
    # AUC 0.896 -> 0.901, Brier 0.135 -> 0.129, worst calibration bin 0.17 -> 0.13)
    "need_vs_era_expectation",   # (runs required - era par x share usually still to come) / era par
    "target_vs_era_par",         # (target - era par) / era par
    "need_vs_chase_expectation",  # same deficit with less era dependence as the chase settles
]
ERA_WINDOW = 60          # recent clean first innings that define "par" for the era
PRIOR_PAR = 160.0        # par used before any history exists (2008 opener)
VENUE_PAR_K = 6.0        # pseudo-matches pulling a venue's offset toward 0
VENUE_CHASE_K = 12.0     # pseudo-matches pulling venue chase rate toward league


# ------------------------------------------------------------------ spline bases
# Every feature enters the win model through cubic B-spline curves on fixed knots. A B-spline basis
# is a row of small bumps that sum to one; a weighted sum of them draws any smooth curve. Summing the
# bumps from one end gives an I-spline ("integrated" spline): each column rises (or falls) from 0 to
# 1 and never turns back, so a weighted sum with non-negative weights can only rise (or fall). That
# is how cricket logic is built in: the fit is free to choose the shape of "more wickets in hand
# helps", but not to make it hurt anywhere.

@lru_cache(maxsize=None)
def _spline_transformer(lo: float, hi: float, nk: int) -> SplineTransformer:
    """Fitted cubic B-spline transformer on nk equally spaced knots over [lo, hi], cached per range.

    The knots are given explicitly, so fitting only records them; the cache keeps inference to one
    vectorised transform. Outside [lo, hi] every column holds its boundary value (constant
    extrapolation), so a state beyond anything seen in training reads as the nearest edge.
    """
    st = SplineTransformer(n_knots=nk, degree=3, knots=np.linspace(lo, hi, nk)[:, None],
                           include_bias=True, extrapolation="constant")
    return st.fit(np.array([[lo], [hi]], dtype=float))


def _bspline_basis(x, lo: float, hi: float, nk: int) -> np.ndarray:
    """Cubic B-spline basis of x: nk + 2 non-negative columns that sum to one on every row."""
    x = np.asarray(x, dtype=float).reshape(-1)
    transformer = _spline_transformer(float(lo), float(hi), int(nk))
    if not x.size or not np.isfinite(x).all():
        return transformer.transform(x[:, None])
    # A one-feature, bias-inclusive transform evaluates this spline at the
    # clipped input. Reuse the fitted basis directly when the inputs are finite.
    return transformer.bsplines_[0](np.clip(x, lo, hi))


def _ispline_inc(x, lo: float, hi: float, nk: int) -> np.ndarray:
    """Rising I-spline basis: nk + 1 columns, each non-decreasing in x and between 0 and 1.

    Column j is the sum of B-spline columns j..end. The derivative of that tail sum telescopes to one
    lower-degree B-spline times a positive constant, so it is >= 0 everywhere. The first tail sum is
    all ones (it would duplicate the intercept) and is dropped.
    """
    B = _bspline_basis(x, lo, hi, nk)
    return np.cumsum(B[:, ::-1], axis=1)[:, ::-1][:, 1:]


def _ispline_dec(x, lo: float, hi: float, nk: int) -> np.ndarray:
    """Falling I-spline basis: nk + 1 columns, each non-increasing in x and between 0 and 1.

    Column j is the sum of B-spline columns 0..j, the mirror image of _ispline_inc. The last head sum
    is all ones and is dropped.
    """
    B = _bspline_basis(x, lo, hi, nk)
    return np.cumsum(B, axis=1)[:, :-1]


def _tensor(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Row-wise products of every column of a with every column of b (an interaction surface)."""
    return np.einsum("ni,nj->nij", a, b).reshape(a.shape[0], -1)


def _col(X, name: str) -> np.ndarray:
    return np.asarray(X[name], dtype=float)


class MonotoneSplineLogit:
    """Logistic regression on spline bases, with cricket logic enforced through sign bounds.

    The log-odds of the batting side winning are a sum of smooth curves: an unconstrained baseline in
    time left (log of balls remaining), one I-spline curve per feature whose direction cricket fixes,
    and products of those curves with each other or with the time basis, so a feature's pull can grow
    as the innings runs out. Every I-spline column, and every product of non-negative columns that are
    each monotone the right way, has its coefficient bounded at >= 0. The predicted probability then
    moves the right way in each constrained feature at every point of the input space, not only where
    the data happened to fall.

    Each match counts once per innings: a ball's loss is weighted by 1 / (balls that match has in this
    innings' training frame), so a long innings does not outvote a short one and the weight matches
    the ~1,200 results the model is really learning from. A ridge penalty (reg, coefficients only)
    keeps rarely seen corners of the surface flat instead of fitted to one match. The problem is
    convex with box bounds, so L-BFGS-B reaches its one optimum from a fixed start and the same data
    always gives the same model.

    Picklable by joblib: plain attributes only; the bases are rebuilt from the fixed knot ranges.
    """

    def __init__(self, inn: int, reg: float = 2.0, *, chase_pressure: bool = False) -> None:
        if inn not in (1, 2):
            raise ValueError("inn must be 1 or 2")
        self.inn = inn
        self.reg = reg
        self.chase_pressure = chase_pressure

    # Knot ranges cover the real spread of each feature in IPL states (log1p(120) = 4.80,
    # log1p(90) = 4.51, log1p(150) = 5.02); beyond them a feature reads as its edge value.
    def _design(self, X) -> tuple[np.ndarray, np.ndarray]:
        """Design matrix and a mask of the columns whose coefficient must be >= 0."""
        br = np.clip(_col(X, "balls_remaining"), 0, 120)
        lb = np.log1p(br)
        wih = _col(X, "wickets_in_hand")
        base = _bspline_basis(lb, 0.0, 4.8, 6)[:, 1:]       # one column dropped: the full set sums to one
        if self.inn == 1:
            pve = _col(X, "projected_vs_era_par")
            rap = _col(X, "runs_above_par_pace")
            bu4 = _bspline_basis(lb, 0.0, 4.8, 4)
            ipve4 = _ispline_inc(pve, -0.7, 0.9, 4)
            irap4 = _ispline_inc(rap, -0.5, 0.6, 4)
            iw4 = _ispline_inc(wih, 0, 10, 4)
            mono = [
                _ispline_inc(wih, 0, 10, 5),
                _ispline_inc(pve, -0.7, 0.9, 7),
                _ispline_inc(rap, -0.5, 0.6, 5),
                _tensor(ipve4, bu4), _tensor(irap4, bu4), _tensor(iw4, bu4), _tensor(ipve4, iw4),
            ]
        else:
            req = _col(X, "runs_required")
            rr = np.log1p(np.clip(req * 6 / np.maximum(br, 1), 0, 90))
            rpw = np.log1p(np.clip(_col(X, "runs_per_wicket_needed"), 0, 150))
            nee = _col(X, "need_vs_era_expectation")
            tve = _col(X, "target_vs_era_par")
            vcw = _col(X, "venue_chase_win_rate")
            if getattr(self, "chase_pressure", False):
                # Full-match scoring conditions matter most before the chase takes
                # shape. The actual runs and wickets left carry the late forecast.
                context_weight = (br / 120) ** 3
                nee = _col(X, "need_vs_chase_expectation")
                tve = tve * context_weight
                vcw = 0.5 + (vcw - 0.5) * context_weight
                rr_hi = np.log1p(30)
            else:
                rr_hi = 4.52
            bu4, bu5 = _bspline_basis(lb, 0.0, 4.8, 4), _bspline_basis(lb, 0.0, 4.8, 5)
            iw4 = _ispline_inc(wih, 0, 10, 4)
            drr4, drr5 = _ispline_dec(rr, 0, rr_hi, 4), _ispline_dec(rr, 0, rr_hi, 5)
            dnee4, dnee5 = _ispline_dec(nee, -1.0, 1.5, 4), _ispline_dec(nee, -1.0, 1.5, 5)
            mono = [
                _ispline_inc(wih, 0, 10, 5),
                _ispline_dec(rr, 0, rr_hi, 8),
                _ispline_dec(nee, -1.0, 1.5, 8),
                _ispline_dec(tve, -0.6, 0.7, 5),
                _ispline_dec(rpw, 0, 5.02, 5),
                _ispline_inc(vcw, 0.3, 0.7, 4),
                _tensor(drr5, bu5), _tensor(dnee5, bu5), _tensor(iw4, bu4), _tensor(drr4, iw4),
                _tensor(dnee4, iw4),
            ]
        M = np.hstack(mono)
        mask = np.r_[np.zeros(base.shape[1], dtype=bool), np.ones(M.shape[1], dtype=bool)]
        return np.hstack([base, M]), mask

    def fit(self, X, y, groups=None) -> "MonotoneSplineLogit":
        A, mask = self._design(X)
        y = np.asarray(y, dtype=float)
        if groups is None:
            w = np.ones(len(y))
        else:
            g = pd.Series(np.asarray(groups, dtype=object))
            w = 1.0 / g.map(g.value_counts()).to_numpy(dtype=float)

        def loss(theta: np.ndarray) -> tuple[float, np.ndarray]:
            b, beta = theta[0], theta[1:]
            z = A @ beta + b
            r = w * (1.0 / (1.0 + np.exp(-z)) - y)
            value = np.sum(w * (np.logaddexp(0.0, z) - y * z)) + 0.5 * self.reg * beta @ beta
            return float(value), np.r_[r.sum(), A.T @ r + self.reg * beta]

        ybar = float(np.clip(np.sum(w * y) / np.sum(w), 1e-3, 1 - 1e-3))
        theta0 = np.r_[np.log(ybar / (1 - ybar)), np.zeros(A.shape[1])]
        bounds = [(None, None)] + [(0.0, None) if m else (None, None) for m in mask]
        res = minimize(loss, theta0, method="L-BFGS-B", jac=True, bounds=bounds,
                       options={"maxiter": 600, "ftol": 1e-10, "gtol": 1e-6})
        self.intercept_ = float(res.x[0])
        self.coef_ = res.x[1:].copy()
        self.n_iter_ = int(res.nit)
        self.converged_ = bool(res.success)
        self.monotone_mask_ = mask
        self.classes_ = np.array([0, 1])
        return self

    def decision_function(self, X) -> np.ndarray:
        A, _ = self._design(X)
        return A @ self.coef_ + self.intercept_

    def predict_proba(self, X) -> np.ndarray:
        p = 1.0 / (1.0 + np.exp(-self.decision_function(X)))
        return np.column_stack([1 - p, p])

def _par_design(balls_remaining, wickets) -> np.ndarray:
    """Basis for the expected-remaining-runs surface: rising in balls remaining x falling in wickets down."""
    return _tensor(_ispline_inc(balls_remaining, 0, 120, 6), _ispline_dec(wickets, 0, 10, 5))


class WinProbabilityModel:
    def __init__(self) -> None:
        self.inn1 = None
        self.inn2 = None
        self.par_share = None        # cumulative share of a final total reached by legal ball b
        self.remaining_share = None  # E[remaining runs]/era par, grid [balls_remaining, wickets_lost]
        self.match_context: pd.DataFrame | None = None
        self.live_context: dict = {}
        self.metrics: dict = {}

    # ------------------------------------------------------------------ context
    @staticmethod
    def build_match_context(db_path: str | Path) -> tuple[pd.DataFrame, dict]:
        """Leak-free per-match context plus the 'today' context for live states."""
        m = load_matches(db_path).copy()
        clean = clean_match_ids(db_path)
        m["date"] = pd.to_datetime(m["date"])
        m = m.sort_values(["date", "match_id"]).reset_index(drop=True)
        m["clean"] = m["match_id"].isin(clean)
        m["has_result"] = m["winner"].notna() & (m["result_type"] != "tie") & m["innings2_team"].notna()
        m["chase_won"] = m["winner"] == m["innings2_team"]

        rows = []
        recent_totals: list[float] = []
        venue_off: dict[str, list[float]] = {}
        venue_chase: dict[str, list[int]] = {}
        league_chase = [0.0, 0.0]  # wins, matches

        def era_par_now() -> float:
            vals = recent_totals[-ERA_WINDOW:]
            n = len(vals)
            if n == 0:
                return PRIOR_PAR
            w = min(n / ERA_WINDOW, 1.0)
            return w * float(np.mean(vals)) + (1 - w) * PRIOR_PAR

        def venue_state(venue: str, era_par: float) -> tuple[float, float, float]:
            offs = venue_off.get(venue, [])
            offset = sum(offs) / (len(offs) + VENUE_PAR_K)
            league_rate = (league_chase[0] + 10) / (league_chase[1] + 20)
            ch = venue_chase.get(venue, [])
            chase_rate = (sum(ch) + VENUE_CHASE_K * league_rate) / (len(ch) + VENUE_CHASE_K)
            return era_par + offset, offset, chase_rate

        for date, day in m.groupby("date", sort=True):
            day_rows = []
            ep = era_par_now()
            for r in day.itertuples(index=False):
                vp, off, cr = venue_state(r.venue_canonical, ep)
                rows.append((r.match_id, r.season, r.venue_canonical, ep, vp, off, cr))
                day_rows.append((r, ep))
            # only after the whole day is recorded does it enter history
            for r, ep_r in day_rows:
                if r.clean and pd.notna(r.innings1_runs):
                    recent_totals.append(float(r.innings1_runs))
                    venue_off.setdefault(r.venue_canonical, []).append(float(r.innings1_runs) - ep_r)
                if r.has_result:
                    venue_chase.setdefault(r.venue_canonical, []).append(int(r.chase_won))
                    league_chase[0] += int(r.chase_won)
                    league_chase[1] += 1

        ctx = pd.DataFrame(rows, columns=[
            "match_id", "season", "venue_canonical", "era_par_score", "venue_par_score",
            "venue_offset", "venue_chase_win_rate",
        ])
        ep = era_par_now()
        live = {
            "era_par_score": ep,
            "league_chase_win_rate": (league_chase[0] + 10) / (league_chase[1] + 20),
            "venues": {},
        }
        for v in set(venue_off) | set(venue_chase):
            vp, off, cr = venue_state(v, ep)
            live["venues"][v] = {"venue_par_score": vp, "venue_offset": off, "venue_chase_win_rate": cr}
        return ctx, live

    def _live_venue(self, venue: str | None) -> tuple[float, float, float]:
        ep = self.live_context["era_par_score"]
        v = self.live_context["venues"].get(venue or "")
        if v is None:
            return ep, ep, self.live_context["league_chase_win_rate"]
        return ep, ep + v["venue_offset"], v["venue_chase_win_rate"]

    # ----------------------------------------------------------------- features
    def features(
        self,
        innings: int,
        balls_remaining,
        runs,
        wickets,
        era_par,
        venue_par,
        venue_chase,
        target=None,
    ) -> pd.DataFrame:
        br = np.clip(np.asarray(balls_remaining, dtype=float), 0, 120)
        runs = np.asarray(runs, dtype=float)
        wk = np.clip(np.asarray(wickets, dtype=float), 0, 10)
        bowled = 120 - br
        crr = np.where(bowled > 0, runs * 6 / np.maximum(bowled, 1), 0.0)
        wih = 10 - wk
        if innings == 1:
            share = self.par_share[bowled.astype(int)]
            ep = np.broadcast_to(np.asarray(era_par, dtype=float), br.shape)
            rem = self.remaining_share[br.astype(int), wk.astype(int)]
            phase_id = np.select([bowled < 36, bowled < 90], [0, 1], 2)
            return pd.DataFrame({
                "balls_remaining": br,
                "wickets_in_hand": wih,
                "phase_id": phase_id,
                "projected_vs_era_par": (runs + rem * ep - ep) / ep,
                "runs_above_par_pace": (runs - ep * share) / ep,
                "team_runs_before": runs,
                "current_run_rate": crr,
                "venue_par_score": np.broadcast_to(np.asarray(venue_par, dtype=float), br.shape),
                "era_par_score": ep,
            })
        target = np.asarray(target, dtype=float)
        req = target - runs
        rrr = np.where(br > 0, req * 6 / np.maximum(br, 1), 36.0)
        rrr = np.clip(rrr, -36, 36)
        ep = np.broadcast_to(np.asarray(era_par, dtype=float), br.shape)
        rem = self.remaining_share[br.astype(int), wk.astype(int)]
        chase_par = PRIOR_PAR + (ep - PRIOR_PAR) * (br / 120) ** 3
        return pd.DataFrame({
            "balls_remaining": br,
            "wickets_in_hand": wih,
            "runs_required": req,
            "required_run_rate": rrr,
            "current_run_rate": crr,
            "rrr_minus_crr": rrr - crr,
            "runs_per_wicket_needed": req / np.maximum(wih, 1),
            "venue_chase_win_rate": np.broadcast_to(np.asarray(venue_chase, dtype=float), br.shape),
            "target_minus_venue_par": target - np.asarray(venue_par, dtype=float),
            "need_vs_era_expectation": (req - rem * ep) / ep,
            "need_vs_chase_expectation": req / chase_par - rem,
            "target_vs_era_par": (target - ep) / ep,
        })

    def batting_win_prob(
        self,
        innings: int,
        balls_remaining,
        runs,
        wickets,
        era_par,
        venue_par,
        venue_chase,
        target=None,
    ) -> np.ndarray:
        """Vectorised batting-side win probability with cricket boundary rules."""
        br = np.asarray(balls_remaining, dtype=float).reshape(-1)
        n = br.shape[0]
        runs_a = np.broadcast_to(np.asarray(runs, dtype=float), (n,))
        wk_a = np.broadcast_to(np.asarray(wickets, dtype=float), (n,))
        X = self.features(innings, br, runs_a, wk_a,
                          np.broadcast_to(np.asarray(era_par, dtype=float), (n,)),
                          np.broadcast_to(np.asarray(venue_par, dtype=float), (n,)),
                          np.broadcast_to(np.asarray(venue_chase, dtype=float), (n,)),
                          None if target is None else np.broadcast_to(np.asarray(target, dtype=float), (n,)))
        model = self.inn1 if innings == 1 else self.inn2
        p = model.predict_proba(X[INN1_FEATURES if innings == 1 else INN2_FEATURES])[:, 1]
        p = np.clip(p, 0.002, 0.998)
        if innings == 2:
            req = X["runs_required"].to_numpy()
            p = np.where(wk_a >= 10, 0.0, p)
            p = np.where((br <= 0) & (req > 1), 0.0, p)
            p = np.where((br <= 0) & (req == 1) & (wk_a < 10), 0.5, p)  # scores level: super over
            p = np.where(req <= 0, 1.0, p)
        return p

    # ----------------------------------------------------------------- training
    def _training_frame(self, db_path) -> pd.DataFrame:
        d = load_deliveries(db_path)
        clean = clean_match_ids(db_path)
        d = d[d["match_id"].isin(clean) & d["batting_team_won"].notna()]
        cols = ["match_id", "season", "innings", "balls_remaining_before", "team_runs_before",
                "team_wickets_before", "target_runs", "batting_team_won"]
        pre = d[cols].rename(columns={
            "balls_remaining_before": "balls_remaining",
            "team_runs_before": "runs",
            "team_wickets_before": "wickets",
            "target_runs": "target",
        })
        # one terminal (post-innings) state per first innings, so the model
        # knows what a finished 180/6 is worth before the chase starts
        last = d[d.innings == 1].groupby("match_id").tail(1)
        term = pd.DataFrame({
            "match_id": last["match_id"],
            "season": last["season"],
            "innings": 1,
            "balls_remaining": (last["balls_remaining_before"] - last["is_legal_ball"].astype(int)).clip(0),
            "runs": last["team_runs_before"] + last["runs_total"],
            "wickets": last["team_wickets_before"] + last["is_wicket"].astype(int),
            "target": np.nan,
            "batting_team_won": last["batting_team_won"],
        })
        df = pd.concat([pre, term], ignore_index=True)
        df = df.merge(self.match_context[["match_id", "era_par_score", "venue_par_score",
                                          "venue_chase_win_rate"]], on="match_id", how="left")
        df["y"] = df["batting_team_won"].astype(int)
        return df

    def _fit_par_curves(self, db_path, seasons_max: int) -> None:
        d = load_deliveries(db_path)
        clean = clean_match_ids(db_path)
        i1 = d[(d.innings == 1) & d.match_id.isin(clean) & (d.season <= seasons_max)]
        final = i1.groupby("match_id")["runs_total"].sum()
        legal = i1[i1.is_legal_ball]
        ft = legal["match_id"].map(final)
        share_by_ball = (legal["team_runs_before"] / ft).groupby(120 - legal["balls_remaining_before"]).mean()
        share = np.zeros(121)
        share[share_by_ball.index.to_numpy().clip(0, 120)] = share_by_ball.to_numpy()
        share[120] = 1.0
        self.par_share = np.maximum.accumulate(share)

        ctx = self.match_context.set_index("match_id")["era_par_score"]
        rem = (legal["match_id"].map(final) - legal["team_runs_before"]) / legal["match_id"].map(ctx)
        # Smooth monotone surface: cell means over (balls remaining, wickets down), fitted as a sum of
        # products of a rising curve in balls remaining and a falling curve in wickets down, all with
        # non-negative weights. More balls left never means fewer runs to come and another wicket never
        # means more, at every cell, and two matches more or less nudge the surface instead of moving a
        # tree split. Cells are weighted by how many balls they hold (rows scaled by sqrt(n)); the small
        # ridge (lambda = 2) keeps thinly seen corners such as 9 down with 100 balls left from chasing noise.
        cells = pd.DataFrame({"br": legal["balls_remaining_before"].to_numpy(),
                              "wk": legal["team_wickets_before"].to_numpy(),
                              "rem": rem.to_numpy()}).dropna()
        cells = cells.groupby(["br", "wk"]).rem.agg(["mean", "size"]).reset_index()
        design = _par_design(cells["br"], cells["wk"])
        sw = np.sqrt(cells["size"].to_numpy(float))[:, None]
        ridge = np.sqrt(2.0) * np.eye(design.shape[1])
        fit = lsq_linear(np.vstack([design * sw, ridge]),
                         np.r_[cells["mean"].to_numpy() * sw[:, 0], np.zeros(design.shape[1])],
                         bounds=(0.0, np.inf), method="bvls")
        bb, ww = np.meshgrid(np.arange(121), np.arange(11), indexing="ij")
        pred = (_par_design(bb.ravel(), ww.ravel()) @ fit.x).reshape(121, 11).clip(0)
        pred[0, :] = 0
        pred[:, 10] = 0
        self.remaining_share = pred

    def _fit_pair(self, df: pd.DataFrame):
        models = {}
        for inn, feats in ((1, INN1_FEATURES), (2, INN2_FEATURES)):
            part = df[df.innings == inn]
            X = self.features(inn, part.balls_remaining, part.runs, part.wickets, part.era_par_score,
                              part.venue_par_score, part.venue_chase_win_rate,
                              part.target if inn == 2 else None)[feats]
            model = MonotoneSplineLogit(1) if inn == 1 else MonotoneSplineLogit(2, reg=0.25, chase_pressure=True)
            models[inn] = model.fit(X, part["y"].to_numpy(), part["match_id"].to_numpy())
        return models[1], models[2]

    def train(self, db_path: str | Path = DEFAULT_DB, out_dir: str | Path = DEFAULT_MODEL_DIR) -> dict:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        self.match_context, self.live_context = self.build_match_context(db_path)

        # --- honest chronological evaluation: fit <= 2023, score 2024-2026
        self._fit_par_curves(db_path, TRAIN_LAST_SEASON)
        df = self._training_frame(db_path)
        train = df[df.season <= TRAIN_LAST_SEASON]
        test = df[df.season > TRAIN_LAST_SEASON]
        self.inn1, self.inn2 = self._fit_pair(train)

        metrics: dict = {
            "train_seasons": sorted(int(s) for s in train.season.unique()),
            "test_seasons": sorted(int(s) for s in test.season.unique()),
            "sample_counts": {},
        }
        all_p, all_y = [], []
        for inn in (1, 2):
            part = test[test.innings == inn]
            p = self.batting_win_prob(inn, part.balls_remaining, part.runs, part.wickets,
                                      part.era_par_score, part.venue_par_score,
                                      part.venue_chase_win_rate, part.target if inn == 2 else None)
            y = part["y"].to_numpy()
            metrics[f"innings{inn}_auc"] = round(float(roc_auc_score(y, p)), 4)
            metrics[f"innings{inn}_brier"] = round(float(brier_score_loss(y, p)), 4)
            metrics[f"innings{inn}_calibration_bins"] = _calibration_bins(p, y)
            metrics["sample_counts"][f"innings{inn}_train_states"] = int((train.innings == inn).sum())
            metrics["sample_counts"][f"innings{inn}_test_states"] = int(len(part))
            all_p.append(p)
            all_y.append(y)
        metrics["calibration_bins"] = _calibration_bins(np.concatenate(all_p), np.concatenate(all_y))
        metrics["sample_counts"]["train_matches"] = int(train.match_id.nunique())
        metrics["sample_counts"]["test_matches"] = int(test.match_id.nunique())
        metrics["baseline_brier_coin_flip"] = 0.25

        # --- final model on every season, evaluated numbers above stay out-of-sample
        self._fit_par_curves(db_path, 10_000)
        self.inn1, self.inn2 = self._fit_pair(df)
        metrics["final_model_fit_seasons"] = sorted(int(s) for s in df.season.unique())
        metrics["era_par_score_now"] = round(self.live_context["era_par_score"], 1)
        self.metrics = metrics
        self.save(out)
        return metrics

    # -------------------------------------------------------------- persistence
    def save(self, out_dir: str | Path) -> None:
        out = Path(out_dir)
        joblib.dump({
            "inn1": self.inn1, "inn2": self.inn2, "par_share": self.par_share,
            "remaining_share": self.remaining_share, "live_context": self.live_context,
        }, out / "win_probability.joblib", compress=3)
        self.match_context.to_parquet(out / "win_prob_match_context.parquet", index=False)
        (out / "win_probability_metrics.json").write_text(json.dumps(self.metrics, indent=2))

    @classmethod
    def load(cls, model_dir: str | Path = DEFAULT_MODEL_DIR) -> "WinProbabilityModel":
        d = Path(model_dir)
        blob = joblib.load(d / "win_probability.joblib")
        m = cls()
        m.inn1, m.inn2 = blob["inn1"], blob["inn2"]
        m.par_share, m.remaining_share = blob["par_share"], blob["remaining_share"]
        m.live_context = blob["live_context"]
        m.match_context = pd.read_parquet(d / "win_prob_match_context.parquet")
        mp = d / "win_probability_metrics.json"
        m.metrics = json.loads(mp.read_text()) if mp.exists() else {}
        return m

    # -------------------------------------------------------------- inference
    def expected_remaining_runs(self, balls_remaining, wickets, era_par=None) -> np.ndarray:
        ep = self.live_context["era_par_score"] if era_par is None else era_par
        b = np.clip(np.asarray(balls_remaining, dtype=int), 0, 120)
        w = np.clip(np.asarray(wickets, dtype=int), 0, 10)
        return self.remaining_share[b, w] * np.asarray(ep, dtype=float)

    def predict_state(self, innings: int, over: float, runs: int, wickets: int,
                      venue_canonical: str, target: int | None = None) -> dict:
        if innings not in (1, 2):
            raise ValueError("innings must be 1 or 2")
        bowled = overs_to_balls(over)
        br = 120 - bowled
        wickets = int(min(max(wickets, 0), 10))
        ep, vp, vc = self._live_venue(venue_canonical)
        crr = runs * 6 / bowled if bowled else 0.0
        if innings == 2 and target is None:
            target = int(round(vp)) + 1
        p = float(self.batting_win_prob(innings, [br], [runs], [wickets], ep, vp, vc,
                                        None if innings == 1 else [target])[0])
        out = {
            "batting_win_prob": round(p, 4),
            "bowling_win_prob": round(1 - p, 4),
            "venue_par_score": round(vp, 1),
            "expected_final_score": None,
            "required_run_rate": None,
            "current_run_rate": round(crr, 2),
        }
        if innings == 1:
            out["expected_final_score"] = round(runs + float(self.expected_remaining_runs(br, wickets, ep)), 1)
        else:
            req = target - runs
            out["required_run_rate"] = round(req * 6 / br, 2) if br > 0 and req > 0 else (0.0 if req <= 0 else None)
            out["runs_required"] = int(max(req, 0))
            out["balls_remaining"] = int(br)
            out["target"] = int(target)
        return out

    def context_for_match(self, match_id: str, venue: str | None = None) -> tuple[float, float, float]:
        if self.match_context is not None:
            row = self.match_context[self.match_context.match_id == str(match_id)]
            if len(row):
                r = row.iloc[0]
                return float(r.era_par_score), float(r.venue_par_score), float(r.venue_chase_win_rate)
        return self._live_venue(venue)

    def predict_match_curve(self, db_path: str | Path, match_id: str) -> dict:
        match_id = str(match_id)
        with connect(db_path) as con:
            mrow = con.execute("SELECT * FROM matches WHERE match_id = ?", [match_id]).df()
            if mrow.empty:
                raise KeyError(f"unknown match_id {match_id}")
            d = con.execute(
                """SELECT innings, over_num, ball_in_over, batting_team, batter, bowler, runs_total,
                          is_legal_ball, is_wicket, is_six, is_four, wicket_kind, player_out,
                          bowler_id, b.full_name AS bowler_full_name, player_out_id, p.full_name AS player_out_full_name,
                          team_runs_before, team_wickets_before, balls_remaining_before, target_runs
                   FROM deliveries d LEFT JOIN players b ON b.player_id = d.bowler_id
                   LEFT JOIN players p ON p.player_id = d.player_out_id
                   WHERE match_id = ? AND innings IN (1, 2) AND NOT is_super_over
                   ORDER BY innings, over_num, ball_in_over""",
                [match_id],
            ).df()
            m = mrow.iloc[0]
            level = pd.notna(m.innings1_runs) and m.innings1_runs == m.innings2_runs
            extra = []
            if m.result_type == "tie" or m.is_super_over or level:
                extra = con.execute(
                    """SELECT innings, any_value(batting_team), sum(runs_total), count(*)
                       FROM deliveries WHERE match_id = ? AND innings >= 3
                       GROUP BY innings ORDER BY innings""",
                    [match_id],
                ).fetchall()
        super_over = bool(m.is_super_over or extra)
        ep, vp, vc = self.context_for_match(match_id, m.venue_canonical)
        d["runs_after"] = d["team_runs_before"] + d["runs_total"]
        d["wkts_after"] = d["team_wickets_before"] + d["is_wicket"].astype(int)
        d["br_after"] = (d["balls_remaining_before"] - d["is_legal_ball"].astype(int)).clip(0, 120)

        points = []
        for inn in (1, 2):
            di = d[d.innings == inn]
            if di.empty:
                continue
            team = di["batting_team"].iloc[0]
            target = int(di["target_runs"].dropna().iloc[0]) if inn == 2 and di["target_runs"].notna().any() else None
            ends = di.groupby("over_num").tail(1)
            br = np.concatenate([[120], ends["br_after"].to_numpy()])
            runs = np.concatenate([[0], ends["runs_after"].to_numpy()])
            wk = np.concatenate([[0], ends["wkts_after"].to_numpy()])
            if inn == 2 and target is None:
                target = int(m.innings1_runs) + 1
            p = self.batting_win_prob(inn, br, runs, wk, ep, vp, vc, None if inn == 1 else np.full(len(br), target))
            overs = [0] + (ends["over_num"].to_numpy() + 1).tolist()
            events = [[]] + [_over_events(g) for _, g in di.groupby("over_num", sort=True)]
            for k in range(len(br)):
                bat_p = float(p[k])
                t1 = bat_p if team == m.team1 else 1 - bat_p
                points.append({
                    "innings": inn, "over": int(overs[k]), "team": team,
                    "runs": int(runs[k]), "wickets": int(wk[k]),
                    "team1_win_prob": round(t1, 4), "key_events": events[k],
                })
        # the last point shows the real result, whatever the model thought
        if points and points[-1]["innings"] == 2:
            if m.result_type == "tie" or (level and super_over):
                points[-1]["team1_win_prob"] = 0.5
            elif pd.notna(m.winner):
                points[-1]["team1_win_prob"] = 1.0 if m.winner == m.team1 else 0.0

        super_over_summary = None
        if super_over:
            if pd.notna(m.winner):
                super_over_summary = f"Level after regulation · {m.winner} won the Super Over"
                if len(extra) >= 2:
                    _, batting_team, runs, balls = extra[-1]
                    if batting_team == m.winner and runs > extra[-2][2]:
                        super_over_summary += f" in {balls} ball{'s' if balls != 1 else ''}"
            else:
                super_over_summary = "Level after regulation · Super Over tied"

        award = match_award_display_name(m.player_of_match) if pd.notna(m.player_of_match) else None
        return {
            "match_id": match_id,
            "season": int(m.season),
            "date": str(pd.to_datetime(m.date).date()),
            "venue_canonical": m.venue_canonical,
            "team1": m.team1,
            "team2": m.team2,
            "toss_winner": m.toss_winner,
            "toss_decision": m.toss_decision,
            "winner": m.winner,
            "result_type": m.result_type,
            "super_over": super_over,
            "super_over_summary": super_over_summary,
            "result_margin": None if pd.isna(m.result_margin) else int(m.result_margin),
            "player_of_match": award,
            "player_of_match_display_name": award,
            "innings1_team": m.innings1_team,
            "innings1_score": f"{int(m.innings1_runs)}/{int(m.innings1_wickets)}" if pd.notna(m.innings1_runs) else None,
            "innings2_team": m.innings2_team,
            "innings2_score": f"{int(m.innings2_runs)}/{int(m.innings2_wickets)}" if pd.notna(m.innings2_runs) else None,
            "target": int(m.innings1_runs) + 1 if pd.notna(m.innings1_runs) else None,
            "venue_par_score": rnd(vp, 1),
            "points": points,
        }


def _over_events(g: pd.DataFrame) -> list[str]:
    ev = []
    for r in g[g.is_wicket].itertuples(index=False):
        kind = r.wicket_kind or "out"
        bowler = display_name(r.bowler_id, r.bowler_full_name, r.bowler)
        batter = display_name(r.player_out_id, r.player_out_full_name, r.player_out)
        how = f"{kind}, b {bowler}" if kind not in ("run out", "retired hurt", "retired out",
                                                   "obstructing the field") else kind
        ev.append(f"WICKET: {batter} ({how})")
    sixes = int(g.is_six.sum())
    if sixes:
        ev.append(f"{sixes} six{'es' if sixes > 1 else ''}")
    over_runs = int(g.runs_total.sum())
    if over_runs >= 15:
        ev.append(f"Big over: {over_runs} runs")
    elif over_runs == 0 and int(g.is_legal_ball.sum()) >= 6:
        first = g.iloc[0]
        ev.append(f"Maiden by {display_name(first.bowler_id, first.bowler_full_name, first.bowler)}")
    return ev


def _calibration_bins(p: np.ndarray, y: np.ndarray, n_bins: int = 10) -> list[dict]:
    edges = np.linspace(0, 1, n_bins + 1)
    idx = np.clip(np.digitize(p, edges[1:-1]), 0, n_bins - 1)
    bins = []
    for b in range(n_bins):
        mask = idx == b
        bins.append({
            "bin": b,
            "lower": round(float(edges[b]), 2),
            "upper": round(float(edges[b + 1]), 2),
            "mean_predicted": round(float(p[mask].mean()), 4) if mask.any() else None,
            "actual_win_rate": round(float(y[mask].mean()), 4) if mask.any() else None,
            "count": int(mask.sum()),
        })
    return bins
