"""
Unit: exomiser.dataset_normalization.transcripts
Layer: Orchestrator
Purpose: Rebuild incompatible transcript containers from historical models.
Contract: The writing-era library reads the source; the pinned library rebuilds
          it. Complete model comparison is performed by inspection.
"""

from ..adapters import files, java, staging


def rebuild(artifact, engine, workspace):
    # Phase 1: Read every source transcript using its writing library.
    reader = "jannovar_" + artifact["writing_version"]
    dump = workspace["work"] / (artifact["id"] + ".dump")
    target = staging.destination(artifact, workspace)
    temporary = target.with_name(target.name + ".tmp")
    failure = None

    try:
        java.run(engine, reader, "DumpTranscripts", [artifact["files"][0]["path"], dump], workspace, artifact["id"] + "-source")
        # Phase 2: Rebuild through the pinned model API without importing modern data.
        java.run(engine, "pinned", "BuildTranscriptDatabase", [dump, temporary], workspace, artifact["id"] + "-build")
        published = staging.publish(temporary, target)

        # Review note: Defaults are declared assumptions
        # Older transcript models do not encode all fields expected by the newer
        # writer. These defaults are explicit adaptations, not recovered historical
        # observations; inspection must distinguish preserved fields from defaults.
        return [staging.result(artifact, [published], "transcript_rebuild",
                              declared_defaults=["hasSubstitutions=false", "hasIndels=false", "alignment=ungapped"])]

    except BaseException as error:
        failure = error
        raise

    finally:
        files.delete_files((dump, temporary), failure=failure)
