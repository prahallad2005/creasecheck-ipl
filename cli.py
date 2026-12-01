"""`creasecheck`: the CreaseCheck directory, models and fact-checker in a terminal.

Every subcommand calls the same function the web API serves (`api.main`), so the
numbers here and in the app cannot drift apart, and `--json` prints that payload
for scripts. Names are resolved with the app's own search, so "kohli", "sky" and
"chepauk" work the way they do in the search box.

Exit codes: 0 success, 2 bad input (unknown player or ground, invalid option),
1 anything else (database not built, models not trained).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import textwrap
from typing import Any, Callable, Sequence

PROG = "creasecheck"
EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2

IMPACT_SORT_CHOICES = ["total_wpa", "clutch_wpa", "raa", "true_sr_delta", "true_econ_delta", "impact_rating"]
VERDICT_COLORS = {"CONFIRMED": "green", "BUSTED": "red", "PARTIALLY TRUE": "yellow"}
ADVANTAGE_COLORS = {"Batter": "green", "Bowler": "red"}
DIRECTIONS = {"positive": "praise", "negative": "criticism", "null": "no difference"}
ORDINALS = {1: "1st", 2: "2nd"}
IMPACT_LEGEND = (
    "RAA = runs above average: runs beyond what an average player would produce in the same situations "
    "(era, ground, phase, wickets down). WPA = win probability added, in wins: how far the player's balls "
    "moved the team's chance of winning. Clutch WPA counts only balls where the match was in the balance. "
    "Rating is a 0-100 percentile among the players of that role who meet the minimum balls."
)


class UsageError(Exception):
    """Input the user can fix by changing the command (exit code 2)."""


# --------------------------------------------------------------------------- terminal output


class Style:
    CODES = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "cyan": "36"}

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def __call__(self, text: str, *names: str) -> str:
        if not self.enabled or not names:
            return text
        return f"\033[{';'.join(self.CODES[n] for n in names)}m{text}\033[0m"


def _windows_ansi_ok() -> bool:
    """Older Windows consoles print escape codes literally unless VT processing is switched on."""
    if os.name != "nt":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:  # noqa: BLE001 - colour is optional, never worth failing for
        return False


def _use_color(args: argparse.Namespace) -> bool:
    if args.no_color or args.json or os.environ.get("NO_COLOR"):
        return False
    return sys.stdout.isatty() and _windows_ansi_ok()


def _width() -> int:
    return max(60, min(shutil.get_terminal_size((100, 24)).columns, 100))


def _int(v: Any) -> str:
    return "-" if v is None else f"{int(v):,}"


def _num(v: Any, digits: int = 1) -> str:
    return "-" if v is None else f"{float(v):.{digits}f}"


def _signed(v: Any, digits: int = 1) -> str:
    return "-" if v is None else f"{float(v):+.{digits}f}"


def _pct(fraction: Any, digits: int = 1) -> str:
    return "-" if fraction is None else f"{100 * float(fraction):.{digits}f}"


def _table(columns: Sequence[str], rows: Sequence[Sequence[str]], style: Style) -> str:
    """Plain-text table. A column named with a leading "<" is left-aligned; the rest are right-aligned."""
    left = [c.startswith("<") for c in columns]
    heads = [c.lstrip("<") for c in columns]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(heads)]

    def line(cells: Sequence[str]) -> str:
        return "  ".join(c.ljust(w) if is_left else c.rjust(w) for c, w, is_left in zip(cells, widths, left)).rstrip()

    head = [style(line(heads), "bold"), style("  ".join("-" * w for w in widths), "dim")] if any(heads) else []
    return "\n".join(head + [line(r) for r in rows])


def _section(title: str, style: Style) -> str:
    return "\n" + style(title, "bold", "cyan")


def _wrap(text: str, indent: str = "  ") -> str:
    return textwrap.fill(text, width=_width(), initial_indent=indent, subsequent_indent=indent)


def _field(label: str, value: str, style: Style, note: str = "") -> str:
    """One "label   value" line; a long value wraps under itself, not under the label."""
    pad = 15
    body = textwrap.fill(value, width=_width(), initial_indent=" " * pad, subsequent_indent=" " * pad).lstrip()
    line = f"  {style(label.ljust(pad - 2), 'bold')}{body}"
    return f"{line}  {style(note, 'dim')}" if note else line


def _emit_json(payload: Any) -> None:
    from api.db import clean

    # ASCII-only so the output survives a Windows pipe (cp1252) byte for byte.
    print(json.dumps(clean(payload), indent=2, allow_nan=False, ensure_ascii=True))


# --------------------------------------------------------------------------- name resolution


def _resolve_player(text: str, role: str = "player") -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A player id or anything the search box understands -> (player row, other candidates)."""
    from api import queries as q
    from api.search import search

    text = text.strip()
    if not text:
        raise UsageError(f"{role} name is empty")
    by_id = q.player_meta(text)
    if by_id is not None:
        return by_id, []
    found = search(text, 5)
    if not found["players"]:
        hint = ""
        if found["grounds"]:
            hint = f" It matches the ground '{found['grounds'][0]['venue_canonical']}': try `{PROG} ground`."
        raise UsageError(f"no {role} matches '{text}'.{hint}")
    best, *others = found["players"]
    return q.player_meta(best["player_id"]), others


