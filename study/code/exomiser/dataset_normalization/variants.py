"""
Unit: exomiser.dataset_normalization.variants
Layer: Orchestrator
Purpose: Stream complete legacy variant migrations and project historical ClinVar.
Contract: Check both process exits and the migrator's completeness protocol.
          Independent decoding and projection checks belong to explicit inspection.
"""

from ..adapters import files, java, staging


def migrate(artifact, engine, workspace):
    # Phase 1: Stream the whole source into the pinned typed store.
    source = artifact["files"][0]["path"]
    target = staging.destination(artifact, workspace)
    partial = target.with_name(target.name + ".partial")
    clinvar_target = target.with_name(target.name.replace("_variants.", "_clinvar."))
    temporary = clinvar_target.with_name(clinvar_target.name + ".tmp")
    failure = None

    try:
        left = java.command(engine, "h2_legacy", "RawAlleleExport", [source, "full"], workspace)
        right = java.command(engine, "pinned", "MigrateAlleleStore", [target, "full"], workspace)
        java.pipe(left, right, workspace, artifact["id"] + "-migration")
        migrated = staging.result(artifact, [staging.file_record(target)], "allele_migration")

        # Phase 2: Reconstruct only the ClinVar records carried by this same release.
        # Review note: Reconstruct the historical ClinVar projection
        # This projection reads the migrated historical store, not a current ClinVar
        # download. Successful conversion records format compatibility; full source
        # and target preservation still requires the separate native inspection.
        java.run(engine, "pinned", "BuildClinVarStore", [target, temporary], workspace, artifact["id"] + "-clinvar")
        clinvar = staging.result(artifact, [staging.publish(temporary, clinvar_target)], "clinvar_projection")
        clinvar.update({"id": artifact["id"] + "-clinvar", "role": "clinvar", "projected_from": str(target)})

        return [migrated, clinvar]

    except BaseException as error:
        failure = error
        raise

    finally:
        files.delete_files((partial, temporary), failure=failure)
