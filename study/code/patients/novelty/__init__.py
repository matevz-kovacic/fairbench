"""Patient metadata derived independently of measured systems and their results."""

from . import cohort, evidence
from .classification import classify


def annotate(patients, reviewed):
    indexed = evidence.index(patients, reviewed)
    observations = cohort.index(indexed)

    for patient in patients:
        patient["novelty"] = classify(patient, indexed, observations=observations)


def diseases(packet):
    result = {}

    for interpretation in packet.get("interpretations", []):
        diagnosis = interpretation.get("diagnosis", {})

        if not any(item.get("interpretationStatus") == "CAUSATIVE" for item in diagnosis.get("genomicInterpretations", [])):
            continue

        term = diagnosis.get("disease", {})
        identifier = term.get("id")

        if identifier and ":" in identifier:
            result[identifier] = {"id": identifier, "label": term.get("label", "")}

    return [result[key] for key in sorted(result)]
