"""Pydantic request bodies and key response shapes for the CreaseCheck API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class FactCheckRequest(BaseModel):
    claim: str = Field(..., min_length=3, max_length=500, description="Commentator claim in plain English")

    @field_validator("claim")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 3:
            raise ValueError("claim must contain at least 3 non-space characters")
        return v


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


class SquadGapsRequest(BaseModel):
    team_name: str = Field(min_length=1)
    current_xi_ids: list[str] = Field(min_length=7, max_length=15)
    venue_canonical: str = Field(min_length=1)
    budget_cr: float = Field(25.0, ge=0, allow_inf_nan=False)
    max_overseas_add: int = Field(2, ge=0)
    role_filter: str | None = None
    limit: int = Field(15, ge=1)


class RosterEvalRequest(BaseModel):
    team_name: str = Field(min_length=1)
    xi_ids: list[str] = Field(min_length=7, max_length=11)
    venue_canonical: str = Field(min_length=1)
    cap_cr: float = Field(120.0, ge=0, allow_inf_nan=False)
    swap_slot_player_id: str | None = None
    impact_sub_id: str | None = None
    limit: int = Field(8, ge=1, le=100)

    @field_validator("xi_ids")
    @classmethod
    def distinct_players(cls, ids: list[str]) -> list[str]:
        if len(ids) != len(set(ids)):
            raise ValueError("xi_ids must be distinct")
        return ids


class ImpactSubRequest(LiveStateRequest):
    batting_team_batters: list[str] = Field(min_length=7, max_length=11)
    bowling_team_bowlers: list[str] = Field(min_length=5, max_length=11)
    sub_candidates: list[str] = Field(min_length=1, max_length=8)
    side: Literal["batting", "bowling", "auto"] = "auto"
    era: SimulationEra = "impact_sub"
    n_sims: int = Field(600, ge=100, le=2000)
    seed: int = Field(42, ge=0)


class SeasonReplacementOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team: str = Field(min_length=1)
    remove_player_id: str = Field(min_length=1)
    replacement_player_id: str | None = None


class SeasonCustomXiOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team: str = Field(min_length=1)
    custom_xi_ids: list[str]


class SimulateSeasonRequest(BaseModel):
    n_seasons: int = Field(300, ge=100, le=2000)
    era: SimulationEra = "impact_sub"
    seed: int = Field(42, ge=0)
    overrides: SeasonCustomXiOverride | SeasonReplacementOverride | None = None


class SeasonSaveInitRequest(BaseModel):
    seed: int = Field(2026, ge=0)
    era: SimulationEra = "impact_sub"
    overrides: SeasonCustomXiOverride | SeasonReplacementOverride | None = None
    user_team: str | None = Field(None, min_length=1)


class SeasonSaveAdvanceRequest(BaseModel):
    save: dict[str, Any]
    count: int = Field(1, ge=1, le=74)


class SeasonSaveFixtureRequest(BaseModel):
    save: dict[str, Any]
    fixture_index: int = Field(ge=0, lt=74)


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
    n_sims: int = Field(1000, ge=100, le=3000)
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
