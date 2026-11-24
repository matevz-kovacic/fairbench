# Release inventory

Each reported result, the command that produces it, and the file that holds it. `inventory.json` is the complete record:
it also lists every output of every stage with its SHA-256, and every generated value. Paths in the right-hand columns are
paths in the result deposit.

The claim groups below are bound to the frozen manuscript text: `study/code/release_tools/manuscript-claims.json` holds the
SHA-256 of the two TeX files, and the audit of the source maps every label and every display of both documents to a claim
group (34 empirical groups, 0 with a gap). The reported run audited the same file as bound to the text of
18 November 2026; `binding_to_the_manuscript` in `inventory.json` lists what was added and changed since.

## Main experiment (`study/`)

Whole sequence: `bash code/release_tools/review.sh all`. Every stage below is part of it.

| Stage | Command | Re-verified by | Outputs | Verification record |
| --- | --- | --- | --- | --- |
| main estimates | `bash code/release_tools/review.sh analyze-main` | `bash code/release_tools/review.sh verify-main` | 43 | `main-experiment/main/fresh-analysis-verification.json` |
| supplementary analyses | `bash code/release_tools/review.sh analyze-supplement` | `bash code/release_tools/review.sh verify-supplement` | 37 | `main-experiment/supplement/verification.json` |
| established-evidence groups | `bash code/release_tools/review.sh analyze-established` | `bash code/release_tools/review.sh verify-established` | 3 | `main-experiment/established/verification.json` |
| reassessed benchmarks | `bash code/release_tools/review.sh analyze-reassessments` | `bash code/release_tools/review.sh verify-reassessments` | 3 | `main-experiment/reassessments/verification.json` |
| conversion preservation | `bash code/release_tools/review.sh verify conversions` | `bash code/release_tools/review.sh verify conversions` | 2 | `main-experiment/conversions/verification.json` |
| review analyses | `bash code/release_tools/review.sh analyze-review` | `bash code/release_tools/review.sh verify-review` | 6 | `main-experiment/review/verification.json` |
| source profiles | `bash code/release_tools/review.sh proof-profiles` | `bash code/release_tools/review.sh verify-proofs` | 5 | `main-experiment/source-proof/profiles/verification.json` |
| source accounting | `bash code/release_tools/review.sh proof` | `bash code/release_tools/review.sh verify-proofs` | 4 | `main-experiment/source-proof/combined/verification.json` |
| tables and figures | `bash code/release_tools/review.sh render-paper` | `bash code/release_tools/review.sh verify-displays` | 33 | `main-experiment/paper/verification.json` |

### Tables, figures and source data of the paper

Command: `bash code/release_tools/review.sh render-paper`; re-verified by `bash code/release_tools/review.sh verify-displays`.

