"""
Unit: exomiser.dataset_normalization
Layer: Orchestrator
Purpose: Route artifacts to the normalization procedure for their observed format.
Contract: Trust descriptors produced by acquisition's format adapter. Do not
          infer format from a release date, reuse another release's files or
          mutate inputs. Each case returns a list of normalized artifacts; a
          legacy variants store also produces its historical ClinVar projection.
          Deep inspection is available separately for software validation.
          Preserve original descriptors and declared transformations for inspection.
"""

from . import matrix, relational, transcripts, unchanged, variants


def normalize(original, engine, workspace):
    # Phase 1: Normalize each artifact using the procedure shared by its format.
    normalized = []

    for artifact in original["artifacts"]:
        normalized.extend(_normalize_artifact(artifact, engine, workspace))

    return {"artifacts": normalized, "interval": original["interval"],
            "data_directory": str(workspace["work"] / "native")}


def _normalize_artifact(artifact, engine, workspace):
    match (artifact["role"], artifact["format"]):
        case ("relational", "h2-pagestore"):
            return relational.upgrade(artifact, engine, workspace)

        case ("network", "h2-mvstore-1"):
            return matrix.upgrade(artifact, engine, workspace)

        case ("network", "gzip-pair"):
            return matrix.preserve_pair(artifact, engine, workspace)

        case ("variants", "exomiser-legacy"):
            return variants.migrate(artifact, engine, workspace)

        case ("transcripts", "jannovar-legacy"):
            return transcripts.rebuild(artifact, engine, workspace)

        case ("relational", "h2-mvstore-3") | ("network", "h2-mvstore-3"):
            return unchanged.preserve(artifact, engine, workspace)

        case ("variants", "exomiser-typed") | ("clinvar", "exomiser-typed"):
            return unchanged.preserve(artifact, engine, workspace)

        case ("transcripts", "jannovar-compatible") | ("support", "as-shipped"):
            return unchanged.preserve(artifact, engine, workspace)

        case _:
            raise ValueError({
                "code": "normalization_format_unsupported",
                "message": "No normalization procedure is defined for this artifact format.",
                "context": {"role": artifact["role"], "format": artifact["format"]},
            })
