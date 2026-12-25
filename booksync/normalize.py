"""Shared publication metadata rules for EPUBs, Open Library and edits."""

import re
from datetime import date
from functools import lru_cache

import pycountry

_MONTHS = {
    label: number
    for number, name in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        1,
    )
    for label in (name, name[:3])
}
_MONTHS["sept"] = 9


def publication_date(value):
    # Keep the publisher's calendar day without converting to the server timezone.
    raw = str(value or "").strip()
    day_only = re.sub(
        r"^(\d{4}-\d\d-\d\d)(?:[Tt ]\d\d:\d\d.*|Z|[+-]\d\d:?\d\d)$",
        r"\1",
        raw,
    )
    numeric = re.fullmatch(r"(\d{4})[-/](\d{1,2})(?:[-/](\d{1,2}))?", day_only)
    if numeric:
        year, month, day = numeric.groups()
    else:
        words = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", raw.lower())
        parts = re.split(r"[.,\s-]+", words)
        if len(parts) not in (2, 3) or not re.fullmatch(r"\d{4}", parts[-1]):
            return raw
        year = parts.pop()
        if parts[0].isdigit():
            parts.reverse()
        month = _MONTHS.get(parts[0])
        day = parts[1] if len(parts) == 2 else None
        if not month or (day is not None and not re.fullmatch(r"\d{1,2}", day)):
            return raw
    try:
        parsed = date(int(year), int(month), int(day or 1)).isoformat()
    except ValueError:
        return raw
    return parsed if day else parsed[:7]


@lru_cache(maxsize=2048)
def _language(value):
    # Resolve English names and ISO 639 bibliographic codes as well as tags.
    parts = value.replace("_", "-").split("-")
    code = parts[0].lower()
    # A code can also name another language (e.g. "En"). Prefer the code.
    lang = None
    if len(code) == 2:
        lang = pycountry.languages.get(alpha_2=code)
    elif len(code) == 3:
        lang = pycountry.languages.get(alpha_3=code) or pycountry.languages.get(
            bibliographic=code
        )
    if not lang or not all(
        re.fullmatch(r"[a-zA-Z0-9]{1,8}", part) for part in parts[1:]
    ):
        lang = pycountry.languages.get(name=value)
        return getattr(lang, "alpha_2", lang.alpha_3) if lang else value
    parts[0] = getattr(lang, "alpha_2", lang.alpha_3)
    for i, part in enumerate(parts[1:], 1):
        if len(part) == 1:
            parts[i:] = [p.lower() for p in parts[i:]]
            break
        parts[i] = (
            part.title()
            if len(part) == 4
            else part.upper()
            if len(part) == 2
            else part.lower()
        )
    return "-".join(parts)


def language(value):
    tags = (
        _language(part.strip())
        for part in re.split(r"[,;]", value or "")
        if part.strip()
    )
    return ", ".join(dict.fromkeys(tags))


NORMALIZERS = {"date": publication_date, "language": language}