| Display | File | SHA-256 |
| --- | --- | --- |
| figures/figure-S2-all-snapshot-pairs.pdf | `main-experiment/paper/figures/figure-S2-all-snapshot-pairs.pdf` | `cf596852ffb7` |
| figures/figure-S2-all-snapshot-pairs.png | `main-experiment/paper/figures/figure-S2-all-snapshot-pairs.png` | `69717170062b` |
| figures/figure-S2-all-snapshot-pairs.svg | `main-experiment/paper/figures/figure-S2-all-snapshot-pairs.svg` | `7bf3c619db0c` |
| figures/figure-S3-supporting-trajectories.pdf | `main-experiment/paper/figures/figure-S3-supporting-trajectories.pdf` | `9680c32cb683` |
| figures/figure-S3-supporting-trajectories.png | `main-experiment/paper/figures/figure-S3-supporting-trajectories.png` | `57296912f126` |
| figures/figure-S3-supporting-trajectories.svg | `main-experiment/paper/figures/figure-S3-supporting-trajectories.svg` | `5cab9095b546` |
| figures/figure-reassessments-included.pdf | `main-experiment/paper/figures/figure-reassessments-included.pdf` | `cfa309a56557` |
| figures/figure-reassessments-included.png | `main-experiment/paper/figures/figure-reassessments-included.png` | `7a1da5fae728` |
| figures/figure-reassessments-included.svg | `main-experiment/paper/figures/figure-reassessments-included.svg` | `2ee9875849d6` |
| figures/figure-time-accuracy.pdf | `main-experiment/paper/figures/figure-time-accuracy.pdf` | `774ce6c0d9ff` |
| figures/figure-time-accuracy.png | `main-experiment/paper/figures/figure-time-accuracy.png` | `6d892929fb48` |
| figures/figure-time-accuracy.svg | `main-experiment/paper/figures/figure-time-accuracy.svg` | `edc5bf3a55c2` |
| provenance-endpoint-values.tex | `main-experiment/paper/provenance-endpoint-values.tex` | `f3f63c2009c9` |
| source-data/main-cohort-flow.csv | `main-experiment/paper/source-data/main-cohort-flow.csv` | `a99d9681e386` |
| source-data/main-fixed-cohort-trajectories.csv | `main-experiment/paper/source-data/main-fixed-cohort-trajectories.csv` | `b8237d09a93b` |
| source-data/main-summary.csv | `main-experiment/paper/source-data/main-summary.csv` | `9b7fcdbc83af` |
| source-data/main-trajectories.csv | `main-experiment/paper/source-data/main-trajectories.csv` | `e7305a89ab58` |
| source-data/reassessment-summary.csv | `main-experiment/paper/source-data/reassessment-summary.csv` | `0e92ae7fb9cb` |
| table-cohort.tex | `main-experiment/paper/table-cohort.tex` | `c9cb3f5319a5` |
| table-main-full.tex | `main-experiment/paper/table-main-full.tex` | `08f229765146` |
| table-main-intervals.tex | `main-experiment/paper/table-main-intervals.tex` | `c9bb65a2ec9a` |
| table-main-shared.tex | `main-experiment/paper/table-main-shared.tex` | `ed57889bac62` |
| table-provenance-endpoint.tex | `main-experiment/paper/table-provenance-endpoint.tex` | `afb2e8dca59d` |
| table-publication-support.tex | `main-experiment/paper/table-publication-support.tex` | `fcadfdcc7d0e` |
| table-reassessment-included-intervals.tex | `main-experiment/paper/table-reassessment-included-intervals.tex` | `6c068235fae8` |
| table-reassessment-included.tex | `main-experiment/paper/table-reassessment-included.tex` | `f7e1285206fd` |
| table-review-balanced.tex | `main-experiment/paper/table-review-balanced.tex` | `47748b3dc9e9` |
| table-review-candidate-presence.tex | `main-experiment/paper/table-review-candidate-presence.tex` | `3ba883a18712` |
| table-review-donor-sensitivity.tex | `main-experiment/paper/table-review-donor-sensitivity.tex` | `be268cfdf150` |
| table-review-endpoint.tex | `main-experiment/paper/table-review-endpoint.tex` | `b8dd81bfa52b` |
| table-review-established-basis.tex | `main-experiment/paper/table-review-established-basis.tex` | `ae87b4f28a53` |
| table-review-recency.tex | `main-experiment/paper/table-review-recency.tex` | `ab70cc069835` |
| table-review-representation.tex | `main-experiment/paper/table-review-representation.tex` | `fed7d55cb8a0` |

### Claim groups

