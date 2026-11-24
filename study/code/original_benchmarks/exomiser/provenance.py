"""
Unit: original_benchmarks.exomiser.provenance
Layer: Adapter
Purpose: Preserve the exact reconstruction and shared helper sources with results.
Contract: Read source trees only; publish one compressed implementation archive.
"""

import zipfile
from pathlib import Path

from common import files


def freeze(directory):
    root = Path(__file__).resolve().parents[2]
    sources = []

    for relative in ("original_benchmarks/exomiser", "common", "patients", "exomiser"):
        for path in sorted((root / relative).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and (path.suffix in (".py", ".json", ".yaml", ".txt", ".html", ".java") or path.name == "Dockerfile"):
                sources.append(path)

    sources.extend(sorted((root / "original_benchmarks").glob("*.py")))

    compose = root / "original_benchmarks/compose.yaml"

    if compose.is_file():
        sources.append(compose)

    # The archive must contain every byte covered by the execution inventory.
    from common.fingerprints import inventory
    sources.extend(root / name for name in implementation(root))
    sources = sorted(set(sources))

    destination = directory / "implementation.zip"

    with files.atomic_file(destination) as temporary:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sources:
                archive.write(path, path.relative_to(root).as_posix())

    return {"path": destination.name, "sha256": files.digest(destination), "source_files": len(sources)}


def implementation(root=None):
    from common.fingerprints import inventory
    root = Path(root) if root is not None else Path(__file__).resolve().parents[2]
    packages = ['original_benchmarks/exomiser', 'patients', 'exomiser']
    packages += [p.relative_to(root).as_posix() for p in sorted((root / "original_benchmarks").glob("*.py"))]
    packages += ["original_benchmarks/compose.yaml"]
    return inventory(root, packages)
