"""Unified IPL decisions with an optional, bounded TypeSafe System One request."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import BoundedSemaphore, Lock
from time import monotonic
from typing import Any, Literal, TypedDict
from urllib.parse import quote, urlencode

import requests

from api import statsguru
from api.queries import BadRequest, Filters

from .entity_resolver import extract_entities

DEFAULT_URL = "https://api.typesafe.ai/v1/systemone"
DEFAULT_MODEL = "jev-latest"
SCHEMA_VERSION = "jev-v2"
_TIMEOUT = 1.5
_CACHE_SIZE = 256
_CACHE_TTL = 600
_MAX_IN_FLIGHT = 8
_SESSION = requests.Session()
_POOL = ThreadPoolExecutor(max_workers=_MAX_IN_FLIGHT, thread_name_prefix="jev")
_IN_FLIGHT = BoundedSemaphore(_MAX_IN_FLIGHT)
_CACHE_LOCK = Lock()
_CACHE: OrderedDict[tuple[str, str, str, str, str], tuple[float, JevDecision]] = OrderedDict()


class _Answer(TypedDict):
    name: str
    label: str


class _NoulAnswer(_Answer):
    type: Literal["noul"]
    noul: float


class _ChoiceAnswer(_Answer):
    type: Literal["choice"]
    choice: str
    confidence: float
    probabilities: dict[str, float]


class _ScoreAnswer(_Answer):
    type: Literal["score"]
    score: float
    confidence: float


class JevDecision(TypedDict):
    source: Literal["jev", "rules"]
    reason: str
    cache_hit: bool
    schema_version: Literal["jev-v2"]
    model_requested: str
    model_returned: str | None
    elapsed_ms: float
    question_count: int
    token_usage: dict | None
    applied_fields: list[str]
    answers: list[_NoulAnswer | _ChoiceAnswer | _ScoreAnswer]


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
DESTINATIONS = {
    "entity_player": "Player profile or directory",
    "entity_team": "IPL franchise profile or directory",
    "entity_ground": "Ground profile or directory",
    "compare": "Side-by-side player comparison and DNA",
    "statsguru": "IPL statistics query, statistical splits, records or leaderboard",
    "fact_check": "Fact-check a commentary claim about a measurable IPL tendency",
    "moneyball_board": "Moneyball valuations, player shortlists or value leaderboard",
    "moneyball_twins": "Find similar players or a cheaper statistical twin",
    "moneyball_roster": "Replace a player, plan a roster or fill squad gaps",
    "moneyball_auction": "Auction targets, budget planning or auction optimizer",
    "simulator_match": "Simulate a future or hypothetical match",
    "simulator_season": "Simulate a season, standings or a team what-if",
    "matchup": "Batter against a bowler or bowling style",
    "war_room": "War Room or Impact Sub recommendations",
    "unsupported": "Unrelated to the available IPL tools",
}
ACTIONS = {
    "roster_swap": "Replace an IPL squad player or fill a specific roster gap",
    "find_twins": "Find statistically similar alternatives to an IPL player",
    "shortlist": "Find auction candidates or hidden gems by roster constraints",
    "season_whatif": "Simulate a changed roster or its effect on the season",
    "match_sim": "Simulate a specific IPL matchup",
    "impact_sub": "Recommend or evaluate an Impact Substitute",
    "unsupported": "Outside IPL roster and simulation scenarios",
}
STRATEGIES = {
    "win_now": "Prioritize next-season performance",
    "future_3yr": "Prioritize longer-term or youth value",
    "budget_value": "Prioritize low price or value per crore",
    "balanced": "No explicit strategic preference",
}
LENSES = {"3yr": "Three-year or future value", "1yr": "One-year or win-now value", "unspecified": "No value horizon stated"}


def _api_key() -> str:
    return os.getenv("TYPESAFE_API_KEY", "").strip() or os.getenv("JEV_API_KEY", "").strip()


def jev_enabled() -> bool:
    return bool(_api_key())


def _choice(instructions: str, criteria: dict[str, str]) -> dict:
    return {"type": "choice", "instructions": instructions, "criteria": criteria}


def _noul(instructions: str) -> dict:
    return {"type": "noul", "instructions": instructions}


def _criteria(values) -> dict[str, str]:
    return {value: value.replace("_pct", " percentage").replace("_", " ") for value in values}


def _number(value: Any, lower: float, upper: float) -> float:
    if type(value) not in (int, float) or not lower <= value <= upper:
        raise ValueError("Numeric answer outside its permitted range")
    return float(value)


def _parse_response(payload: Any, questions: dict) -> tuple[list, str | None, dict | None]:
    if not isinstance(payload, dict):
        raise ValueError("Expected a response object")
    raw = payload.get("answers")
    if not isinstance(raw, dict) or raw.keys() != questions.keys():
        raise ValueError("Response must answer each named question exactly once")
    model = payload.get("model", payload.get("model_returned"))
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise ValueError("Invalid returned model")
    usage = payload.get("token_usage", payload.get("usage"))
    if usage is not None and not isinstance(usage, dict):
        raise ValueError("Invalid token usage")

    answers = []
    for name, question in questions.items():
        kind = question["type"]
        value = raw[name]
        if not isinstance(value, dict) or value.get("type", kind) != kind:
            raise ValueError("Answer type does not match the question")
        answer = {"name": name, "label": name.replace("_", " ").capitalize(), "type": kind}
        if kind == "noul":
            answer["noul"] = _number(value["noul"], 0, 1)
        elif kind == "choice":
            choice, probabilities = value["choice"], value["probabilities"]
            if not isinstance(choice, str) or choice not in question["criteria"]:
                raise ValueError("Choice is outside the criteria")
            if not isinstance(probabilities, dict) or probabilities.keys() != question["criteria"].keys():
                raise ValueError("Expected probabilities for every criterion")
            answer.update(
                choice=choice, confidence=_number(value["confidence"], 0, 1),
                probabilities={option: _number(prob, 0, 1) for option, prob in probabilities.items()},
            )
        elif kind == "score":
            levels = tuple(map(float, question["levels"]))
            answer.update(score=_number(value["score"], min(levels), max(levels)),
                          confidence=_number(value["confidence"], 0, 1))
        answers.append(answer)
    return answers, model, usage


def _model() -> str:
    return os.getenv("JEV_MODEL", "").strip() or DEFAULT_MODEL


def _rules(reason: str, *, start: float | None = None, question_count: int = 0) -> JevDecision:
    return {
        "source": "rules", "reason": reason, "cache_hit": False, "schema_version": SCHEMA_VERSION,
        "model_requested": _model(), "model_returned": None, "elapsed_ms": _elapsed(start) if start else 0.0,
        "question_count": question_count, "token_usage": None, "applied_fields": [], "answers": [],
    }


def _elapsed(start: float) -> float:
    return round((monotonic() - start) * 1000, 3)


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _request(key: str, url: str, model: str, state: str, questions: dict, timeout: float) -> tuple:
    response = _SESSION.post(
        url, headers={"Authorization": f"Bearer {key}"},
        json={"model": model, "state": state, "questions": questions},
        timeout=(min(0.6, timeout), timeout), allow_redirects=False,
    )
    response.raise_for_status()
    if not 200 <= response.status_code < 300:
        raise requests.HTTPError("System One did not return a successful status")
    return _parse_response(response.json(), questions)


def _decide(task: str, text: str, questions: dict, context: dict | None = None, timeout: float = _TIMEOUT) -> JevDecision:
    key = _api_key()
    if not key:
        return _rules("no_api_key")

    start = monotonic()
    model = _model()
    url = os.getenv("JEV_BASE_URL", "").strip() or DEFAULT_URL
    endpoint_context = _json([context, questions, url, hashlib.sha256(key.encode()).hexdigest()])
    context_hash = hashlib.sha256(endpoint_context.encode()).hexdigest()
    # Preserve punctuation and case: both can change meanings and transcript boundaries.
    normalized = " ".join(text.split()) if task != "transcript" else text
    cache_key = (task, normalized, context_hash, model, SCHEMA_VERSION)
    with _CACHE_LOCK:
        cached = _CACHE.pop(cache_key, None)
        if cached and start < cached[0]:
            _CACHE[cache_key] = cached
            return {**deepcopy(cached[1]), "cache_hit": True, "elapsed_ms": _elapsed(start)}

    count = len(questions)
    budget = min(_TIMEOUT, timeout)
    if budget <= 0 or not math.isfinite(budget):
        return _rules("timeout_fallback", start=start, question_count=count)
    if not _IN_FLIGHT.acquire(blocking=False):
        return _rules("busy_fallback", start=start, question_count=count)

    state = text if not context else _json({"text": text, "context": context})
    future = _POOL.submit(_request, key, url, model, state, questions, budget)
    future.add_done_callback(lambda _: _IN_FLIGHT.release())
    try:
        # Requests' read deadline is per read. Bound the caller's entire wait as well.
        answers, returned_model, usage = future.result(timeout=max(0, budget - (monotonic() - start)))
    except (TimeoutError, requests.Timeout):
        future.cancel()
        return _rules("timeout_fallback", start=start, question_count=count)
    except requests.HTTPError:
        return _rules("http_error_fallback", start=start, question_count=count)
    except (ValueError, TypeError, KeyError, OverflowError):
        return _rules("invalid_response_fallback", start=start, question_count=count)
    except (OSError, requests.RequestException):
        return _rules("request_error_fallback", start=start, question_count=count)

    decision: JevDecision = {
        **_rules("jev_ok", start=start, question_count=count),
        "source": "jev", "model_requested": model, "model_returned": returned_model,
        "token_usage": usage, "answers": answers,
    }
    with _CACHE_LOCK:
        _CACHE[cache_key] = (monotonic() + _CACHE_TTL, deepcopy(decision))
        _CACHE.move_to_end(cache_key)
        if len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)
    return decision


def _answers(decision: JevDecision) -> dict:
    return {answer["name"]: answer for answer in decision["answers"]}


def route_claim_with_jev(text: str, allowed_claim_types: list[str], timeout: float = 1.5) -> dict | None:
    """Retain the legacy claim probabilities and their None signal for local fallback."""
    claim_types = _criteria(allowed_claim_types)
    claim_types["unsupported"] = "The claim is outside the listed IPL statistics categories."
    questions = {name: _noul(prompt) for name, prompt in NOUL_QUESTIONS.items()}
    questions.update(
        claim_type=_choice("Which statistical category best fits the claim?", claim_types),
        hypothesis=_choice("Which direction does the speaker intend, accounting for sarcasm?", HYPOTHESES),
        wording_strength={
            "type": "score", "instructions": "How strongly does the commentary state the claim?",
            "levels": {"1": "Tentative or qualified", "5": "Categorical or absolute"},
        },
    )
    decision = _decide("claim", text, questions, timeout=timeout)
    if decision["source"] == "rules":
        return None
    answers = _answers(decision)
    decision["applied_fields"] = [*NOUL_QUESTIONS, "claim_type", "hypothesis"]
    return {
        **{name: answers[name]["noul"] for name in NOUL_QUESTIONS},
        **{name: answers[name]["choice"] for name in ("claim_type", "hypothesis")},
        **{name + "_confidence": answers[name]["confidence"] for name in ("claim_type", "hypothesis")},
        "decision": decision,
    }


def _matches(text: str, pattern: str) -> bool:
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


def _testable(text: str, entities: dict) -> bool:
    if _matches(text, r"\b(?:will|going to|weather|crowd is|crowd are|atmosphere|beautiful shot|good evening)\b"):
        return False
    measure = _matches(
        text, r"\b(?:runs?|scor\w*|wickets?|averag\w*|econom\w*|strike[ -]rate|dismiss\w*|"
        r"sixes|boundar\w*|conced\w*|chas\w*|toss|defend\w*|dot balls?|win(?:s|ning)?|lose?s?|won|"
        r"struggl\w*|domin\w*|destroy\w*|smash\w*|destroy\w*|better|worst|best|unplayable)\b",
    )
    subject = (entities["players"] or entities["teams"] or entities["grounds"]
               or _matches(text, r"\b(?:ipl|left[ -]handers?|right[ -]handers?|batters?|bowlers?|teams?|spinners?|pacers?)\b"))
    return bool(measure and subject)


def _sarcastic(text: str) -> bool:
    return _matches(text, r"\b(?:yeah[, ]+right|as if|sarcasm|sarcastic|said no one ever|"
                    r"sure[, ]+he|of course he)\b|/s(?:\s|$)") or (
        _matches(text, r"\b(?:bravo|brilliant|great|fantastic|masterclass|genius|excellent|perfect|amazing|clinical)\b")
        and _matches(text, r"\b(?:if (?:the target|you count|only)|for the opposition|"
                           r"lost|conceded|dropped|went for|gave away|duck|all out|zero|"
                           r"only \d+|none|without scoring)\b")
    )


def triage_transcript_with_jev(lines: list[str], timeout: float = 1.5) -> dict:
    """Classify up to 20 commentary lines, preserving their original indices."""
    selected = lines[:20]
    questions = {
        f"line_{i}_{kind}": _noul(f"Consider only line at index {i} in the JSON array. {NOUL_QUESTIONS[prompt]}")
        for i, _ in enumerate(selected)
        for kind, prompt in (("testable", "is_testable_claim"), ("sarcastic", "is_sarcastic"))
    }
    decision = _decide("transcript", _json(selected), questions, timeout=timeout) if selected else _rules("empty_input")
    answers = _answers(decision)
    results = []
    for i, line in enumerate(selected):
        testable = answers.get(f"line_{i}_testable")
        sarcastic = answers.get(f"line_{i}_sarcastic")
        entities = extract_entities(line)
        results.append({
            "index": i, "text": line,
            "is_testable": testable["noul"] >= 0.55 if testable else _testable(line, entities),
            "is_sarcastic": sarcastic["noul"] >= 0.65 if sarcastic else _sarcastic(line),
        })
    if answers:
        decision["applied_fields"] = ["is_testable", "is_sarcastic"]
    return {"lines": results, "decision": decision}


def _hash(tab: str, rest: list[str] | None = None, query: dict | None = None) -> str:
    if not tab:
        return ""
    path = "/".join([tab if tab != "matchup" else "matchups", *(quote(part, safe="") for part in rest or [])])
    params = urlencode({key: value for key, value in (query or {}).items() if value is not None and value != ""})
    return f"#/{path}" + (f"?{params}" if params else "")


def _alternatives(answer: dict | None) -> list[dict]:
    if not answer:
        return []
    choice, probabilities = answer["choice"], answer["probabilities"]
    runners_up = sorted(
        ((name, prob) for name, prob in probabilities.items() if name != choice),
        key=lambda pair: (-pair[1], pair[0]),
    )
    if not runners_up:
        return []
    if answer["confidence"] >= 0.80 and probabilities[choice] - runners_up[0][1] >= 0.20 - 1e-12:
        return []
    return [{"value": value, "label": value.replace("_", " ").capitalize(), "prob": prob}
            for value, prob in runners_up[:3] if prob > 0]


def _chip(key: str, value: Any, answer: dict | None = None, *, label: str | None = None) -> dict:
    alternatives = _alternatives(answer)
    return {
        "key": key, "label": label or key.replace("_", " ").capitalize(), "value": value,
        "confidence": answer["confidence"] if answer else None,
        "uncertain": bool(answer and (answer["confidence"] < 0.80 or alternatives)),
        "alternatives": alternatives,
    }


_FILTER_FIELDS = tuple(Filters.__dataclass_fields__)
_STATS_OPTIONS = ("discipline", "group_by", "sort", "order", "player_id", "min_balls", "min_innings", "limit")
_STATS_METRICS = {
    r"\b(?:win[ -]?(?:pct|percentage|rate)|winning percentage)\b": "win_pct",
    r"\b(?:avg|average|mean)\s+(?:(?:first|second)[ -]innings\s+)?(?:team )?(?:scores?|totals?)\b": "avg_total",
    r"\b(?:economy|economical|econ(?:omy)?[ -]rate)\b": "economy",
    r"\b(?:strike[ -]?rates?|sr)\b": "strike_rate",
    r"\b(?:dot[ -](?:ball[ -])?(?:pct|percentage|rate|%))": "dot_pct",
    r"\b(?:boundary|boundaries)[ -](?:pct|percentage|rate|%)": "boundary_pct",
    r"\b(?:wickets?|wicket[ -]takers?)\b": "wickets",
    r"\bsixes\b": "sixes",
    r"\b(?:average|averages)\b": "average",
    r"\b(?:runs|scorers?|scoring)\b": "runs",
}
_STATS_GROUPS = {
    r"\b(?:by|per|each|across)\s+(?:the\s+)?(?:match[- ]innings|individual innings|match(?:es)?|scorecards?)\b|"
    r"\b(?:match[- ]by[- ]match|individual (?:innings|scores)|highest (?:playoff )?innings)\b": "match_innings",
    r"\b(?:by|per|each|across)\s+(?:the\s+)?(?:seasons?|years?)\b|\b(?:season|year)[- ]by[- ](?:season|year)\b": "season",
    r"\b(?:by|per|each|across)\s+(?:the\s+)?(?:grounds?|venues?)\b": "ground",
    r"\b(?:by|per|each|across)\s+(?:the\s+)?(?:opposition|opponents?)\b": "opposition",
    r"\b(?:by|per|each|across)\s+(?:the\s+)?(?:teams?|franchises?)\b": "team",
    r"\b(?:by|per|each|across)\s+(?:the\s+)?(?:phases?)\b": "phase",
    r"\b(?:by|per|each|across)\s+(?:the\s+)?overs?\b|\bover[- ]by[- ]over\b": "over",
    r"\b(?:by|per|each|across)\s+(?:the\s+)?bowling\s+(?:types?|styles?)\b": "bowling_type",
    r"\b(?:by|per|each|across)\s+(?:the\s+)?stages?\b": "stage",
    r"\b(?:by|per|each|across)\s+(?:the\s+)?innings\b": "innings",
    r"\b(?:by|per|each|across)\s+(?:the\s+)?(?:pairs?|partnerships?)\b": "pair",
    r"\b(?:by|per|each|across)\s+(?:the\s+)?players?\b": "player",
}


def _pattern_value(text: str, patterns: dict[str, str]) -> str | None:
    return next((value for pattern, value in patterns.items() if _matches(text, pattern)), None)


def _stats_rules(text: str, entities: dict, base: dict) -> dict:
    metric = _pattern_value(text, _STATS_METRICS)
    if _matches(text, r"\b(?:partnerships?|batting pairs?|opening pairs?)\b"):
        discipline = "partnerships"
    elif metric in {"win_pct", "avg_total"} or _matches(
        text, r"\b(?:team (?:scoring|batting totals|totals|stats|runs|wins)|franchise statistics|"
        r"run rates? in each over|over[- ]by[- ]over scoring)\b",
    ):
        discipline = "team"
    elif metric in {"economy", "wickets"} or _matches(text, r"\b(?:bowlers?|bowling (?:stats|average|strike rate)|spinners?|wicket takers?)\b"):
        discipline = "bowling"
    elif metric or _matches(text, r"\b(?:batters?|batting|batsmen|scorers?|hitters?)\b"):
        discipline = "batting"
    else:
        discipline = base.get("discipline") or ("team" if entities["team"] and not entities["players"] else "batting")
    group = _pattern_value(text, _STATS_GROUPS)
    order = None
    if _matches(text, r"\b(?:lowest|least|fewest|ascending|smallest|most economical|best economy)\b"):
        order = "asc"
    elif _matches(text, r"\b(?:highest|most|descending|largest|top)\b"):
        order = "desc"
    elif metric == "economy":
        order = "asc"
    return {"discipline": discipline, "group_by": group, "sort": metric, "order": order}


def _compile_stats(text: str, entities: dict, existing: dict | None, answers: dict) -> tuple[dict, list[str], dict]:
    base = {field: value for field, value in (existing or {}).items()
            if field in (*_FILTER_FIELDS, *_STATS_OPTIONS) and value is not None and value != ""}
    params = dict(base)
    unresolved = []
    for field in _FILTER_FIELDS:
        if entities.get(field) is not None:
            params[field] = entities[field]
    for start, end in (("season_from", "season_to"), ("over_from", "over_to")):
        if entities[start] is not None or entities[end] is not None:
            for field in (start, end):
                if entities[field] is None:
                    params.pop(field, None)
    if entities["grounds"]:
        params["ground"] = entities["grounds"][0]
        if len(entities["grounds"]) > 1:
            unresolved.append("ground")
    if entities["players"]:
        params["player_id"] = entities["players"][0]["player_id"]
        if len(entities["players"]) > 1:
            unresolved.append("player_id")
    if len(entities["teams"]) > 1 and (not entities["opposition"] or len(entities["teams"]) > 2):
        unresolved.append("team")
    for field in ("min_balls", "min_innings"):
        if entities[field] is not None:
            params[field] = entities[field]

    rules = _stats_rules(text, entities, base)
    selected = {field: answers.get(name) for field, name in (
        ("discipline", "discipline"), ("group_by", "group_by"), ("sort", "sort_metric"), ("order", "order"),
    )}

    def candidate(field: str, default: str) -> str:
        answer = selected[field]
        local = rules[field] or base.get(field)
        if answer:
            return answer["choice"]
        return str(local).strip().lower() if local else default

    discipline = candidate("discipline", "batting")
    if discipline not in statsguru.GROUPS:
        unresolved.append("discipline")
        discipline = "batting"
        selected["discipline"] = None

    groups = statsguru.GROUPS[discipline]
    group = candidate("group_by", groups[0])
    if group == "player" and discipline == "partnerships":
        group = "pair"
    elif group not in groups:
        unresolved.append("group_by")
        alternatives = (rules["group_by"], base.get("group_by"), groups[0])
        group = next(value for value in alternatives if value in groups)
        selected["group_by"] = None

    # The API derives its sort keys from the row shape, including individual innings.
    if group == "match_innings":
        _, fields = statsguru._match_rows(discipline)
    else:
        _, fields = statsguru._grouped_rows(discipline, group)
    sort = candidate("sort", statsguru.DEFAULT_SORT[discipline])
    if sort not in fields:
        unresolved.append("sort")
        alternatives = (rules["sort"], base.get("sort"), statsguru.DEFAULT_SORT[discipline])
        sort = next(value for value in alternatives if value in fields)
        selected["sort"] = None

    order = candidate("order", "desc")
    if order not in ("asc", "desc"):
        unresolved.append("order")
        order = "desc"
        selected["order"] = None
    params.update(discipline=discipline, group_by=group, sort=sort, order=order)

    for field in ("min_balls", "min_innings", "limit", "season_from", "season_to", "over_from", "over_to", "innings"):
        if field not in params:
            continue
        value = params[field]
        if isinstance(value, str) and re.fullmatch(r"\d+", value.strip()):
            value = int(value)
        if type(value) is not int or value < 0:
            params.pop(field)
            unresolved.append(field)
        else:
            params[field] = value
    for field in _FILTER_FIELDS:
        if field not in params:
            continue
        try:
            value = params[field]
            validated = getattr(Filters.build(**{field: value}), field)
            if validated is None:
                params.pop(field)
            else:
                params[field] = validated
        except (BadRequest, AttributeError, TypeError):
            params.pop(field)
            unresolved.append(field)
    for start, end in (("season_from", "season_to"), ("over_from", "over_to")):
        if start in params and end in params and params[start] > params[end]:
            unresolved.extend((start, end))
            del params[start], params[end]
    if "player_id" in params:
        if isinstance(params["player_id"], str) and params["player_id"].strip():
            params["player_id"] = params["player_id"].strip()
        else:
            params.pop("player_id")
            unresolved.append("player_id")
    return params, unresolved, selected


def compile_statsguru_query(text: str, existing_filters: dict | None = None) -> dict:
    """Compile natural-language IPL questions into valid Statsguru route parameters."""
    entities = extract_entities(text)
    questions = {
        "discipline": _choice("Which statistical discipline should be queried?", _criteria(statsguru.GROUPS)),
        "group_by": _choice("Which dimension should group results? Use player for default player or pair rows.",
                            _criteria(statsguru.GROUPS["batting"])),
        "sort_metric": _choice("Which metric is the primary requested sort?", _criteria(dict.fromkeys(_STATS_METRICS.values()))),
        "order": _choice("Which sort direction is intended?", {"desc": "Largest first", "asc": "Smallest first"}),
    }
    decision = _decide("statsguru", text, questions, existing_filters) if text.strip() else _rules("empty_input")
    params, unresolved, selected = _compile_stats(text, entities, existing_filters, _answers(decision))
    decision["applied_fields"] = [field for field, answer in selected.items() if answer]
    return {
        "status": "clarify" if unresolved or not text.strip() else "resolved",
        "params": params, "chips": [_chip(field, value, selected.get(field)) for field, value in params.items()],
        "unresolved": unresolved, "target_hash": _hash("statsguru", query=params), "decision": decision,
    }


_SCENARIO_PATTERNS = {
    r"\b(?:impact[ -]+(?:sub(?:stitute)?|player))\b(?![ -]+era)": "impact_sub",
    r"\b(?:twins?|similar(?:\s+players?)?|like-for-like|lookalikes?|players? like)\b": "find_twins",
    r"\b(?:season (?:simulator|simulation|what[ -]if)|simulate (?:the |this |an? |ipl )*season|"
    r"project(?:ed)? standings|playoff odds|what[ -]if\b.*\b(?:season|standings|qualif(?:y|ies)|lose|lost|without))\b": "season_whatif",
    r"\b(?:simulat\w*|monte[ -]carlo|play out)\b": "match_sim",
    r"\b(?:replace|replacement|swap|fill (?:the |a )?(?:gap|slot)|"
    r"roster (?:swap|change)|squad[ -]gaps?|who (?:should|could) replace)\b": "roster_swap",
    r"\b(?:shortlist|gems?|bargains?|auction targets?|undervalued|recruit|auction optimizer|"
    r"who (?:can|could|should) (?:we |they )?(?:buy|sign|bid for))\b": "shortlist",
}


def _scenario_action(text: str, entities: dict) -> str:
    action = _pattern_value(text, _SCENARIO_PATTERNS)
    if action:
        return action
    if _matches(text, r"\bwhat[ -]if\b") and entities["teams"] and entities["players"]:
        return "season_whatif"
    if entities["role"] and (entities["max_cr"] is not None or entities["max_age"] is not None):
        return "shortlist"
    return "unsupported"


def _strategy(text: str, entities: dict, context: dict) -> str:
    if _matches(text, r"\b(?:win[ -]now|(?:next|one|1)[ -](?:year|season)|1yr|immediate impact)\b"):
        return "win_now"
    if _matches(text, r"\b(?:future|long[ -]term|(?:three|3)[ -](?:year|season)s?|3yr)\b") or entities["max_age"]:
        return "future_3yr"
    if entities["max_cr"] is not None or _matches(text, r"\b(?:cheapest|budget|cheap|value per crore|bargains?)\b"):
        return "budget_value"
    saved = context.get("strategy")
    return saved if isinstance(saved, str) and saved in STRATEGIES else "balanced"


_SCENARIO_FIELDS = ("role", "phase", "bowling_type", "bowling_category", "nationality", "max_cr", "max_age",
                    "season_from", "season_to")


def _scenario_draft(text: str, action: str, strategy: str, entities: dict, context: dict) -> tuple[dict, list[str]]:
    draft = {field: entities[field] for field in _SCENARIO_FIELDS if entities[field] is not None}
    if action == "unsupported":
        return {}, []
    draft["strategy"] = strategy
    for field in (*_SCENARIO_FIELDS, "team", "ground"):
        if field in context and type(context[field]) in (str, int, float):
            draft.setdefault(field, context[field])
    if entities["team"]:
        draft["team"] = entities["team"]
    if entities["grounds"]:
        draft["ground"] = entities["grounds"][0]
    players = [player["player_id"] for player in entities["players"]]
    team_list = entities["teams"] or context.get("teams", [])
    teams = list(dict.fromkeys(team for team in team_list if isinstance(team, str))) if isinstance(team_list, list) else []
    unresolved = []
    if len(entities["grounds"]) > 1:
        unresolved.append("ground")
    if action == "find_twins":
        player_id = players[0] if players else context.get("player_id")
        if isinstance(player_id, str) and player_id:
            draft["player_id"] = player_id
        if not draft.get("player_id") or len(players) > 1:
            unresolved.append("player_id")
    elif action == "match_sim":
        draft.pop("team", None)
        if teams:
            draft["teams"] = teams[:2]
        if len(teams) != 2:
            unresolved.append("teams")
    elif action in {"roster_swap", "season_whatif"}:
        roster_change = _matches(text, r"\b(?:what[ -]if|lose|lost|drop|without|remove|add|sign|replace)\b")
        if (not draft.get("team") and (action == "roster_swap" or roster_change or players)) or len(entities["teams"]) > 1:
            unresolved.append("team")
        if players:
            adding = _matches(text, r"\b(?:add|adds|added|sign|signs|buy|buys|bring in|gain|gains)\b")
            draft["add_player_id" if adding else "remove_player_id"] = players[0]
            if len(players) > 1:
                draft["add_player_id"] = players[1]
            if len(players) > 2 or adding and len(players) > 1:
                unresolved.append("players")
        elif action == "roster_swap" and not draft.get("role"):
            unresolved.append("role_or_player")
        elif action == "season_whatif" and _matches(text, r"\b(?:lose|lost|drop|without|remove|add|sign|replace)\b"):
            unresolved.append("player_id")
    elif action == "impact_sub":
        if players:
            draft["player_id"] = players[0]
        if not draft.get("team") and not players:
            unresolved.append("team")
    return draft, unresolved


_ACTION_ROUTES = {
    "roster_swap": ("moneyball", {"mode": "roster"}),
    "find_twins": ("moneyball", {"mode": "twins"}),
    "shortlist": ("moneyball", {"mode": "board"}),
    "season_whatif": ("simulator", {"mode": "season"}),
    "match_sim": ("simulator", {"mode": "match"}),
    "impact_sub": ("war-room", {"mode": "impact-sub"}),
}


def _draft_query(draft: dict) -> dict:
    query = {key: value for key, value in draft.items() if key != "teams"}
    if teams := draft.get("teams"):
        query["team1"] = teams[0]
        if len(teams) > 1:
            query["team2"] = teams[1]
    return query


def parse_scenario(text: str, context: dict | None = None) -> dict:
    """Build a roster or simulation draft from a plain-English IPL scenario."""
    entities = extract_entities(text)
    questions = {
        "action": _choice("What kind of IPL front-office or simulation scenario is requested?", ACTIONS),
        "strategy": _choice("Which roster or valuation objective does the user prefer?", STRATEGIES),
    }
    decision = _decide("scenario", text, questions, context) if text.strip() else _rules("empty_input")
    answers = _answers(decision)
    local_context = context or {}
    action = answers["action"]["choice"] if answers else _scenario_action(text, entities)
    strategy = answers["strategy"]["choice"] if answers else _strategy(text, entities, local_context)
    draft, unresolved = _scenario_draft(text, action, strategy, entities, local_context)
    tab, query = _ACTION_ROUTES.get(action, ("", {}))
    chips = [_chip("action", action, answers.get("action"))]
    chips.extend(_chip(field, value, answers.get(field)) for field, value in draft.items())
    if answers:
        decision["applied_fields"] = ["action", "strategy"] if draft else ["action"]
    return {
        "status": "unsupported" if not tab else "clarify" if unresolved else "resolved",
        "action": action, "draft": draft, "chips": chips, "unresolved": unresolved,
        "target_hash": _hash(tab, query=query | _draft_query(draft)), "decision": decision,
    }


_COMMAND_ACTIONS = {
    "roster_swap": "moneyball_roster", "find_twins": "moneyball_twins", "shortlist": "moneyball_board",
    "season_whatif": "simulator_season", "match_sim": "simulator_match", "impact_sub": "war_room",
}
_COMMAND_PATTERNS = {
    r"\b(?:fact[ -]?check|verify|is (?:it|this|that) true|true or false|test (?:this |the )?claim)\b": "fact_check",
    r"\b(?:moneyball auction|auction(?:[ -]+(?:targets?|optimizer|planning|budget))?|bidding)\b": "moneyball_auction",
    r"\b(?:moneyball board|valuation(?:s)?|moneyball|war leaderboard|wins above replacement|fair value)\b": "moneyball_board",
    r"\b(?:war room|impact sub(?:stitute)? (?:lab|tool))\b": "war_room",
    r"\b(?:stats[ -]?guru|leader[ -]?boards?|statistics|stats|splits|records?)\b": "statsguru",
    r"\b(?:match[ -]?ups?|head[ -]to[ -]head|batter vs bowler)\b": "matchup",
    r"\b(?:compare|comparison|side[ -]by[ -]side|dna studio)\b": "compare",
    r"\b(?:player (?:directory|profile)|open players|go to players)\b": "entity_player",
    r"\b(?:team (?:directory|profile)|franchise (?:directory|profile)|open teams)\b": "entity_team",
    r"\b(?:ground (?:directory|profile)|venue profile|pitch report|open grounds)\b": "entity_ground",
}
_ENTITY_DESTINATIONS = {"players": "entity_player", "teams": "entity_team", "grounds": "entity_ground"}
_ROUTE_LABELS = {
    "entity_player": "Players", "entity_team": "Teams", "entity_ground": "Grounds", "compare": "Player comparison",
    "statsguru": "Statsguru", "fact_check": "Fact-Checker", "moneyball_board": "Moneyball Board",
    "moneyball_twins": "Moneyball Twins", "moneyball_roster": "Moneyball Roster",
    "moneyball_auction": "Moneyball Auction", "simulator_match": "Match Simulator", "simulator_season": "Season Simulator",
    "matchup": "Matchup Lab", "war_room": "War Room", "unsupported": "Unsupported command",
}


def _command_destination(text: str, entities: dict) -> str:
    explicit = _pattern_value(text, _COMMAND_PATTERNS)
    if explicit in {"fact_check", "matchup", "compare", "statsguru"}:
        return explicit
    scenario = _scenario_action(text, entities)
    if explicit == "moneyball_auction" and scenario in {"shortlist", "unsupported"}:
        return explicit
    if scenario in _COMMAND_ACTIONS:
        return _COMMAND_ACTIONS[scenario]
    if explicit:
        return explicit
    if _matches(text, r"\b(?:show|open|profile|page|go to)\b") and not _pattern_value(text, _STATS_METRICS):
        if kind := next((kind for kind in ("players", "teams", "grounds") if len(entities[kind]) == 1), None):
            return _ENTITY_DESTINATIONS[kind]
    versus = _matches(text, r"\b(?:v\.?|vs\.?|versus|against)\b")
    if versus and entities["players"] and entities["bowling_type"] and not _pattern_value(text, _STATS_METRICS):
        return "matchup"
    if len(entities["players"]) >= 2 and versus and not _pattern_value(text, _STATS_METRICS):
        return "matchup" if entities["phase"] else "compare"
    if _pattern_value(text, _STATS_METRICS) or _pattern_value(text, _STATS_GROUPS):
        if _matches(text, r"\b(?:always|never|usually|generally|consistently)\b") and _testable(text, entities):
            return "fact_check"
        return "statsguru"
    if _testable(text, entities):
        return "fact_check"
    return "unsupported"


def _local_lens(text: str, context: dict) -> str:
    if _matches(text, r"\b(?:win[ -]now|(?:one|1)[ -](?:year|season)|1yr|this season only)\b"):
        return "1yr"
    if _matches(text, r"\b(?:future value|long[ -]term|(?:three|3)[ -](?:year|season)s?|3yr)\b"):
        return "3yr"
    value = context.get("lens")
    return value if isinstance(value, str) and value in LENSES else "unspecified"


def _command_route(destination: str, text: str, entities: dict, context: dict, lens: str) -> tuple:
    players, teams, grounds = (entities[field] for field in ("players", "teams", "grounds"))
    rests, query, unresolved = [], {}, []
    if destination.startswith("entity_"):
        tab = {"entity_player": "players", "entity_team": "teams", "entity_ground": "grounds"}[destination]
        choices = entities[tab]
        if choices:
            rests = [choices[0]["player_id"] if tab == "players" else choices[0]]
        if len(choices) > 1:
            unresolved.append(tab)
    elif destination == "statsguru":
        tab = "statsguru"
        existing = context.get("existing_filters")
        query, unresolved, _ = _compile_stats(text, entities, existing if isinstance(existing, dict) else None, {})
    elif destination == "fact_check":
        tab = "fact-check"
        claim = re.sub(r"^\s*(?:fact[ -]?check|verify(?: this claim)?|is it true(?: that)?)[\s:,-]+", "", text,
                       flags=re.IGNORECASE)
        if claim.strip() and _command_destination_is_claim(claim):
            query["claim"] = claim.strip()
    elif destination == "compare":
        tab = "compare"
        ids = [player["player_id"] for player in players[:4]]
        if ids:
            query["ids"] = ",".join(ids)
        if len(ids) == 1 or len(players) > 4:
            unresolved.append("players")
        if _matches(text, r"\b(?:bowling|bowlers?)\b"):
            query["role"] = "bowling"
    elif destination == "matchup":
        tab = "matchup"
        if players:
            query.update(batter=players[0]["player_id"], batter_name=players[0]["display_name"])
        if len(players) >= 2:
            query.update(bowler=players[1]["player_id"], bowler_name=players[1]["display_name"])
        for field in ("bowling_type", "phase", "innings"):
            if entities[field] is not None:
                query[field] = entities[field]
        if grounds:
            query["venue"] = grounds[0]
        if (len(players) == 1 and not entities["bowling_type"]) or len(players) > 2:
            unresolved.append("matchup")
    elif destination == "moneyball_auction":
        tab = "moneyball"
        draft, unresolved = _scenario_draft(text, "shortlist", _strategy(text, entities, context), entities, context)
        query = {"mode": "auction", **_draft_query(draft)}
    elif destination in _COMMAND_ACTIONS.values():
        action = next(action for action, route in _COMMAND_ACTIONS.items() if route == destination)
        tab, defaults = _ACTION_ROUTES[action]
        draft, unresolved = _scenario_draft(text, action, _strategy(text, entities, context), entities, context)
        if destination == "war_room" and _scenario_action(text, entities) != "impact_sub":
            query, unresolved = {}, []
        else:
            query = defaults | _draft_query(draft)
        if destination == "simulator_match" and not teams and re.fullmatch(r"\s*(?:match )?simulator\s*", text, flags=re.IGNORECASE):
            unresolved = []
    else:
        tab = ""
    if tab == "moneyball" and lens != "unspecified":
        query["lens"] = lens
    return tab, rests, {key: str(value) for key, value in query.items() if value is not None and value != ""}, unresolved


def _command_destination_is_claim(text: str) -> bool:
    return not re.fullmatch(r"(?:fact[ -]?check(?:er)?|verify(?: a claim)?)", text.strip(), flags=re.IGNORECASE)


def _summary(destination: str, entities: dict) -> str:
    label = _ROUTE_LABELS[destination]
    if destination == "unsupported":
        return label
    players = [player["display_name"] for player in entities["players"]]
    subjects = (entities["teams"] if destination == "entity_team" else
                entities["grounds"] if destination == "entity_ground" else
                players or entities["teams"] or entities["grounds"])
    if subjects:
        label += " · " + " / ".join(subjects[:3])
    if destination.startswith("moneyball_") and entities["max_cr"] is not None:
        label += f" (under ₹{entities['max_cr']:g} Cr)"
    return label


def route_command(text: str, context: dict | None = None) -> dict:
    """Resolve a command bar query to a canonical CreaseCheck route."""
    entities = extract_entities(text)
    local_context = context or {}
    exact = entities["exact_entity"]
    if exact:
        decision = _rules("exact_entity")
        destination = _ENTITY_DESTINATIONS[exact]
    elif not text.strip():
        decision = _rules("empty_input")
        destination = "unsupported"
    else:
        questions = {
            "destination": _choice("Which CreaseCheck feature best answers the user?", DESTINATIONS),
            "is_question_or_claim": _noul("Is this a natural-language question or a testable claim rather than a bare name or navigation command?"),
            "lens": _choice("Which valuation horizon is explicitly requested?", LENSES),
        }
        decision = _decide("command", text, questions, context)
        destination = _command_destination(text, entities)
    answers = _answers(decision)
    if answers:
        destination = answers["destination"]["choice"]
    lens = answers["lens"]["choice"] if answers else _local_lens(text, local_context)
    tab, rest, query, unresolved = _command_route(destination, text, entities, local_context, lens)
    alternatives = []
    for alternative in _alternatives(answers.get("destination")):
        value = alternative["value"]
        alt_tab, alt_rest, alt_query, _ = _command_route(value, text, entities, local_context, lens)
        alternatives.append({**alternative, "destination": value, "label": _ROUTE_LABELS[value],
                             "target_hash": _hash(alt_tab, alt_rest, alt_query)})
    chips = [_chip("destination", destination, answers.get("destination"), label="Destination")]
    if answers:
        decision["applied_fields"] = ["destination"]
    if lens != "unspecified" and tab == "moneyball":
        chips.append(_chip("lens", lens, answers.get("lens"), label="Valuation horizon"))
        if answers:
            decision["applied_fields"].append("lens")
    for field in ("players", "teams", "grounds", "phase", "role", "nationality", "max_cr", "max_age"):
        value = entities[field]
        if field == "players":
            value = [player["display_name"] for player in value]
        if value is not None and value != []:
            chips.append(_chip(field, value))
    return {
        "status": ("clarify" if unresolved or alternatives or (tab and chips[0]["uncertain"])
                   else "resolved" if tab else "unsupported"),
        "destination": destination, "route_tab": tab, "route_rest": rest, "route_query": query,
        "target_hash": _hash(tab, rest, query), "summary": _summary(destination, entities),
        "chips": chips, "alternatives": alternatives, "entities": entities, "decision": decision,
    }