def _resolve_ground(text: str) -> str:
    """A venue name, city or nickname ("chepauk") -> the venue_canonical the database uses."""
    from api import queries as q
    from api.search import search

    wanted = text.strip().lower()
    if not wanted:
        raise UsageError("ground name is empty")
    exact = next((g["venue_canonical"] for g in q.grounds_list() if g["venue_canonical"].lower() == wanted), None)
    if exact is not None:
        return exact
    found = search(text, 5)
    if not found["grounds"]:
        hint = ""
        if found["players"]:
            hint = f" It matches the player '{found['players'][0]['full_name']}': try `{PROG} player`."
        raise UsageError(f"no ground matches '{text}'.{hint}")
    return found["grounds"][0]["venue_canonical"]


def _resolve_bowling(text: str | None, allow_category: bool) -> tuple[str | None, str | None]:
    """--bowling-type -> (bowling_type, bowling_category), ignoring case, spaces and hyphens.

    Text that matches nothing is passed through unchanged so the API's own
    validation rejects it with its list of accepted values.
    """
    from api import queries as q

    if text is None:
        return None, None

    def key(s: str) -> str:
        return re.sub(r"[^a-z]", "", s.lower())

    wanted = key(text)
    category = next((c for c in ("Pace", "Spin") if key(c) == wanted), None)
    if category is not None:
        if not allow_category:
            raise UsageError(
                f"'{text}' is a whole category; a matchup needs one bowling type: "
                + ", ".join(b for b in q.BOWLING_TYPES if b != "Unknown")
            )
        return None, category
    return next((b for b in q.BOWLING_TYPES if key(b) == wanted), text), None


# --------------------------------------------------------------------------- verify


def cmd_verify(args: argparse.Namespace, style: Style) -> int:
    from pydantic import ValidationError

    from api import main as api
    from api.schemas import FactCheckRequest

    try:
        request = FactCheckRequest(claim=" ".join(args.claim))
    except ValidationError as exc:
        raise UsageError("; ".join(e["msg"] for e in exc.errors())) from exc
    result = api.fact_check(request)
    if args.json:
        _emit_json(result)
    else:
        print(_verdict_card(result, style))
    return EXIT_OK


def _verdict_card(r: dict[str, Any], style: Style) -> str:
    verdict, confidence = r["verdict"], r["confidence"]
    inner = min(_width(), 78) - 2
    right = f"Confidence: {confidence}"
    gap = " " * max(inner - 4 - len(verdict) - len(right), 2)
    rule = style("+" + "-" * inner + "+", "dim")
    bar = style("|", "dim")
    out = [rule, f"{bar}  {style(verdict, 'bold', VERDICT_COLORS.get(verdict, 'cyan'))}{gap}{right}  {bar}", rule]

    out.append(_field("Claim", r["claim"], style))
    intent = r.get("parsed_intent") or {}
    kind = (intent.get("claim_type") or "unsupported").replace("_", " ")
    if kind == "unsupported":
        # Nothing was tested, so a "praise/criticism" reading would describe a guess, not a result.
        out.append(_field("Read as", "not a claim this tool can test", style))
    else:
        direction = DIRECTIONS.get(intent.get("hypothesis"), intent.get("hypothesis") or "-")
        out.append(_field("Read as", f"{kind}; the claim was read as {direction}", style))
    out.append(_field("Headline", r["headline"], style))

    primary = r.get("primary_metric")
    if primary:
        unit = primary.get("unit") or ""
        out.append(_field(
            primary["label"],
            f"{_num(primary['actual'])}{unit} actual vs {_num(primary['baseline'])}{unit} baseline"
            f"  ({_signed(primary['delta'])}{unit})",
            style,
        ))
    stats = r.get("statistics")
    if stats:
        p = stats.get("p_value")
        p_text = "-" if p is None else "< 0.001" if p < 0.001 else f"{p:.3f}"
        z = stats.get("z_score")
        if z is not None:
            p_text += f"  (z = {z:+.2f})"
        out.append(_field("p-value", p_text, style, "chance of a gap this large by luck alone"))
        lo, hi = stats.get("ci_low"), stats.get("ci_high")
        ci = f"{_num(lo)} to {_num(hi)}" if lo is not None and hi is not None else "-"
        out.append(_field("95% CI", ci, style, "range the true figure most likely sits in"))
        out.append(_field("Sample size", f"{_int(stats.get('sample_size'))} {stats.get('sample_unit') or ''}".strip(), style))

    secondary = r.get("secondary_metrics") or []
    if secondary:
        rows = [[m["label"], _num(m["actual"]) + (m.get("unit") or ""), _num(m["baseline"]) + (m.get("unit") or ""),
                 _signed(m["delta"])] for m in secondary]
        out.append(_section("ALSO MEASURED", style))
        out.append(_table(["<Metric", "Actual", "Baseline", "Delta"], rows, style))

    out.append(_section("EXPLANATION", style))
    out.append(_wrap(r["explanation"]))
    return "\n".join(out)


# --------------------------------------------------------------------------- player

