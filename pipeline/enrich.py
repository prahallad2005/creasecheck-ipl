"""Player metadata enrichment: batting hand and bowling style from public registries.

Sources, in order of precedence:
1. ``pipeline/curated_styles.json`` (hand-checked overrides for IPL players the
   registries miss or get wrong), keyed by Cricsheet identifier or unique_name.
2. ``player_meta.csv`` joined on ``cricsheet_id``.
3. ``player_meta.csv`` joined on ``cricinfo_id`` via ``people.csv`` ``key_cricinfo*``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

BOWLING_TYPES = (
    "Right-arm Pace",
    "Left-arm Pace",
    "Off-spin",
    "Leg-spin",
    "Left-arm Orthodox",
    "Left-arm Wrist-spin",
    "Unknown",
)
PACE_TYPES = {"Right-arm Pace", "Left-arm Pace"}
SPIN_TYPES = {"Off-spin", "Leg-spin", "Left-arm Orthodox", "Left-arm Wrist-spin"}
BATTING_HANDS = ("Right-hand", "Left-hand", "Unknown")

CURATED_PATH = Path(__file__).with_name("curated_styles.json")


def normalize_batting_hand(style: str | None) -> str:
    if not isinstance(style, str):
        return "Unknown"
    s = style.lower()
    # Guard against misaligned rows where a bowling style landed in batting_style.
    if "arm" in s or ("hand" not in s and "bat" not in s):
        return "Unknown"
    if "left" in s:
        return "Left-hand"
    if "right" in s:
        return "Right-hand"
    return "Unknown"


def _classify_single_bowling_style(part: str) -> str:
    s = re.sub(r"[-_]", " ", part.lower())
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return "Unknown"
    left = "left" in s
    if "wrist" in s or "chinaman" in s:
        return "Left-arm Wrist-spin" if left else "Leg-spin"
    if "orthodox" in s:
        return "Left-arm Orthodox"
    if "leg break" in s or "legbreak" in s or "leg spin" in s or "googly" in s:
        return "Leg-spin"
    if "off break" in s or "offbreak" in s or "off spin" in s:
        return "Left-arm Orthodox" if left else "Off-spin"
    if any(k in s for k in ("fast", "medium", "seam", "pace")):
        return "Left-arm Pace" if left else "Right-arm Pace"
    if left and "slow" in s:
        # "Left arm Slow" in Cricinfo is finger spin, i.e. orthodox.
        return "Left-arm Orthodox"
    return "Unknown"


def normalize_bowling_style(style: str | None) -> tuple[str, str]:
    """Return (bowling_category, bowling_type) for a raw style string.

    Multi-style strings ("Right arm Medium, Right arm Offbreak") are listed primary
    first on Cricinfo, so the first component that classifies wins.
    """
    if not isinstance(style, str) or not style.strip():
        return "Unknown", "Unknown"
    for part in style.split(","):
        btype = _classify_single_bowling_style(part)
        if btype != "Unknown":
            return bowling_category_for(btype), btype
    return "Unknown", "Unknown"


def bowling_category_for(bowling_type: str) -> str:
    if bowling_type in PACE_TYPES:
        return "Pace"
    if bowling_type in SPIN_TYPES:
        return "Spin"
    return "Unknown"


def _clean(v) -> str | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = str(v).strip()
    return s if s and s.upper() not in {"NA", "NAN", "NONE"} else None


@dataclass
class PlayerMeta:
    full_name: str | None
    unique_name: str | None
    cricinfo_id: str | None
    country: str | None
    playing_role: str | None
    batting_style_raw: str | None
    bowling_style_raw: str | None
    source: str


class PlayerRegistry:
    def __init__(self, people_csv: Path, meta_csv: Path, curated_json: Path | None = CURATED_PATH):
        people = pd.read_csv(people_csv, dtype=str, keep_default_na=False)
        meta = pd.read_csv(meta_csv, dtype=str, keep_default_na=False)
        self.people = {r["identifier"]: r for r in people.to_dict("records")}
        self.meta_by_cricsheet: dict[str, dict] = {}
        self.meta_by_cricinfo: dict[str, dict] = {}
        for r in meta.to_dict("records"):
            cs, ci = _clean(r.get("cricsheet_id")), _clean(r.get("cricinfo_id"))
            if cs:
                self.meta_by_cricsheet.setdefault(cs, r)
            if ci:
                self.meta_by_cricinfo.setdefault(ci, r)
        self.curated: dict[str, dict] = {}
        if curated_json is not None and Path(curated_json).exists():
            data = json.loads(Path(curated_json).read_text(encoding="utf-8"))
            for key, val in data.get("players", {}).items():
                self.curated[key] = val

    def lookup(self, player_id: str, display_name: str) -> PlayerMeta:
        person = self.people.get(player_id, {})
        unique_name = _clean(person.get("unique_name")) or display_name
        cricinfo_ids = [
            _clean(person.get(k)) for k in ("key_cricinfo", "key_cricinfo_2", "key_cricinfo_3")
        ]
        meta = self.meta_by_cricsheet.get(player_id)
        source = "player_meta:cricsheet_id" if meta else "none"
        if meta is None:
            for ci in cricinfo_ids:
                if ci and ci in self.meta_by_cricinfo:
                    meta, source = self.meta_by_cricinfo[ci], "player_meta:cricinfo_id"
                    break
        meta = meta or {}
        pm = PlayerMeta(
            full_name=_clean(meta.get("full_name")) or _clean(meta.get("name")),
            unique_name=unique_name,
            cricinfo_id=_clean(meta.get("cricinfo_id")) or next((c for c in cricinfo_ids if c), None),
            country=_clean(meta.get("country")),
            playing_role=_clean(meta.get("playing_role")),
            batting_style_raw=_clean(meta.get("batting_style")),
            bowling_style_raw=_clean(meta.get("bowling_style")),
            source=source,
        )
        override = self.curated.get(player_id) or self.curated.get(unique_name)
        if override:
            for field in ("full_name", "country", "playing_role"):
                if override.get(field):
                    setattr(pm, field, override[field])
            if override.get("batting_style"):
                pm.batting_style_raw = override["batting_style"]
            if override.get("bowling_style"):
                pm.bowling_style_raw = override["bowling_style"]
            pm.source = "curated" if pm.source == "none" else pm.source + "+curated"
        return pm
