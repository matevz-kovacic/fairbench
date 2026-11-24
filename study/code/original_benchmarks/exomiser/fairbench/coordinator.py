"""Sequence reproduction verification, temporal measurement, reporting and cleanup."""

from ..models import Resource
from . import baseline, execution, measurement, planning, reporting, snapshots


def run(settings, *, resume=False):
    # Phase 1: Lock both arms, then verify the completed original reproduction.
    with execution.open(settings) as study:
        original = baseline.initialize(settings)
        plan = planning.build(original, original["catalogue"], settings)

        # Phase 2: Freeze selection and source identities before observing historical ranks.
        saved = execution.prepare(settings, study, original, plan, resume=resume)

        if not plan["jobs"]:
            raise ValueError("No selected cases have a matched original replay and an unambiguous prepublication state; see plan.json")

        # Phase 3: Bind shared converters to the original executable, not the main study's selection.
        engine = snapshots.initialize(settings, original["catalogue"], study=study)

        # Phase 4: Process each required historical state and release its working data.
        records = measurement.run(settings, study, engine, plan, saved=saved)

        # Phase 5: Publish paired results and explicit inclusion decisions.
        reporting.run(study, plan, records, original)

        # Phase 6: Remove acquired historical data and tools after durable reporting.
        execution.finalize(settings, study)

        # Phase 7: Certify this temporal arm independently of the original reproduction.
        execution.complete(study)

        return Resource(study.directory, study.directory / "summary.json")
