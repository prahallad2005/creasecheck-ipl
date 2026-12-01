"""Optional TypeSafe System One classification for an IPL commentary claim."""

from __future__ import annotations

import os
from typing import Any

import requests

DEFAULT_URL = "https://api.typesafe.ai/v1/systemone"
DEFAULT_MODEL = "jev-latest"
NOUL_QUESTIONS = {
    "is_testable_claim": "Does this commentary assert a claim that can be tested with IPL match data?",
    "is_superlative": "Does the claim assert an extreme rank, such as best, worst, most or least?",
    "is_sarcastic": "Is the speaker using irony or sarcasm to imply a meaning at odds with the literal wording?",
}
HYPOTHESES = {
    "positive": "The claim asserts above-baseline performance or a positive effect.",
    "negative": "The claim asserts below-baseline performance or a negative effect.",
    "null": "The claim asserts no directional difference, or has no clear direction.",
}


def _api_key() -> str:
    return os.getenv("TYPESAFE_API_KEY", "").strip() or os.getenv("JEV_API_KEY", "").strip()


def jev_enabled() -> bool:
    return bool(_api_key())


def _probability(value: Any) -> float:
    probability = float(value)
    if not 0 <= probability <= 1:
        raise ValueError("Expected a probability between 0 and 1")
    return probability


def _parse_answers(payload: Any, choices: dict[str, dict[str, str]]) -> dict:
    if not isinstance(payload, dict) or not isinstance(answers := payload.get("answers", payload), dict):
        raise ValueError("Expected an answer object")
    result = {}
    for name in NOUL_QUESTIONS:
        answer = answers[name]
        if isinstance(answer, dict):
            answer = answer.get("noul", answer.get("probability", answer.get("value")))
        result[name] = _probability(answer)
    for name, criteria in choices.items():
        answer = answers[name]
        confidence = answers.get(f"{name}_confidence", 0.0)
        if isinstance(answer, dict):
            choice = answer.get("choice", answer.get("value"))
            probabilities = answer.get("probabilities")
            if isinstance(probabilities, dict) and isinstance(choice, str):
                confidence = probabilities.get(choice, confidence)
            confidence = answer.get("confidence", confidence)
        else:
            choice = answer
        if not isinstance(choice, str) or choice not in criteria:
            raise ValueError(f"Unrecognized {name}")
        result[name] = choice
        result[f"{name}_confidence"] = _probability(confidence)
    return result


def route_claim_with_jev(text: str, allowed_claim_types: list[str], timeout: float = 2.5) -> dict | None:
    key = _api_key()
    if not key:
        return None

    claim_types = {name: name.replace("_", " ") for name in allowed_claim_types}
    claim_types["unsupported"] = "The claim is outside the listed IPL statistics categories."
    choices = {"claim_type": claim_types, "hypothesis": HYPOTHESES}
    questions = {name: {"type": "noul", "instructions": prompt} for name, prompt in NOUL_QUESTIONS.items()}
    for name, prompt in (
        ("claim_type", "Which statistical category best fits the claim?"),
        ("hypothesis", "Which direction does the speaker intend, accounting for any sarcasm?"),
    ):
        criteria = choices[name]
        # System One uses the named criteria to describe each option.
        questions[name] = {"type": "choice", "instructions": prompt, "criteria": criteria, "options": list(criteria)}
    try:
        response = requests.post(
            os.getenv("JEV_BASE_URL") or DEFAULT_URL,
            headers={"Authorization": f"Bearer {key}"},
            json={"model": os.getenv("JEV_MODEL") or DEFAULT_MODEL, "state": text, "questions": questions},
            timeout=timeout,
            allow_redirects=False,
        )
        response.raise_for_status()
        return _parse_answers(response.json(), choices)
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return None
