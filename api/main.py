"""CreaseCheck FastAPI backend (ARCHITECTURE.md Sections 4 and 6C).

Run: ``uv run uvicorn api.main:app --reload --port 8000``
"""

from __future__ import annotations

import dataclasses
import json
import logging
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError, ValidatorFunctionWrapHandler, WrapValidator
from starlette.routing import Match

from models import jev_router

from . import compare as cmp
from . import match_center
from . import queries as q
from . import statsguru
from . import teams as tm
from .batch_claims import fact_check_batch
from .db import DB_PATH, MANIFEST_PATH, METRICS_PATH, DatabaseUnavailable, dumps, read_json
from .db import ROOT as REPO_ROOT
from .model_registry import ModelUnavailable, models_ready, registry
from .schemas import (
    BatchFactCheckRequest, EntryPointRequest, FactCheckRequest, ImpactSubRequest, JevStatsguruRequest,
    JevTextRequest, JevTranscriptRequest, PlayerAwareWinProbRequest, RecommendBowlerRequest, RosterEvalRequest,
    SeasonCustomXiOverride, SeasonSaveAdvanceRequest, SeasonSaveFixtureRequest, SeasonSaveInitRequest,
    SimulateMatchdayRequest, SimulateMatchRequest, SimulateSeasonRequest, SquadGapsRequest, WinProbRequest,
)
from .search import search as run_search

log = logging.getLogger("creasecheck.api")


class SafeJSONResponse(JSONResponse):
    """JSON that never contains NaN/Infinity and accepts numpy/pandas values."""

    def render(self, content: Any) -> bytes:
        return dumps(content)


@asynccontextmanager
async def _lifespan(_: FastAPI):
    registry.precomputed_response("season", "simulate_season")
    yield


