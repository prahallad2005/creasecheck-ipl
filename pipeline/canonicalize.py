"""Season, franchise and venue canonicalization for Cricsheet IPL data."""

from __future__ import annotations

import re
from datetime import date

# Cricsheet labels some IPL seasons by the cricket "season" spanning two years.
# The tournament itself was played inside a single calendar year.
_IPL_SPLIT_SEASONS = {
    "2007/08": 2008,
    "2009/10": 2010,
    "2020/21": 2020,
}


def normalize_season(season: str | int, match_date: date | str | None = None) -> int:
    """Return the IPL edition year for a Cricsheet season label."""
    s = str(season).strip()
    if s in _IPL_SPLIT_SEASONS:
        return _IPL_SPLIT_SEASONS[s]
    if re.fullmatch(r"\d{4}", s):
        return int(s)
    m = re.fullmatch(r"(\d{4})/(\d{2})", s)
    if not m:
        raise ValueError(f"Unrecognised season label: {season!r}")
    first = int(m.group(1))
    second = (first // 100) * 100 + int(m.group(2))
    if match_date is not None:
        year = int(str(match_date)[:4])
        if year in (first, second):
            return year
    return second


# Franchises that were renamed but are the same team.
# Deccan Chargers / Sunrisers Hyderabad, Gujarat Lions / Gujarat Titans and
# Rising Pune Supergiant / Lucknow Super Giants are different franchises and stay separate.
TEAM_ALIASES = {
    "Delhi Daredevils": "Delhi Capitals",
    "Kings XI Punjab": "Punjab Kings",
    "Royal Challengers Bangalore": "Royal Challengers Bengaluru",
    "Rising Pune Supergiants": "Rising Pune Supergiant",
    "Pune Warriors India": "Pune Warriors",
}


def canonical_team(name: str | None) -> str | None:
    if name is None:
        return None
    name = name.strip()
    return TEAM_ALIASES.get(name, name)


# Ordered (pattern, canonical venue, city). Patterns run against a normalized
# venue string (lowercase, punctuation stripped, whitespace collapsed), so
# "M.Chinnaswamy Stadium" and "M Chinnaswamy Stadium, Bangalore" both match.
VENUE_RULES: list[tuple[str, str, str]] = [
    (r"chinnaswamy", "M. Chinnaswamy Stadium, Bengaluru", "Bengaluru"),
    (r"wankhede", "Wankhede Stadium, Mumbai", "Mumbai"),
    (r"brabourne", "Brabourne Stadium, Mumbai", "Mumbai"),
    (r"d ?y patil", "Dr. DY Patil Sports Academy, Navi Mumbai", "Navi Mumbai"),
    (r"eden gardens", "Eden Gardens, Kolkata", "Kolkata"),
    (r"chidambaram|chepauk", "M. A. Chidambaram Stadium, Chennai", "Chennai"),
    (r"feroz shah kotla|arun jaitley|kotla", "Arun Jaitley Stadium, Delhi", "Delhi"),
    (r"narendra modi|sardar patel|motera", "Narendra Modi Stadium, Ahmedabad", "Ahmedabad"),
    (r"rajiv gandhi|uppal", "Rajiv Gandhi International Stadium, Hyderabad", "Hyderabad"),
    (r"sawai mansingh", "Sawai Mansingh Stadium, Jaipur", "Jaipur"),
    (r"yadavindra|mullanpur|new chandigarh",
     "Maharaja Yadavindra Singh International Cricket Stadium, Mullanpur", "Mullanpur"),
    (r"punjab cricket association|is bindra|pca stadium",
     "Punjab Cricket Association IS Bindra Stadium, Mohali", "Mohali"),
    # The Gahunje stadium opened as "Subrata Roy Sahara Stadium" (2012-13) and was later
    # renamed Maharashtra Cricket Association Stadium: same ground.
    (r"maharashtra cricket association|subrata roy sahara|\bmca\b.*pune|gahunje",
     "Maharashtra Cricket Association Stadium, Pune", "Pune"),
    (r"ekana", "BRSABV Ekana Cricket Stadium, Lucknow", "Lucknow"),
    (r"himachal pradesh|dharamsala|dharamshala",
     "Himachal Pradesh Cricket Association Stadium, Dharamsala", "Dharamsala"),
    (r"visakhapatnam|aca vdca|vdca", "ACA-VDCA Cricket Stadium, Visakhapatnam", "Visakhapatnam"),
    (r"barabati", "Barabati Stadium, Cuttack", "Cuttack"),
    (r"barsapara", "Barsapara Cricket Stadium, Guwahati", "Guwahati"),
    (r"green park", "Green Park, Kanpur", "Kanpur"),
    (r"holkar", "Holkar Cricket Stadium, Indore", "Indore"),
    (r"jsca|ranchi", "JSCA International Stadium Complex, Ranchi", "Ranchi"),
    (r"nehru stadium.*kochi|kochi", "Nehru Stadium, Kochi", "Kochi"),
    (r"saurashtra|rajkot", "Saurashtra Cricket Association Stadium, Rajkot", "Rajkot"),
    (r"veer narayan|raipur", "Shaheed Veer Narayan Singh International Stadium, Raipur", "Raipur"),
    (r"vidarbha|jamtha|nagpur", "Vidarbha Cricket Association Stadium, Nagpur", "Nagpur"),
    # UAE
    (r"dubai", "Dubai International Cricket Stadium, Dubai", "Dubai"),
    (r"sharjah", "Sharjah Cricket Stadium, Sharjah", "Sharjah"),
    (r"zayed|abu dhabi", "Sheikh Zayed Stadium, Abu Dhabi", "Abu Dhabi"),
    # South Africa (IPL 2009)
    (r"st georges park|port elizabeth|gqeberha", "St George's Park, Gqeberha", "Gqeberha"),
    (r"buffalo park|east london", "Buffalo Park, East London", "East London"),
    (r"diamond oval|kimberley", "Diamond Oval, Kimberley", "Kimberley"),
    (r"kingsmead|durban", "Kingsmead, Durban", "Durban"),
    (r"mangaung|bloemfontein", "Mangaung Oval, Bloemfontein", "Bloemfontein"),
    (r"newlands|cape town", "Newlands, Cape Town", "Cape Town"),
    (r"supersport park|centurion", "SuperSport Park, Centurion", "Centurion"),
    (r"wanderers|johannesburg", "Wanderers Stadium, Johannesburg", "Johannesburg"),
]

_COMPILED_VENUE_RULES = [(re.compile(p), v, c) for p, v, c in VENUE_RULES]


def _normalize_text(s: str) -> str:
    s = s.lower().replace("’", "'")
    s = re.sub(r"[^a-z0-9 ]+", " ", s.replace("'", ""))
    return re.sub(r"\s+", " ", s).strip()


def canonical_venue(venue: str | None, city: str | None = None) -> tuple[str, str | None, bool]:
    """Return (venue_canonical, canonical_city, matched_rule)."""
    raw = (venue or "").strip()
    key = _normalize_text(raw)
    for rx, canonical, canon_city in _COMPILED_VENUE_RULES:
        if rx.search(key):
            return canonical, canon_city, True
    fallback_city = (city or "").strip() or None
    if fallback_city and fallback_city.lower() not in raw.lower():
        return f"{raw}, {fallback_city}", fallback_city, False
    return raw, fallback_city, False
