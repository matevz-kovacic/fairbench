"""The same compact scientific record can be used by separate system adapters."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Measurement:
    patient_id: str
    patient_publication_date: str
    dataset_index: int
    dataset_id: str
    dataset_date: str
    correct_gene_rank: int | None
    candidate_count: int | None
    outcome: str
    disease_ids: str
    novelty_stratum: str
    gene_status_at_publication: str
    association_status_at_publication: str
    disease_status_at_publication: str
    novelty_evidence_id: str
    novelty_basis: str
    higher_score_count: int | None = None
    tied_score_count: int | None = None

    def __post_init__(self):
        if self.novelty_stratum not in ("known_association", "new_association_known_gene", "new_disease_gene", "unresolved"):
            raise ValueError("Unknown patient novelty stratum")

        if self.novelty_basis not in ("curated_evidence", "cohort_first_observed", "unresolved"):
            raise ValueError("Unknown patient novelty basis")

        if (self.novelty_stratum == "unresolved") != (self.novelty_basis == "unresolved"):
            raise ValueError("Patient novelty stratum and basis disagree")

        for status in (self.gene_status_at_publication, self.association_status_at_publication, self.disease_status_at_publication):
            if status not in ("known", "new", "unresolved"):
                raise ValueError("Unknown patient knowledge status")

        if len(self.novelty_evidence_id) != 64 or any(value not in "0123456789abcdef" for value in self.novelty_evidence_id):
            raise ValueError("Patient novelty evidence requires a SHA-256 identity")

        for value in (self.dataset_index, self.correct_gene_rank, self.candidate_count,
                      self.higher_score_count, self.tied_score_count):
            if value is not None and type(value) is not int:
                raise ValueError("Ranks, indices and candidate counts must be integers")

        if self.dataset_index < 0:
            raise ValueError("Dataset indices must be nonnegative")

        match self.outcome:
            case "ranked":
                if self.correct_gene_rank is None or self.candidate_count is None or not 1 <= self.correct_gene_rank <= self.candidate_count:
                    raise ValueError("A ranked result requires a rank within the candidate set")

                if self.higher_score_count != self.correct_gene_rank - 1 or self.tied_score_count is None:
                    raise ValueError("A ranked result requires verified higher-score and tie counts")

                if not 1 <= self.tied_score_count <= self.candidate_count - self.higher_score_count:
                    raise ValueError("The tie group must fit within the candidate set")

            case "not_ranked":
                if self.correct_gene_rank is not None or self.candidate_count is None or self.candidate_count < 0:
                    raise ValueError("A missing gene requires a known candidate count and no rank")

                if self.higher_score_count is not None or self.tied_score_count != 0:
                    raise ValueError("An absent gene has no higher-score count and an empty tie group")

            case "failed":
                if self.correct_gene_rank is not None or self.candidate_count is not None:
                    raise ValueError("A failed run cannot supply a scientific rank or count")

                if self.higher_score_count is not None or self.tied_score_count is not None:
                    raise ValueError("A failed run cannot supply scientific tie counts")

            case _:
                raise ValueError("Unknown measurement outcome: " + self.outcome)


@dataclass(frozen=True)
class ResultsHandle:
    directory: Path
    manifest: Path
    database: Path
    records: Path
    exclusions: Path
    schema: Path
