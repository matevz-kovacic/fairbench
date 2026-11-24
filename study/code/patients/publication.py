"""Publication bounds from PubMed print/electronic dates; never indexing dates.

Ranges retain their full extent. Invalid dates are not repaired. For the first
of two uncertain dates, both lower and upper bounds are the respective minima.
"""

import calendar
import re
from datetime import date


# PubMed's textual dates use English months. calendar.month_abbr/month_name
# depend on LC_TIME: changing locale must never change patient eligibility.
# calendar.monthrange below is numeric calendar arithmetic and is locale-free.
MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
          "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
          "january": 1, "february": 2, "march": 3, "april": 4, "june": 6,
          "july": 7, "august": 8, "september": 9, "october": 10,
          "november": 11, "december": 12}
SEASONS = {"spring": (3, 5), "summer": (6, 8), "autumn": (9, 11), "fall": (9, 11)}


def same_work(first, second):
    return (first["pmid"] == second["pmid"]
            or first["pmid"] in second.get("same_work_pmids", [])
            or second["pmid"] in first.get("same_work_pmids", [])
            or bool(first.get("doi") and first["doi"] == second.get("doi")))


def bounds(text):
    text = text.strip()

    if not text:
        return None

    match = re.fullmatch(r"(\d{4})(?:[-/](\d{1,2})(?:[-/](\d{1,2}))?)?", text)

    if match:
        year, month, day = (int(value) if value else None for value in match.groups())

        return _extent(year, month, day)

    match = re.fullmatch(r"(\d{4})-(\d{4})", text)

    if match:
        first, last = map(int, match.groups())

        return _ordered(date(first, 1, 1), date(last, 12, 31))

    match = re.fullmatch(r"(\d{4}) ([A-Za-z]+)(?:-(\w+))?(?: (\d{1,2})(?:-(\d{1,2}))?)?", text)

    if not match:
        raise ValueError("Unsupported publication date: " + text)

    year, word, end_word, day, end_day = match.groups()
    year = int(year)
    word = word.lower()

    if word == "winter" and not any((end_word, day, end_day)):
        return date(year, 12, 1), date(year + 1, 2, calendar.monthrange(year + 1, 2)[1])

    if word in SEASONS and not any((end_word, day, end_day)):
        first, last = SEASONS[word]

        return date(year, first, 1), date(year, last, calendar.monthrange(year, last)[1])

    month = MONTHS.get(word)

    if month is None:
        raise ValueError("Unsupported publication month: " + text)

    if end_word:
        last = MONTHS.get(end_word.lower())

        if last is None or day:
            raise ValueError("Unsupported publication range: " + text)

        return _ordered(date(year, month, 1), date(year, last, calendar.monthrange(year, last)[1]))

    if end_day:
        return _ordered(date(year, month, int(day)), date(year, month, int(end_day)))

    return _extent(year, month, int(day) if day else None)


def resolve(row):
    if not row or row.get("status") != "ok":
        raise ValueError("publication_date_missing")

    if row.get("doctype") == "chapter" or "genereviews" in row.get("booktitle", "").lower():
        raise ValueError("publication_is_book_chapter")

    texts = [row.get("pubdate", ""), row.get("epubdate", ""),
             *row.get("full_record_dates", []), *row.get("doi_publication_dates", [])]
    dates = [value for text in texts
             if (value := bounds(text))]

    if not dates:
        raise ValueError("publication_date_missing")

    lower = min(value[0] for value in dates)
    upper = min(value[1] for value in dates)
    index_dates = [bounds(value)[0] for value in row.get("full_record_index_dates", [])]
    index_precedes_publication = bool(index_dates and min(index_dates) < lower)
    electronic = bool(row.get("epubdate") or row.get("full_record_electronic_dates") or row.get("doi_electronic_dates"))
    publisher_online = bool(row.get("doi_electronic_dates"))

    label, precision = _label(lower, upper)

    return {"date": label, "lower": lower.isoformat(), "upper": upper.isoformat(), "precision": precision,
            "doi": _doi(row.get("doi", "")), "same_work_pmids": sorted(set(row.get("same_work_pmids", []))),
            "pmid": row["pmid"], "pubdate_raw": row.get("pubdate", ""), "epubdate_raw": row.get("epubdate", ""),
            "full_record_dates": row.get("full_record_dates", []), "full_record_sha256": row.get("full_record_sha256"),
            "doi_publication_dates": row.get("doi_publication_dates", []), "doi_evidence_sha256": row.get("doi_evidence_sha256"),
            "electronic_publication_recorded": electronic, "index_precedes_publication": index_precedes_publication,
            "requires_verification": index_precedes_publication and not publisher_online}


def _doi(value):
    value = value.strip().lower()

    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "http://dx.doi.org/", "doi:"):
        if value.startswith(prefix):
            return value[len(prefix):].strip()

    return value


def _extent(year, month=None, day=None):
    lower = date(year, month or 1, day or 1)
    last_month = month or 12
    upper = date(year, last_month, day or calendar.monthrange(year, last_month)[1])

    return lower, upper


def _ordered(lower, upper):
    if lower > upper:
        raise ValueError("Publication date range is reversed")

    return lower, upper


def _label(lower, upper):
    if lower == upper:
        return lower.isoformat(), "day"

    if (lower.month, lower.day, upper.month, upper.day) == (1, 1, 12, 31) and lower.year == upper.year:
        return str(lower.year), "year"

    if lower.year == upper.year and lower.month == upper.month and lower.day == 1 and upper.day == calendar.monthrange(upper.year, upper.month)[1]:
        return lower.strftime("%Y-%m"), "month"

    return lower.isoformat() + "/" + upper.isoformat(), "range"
