"""
Unit: original_benchmarks.fidelity
Layer: Core
Purpose: State what a reference replay and its temporal comparison establish.
Contract: Report observed checks separately from unavailable author evidence.
          Successful execution alone cannot certify a correction to paper accuracy.
"""

from common import files


def write(directory, system, records):
    document = assess(system, records, directory)
    files.write_json(directory / "publication" / "fidelity.json", document)


def assess(system, records, directory):
    common = {
        "system": system, "measured_entries": len(records),
        "temporal_pairs": sum("historical" in row["arms"] for row in records),
        "software_validation_only": any(row["software_test_only"] for row in records),
        "paper_accuracy_correction_supported": False,
        "full_information_fairbench_certified": False,
        "date_scope": "Cited source-paper dates with explicit earlier-case reviews; not exhaustive first-appearance verification.",
        "temporal_scope": "Whole recovered database states; fixed software may contain knowledge without independently dated provenance.",
    }

    match system:
        case "lirical":
            return common | {
                "reference_kind": "recovered_2022_reference", "author_endpoint_verified": True,
                "deposited_patient_results_reproduced": None,
                "blockers": ["The October 2019 paper annotations have not been recovered.",
                             "The 2022-10-05 reference is not the original paper database."],
                "permitted_interpretation": "Paired effect of changing recovered knowledge states using original LIRICAL 1.0.0 native disease ranking.",
            }

        case "phen2gene":
            from .phen2gene.measurement.scoring import replay_matches

            rebuilt = directory / "states" / "rebuilt_reference.json"
            checks = files.read_json(rebuilt)["checks"] if rebuilt.is_file() else []
            controls = [row.get("released_comparison", {}) for row in checks]
            equal = bool(controls) and all(row.get("released_term_present") and row.get("same_raw_scores")
                                          and row.get("same_candidate_identities")
                                          and row.get("released_weight") == row.get("rebuilt_weight") for row in controls)

            return common | {
                "reference_kind": "released_reference_and_separate_rebuilt_control", "author_endpoint_verified": True,
                "deposited_patient_results_reproduced": sum(replay_matches(row["reference_check"]) for row in records),
                "released_replay_mismatches": sum(not replay_matches(row["reference_check"]) for row in records),
                "rebuilt_terms_checked": len(controls), "all_rebuilt_terms_match_released": equal,
                "term_handling": "Released scoring uses the author's weight_assignment replacements; rebuilt and historical scoring use the supplied terms and the Perl generator's handling. Actual scoring keys are retained in each arm's weights.",
                "blockers": ["Released and regenerated term tables/weights must match before their differences can be attributed solely to time.",
                             "Fixed generator coefficients lack pre-case training provenance."],
                "permitted_interpretation": "Released-output replay plus a separate rebuilt-versus-historical comparison; keep the reconstruction control visible.",
            }

        case "phen2disease":
            return common | {
                "reference_kind": "released_profiles_with_regenerated_matrix", "author_endpoint_verified": False,
                "deposited_patient_results_reproduced": None,
                "blockers": ["Original saved similarity matrix and complete per-case outputs have not been recovered.",
                             "Original evaluation tie/order convention is unverified; fractional tie credit is an explicit analysis convention."],
                "permitted_interpretation": "Paired reconstructed-reference versus historical comparison using verified author scoring statements.",
            }

        case _:
            raise ValueError("Unsupported reassessment system")