app = FastAPI(
    title="CreaseCheck API",
    version="0.1.0",
    description="IPL ball-by-ball directory, models and commentator fact-checker.",
    default_response_class=SafeJSONResponse,
    lifespan=_lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --------------------------------------------------------------------------- errors


@app.exception_handler(q.BadRequest)
async def _bad_request(_: Request, exc: q.BadRequest) -> Response:
    return SafeJSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(cmp.CompareError)
async def _compare_error(_: Request, exc: cmp.CompareError) -> Response:
    return SafeJSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(ModelUnavailable)
async def _model_unavailable(_: Request, exc: ModelUnavailable) -> Response:
    return SafeJSONResponse({"detail": str(exc), "models_ready": False}, status_code=503)


@app.exception_handler(DatabaseUnavailable)
async def _db_unavailable(_: Request, exc: DatabaseUnavailable) -> Response:
    return SafeJSONResponse({"detail": str(exc)}, status_code=503)


@app.exception_handler(RequestValidationError)
async def _validation(_: Request, exc: RequestValidationError) -> Response:
    msgs = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", []) if p not in ("body", "query", "path"))
        msgs.append(f"{loc}: {err.get('msg')}" if loc else str(err.get("msg")))
    return SafeJSONResponse({"detail": "; ".join(msgs), "errors": exc.errors()}, status_code=422)


def _model_call(name: str, method: str, *args: Any, **kwargs: Any) -> Any:
    """Call a model method, translating its input errors into HTTP 400/404."""
    try:
        return registry.call(name, method, *args, **kwargs)
    except (ModelUnavailable, HTTPException):
        raise
    except LookupError as exc:  # KeyError / IndexError: unknown id inside the model
        raise HTTPException(404, detail=f"Not found: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        log.exception("%s.%s failed", name, method)
        raise HTTPException(500, detail=f"{name}.{method} failed: {type(exc).__name__}: {exc}") from exc


def _require_player(player_id: str, label: str = "player") -> dict[str, Any]:
    meta = q.player_meta(player_id)
    if meta is None:
        raise HTTPException(404, detail=f"Unknown {label} id '{player_id}'")
    return meta


def _canonical_ground(venue: str) -> str | None:
    wanted = venue.strip().lower()
    return next((g["venue_canonical"] for g in q.grounds_list() if g["venue_canonical"].lower() == wanted), None)


def _require_ground(venue: str) -> str:
    """A ground named in a request body: unknown is a bad request, not a missing page."""
    hit = _canonical_ground(venue)
    if hit is None:
        raise HTTPException(400, detail=f"Unknown ground '{venue}'. Use a venue_canonical from /api/meta/filters")
    return hit


def _filters(**kw: Any) -> q.Filters:
    f = q.Filters.build(**kw)
    if f.ground is not None:
        f = dataclasses.replace(f, ground=_require_ground(f.ground))
    return f


# --------------------------------------------------------------------------- meta


@app.get("/api/health")
def health() -> dict[str, Any]:
    manifest = read_json(MANIFEST_PATH) if MANIFEST_PATH.exists() else None
    return {
        "status": "ok" if DB_PATH.exists() else "degraded",
        "manifest": manifest,
        "models_ready": models_ready(),
        "database_ready": DB_PATH.exists(),
        "jev_enabled": jev_router.jev_enabled(),
    }


@app.get("/api/meta/filters")
def meta_filters() -> dict[str, Any]:
    return q.meta_filters()


@app.get("/api/search")
def search(q_: str = Query("", alias="q", max_length=100), limit: int = Query(15, ge=1, le=50)) -> dict[str, Any]:
    return run_search(q_, limit)


# --------------------------------------------------------------------------- players


@app.get("/api/players")
def players(
    role: str = Query("batting"),
    sort: str | None = Query(None),
    min_balls: int = Query(100, ge=0, le=10000),
    ground: str | None = None,
    bowling_type: str | None = None,
    bowling_category: str | None = None,
    innings: int | None = Query(None),
    phase: str | None = None,
    season_from: int | None = None,
    season_to: int | None = None,
    limit: int = Query(50, ge=1, le=500),
    team: str | None = None,
    opposition: str | None = None,
    stage: str | None = None,
    result: str | None = None,
    batter_hand: str | None = None,
    over_from: int | None = None,
    over_to: int | None = None,
) -> dict[str, Any]:
    f = _filters(ground=ground, bowling_type=bowling_type, bowling_category=bowling_category, innings=innings,
                 phase=phase, season_from=season_from, season_to=season_to, team=team, opposition=opposition,
                 stage=stage, result=result, batter_hand=batter_hand, over_from=over_from, over_to=over_to)
    return q.leaderboard(role.strip().lower(), sort, min_balls, f, limit)


# Registered before /api/players/{player_id}: FastAPI matches routes in order, and
# the path parameter would otherwise swallow "compare" as a player id.
@app.get("/api/players/compare")
def players_compare(
    ids: str = Query(..., min_length=1, max_length=200),
    role: str = Query("batting"),
    ground: str | None = None,
    bowling_type: str | None = None,
    bowling_category: str | None = None,
    innings: int | None = None,
    phase: str | None = None,
    season_from: int | None = None,
    season_to: int | None = None,
) -> dict[str, Any]:
    player_ids = cmp.parse_ids(ids)
    role = role.strip().lower()
    if role not in ("batting", "bowling"):
        raise HTTPException(400, detail="role must be 'batting' or 'bowling'")
    f = _filters(ground=ground, bowling_type=bowling_type, bowling_category=bowling_category, innings=innings,
                 phase=phase, season_from=season_from, season_to=season_to)
    metas = [_require_player(pid) for pid in player_ids]
    return cmp.compare(metas, role, f)


@app.get("/api/players/{player_id}")
def player_profile(
    player_id: str,
    ground: str | None = None,
    bowling_type: str | None = None,
    bowling_category: str | None = None,
    innings: int | None = None,
    phase: str | None = None,
    season_from: int | None = None,
    season_to: int | None = None,
    team: str | None = None,
    opposition: str | None = None,
    stage: str | None = None,
    result: str | None = None,
    batter_hand: str | None = None,
    over_from: int | None = None,
    over_to: int | None = None,
) -> dict[str, Any]:
    f = _filters(ground=ground, bowling_type=bowling_type, bowling_category=bowling_category, innings=innings,
                 phase=phase, season_from=season_from, season_to=season_to, team=team, opposition=opposition,
                 stage=stage, result=result, batter_hand=batter_hand, over_from=over_from, over_to=over_to)
    profile = q.player_profile(player_id, f)
    if profile is None:
        raise HTTPException(404, detail=f"Unknown player id '{player_id}'")
    return profile


# --------------------------------------------------------------------------- Statsguru


class StatsguruParams(BaseModel):
    discipline: str = "batting"
    group_by: str | None = None
    player_id: str | None = None
    min_balls: int = 0
    min_innings: int = 0
    sort: str | None = None
    order: str = "desc"
    limit: int = 100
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


def _statsguru(params: StatsguruParams, *, export: bool = False) -> dict[str, Any]:
    options = params.model_dump()
    filters = _filters(**{field.name: options.pop(field.name) for field in dataclasses.fields(q.Filters)})
    return statsguru.run_query(filters, **options, export=export)


@app.get("/api/statsguru/presets")
def statsguru_presets() -> list[dict[str, Any]]:
    return statsguru.PRESETS


@app.get("/api/statsguru/query")
def statsguru_query(params: Annotated[StatsguruParams, Query()]) -> dict[str, Any]:
    return _statsguru(params)


@app.get("/api/statsguru/export.csv")
def statsguru_export(params: Annotated[StatsguruParams, Query()]) -> Response:
    result = _statsguru(params, export=True)
    filename = f"creasecheck-statsguru-{result['discipline']}-{result['group_by']}.csv"
    return Response(result["csv"], media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


# --------------------------------------------------------------------------- grounds


@app.get("/api/grounds")
def grounds(era: str = "all", season_from: int | None = None, season_to: int | None = None) -> dict[str, Any]:
    rows = q.grounds_list(era, season_from, season_to)
    return {"total": len(rows), "grounds": rows}


@app.get("/api/grounds/{venue_canonical:path}")
def ground_detail(venue_canonical: str, era: str = "all") -> dict[str, Any]:
    venue = unquote(venue_canonical)
    detail = q.ground_detail(venue, era)
    if detail is None:
        raise HTTPException(404, detail=f"Unknown ground '{venue}'")
    return detail


# --------------------------------------------------------------------------- pacing and simulation


@app.get("/api/pacing/leaderboard")
def pacing_leaderboard(
    sort: str = "true_sr_delta",
    quadrant: str | None = None,
    min_balls: int = Query(250, ge=0),
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    return _model_call("ball_sim", "get_pacing_leaderboard_page", sort, (quadrant or "").strip() or None, min_balls, limit)


@app.get("/api/pacing/player/{player_id}")
def pacing_player(player_id: str) -> dict[str, Any]:
    _require_player(player_id)
    pacing = _model_call("ball_sim", "get_player_pacing", player_id)
    if pacing is None:
        raise HTTPException(404, detail=f"No batting pacing data for player '{player_id}'")
    entry_keys = ("median_entry_over", "pct_pp_entries", "pct_mid_entries", "pct_death_entries")
    return {
        **pacing,
        "buckets": json.loads(pacing["buckets_json"]),
        "entry_point_profile": {key: pacing[key] for key in entry_keys},
    }


@app.get("/api/simulator/presets")
def simulator_presets() -> dict[str, Any]:
    return {"presets": _model_call("ball_sim", "get_presets")}


@app.post("/api/simulator/match")
def simulator_match(req: SimulateMatchRequest) -> dict[str, Any]:
    return _model_call("ball_sim", "simulate_match", **_simulator_match_args(req))


@app.post("/api/simulator/matchday")
def simulator_matchday(req: SimulateMatchdayRequest) -> dict[str, Any]:
    args = _simulator_match_args(req)
    return _model_call("ball_sim", "simulate_matchday", **args, wp_model=registry.get("win_prob"))


def _simulator_match_args(req: SimulateMatchdayRequest) -> dict[str, Any]:
    venue = _require_ground(req.venue_canonical)
    for player_id in dict.fromkeys(req.team1_batters + req.team1_bowlers + req.team2_batters + req.team2_bowlers):
        _require_player(player_id)
    args = req.model_dump()
    plans = args.pop("bowling_plan_ids") or {}
    if plans.keys() - {"team1", "team2"}:
        raise HTTPException(400, detail="bowling_plan_ids may contain only team1 and team2")
    return args | {"venue_canonical": venue, "team1_bowling_plan": plans.get("team1"),
                   "team2_bowling_plan": plans.get("team2")}


@app.post("/api/simulator/entry-point")
def simulator_entry_point(req: EntryPointRequest) -> dict[str, Any]:
    venue = _require_ground(req.venue_canonical)
    _require_player(req.batter_id, "batter")
    for bowler_id in dict.fromkeys(req.opposition_bowler_ids or []):
        _require_player(bowler_id, "bowler")
    return _model_call("ball_sim", "optimize_entry_point", **(req.model_dump() | {"venue_canonical": venue}))


@app.post("/api/simulator/season")
def simulator_season_route(req: SimulateSeasonRequest) -> Any:
    payload = registry.precomputed_response("season", "simulate_season", **req.model_dump())
    if payload is not None:
        return Response(payload, media_type="application/json")
    return simulator_season(req)


def simulator_season(req: SimulateSeasonRequest) -> dict[str, Any]:
    _validate_season_override(req.overrides)
    return _model_call("season", "simulate_season", **req.model_dump())


def _validate_season_override(override) -> None:
    if isinstance(override, SeasonCustomXiOverride):
        if len(override.custom_xi_ids) != 11 or len(set(override.custom_xi_ids)) != 11:
            raise HTTPException(400, detail="custom_xi_ids must contain 11 distinct player IDs")
        for player_id in override.custom_xi_ids:
            _require_player(player_id)
    elif override is not None:
        _require_player(override.remove_player_id, "removed player")
        if override.replacement_player_id is not None:
            _require_player(override.replacement_player_id, "replacement player")


@app.post("/api/simulator/season/save/init")
def simulator_season_save_init(req: SeasonSaveInitRequest) -> dict[str, Any]:
    _validate_season_override(req.overrides)
    return _model_call("season", "init_season_save", **req.model_dump())


@app.post("/api/simulator/season/save/advance")
def simulator_season_save_advance(req: SeasonSaveAdvanceRequest) -> dict[str, Any]:
    return _model_call("season", "advance_season_save", **req.model_dump())


@app.post("/api/simulator/season/save/fixture")
def simulator_season_save_fixture(req: SeasonSaveFixtureRequest) -> dict[str, Any]:
    return _model_call("season", "replay_save_fixture", **req.model_dump())


# --------------------------------------------------------------------------- teams


@app.get("/api/teams")
def teams() -> dict[str, Any]:
    rows = tm.teams_list()
    return {"total": len(rows), "teams": rows}


def _parse_ipl_season(value: Any, handler: ValidatorFunctionWrapHandler) -> int | None:
    try:
        return handler(value)
    except ValidationError as exc:
        raise HTTPException(400, detail="IPL season must be an integer") from exc


@app.get("/api/teams/power-tiers")
def team_power_tiers(
    era: Literal["impact_sub", "all_time"] = "impact_sub",
    season: Annotated[int | None, Query(), WrapValidator(_parse_ipl_season)] = None,
    cycle: str | None = None,
) -> dict[str, Any]:
    try:
        return tm.team_power_tiers(era, season, cycle)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@app.get("/api/teams/{team_name:path}")
def team_detail(team_name: str) -> dict[str, Any]:
    name = unquote(team_name)
    team = tm.resolve_team(name)
    detail = tm.team_detail(team) if team else None
    if detail is None:
        raise HTTPException(404, detail=f"Unknown team '{name}'")
    return detail


# --------------------------------------------------------------------------- matchups


@app.get("/api/matchups")
def matchups(
    batter_id: str = Query(..., min_length=1),
    bowler_id: str | None = None,
    bowling_type: str | None = None,
    venue_canonical: str | None = None,
    phase: str | None = None,
    innings: int | None = None,
) -> dict[str, Any]:
    batter = _require_player(batter_id, "batter")
    bowler = _require_player(bowler_id, "bowler") if bowler_id else None
    f = _filters(bowling_type=bowling_type, phase=phase, innings=innings, ground=venue_canonical)
    history = q.matchup_history(batter_id, bowler_id, f.bowling_type, f.ground, f.phase, f.innings)
    try:
        prediction = _model_call(
            "matchup", "predict_matchup",
            batter_id=batter_id, bowler_id=bowler_id, bowling_type=None if bowler_id else f.bowling_type,
            venue_canonical=f.ground, phase=f.phase or "Middle", innings=f.innings or 1,
        )
        model_status = "ok"
        model_error = None
    except ModelUnavailable as exc:
        prediction, model_status, model_error = None, "unavailable", str(exc)
    if prediction is None:
        hist = history["in_context"]
        prediction = {
            "batter": {"player_id": batter_id, "full_name": batter["full_name"], "batting_hand": batter["batting_hand"]},
            "opponent": (
                {"type": "bowler", "id": bowler_id, "label": bowler["full_name"], "bowling_type": bowler["bowling_type"]}
                if bowler else {"type": "bowling_type", "id": f.bowling_type, "label": f.bowling_type or "All bowling",
                                "bowling_type": f.bowling_type}
            ),
            "context": {"venue_canonical": f.ground, "phase": f.phase or "Middle", "innings": f.innings or 1},
            "historical": {k: hist.get(k) for k in ("balls", "runs", "dismissals", "strike_rate", "average", "dot_pct", "boundary_pct")},
            "predicted": None,
            "league_baseline": q.league_batting_baseline(),
        }
    return {
        **prediction,
        "model_status": model_status,
        "model_error": model_error,
        "head_to_head": history["overall"],
        "head_to_head_in_context": history["in_context"],
        "by_phase": history["by_phase"],
        "by_ground": history["by_ground"],
        "by_innings": history["by_innings"],
        "breakdown": {"by_phase": history["by_phase"], "by_ground": history["by_ground"], "by_innings": history["by_innings"]},
    }


# --------------------------------------------------------------------------- fact-check


@app.post("/api/fact-check")
def fact_check(req: FactCheckRequest) -> Any:
    return _model_call("claims", "verify_claim", req.claim)


@app.post("/api/fact-check/batch")
def fact_check_batch_route(req: BatchFactCheckRequest) -> Any:
    registry.get("claims")  # 503 before training, even for text with no candidate sentences
    # Direct call, not _model_call: a ValueError on one sentence marks it untested
    # inside fact_check_batch instead of failing the whole passage with a 400.
    return fact_check_batch(req.text, lambda s: registry.call("claims", "verify_claim", s))


@app.get("/api/fact-check/featured")
def fact_check_featured() -> Any:
    payload = registry.precomputed_response("claims", "get_featured_claims")
    if payload is None:
        return _model_call("claims", "get_featured_claims")
    return Response(payload, media_type="application/json")


@app.post("/api/jev/route")
def jev_route(req: JevTextRequest) -> dict[str, Any]:
    return jev_router.route_command(req.text, req.context)


@app.post("/api/jev/statsguru")
def jev_statsguru(req: JevStatsguruRequest) -> dict[str, Any]:
    return jev_router.compile_statsguru_query(req.text, req.filters)


@app.post("/api/jev/scenario")
def jev_scenario(req: JevTextRequest) -> dict[str, Any]:
    return jev_router.parse_scenario(req.text, req.context)


@app.post("/api/jev/triage-transcript")
def jev_triage_transcript(req: JevTranscriptRequest) -> dict[str, Any]:
    return jev_router.triage_transcript_with_jev(req.lines)


# --------------------------------------------------------------------------- matches & win probability


@app.get("/api/matches")
def matches(
    season: int | None = None,
    season_from: int | None = None,
    season_to: int | None = None,
    team: str | None = None,
    ground: str | None = None,
    stage: str | None = None,
    search: str | None = None,
    limit: int = 40,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    return match_center.archive(season=season, season_from=season_from, season_to=season_to, team=team, ground=ground,
                                stage=stage, search=search, limit=limit, offset=offset)


@app.get("/api/matches/recent")
def matches_recent(
    limit: int = Query(30, ge=1, le=500),
    season: int | None = None,
    close_only: bool = False,
) -> dict[str, Any]:
    return q.recent_matches(limit, season, close_only)


@app.get("/api/matches/{match_id}/scorecard")
def match_scorecard(match_id: str) -> dict[str, Any]:
    card = match_center.scorecard(match_id)
    if card is None:
        raise HTTPException(404, detail=f"Unknown match id '{match_id}'")
    return card


@app.get("/api/matches/{match_id}/win-curve")
def win_curve(match_id: str) -> Any:
    if not q.match_exists(match_id):
        raise HTTPException(404, detail=f"Unknown match id '{match_id}'")
    curve = _model_call("win_prob", "predict_match_curve", str(DB_PATH), match_id)
    if isinstance(curve, dict):
        curve.setdefault("match_id", match_id)
    return curve


@app.post("/api/models/win-prob")
def win_prob(req: WinProbRequest) -> Any:
    venue = _require_ground(req.venue_canonical)
    return _model_call(
        "win_prob", "predict_state",
        innings=req.innings, over=req.over, runs=req.runs, wickets=req.wickets,
        venue_canonical=venue, target=req.target,
    )


@app.post("/api/models/win-prob-player-aware")
def win_prob_player_aware(req: PlayerAwareWinProbRequest) -> dict[str, Any]:
    venue = _require_ground(req.venue_canonical)
    players = [req.striker_id, req.non_striker_id, *(req.remaining_batter_ids or []), *(req.remaining_bowler_ids or [])]
    for player_id in dict.fromkeys(players):
        if player_id is not None:
            _require_player(player_id)
    return _model_call("player_wp", "predict_state_player_aware", **(req.model_dump() | {"venue_canonical": venue}))


@app.get("/api/models/metrics")
def model_metrics() -> Any:
    if not METRICS_PATH.exists():
        raise ModelUnavailable(f"{METRICS_PATH} not found. Train models with `uv run python -m models.train_all`.")
    return read_json(METRICS_PATH)


# --------------------------------------------------------------------------- impact & tactics

IMPACT_SORTS = {"total_wpa", "clutch_wpa", "raa", "true_sr_delta", "true_econ_delta", "impact_rating"}


@app.get("/api/impact/leaderboard")
def impact_leaderboard(
    role: str = Query("batting"),
    sort: str = Query("total_wpa"),
    min_balls: int = Query(250, ge=0, le=20000),
    season_from: int | None = None,
    season_to: int | None = None,
    limit: int = Query(50, ge=1, le=500),
) -> Any:
    role = role.strip().lower()
    if role not in ("batting", "bowling"):
        raise HTTPException(400, detail="role must be 'batting' or 'bowling'")
    sort = sort.strip().lower()
    if sort not in IMPACT_SORTS:
        raise HTTPException(400, detail=f"Unknown sort '{sort}'. Expected one of: {', '.join(sorted(IMPACT_SORTS))}")
    if season_from is not None and season_to is not None and season_from > season_to:
        raise HTTPException(400, detail="season_from must be <= season_to")
    rows = _model_call(
        "impact", "get_leaderboard",
        role=role, sort=sort, min_balls=min_balls, season_from=season_from, season_to=season_to, limit=limit,
    )
    return {"role": role, "sort": sort, "min_balls": min_balls, "players": rows}


@app.get("/api/impact/player/{player_id}")
def impact_player(player_id: str) -> Any:
    _require_player(player_id)
    return _model_call("impact", "get_player_impact", player_id)


@app.get("/api/impact/eras")
def impact_eras() -> Any:
    return _model_call("impact", "get_era_trends")


@app.post("/api/tactics/recommend-bowler")
def recommend_bowler(req: RecommendBowlerRequest) -> Any:
    _require_player(req.striker_id, "striker")
    if req.non_striker_id:
        _require_player(req.non_striker_id, "non-striker")
    for b in req.bowler_ids:
        _require_player(b, "bowler")
    venue = _require_ground(req.venue_canonical)
    return _model_call(
        "impact", "recommend_bowlers",
        matchup_model=registry.get("matchup"),
        win_prob_model=registry.get("win_prob"),
        striker_id=req.striker_id,
        non_striker_id=req.non_striker_id,
        bowler_ids=req.bowler_ids,
        venue_canonical=venue,
        innings=req.innings,
        over=req.over,
        runs=req.runs,
        wickets=req.wickets,
        target=req.target,
    )


@app.get("/api/tactics/impact-sub/history")
def impact_sub_history() -> list[dict[str, Any]]:
    return _model_call("season", "get_impact_sub_history")


@app.post("/api/tactics/impact-sub")
def impact_sub(req: ImpactSubRequest) -> dict[str, Any]:
    venue = _require_ground(req.venue_canonical)
    for player_id in dict.fromkeys(req.batting_team_batters + req.bowling_team_bowlers + req.sub_candidates):
        _require_player(player_id)
    return _model_call("season", "recommend_impact_sub", **(req.model_dump() | {"venue_canonical": venue}))


# --------------------------------------------------------------------------- bowling & partnerships


@app.get("/api/bowling/quadrants")
def bowling_quadrants(
    sort: str = "true_econ_delta",
    quadrant: str | None = None,
    bowling_category: str | None = None,
    min_balls: Annotated[int, Query(ge=0)] = 250,
    limit: Annotated[int, Query(ge=1)] = 100,
) -> dict[str, Any]:
    rows = _model_call(
        "bowling", "get_bowler_quadrants", sort=sort, quadrant=quadrant, bowling_category=bowling_category,
        min_balls=min_balls, limit=limit,
    )
    return {"sort": sort, "quadrant": quadrant, "min_balls": min_balls, "total": len(rows), "bowlers": rows}


@app.get("/api/bowling/player/{player_id}")
def bowling_player(player_id: str) -> dict[str, Any]:
    _require_player(player_id)
    return _model_call("bowling", "get_bowler_profile", player_id)


@app.get("/api/partnerships/left-right")
def partnerships_left_right() -> dict[str, Any]:
    return _model_call("bowling", "get_left_right_summary")


# --------------------------------------------------------------------------- moneyball


@app.get("/api/moneyball/war")
def moneyball_war(
    role: str | None = None,
    nationality: str = "all",
    sort: str = "recent_fair_cr",
    active_since: int | None = 2023,
    min_balls: Annotated[int, Query(ge=0)] = 150,
    limit: Annotated[int, Query(ge=1)] = 100,
    stage: str | None = None,
    max_cr: Annotated[float | None, Query(ge=0, allow_inf_nan=False)] = None,
    archetype: str | None = None,
    tier: str | None = None,
) -> dict[str, Any]:
    nationality = nationality.strip().lower()
    rows = _model_call(
        "moneyball", "get_war_leaderboard", role=role, nationality=nationality, sort=sort,
        active_since=active_since, min_balls=min_balls, limit=limit, stage=stage,
        max_cr=max_cr, archetype=archetype, tier=tier,
    )
    return {"sort": sort, "nationality": nationality, "role": role, "active_since": active_since,
            "total": len(rows), "players": rows}


@app.get("/api/moneyball/twins/{player_id}")
def moneyball_twins(
    player_id: str, limit: Annotated[int, Query(ge=1, le=100)] = 5, cheaper_only: bool = False,
    domestic_only: bool = False,
) -> dict[str, Any]:
    return _model_call(
        "moneyball", "get_statistical_twins", player_id, limit=limit,
        cheaper_only=cheaper_only, domestic_only=domestic_only,
    )


@app.get("/api/moneyball/auction-pool")
def moneyball_auction_pool() -> dict[str, Any]:
    return _model_call("moneyball", "get_auction_pool")


@app.post("/api/moneyball/roster-eval")
def moneyball_roster_eval(req: RosterEvalRequest) -> dict[str, Any]:
    if req.impact_sub_id is not None:
        _require_player(req.impact_sub_id, "impact substitute")
    return _model_call("moneyball", "evaluate_roster", **req.model_dump())


@app.get("/api/moneyball/age-curves")
def moneyball_age_curves() -> dict[str, Any]:
    return _model_call("moneyball", "get_age_curves")


@app.get("/api/moneyball/squads")
def moneyball_squads() -> dict[str, Any]:
    return {"squads": _model_call("moneyball", "get_default_squads")}


@app.post("/api/moneyball/squad-gaps")
def moneyball_squad_gaps(req: SquadGapsRequest) -> dict[str, Any]:
    venue = _require_ground(req.venue_canonical)
    for player_id in dict.fromkeys(req.current_xi_ids):
        _require_player(player_id)
    return _model_call("moneyball", "optimize_squad_gaps", **(req.model_dump() | {"venue_canonical": venue}))


WEB_DIST = REPO_ROOT / "web" / "dist"
if (WEB_DIST / "index.html").exists():
    @app.api_route("/api/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
                   include_in_schema=False)
    def missing_api_route(request: Request) -> None:
        # The catch-all is a full match. Preserve 405 for any registered path
        # that Starlette matched only partially because of the request method.
        for route in app.routes:
            if isinstance(route, APIRoute) and route.matches(request.scope)[0] is Match.PARTIAL:
                raise HTTPException(405, detail="Method Not Allowed", headers={"Allow": ", ".join(sorted(route.methods))})
        raise HTTPException(404, detail="Not Found")

    app.mount("/", StaticFiles(directory=str(WEB_DIST), html=True), name="web")