| Group | Claim | Commands | Displays |
| --- | --- | --- | --- |
| C01 | Catalogue, corrected eligibility and system/shared cohorts | `prepare`, `exomiser`, `lirical`, `phrank`, `phen2disease`, `analyze-main`, `verify-main` | table-cohort.tex |
| C02 | Main Top-1/3/10 temporal contrasts and publication-cluster intervals | `exomiser`, `lirical`, `phrank`, `phen2disease`, `analyze-main`, `verify-main`, `paper-figures` | figure-main-results.pdf |
| C03 | Identical-patient comparison across four systems | `analyze-main`, `verify-main`, `paper-figures` | figure-main-results.pdf |
| C04 | Illustrative trajectories and publication/gene concentration | `analyze`, `verify`, `paper-figures` | figure-time-accuracy.pdf, figure-S3-supporting-trajectories.pdf |
| C05 | All observed snapshot comparisons | `analyze`, `verify`, `paper-figures` | figure-S2-all-snapshot-pairs.pdf |
| C06 | January fixed cohorts and endpoint dependence | `analyze`, `verify` | table-review-endpoint.tex |
| C07 | Candidate availability and ranking decomposition | `analyze-main`, `verify-main` | table-review-candidate-presence.tex |
| C08 | 30/90/180-day baseline sensitivity and elapsed-time summaries | `analyze-main`, `verify-main` | table-review-recency.tex |
| C09 | Missing/mapped phenotype sensitivity | `analyze-main`, `verify-main` | table-review-representation.tex |
| C10 | Equal gene/publication/disease weighting | `analyze-main`, `verify-main` | table-review-balanced.tex |
| C11 | Identity-screen candidates and exclusion sensitivity | `prepare`, `analyze`, `verify` |  |
| C12 | Genomic backgrounds and donor-cluster sensitivity | `prepare`, `analyze`, `verify` | table-review-donor-sensitivity.tex |
| C13 | First observed transitions and reversals | `analyze-main`, `verify-main` |  |
| C14 | Established-evidence sensitivity and EHMT1 concentration | `prepare`, `analyze`, `verify` | table-review-established-basis.tex |
| C15 | Four-system source linkage and paired score accounting | `proof`, `analyze`, `verify` | table-publication-support.tex |
| C16 | Phrank/Phen2Disease four-group endpoint credit accounting | `proof`, `analyze`, `verify` | provenance-endpoint-values.tex, table-provenance-endpoint.tex |
| C17 | Phrank/Phen2Disease provenance-to-consumed-profile identity | `proof`, `verify` |  |
| C18 | Exomiser native phenotype components and complete-output parity | `exomiser`, `proof`, `verify` |  |
| C19 | LIRICAL signed native components and complete-output parity | `lirical`, `proof`, `verify` |  |
| C20 | LIRICAL NAV3 scoring witness | `lirical`, `proof`, `verify` |  |
| C21 | Exomiser declared upstream source versions | `exomiser`, `proof`, `verify` |  |
| C22 | NF1 resource-member changes, rank transitions and exclusion sensitivity | `exomiser`, `analyze`, `verify` |  |
| C23 | Exomiser/PhEval reference reproduction and temporal reassessment | `reassessment-exomiser`, `analyze`, `verify` | table-reassessment-included.tex |
| C24 | LIRICAL reconstructed published-case reassessment | `reassessment-lirical`, `analyze`, `verify` |  |
| C25 | Phen2Disease reconstructed reassessments by collection | `reassessment-phen2disease`, `analyze`, `verify` |  |
| C26 | Excluded Phen2Gene reconstruction claim | `phen2gene-check`, `verify` |  |
| C27 | Reassessment Top-3/10 and figure | `analyze`, `verify`, `paper-figures` | figure-reassessments-included.pdf |
| C28 | Historical conversion preservation | `conversion`, `verify` |  |
| C29 | Signed LIRICAL inputs and known conflict exclusion | `prepare`, `lirical`, `analyze`, `verify` |  |
| C30 | Fixed inputs/configurations and varied resource scope | `prepare`, `exomiser`, `lirical`, `phrank`, `phen2disease`, `verify` |  |
| N01 | Fairbench definition and clinical interpretation limits | `paper-figures` | figure-protocol-schematic.pdf |
| N02 | Prior work and novelty attribution | literature |  |
| N03 | Availability, funding, competing interests and reproducibility promises | `package` |  |
| R01 | Phrank source removal at the final release: accuracy with and without associations that only the patient's own publication supports | `removal-experiment`, `removal-displays` | table-removal.tex, removal-values.tex, removal-values.tex, table-removal-directions.tex |
| L01 | Baseline status of the causal gene against the provenance class of its final association | `follow-up-analyses`, `follow-up-displays` | table-baseline-status.tex, table-baseline-accuracy.tex, layer2-values.tex, layer2-values.tex |
| L02 | Paired differences between systems on identical patients; patients with and without exclusive own-publication support; the resource step into February 2026 | `follow-up-analyses`, `follow-up-displays` | table-between-systems.tex, table-february-step.tex, table-publication-support-complement.tex |
| L03 | Agreement of the Exomiser arm with an independent group's public Exomiser outputs | `follow-up-analyses`, `follow-up-displays` |  |