BAT_COLUMNS = ["Mat", "Balls", "Runs", "Outs", "Avg", "SR", "4s", "6s", "Dot%", "Bnd%"]
BOWL_COLUMNS = ["Mat", "Overs", "Runs", "Wkts", "Avg", "Econ", "SR", "Dot%", "Bnd%"]


def _bat_cells(r: dict[str, Any] | None) -> list[str]:
    if r is None:
        return ["-"] * len(BAT_COLUMNS)
    return [_int(r["innings"]), _int(r["balls"]), _int(r["runs"]), _int(r["dismissals"]), _num(r["average"]),
            _num(r["strike_rate"]), _int(r["fours"]), _int(r["sixes"]), _num(r["dot_pct"]), _num(r["boundary_pct"])]


def _bowl_cells(r: dict[str, Any] | None) -> list[str]:
    if r is None:
        return ["-"] * len(BOWL_COLUMNS)
    return [_int(r["innings"]), _num(r["overs"]), _int(r["runs_conceded"]), _int(r["wickets"]), _num(r["average"]),
            _num(r["economy"], 2), _num(r["strike_rate"]), _num(r["dot_pct"]), _num(r["boundary_pct"])]


def cmd_player(args: argparse.Namespace, style: Style) -> int:
    from fastapi import HTTPException

    from api import main as api
    from api.model_registry import ModelUnavailable

    meta, others = _resolve_player(" ".join(args.name))
    pid = meta["player_id"]
    ground = _resolve_ground(args.ground) if args.ground else None
    bowling_type, bowling_category = _resolve_bowling(args.bowling_type, allow_category=True)
    profile = api.player_profile(
        pid, ground=ground, bowling_type=bowling_type, bowling_category=bowling_category,
        innings=args.innings, phase=args.phase, season_from=None, season_to=None,
    )
    try:
        impact, impact_status, impact_error = api.impact_player(pid), "ok", None
    except ModelUnavailable as exc:
        impact, impact_status, impact_error = None, "unavailable", str(exc)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        impact, impact_status, impact_error = None, "no_data", str(exc.detail)

    if args.json:
        _emit_json({**profile, "impact": impact, "impact_status": impact_status, "impact_error": impact_error})
    else:
        print(_player_report(profile, impact, impact_error, others, style))
    return EXIT_OK


def _player_report(profile: dict[str, Any], impact: dict[str, Any] | None, impact_error: str | None,
                   others: list[dict[str, Any]], style: Style) -> str:
    p, filters, splits = profile["player"], profile["filters"], profile["splits"]
    out = [f"{style(p['full_name'], 'bold')}  {style('(' + p['name'] + ', id ' + p['player_id'] + ')', 'dim')}"]
    facts = [p.get("country"), p.get("playing_role"), p.get("batting_hand") and f"{p['batting_hand']} bat",
             p.get("bowling_type") not in (None, "Unknown") and p["bowling_type"],
             f"IPL {p['first_season']}-{p['last_season']}", f"{_int(p['matches_played'])} matches"]
    out.append("  " + " | ".join(f for f in facts if f))
    if others:
        names = ", ".join(f"{o['full_name']} ({o['player_id']})" for o in others[:3])
        out.append(style(f"  Other matches for that name: {names}", "dim"))

    filter_text = ", ".join(f"{k.replace('_', ' ')} = {v}" for k, v in filters.items())
    bat, bowl = profile["batting_summary"], profile["bowling_summary"]
    for title, summary, columns, cells in (("BATTING", bat, BAT_COLUMNS, _bat_cells),
                                           ("BOWLING", bowl, BOWL_COLUMNS, _bowl_cells)):
        if summary["overall"] is None:
            continue
        rows = [["Career", *cells(summary["overall"])]]
        if filters:
            rows.append(["Filtered", *cells(summary["filtered"])])
        out.append(_section(title, style))
        out.append(_table(["<", *columns], rows, style))
    if filters:
        out.append(style(_wrap(
            f"Filtered = {filter_text}. Each split below keeps these filters except the one it breaks down "
            "(the phase table still shows every phase, the ground tables every ground)."), "dim"))

    vs_type = [r for r in splits["by_bowling_type"] if r["bowling_type"] != "Unknown"]
    if vs_type:
        out.append(_section("BATTING vs BOWLING TYPE", style))
        out.append(_table(["<Bowling type", *BAT_COLUMNS], [[r["bowling_type"], *_bat_cells(r)] for r in vs_type], style))
        out.append(style("  Outs here are dismissals credited to the bowler (run-outs not counted).", "dim"))

    for role, title, columns, cells in (("batting", "BATTING", BAT_COLUMNS, _bat_cells),
                                        ("bowling", "BOWLING", BOWL_COLUMNS, _bowl_cells)):
        phases = [r for r in splits["by_phase"] if r["role"] == role]
        if phases:
            out.append(_section(f"{title} BY PHASE", style))
            out.append(_table(["<Phase", *columns], [[r["phase"], *cells(r)] for r in phases], style))
    for role, title, columns, cells in (("batting", "BATTING", BAT_COLUMNS, _bat_cells),
                                        ("bowling", "BOWLING", BOWL_COLUMNS, _bowl_cells)):
        grounds = [r for r in splits["by_ground"] if r["role"] == role][:5]
        if grounds:
            out.append(_section(f"TOP GROUNDS, {title} (most balls)", style))
            out.append(_table(["<Ground", *columns], [[r["venue_canonical"], *cells(r)] for r in grounds], style))

    out.append(_section("IMPACT (whole career, adjusted for era, ground and match situation)", style))
    if impact is None:
        out.append(f"  Not available: {impact_error}")
        return "\n".join(out)
    rows = []
    if impact["batting"]:
        b = impact["batting"]
        rows.append(["Batting", _int(b["matches"]), f"SR {_num(b['raw_sr'])}", _num(b["expected_sr"]),
                     _signed(b["true_sr_delta"]), _signed(b["batting_raa"]), _signed(b["total_wpa"], 2),
                     _signed(b["clutch_wpa"], 2), _num(b["impact_rating"])])
    if impact["bowling"]:
        w = impact["bowling"]
        rows.append(["Bowling", _int(w["matches"]), f"Econ {_num(w['raw_econ'], 2)}", _num(w["expected_econ"], 2),
                     _signed(w["true_econ_delta"], 2), _signed(w["bowling_raa"]), _signed(w["total_wpa"], 2),
                     _signed(w["clutch_wpa"], 2), _num(w["impact_rating"])])
    out.append(_table(["<Role", "Mat", "Actual", "Expected", "Delta", "RAA", "WPA", "Clutch WPA", "Rating"], rows, style))
    out.append(style(_wrap(IMPACT_LEGEND + " For bowling, a negative Delta (fewer runs an over than expected) is good."), "dim"))
    if filters:
        out.append(style("  Impact covers the whole career; the filters above do not apply to it.", "dim"))
    return "\n".join(out)


