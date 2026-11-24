# How inputs are acquired and checked

Nothing the experiments read is shipped with this release, with one named
exception (below). Every other input is downloaded by the commands, from the
provider that publishes it.

## Pins

The source names each downloadable input with its address, version, licence,
size and SHA-256.

| Where | What it pins |
| --- | --- |
| `study/code/configs/manifest.yaml` | the catalogue of external inputs, 254 entries: patient records, releases of the Human Phenotype Ontology and its annotations, Exomiser data releases, model-organism and gene resources, tools, the reference genome, and the public Exomiser deposit used for comparison |
| `study/code/common/data/profile.yaml` | the common inputs of patient preparation, and the authored gene-discovery audit |
| `study/code/<system>/resources.json`, `study/code/exomiser/exomiser_engine/tools.json` | each system's engine and its own resources |
| `study/code/original_benchmarks/<system>/resources.json` | the files of each reassessed benchmark |
| `study/code/release_tools/date-evidence-upstream.json` | the publisher documents behind the hand-adjudicated publication dates |
| `study/code/release_tools/proof-upstream.json`, `study/code/analysis/exomiser-source-pins.json` | the annotation sources read by the source-evidence stages |

## Rules

- A downloaded file is used only if its size and SHA-256 equal the pin. A
  file that differs stops the job. It is never retried as if the difference
  were a network fault, and no other address is tried in its place.
- No checksum is derived from what a server reports about itself. Where a
  provider publishes a checksum list, the list is fetched first and the
  files are verified against it.
- An interrupted download resumes by byte range and is verified as a whole
  when complete.
- A file that cannot be obtained stops the job. Nothing is skipped,
  reordered or replaced by a newer release.
- Publication metadata is requested from PubMed and Europe PMC at run time.
  The 34 patients whose publication date was adjudicated by hand are fixed in
  `study/code/patients/temporal-decisions.json`.

Downloads share one admission pool across containers: four files at a time,
two per provider host, four byte ranges per large file, and a disk reserve of
20 GiB (`study/code/release_tools/PARALLEL-DOWNLOADS.txt`).

## The reported run

No file failed its checksum. One provider, the mirror that serves the
Exomiser data releases, had refused a download with HTTP 404 in an earlier
launch of the same source, which was stopped and discarded for that reason.
The reported run therefore ran the three jobs that use that mirror under a
bounded retry, written into the plan before launch
(`operations/plan-as-launched.json`): at most eight repetitions of the
unchanged job, with waits from 1 to 60 minutes, and only when the job's own
status record shows a failed transfer. The retry was never used.

## The one input that is not downloaded

Patient novelty classes rest partly on a manually reviewed first-report date
for 523 disease genes, and on one reviewed report that has no PubMed record.
The authors produced these by hand in three review rounds. No provider
distributes them and no code can regenerate them, so the two files ship with
the source (`study/code/common/data/authored/`), named in
`study/code/release_tools/authored-inputs.json` and pinned by SHA-256 like
every other input.

## If a provider file has changed

The job stops and names the file. The pinned version may still be available
from the provider's archive under another address; a mirror is acceptable
only if the file has the pinned SHA-256. A different file is a different
input, and results obtained with it are new results, not a reproduction.
