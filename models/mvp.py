"""Cross-discipline IPL impact on a single scale."""

from __future__ import annotations

from functools import cached_property, lru_cache

import numpy as np
import pandas as pd

from models.common import PHASES
from models.player_names import display_name, match_award_display_name

W_WPA = 60
W_CLUTCH = 40
SORTS = ("mvp_points", "mvp_per_match", "total_raa", "total_wpa", "clutch_wpa")
FORMULA = {
    "summary": "MVP Points = Bat Points + Bowl Points + Clutch Points",
    "bat_weight_wpa": W_WPA,
    "bowl_weight_wpa": W_WPA,
    "clutch_weight_wpa": W_CLUTCH,
    "description": (
        f"Bat Points = round(Batting RAA + {W_WPA} × Batting WPA, 1). "
        f"Bowl Points = round(Bowling RAA + {W_WPA} × Bowling WPA, 1). "
        f"Clutch Points = round({W_CLUTCH} × (Batting Clutch WPA + Bowling Clutch WPA), 1). "
        "Runs above average (RAA) compares runs and wickets with the IPL baseline for the era and match situation. "
        "Win probability added (WPA) of +1.00 equals one win added. Clutch WPA gives the most weight to deliveries "
        "when either team can still win. MVP per match divides the total by distinct matches "
        "with a batting or bowling contribution in the selected scope."
    ),
}


def min_mvp_matches(lo: int, hi: int) -> int:
    return 5 if lo == hi else 15


def _with_points(t: pd.DataFrame) -> pd.DataFrame:
    """Round each visible component to tenths before adding it to the total."""
    t["total_raa"] = t.bat_raa + t.bowl_raa
    t["total_wpa"] = t.bat_wpa + t.bowl_wpa
    t["clutch_wpa"] = t.bat_clutch + t.bowl_clutch
    t["bat_pts"] = (t.bat_raa + W_WPA * t.bat_wpa).round(1)
    t["bowl_pts"] = (t.bowl_raa + W_WPA * t.bowl_wpa).round(1)
    t["clutch_pts"] = (W_CLUTCH * t.clutch_wpa).round(1)
    t["mvp_points"] = (t.bat_pts + t.bowl_pts + t.clutch_pts).round(1)
    return t.drop(columns=["bat_clutch", "bowl_clutch"])


def _combine(bat: pd.DataFrame, bowl: pd.DataFrame, keys: list[str], *, match: bool = False) -> pd.DataFrame:
    parts = []
    for role, frame, prefix, count in (("batting", bat, "bat", "runs"), ("bowling", bowl, "bowl", "wickets")):
        cols = {
            "balls": f"{prefix}_balls", count: count, "clutch_wpa": f"{prefix}_clutch",
            "raa" if match else f"{role}_raa": f"{prefix}_raa",
            "wpa_added" if match else "total_wpa": f"{prefix}_wpa",
        }
        parts.append(frame.groupby(keys)[list(cols)].sum().rename(columns=cols))
    combined = pd.concat(parts, axis=1).fillna(0)
    counts = ["bat_balls", "bowl_balls", "runs", "wickets"]
    combined[counts] = combined[counts].astype(int)
    return _with_points(combined)


def _role(bat_balls: int, bowl_balls: int) -> str:
    # Incidental tail-end innings or a handful of overs do not define a season role.
    if min(bat_balls, bowl_balls) > 0 and 4 * min(bat_balls, bowl_balls) >= max(bat_balls, bowl_balls):
        return "All-rounder"
    return "Batter" if bat_balls >= bowl_balls else "Bowler"


def _match_line(role: str, balls: int, runs: int, wickets: int) -> str:
    if role == "batting":
        return f"{runs}{'' if wickets else '*'} ({balls})"
    return f"{wickets}/{runs} ({balls // 6}.{balls % 6})"


