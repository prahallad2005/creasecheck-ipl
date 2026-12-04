"""Fact-check a whole commentary passage: split it into sentences, verify each, score the lot.

Splitting is deliberately conservative about full stops. A stop after an
initial ("M. Chinnaswamy", "M.S. Dhoni"), a known abbreviation ("St.", "vs.")
or between digits ("7.5") does not end a sentence; newlines, semicolons, "!"
and "?" always do. Lines lose bullet markers ("-", "*", "1.", "2)") first.
"""

from __future__ import annotations

from typing import Any, Callable

from models.jev_router import split_claim_transcript, triage_segments
from models.transcript import MIN_SEGMENT_CHARS, claim_text

MAX_CLAIMS = 12
VERDICTS = ("CONFIRMED", "PARTIALLY TRUE", "BUSTED", "UNPROVEN", "SMALL SAMPLE")


def split_segments(text: str) -> list[str]:
    """Candidate claim sentences in reading order with repeated claims removed."""
    return [claim_text(segment) for segment in split_claim_transcript([text], min_chars=MIN_SEGMENT_CHARS, unique=True)]


def _claim_type(result: dict[str, Any]) -> str | None:
    return (result.get("parsed_intent") or {}).get("claim_type")


def fact_check_batch(text: str, verify: Callable[[str], dict[str, Any]],
                     *, is_claim: Callable[[str], bool] | None = None) -> dict[str, Any]:
    """Run ``verify`` (ClaimVerifier.verify_claim) on each sentence and build the accuracy scorecard."""
    segments = split_claim_transcript([text], is_claim)
    checked, over_cap = segments[:MAX_CLAIMS], segments[MAX_CLAIMS:]
    triage = triage_segments(checked, is_claim=is_claim)
    tested: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    untested: list[str] = []
    for i, segment in enumerate(checked):
        seg = claim_text(segment)
        try:
            res = verify(seg)
        except ValueError:
            untested.append(seg)
            continue
        res = {**res, "segment_index": i, "segment_text": segment}
        if _claim_type(res) in (None, "unsupported"):
            res["tested"] = False
            skipped.append(res)
            untested.append(seg)
        else:
            res["tested"] = True
            tested.append(res)
    counts = {v: 0 for v in VERDICTS}
    for r in tested:
        if r.get("verdict") in counts:
            counts[r["verdict"]] += 1
    decided = counts["CONFIRMED"] + counts["PARTIALLY TRUE"] + counts["BUSTED"]
    accuracy = (round(100 * (counts["CONFIRMED"] + 0.5 * counts["PARTIALLY TRUE"]) / decided, 1)
                if decided else None)
    return {
        "total_segments": len(checked),
        "input_segments": len(segments),
        "tested_claims": len(tested),
        "skipped_segments": len(checked) - len(tested),
        "counts": counts,
        "decided_claims": decided,
        "accuracy_score": accuracy,
        "results": tested + skipped,
        "untested": untested,
        "segments_over_cap": [claim_text(segment) for segment in over_cap],
        "max_claims": MAX_CLAIMS,
        "triage": triage["lines"],
        "decision": triage["decision"],
    }