# --------------------------------------------------------------------------- matchup


def cmd_matchup(args: argparse.Namespace, style: Style) -> int:
    from api import main as api

    batter, _ = _resolve_player(" ".join(args.batter), "batter")
    bowler = _resolve_player(args.bowler, "bowler")[0] if args.bowler else None
    bowling_type, _ = _resolve_bowling(args.bowling_type, allow_category=False)
    ground = _resolve_ground(args.ground) if args.ground else None
    result = api.matchups(
        batter_id=batter["player_id"], bowler_id=bowler["player_id"] if bowler else None,
        bowling_type=bowling_type, venue_canonical=ground, phase=args.phase, innings=args.innings,
    )
    if args.json:
        _emit_json(result)
    else:
        print(_matchup_report(result, args, style))
    return EXIT_OK


def _matchup_report(r: dict[str, Any], args: argparse.Namespace, style: Style) -> str:
    batter, opp, ctx = r["batter"], r["opponent"], r["context"]
    opp_text = f"{opp['label']} ({opp['bowling_type']})" if opp["type"] == "bowler" else f"{opp['label']} bowling"
    out = [style(f"{batter['full_name']} ({batter['batting_hand']}) vs {opp_text}", "bold")]

    def history_cells(h: dict[str, Any]) -> list[str]:
        return [_int(h["balls"]), _int(h["runs"]), _int(h["dismissals"]), _num(h["strike_rate"]), _num(h["average"]),
                _num(h["dot_pct"]), _num(h["boundary_pct"])]

    given = [v for v in (ctx["venue_canonical"], args.phase and ctx["phase"],
                         args.innings and f"{ORDINALS[ctx['innings']]} innings") if v]
    rows = [["All IPL meetings", *history_cells(r["head_to_head"])]]
    if given:
        rows.append(["With your filters", *history_cells(r["head_to_head_in_context"])])
    rows += [[f"  {p['phase']}", *history_cells(p)] for p in r["by_phase"]]
    out.append(_section("HEAD TO HEAD (what actually happened)", style))
    out.append(_table(["<", "Balls", "Runs", "Outs", "SR", "Avg", "Dot%", "Bnd%"], rows, style))
    if given:
        out.append(style(f"  Your filters: {', '.join(given)}. The phase rows keep the ground and innings filters.", "dim"))

    out.append(_section("PREDICTION (Empirical-Bayes)", style))
    pred = r["predicted"]
    if pred is None:
        out.append(f"  Not available: {r.get('model_error') or 'matchup model not loaded'}")
        return "\n".join(out)
    defaults = [name for name, was_given in (("phase", args.phase), ("innings", args.innings)) if not was_given]
    where = f"{ctx['phase']} overs, {ORDINALS[ctx['innings']]} innings, {ctx['venue_canonical'] or 'any ground'}"
    out.append(f"  For: {where}" + (f"  {style('(' + ' and '.join(defaults) + ' not given, so the default is used)', 'dim')}"
                                    if defaults else ""))
    here, league = r.get("context_baseline") or {}, r.get("league_baseline") or {}
    lo, hi = pred["expected_strike_rate_ci"]
    rows = [
        ["Strike rate", _num(pred["expected_strike_rate"]), _num(here.get("strike_rate")), _num(league.get("strike_rate"))],
        ["  95% CI", f"{_num(lo)} to {_num(hi)}", "", ""],
        ["Dismissal % per ball", _pct(pred["dismissal_prob_per_ball"], 2), _pct(here.get("dismissal_prob"), 2),
         _pct(league.get("dismissal_prob"), 2)],
        ["  Balls per dismissal", _num(pred["expected_balls_per_dismissal"]), "", ""],
        ["Boundary %", _pct(pred["boundary_prob"]), _num(here.get("boundary_pct")), _num(league.get("boundary_pct"))],
        ["Dot ball %", _pct(pred["dot_prob"]), _num(here.get("dot_pct")), _num(league.get("dot_pct"))],
    ]
    out.append(_table(["<Per ball", "Predicted", "Typical here", "League"], rows, style))
    label = pred["advantage_label"]
    color = next((c for word, c in ADVANTAGE_COLORS.items() if word in label), "yellow")
    out.append(f"\n  {style('Advantage', 'bold')}    {style(label, 'bold', color)}  "
               f"(score {_signed(pred['advantage_score'], 3)}; -1 is all bowler, +1 all batter)")
    out.append(f"  {style('Reliability', 'bold')}  {pred['sample_reliability']}  "
               f"({_int(r['historical']['balls'])} balls of direct history behind it)")
    out.append(style(_wrap(
        "The prediction blends this pair's own history with the batter's and bowler's wider records, leaning on the "
        "wider records more when the direct history is short. \"Typical here\" is an average batter in the same phase, "
        "innings and ground."), "dim"))
    return "\n".join(out)


