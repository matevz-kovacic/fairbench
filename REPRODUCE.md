# Reproducing the study

Three things were executed for the paper, in this order:

1. the **main experiment** (`study/`): four systems scored at dated knowledge
   snapshots, published benchmarks reassessed, analyses, tables and figures;
2. the **removal experiment** (`layers/phrank-removal-20261119-r1/`), which
   runs against the finished main experiment;
3. the **follow-up analyses** (`layers/layer2-analyses-20261123-r1/`), which
   read the saved outputs of the first two and execute no system.

Every command below starts from a clone of this repository on an empty
machine. Nothing is taken from the authors except the code: each input is
downloaded from its original provider and checked against the size and
SHA-256 pinned in the source (`docs/ACQUISITION.md`).

```sh
git clone https://github.com/matevz-kovacic/fairbench.git
cd fairbench
```

## 0. Machine

| | Needed | The reported run |
| --- | --- | --- |
| System | Linux x86-64, Docker Engine, Docker Compose 2.22 or newer, Bash | Ubuntu 26.04 |
| Processor, memory | set by `FAIRBENCH_CPUS` and `FAIRBENCH_MEMORY`; defaults 24 and 384 GiB per scoring service | 24 cores (48 threads), 512 GB |
| Disk | room for the inputs and the results | 307 GiB of inputs and 12.5 GiB of results at the end; more while archives are unpacked |
| Time | | 3 days 15 hours 41 minutes with the schedule of section 2 |
| Network | access to the providers named in `study/code/configs/manifest.yaml` | |

The removal experiment and the launch of section 2 also need Python 3 on the
host and, for section 2, systemd. The follow-up analyses need Python 3 on the
host for two download steps.

## 1. Main experiment, one command

```sh
cd study
bash code/release_tools/review.sh all
```

The command builds the images, checks every source file against
`code-manifest.json`, records a freeze of source and plan before any scoring,
acquires the inputs, runs Exomiser, LIRICAL, Phrank and Phen2Disease one
after another, runs the four reassessments, traces source evidence, and
generates and verifies the results. It stops at the first error.

The steps can be run one at a time:

```sh
bash code/release_tools/review.sh build      # images, from digest-pinned base images
bash code/release_tools/review.sh check      # source files against the manifest
bash code/release_tools/review.sh plan       # inputs, producers, experiments, gates
bash code/release_tools/review.sh freeze     # source and plan identities, before scoring
bash code/release_tools/review.sh dates      # publisher documents behind adjudicated dates
bash code/release_tools/review.sh download   # common inputs; patient records and genomes
bash code/release_tools/review.sh run exomiser
bash code/release_tools/review.sh run lirical
bash code/release_tools/review.sh run phrank
bash code/release_tools/review.sh run phen2disease
bash code/release_tools/review.sh run reassessment-exomiser
bash code/release_tools/review.sh run reassessment-lirical
bash code/release_tools/review.sh run reassessment-phen2disease
bash code/release_tools/review.sh run reassessment-phen2gene
bash code/release_tools/review.sh proof      # source classification, component replays, traces
bash code/release_tools/review.sh analyze    # estimates, sensitivities, tables, figures
bash code/release_tools/review.sh verify     # recalculates every derived result and display
```

Inputs are written to `study/data/`, results to `study/results/`. The tables
and figures of the paper are in `study/results/release-checks/paper/`, the
figure source data in `study/results/release-checks/paper/source-data/`.

A scoring step that was interrupted resumes from its saved cells. It refuses
to resume if a source file, an input or a setting has changed. A cell that
fails is recorded as failed; it is never scored as zero and never dropped.

To check that the commands are wired without starting the science, set
`FAIRBENCH_CPUS=4 FAIRBENCH_MEMORY=12g` and run `build`, `check` and `plan`.

## 2. Main experiment, as it was run

The reported run did not use `all`. It ran the same commands as 24 jobs under
a small scheduler, several at a time within a budget of 44 processors and
432 GiB, so that the reassessments and the lighter systems ran beside
Exomiser. The removal experiment checks the records this route leaves, so
use it if you intend to run section 3.

The files are in `operations/`:

