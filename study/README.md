# Fairbench: reconstruction from source

This repository contains code and Docker build recipes. It contains no prepared
patients, saved measurements or image archives. The code acquires its scientific
inputs from their original public providers and creates every analysis result.
The one exception is the authors' manually reviewed gene-discovery audit. No
provider distributes it and no code can regenerate it, so its two small files ship
unchanged with the code and are named in `code/release_tools/authored-inputs.json`.
Runtime data/ and results/ stay out of Git.

## Run the study

Use Linux x86-64, Docker Engine, Compose 2.22 or newer, and Bash. No host Python,
Java or scientific packages are required. From the repository root:

```sh
bash code/release_tools/review.sh all
```

The command builds the images, checks the source inventory, downloads the original
date evidence and common inputs, runs four systems and four published-benchmark
reconstructions, traces source evidence, and generates and verifies the results.
It stops on an error. Ordinary native resumes require unchanged fingerprints;
never rewrite fingerprints or mix results from different source versions.

**Qualification status:** the build, command routing and software tests are checked
locally. The complete scientific run from an empty rented server has not yet been
performed. Successful software tests do not certify the manuscript's numbers.
The new run must regenerate those numbers, including changes caused by updated
classification metadata. See code/release_tools/release-status.json.

## Individual commands

```sh
bash code/release_tools/review.sh build
bash code/release_tools/review.sh check
bash code/release_tools/review.sh plan
bash code/release_tools/review.sh freeze
bash code/release_tools/review.sh dates
bash code/release_tools/review.sh download
bash code/release_tools/review.sh run exomiser
bash code/release_tools/review.sh run lirical
bash code/release_tools/review.sh run phrank
bash code/release_tools/review.sh run phen2disease
bash code/release_tools/review.sh run reassessment-exomiser
bash code/release_tools/review.sh run reassessment-lirical
bash code/release_tools/review.sh run reassessment-phen2disease
bash code/release_tools/review.sh run reassessment-phen2gene
bash code/release_tools/review.sh proof
bash code/release_tools/review.sh analyze
bash code/release_tools/review.sh verify
```

`download` acquires original common inputs and constructs patient VCFs. Each native
system acquires its own dated resources. Four file downloads share a global pool,
with two per source host and four byte-range workers per large pinned file.
Interrupted downloads resume with identity checks and a disk reserve. See
code/release_tools/PARALLEL-DOWNLOADS.txt. Provider rate limits can still delay requests.

`proof` runs publication-source classification, all-release native profile/component
traces for Exomiser and LIRICAL, selected complete diagnostic replays, and four-system
score accounting. It never removes annotations. Its smaller commands are
`proof-profiles`, `components exomiser`, `components lirical`, `trace exomiser`,
`trace lirical`, and `verify-proofs`. Main and trace results have separate directories.

`analyze` reads the new native records and generates main/shared-cohort estimates,
recency and representation sensitivities, weighting, donor sensitivity, signed-input
checks, NF1 archive-transition accounting, established-evidence groups, reassessments,
and the tables and figures. Failed cells cannot be scored as zero or silently omitted.
`verify` recalculates derived results and displays and checks the resource-preservation
records and source proofs. The Phen2Gene run is a reference-reconstruction check,
not an additional temporal accuracy comparison.

`claims` maps all 30 empirical claim groups and all labelled manuscript/supplement
displays to their commands. It checks the actual TeX hashes. This is a command-coverage
check; scientific verification comes from running the commands. Protocol definitions,
literature statements and author declarations are identified separately.

## Gene-discovery evidence

Patient novelty classes rest on three kinds of dated evidence. The first is the
authors' gene-discovery audit: a manually reviewed first-report date for 523 disease
genes, plus one reviewed report that has no PubMed record. The authors produced it
by hand in three review rounds, so it can be neither downloaded nor regenerated. It
ships with the code as a named exception (`code/release_tools/authored-inputs.json`)
and is pinned by SHA-256 in `code/common/data/profile.yaml`.

The second is the original provider's currently available GenCC export, which
supplies dated gene-disease assertions and which the author authorized for this
rerun. The code pins its SHA-256 and records a metadata acquisition date of
16 November 2026. The third is the cohort's own chronology: where neither source
dates a gene or association, the order of the public source cases decides whether
it had been seen before.

Thirty-four patients carry a source-adjudicated publication date
(`code/patients/temporal-decisions.json`). An earlier preprint of the same work
fixes the date of the ten patients it identifies individually and bounds the date of
the twenty-four it does not. These decisions change only the publication record that
scheduling uses. They do not change a patient's novelty class, which stays as the
evidence above determines it.

This metadata date does not change the study date, patient-specific temporal
selection, or the dated diagnostic databases. A changed export cannot silently
replace the pinned file during a run. Any changed classifications and dependent
estimates must be reported as new results, not described as exact reproduction of
the old classifications.

## Files and machine

- code/: native implementations, synthetic tests, acquisition profiles and Dockerfiles.
- paper/: current manuscript and supplement TeX, used for claim mapping.
- data/: original downloads and reconstructible scratch, created by commands.
- results/: native SQLite/JSON records, traces, checks, tables and figures.

Generated displays go to results/release-checks/paper/. They do not overwrite the
manuscript. After the full run, reconcile inline prose values and captions with
these outputs before compiling or submitting the paper.

Server: Threadripper PRO 7965WX, 24 physical cores / 48 threads, 512 GB RAM,
2 x 1 TB plus 2 x 4 TB NVMe. The rented host runs Ubuntu 26.04; Docker images
retain their pinned Linux userspaces. The larger disks are mirrored for working
storage. Compose defaults to 24 CPU equivalents and 384 GiB per native service;
Exomiser uses six native batches and LIRICAL six patient workers, with 8 GiB JVM
heaps. These are per-service limits, not permission to overcommit the whole host.
The portable all command runs primary systems sequentially; independent deployment
jobs may overlap under an explicit aggregate host budget. Interface checks can set
FAIRBENCH_CPUS=4 and FAIRBENCH_MEMORY=12g without launching science.

The review-informed plan is code/release_tools/rerun-plan.json. The freeze command
records its hash, the complete source-manifest hash and UTC time before native
scoring; individual run commands enforce the same boundary. Earlier results were
seen, so this rerun is not an independent confirmatory sample.

During the primary Exomiser/LIRICAL runs, read-only queries record every normalized
causal allele in the consumed allele and ClinVar stores. Native causal-gene records
are retained after scoring, without passing truth to native commands. These records
support filtering/classification inspection, not attribution to a particular patient.
The analyze-review and verify-review commands produce fixed-endpoint source groups,
fixed-patient trajectories, a baseline-annotated sensitivity subgroup and separate
profile/component/full-output witness counts. They are included in all/analyze/verify.

Fairbench runs first, CAUSA afterwards in a separate clean workspace. Instructions
for that agent are in code/CAUSA-AGENT-HANDOFF.txt. The server was provisioned by the author. Public licensing, citation and repository/archive identifiers remain
to be finalized before publication. No result here directly estimates clinical yield.
