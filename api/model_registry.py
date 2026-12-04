"""Lazy loading of the `models/` package so the API starts before models exist.

`models/` is trained separately (`uv run python -m models.train_all`). Each
model class is imported and loaded on first use. The registry caches successful
loads and retries failures after a short cooldown so a server started before
training picks the artifacts up once `data/models/` appears.
Calls into a model are serialized per model, because the model classes may
hold a DuckDB connection or a sklearn object that isn't safe to share across
FastAPI's worker threads.
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import json
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from models.claim_verifier import FEATURED_SCHEMA_VERSION
from models.player_names import display_name
from models.season_baselines import DEFAULT_FORECAST, roster_file_sha256, season_baseline_responses

from .db import DB_PATH, MANIFEST_PATH, METRICS_PATH, MODEL_DIR, dumps, read_json

RETRY_SECONDS = 20.0

SPECS: dict[str, tuple[str, str]] = {
    "win_prob": ("models.win_probability", "WinProbabilityModel"),
    "matchup": ("models.matchup_model", "MatchupPredictor"),
    "claims": ("models.claim_verifier", "ClaimVerifier"),
    "impact": ("models.impact_model", "ImpactModel"),
    "ball_sim": ("models.ball_simulator", "BallSimulatorModel"),
    "player_wp": ("models.player_aware_wp", "PlayerAwareWinProbModel"),
    "bowling": ("models.bowling_analytics", "BowlingAnalyticsModel"),
    "moneyball": ("models.ipl_moneyball", "IPLMoneyballModel"),
    "season": ("models.season_simulator", "SeasonAndImpactSubModel"),
}

TRAIN_HINT = "Train them with `uv run python -m models.train_all`."


class ModelUnavailable(RuntimeError):
    """The requested model is not trained or failed to load (HTTP 503)."""


def models_ready() -> bool:
    return (
        METRICS_PATH.exists()
        and (MODEL_DIR / "win_probability.joblib").exists()
        and (MODEL_DIR / "matchup_model.joblib").exists()
        and importlib.util.find_spec("models") is not None
    )


def _file_version(path: Path) -> tuple[Path, int]:
    return path, path.stat().st_mtime_ns


@lru_cache(maxsize=8)
def _validated_artifact_response(
    artifact: tuple[Path, int], manifest: tuple[Path, int], rosters: tuple[Path, int], *, featured: bool,
) -> bytes | None:
    try:
        payload = read_json(artifact[0])
        data_through = read_json(manifest[0])["last_match_date"]
        if type(payload["schema_version"]) is not int or payload["schema_version"] != (FEATURED_SCHEMA_VERSION if featured else 3):
            return None
        if payload["data_through"] != data_through:
            return None
        rosters_sha256 = roster_file_sha256(rosters[0])
        if payload["rosters_sha256"] != rosters_sha256:
            return None
        if featured:
            claims = payload["claims"]
            if isinstance(claims, list) and len(claims) == 12:
                return dumps(claims)
        else:
            simulation = payload["simulation"]
            if (isinstance(simulation, dict) and simulation.get("squad_season") == 2026
                    and isinstance(simulation.get("position_probs"), dict)
                    and isinstance(simulation.get("bracket_odds"), dict)):
                for team in simulation.get("standings", []):
                    for row in team.get("key_xi", []):
                        row["full_name"] = display_name(row["player_id"], row["full_name"])
                return dumps(simulation)
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return None


class ModelRegistry:
    def __init__(self) -> None:
        self._instances: dict[str, Any] = {}
        self._errors: dict[str, tuple[float, str]] = {}
        self._squads_response: bytes | None = None
        self._load_lock = threading.RLock()
        self._call_locks = {name: threading.RLock() for name in SPECS}

    def get(self, name: str) -> Any:
        inst = self._instances.get(name)
        if inst is not None:
            return inst
        with self._load_lock:
            inst = self._instances.get(name)
            if inst is not None:
                return inst
            failed = self._errors.get(name)
            if failed and time.monotonic() - failed[0] < RETRY_SECONDS:
                raise ModelUnavailable(failed[1])
            try:
                inst = self._load(name)
            except ModelUnavailable as exc:
                self._errors[name] = (time.monotonic(), str(exc))
                raise
            except Exception as exc:  # noqa: BLE001 - surface any load failure as 503
                msg = f"Could not load {SPECS[name][1]}: {type(exc).__name__}: {exc}"
                self._errors[name] = (time.monotonic(), msg)
                raise ModelUnavailable(msg) from exc
            self._errors.pop(name, None)
            self._instances[name] = inst
            return inst

    def call(self, name: str, method: str, *args: Any, **kwargs: Any) -> Any:
        precomputed = self.precomputed_response(name, method, *args, **kwargs)
        if precomputed is not None:
            return json.loads(precomputed)
        inst = self.get(name)
        fn: Callable[..., Any] = getattr(inst, method)
        with self._call_locks[name]:
            return fn(*args, **kwargs)

    @staticmethod
    def precomputed_response(name: str, method: str, *args: Any, **kwargs: Any) -> bytes | None:
        featured = (name, method) == ("claims", "get_featured_claims") and not args and not kwargs
        squad_season = str(kwargs.get("squad_season") or "2026")
        default_season = (name, method) == ("season", "simulate_season") and not args and all(
            value == DEFAULT_FORECAST.get(key, object()) for key, value in kwargs.items() if key != "squad_season"
        )
        if default_season:
            payload = season_baseline_responses(MODEL_DIR, MANIFEST_PATH).get(squad_season)
            if payload is not None or squad_season != "2026":
                return payload
        elif not featured:
            return None
        artifact = MODEL_DIR / ("featured_claims.json" if featured else "season_baseline.json")
        try:
            rosters = _file_version(MODEL_DIR / "season_rosters.json")
            return _validated_artifact_response(_file_version(artifact), _file_version(MANIFEST_PATH), rosters,
                                                featured=featured)
        except OSError:
            return None

    def reset(self) -> None:
        with self._load_lock:
            self._instances.clear()
            self._errors.clear()
            self._squads_response = None

    @property
    def cached_squads_response(self) -> bytes | None:
        return self._squads_response

    def moneyball_squads_response(self) -> bytes:
        with self._load_lock:
            if self._squads_response is None:
                try:
                    squads = self.call("season", "get_serving_squads")
                except ModelUnavailable:
                    squads = self.call("moneyball", "get_default_squads")
                self._squads_response = dumps({"squads": squads})
            return self._squads_response

    def season_baseline_xis(self) -> tuple:
        try:
            season = self.get("season")
        except ModelUnavailable:
            return ()
        return tuple((team, tuple(squad["xi_ids"])) for team, squad in season.squads.items())

    # ------------------------------------------------------------------ loading

    def _load(self, name: str) -> Any:
        if not MODEL_DIR.exists() or not METRICS_PATH.exists():
            raise ModelUnavailable(f"Models are not trained yet ({METRICS_PATH} is missing). {TRAIN_HINT}")
        module_name, class_name = SPECS[name]
        try:
            module = importlib.import_module(module_name)
        except ImportError as exc:
            raise ModelUnavailable(f"{module_name} is not importable yet: {exc}") from exc
        cls = getattr(module, class_name, None)
        if cls is None:
            raise ModelUnavailable(f"{module_name} has no class {class_name}")
        if name == "season":
            return cls.load(MODEL_DIR, DB_PATH, model_provider=self.get)
        if hasattr(cls, "load"):
            return self._call_load(cls)
        return self._construct(cls)

    def _call_load(self, cls: type) -> Any:
        static = inspect.getattr_static(cls, "load")
        if isinstance(static, (classmethod, staticmethod)):
            result = self._invoke(cls.load, positional=str(MODEL_DIR))
            if result is None:
                raise ModelUnavailable(f"{cls.__name__}.load() returned None")
            return result
        inst = self._construct(cls)
        result = self._invoke(inst.load, positional=str(MODEL_DIR))
        return result if isinstance(result, cls) else inst

    def _dependency_kwargs(self) -> dict[str, Callable[[], Any]]:
        return {
            "db_path": lambda: str(DB_PATH),
            "model_dir": lambda: str(MODEL_DIR),
            "models_dir": lambda: str(MODEL_DIR),
            "out_dir": lambda: str(MODEL_DIR),
            "win_prob_model": lambda: self.get("win_prob"),
            "win_model": lambda: self.get("win_prob"),
            "matchup_model": lambda: self.get("matchup"),
            "impact_model": lambda: self.get("impact"),
            "impact_provider": lambda: lambda: self.get("impact"),
            "moneyball": lambda: self.get("moneyball"),
            "ball_sim": lambda: self.get("ball_sim"),
            "win_prob": lambda: self.get("win_prob"),
        }

    def _invoke(self, fn: Callable[..., Any], positional: str | None = None) -> Any:
        """Call ``fn`` filling known parameter names; the first unknown required one gets ``positional``."""
        deps = self._dependency_kwargs()
        kwargs: dict[str, Any] = {}
        args: list[Any] = []
        used_positional = False
        for p in inspect.signature(fn).parameters.values():
            if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
                continue
            if p.name in deps:
                kwargs[p.name] = deps[p.name]()
            elif p.default is p.empty:
                if positional is not None and not used_positional:
                    if p.kind == p.POSITIONAL_ONLY:
                        args.append(positional)
                    else:
                        kwargs[p.name] = positional
                    used_positional = True
                else:
                    raise ModelUnavailable(f"Don't know how to supply required argument '{p.name}' to {fn!r}")
        return fn(*args, **kwargs)

    def _construct(self, cls: type) -> Any:
        return self._invoke(cls)


registry = ModelRegistry()
