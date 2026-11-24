"""Patient-relative scheduling against the complete initialized dataset timeline."""

from bisect import bisect_left
from calendar import monthrange
from collections import defaultdict
from datetime import date


def build(patients, intervals, study_date):
    timelines = defaultdict(list)
    identifiers = set()
    assemblies = {interval["assembly"] for interval in intervals}

    for interval in intervals:
        if not _date(interval["start_inclusive"]):
            raise ValueError("Dataset start must be a canonical ISO date")

        if interval["id"] in identifiers:
            raise ValueError("Duplicate dataset ID")

        identifiers.add(interval["id"])

        if interval["start_inclusive"] <= study_date.isoformat():
            timelines[interval["assembly"]].append(interval)

    for timeline in timelines.values():
        timeline.sort(key=lambda item: item["start_inclusive"])

        if len({item["start_inclusive"] for item in timeline}) != len(timeline):
            raise ValueError("Multiple dataset states start on the same date")

    jobs, exclusions, metadata = [], [], []
    seen = set()

    for patient in patients:
        identifier = patient["patient_id"]

        if identifier in seen:
            raise ValueError("Duplicate patient ID")

        seen.add(identifier)
        if patient["assembly"] not in assemblies:
            raise ValueError("Patient assembly is absent from the dataset catalogue: " + str(patient["assembly"]))

        timeline = timelines[patient["assembly"]]
        reason, baseline = _baseline(patient, timeline, study_date)

        if reason:
            exclusions.append({"patient_id": identifier, "reason": reason})
            continue

        novelty = patient["novelty"]
        context = {"disease_ids": ";".join(item["id"] for item in patient["diseases"]),
                   "novelty_stratum": novelty["stratum"], "gene_status_at_publication": novelty["gene_status"],
                   "association_status_at_publication": novelty["association_status"],
                   "disease_status_at_publication": novelty["disease_status"], "novelty_evidence_id": novelty["evidence_id"],
                   "novelty_basis": novelty["basis"]}
        metadata.append({"patient_id": identifier, "publication": patient["publication"],
                         "diseases": patient["diseases"], "novelty": novelty})

        for index, interval in enumerate(timeline[baseline:]):
            jobs.append({"patient_id": identifier, "patient_publication_date": patient["publication"]["date"],
                         "dataset_id": interval["id"], "dataset_date": interval["start_inclusive"], "dataset_index": index, **context})

    return {"jobs": jobs, "exclusions": exclusions, "patient_metadata": metadata,
            "policy": ("Index zero is the last snapshot strictly before publication; all later states follow. "
                       "Partial dates must resolve to the same baseline throughout their bounds.")}


def _baseline(patient, timeline, study_date):
    publication = patient.get("publication")

    if publication is None:
        return patient.get("exclusion") or "publication_date_missing", None

    if any(not _date(publication.get(key)) for key in ("lower", "upper")):
        return "publication_date_invalid", None

    if publication["lower"] > publication["upper"]:
        return "publication_date_interval_inverted", None

    label = publication.get("date")

    if _date(label):
        if not publication["lower"] <= label <= publication["upper"]:
            return "publication_date_outside_bounds", None

    elif label not in _partial_labels(publication["lower"], publication["upper"]):
        return "publication_date_invalid", None

    if publication["upper"] > study_date.isoformat():
        return "publication_after_study_date_or_uncertain", None

    starts = [item["start_inclusive"] for item in timeline]

    if not starts or publication["upper"] <= starts[0]:
        return "no_prepublication_snapshot", None

    if publication.get("requires_verification"):
        return "publication_date_requires_verification", None

    # Review note: Strict date boundary and uncertain dates
    # bisect_left deliberately excludes a release on the publication date:
    # the baseline must be strictly earlier. Both bounds must select the same
    # state; choosing the midpoint of an uncertain date could admit later data.
    first = bisect_left(starts, publication["lower"]) - 1
    last = bisect_left(starts, publication["upper"]) - 1

    if first < 0:
        return "no_prepublication_snapshot", None

    if first != last:
        return "publication_date_spans_dataset_boundary", None

    if patient.get("exclusion"):
        return patient["exclusion"], None

    return "", first


def _date(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value

    except ValueError:
        return False


def _partial_labels(lower, upper):
    labels = {lower + "/" + upper}
    first, last = date.fromisoformat(lower), date.fromisoformat(upper)

    if first.year == last.year and (first.month, first.day, last.month, last.day) == (1, 1, 12, 31):
        labels.add(str(first.year))

    if (first.year, first.month) == (last.year, last.month) and first.day == 1 and last.day == monthrange(first.year, first.month)[1]:
        labels.add(lower[:7])

    return labels