Command names are those of `study/code/release_tools/manuscript-claims.json`:

- `package`: `bash code/release_tools/review.sh check`
- `prepare`: `bash code/release_tools/review.sh download`
- `exomiser`: `bash code/release_tools/review.sh run exomiser`
- `lirical`: `bash code/release_tools/review.sh run lirical`
- `phrank`: `bash code/release_tools/review.sh run phrank`
- `phen2disease`: `bash code/release_tools/review.sh run phen2disease`
- `reassessment-exomiser`: `bash code/release_tools/review.sh run reassessment-exomiser`
- `reassessment-lirical`: `bash code/release_tools/review.sh run reassessment-lirical`
- `reassessment-phen2disease`: `bash code/release_tools/review.sh run reassessment-phen2disease`
- `phen2gene-check`: `bash code/release_tools/review.sh run reassessment-phen2gene`
- `analyze-main`: `bash code/release_tools/review.sh analyze-main`
- `verify-main`: `bash code/release_tools/review.sh verify-main`
- `analyze`: `bash code/release_tools/review.sh analyze`
- `verify`: `bash code/release_tools/review.sh verify`
- `proof`: `bash code/release_tools/review.sh proof`
- `conversion`: `bash code/release_tools/review.sh verify conversions`
- `removal-experiment`: `bash ../layers/phrank-removal-20261119-r1/removal/run-removal.sh check | acquire | run | verify | tables`
- `removal-displays`: `python3 -I ../layers/layer2-analyses-20261123-r1/layer2/removal_displays.py EXECUTION OUTPUT`
- `follow-up-analyses`: `bash ../layers/layer2-analyses-20261123-r1/layer2/run-layer2.sh analysis_c.py | analysis_e.py | analysis_d.py, each again with --verify`
- `follow-up-displays`: `python3 -I ../layers/layer2-analyses-20261123-r1/layer2/layer2_displays.py OUTPUT DISPLAYS`
- `paper-figures`: `python -B ../paper/draw_figures.py paper/results-work TABLES OUTPUT, in the analysis image (REPRODUCE.md, section 6)`

## Removal experiment (`layers/phrank-removal-20261119-r1/`)

| Stage | Command | Outputs |
| --- | --- | --- |
| execution | `bash layers/phrank-removal-20261119-r1/removal/run-removal.sh run` | `removal-experiment/output/execution.json`, `removal-experiment/output/removal-freeze.json`, `removal-experiment/output/status.json`, `removal-experiment/output/untreated/records.csv`, `removal-experiment/output/removed/records.csv`, `removal-experiment/output/untreated/manifest.json`, `removal-experiment/output/removed/manifest.json`; 1690 intervention records in `removal-experiment/output/interventions/` |
| verification | `bash layers/phrank-removal-20261119-r1/removal/run-removal.sh verify` | `removal-experiment/verification/removal-verification.json`, `removal-experiment/verification/cases.csv` |
| tables | `bash layers/phrank-removal-20261119-r1/removal/run-removal.sh tables` | `removal-experiment/tables/paired-directions-top1.csv`, `removal-experiment/tables/paired-directions-top10.csv`, `removal-experiment/tables/paired-directions-top3.csv`, `removal-experiment/tables/removal-summary.csv`, `removal-experiment/tables/removal-tables.json` |

