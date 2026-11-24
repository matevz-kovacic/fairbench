"""Retain small acquisition and dating documents before their owner finalizes."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from . import files


def preserve(manifest, destination):
    manifest = Path(manifest)
    root = manifest.parent
    paths = {manifest, *root.glob("*.json"), *root.glob("*.tsv")}
    evidence = root / "evidence"

    if evidence.exists():
        paths.update(path for path in evidence.rglob("*") if path.is_file())

    with files.atomic_file(destination) as temporary:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
            for path in sorted(paths):
                if path.resolve() != path.absolute() or not path.is_relative_to(root):
                    raise ValueError("Evidence source leaves its owned directory")

                archive.write(path, path.relative_to(root).as_posix())

    return files.identity(destination)
