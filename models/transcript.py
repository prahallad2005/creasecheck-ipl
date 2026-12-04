"""Sentence boundaries shared by transcript triage and batch verification."""

import re
from collections.abc import Callable, Iterable

MIN_SEGMENT_CHARS = 10
_ABBREVIATIONS = {
    "st", "vs", "v", "mr", "mrs", "ms", "dr", "jr", "sr", "no", "nos", "mt", "ft", "approx", "etc",
    "e.g", "i.e", "cf", "avg", "max", "min", "aus", "eng", "ind", "sa", "nz", "wi", "sl", "pak", "ban",
}
_BULLET = re.compile(r"^\s*(?:[-*•–—>]+|\(?\d{1,2}[.)])\s+")
_END = re.compile(r"(?P<mark>[.!?]+)[\"”’']*(?:\s+/s(?=\s|$))?", re.IGNORECASE)
_INITIALS = re.compile(r"(?:[A-Z]\.)*[A-Z]")
_CLAUSE_JOIN = re.compile(r",\s+(?:so|and|but|while)\s+", re.IGNORECASE)


def _ends_sentence(text: str, mark: re.Match[str]) -> bool:
    following = text[mark.end():mark.end() + 1]
    if following and not following.isspace():
        return False
    if mark["mark"] != "." or mark.group().lower().endswith("/s"):
        return True
    word = re.search(r"(\S+)$", text[:mark.start()])
    token = word[1].lstrip("(\"'") if word else ""
    return not (_INITIALS.fullmatch(token) or token.lower() in _ABBREVIATIONS)


def claim_text(segment: str) -> str:
    return segment.rstrip(".!?").strip()


def _split_clauses(segment: str, is_claim: Callable[[str], bool]) -> list[str]:
    clauses = _CLAUSE_JOIN.split(segment)
    if len(clauses) < 2:
        return [segment]
    # Toss speculation can be skipped on its own. Keep it from taking over
    # an independently verifiable ground claim on the other side of the join.
    toss_forecast = r"^(?:the\s+)?toss\s+(?:could|might|may|will)\b"
    if is_claim(clauses[0]) and all(
        is_claim(clause) or re.search(toss_forecast, clause, re.IGNORECASE) for clause in clauses[1:]
    ):
        return clauses
    return [segment]


def split_transcript(lines: Iterable[str], *, min_chars: int = 1, unique: bool = False,
                     is_claim: Callable[[str], bool] | None = None) -> list[str]:
    """Split sentences and, when a parser is supplied, independently testable clauses."""
    segments = []
    seen = set()
    for block in lines:
        for line in re.split(r"[\r\n;]+", block):
            line = _BULLET.sub("", line).strip()
            start = 0
            ends = [mark.end() for mark in _END.finditer(line) if _ends_sentence(line, mark)]
            for end in (*ends, len(line)):
                segment = _BULLET.sub("", line[start:end]).strip(" \t\"'“”,:-")
                start = end
                for clause in _split_clauses(segment, is_claim) if is_claim else (segment,):
                    content = claim_text(clause)
                    key = " ".join(content.casefold().split())
                    if len(content) >= min_chars and (not unique or key not in seen):
                        segments.append(clause)
                        seen.add(key)
    return segments
