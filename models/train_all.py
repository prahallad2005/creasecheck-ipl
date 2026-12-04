"""Train every CreaseCheck model and write data/models/metrics.json.

    uv run python -m models.train_all

Order matters: the impact model scores every ball with the trained win
probability model, Moneyball reads the impact tables, and the season simulator
uses Moneyball squads and the trained ball simulator. GET /api/models/metrics
serves model evaluations, fitted artifact summaries, and training timings.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from api.db import clean
from models.common import DEFAULT_DB, DEFAULT_MODEL_DIR, connect
from models.season_baselines import DEFAULT_FORECAST, FILENAME, SCHEMA_VERSION, roster_file_sha256


def _data_through(db_path):
    with connect(db_path) as con:
        last_date = con.execute("SELECT max(date) FROM matches").fetchone()[0]
    return last_date.isoformat() if last_date else None


def write_featured_claims(db_path=DEFAULT_DB, out_dir=DEFAULT_MODEL_DIR, *, verifier=None):
    from models.claim_verifier import FEATURED_SCHEMA_VERSION, ClaimVerifier

    verifier = verifier if verifier is not None else ClaimVerifier(db_path, out_dir)
    claims = verifier.get_featured_claims()
    path = Path(out_dir) / "featured_claims.json"
    payload = {"schema_version": FEATURED_SCHEMA_VERSION, "data_through": _data_through(db_path),
               "rosters_sha256": roster_file_sha256(path.with_name("season_rosters.json")),
               "claims": claims}
    path.write_text(json.dumps(clean(payload), indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return claims


def write_season_baseline(db_path=DEFAULT_DB, out_dir=DEFAULT_MODEL_DIR, *, season_model=None):
    from models.ball_simulator import SIMULATION_ERAS
    from models.season_simulator import SQUAD_SEASONS, SeasonAndImpactSubModel, _encode_pairs

    season = season_model if season_model is not None else SeasonAndImpactSubModel.load(out_dir, db_path)
    simulations = {}
    pair_samples = {}
    for year in SQUAD_SEASONS:
        context = season._season_context(year)
        for era in SIMULATION_ERAS:
            if year != "2027" or era not in context.pairs:
                context.pairs[era] = context._build_pair_cache(era)
        simulation = context._simulate_season(season=year, **DEFAULT_FORECAST)
        simulations[year] = simulation | {"runtime_ms": 0}
        pair_samples[year] = {era: _encode_pairs(context.pairs[era]) for era in SIMULATION_ERAS}
        # Release the delivery tables between seasons to keep peak training memory down.
        season._tables.cache_clear()
        season._plan.cache_clear()
    path = Path(out_dir)
    payload = {"schema_version": SCHEMA_VERSION, "data_through": _data_through(db_path),
               "rosters_sha256": roster_file_sha256(path / "season_rosters.json"),
               "simulations": simulations, "pair_samples": pair_samples}
    output = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path, delete=False)
    temporary = Path(output.name)
    try:
        with output:
            json.dump(clean(payload), output, separators=(",", ":"), allow_nan=False)
            output.write("\n")
        temporary.replace(path / FILENAME)
    finally:
        temporary.unlink(missing_ok=True)
    return simulations


def main(db_path: str | Path = DEFAULT_DB, out_dir: str | Path = DEFAULT_MODEL_DIR) -> dict:
    from models.ball_simulator import BallSimulatorModel
    from models.bowling_analytics import BowlingAnalyticsModel
    from models.claim_verifier import ClaimVerifier
    from models.impact_model import ImpactModel
    from models.ipl_moneyball import IPLMoneyballModel
    from models.matchup_model import MatchupPredictor
    from models.player_aware_wp import PlayerAwareWinProbModel
    from models.season_simulator import SeasonAndImpactSubModel
    from models.win_probability import WinProbabilityModel

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}

    t = time.time()
    wp = WinProbabilityModel()
    wp_metrics = wp.train(db_path, out)
    timings["win_probability"] = round(time.time() - t, 1)
    print(f"win probability: inn1 AUC {wp_metrics['innings1_auc']} Brier {wp_metrics['innings1_brier']} | "
          f"inn2 AUC {wp_metrics['innings2_auc']} Brier {wp_metrics['innings2_brier']} "
          f"({timings['win_probability']}s)", flush=True)

    t = time.time()
    mu = MatchupPredictor()
    mu_metrics = mu.train(db_path, out)
    timings["matchup"] = round(time.time() - t, 1)
    print(f"matchup: {json.dumps(mu_metrics.get('improvement_vs_league_pct', {}))} ({timings['matchup']}s)", flush=True)

    t = time.time()
    im = ImpactModel()
    im_metrics = im.train(db_path, win_prob_model=wp, out_dir=out)
    timings["impact"] = round(time.time() - t, 1)
    print(f"impact: {im_metrics.get('players_scored')} players scored ({timings['impact']}s)", flush=True)

    t = time.time()
    ball = BallSimulatorModel()
    ball_metrics = ball.train(db_path, out)
    timings["ball_simulator"] = round(time.time() - t, 1)
    print(f"ball simulator: log loss {ball_metrics['model']['multiclass_logloss']:.4f} "
          f"({timings['ball_simulator']}s)", flush=True)

    flagship_metrics = {}
    moneyball = IPLMoneyballModel()
    season = SeasonAndImpactSubModel(moneyball=moneyball, ball_sim=ball, win_prob=wp)
    for name, model in (
        ("player_aware_wp", PlayerAwareWinProbModel()),
        ("bowling_analytics", BowlingAnalyticsModel()),
        ("ipl_moneyball", moneyball),
        ("season_simulator", season),
    ):
        t = time.time()
        flagship_metrics[name] = model.train(db_path, out)
        timings[name] = round(time.time() - t, 1)
        print(f"{name.replace('_', ' ')}: trained ({timings[name]}s)", flush=True)

    t = time.time()
    write_season_baseline(db_path, out, season_model=season)
    cv = ClaimVerifier(db_path, out, impact_provider=lambda: im)
    featured = write_featured_claims(db_path, out, verifier=cv)
    timings["claim_verifier_featured"] = round(time.time() - t, 1)
    verdicts = [{"claim": c["claim"], "claim_type": c["parsed_intent"]["claim_type"], "verdict": c["verdict"],
                 "confidence": c["confidence"]} for c in featured]
    for v in verdicts:
        print(f"  [{v['verdict']:>14}] {v['claim']}", flush=True)

    metrics = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "evaluation": "chronological holdout: a copy fitted on seasons <= 2023 is scored on 2024 onward; "
                      "the saved models are then refitted on every season",
        "win_probability": wp_metrics,
        "matchup": mu_metrics,
        "impact": im_metrics,
        "ball_simulator": ball_metrics,
        **flagship_metrics,
        "featured_claims": verdicts,
        "train_seconds": timings,
    }
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2, default=float), encoding="utf-8")
    print(f"wrote {out / 'metrics.json'}")
    return metrics


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--out", default=str(DEFAULT_MODEL_DIR))
    ap.add_argument("--precompute-only", action="store_true", help="Refresh featured claims and default season artifacts.")
    a = ap.parse_args()
    if a.precompute_only:
        write_featured_claims(a.db, a.out)
        write_season_baseline(a.db, a.out)
    else:
        main(a.db, a.out)
