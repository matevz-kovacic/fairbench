"""
Unit: exomiser.dataset_normalization.matrix
Layer: Orchestrator
Purpose: Normalize legacy network matrices while keeping each release's own index.
Contract: Convert format 1 using the reviewed binary workers. Gzip pairs remain
          unchanged and are configured explicitly by the engine-test adapter.
          Own and delete the intermediate and partial output on every exit.
          Return only the published matrix; never require caller cleanup of
          conversion temporaries. Preserve the original conversion exception.
"""

from ..adapters import files, java, staging


def upgrade(artifact, engine, workspace):
    # Phase 1: Name the temporary files owned by this conversion.
    intermediate = workspace["work"] / (artifact["id"] + ".bin")
    source = artifact["files"][0]["path"]
    target = staging.destination(artifact, workspace)
    temporary = target.with_name(target.name + ".tmp")
    failure = None

    # Phase 2: Export, convert and publish the completed matrix.
    try:
        java.run(engine, "h2_legacy", "MvExport", [source, intermediate], workspace, artifact["id"] + "-export")
        java.run(engine, "pinned", "MvImport", [intermediate, temporary], workspace, artifact["id"] + "-import")
        published = staging.publish(temporary, target)

        return [staging.result(artifact, [published], "matrix_format_upgrade")]

    except BaseException as error:
        failure = error
        raise

    finally:
        # Phase 3: Release this conversion's internal files here, including partial writes.
        files.delete_files((intermediate, temporary), failure=failure)


def preserve_pair(artifact, engine, workspace):
    return [staging.preserve(artifact, workspace)]