# --------------------------------------------------------------------------- impact


def cmd_impact(args: argparse.Namespace, style: Style) -> int:
    from api import main as api

    result = api.impact_leaderboard(
        role=args.role, sort=args.sort, min_balls=args.min_balls, season_from=None, season_to=None, limit=args.limit,
    )
    if args.json:
        _emit_json(result)
        return EXIT_OK
    batting = result["role"] == "batting"
    players = result["players"]
    title = f"IMPACT & CLUTCH LEADERBOARD, {result['role']}"
    print(style(title.upper(), "bold", "cyan"))
    # The model reads either "delta" sort as the one that exists for the role (strike rate for
    # batters, economy for bowlers), so the header names what the rows are really ordered by.
    sort_label = {
        "total_wpa": "WPA", "clutch_wpa": "Clutch WPA", "raa": "RAA", "impact_rating": "Rating",
        "true_sr_delta": "SR +/-" if batting else "Econ +/- (lowest first)",
        "true_econ_delta": "SR +/-" if batting else "Econ +/- (lowest first)",
    }.get(result["sort"], result["sort"])
    print(style(f"  sorted by {sort_label}, at least {_int(result['min_balls'])} balls, top {len(players)}", "dim"))
    if batting:
        columns = ["#", "<Player", "Mat", "Runs", "Balls", "SR", "Exp SR", "SR +/-", "RAA", "WPA", "Clutch", "Rating"]
        rows = [[str(i), r["full_name"], _int(r["matches"]), _int(r["runs"]), _int(r["balls"]), _num(r["raw_sr"]),
                 _num(r["expected_sr"]), _signed(r["true_sr_delta"]), _signed(r["batting_raa"]),
                 _signed(r["total_wpa"], 2), _signed(r["clutch_wpa"], 2), _num(r["impact_rating"])]
                for i, r in enumerate(players, 1)]
    else:
        columns = ["#", "<Player", "<Type", "Mat", "Balls", "Wkts", "Econ", "Exp Econ", "Econ +/-", "RAA", "WPA",
                   "Clutch", "Rating"]
        rows = [[str(i), r["full_name"], r["bowling_type"] or "-", _int(r["matches"]), _int(r["balls"]),
                 _int(r["wickets"]), _num(r["raw_econ"], 2), _num(r["expected_econ"], 2),
                 _signed(r["true_econ_delta"], 2), _signed(r["bowling_raa"]), _signed(r["total_wpa"], 2),
                 _signed(r["clutch_wpa"], 2), _num(r["impact_rating"])]
                for i, r in enumerate(players, 1)]
    if not players:
        print(f"  No {result['role']} records with at least {_int(result['min_balls'])} balls.")
        return EXIT_OK
    print(_table(columns, rows, style))
    delta_note = ("SR +/- is actual strike rate minus the expected one." if batting else
                  "Econ +/- is actual economy minus the expected one, so negative is good.")
    print(style(_wrap(f"{delta_note} {IMPACT_LEGEND}"), "dim"))
    return EXIT_OK


# --------------------------------------------------------------------------- ground


