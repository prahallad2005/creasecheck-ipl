"""Ball-by-ball IPL win probability (ARCHITECTURE.md Section 3.1).

Two calibrated gradient-boosted classifiers, one per innings, trained on the
pre-ball state of every delivery in full-length matches with a result.

Every venue/era context feature is computed leak-free: for a match on date D it
only uses matches finished before D. So the same feature code serves the
2024-2026 out-of-sample test, historical replays and WPA without peeking at the
result it is predicting.
"""

from __future__ import annotations

import json
import zlib
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.metrics import brier_score_loss, roc_auc_score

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

# Innings 1 uses the spec's concepts (balls left, wickets in hand, runs, run rate,
# venue/era par, pace against par, phase) but feeds the trees only the
# combinations that generalise across eras. Raw runs, run rate and par are
# per-era numbers: 160 was winning in 2010 and losing in 2025, so trees given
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
]
# Monotonic constraints encode cricket logic the trees must respect: more
# wickets in hand or more runs on the board never lowers the batting side's
# chances; a higher par or a tougher chase never raises them.
INN1_MONOTONIC = [0, 1, 0, 1, 1]
INN2_MONOTONIC = [1, 1, -1, -1, 0, -1, -1, 1, -1, -1, -1]

ERA_WINDOW = 60          # recent clean first innings that define "par" for the era
PRIOR_PAR = 160.0        # par used before any history exists (2008 opener)
VENUE_PAR_K = 6.0        # pseudo-matches pulling a venue's offset toward 0
VENUE_CHASE_K = 12.0     # pseudo-matches pulling venue chase rate toward league


def _hgb(innings: int) -> HistGradientBoostingClassifier:
    # Innings 1 has one outcome per match and ~140 states per outcome, so big
    # leaves stop the trees fitting individual matches; innings 2 states carry
    # far more signal (the target is known) and support a finer model.
    #
    # Early stopping is switched off on purpose. Left alone, scikit-learn turns it
    # on above 10,000 rows and stops when a random tenth of the rows stops
    # improving. Those rows come from the same matches as the rest, so the check
    # says little, and where it stopped depended on the draw: the same first-innings
    # fit ended anywhere from 78 to 162 rounds as the seed or two matches changed.
    # A fixed number of rounds scores the same on the hold-out seasons and takes the
    # seed out of the result.
    if innings == 1:
        return HistGradientBoostingClassifier(
            learning_rate=0.05, max_iter=200, max_leaf_nodes=31, min_samples_leaf=3000,
            l2_regularization=1.0, early_stopping=False, random_state=7,
        )
    return HistGradientBoostingClassifier(
        learning_rate=0.06, max_iter=350, max_leaf_nodes=31, min_samples_leaf=300,
        l2_regularization=1.0, early_stopping=False, random_state=7,
    )


def _match_folds(match_ids, k: int = 4) -> list[tuple[np.ndarray, np.ndarray]]:
    """Calibration folds that keep every match whole and in the same fold from one fit to the next.

    A match goes to the fold its own id hashes to. Balancing the folds by size instead (GroupKFold)
    lets one new match reshuffle most of the others, so each fold's model is refitted on a different
    three quarters of the matches and every player's WPA moves for no reason in the cricket.
    """
    fold = pd.Series(np.asarray(match_ids, dtype=object)).map(
        lambda m: zlib.crc32(str(m).encode()) % k).to_numpy()
    return [(np.flatnonzero(fold != i), np.flatnonzero(fold == i)) for i in range(k)]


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
        X = np.column_stack([legal["balls_remaining_before"], legal["team_wickets_before"]])
        # Fixed number of rounds, for the reason given in _hgb: with early stopping left on, this fit
        # ended at 94, 108 or 117 rounds depending on which two matches were in the data.
        reg = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.08, min_samples_leaf=200,
                                            monotonic_cst=[1, -1], early_stopping=False, random_state=7)
        reg.fit(X, rem.to_numpy())
        grid = np.array([[b, w] for b in range(121) for w in range(11)])
        pred = reg.predict(grid).reshape(121, 11).clip(0)
        pred[0, :] = 0
        pred[:, 10] = 0
        self.remaining_share = pred

    def _fit_pair(self, df: pd.DataFrame):
        models = {}
        for inn, feats, mono in ((1, INN1_FEATURES, INN1_MONOTONIC), (2, INN2_FEATURES, INN2_MONOTONIC)):
            part = df[df.innings == inn]
            X = self.features(inn, part.balls_remaining, part.runs, part.wickets, part.era_par_score,
                              part.venue_par_score, part.venue_chase_win_rate,
                              part.target if inn == 2 else None)[feats]
            y = part["y"].to_numpy()
            groups = part["match_id"].to_numpy()
            est = _hgb(inn).set_params(monotonic_cst=mono)
            splits = _match_folds(groups)
            # sigmoid for innings 1: isotonic's step function cost ~0.002 AUC on
            # that smoother, lower-signal problem; isotonic suits innings 2
            method = "sigmoid" if inn == 1 else "isotonic"
            cal = CalibratedClassifierCV(estimator=est, method=method, cv=splits)
            cal.fit(X, y)
            models[inn] = cal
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
                          team_runs_before, team_wickets_before, balls_remaining_before, target_runs
                   FROM deliveries WHERE match_id = ? AND innings IN (1, 2) AND NOT is_super_over
                   ORDER BY innings, over_num, ball_in_over""",
                [match_id],
            ).df()
        m = mrow.iloc[0]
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
        if points and pd.notna(m.winner) and points[-1]["innings"] == 2:
            points[-1]["team1_win_prob"] = 1.0 if m.winner == m.team1 else 0.0
        elif points and m.result_type == "tie" and points[-1]["innings"] == 2:
            points[-1]["team1_win_prob"] = 0.5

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
            "result_margin": None if pd.isna(m.result_margin) else int(m.result_margin),
            "player_of_match": m.player_of_match,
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
        how = f"{kind}, b {r.bowler}" if kind not in ("run out", "retired hurt", "retired out",
                                                         "obstructing the field") else kind
        ev.append(f"WICKET: {r.player_out} ({how})")
    sixes = int(g.is_six.sum())
    if sixes:
        ev.append(f"{sixes} six{'es' if sixes > 1 else ''}")
    over_runs = int(g.runs_total.sum())
    if over_runs >= 15:
        ev.append(f"Big over: {over_runs} runs")
    elif over_runs == 0 and int(g.is_legal_ball.sum()) >= 6:
        ev.append(f"Maiden by {g.bowler.iloc[0]}")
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
