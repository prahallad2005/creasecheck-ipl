"""Validated, precomputed default forecasts shared by the API and season model."""

import hashlib
from functools import lru_cache
from pathlib import Path

from api.db import dumps, read_json
from models.player_names import display_name

FILENAME = "season_baselines.json"
SCHEMA_VERSION = 3
DEFAULT_FORECAST = {"n_seasons": 300, "era": "impact_sub", "seed": 42, "overrides": None}


def roster_file_sha256(path: Path) -> str:
    # Normalize newlines so Windows checkouts match the same roster artifact.
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def _version(path: Path) -> tuple[Path, int]:
    return path, path.stat().st_mtime_ns


@lru_cache(maxsize=4)
def _load(artifact: tuple, manifest: tuple, rosters: tuple) -> tuple[dict[str, bytes], dict]:
    try:
        payload = read_json(artifact[0])
        if (type(payload["schema_version"]) is not int or payload["schema_version"] != SCHEMA_VERSION
                or payload["data_through"] != read_json(manifest[0])["last_match_date"]
                or payload["rosters_sha256"] != roster_file_sha256(rosters[0])):
            return {}, {}
        responses = {}
        for season, simulation in payload["simulations"].items():
            if (simulation["squad_season"] != int(season)
                    or any(simulation[key] != DEFAULT_FORECAST[key] for key in ("n_seasons", "era", "seed"))
                    or simulation["overrides_applied"] is not None
                    or not isinstance(simulation["position_probs"], dict)
                    or not isinstance(simulation["bracket_odds"], dict)):
                continue
            for team in simulation["standings"]:
                for row in team["key_xi"]:
                    row["full_name"] = display_name(row["player_id"], row["full_name"])
            responses[season] = dumps(simulation | {"runtime_ms": 0})
        return responses, payload["pair_samples"]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}, {}


def _baselines(model_dir: Path, manifest: Path) -> tuple[dict[str, bytes], dict]:
    try:
        return _load(_version(model_dir / FILENAME), _version(manifest), _version(model_dir / "season_rosters.json"))
    except OSError:
        return {}, {}


def season_baseline_responses(model_dir: Path, manifest: Path) -> dict[str, bytes]:
    return _baselines(model_dir, manifest)[0]


def season_pair_samples(model_dir: Path, manifest: Path, season: str) -> dict:
    return _baselines(model_dir, manifest)[1].get(season, {})