| File | Content |
| --- | --- |
| `bootstrap-run.sh` | unpacks a source archive into a new run directory, builds the images, runs `check` and the release tests, records the freeze and the image identities, and starts the scheduler |
| `run_queue_v3.py` | the scheduler: each job is one command of the plan, started once as its own systemd unit with a durable exit receipt; a failed job stays failed and blocks its dependants |
| `plan-as-launched.json` | the 24 jobs, their order and resources, and one policy: a job that fetches from the Exomiser data mirror is repeated, at most eight times and with recorded waits, if its own status record shows a failed transfer. A checksum mismatch is never retried. |

```sh
git archive --format=zip --output /tmp/fairbench-study.zip HEAD:study
export RUN_ZIP=/tmp/fairbench-study.zip
export RUN_ZIP_SHA256="$(sha256sum "$RUN_ZIP" | cut -d' ' -f1)"
export RUN_ROOT=/your/run/release           # must not exist yet
export RUN_OPS=/your/run/operations
export RUN_PREFIX=fairbench-run             # the removal experiment expects this name
export RUN_PLAN="$PWD/operations/plan-as-launched.json"
export RUN_SCHEDULER="$PWD/operations/run_queue_v3.py"
export RUN_ACCEPTANCE=/your/run/acceptance.json           # a record of your own checks before launch (docs/IMAGES.md); copied into the run records
sudo -E bash operations/bootstrap-run.sh
```

Progress is in `$RUN_OPS/queue-status.json`; each job writes `<job>.log` and
`<job>.exit` there. In the reported run all 24 jobs ended with exit code 0
and the retry was never used.

## 3. Removal experiment

It scores Phrank twice for every accepted patient at the final release: as
published, and after removing the phenotype associations that only the
patient's own publication supports. It builds nothing: each step runs in an
image the main experiment built, with the layer mounted read-only, and it
never writes into the main experiment's directory.

```sh
export CLEAN_RUN="$RUN_ROOT"                 # the finished main experiment
export CLEAN_OPS="$RUN_OPS"
export REMOVAL=/your/run/removal             # a new directory outside CLEAN_RUN
L=layers/phrank-removal-20261119-r1/removal
bash $L/run-removal.sh check      # layer, finished run and images are the expected ones
bash $L/run-removal.sh acquire    # Phrank 1.6 and hp.obo, to their recorded SHA-256
bash $L/run-removal.sh run        # writes its freeze before any scoring
bash $L/run-removal.sh verify     # independent check of every record; writes cases.csv
bash $L/run-removal.sh tables     # accuracies, paired differences, directions
```

`check` stops unless the main experiment is complete, was frozen for the
source the layer names, and the images are the ones that run recorded.
`docs/SOURCE.md` explains which source that is. The rule of the removal, its
population, outcomes and gates are fixed in `$L/removal-plan.json`; the
layer's own `README.txt` says what the execution refuses.

The reported execution took 35 minutes. Its case table was byte-identical in
two full-size rehearsals and in the execution itself.

## 4. Follow-up analyses

They read the outputs of sections 1 to 3 and public original files.

```sh
L2=layers/layer2-analyses-20261123-r1/layer2
M=/your/run/layer2-materials ; O=/your/run/layer2-output
mkdir -p "$M/exomiser-tables" "$M/removal-execution/output" "$M/removal-execution/verification" "$O"

# a. three tables from each Exomiser phenotype database the run consumed (no network)
sudo chown 1000:1000 "$M/exomiser-tables"
docker run --rm --init --network none --read-only --tmpfs /tmp --user 1000:1000 \
  -v "$CLEAN_RUN/results/native/main:/runs:ro" \
  -v "$CLEAN_RUN/results/source-components:/components:ro" \
  -v "$CLEAN_RUN/data/source-components/exomiser:/originals:ro" \
  -v "$CLEAN_RUN/code/analysis/cohort_source/ReadOnlySql.java:/tree/ReadOnlySql.java:ro" \
  -v "$PWD/$L2:/layer2:ro" -v "$M/exomiser-tables:/output" \
  --entrypoint python3 fairbench-release-components-exomiser:code-only-20261116-r13 \
  -B /layer2/exomiser_tables.py

# b. the original annotation files of every data state, to the SHA-256 the run recorded
python3 -I $L2/baseline_originals.py "$CLEAN_RUN/results" "$M"

# c. the two files of the public Exomiser deposit, to the pins in the source
python3 -I $L2/deposit_files.py "$CLEAN_RUN/code/configs/manifest.yaml" "$M"

# d. two records of the removal experiment
cp "$REMOVAL/output/execution.json" "$M/removal-execution/output/"
cp "$REMOVAL/verification/removal-verification.json" "$M/removal-execution/verification/"

# e. the analyses, each followed by its own regeneration check
export LAYER2_RUN="$CLEAN_RUN" LAYER2_MATERIALS="$M" LAYER2_OUTPUT="$O" LAYER2_CODE="$PWD/$L2"
bash $L2/run-layer2.sh tests
bash $L2/run-layer2.sh analysis_c.py ; bash $L2/run-layer2.sh analysis_c.py --verify
bash $L2/run-layer2.sh analysis_e.py ; bash $L2/run-layer2.sh analysis_e.py --verify
bash $L2/run-layer2.sh analysis_d.py ; bash $L2/run-layer2.sh analysis_d.py --verify

# f. tables and macros of the paper
python3 -I $L2/layer2_displays.py "$O" /your/run/layer2-displays
python3 -I $L2/removal_displays.py "$REMOVAL" /your/run/removal-displays
```

