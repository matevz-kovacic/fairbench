"""
Unit: exomiser.dataset_intervals.sources
Layer: Adapter
Purpose: Discover dataset links and dated evidence in upstream source snapshots.
Contract: Read downloaded snapshots; never download, write outputs, or import
          another adapter. Return ordinary records and follow-up requests.
          Source addresses are research references, not a dataset/date table.
          Discover release identifiers, component coverage and dates from source
          contents. Preserve publication announcements separately from bounds.
          GitHub reports are supporting evidence, not exact publication dates.
          The approved 1902 announcement applies to hg19, hg38 and phenotype
          by a recorded study assumption, not explicit component coverage.
          Raise ValueError with code, message and context for malformed sources.
"""

import json
import re
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit


def initial_requests():
    references = [
        ("directory", "https://data.monarchinitiative.org/exomiser/data/"),
        ("announcement_index", "https://github.com/exomiser/Exomiser/discussions/categories/data-release"),
        ("software_releases", "https://api.github.com/repos/exomiser/Exomiser/releases?per_page=100&page=1"),
        ("archive", "https://web.archive.org/web/20220616132628/https://data.monarchinitiative.org/exomiser/data/"),
        ("archive", "https://web.archive.org/web/20210210164537/https://data.monarchinitiative.org/exomiser/latest/"),
        ("usage_report", "https://api.github.com/repos/exomiser/Exomiser/issues/293"),
        ("usage_report", "https://api.github.com/repos/exomiser/Exomiser/issues/301"),
        ("usage_report", "https://api.github.com/repos/exomiser/Exomiser/issues/376"),
        ("usage_report", "https://api.github.com/repos/TheJacksonLaboratory/LIRICAL/issues/36"),
        ("usage_report", "https://api.github.com/repos/lgmgeo/AnnotSV/issues/44"),
        ("usage_report", "https://api.github.com/repos/exomiser/Exomiser/issues/325"),
    ]

    return [{"kind": kind, "url": url} for kind, url in references]


def read_source(snapshot, request):
    # Phase 1: Decode the source and the HTTP receipt that identifies it.
    text, receipt = _read_snapshot(snapshot)

    # Phase 2: Translate its external format into catalogue records and requests.
    parsed = _parse_source(text, receipt, request)

    # Phase 3: Bind extracted records to the snapshot used for parsing.
    return _attach_snapshot(parsed, snapshot)


def is_optional_missing(request, error):
    if request["kind"] != "readme" or not error.args:
        return False

    payload = error.args[0]

    if not isinstance(payload, dict) or payload.get("code") != "http_transfer_failed":
        return False

    return payload.get("context", {}).get("http_status") == 404


def _attach_snapshot(parsed, snapshot):
    for record in parsed["records"]:
        record["evidence_file"] = "evidence/" + Path(snapshot).name

    return parsed


def _read_snapshot(snapshot):
    try:
        path = Path(snapshot)
        text = path.read_text(encoding="utf-8")
        receipt_path = path.with_name(path.name + ".download.json")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, TypeError) as error:
        raise _error("source_unreadable", "Cannot decode the source snapshot or receipt.", str(snapshot)) from error
    if not isinstance(receipt, dict) or not isinstance(receipt.get("final_url"), str):
        raise _error("source_receipt_invalid", "Source receipt lacks its final URL.", str(snapshot))

    return text, receipt


def _parse_source(text, receipt, request):
    match request["kind"]:
        case "directory" | "archive":
            return _directory(text, receipt, request)

        case "announcement_index":
            return _announcement_index(text, request)

        case "announcement":
            return _announcement(text, request)

        case "software_releases":
            return _software_releases(text, receipt, request)

        case "readme":
            return _readme(text, request)

        case "usage_report":
            return _usage_report(text, request)

        case "issue_comments":
            return _issue_comments(text, receipt, request)

        case _:
            raise _error("source_kind_unknown", "Unsupported source kind.", request["url"])


def _directory(text, receipt, request):
    page = _html(text)
    base_url = receipt["final_url"]
    kind = "directory"
    available_by = ""
    if request["kind"] == "archive":
        kind = "archived_listing"
        available_by = _capture_date(receipt)
        base_url = _original_archive_url(base_url)

    records = _link_records(page.links, base_url, request["url"], kind, available_by)
    if not records:
        raise _error("source_empty_directory", "Expected dataset links are absent from the directory.", request["url"])

    return _parsed(records)


def _announcement_index(text, request):
    page = _html(text)
    requests = []
    for link in page.links:
        url = urljoin(request["url"], link["href"])
        if re.fullmatch(r"https://github.com/exomiser/Exomiser/discussions/\d+", url):
            requests.append({"kind": "announcement", "url": url})
    if not requests:
        raise _error("source_index_invalid", "No discussions found in the announcement index.", request["url"])

    requests.extend(_html_next_pages(page.links, request))
    return _parsed(requests=requests)


