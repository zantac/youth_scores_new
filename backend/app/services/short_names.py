"""A club's short name, for places with little room (the knockout tree).

The admin can type one on the club. Until then the name is trimmed here, on the
server, so the website and the app always show the same thing. The trimming is
deliberately cautious: it only removes parts that are never the name itself, so
a two-word name like «المقاولون العرب» stays whole rather than being cut wrongly.
"""

from __future__ import annotations

import re

# "نادي الداخلية" → "الداخلية", "م.ش زينهم" → "زينهم".
_PREFIX_AR = re.compile(r"^(?:نادي|م\.\s?ش|مركز شباب)\s+")
# "بيراميدز اف سي" → "بيراميدز", "Al Ahly SC" → "Al Ahly".
_SUFFIX_AR = re.compile(r"\s+(?:اف سي|إف سي|FC)$", re.IGNORECASE)
_SUFFIX_EN = re.compile(r"\s+(?:FC|SC)$", re.IGNORECASE)


def trim_name(name: str | None, *, arabic: bool) -> str | None:
    """The trimmed form of a full name; the name itself if nothing safe to drop."""
    if not name:
        return name
    # "الو ايجيبت - جي اف سي": the part after " - " is a second name.
    s = name.split(" - ")[0].strip()
    if arabic:
        s = _PREFIX_AR.sub("", s)
        s = _SUFFIX_AR.sub("", s)
    else:
        s = _SUFFIX_EN.sub("", s)
    s = s.strip()
    return s or name


def club_short_name(club) -> dict | None:
    """{ar, en}: the typed short name when there is one, else the trimmed name."""
    ar = club.short_name_ar or trim_name(club.name_ar, arabic=True)
    en = club.short_name_en or trim_name(club.name_en, arabic=False)
    if not ar and not en:
        return None
    return {"ar": ar or "", "en": en or ""}