class MvpIndex:
    def __init__(self, tables: dict[str, pd.DataFrame]):
        self.tables = tables
        self.window = lru_cache(maxsize=64)(self._window)
        self._seasons_breakdown = lru_cache(maxsize=4)(self._seasons_breakdown)
        self._matches_by_season = lru_cache(maxsize=4)(self._matches_by_season)

    @property
    def available(self) -> bool:
        return "impact_match_phase" in self.tables

    @property
    def seasons(self) -> tuple[int, int]:
        years = self.tables["impact_eras"].season
        return int(years.min()), int(years.max())

    def bounds(self, lo: int | None, hi: int | None) -> tuple[int, int]:
        first, last = self.seasons
        return first if lo is None else lo, last if hi is None else hi

    @cached_property
    def _season_inputs(self):
        inputs = {}
        for role in ("batting", "bowling"):
            for suffix in ("", "_phase"):
                key = f"impact_{role}_season{suffix}"
                if key in self.tables:
                    table = self.tables[key]
                    labels = ("player_id", "phase", "name", "full_name")
                    inputs[key] = table.astype({col: object for col in labels if col in table})
        return inputs

    def _season_tables(self, lo: int, hi: int, phase: str | None, *, by_phase: bool = False):
        for role in ("batting", "bowling"):
            suffix = "_phase" if phase or by_phase else ""
            t = self._season_inputs[f"impact_{role}_season{suffix}"]
            mask = t.season.between(lo, hi)
            if phase:
                mask &= t.phase.eq(phase)
            yield t[mask]

    @cached_property
    def appearances(self) -> pd.DataFrame:
        return self.tables["impact_match_phase"][["season", "phase", "match_id", "player_id"]].drop_duplicates()

    def _matches_by_season(self, phase):
        rows = self.appearances
        if phase:
            rows = rows[rows.phase.eq(phase)]
        return rows.groupby(["season", "player_id"], sort=False).match_id.nunique().rename("matches").reset_index()

    def _window(self, lo: int, hi: int, phase: str | None) -> pd.DataFrame:
        bat, bowl = self._season_tables(lo, hi, phase)
        t = _combine(bat, bowl, ["player_id"])
        counts = self._matches_by_season(phase)
        matches = counts[counts.season.between(lo, hi)].groupby("player_id").matches.sum()
        t["matches"] = matches.reindex(t.index, fill_value=0)
        t["mvp_per_match"] = (t.mvp_points / t.matches.replace(0, np.nan)).round(2)
        names = pd.concat([bat, bowl]).drop_duplicates("player_id").set_index("player_id")
        t["full_name"] = names.full_name.fillna(names.name)
        t["display_name"] = [display_name(pid, full_name) for pid, full_name in zip(t.index, t["full_name"])]
        t["role_tag"] = [_role(b, w) for b, w in zip(t.bat_balls, t.bowl_balls)]
        return t.reset_index()

    def ranked(self, lo: int, hi: int, phase: str | None, minimum: int) -> pd.DataFrame:
        t = self.window(lo, hi, phase)
        t = t[t.matches >= minimum].sort_values(["mvp_points", "player_id"], ascending=[False, True])
        ranks = np.arange(1, len(t) + 1)
        return t.assign(rank=ranks, is_season_mvp=(lo == hi) & (ranks == 1))

    def leaderboard(self, lo: int, hi: int, phase: str | None, minimum: int, sort: str, limit: int,
                    player_id: str | None = None) -> dict:
        ranked = self.ranked(lo, hi, phase, minimum)
        ranked = ranked.round(8)
        ordered = ranked.sort_values([sort, "rank"], ascending=[False, True])
        leader = next(iter(ranked.head(1).to_dict("records")), None)
        spotlight_match = None
        if phase == "Death" and leader and 0 < leader["bat_balls"] <= 6 and leader["bat_wpa"] > 0.25:
            phases = self.tables["impact_match_phase"]
            batting = phases[phases.player_id.eq(leader["player_id"]) & phases.season.between(lo, hi) &
                             phases.phase.eq(phase) & phases.role.eq("batting")]
            if len(batting) == 1:
                spotlight_match = batting.iloc[0].match_id
        return {
            "season_from": lo, "season_to": hi, "phase": phase, "min_matches": minimum, "formula": FORMULA,
            "leader": leader, "spotlight_match_id": spotlight_match,
            "selected_player": next(iter(ranked[ranked.player_id == player_id].to_dict("records")), None) if player_id else None,
            "players": ordered.head(limit).to_dict("records"),
        }

    def _seasons_breakdown(self, phase: str | None) -> dict:
        bat, bowl = self._season_tables(*self.seasons, phase)
        season = _combine(bat, bowl, ["player_id", "season"])
        season["league_mvp_avg"] = season.groupby(level="season").mvp_points.transform("mean")
        for data, col, rate, factor in ((bat, "runs", "league_sr", 100),
                                        (bowl, "runs_conceded", "league_econ", 6)):
            totals = data.groupby("season")[[col, "balls"]].sum()
            rates = factor * totals[col] / totals.balls.replace(0, np.nan)
            season[rate] = season.index.get_level_values("season").map(rates)
        return self._by_player(season)

    def _phases_breakdown(self, lo, hi, ids=None) -> dict:
        if ids is None:
            bat, bowl = self._season_tables(lo, hi, None, by_phase=True)
        else:
            bat, bowl = (self._player_phase_records(role, ids, lo, hi) for role in ("batting", "bowling"))
        phases = _combine(bat, bowl, ["player_id", "phase"])
        players = phases.index.get_level_values("player_id").unique() if ids is None else ids
        keys = pd.MultiIndex.from_product([players, PHASES], names=["player_id", "phase"])
        return self._by_player(phases.reindex(keys, fill_value=0))

    @cached_property
    def career_phases(self) -> dict:
        return self._phases_breakdown(*self.seasons)

    @cached_property
    def _phase_positions(self):
        return {role: self._season_inputs[f"impact_{role}_season_phase"].groupby("player_id", sort=False).indices
                for role in ("batting", "bowling")}

    def _player_phase_records(self, role, ids, lo, hi):
        values = self._season_inputs[f"impact_{role}_season_phase"]
        positions = self._phase_positions[role]
        rows = [positions[pid] for pid in ids if pid in positions]
        subset = values.take(np.concatenate(rows)) if rows else values.iloc[:0]
        return subset[subset.season.between(lo, hi)]

    def breakdown(self, lo: int, hi: int, phase: str | None, ids: list[str]) -> tuple[dict, dict]:
        season = self._seasons_breakdown(phase)
        seasons = {pid: [row for row in season.get(pid, ()) if lo <= row["season"] <= hi] for pid in ids}
        if (lo, hi) == self.seasons and all(pid in self.career_phases for pid in ids):
            phases = {pid: self.career_phases[pid] for pid in ids}
        else:
            phases = self._phases_breakdown(lo, hi, ids)
        return seasons, phases

    @staticmethod
    def _by_player(t: pd.DataFrame) -> dict:
        field = t.index.names[1]
        result = {}
        for (pid, group), values in zip(t.index, t.round(8).itertuples(index=False, name=None)):
            row = {key: None if pd.isna(value) else value for key, value in zip(t.columns, values)}
            result.setdefault(pid, []).append({field: group, **row})
        return result

    @cached_property
    def _match_groups(self) -> tuple[dict, dict]:
        return tuple(self.tables[name].groupby("match_id", sort=False).indices
                     for name in ("impact_match_phase", "impact_match_performances"))

    def match(self, meta: dict, players: dict, dismissed_batters: set[str] | None = None) -> dict:
        match_id = meta["match_id"]
        phase_groups, perf_groups = self._match_groups
        phases = self.tables["impact_match_phase"].iloc[phase_groups.get(match_id, [])]
        performances = self.tables["impact_match_performances"].iloc[perf_groups.get(match_id, [])]
        scored = not performances.empty
        if not scored:
            outs = ("out", "max") if "out" in phases else ("wickets", "sum")
            performances = phases.groupby(["player_id", "role"], as_index=False).agg(
                balls=("balls", "sum"), runs=("runs", "sum"), wickets=("wickets", "sum"),
                out=outs, raa=("raa", "sum"), wpa_added=("wpa_added", "sum"),
                clutch_wpa=("clutch_wpa", "sum"), team=("team", "first"),
            )
        phase_values = _combine(phases[phases.role.eq("batting")], phases[phases.role.eq("bowling")],
                                ["player_id", "phase"], match=True)
        bat = performances[performances.role.eq("batting")].set_index("player_id", drop=False)
        bowl = performances[performances.role.eq("bowling")].set_index("player_id", drop=False)
        totals = _combine(bat.reset_index(drop=True), bowl.reset_index(drop=True), ["player_id"], match=True)
        totals = totals.sort_values(["mvp_points", "player_id"], ascending=[False, True]).round(8)
        ordered_phases = {phase: i for i, phase in enumerate(PHASES)}
        phase_rows = self._by_player(phase_values)
        rows, candidates = [], {"batting": [], "bowling": []}
        for rank, (pid, parts) in enumerate(totals.iterrows(), 1):
            person = players.get(pid, {})
            name = display_name(pid, person.get("full_name"), person.get("name"))
            lines = {}
            for role, frame, pts in (("batting", bat, "bat_pts"), ("bowling", bowl, "bowl_pts")):
                if pid not in frame.index:
                    continue
                perf = frame.loc[pid]
                team = perf.team
                if role == "batting":
                    wickets = perf.out if dismissed_batters is None else pid in dismissed_batters
                else:
                    wickets = perf.wickets
                line = _match_line(role, int(perf.balls), int(perf.runs), int(wickets))
                lines[role] = line
                candidates[role].append({
                    "player_id": pid, "display_name": name, "team": team, "summary": line,
                    "raa": round(float(perf.raa), 8), "wpa": round(float(perf.wpa_added), 8),
                    "mvp_points": round(parts[pts] + round(W_CLUTCH * perf.clutch_wpa, 1), 1),
                })
            breakdown = [{
                **{key: phase[key] for key in ("phase", "bat_pts", "bowl_pts", "clutch_pts", "mvp_points")},
                "raa": phase["total_raa"], "wpa": phase["total_wpa"],
            } for phase in sorted(phase_rows[pid], key=lambda phase: ordered_phases[phase["phase"]])]
            rows.append({
                **parts.to_dict(), "rank": rank, "player_id": pid, "display_name": name, "team": team,
                "team_won": team == meta["winner"], "role_in_match": "All-rounder" if len(lines) == 2
                else ("Batter" if "batting" in lines else "Bowler"),
                "bat_summary": lines.get("batting"), "bowl_summary": lines.get("bowling"), "phases": breakdown,
            })
        top_bat, top_bowl = (max(candidates[role], key=lambda p: p["mvp_points"], default=None)
                             for role in ("batting", "bowling"))
        headline = "No regulation deliveries were recorded."
        award_names = []
        official = []
        for raw in (meta["player_of_match"] or "").split(","):
            if not (raw := raw.strip()):
                continue
            award_label = match_award_display_name(raw)
            for row in rows:
                info = players.get(row["player_id"], {})
                aliases = (row["display_name"], info.get("name"), info.get("full_name"))
                if any(alias and alias.casefold() in (raw.casefold(), award_label.casefold()) for alias in aliases):
                    official.append(row)
                    award_label = row["display_name"]
                    break
            award_names.append(award_label)
        award = ", ".join(award_names) or None
        if rows:
            best = rows[0]
            name, points = best["display_name"], best["mvp_points"]
            if best in official:
                runner_up = rows[1] if len(rows) > 1 else None
                headline = f"Model agrees with the judges. {name} led with {points:.1f} MVP points"
                if runner_up:
                    headline += f', ahead of {runner_up["display_name"]} ({runner_up["mvp_points"]:.1f})'
            elif award:
                figures = best["bowl_summary"] if best["bowl_pts"] > best["bat_pts"] else best["bat_summary"]
                performance = f"{name} ({figures.split(' (')[0]})" if figures else name
                lede = "Model MVP on the losing side" if meta["winner"] and not best["team_won"] else "Model pick differs from the judges"
                official_points = f' ({official[0]["mvp_points"]:.1f})' if official and len(award_names) == 1 else ""
                headline = f"{lede}. {performance} led with {points:.1f} MVP points, ahead of official Player of the Match {award}{official_points}"
            else:
                headline = f"{name} led the match with {points:.1f} MVP points"
            headline += "."
        return {
            **meta, "player_of_match": award,
            "wpa_scored": scored, "formula": FORMULA, "top_batter": top_bat, "top_bowler": top_bowl,
            "headline_insight": headline, "players": rows,
        }
