"""Fact-check a whole commentary passage: split it into sentences, verify each, score the lot.

Splitting is deliberately conservative about full stops. A stop after an
initial ("M. Chinnaswamy", "M.S. Dhoni"), a known abbreviation ("St.", "vs.")
or between digits ("7.5") does not end a sentence; newlines, semicolons, "!"
and "?" always do. Lines lose bullet markers ("-", "*", "1.", "2)") first.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from models.jev_router import triage_transcript_with_jev

MAX_CLAIMS = 12
MIN_SEGMENT_CHARS = 10
VERDICTS = ("CONFIRMED", "PARTIALLY TRUE", "BUSTED", "UNPROVEN", "SMALL SAMPLE")

ABBREVIATIONS = {
    "st", "vs", "v", "mr", "mrs", "ms", "dr", "jr", "sr", "no", "nos", "mt", "ft", "approx", "etc",
    "e.g", "i.e", "cf", "avg", "max", "min", "aus", "eng", "ind", "sa", "nz", "wi", "sl", "pak", "ban",
}
_BULLET = re.compile(r"^\s*(?:[-*•–—>]+|\(?\d{1,2}[.)])\s+")
_END = re.compile(r"[.!?]+")
_INITIALS = re.compile(r"(?:[A-Z]\.)*[A-Z]")


def _ends_sentence(text: str, m: re.Match[str]) -> bool:
    nxt = text[m.end():m.end() + 1]
    if nxt and not nxt.isspace():
        return False  # "7.5", "e.g.x", "...)" mid-token
    if "!" in m.group() or "?" in m.group() or len(m.group()) > 1:
        return True
    word = re.search(r"(\S+)$", text[:m.start()])
    if word is None:
        return True
    token = word.group(1).lstrip("(\"'")
    return not (_INITIALS.fullmatch(token) or token.lower() in ABBREVIATIONS)


def split_segments(text: str) -> list[str]:
    """Candidate claim sentences in reading order, de-duplicated, short fragments dropped."""
    out: list[str] = []
    seen: set[str] = set()
    for line in re.split(r"[\r\n;]+", text):
        line = _BULLET.sub("", line).strip()
        start = 0
        pieces = []
        for m in _END.finditer(line):
            if _ends_sentence(line, m):
                pieces.append(line[start:m.start()])
                start = m.end()
        pieces.append(line[start:])
        for piece in pieces:
            seg = _BULLET.sub("", piece).strip(" \t\"'“”,:-")
            key = " ".join(seg.lower().split())
            if len(seg) < MIN_SEGMENT_CHARS or key in seen:
                continue
            seen.add(key)
            out.append(seg)
    return out


def _claim_type(result: dict[str, Any]) -> str | None:
    return (result.get("parsed_intent") or {}).get("claim_type")


def fact_check_batch(text: str, verify: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    """Run ``verify`` (ClaimVerifier.verify_claim) on each sentence and build the accuracy scorecard."""
    segments = split_segments(text)
    checked, over_cap = segments[:MAX_CLAIMS], segments[MAX_CLAIMS:]
    triage = triage_transcript_with_jev(checked)
    tested: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    untested: list[str] = []
    for i, seg in enumerate(checked):
        try:
            res = verify(seg)
        except ValueError:
            untested.append(seg)
            continue
        res = {**res, "segment_index": i}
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
        "tested_claims": len(tested),
        "skipped_segments": len(checked) - len(tested),
        "counts": counts,
        "decided_claims": decided,
        "accuracy_score": accuracy,
        "results": tested + skipped,
        "untested": untested,
        "segments_over_cap": over_cap,
        "max_claims": MAX_CLAIMS,
        "triage": triage["lines"],
        "decision": triage["decision"],
    }
