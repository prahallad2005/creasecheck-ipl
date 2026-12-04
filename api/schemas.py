"""Pydantic request bodies and key response shapes for the CreaseCheck API."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ImpactPhase = Literal["Powerplay", "Middle", "Death"]
ImpactRole = Literal["Batter", "Bowler", "All-rounder"]


class MvpFormula(BaseModel):
    summary: str
    description: str
    bat_weight_wpa: int
    bowl_weight_wpa: int
    clutch_weight_wpa: int


class MvpPoints(BaseModel):
    bat_pts: float
    bowl_pts: float
    clutch_pts: float
    mvp_points: float


class MvpValue(MvpPoints):
    bat_raa: float
    bowl_raa: float
    total_raa: float
    total_wpa: float
    clutch_wpa: float


class MvpPlayer(MvpValue):
    rank: int
    player_id: str
    display_name: str
    full_name: str
    role_tag: ImpactRole
    matches: int
    bat_balls: int
    runs: int
    bowl_balls: int
    wickets: int
    bat_wpa: float
    bowl_wpa: float
    mvp_per_match: float
    is_season_mvp: bool


class MvpLeaderboard(BaseModel):
    season_from: int
    season_to: int
    phase: ImpactPhase | None
    min_matches: int
    formula: MvpFormula
    leader: MvpPlayer | None
    spotlight_match_id: str | None = None
    spotlight_finish_runs: int | None = None
    selected_player: MvpPlayer | None = None
    players: list[MvpPlayer]


class MatchPhaseImpact(MvpPoints):
    phase: ImpactPhase
    raa: float
    wpa: float


class MatchImpactPlayer(MvpValue):
    rank: int
    player_id: str
    display_name: str
    team: str
    team_won: bool
    role_in_match: ImpactRole
    bat_summary: str | None
    bowl_summary: str | None
    phases: list[MatchPhaseImpact]


class MatchImpactPerformance(BaseModel):
    player_id: str
    display_name: str
    team: str
    summary: str
    raa: float
    wpa: float
    mvp_points: float


class MatchImpact(BaseModel):
    match_id: str
    season: int
    team1: str
    team2: str
    winner: str | None
    player_of_match: str | None
    wpa_scored: bool
    formula: MvpFormula
    top_batter: MatchImpactPerformance | None
    top_bowler: MatchImpactPerformance | None
    headline_insight: str
    players: list[MatchImpactPlayer]


class FactCheckRequest(BaseModel):
    claim: str = Field(..., min_length=3, max_length=500, description="Commentator claim in plain English")
    min_balls: int | None = Field(None, ge=1, le=100_000)

    @field_validator("claim")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 3:
            raise ValueError("claim must contain at least 3 non-space characters")
        return v


class WarRoomBowler(BaseModel):
    player_id: str
    legal_balls_used: int
    overs_left: int
    eligible_this_over: bool
    ineligible_reason: str | None


class WarRoomPlayer(BaseModel):
    display_name: str


class WarRoomState(BaseModel):
    match_id: str
    innings: Literal[1, 2]
    over: int
    over_start: int
    runs: int
    wickets: int
    target: int | None
    legal_balls_bowled: int
    legal_balls_remaining: int
    venue_canonical: str
    season: int
    date: str
    batting_team: str
    bowling_team: str
    real_result_summary: str
    striker_id: str
    non_striker_id: str
    dismissed_ids: list[str]
    batting_xi: list[str]
    batting_match_player_ids: list[str]
    bowling_xi: list[str]
    available_batter_ids: list[str]
    previous_over_bowler_id: str | None
    actual_over_bowler_id: str
    bowlers: list[WarRoomBowler]
    players: dict[str, WarRoomPlayer]
    simulation_supported: bool
    simulation_unavailable_reason: str | None


class BatchFactCheckRequest(BaseModel):
    text: str = Field(..., min_length=5, max_length=4000, description="Commentary passage, bullet list or transcript")

    @field_validator("text")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 5:
            raise ValueError("text must contain at least 5 non-space characters")
        return v


class JevTextRequest(BaseModel):
    text: str
    context: dict[str, Any] | None = None


class JevStatsguruRequest(BaseModel):
    text: str
    filters: dict[str, Any] | None = None


class JevTranscriptRequest(BaseModel):
    lines: list[str] = Field(max_length=20)


class WinProbRequest(BaseModel):
    innings: Literal[1, 2]
    over: float = Field(..., ge=0, le=20, description="Overs completed, e.g. 14.3")
    runs: int = Field(..., ge=0, le=400)
    wickets: int = Field(..., ge=0, le=10)
    venue_canonical: str = Field(..., min_length=1)
    target: int | None = Field(None, ge=1, le=400)

    @model_validator(mode="after")
    def _target_for_chase(self) -> "WinProbRequest":
        if self.innings == 2 and self.target is None:
            raise ValueError("target is required when innings is 2")
        if self.innings == 1:
            self.target = None
        balls = round((self.over - int(self.over)) * 10)
        if balls > 5:
            raise ValueError("over uses cricket notation: the part after the decimal is balls (0-5)")
        return self


class RecommendBowlerRequest(BaseModel):
    striker_id: str = Field(..., min_length=1)
    non_striker_id: str | None = None
    bowler_ids: list[str] = Field(..., min_length=1, max_length=11)
    venue_canonical: str = Field(..., min_length=1)
    innings: Literal[1, 2]
    over: float = Field(..., ge=0, le=20)
    runs: int = Field(..., ge=0, le=400)
    wickets: int = Field(..., ge=0, le=9)
    target: int | None = Field(None, ge=1, le=400)
    bowler_overs_left: dict[str, Annotated[int, Field(ge=0, le=4)]] | None = None
    last_bowler_id: str | None = None

    @model_validator(mode="after")
    def _check(self) -> "RecommendBowlerRequest":
        if self.innings == 2 and self.target is None:
            raise ValueError("target is required when innings is 2")
        if self.innings == 1:
            self.target = None
        self.bowler_ids = list(dict.fromkeys(b for b in self.bowler_ids if b))
        if not self.bowler_ids:
            raise ValueError("bowler_ids must contain at least one bowler")
        return self


SimulationEra = Literal["impact_sub", "pre_impact_sub", "all_time"]
SquadSeason = Annotated[str, Field(pattern=r"^(200[89]|201[0-9]|202[0-7])$")]


class LiveStateRequest(BaseModel):
    innings: Literal[1, 2]
    over: float = Field(ge=0, le=20, description="Overs completed, e.g. 14.3")
    runs: int = Field(ge=0)
    wickets: int = Field(ge=0, le=10)
    venue_canonical: str = Field(min_length=1)
    target: int | None = Field(None, ge=1)

    @field_validator("over")
    @classmethod
    def _validate_over(cls, over: float) -> float:
        tenths = round(over * 10)
        if abs(over * 10 - tenths) > 1e-9 or tenths % 10 > 5:
            raise ValueError("over uses cricket notation: the part after the decimal is balls (0-5)")
        return over


class PlayerAwareWinProbRequest(LiveStateRequest):
    striker_id: str | None = None
    non_striker_id: str | None = None
    remaining_batter_ids: list[str] | None = None
    remaining_bowler_ids: list[str] | None = None
    bowler_overs_left: dict[str, Annotated[int, Field(ge=0, le=4)]] | None = None
    next_bowler_id: str | None = None


class ScenarioRequest(LiveStateRequest):
    era: SimulationEra = "impact_sub"
    striker_id: str = Field(min_length=1)
    non_striker_id: str = Field(min_length=1)
    next_batter_ids: list[str] = Field(default_factory=list, max_length=9)
    allow_shared_players: bool = False
    n_sims: int = Field(500, ge=1, le=2000)
    seed: int | None = Field(None, ge=0)

    @model_validator(mode="after")
    def _scenario_target(self) -> "ScenarioRequest":
        if self.innings == 2 and self.target is None:
            raise ValueError("target is required when innings is 2")
        return self


class SimulateOverRequest(ScenarioRequest):
    bowler_id: str = Field(min_length=1)


class BowlerQuota(BaseModel):
    player_id: str = Field(min_length=1)
    overs_left: int = Field(ge=0, le=4)


class SimulateInningsRequest(ScenarioRequest):
    bowler_quotas: list[BowlerQuota] = Field(max_length=11)
    next_bowler_id: str | None = None
    last_bowler_id: str | None = None


class SquadGapsRequest(BaseModel):
    team_name: str = Field(min_length=1)
    current_xi_ids: list[str] = Field(min_length=7, max_length=15)
    venue_canonical: str = Field(min_length=1)
    budget_cr: float = Field(25.0, ge=0, allow_inf_nan=False)
    max_overseas_add: int = Field(2, ge=0)
    role_filter: str | None = None
    limit: int = Field(15, ge=1)


class RosterReplacementConstraints(BaseModel):
    remove_player_id: str | None = None
    max_cr: float | None = Field(None, ge=0, allow_inf_nan=False)
    nationality: Literal["india", "overseas"] | None = None
    role: Literal["Batter", "Bowler", "All-Rounder"] | None = None
    specialty: Literal["powerplay", "middle", "death"] | None = None
    lens: Literal["1yr", "3yr"] = "3yr"


class RosterEvalRequest(BaseModel):
    team_name: str = Field(min_length=1)
    xi_ids: list[str] = Field(min_length=1, max_length=11)
    venue_canonical: str = Field(min_length=1)
    cap_cr: float = Field(120.0, ge=0, allow_inf_nan=False)
    swap_slot_player_id: str | None = None
    impact_sub_id: str | None = None
    replacement: RosterReplacementConstraints | None = None
    limit: int = Field(8, ge=1, le=1000)

    @field_validator("xi_ids")
    @classmethod
    def distinct_players(cls, ids: list[str]) -> list[str]:
        if len(ids) != len(set(ids)):
            raise ValueError("xi_ids must be distinct")
        return ids

    @model_validator(mode="after")
    def minimum_xi_for_evaluation(self) -> RosterEvalRequest:
        if len(self.xi_ids) < 7 and (
            self.replacement is None or self.replacement.remove_player_id not in self.xi_ids
        ):
            raise ValueError("Supply at least seven XI players for an untargeted evaluation")
        return self


class ImpactSubRequest(LiveStateRequest):
    batting_team_batters: list[str] = Field(min_length=7, max_length=11)
    bowling_team_bowlers: list[str] = Field(min_length=5, max_length=11)
    bowling_team_xi: list[str] | None = Field(default=None, min_length=7, max_length=15)
    allow_shared_players: bool = False
    batting_captain_id: str | None = None
    bowling_captain_id: str | None = None
    sub_candidates: list[str] | None = Field(default=None, min_length=1, max_length=15)
    batting_sub_candidates: list[str] | None = Field(default=None, max_length=15)
    bowling_sub_candidates: list[str] | None = Field(default=None, max_length=15)
    side: Literal["batting", "bowling", "auto"] = "auto"
    era: SimulationEra = "impact_sub"
    n_sims: int = Field(600, ge=100, le=2000)
    seed: int = Field(42, ge=0)

    def candidate_lists(self) -> dict[str, list[str]]:
        if self.batting_sub_candidates is None and self.bowling_sub_candidates is None:
            return {"sub_candidates": self.sub_candidates or []}
        return {
            field: candidates or []
            for side, field, candidates in (
                ("batting", "batting_sub_candidates", self.batting_sub_candidates),
                ("bowling", "bowling_sub_candidates", self.bowling_sub_candidates),
            )
            if self.side in ("auto", side)
        }

    @model_validator(mode="after")
    def require_candidates(self) -> ImpactSubRequest:
        if not any(self.candidate_lists().values()):
            raise ValueError("Supply at least one Impact Sub candidate for the selected side")
        return self


class SeasonReplacementOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team: str = Field(min_length=1)
    remove_player_id: str = Field(min_length=1)
    replacement_player_id: str | None = None


class SeasonCustomXiOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team: str = Field(min_length=1)
    custom_xi_ids: list[str]


class SeasonSquadRequest(BaseModel):
    era: SimulationEra = "impact_sub"
    overrides: SeasonCustomXiOverride | SeasonReplacementOverride | None = None
    squad_season: SquadSeason = "2026"

    @model_validator(mode="after")
    def _resolve_handoff_season(self) -> "SeasonSquadRequest":
        if "squad_season" not in self.model_fields_set and isinstance(self.overrides, SeasonCustomXiOverride):
            self.squad_season = "2027"
        return self


class SimulateSeasonRequest(SeasonSquadRequest):
    n_seasons: int = Field(300, ge=100, le=2000)
    seed: int = Field(42, ge=0)


class SeasonSaveInitRequest(SeasonSquadRequest):
    seed: int = Field(2026, ge=0)
    user_team: str | None = Field(None, min_length=1)


class SeasonSaveAdvanceRequest(BaseModel):
    save: dict[str, Any]
    count: int = Field(1, ge=1, le=76)
    until_user_fixture: bool = False
    focus_team: str | None = None


class SeasonSaveFixtureRequest(BaseModel):
    save: dict[str, Any]
    fixture_index: int = Field(ge=0, lt=76)


class SimulateMatchdayRequest(BaseModel):
    team1_name: str = Field(min_length=1)
    team1_batters: list[str] = Field(min_length=7, max_length=11)
    team1_bowlers: list[str] = Field(min_length=5, max_length=7)
    team2_name: str = Field(min_length=1)
    team2_batters: list[str] = Field(min_length=7, max_length=11)
    team2_bowlers: list[str] = Field(min_length=5, max_length=7)
    venue_canonical: str = Field(min_length=1)
    era: SimulationEra = "impact_sub"
    seed: int = Field(42, ge=0)
    batting_first: Literal["team1", "team2", "random"] = "team1"
    bowling_plan_ids: dict[str, list[str]] | None = None


class SimulateMatchRequest(SimulateMatchdayRequest):
    n_sims: int = Field(2000, ge=100, le=5000)


class EntryPointRequest(BaseModel):
    batter_id: str = Field(min_length=1)
    venue_canonical: str = Field(min_length=1)
    opposition_bowler_ids: list[str] | None = Field(None, max_length=11)
    innings: Literal[1, 2] = 1
    era: SimulationEra = "impact_sub"
    n_sims: int = Field(400, ge=100, le=3000)
    seed: int = Field(42, ge=0)


# --------------------------------------------------------------------------- responses


class HealthResponse(BaseModel):
    status: str
    manifest: dict[str, Any] | None
    models_ready: bool
    jev_enabled: bool


class MetaFilters(BaseModel):
    grounds: list[str]
    bowling_types: list[str]
    bowling_categories: list[str]
    phases: list[str]
    seasons: list[int]
    teams: list[str]


class SearchPlayer(BaseModel):
    player_id: str
    full_name: str
    name: str
    batting_hand: str | None
    bowling_type: str | None
    bowling_category: str | None
    total_runs: int | None
    total_wickets: int | None
    matches_played: int | None


class SearchGround(BaseModel):
    venue_canonical: str
    city: str | None
    matches: int


class SearchResponse(BaseModel):
    players: list[SearchPlayer]
    grounds: list[SearchGround]
    teams: list[str]