def _announcement(text, request):
    page = _html(text)
    if not page.body_found or not page.times:
        raise _error("source_announcement_invalid", "Cannot locate the original post and its timestamp.", request["url"])

    when = _date(page.times[0], request["url"])
    records = _link_records(page.body_links, request["url"], request["url"], "data_announcement", when)
    return _parsed(records, notes=[] if records else ["No standard dataset archives in original post: " + request["url"]])


def _software_releases(text, receipt, request):
    releases = _json_list(text, request["url"])
    records = []
    requests = _api_next_pages(receipt, request)
    for release in releases:
        if release.get("draft") or release.get("prerelease"):
            continue
        _require_fields(release, ("tag_name", "body", "published_at", "html_url"), request["url"])
        version = re.fullmatch(r"v?(\d+)\.\d+\.\d+", release["tag_name"])
        if version is None or int(version[1]) < 9:
            continue

        when = _date(release["published_at"], request["url"])
        links = _text_links(release["body"])
        records.extend(_link_records(links, release["html_url"], release["html_url"], "software_release", when))
        records.extend(_explicit_new_components(release["body"], when, release["html_url"]))
        tag = quote(release["tag_name"], safe="")
        url = "https://raw.githubusercontent.com/exomiser/Exomiser/" + tag + "/exomiser-cli/README.md"
        requests.append({"kind": "readme", "url": url, "date": when, "evidence_url": release["html_url"]})

    return _parsed(records, requests)


def _readme(text, request):
    links = _text_links(text)
    records = _link_records(links, request["url"], request["evidence_url"], "software_release", request["date"])
    return _parsed(records)


def _usage_report(text, request):
    report = _json_object(text, request["url"])
    _require_fields(report, ("body", "created_at", "html_url", "comments_url"), request["url"])
    when = _date(report["created_at"], request["url"])
    records = []
    if report.get("author_association") not in ("MEMBER", "OWNER", "COLLABORATOR"):
        matches = _reported_components(report["body"])
        for tag, component in sorted(matches):
            records.append(_record(tag, component, "", "", "public_usage_report", when, report["html_url"]))

    comments_url = report["comments_url"] + "?per_page=100&page=1"
    return _parsed(records, [{"kind": "issue_comments", "url": comments_url}])


def _reported_components(text):
    matches = set(re.findall(r"(?<!\d)(\d{4})_(hg19|hg38|phenotype)/", text))
    claims = re.findall(r"\b(?:I|we)\s+(?:have\s+)?downloaded\b([^\n.]+)", text, re.IGNORECASE)
    for claim in claims:
        matches.update(re.findall(r"(?<!\d)(\d{4})_(hg19|hg38|phenotype)\b", claim))
    return matches


def _issue_comments(text, receipt, request):
    comments = _json_list(text, request["url"])
    records = []
    notes = []
    for comment in comments:
        _require_fields(comment, ("body", "created_at", "html_url"), request["url"])

        approved_records = _approved_release_announcement(comment)

        if approved_records:
            records.extend(approved_records)
            continue

        if re.search(r"\bnow available\b", comment["body"], re.IGNORECASE) is None:
            continue
        components = set(re.findall(r"(?<!\d)(\d{4})_(hg19|hg38|phenotype)\b", comment["body"]))
        if not components:
            notes.append("Availability statement has no explicit component coverage: " + comment["html_url"])
            continue
        if comment.get("author_association") not in ("MEMBER", "OWNER", "COLLABORATOR"):
            continue

        when = _date(comment["created_at"], request["url"])
        for tag, component in sorted(components):
            records.append(_record(tag, component, "", "", "maintainer_comment", when, comment["html_url"]))

    return _parsed(records, _api_next_pages(receipt, request), notes)


def _approved_release_announcement(comment):
    announcement_url = "https://github.com/exomiser/Exomiser/issues/325#issuecomment-532210576"

    if comment["html_url"] != announcement_url:
        return []

    author = comment.get("user", {})

    if not isinstance(author, dict) or author.get("login") != "julesjacobsen":
        raise _error("source_announcement_changed", "Approved announcement author does not match.", announcement_url)

    pattern = r"\b(1902)\s+data release is now available\b"
    announcement = re.search(pattern, comment["body"], re.IGNORECASE)

    if announcement is None:
        raise _error("source_announcement_changed", "Approved release announcement text does not match.", announcement_url)

    release = announcement[1]
    announced_on = _date(comment["created_at"], announcement_url)
    records = []

    # Study decision: apply the release-level announcement to these components.
    # The date comes from the saved source; component coverage is an assumption.
    for component in ("hg19", "hg38", "phenotype"):
        record = _record(
            release, component, "", "", "release_announcement_assumed",
            announced_on, announcement_url,
        )
        records.append(record)

    return records


def _explicit_new_components(text, when, evidence_url):
    normalized = text.replace("`", "")
    matches = re.findall(r"\bnew\s+(\d{4})_(hg19|hg38|phenotype)\s+data release\b", normalized, re.IGNORECASE)
    return [_record(tag, component.lower(), "", "", "software_release", when, evidence_url) for tag, component in matches]


