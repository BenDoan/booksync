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


def genres(value):
    # Preserve commas in subject headings such as "Fiction, historical".
    unique = {}
    for part in (value or "").split(";"):
        name = " ".join(part.split())
        if name:
            unique.setdefault(name.casefold(), name)
    return "; ".join(unique.values())


NORMALIZERS = {"date": publication_date, "language": language}


_SMALL_WORDS = frozenset(
    "a an the and as at but by for from in into nor of on or per to via vs with yet".split()
)
_TITLE_WORD = re.compile(r"\w+(?:['’]\w+)*")


@lru_cache(maxsize=32768)
def suggested_title(title, lang):
    """Suggest English title case without modifying the stored title."""
    if not title or len(title) > 1024:
        return None
    primary = language(lang).split(", ")[0].split("-")[0].lower()
    if primary not in {"en", "und", "", "unknown"}:
        return None
    words = list(_TITLE_WORD.finditer(title))
    all_caps = title.isupper() and (len(words) > 1 or len(title) > 4)
    parts = []
    end = 0
    for index, match in enumerate(words):
        gap = title[end : match.start()]
        word = match.group()
        lower = word.lower()
        boundary = index in (0, len(words) - 1) or any(c in gap for c in ":?!—")
        if not boundary and lower in _SMALL_WORDS:
            # Both "of a" and "Of A" are valid in an otherwise titled book.
            if all_caps or not word.istitle():
                word = lower
        elif word.islower() or (
            all_caps
            and word
            not in {
                "USA",
                "UK",
                "US",
                "NASA",
                "CIA",
                "FBI",
                "AI",
                "II",
                "III",
                "IV",
                "VI",
                "VII",
                "VIII",
                "IX",
            }
        ):
            word = lower[:1].upper() + lower[1:]
        parts.extend((gap, word))
        end = match.end()
    result = "".join(parts) + title[end:]
    return result if result != title else None