Each analysis writes a `verification.json` that names its program and every
input by SHA-256. Called with `--verify` it recomputes all of its tables in a
scratch directory and requires them to be identical.

## 5. Comparing with the reported results

The deposit (https://doi.org/10.5281/zenodo.24503734) holds the case-level results, the figure
source data and the verification records of the reported run.
`release/inventory.json` names, for each reported table, figure and value,
the command that produces it and the file that holds it;
`release/deposit-manifest.json` gives the SHA-256 of every released file.

What to expect from a second run:

- Estimates and intervals use fixed seeds. Given the same cells, the tables
  are the same.
- A provider file that has changed since the run fails its checksum and
  stops the job. Nothing is substituted; the failure names the file.
- Publication metadata is requested from PubMed and Europe PMC at run time.
  A record that a provider has since corrected can move a patient's date.
- Image identifiers differ between builds, and so can the patch level of
  system packages such as the Java runtime, which are not pinned.
  `docs/IMAGES.md` says what is pinned, what the reported run recorded, and
  what a rebuild from this tree changed; `release/image-packages.json` lists
  every package of that rebuild, as the reference for later ones.
- We ran the main experiment once from an empty machine. Byte-for-byte
  equality of a second run is therefore expected for the tables, not
  demonstrated. It is demonstrated for the removal experiment's case table
  and for each follow-up analysis.

## 6. The figures of the paper

`review.sh analyze` draws four of the paper's figures from the run's tables.
It uses the copy of the figure script that the source froze
(`study/code/analysis/paper/figures.py`) and a typeface that ships with the
plotting library. The figures in the paper were drawn by a later version of
that script, `study/paper/results-work/figures.py`. It reads the same tables
and adds the two figures of the main text, the protocol schematic and the
main results. It uses the typeface in
`study/paper/results-work/fonts/`, which is distributed under the licence beside it.

```sh
TABLES="$CLEAN_RUN/results/release-checks/paper/source-data"    # or these tables from the deposit
FIGURES=/your/run/paper-figures ; mkdir -p "$FIGURES"
docker run --rm --init --network none --read-only --tmpfs /tmp -e MPLCONFIGDIR=/tmp \
  --user "$(id -u):$(id -g)" \
  -v "$PWD/study/paper/results-work:/script:ro" \
  -v "$PWD/paper/draw_figures.py:/draw_figures.py:ro" \
  -v "$TABLES:/tables:ro" -v "$FIGURES:/output" \
  --entrypoint python fairbench-release-analysis:code-only-20261116-r13 \
  -B /draw_figures.py /script /tables /output
```

`paper/draw_figures.py` runs the script unchanged; its first lines say what
it supplies. The figures are written to `$FIGURES/figures/` as PDF, SVG and
PNG.

We drew the 6 figures this way in the rebuilt analysis image, from the tables of the reported run.
For each figure, the content of every stream of the drawn PDF was identical to that of the file in
`paper/results-work/figures/`; such files differ in their creation date and can differ in the order of their
objects. `release/figure-check.json` is the record.