def cmd_ground(args: argparse.Namespace, style: Style) -> int:
    from api import main as api

    detail = api.ground_detail(_resolve_ground(" ".join(args.name)))
    if args.json:
        _emit_json(detail)
        return EXIT_OK
    g = detail
    out = [style(g["venue_canonical"], "bold"),
           f"  {_int(g['matches'])} IPL matches, {g['first_season']}-{g['last_season']}"]
    top = g.get("highest_total") or {}
    rows = [
        ["Average 1st-innings score", _num(g["avg_first_innings"])],
        ["Average 2nd-innings score", _num(g["avg_second_innings"])],
        ["Highest total", f"{_int(top.get('runs'))} ({top.get('team')}, {top.get('season')})" if top else "-"],
        ["Chasing side wins %", _num(g["chase_win_pct"])],
        ["Side batting first wins %", _num(g["bat_first_win_pct"])],
        ["Toss winner chooses to field %", _num(g["toss_field_pct"])],
        ["Toss winner wins the match %", _num(g["toss_winner_win_pct"])],
    ]
    out.append(_section("SUMMARY", style))
    out.append(_table(["<", "<"], rows, style))

    if g["pace_vs_spin"]:
        out.append(_section("PACE vs SPIN", style))
        out.append(_table(
            ["<Bowling", "Overs", "Runs", "Wkts", "Econ", "SR", "Avg", "Dot%", "Bnd%", "Overs %", "Wkts %"],
            [[c["bowling_category"], _num(c["overs"]), _int(c["runs"]), _int(c["wickets"]), _num(c["economy"], 2),
              _num(c["strike_rate"]), _num(c["average"]), _num(c["dot_pct"]), _num(c["boundary_pct"]),
              _num(c["share_of_overs_pct"]), _num(c["wicket_share_pct"])] for c in g["pace_vs_spin"]],
            style,
        ))
        out.append(style("  Econ = runs conceded an over; SR = balls bowled per wicket.", "dim"))

    floor = g["min_balls_for_leaders"]
    if g["top_batters"]:
        out.append(_section(f"TOP BATTERS (most runs, at least {floor} balls here)", style))
        out.append(_table(["<Batter", *BAT_COLUMNS], [[r["full_name"], *_bat_cells(r)] for r in g["top_batters"]], style))
    if g["top_bowlers"]:
        out.append(_section(f"TOP BOWLERS (most wickets, at least {floor} balls here)", style))
        out.append(_table(["<Bowler", "<Type", *BOWL_COLUMNS],
                          [[r["full_name"], r["bowling_type"] or "-", *_bowl_cells(r)] for r in g["top_bowlers"]], style))
    print("\n".join(out))
    return EXIT_OK


def cmd_pacing(args: argparse.Namespace, style: Style) -> int:
    from api import main as api

    player, _ = _resolve_player(" ".join(args.name), role="batter")
    pacing = api.pacing_player(player["player_id"])
    if args.json:
        _emit_json(pacing)
        return EXIT_OK
    metrics = [
        ["True SR", _signed(pacing["true_sr_delta"])],
        ["True Avg", _signed(pacing["true_avg_delta"])],
        ["True Boundary (pp)", _signed(pacing["true_boundary_delta"])],
        ["True Dot (pp)", _signed(pacing["true_dot_delta"])],
        ["NBSR", _num(pacing["nbsr"])],
        ["Quadrant", pacing["kimber_quadrant"]],
    ]
    buckets = [
        [row["bucket"], _int(row["balls"]), _num(row["sr"]), _num(row["expected_sr"]),
         _signed(row["true_sr_delta"]), _num(row["boundary_pct"]), _num(row["dot_pct"])]
        for row in pacing["buckets"]
    ]
    print("\n".join([
        style(pacing["full_name"], "bold"),
        _section("JARROD KIMBER PACING", style),
        _table(["<", "<"], metrics, style),
        _section("BALLS-FACED PACING", style),
        _table(["<Bucket", "Balls", "SR", "Expected SR", "True SR", "Boundary %", "Dot %"], buckets, style),
    ]))
    return EXIT_OK


def cmd_simulate(args: argparse.Namespace, style: Style) -> int:
    from api import main as api
    from api.schemas import SimulateMatchRequest

    payload = api.simulator_presets()
    presets = payload["presets"]
    if args.list_presets:
        if args.json:
            _emit_json(payload)
        else:
            print(_table(["#", "<Preset", "<Venue"], [
                [str(i), p["name"], p["venue_canonical"]] for i, p in enumerate(presets)
            ], style))
        return EXIT_OK
    if not 0 <= args.preset < len(presets):
        raise UsageError(f"unknown preset {args.preset}. Use --list-presets to see the available presets.")
    preset = presets[args.preset]
    venue = _resolve_ground(args.venue) if args.venue is not None else preset["venue_canonical"]
    result = api.simulator_match(SimulateMatchRequest(**(
        preset | {"venue_canonical": venue, "era": args.era, "n_sims": args.sims}
    )))
    if args.json:
        _emit_json(result)
        return EXIT_OK

    sides = [result["team1"], result["team2"]]
    percentiles = ("p10_score", "p25_score", "median_score", "p75_score", "p90_score")
    scores = [
        [side["name"], _pct(side["win_prob"]), _num(side["avg_score"]), *(_num(side[k]) for k in percentiles)]
        for side in sides
    ]
    batting, bowling = [], []
    for side in sides:
        batters = sorted(side["batting_projections"], key=lambda p: p["avg_runs"], reverse=True)[:3]
        bowlers = sorted(side["bowling_projections"], key=lambda p: p["avg_wickets"], reverse=True)[:3]
        batting.extend([side["name"], p["full_name"], _num(p["avg_runs"]), _num(p["projected_sr"])] for p in batters)
        bowling.extend([side["name"], p["full_name"], _num(p["avg_wickets"]), _num(p["projected_econ"])] for p in bowlers)
    print("\n".join([
        style(preset["name"], "bold"),
        f"{result['venue_canonical']} | {result['era']} | {_int(result['n_sims'])} simulations",
        _section("WIN PROBABILITIES AND SCORE DISTRIBUTIONS", style),
        _table(["<Team", "Win %", "Avg", "P10", "P25", "Median", "P75", "P90"], scores, style),
        f"Tie probability  {_pct(result['tie_prob'])}%",
        _section("TOP PROJECTED BATTERS", style),
        _table(["<Team", "<Batter", "Avg runs", "SR"], batting, style),
        _section("TOP PROJECTED BOWLERS", style),
        _table(["<Team", "<Bowler", "Avg wickets", "Economy"], bowling, style),
    ]))
    return EXIT_OK


