"""Positive dated gene-disease assertions; never infer novelty from absence."""

import csv
from datetime import date


def read(path, checksum):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        required = {"gene_curie", "disease_curie", "classification_title", "submitted_as_date", "submitted_run_date"}

        if not required.issubset(reader.fieldnames or []):
            raise ValueError("GenCC export lacks dated assertion fields")

        for row in reader:
            match row["classification_title"]:
                case "Definitive" | "Strong" | "Moderate":
                    state = "supports"

                case "Disputed Evidence" | "Refuted Evidence":
                    state = "disputes"

                case _:
                    continue

            gene = row["gene_curie"]
            diseases = sorted({row.get(key, "") for key in ("disease_curie", "disease_original_curie", "submitted_as_disease_id")} - {""})

            if not gene.startswith("HGNC:") or not diseases:
                raise ValueError("GenCC assertion lacks gene or disease identity")

            record = {"source": "gencc_assertion", "source_sha256": checksum, "first_report": False,
                      "pmid": "", "assertion_state": state, "classification": row["classification_title"],
                      "assertion_id": row.get("sgc_id") or row.get("uuid"), "version": row.get("version_number", ""),
                      "association_key": [gene, row["disease_curie"], row.get("moi_curie", "")],
                      "submitter": row.get("submitter_title", ""), "curation_date": row["submitted_as_date"],
                      "submission_date": row["submitted_run_date"], "report_url": row.get("submitted_as_public_report_url", ""),
                      "cited_pmids": row.get("submitted_as_pmids", ""),
                      "date_basis": "later_of_curation_evaluation_and_GenCC_submission"}

            try:
                evaluated = date.fromisoformat(row["submitted_as_date"][:10])
                submitted = date.fromisoformat(row["submitted_run_date"][:10])

            except ValueError:
                record.update(usable=False, dating_issue="assertion_date_missing", date="", lower="", upper="")

            else:
                when = max(evaluated, submitted).isoformat()
                record.update(usable=True, date=when, lower=when, upper=when)

            subjects = [["gene", gene], *[["association", gene, identifier] for identifier in diseases]]

            if state == "supports":
                subjects.extend(["disease", identifier] for identifier in diseases)

            for subject in subjects:
                yield {**record, "subject": subject}
