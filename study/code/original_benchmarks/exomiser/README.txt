Original Exomiser benchmark and Fairbench reassessment: PhEval 2025

Coordinator:
    original_benchmarks/exomiser/coordinator.py

Build and run all original case files from the repository root:
    docker compose -f original_benchmarks/compose.yaml run --rm --build exomiser

Use a completed original reproduction without repeating its expensive native run:
    docker compose -f original_benchmarks/compose.yaml run --rm exomiser --fairbench-only

Test two original cases against historical data using the completed reproduction:
    docker compose -f original_benchmarks/compose.yaml run --rm exomiser --fairbench-only --dry-run

Run two fixed original cases through both arms from scratch:
    docker compose -f original_benchmarks/compose.yaml run --rm --build exomiser --dry-run

The normal run replays all 4,677 original phenotype-only case files. The dry run
replays two fixed cases while still recalculating the published counts across
all original outputs. --patient ORIGINAL_FILE_STEM selects explicit cases.
--deep-inspection additionally checks deposited score/rank tie groups and the
complete semantics of historical normalization. It is for software validation,
not required on every study run. --reproduction-only stops after original replay.

Inputs are acquired automatically under:
    data/original_benchmarks/exomiser/pheval_2025
Results are published under:
    results/original_benchmarks/exomiser/pheval_2025
--results supplies an independent result directory, including for a dry run.

Original software: Exomiser 14.0.2, phenotype and hg19 database release 2406.
Original corpus and rankings: https://zenodo.org/records/14679713
Paper: https://doi.org/10.1186/s12859-025-06105-4

Whole archive SHA256 values are pinned. The corpus and rankings additionally
match the publisher's MD5 values. Large archives use bounded resumable ranges;
completed files reuse common verification stamps without unconditional rehashing.
Acquisition and extraction are idempotent. Corrupt assembled bytes are rejected
before final publication and removed. Downloaded parts survive network failures
for retry. Unfinished native work and extraction scratch are always removed.

Native JSON passes through POSIX pipes into a streaming reader. Only gene
identifiers, symbols and unrounded combined scores are written to scratch;
the original JSON byte count and SHA256 are recorded before discarding its
verbose annotations. This avoids hundreds of gigabytes of temporary writes
that can expand Docker Desktop's virtual disk even after files are deleted.
The executable, preset, patient inputs, rounding and ranking rules are unchanged.
Compact outputs and pipes are removed after comparison or on failure.

At successful completion, all acquired data owned by this original benchmark
are deleted. Results include report.html, publication/*.csv, methods/results
prose, row-level native comparisons, logs, implementation.zip and evidence.zip.
No main-experiment data, selected executable, patients or results are used or
removed. The existing main Exomiser acquisition and conversion code is reused,
bound explicitly to the original Exomiser 14.0.2 executable and hg19 resources.

Historical results are separate: pheval_2025/fairbench/report.html (or
fairbench-dry-run/report.html). The root reproduction evidence remains intact.
Only cases with an exact all-gene original replay, a resolved cited-paper date,
no known prior-report/reanalysis flag and an unambiguous prepublication state
enter the paired comparison. Both phenotype and hg19 components are selected
strictly before the entire publication-date interval. Missing historical causal
genes count as failures. Both arms use original four-decimal scores and worst
tied ranks; the main experiment's fractional tie rule is not used here.

Publication tables contain paired Top-1/3/5/10 accuracy, individual ranks and
inclusion/exclusion decisions. They describe the retested subset, not a corrected
full-cohort percentage. Cited-paper dates are checked, but exhaustive independent
first-appearance verification for each individual is not claimed. Historical
availability bounds and downloaded content hashes are recorded; a release name
alone does not certify its original bytes or every constituent item's date.