def cmd_war(args: argparse.Namespace, style: Style) -> int:
    from api import main as api

    result = api.moneyball_war(role=args.role, nationality=args.nationality, limit=args.limit)
    if args.json:
        _emit_json(result)
        return EXIT_OK

    print(style("IPL WINS ABOVE REPLACEMENT (WAR)", "bold", "cyan"))
    rows = [[str(rank), player["full_name"], player["primary_role"], player["country"],
             _num(player["total_war"], 2), _num(player["recent_war_per_season"], 2),
             _num(player["recent_fair_cr"], 2)]
            for rank, player in enumerate(result["players"], 1)]
    if rows:
        print(_table(["#", "<Player", "<Role", "<Country", "Career WAR", "Recent WAR/season", "Fair price (cr)"],
                     rows, style))
    else:
        print("No players match these filters.")
    return EXIT_OK


def cmd_season(args: argparse.Namespace, style: Style) -> int:
    from api import main as api
    from api.schemas import SimulateSeasonRequest

    overrides = None
    removed_name = None
    if any(value is not None for value in (args.remove_team, args.remove_player, args.replace_with)):
        if not args.remove_team or not args.remove_player:
            raise UsageError("Season overrides require both --remove-team and --remove-player.")
        removed, _ = _resolve_player(args.remove_player, "removed player")
        removed_name = removed["full_name"]
        overrides = {"team": args.remove_team.strip(), "remove_player_id": removed["player_id"]}
        if args.replace_with is not None:
            replacement, _ = _resolve_player(args.replace_with, "replacement player")
            overrides["replacement_player_id"] = replacement["player_id"]

    result = api.simulator_season(SimulateSeasonRequest(n_seasons=args.seasons, era=args.era, overrides=overrides))
    if args.json:
        _emit_json(result)
        return EXIT_OK

    print(style("IPL SEASON SIMULATION", "bold", "cyan"))
    print(f"{_int(result['n_seasons'])} seasons | {result['era']}")
    standings = result["standings"]
    rows = [[row["team"], _num(row["avg_wins"]), _num(row["avg_points"]), _signed(row["avg_nrr"], 2),
             _pct(row["playoff_prob"]), _pct(row["top2_prob"]), _pct(row["final_prob"]), _pct(row["title_prob"])]
            for row in standings]
    print(_table(["<Team", "Avg wins", "Avg points", "NRR", "Playoff %", "Top 2 %", "Final %", "Title %"], rows, style))
    if applied := result["overrides_applied"]:
        team = applied["team"]
        xi = next(row["key_xi"] for row in standings if row["team"] == team)
        replacement_name = next(p["full_name"] for p in xi if p["player_id"] == applied["replacement_player_id"])
        comparison = next(row for row in result["baseline_comparison"] if row["team"] == team)
        print(_section(f"{team} what-if", style))
        print(f"{replacement_name} replaces {removed_name}")
        print(f"Change in average wins {_signed(comparison['avg_wins_delta'], 2)} | "
              f"Title probability {_signed(comparison['title_prob_delta'] * 100)} percentage points")
    return EXIT_OK


# --------------------------------------------------------------------------- argument parsing


def _bounded_int(low: int, high: int) -> Callable[[str], int]:
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"'{text}' is not a whole number") from None
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"must be between {low} and {high}")
        return value

    return parse


