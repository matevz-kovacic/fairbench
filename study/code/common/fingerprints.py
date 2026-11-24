"""One source-byte inventory for new preparation and execution generations."""

from pathlib import Path

from . import files


SUFFIXES = frozenset({".py", ".java", ".json", ".yaml", ".yml", ".toml", ".txt"})


def scientific(path):
    path = Path(path)
    return ("__pycache__" not in path.parts and not path.name.startswith("test_")
            and (path.suffix in SUFFIXES or path.name == "Dockerfile"))


def inventory(root, packages):
    """Include shared code and configuration, even for preparation-only jobs.

    Adding this coverage intentionally starts a new generation. Never install
    its digest into an older receipt or use it to bypass a frozen resume check.
    Tests are excluded; changes to executable code and defaults are not.
    """
    root = Path(root).resolve()
    names = sorted(set(packages) | {"common", "configs"})
    result = {}
    for name in names:
        source = root / name
        if not source.exists():
            raise ValueError("Missing fingerprint source: " + str(source))
        paths = [source] if source.is_file() else sorted(source.rglob("*"))
        for path in paths:
            if path.is_file() and scientific(path):
                result[path.relative_to(root).as_posix()] = files.digest(path)
    return result