| Display | File | SHA-256 |
| --- | --- | --- |
| table-removal.tex | `removal-experiment/displays/table-removal.tex` | `b20af153b3cd` |
| table-removal-directions.tex | `removal-experiment/displays/table-removal-directions.tex` | `af59d3e41e25` |
| removal-values.tex | `removal-experiment/displays/removal-values.tex` | `b7b0f0b616f8` |

`removal-values.tex` defines 132 values; `inventory.json` lists each with its value.

## Follow-up analyses (`layers/layer2-analyses-20261123-r1/`)

| Analysis | Command | Re-verified by | Outputs | Verification record |
| --- | --- | --- | --- | --- |
| analysis-c: baseline status against provenance class | `bash layers/layer2-analyses-20261123-r1/layer2/run-layer2.sh analysis_c.py` | `bash layers/layer2-analyses-20261123-r1/layer2/run-layer2.sh analysis_c.py --verify` | 11 | `follow-up-analyses/analysis-c/verification.json` |
| analysis-e: paired differences between systems; complement groups; the February step; controls | `bash layers/layer2-analyses-20261123-r1/layer2/run-layer2.sh analysis_e.py` | `bash layers/layer2-analyses-20261123-r1/layer2/run-layer2.sh analysis_e.py --verify` | 4 | `follow-up-analyses/analysis-e/verification.json` |
| analysis-d: agreement with an independent group's public Exomiser outputs | `bash layers/layer2-analyses-20261123-r1/layer2/run-layer2.sh analysis_d.py` | `bash layers/layer2-analyses-20261123-r1/layer2/run-layer2.sh analysis_d.py --verify` | 2 | `follow-up-analyses/analysis-d/verification.json` |

| Display | File | SHA-256 |
| --- | --- | --- |
| table-baseline-status.tex | `follow-up-analyses/displays/table-baseline-status.tex` | `fd64e04522f4` |
| table-baseline-accuracy.tex | `follow-up-analyses/displays/table-baseline-accuracy.tex` | `6f7366d30997` |
| table-between-systems.tex | `follow-up-analyses/displays/table-between-systems.tex` | `a4d178cf139a` |
| table-publication-support-complement.tex | `follow-up-analyses/displays/table-publication-support-complement.tex` | `245645b4d18d` |
| table-february-step.tex | `follow-up-analyses/displays/table-february-step.tex` | `9b36b2b19435` |
| table-controls.tex | `follow-up-analyses/displays/table-controls.tex` | `95b0030cd45e` |
| table-concordance.tex | `follow-up-analyses/displays/table-concordance.tex` | `5271e79aa730` |
| layer2-values.tex | `follow-up-analyses/displays/layer2-values.tex` | `bd7eb9c24403` |

`layer2-values.tex` defines 608 values; `inventory.json` lists each with its value.

## Working records cited by the supplementary information (`records/`)

Working records that the supplementary information cites by name. They were made by the authors' working process before or beside the reported run, not by a command of this release, and they are shipped as they stood when the manuscript was frozen. Where a record covers the same thing as a result of the reported run, the result of the reported run is the one the paper reports.

The supplementary information prints file paths of the authors' working tree. Each printed path, and where the file is:

