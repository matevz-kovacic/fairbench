"""Date each reviewed paper independently while preserving its original assertion."""

from .. import publication
from .evidence import validate_external_publication


def resolve(records, publications):
    dated = []

    for source in records:
        if source.get("source") == "gencc_assertion":
            dated.append(source)
            continue

        record = {**source, "asserted_date": source["date"]}

        # A reviewed public disclosure without a PMID has its own dated source.
        # It must never inherit the date or identifier of a later journal paper.
        if not source.get("pmid") and source.get("external_publication"):
            validate_external_publication(source["external_publication"])
            record.update(usable=True, date_basis="reviewed_external_publication")
            dated.append(record)
            continue

        try:
            published = publication.resolve(publications.get(source["pmid"]))

            if published["requires_verification"]:
                raise ValueError("publication_date_requires_verification")

        except ValueError as error:
            record.update(usable=False, dating_issue=str(error))

        else:
            record.update(usable=True, date=published["date"], lower=published["lower"], upper=published["upper"],
                          doi=published["doi"], same_work_pmids=published["same_work_pmids"], publication=published)

        dated.append(record)

    return dated
