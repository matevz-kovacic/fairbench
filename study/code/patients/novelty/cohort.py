"""First observed gene and association publications in the complete dated cohort.

These observations are proxies for historical knowledge. They cannot override
reviewed discoveries, unresolved curated evidence or known date corrections.
Measurement eligibility does not restrict the historical evidence population.
"""

from ..publication import same_work


def index(evidence):
    observations = {}

    for subject, records in evidence.items():
        match subject:
            case ("gene", gene):
                constraints = _discoveries(records)

            case ("association", gene, _):
                constraints = _discoveries(records) + _discoveries(evidence.get(("gene", gene), []))

            case _:
                continue

        observations[subject] = []

        for record in records:
            if record["source"] != "published_patient":
                continue

            blocked = [row for row in constraints if _conflicts(record, row)]
            observations[subject].append({**record, "cohort_usable": not blocked,
                                          "cohort_corrections": blocked})

    return observations


def resolve(published, observations):
    own = [row for row in observations if row["pmid"] == published["pmid"]]

    if not own:
        return "unresolved", [], "cohort_observation_missing"

    if any(not row["cohort_usable"] for row in own):
        return "unresolved", own, "cohort_observation_conflicts_with_reviewed_discovery"

    usable = [row for row in observations if row["cohort_usable"]]
    independent = [row for row in usable if not same_work(published, row)]
    earlier = [row for row in independent if row["upper"] < published["lower"]]
    versions = [row for row in usable if row["pmid"] != published["pmid"] and same_work(published, row)
                and row["lower"] < published["lower"]]
    overlapping = [row for row in independent if row["lower"] <= published["upper"] and row["upper"] >= published["lower"]]

    match bool(earlier), bool(versions), bool(overlapping):
        case True, _, _:
            first = min(earlier, key=lambda row: (row["upper"], row["lower"], row["pmid"]))

            return "known", [first], "earlier_independent_cohort_publication"

        case _, True, _:
            return "unresolved", versions + own, "earlier_version_of_case_publication"

        case _, _, True:
            return "unresolved", overlapping + own, "overlapping_cohort_publication_dates"

        case _:
            return "new", own, "first_observed_cohort_publication"


def _discoveries(records):
    return [row for row in records if row["source"] != "published_patient" and row["first_report"]]


def _conflicts(observation, discovery):
    if not discovery.get("usable", True):
        return True

    if same_work(observation, discovery):
        return False

    return observation["lower"] <= discovery["upper"]
