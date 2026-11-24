"""Bind the existing main-experiment converters to the original 14.0.2 runtime.

No main-study coordinator, patient input, result or selected software is used.
The acquisition and processing owners retain their existing cleanup contracts.
"""

from contextlib import contextmanager
from pathlib import Path
import shutil

from common import files
from exomiser.exomiser_engine import runtime
from exomiser import dataset_processing
from exomiser.dataset_processing import acquisition, storage
from exomiser.dataset_normalization import normalize
from exomiser.dataset_inspection import semantics
from exomiser.adapters import analysis

from . import downloads as acquisition_downloads


def initialize(settings, catalogue, *, study=None):
    if study is not None:
        study.reporter.update("initialization", stage="original executable and historical readers")

    selection = {"version": "14.0.2", "distribution": catalogue["software"]}
    prepared = runtime.prepare(selection, settings.directories.system / "fairbench-engine", {})

    if study is not None:
        files.write_json(study.directory / "runtime.json", prepared["identity"])

    return {"selection": selection, "runtime": prepared, "local_sources": {}}


@contextmanager
def prepared(state, engine, settings, study, *, pending=()):
    directory = settings.directories.system / "fairbench-processing"
    downloads = directory / "downloads"
    workspace = storage.prepare_workspace(directory, state)
    workspace["downloads"] = downloads
    failure = None

    try:
        study.reporter.update("measurements", stage="historical acquisition", snapshot=state["id"])
        acquisition_downloads.acquire(state, downloads, workspace["reports"], study.reporter)
        original = acquisition.acquire(state, engine, workspace, reporter=study.reporter)
        # Verified extracted members are the converters' inputs. Keep a raw archive
        # only if another state still needs it, avoiding an unnecessary second copy.
        dataset_processing.release_unused(downloads, pending)
        study.reporter.update("measurements", stage="historical normalization", snapshot=state["id"])
        normalized = normalize(original, engine, workspace)
        inspection = {"status": "not_run", "reason": "explicit_software_validation_only"}

        if settings.deep_inspection:
            study.reporter.update("measurements", stage="conversion semantic inspection", snapshot=state["id"])
            inspection = {"status": "passed", "semantics": semantics.compare(original, normalized, engine, workspace)}

        properties = analysis.properties(normalized)
        phenotype = Path(normalized["data_directory"]) / (state["phenotype"]["release"] + "_phenotype")
        properties += "exomiser.phenotype.data-directory=" + phenotype.as_posix() + "\n"
        files.write_json(workspace["reports"] / "normalization.json", normalized)
        files.write_json(workspace["reports"] / "inspection.json", inspection)
        native = {"java": engine["runtime"]["identity"]["java"], "jar": str(engine["runtime"]["jar"]),
                  "snapshot_id": state["id"], "normalized_properties": properties}

        yield native, workspace

    except BaseException as error:
        failure = error
        storage.record_failure(workspace, error)
        raise

    finally:
        # The processing owner releases scratch before its small diagnostics are copied.
        _finish(workspace, study.directory / "states" / state["id"], failure)

        if failure is None:
            dataset_processing.release_unused(downloads, pending)


def _finish(workspace, destination, failure):
    try:
        storage.cleanup(workspace, failure)
        _reports(workspace, destination, failure)

    except BaseException as error:
        failure = error
        raise

    finally:
        storage.discard_reports(workspace, failure)


def _reports(workspace, destination, failure):
    try:
        shutil.copytree(workspace["reports"], destination, dirs_exist_ok=True)

    except Exception as error:
        if failure is None:
            raise

        failure.add_note("Could not preserve normalization diagnostics: " + str(error))
