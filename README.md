# Fairbench: code and records for "Standard benchmarking inflates gene-prioritization accuracy estimates" ([TO BE ASSIGNED: link to the paper])

Fairbench is a protocol for benchmarking rare-disease gene-prioritization
systems. A system is tested on a published patient using only the knowledge
that was public before that patient's case report. This repository holds the
code that applied the protocol to Exomiser, LIRICAL, Phrank and Phen2Disease,
and the records of the run the paper reports. It is not related to the
machine-learning fairness library that is also called FairBench.

- **Paper.** Kovačič M. *Standard benchmarking inflates gene-prioritization accuracy estimates.*
  [TO BE ASSIGNED: bioRxiv DOI]
- **Results.** Case-level results, figure source data and verification
  records: https://doi.org/10.5281/zenodo.24503734
- **Citing.** Please cite the paper. `CITATION.cff` carries the reference.

The paper's finding, in one sentence: on one public case collection, testing
each system with its latest knowledge base instead of the knowledge available
before each case report raised Top-1 accuracy by 40.5 to 80.5 percentage
points across the four systems.

## What is here

| Path | Content |
| --- | --- |
| `study/` | The pipeline of the main experiment. It acquires every input from its public provider, scores four systems at dated knowledge snapshots, reassesses published benchmarks, and produces the analyses, tables, figures and verification records. |
| `layers/phrank-removal-20261119-r1/` | The source-removal experiment: Phrank at the final release, with and without the phenotype associations that only the patient's own publication supports. |
| `layers/layer2-analyses-20261123-r1/` | Follow-up analyses that read the saved outputs of the main experiment and execute no system. |
| `operations/` | The scheduler and the plan with which the main experiment was run on one machine. |
| `paper/` | The manuscript and its supplementary information as PDF, and the figure files. The TeX sources, the generated tables and the figure script are in `study/paper/`. |
| `release/` | The release inventory (each reported result, its command, its verified output), the identity of the source and of the images of the reported run, the package versions of a reference rebuild of the images, and the list of released result files with their SHA-256. |
| `docs/` | How inputs are acquired and checked, how the images are rebuilt, what the release does not contain. |
| `REPRODUCE.md` | The command sequence, from an empty machine to the last table. |

## Reproduce

You need Linux x86-64, Docker Engine, Docker Compose 2.22 or newer and Bash.
No scientific software is installed on the host.

```sh
cd study
bash code/release_tools/review.sh all
```

This builds the images, checks the source against its manifest, downloads the
inputs, runs the four systems and the reassessments, traces source evidence,
and generates and verifies every result. It stops at the first error. The
removal experiment and the follow-up analyses run afterwards against the
finished run. `REPRODUCE.md` gives every step, the resources the reported run
used, and what to expect.

The reported run took 3 days 15 hours 41 minutes on a machine with 24 cores
and 512 GB of memory. At its end the acquired inputs occupied 307 GiB and the
results 12.5 GiB.

## What is not here

This is a code-only release. It contains no patient records, no
knowledge-base files, no database exports, no container images and no
third-party papers. The commands fetch each input from its original provider
and accept it only with the size and SHA-256 pinned in the source; a file
that differs stops the job, and nothing is substituted
(`docs/ACQUISITION.md`). What is left out, and why, is listed in
`docs/EXCLUSIONS.md`.

One input is not downloaded: the manually reviewed gene-discovery audit
(`study/code/common/data/authored/`). No provider distributes it and no code
can regenerate it, so its two small files ship with the code.

## The reported run

| | |
| --- | --- |
| Source | `study/`, as described in `docs/SOURCE.md` |
| Started, finished (UTC) | 2026-11-19 14:39:16, 2026-11-23 06:19:59 |
| Jobs | 24 of 24 ended with exit code 0; the final verification passed |
| Downloads | no checksum mismatch; the plan's bounded retry was never used |
| Removal experiment | executed and verified on 2026-11-23 |
| Follow-up analyses | each table recomputed from the saved outputs and found identical |

`release/run-identity.json` holds the identities, `release/inventory.json`
maps each reported result to its command and verified output, and
`release/images-as-run.json` lists the images the run built and used.

## Licences

Code is released under the MIT licence (`LICENSE`). Data and records, which
are the files under `release/` and `study/code/common/data/authored/` and the
result files of the deposit, are released under CC BY 4.0 (`LICENSE-DATA`).
Third-party inputs keep their own licences and are not redistributed here.

The typeface files in `study/paper/results-work/fonts/` are not ours. They
are distributed under the SIL Open Font License 1.1, whose text lies beside
them (`OFL.txt`, which begins "Copyright 2017 The Barlow Project Authors
(https://github.com/jpt/barlow)").

The text of the paper (`study/paper/build/manuscript.tex` and
`study/paper/results-work/supplementary.tex`) and the compiled documents and
figure files under `paper/` are in this repository so that the claim audit
and the figures can be checked. Neither licence above is granted for them
here; the terms under which the paper is published apply. The generated
tables and values in `study/paper/results-work/` are copies of result files
of the deposit (`release/manuscript-freeze.json` names each) and stand under
CC BY 4.0 with them. The figure script there and `paper/draw_figures.py` are
code.

Copyright (c) 2026 Matevž Kovačič.
