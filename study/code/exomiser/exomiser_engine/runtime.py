"""
Unit: exomiser.exomiser_engine.runtime
Layer: Orchestrator
Purpose: Prepare the selected executable and independent historical readers.
Contract: Verify pinned archives before installation; reuse verified local
          downloads. Historical libraries decode data only, never rank patients.
"""

from pathlib import Path

from common import downloads, http
from ..adapters import files, java, zipfiles


def prepare(selection, directory, local_sources):
    # Phase 1: Install the selected runnable distribution from its pinned bytes.
    root = directory / "runtime"
    root.mkdir(parents=True, exist_ok=True)
    distribution = selection["distribution"]
    archive = _acquire(distribution, root, local_sources)
    installed = root / ("exomiser-" + selection["version"])
    zipfiles.extract(archive, installed)
    engine_root = installed / ("exomiser-cli-" + selection["version"])

    # Phase 2: Prepare pinned decoder libraries independently of ranking resources.
    tools = files.read_json(Path(__file__).with_name("tools.json"))
    dependencies = {}

    for name, resource in tools.items():
        dependencies[name] = _acquire(resource, root, local_sources)

    legacy_root = root / "legacy-13.3.0"
    zipfiles.extract(dependencies["tool_exomiser_cli_13.3.0"], legacy_root)
    legacy_lib = next(legacy_root.glob("*/lib"))

    # Phase 3: Bind reader paths and runtime identity to the selected engine.
    result = {
        "root": engine_root, "jar": engine_root / ("exomiser-cli-" + selection["version"] + ".jar"),
        "pinned": engine_root / "lib", "legacy": legacy_lib,
        "h2_legacy": dependencies["tool_h2_1.4.200"],
        "jannovar_0.23": dependencies["tool_jannovar_core_0.23"],
        "jannovar_0.24": dependencies["tool_jannovar_core_0.24"],
    }
    result["identity"] = java.runtime_identity(result)

    return result


def _acquire(resource, root, local_sources):
    url = resource["url"]
    expected = resource.get("sha256")
    held = downloads.borrowed(url, expected, local_sources, root / "receipts")

    if held is not None:
        return held

    destination = root / "downloads" / url.rsplit("/", 1)[1]

    return http.download_file(url, destination, expected_sha256=expected)
