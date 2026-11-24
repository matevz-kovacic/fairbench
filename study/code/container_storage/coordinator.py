"""Import once, run with Linux storage, then export the durable scientific reports."""

from common import files

from . import capacity, locking, process, transfer
from .layout import Layout, validate_arguments


def run(system, arguments, layout=None):
    layout = layout or Layout()

    # Phase 1: Keep invocation paths inside the declared persistent volumes.
    validate_arguments(system, arguments, layout)

    if "--help" in arguments or "-h" in arguments:
        return _execute(system, arguments, layout)

    names = ["patients"] if system == "prepare" else ["patients", system]
    names = [system] if layout.original else names
    readers = ["patients"] if not layout.original and system != "prepare" else []

    # Phase 2: Protect the shared preparation and each system's exclusive ownership.
    with locking.hold(layout.control, names, readers=readers):
        capacity.check(system, layout)

        if system == "prepare":
            _import("patients", layout)

            return _execute(system, arguments, layout)

        if not layout.original and not (layout.control / "data-patients.json").exists():
            raise ValueError("Run docker compose run --rm prepare before measurements.")

        _import(system, layout)

        # Phase 3: The existing launcher retains frozen code and resumes saved cells.
        failure = None

        try:
            code = _execute(system, arguments, layout)

        except BaseException as error:
            failure = error
            raise

        # Review note: Export only after scientific writers have stopped
        # The finally path also exports failure evidence. It runs after _execute
        # returns or raises, so live writers are not copied as if they were complete.
        # The persistent Linux result volume remains the authoritative state.
        finally:
            # Phase 4: Export after writers close; the Linux volume remains authoritative.
            try:
                _export(system, layout)

            except Exception as error:
                if failure is None:
                    raise

                failure.add_note("Report export also failed: " + str(error))

        return code


def manage(action, system, layout=None):
    layout = layout or Layout()
    owners = list(layout.systems) if layout.original else ["patients", *layout.systems]
    selected = owners if system == "all" else [system]

    # Phase 1: Take every required lock before any migration or destructive reset.
    with locking.hold(layout.control, selected):
        # Phase 2: Each volume owner handles only its explicit paths.
        for name in selected:
            match action:
                case "migrate":
                    _import(name, layout)
                case "export":
                    if name != "patients":
                        _export(name, layout)
                case "reset":
                    _reset(name, layout)
                case _:
                    raise ValueError("Unknown storage action: " + action)

    return 0


def _import(system, layout):
    if (layout.control / ("reset-" + system + ".json")).exists():
        raise ValueError("Interrupted reset; repeat docker compose run --rm storage reset " + system)

    for identifier, source, destination, kind in layout.volumes(system):
        transfer.seed(identifier, source, destination, kind, layout.control)


def _execute(system, arguments, layout):
    check = None if "--help" in arguments or "-h" in arguments else lambda: capacity.check(system, layout)

    if layout.original:
        transfer.own(layout.data / "locks")

        return process.execute(system, arguments, original=True, check=check)

    return process.execute(system, arguments, check=check)


def _export(system, layout):
    try:
        transfer.export(layout.results / system, layout.exports / system, layout.control, system, project=layout.project)

    except Exception as error:
        compose = "docker compose -f original_benchmarks/compose.yaml" if layout.original else "docker compose"
        error.add_note("Scientific results remain in the Docker volume. Retry with: "
                       + compose + " run --rm storage export " + system)
        raise


def _reset(system, layout):
    pending = layout.control / ("reset-" + system + ".json")
    transfer.publish(pending, {"system": system})

    for identifier, source, destination, kind in layout.volumes(system):
        transfer.clear(destination)
        transfer.own(destination)
        files.delete_file(layout.control / (identifier + ".jsonl"), missing_ok=True)
        # Never reimport the legacy host copy after an intentional clean reset.
        transfer.publish(layout.control / (identifier + ".json"), {"schema": 1, "origin": "reset", "files": 0, "bytes": 0})

    if system != "patients":
        transfer.clear(layout.exports / system)
        files.delete_file(layout.control / ("export-" + system + ".json"), missing_ok=True)

    files.delete_file(pending)
    print("Storage | reset " + system, flush=True)
