"""Explicit volume and host-export paths; retain the original scientific paths."""

from dataclasses import dataclass
import os
from pathlib import Path


SYSTEMS = ("exomiser", "lirical", "phrank", "phen2disease")
ORIGINAL_SYSTEMS = ("exomiser", "phen2gene", "lirical", "phen2disease")


@dataclass(frozen=True)
class Layout:
    data: Path = Path("/app/data")
    results: Path = Path("/app/results")
    legacy: Path = Path("/host/data")
    exports: Path = Path("/host/results")
    control: Path = Path("/storage")
    project: Path = Path("/host/project")
    systems: tuple = SYSTEMS
    original: bool = False

    @classmethod
    def configured(cls):
        scope = os.environ.get("FAIRBENCH_STORAGE_SCOPE", "main")

        if scope == "main":
            return cls()

        if scope == "original":
            return cls(data=Path("/app/data/original_benchmarks"), results=Path("/app/results/original_benchmarks"),
                       systems=ORIGINAL_SYSTEMS, original=True)

        raise ValueError("Unknown Docker storage scope: " + scope)

    def volumes(self, system):
        if system == "patients" and not self.original:
            return [("data-patients", self.legacy / "patients", self.data / "patients", "data")]

        if system not in self.systems:
            raise ValueError("Unknown study: " + system)

        return [("data-" + system, self.legacy / system, self.data / system, "data"),
                ("results-" + system, self.exports / system, self.results / system, "results")]


def validate_arguments(system, arguments, layout):
    for index, argument in enumerate(arguments):
        name, separator, value = argument.partition("=")

        if name not in ("--data-root", "--results"):
            continue

        if not separator:
            if index + 1 == len(arguments):
                raise ValueError("Missing path for " + name)

            value = arguments[index + 1]

        path = Path(value).resolve()
        root = layout.data if name == "--data-root" else layout.results / system
        valid = path == root if name == "--data-root" else path != root and path.is_relative_to(root)

        if not valid:
            raise ValueError(name + " must stay in its managed Docker volume: " + str(root))