def _link_records(links, base_url, evidence_url, kind, when):
    archives = {}
    checksums = {}
    for link in links:
        url = urljoin(base_url, link["href"])
        if "web.archive.org/web/" in url:
            url = _original_archive_url(url)
        address = urlsplit(url)
        if address.scheme not in ("http", "https") or address.username is not None:
            continue
        filename = address.path.rsplit("/", 1)[-1]
        match = re.fullmatch(r"(\d{4})_(hg19|hg38|phenotype)\.(zip|sha256)", filename)
        if match is None:
            continue
        key = (match[1], match[2])
        if match[3] == "sha256":
            checksums[key] = url
        else:
            archives[(key, url)] = url

    return [_record(key[0], key[1], url, checksums.get(key, ""), kind, when, evidence_url) for key, url in sorted(archives)]


def _record(tag, component, url, checksum_url, kind, when, evidence_url):
    try:
        date(2000 + int(tag[:2]), int(tag[2:]), 1)

    except ValueError as error:
        raise _error("source_release_invalid", "Release identifier must encode a valid YYMM month.", evidence_url) from error

    return {"release": tag, "component": component, "download_url": url,
            "checksum_url": checksum_url, "date_basis": kind, "available_by": when,
            "evidence_url": evidence_url}


def _parsed(records=None, requests=None, notes=None):
    return {"records": records or [], "requests": requests or [], "notes": notes or []}


def _text_links(text):
    urls = re.findall(r"https?://[^\s<>\x60]+", text)
    return [{"href": url.rstrip(").,]"), "rel": "", "class": ""} for url in urls]


def _capture_date(receipt):
    headers = receipt.get("response_headers", "")
    matches = re.findall(r"^memento-datetime:\s*(.+)$", headers, re.IGNORECASE | re.MULTILINE)
    if not matches:
        raise _error("source_archive_undated", "Archived listing lacks a Memento capture timestamp.", receipt["final_url"])
    try:
        timestamp = parsedate_to_datetime(matches[-1].strip())
        return timestamp.astimezone(timezone.utc).date().isoformat()
    except (ValueError, TypeError) as error:
        raise _error("source_archive_undated", "Invalid Memento timestamp.", receipt["final_url"]) from error


def _original_archive_url(url):
    match = re.search(r"/web/\d+[a-z_]*/(https?://.+)", url)
    if match is None:
        return url
    return match[1]


def _html_next_pages(links, request):
    pages = []
    for link in links:
        if "next" not in link["rel"].split() and "next_page" not in link["class"].split():
            continue
        url = urljoin(request["url"], link["href"])
        if urlsplit(url).hostname != "github.com":
            raise _error("source_pagination_invalid", "Unexpected pagination host.", url)
        pages.append({"kind": request["kind"], "url": url})
    return pages


def _api_next_pages(receipt, request):
    headers = receipt.get("response_headers", "")
    links = re.findall(r'<([^>]+)>;\s*rel="next"', headers)
    pages = []
    for url in links:
        if urlsplit(url).hostname != "api.github.com":
            raise _error("source_pagination_invalid", "Unexpected API pagination host.", url)
        pages.append({"kind": request["kind"], "url": url})
    return pages


def _date(value, source):
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            raise ValueError
        return timestamp.astimezone(timezone.utc).date().isoformat()
    except (ValueError, TypeError, AttributeError) as error:
        raise _error("source_date_invalid", "Expected an explicit timestamp with timezone.", source) from error


def _json_list(text, source):
    value = _json(text, source)
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise _error("source_json_invalid", "Expected an array of source records.", source)
    return value


def _json_object(text, source):
    value = _json(text, source)
    if not isinstance(value, dict):
        raise _error("source_json_invalid", "Expected a source object.", source)
    return value


def _json(text, source):
    try:
        return json.loads(text)
    except ValueError as error:
        raise _error("source_json_invalid", "Source is not valid JSON.", source) from error


def _require_fields(record, fields, source):
    for field in fields:
        if not isinstance(record.get(field), str):
            raise _error("source_field_invalid", "Missing or invalid field: " + field, source)


def _html(text):
    parser = _Page()
    parser.feed(text)
    parser.close()
    return parser


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.times = []
        self.body_links = []
        self.body_found = False
        self.body_done = False
        self.body_depth = 0

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if tag == "relative-time" and attributes.get("datetime"):
            self.times.append(attributes["datetime"])
        if tag == "td":
            self._enter_body(attributes)
        if tag == "a" and attributes.get("href"):
            self._add_link(attributes)

    def handle_endtag(self, tag):
        if tag != "td" or not self.body_depth:
            return
        self.body_depth -= 1
        if self.body_depth == 0:
            self.body_done = True

    def _enter_body(self, attributes):
        if self.body_done:
            return
        if self.body_depth:
            self.body_depth += 1
            return
        if "comment-body" in attributes.get("class", "").split():
            self.body_found = True
            self.body_depth = 1

    def _add_link(self, attributes):
        link = {name: attributes.get(name, "") for name in ("href", "rel", "class")}
        self.links.append(link)
        if self.body_depth:
            self.body_links.append(link)


def _error(code, message, source):
    return ValueError({"code": code, "message": message, "context": {"source": source}})
