"""
Unit: exomiser.dataset_normalization.relational
Layer: Orchestrator
Purpose: Upgrade phenotype and genome PageStores through H2's own upgrade route.
Contract: Read source with H2 1.4.200; import into a fresh target with FROM_1X.
          Retain original data for independent exhaustive inspection.
          Own the SQL dump, partial database and its H2 sidecar files. Delete
          them locally on every exit, preserving the original conversion error.
"""

from pathlib import Path

from ..adapters import files, java, staging
from . import schema


def upgrade(artifact, engine, workspace):
    # Phase 1: Name the files owned by this conversion.
    source = Path(artifact["files"][0]["path"])
    target = staging.destination(artifact, workspace, source.name.replace(".h2.db", ".mv.db"))
    dump = workspace["work"] / (artifact["id"] + ".sql")
    temporary_base = target.with_name(target.name.removesuffix(".mv.db") + ".tmp")
    temporary_database = Path(str(temporary_base) + ".mv.db")
    temporary_files = [dump, temporary_database, *[
        Path(str(temporary_base) + suffix)
        for suffix in (".trace.db", ".lock.db", ".temp.db", ".mv.db.tempFile", ".mv.db.newFile")
    ]]
    # Keep exporter diagnostics in the process log, never beside the source database.
    legacy_url = ("jdbc:h2:file:" + source.as_posix().removesuffix(".h2.db")
                  + ";IFEXISTS=TRUE;ACCESS_MODE_DATA=r;MV_STORE=FALSE;TRACE_LEVEL_FILE=0")
    failure = None

    # Phase 2: Export the source, import into a temporary database and publish.
    try:
        _h2(engine, "h2_legacy", "Script", ["-url", legacy_url, "-user", "sa", "-password", "", "-script", dump],
            workspace, artifact["id"] + "-export")
        _h2(engine, "pinned", "RunScript", ["-url", "jdbc:h2:file:" + temporary_base.as_posix(),
            "-user", "sa", "-password", "", "-script", dump, "-options", "FROM_1X"],
            workspace, artifact["id"] + "-import")
        defaults = schema.complete_missing_schema(temporary_base, artifact["component"], engine, workspace, artifact["id"])
        published = staging.publish(temporary_database, target)

        return [staging.result(artifact, [published], "h2_pagestore_upgrade", schema_defaults=defaults)]

    except BaseException as error:
        failure = error
        raise

    finally:
        # Phase 3: Release the dump and all known H2 files at the temporary base.
        files.delete_files(temporary_files, failure=failure)


def _h2(engine, reader, tool, arguments, workspace, label):
    command = [engine["runtime"]["identity"]["java"], "-Xmx4g", "-cp", java.classpath(engine, reader),
               "org.h2.tools." + tool, *map(str, arguments)]

    return java.execute(command, workspace, label)
