# The released results

The results of the reported run are archived at https://doi.org/10.5281/zenodo.24503734, together
with a copy of this repository at its release tag. They are licensed
CC BY 4.0. `release/deposit-manifest.json` lists every file with its size and
SHA-256; `release/inventory.json` says which command produces each one.

## Layout

| Archive | Folder | Content |
| --- | --- | --- |
| `fairbench-results-main-experiment.zip` | `main/` | summary estimates, cohort flow and, per system: one row per patient and data state (`records.csv`), the baseline and latest state of each patient side by side (`pairs.csv`), exclusions with reasons, publication and novelty evidence per patient (`patient_metadata.json`), the identity of every data state that was built (`dataset-receipts.csv`), and the supporting analyses |
| | `paper/` | the tables and figures of the paper as generated, and the figure source data (`paper/source-data/`) |
| | `supplement/`, `review/`, `established/`, `reassessments/`, `conversions/` | the supplementary and review analyses, the reassessed benchmarks, and the record of what each conversion of an older release preserved |
| | `source-proof/` | publication-source accounting for the four systems, and the provenance class of every Phrank and Phen2Disease patient |
| | `rerun-freeze.json`, `claim-coverage.json` | the identities frozen before scoring, and the claim-to-command audit |
| `fairbench-results-removal-experiment.zip` | `output/`, `verification/`, `tables/`, `displays/` | the two sets of cells (as published, after removal), one record per publication with the counts of what was removed, the verified case table with exact credits, the result tables, and the generated displays |
| `fairbench-results-follow-up-analyses.zip` | `analysis-c/`, `analysis-e/`, `analysis-d/`, `displays/` | every table of the three analyses with its verification record, and the generated displays |
| `fairbench-results-run-records.zip` | | the plan and the scheduler as launched, the exit receipt of every job, the image identities recorded before scoring, the attempt records of the three jobs under download retry, the two logs the retry bounds rest on, and the manifest of the frozen source |
| `fairbench-working-records.zip` | `records/` | 60 working records that the supplementary information cites by paths of the authors' working tree, 3 of them as projections that the manifest describes. They were made by the authors' working process before or beside the reported run, not by a command of this release; where one covers the same thing as a result of the reported run, the result of the reported run is the one the paper reports. `release/INVENTORY.md` maps every path the text prints to its file. One folder of it holds values from another deposit, licensed CC BY 4.0; `LICENSE-DATA` gives the attribution. |

Every stage's `verification.json` names its program and its outputs by
SHA-256. The values in `release/inventory.json` are the ones those records
hold.

## Case tables

`records.csv` has one row per patient and data state: the patient, the
publication date used for scheduling, the data state and its date, the rank
of the causal gene, the number of candidates, the outcome, the numbers of
genes scoring higher and tied, the Top-1, Top-3 and Top-10 credits, and the
novelty class with the identifier of its evidence. The pipeline records a
cell that fails as a row with that outcome; it never scores it as zero and
never drops it.

The tables here are the run's tables without one column. The run's own files
carry, for every cell, a diagnostic payload with the system's native output
for the causal gene. That output quotes provider records, so the column is
left out; the manifest names the original file of each such table with its
SHA-256. `docs/EXCLUSIONS.md` lists everything else that is left out.

## Checking a file

```sh
sha256sum main-experiment/main/phrank/records.csv      # compare with release/deposit-manifest.json
```
