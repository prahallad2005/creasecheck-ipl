"""CreaseCheck statistical and ML models (ARCHITECTURE.md Sections 3 and 6).

Train everything with ``uv run python -m models.train_all``; artifacts land in ``data/models/``.
Classes load lazily so importing one model does not pull in the others.
"""

from importlib import import_module

_EXPORTS = {
    "WinProbabilityModel": "models.win_probability",
    "MatchupPredictor": "models.matchup_model",
    "ImpactModel": "models.impact_model",
    "ClaimVerifier": "models.claim_verifier",
}

__all__ = list(_EXPORTS)


def __getattr__(name: str):
    if name in _EXPORTS:
        return getattr(import_module(_EXPORTS[name]), name)
    raise AttributeError(name)