| Printed in the text | In the deposit | Note |
| --- | --- | --- |
| `source-data/main-trajectories.csv` | `main-experiment/paper/source-data/main-trajectories.csv` | a result of the reported run; the working copy has the same bytes |
| `source-data/main-fixed-cohort-trajectories.csv` | `main-experiment/paper/source-data/main-fixed-cohort-trajectories.csv` | a result of the reported run; the working copy has the same bytes |
| `source-data/reassessment-summary.csv` | `main-experiment/paper/source-data/reassessment-summary.csv` | a result of the reported run; the working copy has the same bytes |
| `paper/reviewer-followup/resource-scope.csv` | `records/resource-scope.csv` |  |
| `reassessment-exomiser-eligibility.csv` | `records/reassessment-exomiser-eligibility.csv` |  |
| `reassessment-lirical-case-decisions.csv` | `records/reassessment-lirical-case-decisions.csv` |  |
| `reassessment-phen2disease-case-decisions.csv` | `records/reassessment-phen2disease-case-decisions.csv` |  |
| `reassessment-phen2gene-case-decisions.csv` | `records/reassessment-phen2gene-case-decisions.csv` |  |
| `paper/reviewer-followup/exomiser-reassessment-evidence/` | `records/exomiser-reassessment-evidence/` (37 files) |  |
| `source-data/main-exclusions.csv` | `records/main-exclusions.csv` |  |
| `source-data/corrected-exclusions.csv` | `records/corrected-exclusions.csv` |  |
| `date-adjudications.csv` | `records/date-adjudications.csv` |  |
| `paper/reviewer-followup/date-audit-counts-20261123.json` | `records/date-audit-counts-20261123.json` | projected: three absolute paths of the authors' workstation in read_only_sources were shortened to paths relative to the working tree; every count is unchanged |
| `main-experiment/` | | a folder that is only named: the folder of the deposit that holds the verified outputs of the reported run |
| `records/` | | a folder that is only named: the folder of the deposit that holds the working records |
| `conversion-interpretation/` | `records/conversion-interpretation/` (3 files) | declared-differences.csv projected: the three columns that quote one example record of a provider's database per row were dropped; the fields, kinds, record counts and interpretations are unchanged |
| `source-data/corrected-integration-verification.json` | `records/corrected-integration-verification.json` |  |
| `source-data/analysis-provenance.json` | `records/analysis-provenance.json` |  |
| `supporting/observed-transitions.csv` | `main-experiment/main/exomiser/supporting/observed-transitions.csv`, `main-experiment/main/lirical/supporting/observed-transitions.csv`, `main-experiment/main/phrank/supporting/observed-transitions.csv`, `main-experiment/main/phen2disease/supporting/observed-transitions.csv` | results of the reported run |
| `main-experiment/main/` | | a folder that is only named: the folder of the deposit that holds the main estimates and, per system, the case tables |
| `corrected-analysis/provenance-verification.json` | `records/provenance-verification.json` |  |
| `paper/results-work/integrate_corrected.py` | `records/integrate_corrected.py` |  |
| `source-data/provenance-endpoint-case-audit.csv` | `records/provenance-endpoint-case-audit.csv` |  |
| `source-data/provenance-endpoint-summary.csv` | `records/provenance-endpoint-summary.csv` |  |
| `source-data/provenance-endpoint-bootstrap-metadata.json` | `records/provenance-endpoint-bootstrap-metadata.json` |  |
| `exomiser-components/native-verification.json` | `records/native-verification.json` | projected: the directory of the machine that ran the replay, in the recorded container mounts, was replaced by RUN-DIRECTORY; every other value is unchanged |
| `exomiser-components/full-trace-parity.json` | `records/full-trace-parity.json` |  |
| `lirical/component-verification.json` | `records/component-verification.json` |  |
| `paper/results-work/source-data/` | | a folder that is only named: the same folder, by its full working-tree path |
| `source-data/` | | a folder that is only named: the folder of the working tree that holds the cited tables |
| `paper/results-work/` | | a folder that is only named: the working directory of the supplement |
| `data/reviewer-followup/submission-closure-20261115/` | | a folder that is only named: the working archive that holds several cited records; only the cited files are shipped |
| `cohort-source-analysis/` | | a folder that is only named: a subfolder of that archive; only the cited files are shipped |
| `paper/reviewer-followup/manuscript-supplement-alignment.json` | `records/manuscript-supplement-alignment.json` |  |

`inventory.json` lists every shipped file with its working-tree path, size and SHA-256.
