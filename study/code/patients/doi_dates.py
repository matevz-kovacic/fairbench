"""Publisher-deposited publication dates for PubMed records with dating gaps.

Crossref creation, deposit and indexing dates are deliberately ignored. A DOI
must match exactly and only publication date-parts are accepted. Successful
responses and authoritative missing-record responses are frozen for reuse.
"""

import hashlib
import time
from pathlib import Path
from urllib.parse import quote

from common import files
from . import publication


def supplement(row, directory, fetch):
    doi = row.get("doi", "").strip().lower()

    if not doi or not doi.startswith("10.") or "/" not in doi:
        return row, None

    url = "https://api.crossref.org/works/" + quote(doi, safe="")
    path = Path(directory) / (hashlib.sha256(url.encode()).hexdigest() + ".json")
    missing = path.with_suffix(".missing.json")

    if missing.exists():
        record = files.read_json(missing)

        if record != {"doi": doi, "url": url, "status": "not_found"}:
            raise ValueError("Frozen missing DOI record changed")

        return row, files.identity(missing)

    cached = path.exists()

    try:
        fetch(url, path)

    except ValueError as error:
        payload = error.args[0] if error.args and isinstance(error.args[0], dict) else {}

        if payload.get("context", {}).get("http_status") not in (404, 410):
            raise

        files.write_json(missing, {"doi": doi, "url": url, "status": "not_found"})

        return row, files.identity(missing)

    finally:
        if not cached:
            time.sleep(.5)

    document = files.read_json(path)
    dates = parse(document, doi)
    online = parse({"status": "ok", "message": {"DOI": doi,
                   "published-online": document["message"].get("published-online")}}, doi)
    updated = dict(row, doi_publication_dates=dates, doi_electronic_dates=online, doi_evidence_sha256=files.digest(path))

    return updated, {"url": url, **files.identity(path)}


def parse(document, doi):
    record = document.get("message", {})

    if document.get("status") != "ok" or record.get("DOI", "").lower() != doi.lower():
        raise ValueError("DOI publication metadata does not identify the requested paper")

    dates = []

    for field in ("published-online", "published-print", "published"):
        value = record.get(field)

        if value is None:
            continue

        parts = value.get("date-parts", [])

        if len(parts) != 1 or not 1 <= len(parts[0]) <= 3 or any(type(part) is not int for part in parts[0]):
            raise ValueError("Invalid DOI publication date-parts")

        date_parts = parts[0]
        label = str(date_parts[0]) + "".join("-" + str(part).zfill(2) for part in date_parts[1:])
        publication.bounds(label)
        dates.append(label)

    return sorted(set(dates))