def _phase(text: str) -> str:
    from api import queries as q

    try:
        return q.normalize_phase(text)
    except q.BadRequest as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print the full result as JSON instead of tables")
    common.add_argument("--no-color", action="store_true", help="plain text, no colours (also: set NO_COLOR)")

    def context_options(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--ground", metavar="NAME", help='venue name, city or nickname, e.g. "chepauk"')
        sub.add_argument("--phase", type=_phase, metavar="{Powerplay,Middle,Death}", help="part of the innings")
        sub.add_argument("--innings", type=int, choices=[1, 2], help="1 = batting first, 2 = chasing")

    parser = argparse.ArgumentParser(
        prog=PROG,
        description="IPL ball-by-ball directory, models and commentator fact-checker in the terminal.",
        epilog=f'Examples: {PROG} verify "Kohli struggles against left-arm spin"   |   '
               f"{PROG} matchup kohli --bowler bumrah   |   {PROG} ground chepauk --json",
    )
    subs = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    verify = subs.add_parser("verify", parents=[common], help="fact-check a commentator's claim",
                             description="Fact-check a claim about a player, ground, bowling style, phase or era.")
    verify.add_argument("claim", nargs="+", help='the claim in plain English, e.g. "Chepauk is a spinners\' paradise"')
    verify.set_defaults(run=cmd_verify)

    player = subs.add_parser("player", parents=[common], help="career summary, splits and impact for one player",
                             description="Career batting and bowling, splits by bowling type, phase and ground, and impact.")
    player.add_argument("name", nargs="+", help='name, nickname or player id, e.g. "sky"')
    player.add_argument("--bowling-type", metavar="TYPE",
                        help='only balls against this bowling: Pace, Spin, or a type such as "Left-arm Orthodox"')
    context_options(player)
    player.set_defaults(run=cmd_player)

    matchup = subs.add_parser("matchup", parents=[common], help="a batter against one bowler or one bowling type",
                              description="Head-to-head history and the model's prediction for a batter against a "
                                          "bowler or a bowling type.")
    matchup.add_argument("batter", nargs="+", help="batter name, nickname or player id")
    opponent = matchup.add_mutually_exclusive_group(required=True)
    opponent.add_argument("--bowler", metavar="NAME", help="bowler name, nickname or player id")
    opponent.add_argument("--bowling-type", metavar="TYPE", help='a bowling type such as "Leg-spin" or "Left-arm Pace"')
    context_options(matchup)
    matchup.set_defaults(run=cmd_matchup)

    impact = subs.add_parser("impact", parents=[common], help="context-adjusted impact and clutch leaderboard",
                             description="Leaderboard of context-adjusted impact and clutch performance.")
    impact.add_argument("--role", choices=["batting", "bowling"], default="batting")
    impact.add_argument("--sort", choices=IMPACT_SORT_CHOICES, default="total_wpa")
    impact.add_argument("--limit", type=_bounded_int(1, 500), default=15, metavar="N", help="rows to show (default 15)")
    impact.add_argument("--min-balls", type=_bounded_int(0, 20000), default=250, metavar="N",
                        help="leave out players with fewer balls (default 250)")
    impact.set_defaults(run=cmd_impact)

    ground = subs.add_parser("ground", parents=[common], help="venue summary and its leading players",
                             description="Scoring, chasing and pace-versus-spin record at a ground, with its top players.")
    ground.add_argument("name", nargs="+", help='venue name, city or nickname, e.g. "wankhede"')
    ground.set_defaults(run=cmd_ground)

    pacing = subs.add_parser("pacing", parents=[common], help="Jarrod Kimber pacing profile for a batter")
    pacing.add_argument("name", nargs="+", help="batter name, nickname or player id")
    pacing.set_defaults(run=cmd_pacing)

    simulate = subs.add_parser("simulate", parents=[common], help="simulate a curated IPL match")
    simulate.add_argument("--preset", type=int, default=0, metavar="N", help="preset number (default 0)")
    simulate.add_argument("--venue", metavar="NAME", help="override the preset venue")
    simulate.add_argument("--era", choices=["impact_sub", "pre_impact_sub", "all_time"], default="impact_sub")
    simulate.add_argument("--sims", type=_bounded_int(100, 5000), default=1000, metavar="N",
                          help="number of simulations (default 1000)")
    simulate.add_argument("--list-presets", action="store_true", help="show the available presets")
    simulate.set_defaults(run=cmd_simulate)

    war = subs.add_parser("war", parents=[common], help="IPL wins above replacement and fair auction prices")
    war.add_argument("--role", choices=["Batter", "Bowler", "All-Rounder"])
    war.add_argument("--nationality", choices=["all", "india", "overseas"], default="all")
    war.add_argument("--limit", type=_bounded_int(1, 500), default=15, metavar="N", help="rows to show (default 15)")
    war.set_defaults(run=cmd_war)

    season = subs.add_parser("season", parents=[common], help="simulate IPL standings and a player replacement")
    season.add_argument("--seasons", type=_bounded_int(100, 2000), default=300, metavar="N",
                        help="number of seasons to simulate (default 300)")
    season.add_argument("--era", choices=["impact_sub", "pre_impact_sub", "all_time"], default="impact_sub")
    season.add_argument("--remove-team", metavar="TEAM", help="full franchise name for a player removal")
    season.add_argument("--remove-player", metavar="NAME", help="player name or ID to remove")
    season.add_argument("--replace-with", metavar="NAME", help="replacement name or ID (defaults to a squad reserve)")
    season.set_defaults(run=cmd_season)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        # A name with a character the console can't encode should print as "?", not crash the command.
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(errors="replace")

    from fastapi import HTTPException

    from api.db import DatabaseUnavailable
    from api.model_registry import ModelUnavailable
    from api.queries import BadRequest

    def fail(message: str, code: int) -> int:
        print(f"{PROG}: error: {message}", file=sys.stderr)
        return code

    try:
        return args.run(args, Style(_use_color(args)))
    except (UsageError, BadRequest) as exc:
        return fail(str(exc), EXIT_USAGE)
    except HTTPException as exc:
        # The API functions report bad input as 400/404; anything else is a failure on our side.
        return fail(str(exc.detail), EXIT_USAGE if exc.status_code in (400, 404, 422) else EXIT_FAILED)
    except (DatabaseUnavailable, ModelUnavailable) as exc:
        return fail(str(exc), EXIT_FAILED)


if __name__ == "__main__":
    sys.exit(main())
