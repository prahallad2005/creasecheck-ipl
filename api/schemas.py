"""Pydantic request bodies and key response shapes for the CreaseCheck API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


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


class SimulateMatchRequest(BaseModel):
    team1_name: str = Field(min_length=1)
    team1_batters: list[str] = Field(min_length=7, max_length=11)
    team1_bowlers: list[str] = Field(min_length=5, max_length=7)
    team2_name: str = Field(min_length=1)
    team2_batters: list[str] = Field(min_length=7, max_length=11)
    team2_bowlers: list[str] = Field(min_length=5, max_length=7)
    venue_canonical: str = Field(min_length=1)
    era: SimulationEra = "impact_sub"
    n_sims: int = Field(2000, ge=100, le=5000)
    seed: int = Field(42, ge=0)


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
