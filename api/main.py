"""CreaseCheck FastAPI backend (ARCHITECTURE.md Sections 4 and 6C).

Run: ``uv run uvicorn api.main:app --reload --port 8000``
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Annotated, Any, Literal
from urllib.parse import quote, unquote

import duckdb
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, BeforeValidator, ValidationError, ValidatorFunctionWrapHandler, WrapValidator
from starlette.concurrency import run_in_threadpool
from starlette.routing import Match

from models import jev_router, mvp
from models.player_names import display_name

from . import compare as cmp
from . import match_center
from . import queries as q
from . import statsguru
from . import teams as tm
from .batch_claims import fact_check_batch
from .db import DB_PATH, MANIFEST_PATH, METRICS_PATH, MODEL_DIR, DatabaseUnavailable, dumps, query, read_json
from .db import ROOT as REPO_ROOT
from .model_registry import ModelUnavailable, models_ready, registry
from .schemas import (
    BatchFactCheckRequest, EntryPointRequest, FactCheckRequest, ImpactSubRequest, JevStatsguruRequest,
    JevTextRequest, JevTranscriptRequest, PlayerAwareWinProbRequest, RecommendBowlerRequest, RosterEvalRequest,
    SeasonCustomXiOverride, SeasonSaveAdvanceRequest, SeasonSaveFixtureRequest, SeasonSaveInitRequest,
    SimulateInningsRequest, SimulateMatchdayRequest, SimulateMatchRequest, SimulateOverRequest,
    SimulateSeasonRequest, SquadGapsRequest, SquadSeason, WinProbRequest,
    MatchImpact, MvpLeaderboard, WarRoomState,
)
from .search import norm, search as run_search, search_grounds, warm_player_index

log = logging.getLogger("creasecheck.api")


class SafeJSONResponse(JSONResponse):
    """JSON that never contains NaN/Infinity and accepts numpy/pandas values."""

    def render(self, content: Any) -> bytes:
        return dumps(content)


async def _warm_analytics() -> None:
    async def warm(name: str, load, *args) -> None:
        try:
            await run_in_threadpool(load, *args)
        except (DatabaseUnavailable, ModelUnavailable, HTTPException, duckdb.Error, OSError) as exc:
            log.warning("Skipping %s warmup: %s", name, exc)

    async def warm_simulators() -> None:
        await warm("Match Sim", _warm_match_simulator)
        await warm("Season Sim", lambda: registry.get("season").warm_forecasts())

    await asyncio.gather(
        warm("Desk", registry.get, "claims"),
        warm("Compare", cmp.warm_compare),
        warm("Home team", tm.team_detail, "Mumbai Indians"),
        warm("Home replay", _win_curve, "1529281"),
        warm_simulators(),
    )


@asynccontextmanager
async def _lifespan(_: FastAPI):
    registry.precomputed_response("season", "simulate_season")
    analytics = asyncio.create_task(_warm_analytics())
    try:
        await run_in_threadpool(warm_player_index)
    except DatabaseUnavailable as exc:
        log.warning("Skipping search warmup: %s", exc)
    try:
        from models.season_simulator import warm_historical_squads

        await run_in_threadpool(warm_historical_squads, DB_PATH, MODEL_DIR)
    except (DatabaseUnavailable, duckdb.Error, OSError, ValueError) as exc:
        log.warning("Skipping squad warmup: %s", exc)
    try:
        await run_in_threadpool(moneyball_highlights)
    except ModelUnavailable as exc:
        log.warning("Skipping highlights warmup: %s", exc)
    try:
        from models.ball_simulator import _chase_pressure_probabilities, warm_ball_simulator_artifact

        await run_in_threadpool(warm_ball_simulator_artifact, MODEL_DIR)
        await run_in_threadpool(_chase_pressure_probabilities, str(DB_PATH.resolve()))
    except (FileNotFoundError, DatabaseUnavailable, duckdb.Error) as exc:
        log.warning("Skipping simulator warmup: %s", exc)
    await analytics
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
app.add_middleware(GZipMiddleware, minimum_size=1000)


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


def _require_players(players: dict[str, str]) -> None:
    known = {row["player_id"] for row in query("SELECT player_id FROM players WHERE player_id IN (SELECT unnest(?))", [list(players)])}
    for player, label in players.items():
        if player not in known:
            raise HTTPException(404, detail=f"Unknown {label} id '{player}'")


def _canonical_ground(venue: str) -> str | None:
    wanted = norm(venue)
    if not wanted:
        return None
    names = [g["venue_canonical"] for g in q.grounds_list()]
    for name in names:
        if norm(name) == wanted:
            return name
    short = [name for name in names if norm(name.split(",", 1)[0]) == wanted]
    if len(short) == 1:
        return short[0]
    matches = search_grounds(venue, 2)
    return matches[0]["venue_canonical"] if len(matches) == 1 else None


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
) -> Response:
    player_ids = cmp.parse_ids(ids)
    role = role.strip().lower()
    if role not in ("batting", "bowling", "overall"):
        raise HTTPException(400, detail="role must be 'batting', 'bowling' or 'overall'")
    f = _filters(ground=ground, bowling_type=bowling_type, bowling_category=bowling_category, innings=innings,
                 phase=phase, season_from=season_from, season_to=season_to)
    return Response(cmp.compare_response(tuple(player_ids), role, f), media_type="application/json")


@app.get("/api/players/brief")
def player_briefs(ids: Annotated[str, Query(min_length=1, max_length=1200)]) -> dict[str, Any]:
    player_ids = list(dict.fromkeys(pid.strip() for pid in ids.split(",") if pid.strip()))
    if not 1 <= len(player_ids) <= 50:
        raise HTTPException(422, "Choose between 1 and 50 player IDs")
    rows = query("""
        WITH requested AS (SELECT unnest(?::VARCHAR[]) AS player_id),
             bowling AS (
                 SELECT bowler_id AS player_id, count(*) AS recent_bowl_balls
                 FROM deliveries JOIN requested ON bowler_id = requested.player_id
                 WHERE season >= 2023 AND is_legal_ball AND innings IN (1, 2) AND NOT is_super_over
                 GROUP BY bowler_id
             )
        SELECT p.player_id, p.full_name, p.name,
               coalesce(b.recent_bowl_balls, 0) AS recent_bowl_balls,
               coalesce(p.total_balls_bowled, 0) AS career_bowl_balls
        FROM requested JOIN players p USING (player_id) LEFT JOIN bowling b USING (player_id)
    """, [player_ids])
    by_id = {row["player_id"]: row for row in rows}
    for row in rows:
        row["display_name"] = display_name(row["player_id"], row["full_name"], row.pop("name"))
    return {"players": [by_id[pid] for pid in player_ids if pid in by_id]}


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
    vs_bowler_id: str | None = None
    vs_batter_id: str | None = None
    left_arm_spin: bool = False
    decided_only: bool = False
    min_balls: int = 0
    min_innings: int = 0
    min_matches: int = 0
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


@app.get("/api/simulator/squads")
def simulator_squads(season: SquadSeason = "2026") -> Response:
    from models.season_simulator import simulator_squads_response

    try:
        payload = simulator_squads_response(season, DB_PATH, MODEL_DIR)
    except (OSError, ValueError, KeyError) as exc:
        raise ModelUnavailable(f"Could not load season squads: {exc}") from exc
    return Response(payload, media_type="application/json")


@app.post("/api/simulator/match")
def simulator_match(req: SimulateMatchRequest) -> dict[str, Any]:
    return _match_forecast(req.model_dump_json())


@lru_cache(maxsize=8)
def _match_forecast(request_body: str) -> dict[str, Any]:
    req = SimulateMatchRequest.model_validate_json(request_body)
    return _model_call("ball_sim", "simulate_match", **_simulator_match_args(req))


@app.post("/api/simulator/matchday")
def simulator_matchday(req: SimulateMatchdayRequest) -> dict[str, Any]:
    args = _simulator_match_args(req)
    return _model_call("ball_sim", "simulate_matchday", **args, wp_model=registry.get("win_prob"))


def _warm_match_simulator() -> None:
    from models.ball_simulator import SIMULATION_ERAS

    simulator_presets()
    squads = json.loads(simulator_squads("2026").body)["squads"]
    home, away = squads["Mumbai Indians"], squads["Royal Challengers Bengaluru"]
    params = {"venue_canonical": home["venue_canonical"]}
    for side, squad in (("team1", home), ("team2", away)):
        params.update({f"{side}_name": squad["team"], f"{side}_batters": squad["batting_order"],
                       f"{side}_bowlers": squad["bowling_options"][:7]})
    simulator_matchday(SimulateMatchdayRequest(era="all_time", **params))
    for era in SIMULATION_ERAS:
        simulator_match(SimulateMatchRequest(era=era, **params))


def _simulator_match_args(req: SimulateMatchdayRequest) -> dict[str, Any]:
    venue = _require_ground(req.venue_canonical)
    _require_players(dict.fromkeys(req.team1_batters + req.team1_bowlers + req.team2_batters + req.team2_bowlers, "player"))
    args = req.model_dump()
    plans = args.pop("bowling_plan_ids") or {}
    if plans.keys() - {"team1", "team2"}:
        raise HTTPException(400, detail="bowling_plan_ids may contain only team1 and team2")
    return args | {"venue_canonical": venue, "team1_bowling_plan": plans.get("team1"),
                   "team2_bowling_plan": plans.get("team2")}


@app.post("/api/simulator/entry-point")
def simulator_entry_point(req: EntryPointRequest) -> dict[str, Any]:
    venue = _require_ground(req.venue_canonical)
    _require_players(dict.fromkeys(req.opposition_bowler_ids or [], "bowler") | {req.batter_id: "batter"})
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


@app.post("/api/simulator/season-save/init", operation_id="initialize_squad_season_save")
@app.post("/api/simulator/season/save/init")
def simulator_season_save_init(req: SeasonSaveInitRequest) -> dict[str, Any]:
    _validate_season_override(req.overrides)
    return _model_call("season", "init_season_save", **req.model_dump())


@app.post("/api/simulator/season/save/advance")
def simulator_season_save_advance(req: SeasonSaveAdvanceRequest) -> dict[str, Any]:
    if not req.until_user_fixture:
        return _model_call("season", "advance_season_save", req.save, req.count)
    return advance_to_user_fixture(req.save, req.focus_team)


def advance_to_user_fixture(save: dict[str, Any], focus_team: str | None) -> dict[str, Any]:
    model = registry.get("season")
    try:
        cursor = model._save_context(save)._validate_save(save)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    team = focus_team or save.get("user_team")
    if team not in {row["team"] for row in save["standings"]}:
        raise HTTPException(400, "Choose a season team before simulating to its next fixture")
    while cursor < len(save["fixtures"]):
        pending = save["fixtures"][cursor:]
        # Bracket opponents become known after the preceding fixture.
        count = next((i for i, fixture in enumerate(pending)
                      if team in (fixture["home"], fixture["away"]) or not fixture["home"] or not fixture["away"]),
                     len(pending))
        if count == 0:
            if team in (pending[0]["home"], pending[0]["away"]):
                break
            count = 1
        save = _model_call("season", "advance_season_save", save, count)
        cursor = save["next_fixture_index"]
    return save


@app.post("/api/simulator/season/save/fixture")
def simulator_season_save_fixture(req: SeasonSaveFixtureRequest) -> dict[str, Any]:
    return _model_call("season", "replay_save_fixture", **req.model_dump())


# --------------------------------------------------------------------------- teams


@app.get("/api/teams")
def teams() -> dict[str, Any]:
    rows = tm.teams_list()
    return {"total": len(rows), "teams": rows}


def _parse_ipl_season(value: Any, handler: ValidatorFunctionWrapHandler) -> int | Literal["latest"] | None:
    try:
        return handler(value)
    except ValidationError as exc:
        raise HTTPException(400, detail="IPL season must be an integer or 'latest'") from exc


@app.get("/api/teams/power-tiers")
def team_power_tiers(
    era: Literal["impact_sub", "all_time"] = "impact_sub",
    season: Annotated[int | Literal["latest"] | None, Query(), WrapValidator(_parse_ipl_season)] = None,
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


def _both_innings(value: Any) -> Any:
    return None if isinstance(value, str) and value.strip().lower() in ("all", "both", "") else value


@app.get("/api/matchup", include_in_schema=False)
@app.get("/api/matchups")
def matchups_route(
    batter_id: str = Query(..., min_length=1),
    bowler_id: str | None = None,
    bowling_type: str | None = None,
    venue_canonical: str | None = None,
    phase: str | None = None,
    innings: Annotated[int | None, BeforeValidator(_both_innings)] = None,
) -> dict[str, Any]:
    if phase and phase.strip().lower() == "all":
        phase = None
    return matchups(batter_id, bowler_id, bowling_type, venue_canonical, phase, innings, aggregate_context=True)


def matchups(
    batter_id: str, bowler_id: str | None = None, bowling_type: str | None = None,
    venue_canonical: str | None = None, phase: str | None = None, innings: int | None = None,
    *, aggregate_context: bool = False,
) -> dict[str, Any]:
    batter = _require_player(batter_id, "batter")
    bowler = _require_player(bowler_id, "bowler") if bowler_id else None
    f = _filters(bowling_type=bowling_type, phase=phase, innings=innings, ground=venue_canonical)
    if not bowler and not f.bowling_type:
        raise q.BadRequest("pass bowler_id or bowling_type")
    history = q.matchup_history(batter_id, bowler_id, f.bowling_type, f.ground, f.phase, f.innings)
    # The CLI directly calls this function and describes its original defaults.
    model_phase, model_innings = (f.phase, f.innings) if aggregate_context else (f.phase or "Middle", f.innings or 1)
    try:
        prediction = _model_call(
            "matchup", "predict_matchup",
            batter_id=batter_id, bowler_id=bowler_id, bowling_type=None if bowler_id else f.bowling_type,
            venue_canonical=f.ground, phase=model_phase, innings=model_innings,
        )
        model_status = "ok"
        model_error = None
    except ModelUnavailable as exc:
        prediction, model_status, model_error = None, "unavailable", str(exc)
    if prediction is None:
        hist = history["in_context"]
        prediction = {
            "batter": {key: batter[key] for key in ("player_id", "full_name", "display_name", "batting_hand")},
            "opponent": (
                {"type": "bowler", "id": bowler_id, "label": bowler["full_name"], "display_name": bowler["display_name"],
                 "bowling_type": bowler["bowling_type"]}
                if bowler else {"type": "bowling_type", "id": f.bowling_type, "label": f.bowling_type or "All bowling",
                                "display_name": f.bowling_type, "bowling_type": f.bowling_type}
            ),
            "context": {"venue_canonical": f.ground, "phase": model_phase, "innings": model_innings},
            "historical": {k: hist.get(k) for k in ("balls", "runs", "dismissals", "strike_rate", "average", "dot_pct", "boundary_pct")},
            "predicted": None,
            "league_baseline": q.league_batting_baseline(),
        }
    return {
        **prediction,
        "model_status": model_status,
        "model_error": model_error,
        "observed_filtered": history["in_context"],
        "observed_career": history["overall"],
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
    return _model_call("claims", "verify_claim", req.claim, min_balls=req.min_balls)


@app.post("/api/fact-check/batch")
def fact_check_batch_route(req: BatchFactCheckRequest) -> Any:
    verifier = registry.get("claims")
    # Direct call, not _model_call: a ValueError on one sentence marks it untested
    # inside fact_check_batch instead of failing the whole passage with a 400.
    return fact_check_batch(req.text, lambda text: registry.call("claims", "verify_claim", text),
                            is_claim=verifier.can_verify)


@app.get("/api/fact-check/featured")
def fact_check_featured() -> Any:
    payload = registry.precomputed_response("claims", "get_featured_claims")
    if payload is None:
        return _model_call("claims", "get_featured_claims")
    return Response(payload, media_type="application/json")


@app.post("/api/jev/route")
def jev_route(req: JevTextRequest) -> dict[str, Any]:
    from models.leaderboard_qa import parse_open_question

    route = jev_router.route_command(req.text, req.context)
    if route["route_tab"] != "fact-check" or route["summary"] == "Unable to test":
        return route
    try:
        verifier = registry.get("claims")
    except ModelUnavailable:
        return route
    claim = route["route_query"].get("claim")
    if not claim:
        return route
    parsed = parse_open_question(claim, verifier) or verifier.parse(claim)
    if problem := parsed.get("unsupported_filter"):
        return jev_router.archive_refusal(req.text, problem, route["entities"], route["decision"])
    if parsed.get("untestable"):
        return jev_router.archive_refusal(req.text, None, route["entities"], route["decision"])
    return route


@app.post("/api/jev/statsguru")
def jev_statsguru(req: JevStatsguruRequest) -> dict[str, Any]:
    return jev_router.compile_statsguru_query(req.text, req.filters)


@app.post("/api/jev/scenario")
def jev_scenario(req: JevTextRequest) -> dict[str, Any]:
    return jev_router.parse_scenario(req.text, req.context)


@app.post("/api/jev/triage-transcript")
def jev_triage_transcript(req: JevTranscriptRequest) -> dict[str, Any]:
    try:
        verifier = registry.get("claims")
    except ModelUnavailable:
        verifier = None
    return jev_router.triage_transcript_with_jev(req.lines, is_claim=verifier.can_verify if verifier else None)


# --------------------------------------------------------------------------- matches & win probability


@app.get("/api/matches")
def matches(
    season: int | None = None,
    season_from: int | None = None,
    season_to: int | None = None,
    team: str | None = None,
    opponent: str | None = None,
    ground: str | None = None,
    stage: str | None = None,
    search: str | None = None,
    limit: int = 40,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    return match_center.archive(season=season, season_from=season_from, season_to=season_to, team=team,
                                opponent=opponent, ground=ground, stage=stage, search=search, limit=limit, offset=offset)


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


@app.get("/api/matches/{match_id}/war-room-state", response_model=WarRoomState)
def match_war_room_state(match_id: str, innings: int = Query(..., ge=1, le=2),
                         over: int = Query(..., ge=1, le=20)) -> dict[str, Any]:
    state = match_center.war_room_state(match_id, innings, over)
    if state is None:
        raise HTTPException(404, detail=f"Match '{match_id}' has no regulation innings {innings}, over {over}")
    return state


@app.get("/api/matches/{match_id}/win-curve")
def win_curve(match_id: str) -> Any:
    return _win_curve(match_id)


@lru_cache(maxsize=64)
def _win_curve(match_id: str) -> Any:
    if not q.match_exists(match_id):
        raise HTTPException(404, detail=f"Unknown match id '{match_id}'")
    curve = _model_call("win_prob", "predict_match_curve", str(DB_PATH), match_id)
    if isinstance(curve, dict):
        curve.setdefault("match_id", match_id)
    return curve


@app.get("/api/matches/{match_id}/impact", response_model=MatchImpact)
def match_impact(match_id: str) -> dict[str, Any]:
    rows = query("""
        SELECT match_id, season, team1, team2, winner, player_of_match FROM matches WHERE match_id = ?
    """, [match_id])
    if not rows:
        raise HTTPException(404, detail=f"Unknown match id '{match_id}'")
    impact = _mvp_model()
    dismissed = None
    if "out" not in impact.t["impact_match_phase"]:
        # Older impact bundles took outs from faced deliveries and missed some non-striker run-outs.
        dismissed = {r["player_out_id"] for r in query("""
            SELECT DISTINCT player_out_id FROM deliveries
            WHERE match_id = ? AND innings IN (1, 2) AND NOT is_super_over
              AND player_out_id IS NOT NULL AND wicket_kind NOT IN ('retired hurt', 'retired not out')
        """, [match_id])}
    return impact.mvp.match(rows[0], impact.players, dismissed)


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
    players = [req.striker_id, req.non_striker_id, req.next_bowler_id, *(req.remaining_batter_ids or []),
               *(req.remaining_bowler_ids or []), *(req.bowler_overs_left or {})]
    _require_players(dict.fromkeys((pid for pid in players if pid is not None), "player"))
    return _model_call("player_wp", "predict_state_player_aware", **(req.model_dump() | {"venue_canonical": venue}))


@app.get("/api/models/metrics")
def model_metrics() -> Any:
    if not METRICS_PATH.exists():
        raise ModelUnavailable(f"{METRICS_PATH} not found. Train models with `uv run python -m models.train_all`.")
    return read_json(METRICS_PATH)


# --------------------------------------------------------------------------- impact & tactics

IMPACT_SORTS = {"total_wpa", "clutch_wpa", "raa", "true_sr_delta", "true_econ_delta", "impact_rating"}


def _mvp_model():
    impact = registry.get("impact")
    if not impact.mvp.available:
        raise ModelUnavailable("MVP data is unavailable. Train impact with `uv run python -m models.impact_model`.")
    return impact


@app.get("/api/impact/mvp", response_model=MvpLeaderboard)
def impact_mvp(
    season: int | None = None,
    season_from: int | None = None,
    season_to: int | None = None,
    phase: str | None = None,
    min_matches: int | None = Query(None, ge=1, le=2000),
    sort: str = "mvp_points",
    limit: int = Query(50, ge=1, le=500),
    player_id: str | None = None,
) -> dict[str, Any]:
    if season is not None and (season_from is not None or season_to is not None):
        raise HTTPException(400, detail="Choose either season or a season range")
    f = _filters(season_from=season if season is not None else season_from,
                 season_to=season if season is not None else season_to, phase=phase)
    sort = sort.strip().lower()
    if sort not in mvp.SORTS:
        raise HTTPException(400, detail=f"Unknown sort '{sort}'. Expected one of: {', '.join(mvp.SORTS)}")
    model = _mvp_model().mvp
    lo, hi = model.bounds(f.season_from, f.season_to)
    if lo > hi:
        raise HTTPException(400, detail="season_from must be <= season_to")
    result = model.leaderboard(lo, hi, f.phase, min_matches or mvp.min_mvp_matches(lo, hi), sort, limit, player_id)
    if result["spotlight_match_id"]:
        finish = query("""
            SELECT runs_batter FROM (
                SELECT batter_id, runs_batter, target_runs, team_runs_before, balls_remaining_before, is_legal_ball
                FROM deliveries WHERE match_id = ? AND innings = 2 AND NOT is_super_over
                ORDER BY over_num DESC, ball_in_over DESC LIMIT 1
            )
            WHERE batter_id = ? AND is_legal_ball AND balls_remaining_before = 1
              AND target_runs - team_runs_before BETWEEN 1 AND runs_batter
        """, [result["spotlight_match_id"], result["leader"]["player_id"]])
        if finish:
            result["spotlight_finish_runs"] = finish[0]["runs_batter"]
    return result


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
    bowlers = [pid for pid in req.bowler_ids if pid != req.last_bowler_id
               and (req.bowler_overs_left is None or req.bowler_overs_left.get(pid, 0) > 0)]
    if not bowlers:
        raise HTTPException(400, detail="No eligible next-over bowlers")
    for b in bowlers:
        _require_player(b, "bowler")
    venue = _require_ground(req.venue_canonical)
    return _model_call(
        "impact", "recommend_bowlers",
        matchup_model=registry.get("matchup"),
        win_prob_model=registry.get("win_prob"),
        striker_id=req.striker_id,
        non_striker_id=req.non_striker_id,
        bowler_ids=bowlers,
        venue_canonical=venue,
        innings=req.innings,
        over=req.over,
        runs=req.runs,
        wickets=req.wickets,
        target=req.target,
    )


@app.post("/api/tactics/simulate-over")
def simulate_tactical_over(req: SimulateOverRequest) -> dict[str, Any]:
    return _model_call("ball_sim", "simulate_over", **(req.model_dump() | {
        "venue_canonical": _require_ground(req.venue_canonical),
    }))


@app.post("/api/tactics/simulate-innings")
def simulate_tactical_innings(req: SimulateInningsRequest) -> dict[str, Any]:
    return _model_call("ball_sim", "simulate_innings", **(req.model_dump() | {
        "venue_canonical": _require_ground(req.venue_canonical),
    }))


@app.get("/api/tactics/impact-sub/history")
def impact_sub_history() -> list[dict[str, Any]]:
    return _model_call("season", "get_impact_sub_history")


@app.post("/api/tactics/impact-sub")
def impact_sub(req: ImpactSubRequest) -> dict[str, Any]:
    venue = _require_ground(req.venue_canonical)
    players = [*req.batting_team_batters, *req.bowling_team_bowlers, *(req.bowling_team_xi or [])]
    players.extend(pid for pid in (req.batting_captain_id, req.bowling_captain_id) if pid is not None)
    for player_id in dict.fromkeys(players):
        _require_player(player_id)
    candidate_lists = req.candidate_lists()
    requested = {pid for ids in candidate_lists.values() for pid in ids}
    known = {pid for pid in requested if pid.startswith("ipl2027:") or q.player_meta(pid) is not None}
    if not known:
        raise HTTPException(404, detail="No known Impact Sub candidates")
    candidates = {field: [pid for pid in ids if pid in known] for field, ids in candidate_lists.items()}
    return _model_call("season", "recommend_impact_sub", **(req.model_dump() | {
        "venue_canonical": venue,
    } | candidates))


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


@app.get("/api/moneyball/highlights")
def moneyball_highlights() -> dict[str, Any]:
    from models.ipl_moneyball import war_highlights

    try:
        return war_highlights(MODEL_DIR)
    except FileNotFoundError as exc:
        raise ModelUnavailable("Moneyball WAR is unavailable. Train with `uv run python -m models.ipl_moneyball`.") from exc


@app.get("/api/moneyball/twins/{player_id}")
def moneyball_twins(
    player_id: str, limit: Annotated[int, Query(ge=1, le=100)] = 5, cheaper_only: bool = False,
    domestic_only: bool = False, max_cr: Annotated[float | None, Query(ge=0, allow_inf_nan=False)] = None,
) -> dict[str, Any]:
    return _model_call(
        "moneyball", "get_statistical_twins", player_id, limit=limit,
        cheaper_only=cheaper_only, domestic_only=domestic_only, max_cr=max_cr,
    )


@app.get("/api/moneyball/auction-pool")
def moneyball_auction_pool() -> dict[str, Any]:
    return _model_call("moneyball", "get_auction_pool")


@app.post("/api/moneyball/roster-eval")
def moneyball_roster_eval(req: RosterEvalRequest) -> dict[str, Any]:
    if req.impact_sub_id is not None:
        _require_player(req.impact_sub_id, "impact substitute")
    return _model_call("moneyball", "evaluate_roster", **req.model_dump(), baseline_xis=registry.season_baseline_xis())


@app.get("/api/moneyball/age-curves")
def moneyball_age_curves() -> dict[str, Any]:
    return _model_call("moneyball", "get_age_curves")


@app.get("/api/moneyball/squads")
async def moneyball_squads() -> Response:
    """Return the serialized roster cache without rebuilding or encoding it on each request."""
    content = registry.cached_squads_response
    if content is None:
        content = await run_in_threadpool(registry.moneyball_squads_response)
    return Response(content, media_type="application/json")


@app.post("/api/moneyball/squad-gaps")
def moneyball_squad_gaps(req: SquadGapsRequest) -> dict[str, Any]:
    venue = _require_ground(req.venue_canonical)
    for player_id in dict.fromkeys(req.current_xi_ids):
        _require_player(player_id)
    return _model_call("moneyball", "optimize_squad_gaps", **(req.model_dump() | {"venue_canonical": venue}))


def _spa_redirect(request: Request) -> RedirectResponse:
    path = quote(request.url.path, safe="/")
    query = request.url.query
    return RedirectResponse(f"/#{path}" + (f"?{query}" if query else ""), status_code=307)


for _spa_route in (
    "/fact-check", "/compare", "/simulator", "/war-room", "/matches", "/matches/{rest:path}",
    "/teams", "/teams/{rest:path}", "/players", "/players/{rest:path}", "/grounds", "/grounds/{rest:path}",
    "/statsguru", "/matchups", "/lab", "/win-prob",
):
    app.add_api_route(_spa_route, _spa_redirect, methods=["GET", "HEAD"], include_in_schema=False)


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
